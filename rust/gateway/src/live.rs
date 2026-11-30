//! Cutover wiring — inert until platform-workspace + provider-runtime are live:
//! - auth/resolve/spend/model-entry/ledger → platform-workspace HTTP (`HttpPorts`)
//! - provider bytes → provider-runtime `POST /internal/v1/invoke` (`ReqwestUpstream`)
//! - counters/claims → Valkey (`ValkeyCache`, fail-open on outage)
//!
//! STAGED (m7): guardrail resolution is catalog-owned at cutover; `policies()`
//! returns `vec![]` until the catalog `POST /internal/v1/guardrail-eval` wiring
//! lands. Remote evaluator failures therefore degrade per `failure_action`
//! (fail-open unless a blocking policy demands `block`).
//!
//! Probe parity note: invalid/unknown credentials yield 401
//! UNAUTHENTICATED on every path — fresh-miss (platform-workspace 404/5xx/unreachable) and
//! cached-hit alike. Cached entries are ≤30s-old *valid* contexts (§8), so a
//! "cache-hit 200" means the key was valid ≤30s ago; it is not a bypass.
//! There is no 502-on-invalid-creds path by construction.
//!
//! BUG-2 audit: EVERY internal call below sends `X-Request-ID` (platform-workspace 422s
//! without it), split `X-Service-Name` / `X-Service-Version`
//! (`clients/transport.py::service_headers` parity), and `Authorization: Bearer
//! <INTERNAL_SERVICE_TOKEN>` (provider-runtime/platform-workspace 401/503 without it). There are no
//! headerless internal calls left; the per-path tests assert this.

use crate::{
    error::{AppError, ErrorCode},
    guardrails::PolicyView,
    providers::{KeyContext, LedgerSink, LedgerTarget, ModelCatalog, ModelEntry, SpendProvider},
    routes::PolicySource,
    store::{Cache, MemoryCache},
    upstream::{split_service_identity, CredentialRef, ReqwestUpstream},
};
use async_trait::async_trait;
use rust_decimal::Decimal;
use sha2::{Digest, Sha256};

/// Bound for the in-process key-context cache (m12: anti-DoS on distinct
/// bearer hashes; MemoryCache has no TTL-gated eviction by size).
pub const KEY_CACHE_CAP: usize = 10_000;

/// Unary internal-call SLO in milliseconds (contract §3: 50ms for gateway→platform-workspace
/// reads/appends). Cold-start note: the first call after deploy pays
/// TCP/TLS setup and may exceed this budget — that failure is fail-closed
/// by design (auth/spend/ledger deny or degrade per polarity), never a
/// silent bypass. `/health/ready` already warms these connections, so
/// route readiness-gated traffic behind it at cutover rather than raising
/// this SLO.
pub const INTERNAL_SLO_MS: u64 = 50;

/// Where spend figures come from (M5). `BrokerSnapshot` is used when
/// `SPEND_SNAPSHOT_URL` is configured; otherwise the edge falls back to a
/// direct Valkey read of the lifetime period counter (conservative:
/// over-estimates windowed spend, so it can only over-deny, never under-).
/// The fallback logs a loud WARN at startup and on every use — it must never
/// silently 503 at cutover.
#[derive(Debug, Clone)]
pub enum SpendSource {
    BrokerSnapshot { url: String },
    ValkeyFallback { cache: crate::store::ValkeyCache },
}

#[derive(Debug, Clone)]
pub struct HttpPorts {
    pub client: reqwest::Client,
    pub broker: String,
    pub catalog: String,
    pub invoke: ReqwestUpstream,
    pub key_cache: MemoryCache,
    pub spend_source: SpendSource,
    pub service_identity: String,
    /// Held for cutover service-token signing; required at startup
    /// (fail-closed) even though no signer consumes it yet. Never logged.
    #[allow(dead_code)]
    pub service_secret: String,
    pub internal_token: String,
}

/// Constructor bundle (clippy::too_many_arguments: 8 params do not fit).
#[derive(Debug, Clone)]
pub struct HttpPortsConfig {
    pub invoke: String,
    pub broker: String,
    pub catalog: String,
    pub valkey: crate::store::ValkeyCache,
    pub spend_snapshot_url: Option<String>,
    pub service_identity: String,
    pub service_secret: String,
    pub internal_token: String,
}

impl HttpPorts {
    pub fn new(cfg: HttpPortsConfig) -> Self {
        let HttpPortsConfig {
            invoke,
            broker,
            catalog,
            valkey,
            spend_snapshot_url,
            service_identity,
            service_secret,
            internal_token,
        } = cfg;
        let spend_source = match spend_snapshot_url {
            Some(url) if !url.is_empty() => {
                tracing::info!(url = %url, "spend source: platform-workspace snapshot endpoint");
                SpendSource::BrokerSnapshot { url }
            }
            _ => {
                tracing::warn!(
                    "SPEND_SOURCE fallback active: platform-workspace spend endpoint not configured; \
                     spend gate reads the Valkey lifetime counter (fail-closed). \
                     Set SPEND_SNAPSHOT_URL at cutover."
                );
                SpendSource::ValkeyFallback { cache: valkey }
            }
        };
        Self {
            client: reqwest::Client::new(),
            broker: broker.trim_end_matches('/').into(),
            catalog: catalog.trim_end_matches('/').into(),
            invoke: ReqwestUpstream::new(&invoke, &internal_token),
            key_cache: MemoryCache::new(),
            spend_source,
            service_identity,
            service_secret,
            internal_token,
        }
    }

    /// §3 headers for every internal call (BUG-2): request id always present,
    /// split service name/version, internal bearer. Never secrets or key
    /// material — `service_headers` parity with `clients/transport.py`.
    fn headers(&self, request_id: &str, deadline_ms: Option<u64>) -> Vec<(String, String)> {
        let (name, version) = split_service_identity(&self.service_identity);
        let mut out = vec![
            ("X-Request-ID".into(), request_id.to_string()),
            ("X-Service-Name".into(), name),
            ("X-Service-Version".into(), version),
            (
                "Authorization".into(),
                format!("Bearer {}", self.internal_token.trim()),
            ),
        ];
        if let Some(ms) = deadline_ms {
            out.push(("X-Deadline-Ms".into(), ms.max(1).to_string()));
        }
        out
    }

    fn apply_headers(
        &self,
        builder: reqwest::RequestBuilder,
        request_id: &str,
        deadline_ms: Option<u64>,
    ) -> reqwest::RequestBuilder {
        let mut b = builder;
        for (k, v) in self.headers(request_id, deadline_ms) {
            b = b.header(k, v);
        }
        b
    }

    /// BUG-1: cache key is `sha256(bearer)` hex — never the raw bearer, and
    /// distinct tokens never collide (length-keying mapped every same-length
    /// token onto one entry). Cap at `KEY_CACHE_CAP` entries (m12).
    fn cache_key(bearer: &str) -> String {
        let mut h = Sha256::new();
        h.update(bearer.as_bytes());
        format!("tollma:gateway:keyctx:{}", hex_encode(&h.finalize()))
    }

    async fn cache_insert(&self, key: &str, ctx: &KeyContext) {
        if self.key_cache.len().await >= KEY_CACHE_CAP {
            self.key_cache.evict_one().await;
        }
        self.key_cache
            .set(
                key,
                &serde_json::to_string(ctx).unwrap_or_default(),
                Some(30),
            )
            .await;
    }
}

fn hex_encode(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

/// sha256 hex of the raw bearer — the broker key-hash form
/// (`services/clients/platform.py::_http_authenticate`). Raw secrets never move.
fn key_hash(bearer: &str) -> String {
    let mut h = Sha256::new();
    h.update(bearer.as_bytes());
    hex_encode(&h.finalize())
}

#[async_trait]
impl crate::providers::KeyContextProvider for HttpPorts {
    async fn key_context(&self, bearer: &str, request_id: &str) -> Result<KeyContext, AppError> {
        if bearer.is_empty() {
            return Err(AppError::unauthenticated("missing bearer token"));
        }
        let cache_key = Self::cache_key(bearer);
        // Serve cached ≤30s on platform-workspace outage; unknown ⇒ 401 upstream.
        if let Some(hit) = self.key_cache.get(&cache_key).await {
            if let Ok(ctx) = serde_json::from_str::<KeyContext>(&hit) {
                return Ok(ctx);
            }
        }
        // Broker form: POST {"key_hash"} (never the raw bearer on the wire).
        // BUG-2: §3 headers required — platform-workspace 422s headerless calls.
        let resp = self
            .apply_headers(
                self.client
                    .post(format!("{}/internal/v1/key-context", self.broker))
                    .timeout(std::time::Duration::from_millis(INTERNAL_SLO_MS)),
                request_id,
                Some(50),
            )
            .json(&serde_json::json!({"key_hash": key_hash(bearer)}))
            .send()
            .await
            .map_err(|_| AppError::unauthenticated("key resolution unavailable"))?;
        if !resp.status().is_success() {
            // Miss ⇒ 200 null → 401 upstream; platform-workspace 4xx/5xx ⇒ 401 (never 404:
            // key existence must not leak past authentication).
            return Err(AppError::unauthenticated("api key not found"));
        }
        let ctx: Option<KeyContext> = resp
            .json()
            .await
            .map_err(|_| AppError::unauthenticated("key resolution unavailable"))?;
        let ctx = ctx.ok_or_else(|| AppError::unauthenticated("api key not found"))?;
        self.cache_insert(&cache_key, &ctx).await;
        Ok(ctx)
    }
}

#[async_trait]
impl SpendProvider for HttpPorts {
    async fn spend_since(&self, ctx: &KeyContext, request_id: &str) -> Result<Decimal, AppError> {
        match &self.spend_source {
            SpendSource::BrokerSnapshot { url } => {
                // platform-workspace `GET /internal/v1/spend-snapshot?scope_type=key&scope_id=…`
                // → `{spent_usd}` Decimal-as-string. Any failure ⇒ 503.
                let resp = self
                    .apply_headers(
                        self.client
                            .get(url.clone())
                            .timeout(std::time::Duration::from_millis(INTERNAL_SLO_MS))
                            .query(&[("scope_type", "key"), ("scope_id", &ctx.key_id)]),
                        request_id,
                        Some(50),
                    )
                    .send()
                    .await
                    .map_err(|_| {
                        AppError::new(ErrorCode::DatabaseError, 503, "spend ledger unreachable")
                    })?;
                if !resp.status().is_success() {
                    return Err(AppError::new(
                        ErrorCode::DatabaseError,
                        503,
                        "spend ledger unreachable",
                    ));
                }
                resp.json::<serde_json::Value>()
                    .await
                    .ok()
                    .and_then(|v| {
                        v.get("spent_usd")
                            .and_then(|s| s.as_str())
                            .and_then(|s| s.parse::<Decimal>().ok())
                    })
                    .ok_or_else(|| {
                        AppError::new(ErrorCode::DatabaseError, 503, "spend ledger unreachable")
                    })
            }
            SpendSource::ValkeyFallback { cache } => {
                // Conservative fallback: lifetime period counter (m5). It can
                // only over-estimate windowed spend ⇒ fail-closed-safe.
                tracing::warn!("spend fallback active: Valkey lifetime counter read");
                let key = crate::limits::spend_key(
                    &ctx.key_id,
                    ctx.policy.budget_reset_days,
                    &chrono::Utc::now(),
                );
                match cache.get(&key).await.and_then(|v| v.parse::<i64>().ok()) {
                    Some(micros) => Ok(Decimal::from(micros) / Decimal::from(1_000_000)),
                    None => Err(AppError::new(
                        ErrorCode::DatabaseError,
                        503,
                        "spend ledger unreachable",
                    )),
                }
            }
        }
    }
    async fn org_cap_usd(&self, _ctx: &KeyContext) -> Result<Option<Decimal>, AppError> {
        Ok(None)
    }
}

#[async_trait]
impl ModelCatalog for HttpPorts {
    async fn model_entry(
        &self,
        provider_type: &str,
        model_identifier: &str,
    ) -> Result<ModelEntry, AppError> {
        // Best-effort (§9, `services/clients/workspace.py::_http_model_entry`): POST
        // {provider_type, model} with §3 headers; miss ⇒ registered-model
        // prices, never blocks. m11: every miss path pins `registered-model`.
        let fallback = || ModelEntry {
            model_id: model_identifier.into(),
            name: model_identifier.into(),
            priced: false,
            pricing_pin: Some("registered-model".into()),
            ..Default::default()
        };
        let resp = self
            .apply_headers(
                self.client
                    .post(format!("{}/internal/v1/model-entry", self.catalog))
                    .timeout(std::time::Duration::from_millis(INTERNAL_SLO_MS)),
                &format!("model-entry:{model_identifier}"),
                Some(50),
            )
            .json(&serde_json::json!({"provider_type": provider_type, "model": model_identifier}))
            .send()
            .await;
        match resp {
            Ok(r) if r.status().is_success() => match r.json::<ModelEntry>().await {
                Ok(entry) => Ok(entry),
                Err(e) => {
                    tracing::warn!(
                        error = %e,
                        "catalog model-entry malformed; falling back to registered-model prices"
                    );
                    Ok(fallback())
                }
            },
            _ => Ok(fallback()),
        }
    }
}

#[async_trait]
impl crate::providers::CredentialBroker for HttpPorts {
    async fn mint_credential_ref(
        &self,
        provider_id: &str,
        request_id: &str,
    ) -> Result<CredentialRef, AppError> {
        // BUG-1: broker `POST /internal/v1/credential-mint`
        // {provider_id, request_id, purpose} with §3 headers + internal
        // token. Non-2xx/transport ⇒ 503 (fail closed, never unbacked).
        let fail = || {
            AppError::new(
                ErrorCode::DatabaseError,
                503,
                "credential broker unavailable",
            )
        };
        let resp = self
            .apply_headers(
                self.client
                    .post(format!("{}/internal/v1/credential-mint", self.broker))
                    .timeout(std::time::Duration::from_millis(INTERNAL_SLO_MS)),
                request_id,
                Some(50),
            )
            .json(&serde_json::json!({
                "provider_id": provider_id,
                "request_id": request_id,
                "purpose": "invoke",
            }))
            .send()
            .await
            .map_err(|_| fail())?;
        if !resp.status().is_success() {
            return Err(fail());
        }
        let body: serde_json::Value = resp.json().await.map_err(|_| fail())?;
        let reference = body
            .get("credential_ref")
            .and_then(|v| v.as_str())
            .filter(|s| !s.is_empty())
            .ok_or_else(fail)?;
        let expires_at = body
            .get("expires_at")
            .and_then(|v| v.as_str())
            .map(str::to_string);
        Ok(CredentialRef {
            reference: reference.to_string(),
            expires_at,
        })
    }
}

#[async_trait]
impl LedgerSink for HttpPorts {
    async fn ledger_append(
        &self,
        target: LedgerTarget,
        request_id: &str,
        row: &serde_json::Value,
    ) -> Result<(), AppError> {
        let owner = match target {
            LedgerTarget::ApiRequestLogs => &self.broker,
        };
        // BUG-2/BUG-3: X-Request-ID is REQUIRED and the envelope request_id
        // must match it (`request_logs/internal.py:367-369`); without the
        // header platform-workspace 422s. Non-2xx ⇒ 503 before settle/record (B3).
        let resp = self
            .apply_headers(
                self.client
                    .post(format!("{owner}/internal/v1/ledger-append"))
                    .timeout(std::time::Duration::from_millis(INTERNAL_SLO_MS)),
                request_id,
                Some(50),
            )
            .json(&serde_json::json!({"target": target.as_str(), "request_id": request_id, "row": row}))
            .send()
            .await
            .map_err(|_| AppError::new(ErrorCode::DatabaseError, 503, "ledger unreachable"))?;
        if !resp.status().is_success() {
            return Err(AppError::new(
                ErrorCode::DatabaseError,
                503,
                "ledger unreachable",
            ));
        }
        Ok(())
    }
}

#[async_trait]
impl PolicySource for HttpPorts {
    async fn policies(&self, _stage: &str) -> Vec<PolicyView> {
        // STAGED (m7): catalog-owned resolution; empty until `guardrail-eval` wiring.
        vec![]
    }
}

#[async_trait]
impl crate::upstream::StreamUpstream for HttpPorts {
    async fn invoke_stream(
        &self,
        req: &crate::upstream::InvokeRequest,
        t: f64,
    ) -> Result<crate::upstream::ChunkStream, AppError> {
        self.invoke.invoke_stream(req, t).await
    }
    async fn invoke_once(
        &self,
        req: &crate::upstream::InvokeRequest,
        t: f64,
    ) -> Result<crate::upstream::ChatResultData, AppError> {
        self.invoke.invoke_once(req, t).await
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::providers::{CredentialBroker, KeyContextProvider, ModelCatalog};
    use std::collections::HashMap;
    use std::sync::{Arc, Mutex};

    fn ports() -> HttpPorts {
        HttpPorts::new(HttpPortsConfig {
            invoke: "http://invoke".into(),
            broker: "http://broker".into(),
            catalog: "http://catalog".into(),
            valkey: crate::store::ValkeyCache::new("redis://localhost:6379/0", false).unwrap(),
            spend_snapshot_url: None,
            service_identity: "gateway/0.1.0".into(),
            service_secret: "test-secret".into(),
            internal_token: "internal-test-token".into(),
        })
    }

    #[test]
    fn cache_key_is_sha256_never_raw_bearer() {
        let a = HttpPorts::cache_key("sk-live-AAAAAAAAAAAAAAAA");
        let b = HttpPorts::cache_key("sk-live-BBBBBBBBBBBBBBBB");
        assert_ne!(a, b, "B1: distinct same-length tokens must not collide");
        assert_eq!(a.len(), "tollma:gateway:keyctx:".len() + 64);
        assert!(!a.contains("sk-live"));
        // Deterministic.
        assert_eq!(a, HttpPorts::cache_key("sk-live-AAAAAAAAAAAAAAAA"));
    }

    #[tokio::test]
    async fn key_cache_bounded_after_hash_fix() {
        let p = ports();
        assert_eq!(KEY_CACHE_CAP, 10_000);
        for i in 0..(KEY_CACHE_CAP + 5) {
            p.cache_insert(
                &format!("k{i}"),
                &KeyContext {
                    key_id: format!("k{i}"),
                    user_id: "u".into(),
                    ..Default::default()
                },
            )
            .await;
        }
        assert!(p.key_cache.len().await <= KEY_CACHE_CAP);
    }

    /// BUG-2 audit rig: one mock server capturing headers on every internal
    /// path; asserts X-Request-ID + split service headers + internal bearer.
    type Hit = (String, HashMap<String, String>, serde_json::Value);
    type HitLog = Arc<Mutex<Vec<Hit>>>;

    struct Capture {
        hits: HitLog,
    }

    async fn mock_internal() -> (String, Capture) {
        let cap = Capture {
            hits: Arc::new(Mutex::new(vec![])),
        };
        // One Arc clone per route: axum handlers must be 'static.
        let h_key = cap.hits.clone();
        let h_mint = cap.hits.clone();
        let h_entry = cap.hits.clone();
        let h_ledger = cap.hits.clone();
        let h_spend = cap.hits.clone();
        let app = axum::Router::new()
            .route(
                "/internal/v1/key-context",
                axum::routing::post(move |headers: axum::http::HeaderMap, body: axum::Json<serde_json::Value>| async move {
                    record(&h_key, "key-context", &headers, &body);
                    axum::Json(serde_json::json!({
                        "key_id": "k1", "user_id": "u1", "enabled": true,
                        "policy": {}, "model_permissions": [],
                    }))
                }),
            )
            .route(
                "/internal/v1/credential-mint",
                axum::routing::post(move |headers: axum::http::HeaderMap, body: axum::Json<serde_json::Value>| async move {
                    record(&h_mint, "credential-mint", &headers, &body);
                    axum::Json(serde_json::json!({
                        "credential_ref": "vault:s3-cred:abc",
                        "expires_at": "2026-11-27T00:05:00+00:00",
                    }))
                }),
            )
            .route(
                "/internal/v1/model-entry",
                axum::routing::post(move |headers: axum::http::HeaderMap, body: axum::Json<serde_json::Value>| async move {
                    record(&h_entry, "model-entry", &headers, &body);
                    axum::Json(serde_json::json!({
                        "model_id": "m", "name": "m", "priced": false,
                        "pricing_pin": "registered-model",
                    }))
                }),
            )
            .route(
                "/internal/v1/ledger-append",
                axum::routing::post(move |headers: axum::http::HeaderMap, body: axum::Json<serde_json::Value>| async move {
                    record(&h_ledger, "ledger-append", &headers, &body);
                    (
                        axum::http::StatusCode::OK,
                        axum::Json(serde_json::json!({"ok": true})),
                    )
                }),
            )
            .route(
                "/internal/v1/spend-snapshot",
                axum::routing::get(move |headers: axum::http::HeaderMap, query: axum::extract::Query<
                    HashMap<String, String>,
                >| async move {
                    record_query(&h_spend, "spend-snapshot", &headers, &query.0);
                    axum::Json(serde_json::json!({"spent_usd": "1.25"}))
                }),
            );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        tokio::spawn(async move { axum::serve(listener, app).await });
        (format!("http://{addr}"), cap)
    }

    fn record(
        hits: &HitLog,
        path: &str,
        headers: &axum::http::HeaderMap,
        body: &axum::Json<serde_json::Value>,
    ) {
        let mut map = HashMap::new();
        for (k, v) in headers {
            map.insert(k.to_string(), v.to_str().unwrap_or("").to_string());
        }
        hits.lock()
            .unwrap()
            .push((path.into(), map, body.0.clone()));
    }

    fn record_query(
        hits: &HitLog,
        path: &str,
        headers: &axum::http::HeaderMap,
        query: &HashMap<String, String>,
    ) {
        let mut map = HashMap::new();
        for (k, v) in headers {
            map.insert(k.to_string(), v.to_str().unwrap_or("").to_string());
        }
        hits.lock()
            .unwrap()
            .push((path.into(), map, serde_json::to_value(query).unwrap()));
    }

    fn headers_of(cap: &Capture, path: &str) -> HashMap<String, String> {
        cap.hits
            .lock()
            .unwrap()
            .iter()
            .find(|(p, _, _)| p == path)
            .map(|(_, h, _)| h.clone())
            .unwrap()
    }

    /// BUG-2: every internal client sends the full §3 header set.
    #[tokio::test]
    async fn every_internal_path_carries_section3_headers() {
        let (base, cap) = mock_internal().await;
        let mut p = ports();
        p.broker = base.clone();
        p.catalog = base.clone();
        p.spend_source = SpendSource::BrokerSnapshot {
            url: format!("{base}/internal/v1/spend-snapshot"),
        };

        p.key_context("tok", "req-1").await.unwrap();
        p.model_entry("openai", "openai/m").await.unwrap();
        p.mint_credential_ref("11111111-1111-4111-8111-111111111111", "req-1")
            .await
            .unwrap();
        p.ledger_append(
            LedgerTarget::ApiRequestLogs,
            "req-1",
            &serde_json::json!({"a": 1}),
        )
        .await
        .unwrap();
        let spent = p
            .spend_since(
                &KeyContext {
                    key_id: "k1".into(),
                    user_id: "u".into(),
                    ..Default::default()
                },
                "req-1",
            )
            .await
            .unwrap();
        assert_eq!(spent, Decimal::from_str_exact("1.25").unwrap());

        for path in [
            "key-context",
            "model-entry",
            "credential-mint",
            "ledger-append",
            "spend-snapshot",
        ] {
            let h = headers_of(&cap, path);
            // BUG-2: X-Request-ID present on every internal call. Model-entry
            // synthesizes its own id (Python parity:
            // `request_id=f"model-entry:{model_label}"`); the rest propagate
            // the ingress id.
            if path == "model-entry" {
                assert!(
                    h.get("x-request-id")
                        .map(|s| !s.is_empty())
                        .unwrap_or(false),
                    "BUG-2: {path} missing X-Request-ID"
                );
            } else {
                assert_eq!(
                    h.get("x-request-id").map(String::as_str),
                    Some("req-1"),
                    "BUG-2: {path} missing X-Request-ID"
                );
            }
            assert_eq!(
                h.get("x-service-name").map(String::as_str),
                Some("gateway"),
                "BUG-2: {path}"
            );
            assert_eq!(
                h.get("x-service-version").map(String::as_str),
                Some("0.1.0"),
                "BUG-2: {path}"
            );
            assert_eq!(
                h.get("authorization").map(String::as_str),
                Some("Bearer internal-test-token"),
                "BUG-2: {path} missing internal bearer"
            );
        }
        // Broker key-hash form: raw bearer never on the wire.
        let body = cap
            .hits
            .lock()
            .unwrap()
            .iter()
            .find(|(p, _, _)| p == "key-context")
            .map(|(_, _, b)| b.clone())
            .unwrap();
        assert!(body
            .get("key_hash")
            .and_then(|v| v.as_str())
            .map(|s| s.len() == 64)
            .unwrap_or(false));
        assert!(!body.to_string().contains("tok\""));
    }

    #[tokio::test]
    async fn mint_failure_and_ledger_500_fail_closed() {
        let (base, _cap) = mock_internal().await;
        // BUG-3: ledger 500 → 503 before settle/record (covered at routes
        // level too); mint against a dead broker → 503.
        let app = axum::Router::new().route(
            "/internal/v1/ledger-append",
            axum::routing::post(|| async {
                (axum::http::StatusCode::INTERNAL_SERVER_ERROR, "boom")
            }),
        );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        tokio::spawn(async move { axum::serve(listener, app).await });
        let mut p = ports();
        p.broker = format!("http://{addr}");
        let err = p
            .ledger_append(LedgerTarget::ApiRequestLogs, "r1", &serde_json::json!({}))
            .await
            .unwrap_err();
        assert_eq!(err.status, 503);
        assert_eq!(err.code, ErrorCode::DatabaseError);

        // Mint against unreachable broker → 503 (fail closed, never unbacked).
        p.broker = "http://127.0.0.1:1".into();
        let err = p
            .mint_credential_ref("11111111-1111-4111-8111-111111111111", "r1")
            .await
            .unwrap_err();
        assert_eq!(err.status, 503);
        let _ = base;
    }
}
