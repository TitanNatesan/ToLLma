//! Cutover wiring — inert until platform-workspace + provider-runtime are live:
//! - auth/resolve/spend/model-entry/ledger → platform-workspace HTTP (`HttpPorts`)
//! - provider bytes → provider-runtime `POST /internal/v1/invoke` (`ReqwestUpstream`)
//! - counters/claims → Valkey (`ValkeyCache`, fail-open on outage)
//!
//! Guardrails: resolution stays catalog-owned (`policies()` returns `vec![]`),
//! so the enforcement-level `POST /internal/v1/guardrail-eval` seam below is
//! the live path (one call per stage, never doubled with the local engine).
//! A remote failure stays fail-open unless an applied blocking pre policy
//! demands `failure_action == block` (`enforcement.py:361-412`).
//!
//! Probe parity note: invalid/unknown credentials yield 401 UNAUTHENTICATED
//! (fresh miss: 200 null or a platform-workspace 4xx; cached-hit alike).
//! Dependency failures are NOT credential failures: transport errors and 5xx
//! from platform-workspace surface as 503 DATABASE_ERROR, never a masked 401.
//! Cached entries are ≤30s-old *valid* contexts (§8), so a "cache-hit 200"
//! means the key was valid ≤30s ago; it is not a bypass.
//!
//! BUG-2 audit: EVERY internal call below sends `X-Request-ID` (platform-workspace 422s
//! without it), split `X-Service-Name` / `X-Service-Version`
//! (`clients/transport.py::service_headers` parity), and `Authorization: Bearer
//! <INTERNAL_SERVICE_TOKEN>` (provider-runtime/platform-workspace 401/503 without it). There are no
//! headerless internal calls left; the per-path tests assert this.

use crate::{
    error::{AppError, ErrorCode},
    guardrails::PolicyView,
    providers::{
        CatalogModel, KeyContext, LedgerSink, LedgerTarget, ModelCatalog, ModelEntry,
        ModelEntryScope, PoolChecker, PoolVerdict, PromptLogSink, SpendProvider,
    },
    routes::PolicySource,
    service_auth::ServiceTokenSource,
    store::{Cache, MemoryCache},
    upstream::{split_service_identity, CredentialRef, ReqwestUpstream},
};
use async_trait::async_trait;
use rust_decimal::Decimal;
use serde::Deserialize;
use sha2::{Digest, Sha256};

/// Bound for the in-process key-context cache (m12: anti-DoS on distinct
/// bearer hashes; MemoryCache has no TTL-gated eviction by size).
pub const KEY_CACHE_CAP: usize = 10_000;

/// Default unary internal-call timeout (ms), owned by
/// [`crate::config`]: 50 s like the Python transport, overridable via
/// `INTERNAL_TIMEOUT_MS`, clamped by the request deadline when known.
pub use crate::config::DEFAULT_INTERNAL_TIMEOUT_MS;

/// Where spend figures come from (M5). `BrokerSnapshot` is used when
/// `SPEND_SNAPSHOT_URL` is configured; otherwise the edge falls back to a
/// direct Valkey read of the lifetime period counter (conservative:
/// over-estimates windowed spend, so it can only over-deny, never under-).
/// The fallback logs a loud WARN at startup and on every use — it must never
/// silently 503 at cutover.
#[derive(Clone)]
pub enum SpendSource {
    BrokerSnapshot {
        url: String,
    },
    ValkeyFallback {
        cache: crate::store::ValkeyCache,
    },
    /// Set-but-malformed `SPEND_SNAPSHOT_URL`: never silently falls back to
    /// Valkey (that would mask the misconfiguration) — the spend gate fails
    /// closed 503 at first use (see `crate::config::validate_spend_snapshot_url`).
    Misconfigured,
}

impl std::fmt::Debug for SpendSource {
    // m2: the snapshot URL is never Debug-printed in clear (it could carry
    // userinfo/query) — presence + length only, like the secret redaction below.
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::BrokerSnapshot { url } => f
                .debug_struct("BrokerSnapshot")
                .field("url", &format!("set(len={})", url.len()))
                .finish(),
            Self::ValkeyFallback { cache } => f
                .debug_struct("ValkeyFallback")
                .field("cache", cache)
                .finish(),
            Self::Misconfigured => write!(f, "Misconfigured"),
        }
    }
}

#[derive(Clone)]
pub struct HttpPorts {
    pub client: reqwest::Client,
    pub broker: String,
    pub catalog: String,
    pub invoke: ReqwestUpstream,
    pub key_cache: MemoryCache,
    pub spend_source: SpendSource,
    pub service_identity: String,
    /// Default unary internal-call timeout (ms); request deadline clamps it.
    pub internal_timeout_ms: u64,
    /// Short-lived service-JWT minter for internal calls (cached ≤30s of
    /// its 60s TTL); unconfigured ⇒ the shared token below is the bearer.
    pub service_tokens: ServiceTokenSource,
    pub internal_token: String,
}

/// Constructor bundle for `HttpPorts::new` (avoids a long positional
/// parameter list).
#[derive(Clone)]
pub struct HttpPortsConfig {
    pub invoke: String,
    pub broker: String,
    pub catalog: String,
    pub valkey: crate::store::ValkeyCache,
    pub spend_snapshot_url: Option<String>,
    pub service_identity: String,
    pub service_secret: String,
    pub internal_token: String,
    pub internal_timeout_ms: u64,
}

impl std::fmt::Debug for HttpPorts {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        // Secret material (JWT/secret/shared token) is never Debug-printed.
        f.debug_struct("HttpPorts")
            .field("client", &self.client)
            .field("broker", &self.broker)
            .field("catalog", &self.catalog)
            .field("invoke", &self.invoke)
            .field("key_cache", &self.key_cache)
            .field("spend_source", &self.spend_source)
            .field("service_identity", &self.service_identity)
            .field("internal_timeout_ms", &self.internal_timeout_ms)
            .field("service_tokens", &self.service_tokens)
            .field("internal_token", &"<redacted>")
            .finish()
    }
}

impl std::fmt::Debug for HttpPortsConfig {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("HttpPortsConfig")
            .field("invoke", &self.invoke)
            .field("broker", &self.broker)
            .field("catalog", &self.catalog)
            .field(
                "spend_snapshot_url",
                &self.spend_snapshot_url.as_deref().map(|_| "set"),
            )
            .field("service_identity", &self.service_identity)
            .field("service_secret", &"<redacted>")
            .field("internal_token", &"<redacted>")
            .field("internal_timeout_ms", &self.internal_timeout_ms)
            .finish()
    }
}

/// Host for startup logging: the authority without userinfo, so credentials
/// in a pasted `user:pass@` URL never reach structured logs (round-3 Major).
/// Total (never panics); validation still accepts userinfo URLs — only the
/// LOGGED value is scrubbed.
fn snapshot_log_host(url: &str) -> &str {
    url.split("://")
        .nth(1)
        .unwrap_or("")
        .split('/')
        .next()
        .unwrap_or("")
        .rsplit('@')
        .next()
        .unwrap_or("")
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
            internal_timeout_ms,
        } = cfg;
        let service_tokens = ServiceTokenSource::new(&service_secret);
        let spend_source = match spend_snapshot_url {
            Some(url) if !url.trim().is_empty() => {
                let trimmed = url.trim().to_string();
                if crate::config::validate_spend_snapshot_url(Some(&trimmed)).is_ok() {
                    // m2: never log the full URL (it could carry userinfo/query) — scrubbed host + length only.
                    let host = snapshot_log_host(&trimmed);
                    tracing::info!(
                        host = %host,
                        url_len = trimmed.len(),
                        "spend source: platform-workspace snapshot endpoint"
                    );
                    SpendSource::BrokerSnapshot { url: trimmed }
                } else {
                    tracing::warn!(
                        "SPEND_SNAPSHOT_URL misconfigured (expected an http(s) spend-snapshot endpoint URL); \
                         spend gate fails closed 503 until it is unset or fixed."
                    );
                    SpendSource::Misconfigured
                }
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
            invoke: ReqwestUpstream::new(&invoke, &internal_token)
                .with_service_tokens(service_tokens.clone()),
            key_cache: MemoryCache::new(),
            spend_source,
            service_identity,
            internal_timeout_ms,
            service_tokens,
            internal_token,
        }
    }

    /// Unary internal-call timeout: 50s default, clamped by the request
    /// deadline when the caller knows it.
    fn call_timeout(&self, request_deadline_ms: Option<u64>) -> std::time::Duration {
        crate::config::clamp_internal_timeout(self.internal_timeout_ms, request_deadline_ms)
    }

    /// §3 headers for every internal call (BUG-2): request id always present,
    /// split service name/version. The bearer is the short-lived service JWT
    /// when `SERVICE_JWT_SECRET` is configured, else the shared internal token
    /// (no regression) — `service_headers` parity with `clients/transport.py`.
    /// Never secrets or key material in logs or errors.
    fn headers(
        &self,
        request_id: &str,
        deadline_ms: Option<u64>,
    ) -> Result<Vec<(String, String)>, AppError> {
        let (name, version) = split_service_identity(&self.service_identity);
        let authorization = match self.service_tokens.bearer(&self.service_identity)? {
            Some(jwt) => format!("Bearer {jwt}"),
            None => format!("Bearer {}", self.internal_token.trim()),
        };
        let mut out = vec![
            ("X-Request-ID".into(), request_id.to_string()),
            ("X-Service-Name".into(), name),
            ("X-Service-Version".into(), version),
            ("Authorization".into(), authorization),
        ];
        if let Some(ms) = deadline_ms {
            out.push(("X-Deadline-Ms".into(), ms.max(1).to_string()));
        }
        Ok(out)
    }

    fn apply_headers(
        &self,
        builder: reqwest::RequestBuilder,
        request_id: &str,
        deadline_ms: Option<u64>,
    ) -> Result<reqwest::RequestBuilder, AppError> {
        let mut b = builder;
        for (k, v) in self.headers(request_id, deadline_ms)? {
            b = b.header(k, v);
        }
        Ok(b)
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
    async fn key_context(
        &self,
        bearer: &str,
        request_id: &str,
        deadline_ms: Option<u64>,
    ) -> Result<KeyContext, AppError> {
        if bearer.trim().is_empty() {
            return Err(AppError::unauthenticated("missing bearer token"));
        }
        let cache_key = Self::cache_key(bearer);
        // A cached hit (30s TTL, see `cache_insert`) is served without a
        // broker round-trip; on a miss the broker decides below, where an
        // unknown key maps to 401 and an outage to 503 (never masked).
        if let Some(hit) = self.key_cache.get(&cache_key).await {
            if let Ok(ctx) = serde_json::from_str::<KeyContext>(&hit) {
                return Ok(ctx);
            }
        }
        // Broker form: POST {"key_hash"} (never the raw bearer on the wire).
        // The hash is always 64 lowercase hex (server regex ^[0-9a-f]{64}$);
        // tombstoned keys read back as 200 null, mapped to 401 below.
        // BUG-2: §3 headers required — platform-workspace 422s headerless calls.
        let resp = self
            .apply_headers(
                self.client
                    .post(format!("{}/internal/v1/key-context", self.broker))
                    .timeout(self.call_timeout(deadline_ms)),
                request_id,
                deadline_ms,
            )?
            .json(&serde_json::json!({"key_hash": key_hash(bearer)}))
            .send()
            .await
            .map_err(|_| {
                // Transport/timeout: dependency unavailable, NOT bad credentials.
                AppError::new(ErrorCode::DatabaseError, 503, "key resolution unavailable")
            })?;
        if resp.status().is_server_error() {
            // platform-workspace outage: 503, never masked as a 401.
            return Err(AppError::new(
                ErrorCode::DatabaseError,
                503,
                "key resolution unavailable",
            ));
        }
        if !resp.status().is_success() {
            // Miss ⇒ 200 null → 401 upstream; platform-workspace 4xx ⇒ 401 (never 404:
            // key existence must not leak past authentication). Invalid
            // credentials stay 401.
            return Err(AppError::unauthenticated("api key not found"));
        }
        let ctx: Option<KeyContext> = resp.json().await.map_err(|_| {
            AppError::new(ErrorCode::DatabaseError, 503, "key resolution unavailable")
        })?;
        let ctx = ctx.ok_or_else(|| AppError::unauthenticated("api key not found"))?;
        self.cache_insert(&cache_key, &ctx).await;
        Ok(ctx)
    }
}

/// Spend from the direct Valkey lifetime counter. One `read_many_raw`
/// round-trip separates a transport/disabled outage (outer `None`) from a
/// missing key (`Some([None])`) and a corrupt stored value (`Some([Some(raw)])`):
/// a fresh key without a counter is zero spend; an outage or a present-but-
/// corrupt counter fails closed 503. No second read, so an outage beginning
/// after MGET can never turn a corrupt counter into zero.
async fn fallback_spend(cache: &impl Cache, key: &str) -> Result<Decimal, AppError> {
    let unavailable = || AppError::new(ErrorCode::DatabaseError, 503, "spend ledger unreachable");
    let Some(values) = cache.read_many_raw(&[key.to_string()]).await else {
        return Err(unavailable());
    };
    match values.into_iter().next().flatten() {
        None => Ok(Decimal::ZERO),
        Some(raw) => raw
            .parse::<i64>()
            .map(|micros| Decimal::from(micros) / Decimal::from(1_000_000))
            .map_err(|_| unavailable()),
    }
}

#[async_trait]
impl SpendProvider for HttpPorts {
    async fn spend_since(
        &self,
        ctx: &KeyContext,
        request_id: &str,
        deadline_ms: Option<u64>,
    ) -> Result<Decimal, AppError> {
        match &self.spend_source {
            SpendSource::BrokerSnapshot { url } => {
                // Polarity (preserved deliberately): a 200 whose spent_usd
                // is "0" is a valid zero balance, not an outage signal —
                // the frozen spend-snapshot schema pins that 200-zeros
                // shape. Every error path (transport, non-2xx, missing or
                // non-string spent_usd) stays a fail-closed 503: never flip
                // a zero balance into an outage or an outage into zero.
                // platform-workspace `GET /internal/v1/spend-snapshot?scope_type=key&scope_id=…`
                // → `{spent_usd}` Decimal-as-string. Any failure ⇒ 503.
                let resp = self
                    .apply_headers(
                        self.client
                            .get(url.clone())
                            .timeout(self.call_timeout(deadline_ms))
                            .query(&[("scope_type", "key"), ("scope_id", &ctx.key_id)]),
                        request_id,
                        deadline_ms,
                    )?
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
                fallback_spend(cache, &key).await
            }
            SpendSource::Misconfigured => Err(AppError::new(
                ErrorCode::DatabaseError,
                503,
                "spend ledger unreachable",
            )),
        }
    }
    async fn org_cap_usd(&self, ctx: &KeyContext) -> Result<Option<Decimal>, AppError> {
        // `KeyContextOut.org_max_spend_usd` is resolved by platform-workspace
        // per request (live cap, fail-open there) - the edge never reads PG.
        Ok(ctx.org_max_spend_usd)
    }
}

#[async_trait]
impl PoolChecker for HttpPorts {
    async fn check_pools(
        &self,
        key_id: &str,
        user_id: &str,
        org_id: Option<&str>,
        estimated_cost_usd: Decimal,
        request_id: &str,
        deadline_ms: Option<u64>,
    ) -> Result<PoolVerdict, AppError> {
        let fail = || AppError::new(ErrorCode::DatabaseError, 503, "pool check unavailable");
        // Empty org id is "no org scope", never a malformed UUID on the wire.
        let org_id = org_id.filter(|s| !s.trim().is_empty());
        let resp = self
            .apply_headers(
                self.client
                    .post(format!("{}/internal/v1/pool-check", self.broker))
                    .timeout(self.call_timeout(deadline_ms)),
                request_id,
                deadline_ms,
            )?
            .json(&serde_json::json!({
                "key_id": key_id,
                "user_id": user_id,
                "org_id": org_id,
                // DECIMAL STRING, never a JSON number: a float round-trip can
                // shift the estimate by 1 micro and over-deny (reviewer note).
                "estimated_cost_usd": estimated_cost_usd.to_string(),
            }))
            .send()
            .await
            .map_err(|_| fail())?;
        if !resp.status().is_success() {
            return Err(fail());
        }
        resp.json::<PoolVerdict>().await.map_err(|_| fail())
    }
}

#[async_trait]
impl crate::providers::BudgetHolds for HttpPorts {
    async fn reserve_hold(
        &self,
        req: &crate::providers::BudgetReserve,
    ) -> Result<crate::providers::BudgetHold, AppError> {
        use crate::providers::{BudgetHold, BUDGET_SCOPES};
        let fail = || AppError::new(ErrorCode::DatabaseError, 503, "budget broker unavailable");
        // Fail-closed input guards with zero network on caller bugs that can
        // never succeed: a blank idempotency key can never match the required
        // X-Request-ID header (503, like the ledger guard); a bad scope,
        // non-positive amount, or zero TTL is a 422 like the server.
        if req.request_id.trim().is_empty() {
            return Err(fail());
        }
        if !BUDGET_SCOPES.contains(&req.scope_type.as_str()) || req.scope_id.trim().is_empty() {
            return Err(AppError::validation("invalid hold scope"));
        }
        let micros = crate::limits::to_micros(Some(&req.amount_usd));
        if micros <= 0 {
            return Err(AppError::validation("hold amount must be > 0"));
        }
        if req.ttl_seconds == Some(0) {
            return Err(AppError::validation("ttl_seconds must be >= 1"));
        }
        let mut body = serde_json::json!({
            "scope_type": req.scope_type,
            "scope_id": req.scope_id,
            "amount_micros": micros,
            "request_id": req.request_id,
        });
        if let Some(api_key_id) = req.api_key_id.as_deref().filter(|s| !s.trim().is_empty()) {
            body["api_key_id"] = serde_json::Value::String(api_key_id.to_string());
        }
        if let Some(run_id) = req.run_id.as_deref().filter(|s| !s.trim().is_empty()) {
            body["run_id"] = serde_json::Value::String(run_id.to_string());
        }
        if let Some(ttl) = req.ttl_seconds {
            body["ttl_seconds"] = serde_json::json!(ttl);
        }
        let resp = self
            .apply_headers(
                self.client
                    .post(format!("{}/internal/v1/budget-reserve", self.broker))
                    .timeout(self.call_timeout(req.deadline_ms)),
                &req.request_id,
                req.deadline_ms,
            )
            .map_err(|_| fail())?
            .json(&body)
            .send()
            .await
            .map_err(|_| fail())?;
        let status = resp.status();
        if status.is_success() {
            let hold: BudgetHold = resp.json().await.map_err(|_| fail())?;
            if hold.hold_id.trim().is_empty() || hold.status.trim().is_empty() {
                return Err(fail());
            }
            return Ok(hold);
        }
        if status == reqwest::StatusCode::UNPROCESSABLE_ENTITY {
            return Err(AppError::validation("invalid budget reservation"));
        }
        if status == reqwest::StatusCode::NOT_FOUND {
            return Err(AppError::not_found("budget hold not found"));
        }
        Err(fail())
    }

    async fn settle_hold(
        &self,
        req: &crate::providers::BudgetSettle,
    ) -> Result<crate::providers::BudgetHold, AppError> {
        use crate::providers::BudgetHold;
        let fail = || AppError::new(ErrorCode::DatabaseError, 503, "budget broker unavailable");
        if req.request_id.trim().is_empty() {
            return Err(fail());
        }
        if req.hold_id.trim().is_empty() {
            return Err(AppError::validation("invalid hold_id"));
        }
        if req.actual_cost_usd < Decimal::ZERO {
            return Err(AppError::validation("actual_cost_usd must be >= 0"));
        }
        // Decimal STRING on the wire: a JSON float round-trip can shift the
        // actuals by 1 micro (pool-check parity); the server owns the
        // held -> settled row-guard, so a replayed terminal hold returns its
        // current row here with no double-move from the edge.
        let body = serde_json::json!({
            "hold_id": req.hold_id,
            "tokens": req.tokens,
            "actual_cost_usd": req.actual_cost_usd.to_string(),
            "request_id": req.request_id,
        });
        let resp = self
            .apply_headers(
                self.client
                    .post(format!("{}/internal/v1/budget-settle", self.broker))
                    .timeout(self.call_timeout(req.deadline_ms)),
                &req.request_id,
                req.deadline_ms,
            )
            .map_err(|_| fail())?
            .json(&body)
            .send()
            .await
            .map_err(|_| fail())?;
        let status = resp.status();
        if status.is_success() {
            let hold: BudgetHold = resp.json().await.map_err(|_| fail())?;
            if hold.hold_id.trim().is_empty() || hold.status.trim().is_empty() {
                return Err(fail());
            }
            return Ok(hold);
        }
        if status == reqwest::StatusCode::NOT_FOUND {
            return Err(AppError::not_found(format!(
                "budget hold not found: {}",
                req.hold_id
            )));
        }
        if status == reqwest::StatusCode::UNPROCESSABLE_ENTITY {
            return Err(AppError::validation("invalid budget settlement"));
        }
        Err(fail())
    }

    async fn refund_hold(
        &self,
        req: &crate::providers::BudgetRefund,
    ) -> Result<crate::providers::BudgetHold, AppError> {
        use crate::providers::BudgetHold;
        let fail = || AppError::new(ErrorCode::DatabaseError, 503, "budget broker unavailable");
        if req.request_id.trim().is_empty() {
            return Err(fail());
        }
        if req.hold_id.trim().is_empty() {
            return Err(AppError::validation("invalid hold_id"));
        }
        // Full release only: no partial amount exists in
        // `budget_refund.schema.json`, so none is sent (do not invent it).
        let body = serde_json::json!({
            "hold_id": req.hold_id,
            "request_id": req.request_id,
            "reason": req.reason.as_str(),
        });
        let resp = self
            .apply_headers(
                self.client
                    .post(format!("{}/internal/v1/budget-refund", self.broker))
                    .timeout(self.call_timeout(req.deadline_ms)),
                &req.request_id,
                req.deadline_ms,
            )
            .map_err(|_| fail())?
            .json(&body)
            .send()
            .await
            .map_err(|_| fail())?;
        let status = resp.status();
        if status.is_success() {
            let hold: BudgetHold = resp.json().await.map_err(|_| fail())?;
            if hold.hold_id.trim().is_empty() || hold.status.trim().is_empty() {
                return Err(fail());
            }
            return Ok(hold);
        }
        if status == reqwest::StatusCode::NOT_FOUND {
            return Err(AppError::not_found(format!(
                "budget hold not found: {}",
                req.hold_id
            )));
        }
        if status == reqwest::StatusCode::UNPROCESSABLE_ENTITY {
            return Err(AppError::validation("invalid budget refund"));
        }
        Err(fail())
    }
}

/// `POST /internal/v1/model-list` 200 reply (`model_list.schema.json`): the
/// owner-scoped active catalog. Allow-list filtering stays gateway-side.
#[derive(Debug, Deserialize)]
struct ModelListResponse {
    items: Vec<CatalogModel>,
}

#[async_trait]
impl ModelCatalog for HttpPorts {
    async fn model_entry(
        &self,
        provider_type: Option<&str>,
        model_identifier: &str,
        scope: &ModelEntryScope,
        deadline_ms: Option<u64>,
    ) -> Result<ModelEntry, AppError> {
        // Best-effort (§9, `services/clients/workspace.py::_http_model_entry`): POST
        // {provider_type?, model, user_id, org_ids} with §3 headers; a
        // transport miss ⇒ registered-model prices, never blocks. m11: every
        // miss path pins `registered-model`.
        //
        // Owner scope is always sent (CALLER RULE): the key owner + the key's
        // OWN org only. `provider_type` is omitted when the identifier hint is
        // not a known ProviderType spelling — never a bare family label.
        let fallback = || ModelEntry {
            model_id: model_identifier.into(),
            name: model_identifier.into(),
            priced: false,
            pricing_pin: Some("registered-model".into()),
            ..Default::default()
        };
        let mut body = serde_json::json!({
            "model": model_identifier,
            "user_id": scope.user_id,
            "org_ids": scope.org_ids,
        });
        if let Some(provider_type) = provider_type {
            body["provider_type"] = serde_json::Value::String(provider_type.to_string());
        }
        let resp = self
            .apply_headers(
                self.client
                    .post(format!("{}/internal/v1/model-entry", self.catalog))
                    .timeout(self.call_timeout(deadline_ms)),
                &format!("model-entry:{model_identifier}"),
                deadline_ms,
            )?
            .json(&body)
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
            // Scoped resolution: an out-of-scope/unknown row is a 404 oracle
            // (API_CONTRACTS scoped model-entry) and must DENY, never fall
            // back to a global row. Owner-invisible surfaces as 404 (never
            // 403), so only 404 denies; every other status stays best-effort.
            // A 403 (if ever returned) falls through to the best-effort
            // fallback (proceeds unpriced as priced:false registered-model,
            // never blocks); without row UUIDs the downstream
            // credential-mint still fails closed 503, but this path itself
            // emits no 503.
            Ok(r) if r.status() == reqwest::StatusCode::NOT_FOUND => Err(AppError::not_found(
                format!("model not found: {model_identifier}"),
            )),
            _ => Ok(fallback()),
        }
    }

    async fn list_models(
        &self,
        scope: &ModelEntryScope,
        deadline_ms: Option<u64>,
    ) -> Result<Vec<CatalogModel>, AppError> {
        // `POST /internal/v1/model-list` (`model_list.schema.json`): owner
        // scope only - the endpoint applies the org-only / personal filter
        // (never widened here) plus the liveness predicates. §3 headers +
        // deadline; any failure is Err, never a fabricated empty list.
        let fail = || {
            AppError::new(
                ErrorCode::ModelUnavailable,
                503,
                "model listing unavailable",
            )
        };
        let resp = self
            .apply_headers(
                self.client
                    .post(format!("{}/internal/v1/model-list", self.catalog))
                    .timeout(self.call_timeout(deadline_ms)),
                "model-list",
                deadline_ms,
            )
            .map_err(|_| fail())?
            .json(&serde_json::json!({
                "user_id": scope.user_id,
                "org_ids": scope.org_ids,
            }))
            .send()
            .await
            .map_err(|_| fail())?;
        if !resp.status().is_success() {
            return Err(fail());
        }
        let body: ModelListResponse = resp.json().await.map_err(|_| fail())?;
        Ok(body.items)
    }
}

#[async_trait]
impl crate::providers::CredentialBroker for HttpPorts {
    async fn mint_credential_ref(
        &self,
        provider_id: &str,
        request_id: &str,
        deadline_ms: Option<u64>,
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
                    .timeout(self.call_timeout(deadline_ms)),
                request_id,
                deadline_ms,
            )?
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
        deadline_ms: Option<u64>,
    ) -> Result<(), AppError> {
        let owner = match target {
            LedgerTarget::ApiRequestLogs => &self.broker,
            LedgerTarget::RequestLogs => &self.catalog,
        };
        // Fail-closed input guard: a blank envelope id can never match the
        // required X-Request-ID header, so refuse locally with the same 503
        // the server 422 maps to below.
        if request_id.trim().is_empty() {
            return Err(AppError::new(
                ErrorCode::DatabaseError,
                503,
                "ledger unreachable",
            ));
        }
        // BUG-2/BUG-3: X-Request-ID is REQUIRED (server requires match;
        // header+envelope share request_id by construction; row content
        // permissive ({} passes for these targets),
        // `request_logs/internal.py:367-369`). Non-2xx ⇒ 503 before settle/record (B3).
        let resp = self
            .apply_headers(
                self.client
                    .post(format!("{owner}/internal/v1/ledger-append"))
                    .timeout(self.call_timeout(deadline_ms)),
                request_id,
                deadline_ms,
            )?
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
impl PromptLogSink for HttpPorts {
    async fn prompt_log_append(
        &self,
        request_id: &str,
        payload: &serde_json::Value,
        deadline_ms: Option<u64>,
    ) -> Result<(), AppError> {
        // The workspace owner owns policy + persistence
        // (`api/request_logs/internal.py:508-542`); the gateway only ships the
        // capture payload. Callers treat Err as a warning (fail-open), but the
        // port itself reports dependency failure honestly, never Ok.
        // A 200 with stored=false (policy-disabled workspace) is still Ok —
        // never retry: fail-open lives at the caller by design.
        if request_id.trim().is_empty() {
            return Err(AppError::new(
                ErrorCode::DatabaseError,
                503,
                "prompt log unreachable",
            ));
        }
        let resp = self
            .apply_headers(
                self.client
                    .post(format!("{}/internal/v1/prompt-log-append", self.catalog))
                    .timeout(self.call_timeout(deadline_ms)),
                request_id,
                deadline_ms,
            )?
            .json(payload)
            .send()
            .await
            .map_err(|_| AppError::new(ErrorCode::DatabaseError, 503, "prompt log unreachable"))?;
        if !resp.status().is_success() {
            return Err(AppError::new(
                ErrorCode::DatabaseError,
                503,
                "prompt log unreachable",
            ));
        }
        Ok(())
    }
}

#[async_trait]
impl PolicySource for HttpPorts {
    async fn policies(&self, _stage: &str) -> Vec<PolicyView> {
        // Catalog-owned resolution: the enforcement-level guardrail-eval
        // seam decides; resolving here too would double-evaluate.
        vec![]
    }
}

#[async_trait]
impl crate::guardrails::RemoteEvaluator for HttpPorts {
    async fn evaluate(
        &self,
        call: &crate::guardrails::GuardrailCall,
    ) -> Result<crate::guardrails::RemoteEvalOutcome, String> {
        // S4 owns resolution + evaluation (§12): one POST per stage with the
        // §3 headers (X-Request-ID is REQUIRED by the endpoint) and the
        // request deadline clamped against the internal timeout.
        let request_id = call.request_id.as_deref().unwrap_or("guardrail");
        let resp = self
            .apply_headers(
                self.client
                    .post(format!("{}/internal/v1/guardrail-eval", self.catalog))
                    .timeout(self.call_timeout(call.deadline_ms)),
                request_id,
                call.deadline_ms,
            )
            .map_err(|e| e.to_string())?
            .json(&call.payload())
            .send()
            .await
            .map_err(|e| e.to_string())?;
        if !resp.status().is_success() {
            return Err(format!(
                "guardrail evaluator HTTP {}",
                resp.status().as_u16()
            ));
        }
        resp.json::<crate::guardrails::RemoteEvalOutcome>()
            .await
            .map_err(|e| e.to_string())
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
    use crate::providers::{CredentialBroker, KeyContextProvider, ModelCatalog, PoolChecker};
    use std::collections::HashMap;
    use std::sync::{Arc, Mutex};

    fn ports_config() -> HttpPortsConfig {
        HttpPortsConfig {
            invoke: "http://invoke".into(),
            broker: "http://broker".into(),
            catalog: "http://catalog".into(),
            valkey: crate::store::ValkeyCache::new("redis://localhost:6379/0", false).unwrap(),
            spend_snapshot_url: None,
            service_identity: "gateway/0.1.0".into(),
            service_secret: "test-secret".into(),
            internal_token: "internal-test-token".into(),
            internal_timeout_ms: DEFAULT_INTERNAL_TIMEOUT_MS,
        }
    }

    fn ports() -> HttpPorts {
        HttpPorts::new(ports_config())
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
        let h_plog = cap.hits.clone();
        let h_spend = cap.hits.clone();
        let h_pool = cap.hits.clone();
        let h_grd = cap.hits.clone();
        let h_mlist = cap.hits.clone();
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
                        "model_row_id": "55555555-5555-4555-8555-555555555555",
                        "owner_scope": "org:33333333-3333-4333-8333-333333333333",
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
                "/internal/v1/prompt-log-append",
                axum::routing::post(move |headers: axum::http::HeaderMap, body: axum::Json<serde_json::Value>| async move {
                    record(&h_plog, "prompt-log-append", &headers, &body);
                    axum::Json(serde_json::json!({
                        "ok": true, "request_id": "req-1",
                        "generation_id": null, "id": null,
                        "deduped": false, "stored": true,
                    }))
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
            )
            .route(
                "/internal/v1/guardrail-eval",
                axum::routing::post(move |headers: axum::http::HeaderMap, body: axum::Json<serde_json::Value>| async move {
                    record(&h_grd, "guardrail-eval", &headers, &body);
                    axum::Json(serde_json::json!({
                        "action": "blocked",
                        "request_id": "req-1",
                        "verdicts": [{
                            "verdict": "block", "action": "blocked",
                            "failure_action": "allow", "confidence": 0.9,
                            "categories": ["pii"], "reason": "",
                            "positive": true,
                            "policy_id": "11111111-1111-4111-8111-111111111111",
                            "policy_name": "pii-block", "enforcement": "block",
                            "stage": "pre",
                        }],
                    }))
                }),
            )
            .route(
                "/internal/v1/model-list",
                axum::routing::post(move |headers: axum::http::HeaderMap, body: axum::Json<serde_json::Value>| async move {
                    record(&h_mlist, "model-list", &headers, &body);
                    axum::Json(serde_json::json!({
                        "items": [
                            {
                                "provider_id": "11111111-1111-4111-8111-111111111111",
                                "provider_name": "Zeta",
                                "model_row_id": "22222222-2222-4222-8222-222222222222",
                                "model_id": "z-model",
                                "name": "Zed",
                                "created_at": 1_700_000_000,
                            },
                            {
                                "provider_id": "33333333-3333-4333-8333-333333333333",
                                "provider_name": "Alpha",
                                "model_row_id": "44444444-4444-4444-8444-444444444444",
                                "model_id": "a-model",
                                "name": "Aye",
                                "created_at": 0,
                            }
                        ]
                    }))
                }),
            )
            .route(
                "/internal/v1/pool-check",
                axum::routing::post(move |headers: axum::http::HeaderMap, body: axum::Json<serde_json::Value>| async move {
                    record(&h_pool, "pool-check", &headers, &body);
                    axum::Json(serde_json::json!({
                        "breached": true,
                        "reason": "pool_limit_exceeded:key",
                        "pool_id": "11111111-1111-4111-8111-111111111111",
                    }))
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

    #[test]
    fn snapshot_log_host_strips_userinfo() {
        // Round-3 Major: the logged host must never contain credentials.
        assert_eq!(
            snapshot_log_host("http://user:pass@broker.internal/spend?next=1"),
            "broker.internal"
        );
        assert_eq!(
            snapshot_log_host("https://user:p@ss@host.internal:8443/a/b?x=1"),
            "host.internal:8443"
        );
        assert_eq!(
            snapshot_log_host("http://broker.internal/spend-snapshot"),
            "broker.internal"
        );
        assert_eq!(
            snapshot_log_host("http://broker.internal:8000/"),
            "broker.internal:8000"
        );
        assert_eq!(snapshot_log_host("not-a-url"), "");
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

        p.key_context("tok", "req-1", Some(1234)).await.unwrap();
        p.model_entry(
            Some("OPENAI"),
            "openai/m",
            &ModelEntryScope {
                user_id: "22222222-2222-4222-8222-222222222222".into(),
                org_ids: vec!["33333333-3333-4333-8333-333333333333".into()],
            },
            None,
        )
        .await
        .unwrap();
        p.mint_credential_ref("11111111-1111-4111-8111-111111111111", "req-1", None)
            .await
            .unwrap();
        p.ledger_append(
            LedgerTarget::ApiRequestLogs,
            "req-1",
            &serde_json::json!({"a": 1}),
            None,
        )
        .await
        .unwrap();
        let plog = serde_json::json!({"request_id": "req-1", "allow_store": true});
        p.prompt_log_append("req-1", &plog, Some(1234))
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
                None,
            )
            .await
            .unwrap();
        assert_eq!(spent, Decimal::from_str_exact("1.25").unwrap());
        p.list_models(
            &ModelEntryScope {
                user_id: "22222222-2222-4222-8222-222222222222".into(),
                org_ids: vec!["33333333-3333-4333-8333-333333333333".into()],
            },
            Some(1234),
        )
        .await
        .unwrap();
        let pool = p
            .check_pools(
                "k1",
                "u1",
                None,
                Decimal::from_str_exact("0.0000025").unwrap(),
                "req-1",
                Some(1234),
            )
            .await
            .unwrap();
        assert!(pool.breached);
        assert_eq!(pool.reason.as_deref(), Some("pool_limit_exceeded:key"));

        for path in [
            "key-context",
            "model-entry",
            "credential-mint",
            "ledger-append",
            "prompt-log-append",
            "spend-snapshot",
            "model-list",
            "pool-check",
        ] {
            let h = headers_of(&cap, path);
            // BUG-2: X-Request-ID present on every internal call. Model-entry
            // synthesizes its own id (Python parity:
            // `request_id=f"model-entry:{model_label}"`); model-list has no
            // ingress id to propagate either; the rest propagate it.
            if path == "model-entry" || path == "model-list" {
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
            // Batch 3h: SERVICE_JWT_SECRET configured ⇒ the bearer is the
            // short-lived service JWT, not the shared token.
            let bearer = h
                .get("authorization")
                .and_then(|v| v.strip_prefix("Bearer "))
                .unwrap_or_else(|| panic!("BUG-2: {path} missing bearer"));
            let claims = crate::service_auth::verify_service_token(bearer, "test-secret")
                .unwrap_or_else(|_| panic!("{path}: bearer is not a valid service JWT"));
            assert_eq!(claims.sub, "gateway/0.1.0", "{path}");
        }
        // RW-08: the request deadline is propagated as-is, never a hardcoded 50ms.
        assert_eq!(
            headers_of(&cap, "key-context")
                .get("x-deadline-ms")
                .map(String::as_str),
            Some("1234")
        );
        assert_eq!(
            headers_of(&cap, "pool-check")
                .get("x-deadline-ms")
                .map(String::as_str),
            Some("1234")
        );
        assert_eq!(
            headers_of(&cap, "prompt-log-append")
                .get("x-deadline-ms")
                .map(String::as_str),
            Some("1234")
        );
        // The capture payload rides verbatim (owner validates the vocabulary).
        let plog_body = cap
            .hits
            .lock()
            .unwrap()
            .iter()
            .find(|(p, _, _)| p == "prompt-log-append")
            .map(|(_, _, b)| b.clone())
            .unwrap();
        assert_eq!(plog_body, plog);
        // Pool-check body: scope ids, null org, and the estimate as a DECIMAL
        // STRING (a JSON number can over-deny by 1 micro via float conversion).
        let pool_body = cap
            .hits
            .lock()
            .unwrap()
            .iter()
            .find(|(p, _, _)| p == "pool-check")
            .map(|(_, _, b)| b.clone())
            .unwrap();
        assert_eq!(pool_body["key_id"], "k1");
        assert_eq!(pool_body["user_id"], "u1");
        assert_eq!(pool_body["org_id"], serde_json::Value::Null);
        assert!(pool_body["estimated_cost_usd"].is_string());
        assert_eq!(
            pool_body["estimated_cost_usd"],
            serde_json::json!("0.0000025")
        );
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

    /// N-01: credential-mint carries the gateway service identity on every
    /// call — dedicated pin so a future mint call-site refactor cannot drop
    /// §3 headers silently (the generic every-path audit also covers mint).
    #[tokio::test]
    async fn mint_credential_ref_carries_gateway_service_identity() {
        let (base, cap) = mock_internal().await;
        let mut p = ports();
        p.broker = base;
        let cref = p
            .mint_credential_ref(
                "11111111-1111-4111-8111-111111111111",
                "req-mint",
                Some(1234),
            )
            .await
            .unwrap();
        assert_eq!(cref.reference, "vault:s3-cred:abc");
        let h = headers_of(&cap, "credential-mint");
        assert_eq!(
            h.get("x-request-id").map(String::as_str),
            Some("req-mint"),
            "mint must propagate the caller request id"
        );
        assert_eq!(
            h.get("x-service-name").map(String::as_str),
            Some("gateway"),
            "mint must identify as the gateway (allow-list)"
        );
        assert_eq!(
            h.get("x-service-version").map(String::as_str),
            Some("0.1.0"),
            "mint must carry the gateway version"
        );
        assert_eq!(h.get("x-deadline-ms").map(String::as_str), Some("1234"));
        let bearer = h
            .get("authorization")
            .and_then(|v| v.strip_prefix("Bearer "))
            .expect("mint bearer");
        assert_eq!(
            crate::service_auth::verify_service_token(bearer, "test-secret")
                .unwrap()
                .sub,
            "gateway/0.1.0"
        );
        let body = cap
            .hits
            .lock()
            .unwrap()
            .iter()
            .find(|(path, _, _)| path == "credential-mint")
            .map(|(_, _, b)| b.clone())
            .unwrap();
        assert_eq!(
            body.get("provider_id").and_then(|v| v.as_str()),
            Some("11111111-1111-4111-8111-111111111111")
        );
        assert_eq!(
            body.get("request_id").and_then(|v| v.as_str()),
            Some("req-mint")
        );
        assert_eq!(body.get("purpose").and_then(|v| v.as_str()), Some("invoke"));
    }

    /// Batch 3h: one JWT per margin window - two internal calls reuse the
    /// cached token (≤30s of its 60s TTL), and exp never exceeds now+60.
    #[tokio::test]
    async fn service_jwt_is_reused_across_internal_calls() {
        let (base, cap) = mock_internal().await;
        let mut p = ports();
        p.broker = base;
        // Distinct API keys force two server hits (the key-context cache
        // would otherwise absorb the second call).
        p.key_context("tok-1", "req-1", None).await.unwrap();
        p.key_context("tok-2", "req-2", None).await.unwrap();
        let auths: Vec<String> = cap
            .hits
            .lock()
            .unwrap()
            .iter()
            .filter(|(path, _, _)| path == "key-context")
            .map(|(_, h, _)| h.get("authorization").cloned().unwrap())
            .collect();
        assert_eq!(auths.len(), 2);
        assert_eq!(auths[0], auths[1], "cached JWT reused within the margin");
        let claims = crate::service_auth::verify_service_token(
            auths[0].strip_prefix("Bearer ").unwrap(),
            "test-secret",
        )
        .unwrap();
        assert_eq!(claims.sub, "gateway/0.1.0");
        assert!(claims.exp as i64 <= chrono::Utc::now().timestamp() + 60);
    }

    /// Batch 3h regression: no `SERVICE_JWT_SECRET` ⇒ the shared
    /// `INTERNAL_SERVICE_TOKEN` bearer is unchanged.
    #[tokio::test]
    async fn shared_token_fallback_when_service_secret_absent() {
        let (base, cap) = mock_internal().await;
        let mut p = ports();
        p.broker = base;
        p.service_tokens = crate::service_auth::ServiceTokenSource::new("");
        p.key_context("tok", "req-1", None).await.unwrap();
        assert_eq!(
            headers_of(&cap, "key-context")
                .get("authorization")
                .map(String::as_str),
            Some("Bearer internal-test-token")
        );
    }

    /// Batch 3h: secret material never reaches `Debug` output.
    #[test]
    fn debug_never_leaks_service_secrets() {
        let dbg = format!("{:?}", ports());
        assert!(!dbg.contains("test-secret"), "service secret leaked: {dbg}");
        assert!(
            !dbg.contains("internal-test-token"),
            "shared token leaked: {dbg}"
        );
        let cfg = format!("{:?}", ports_config());
        assert!(!cfg.contains("test-secret"), "service secret leaked: {cfg}");
        assert!(
            !cfg.contains("internal-test-token"),
            "shared token leaked: {cfg}"
        );
        // m2: a snapshot URL (even with userinfo/query) never reaches Debug
        // output — presence only, never the value.
        let mut with_url = ports();
        with_url.spend_source = SpendSource::BrokerSnapshot {
            url: "http://user:pass@broker.internal/spend?next=1".into(),
        };
        let dbg = format!("{with_url:?}");
        assert!(
            !dbg.contains("user:pass"),
            "snapshot userinfo leaked: {dbg}"
        );
        assert!(
            !dbg.contains("broker.internal/spend"),
            "snapshot URL leaked: {dbg}"
        );
        let mut cfg_url = ports_config();
        cfg_url.spend_snapshot_url = Some("http://user:pass@broker.internal/spend".into());
        let dbg = format!("{cfg_url:?}");
        assert!(
            !dbg.contains("user:pass"),
            "config URL userinfo leaked: {dbg}"
        );
        assert!(
            !dbg.contains("broker.internal/spend"),
            "config URL leaked: {dbg}"
        );
    }

    /// CALLER RULE: the catalog POST carries the key owner's `user_id` and
    /// exactly the key's own org in `org_ids` (empty for personal keys), and
    /// `provider_type` only when the hint maps to a ProviderType.
    #[tokio::test]
    async fn model_entry_posts_owner_scope_pinned_to_the_key_org() {
        let (base, cap) = mock_internal().await;
        let mut p = ports();
        p.catalog = base;
        p.model_entry(
            Some("OPENAI"),
            "openai/m",
            &ModelEntryScope {
                user_id: "22222222-2222-4222-8222-222222222222".into(),
                org_ids: vec!["33333333-3333-4333-8333-333333333333".into()],
            },
            None,
        )
        .await
        .unwrap();
        p.model_entry(
            None,
            "m",
            &ModelEntryScope {
                user_id: "22222222-2222-4222-8222-222222222222".into(),
                org_ids: vec![],
            },
            None,
        )
        .await
        .unwrap();
        let hits = cap.hits.lock().unwrap();
        let bodies: Vec<serde_json::Value> = hits
            .iter()
            .filter(|(path, _, _)| path == "model-entry")
            .map(|(_, _, body)| body.clone())
            .collect();
        assert_eq!(
            bodies[0],
            serde_json::json!({
                "provider_type": "OPENAI",
                "model": "openai/m",
                "user_id": "22222222-2222-4222-8222-222222222222",
                "org_ids": ["33333333-3333-4333-8333-333333333333"],
            })
        );
        // Personal key: no org pin, and an unknown hint omits provider_type
        // instead of sending a bare label.
        assert_eq!(
            bodies[1],
            serde_json::json!({
                "model": "m",
                "user_id": "22222222-2222-4222-8222-222222222222",
                "org_ids": [],
            })
        );
        assert!(bodies[1].get("provider_type").is_none());
    }

    /// A scoped 404 is a denial oracle, not a catalog miss: no global
    /// fallback entry. Other failures stay best-effort.
    #[tokio::test]
    async fn model_entry_404_denies_instead_of_falling_back() {
        let app = axum::Router::new().route(
            "/internal/v1/model-entry",
            axum::routing::post(|| async { axum::http::StatusCode::NOT_FOUND }),
        );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        tokio::spawn(async move { axum::serve(listener, app).await });
        let mut p = ports();
        p.catalog = format!("http://{addr}");
        let scope = ModelEntryScope {
            user_id: "22222222-2222-4222-8222-222222222222".into(),
            org_ids: vec![],
        };
        let err = p
            .model_entry(Some("OPENAI"), "openai/m", &scope, None)
            .await
            .unwrap_err();
        assert_eq!(err.code, ErrorCode::NotFound);
        assert_eq!(err.status, 404);
        assert!(err.message.contains("model not found"));
        // Transport failure keeps the registered-model fallback (never blocks).
        p.catalog = "http://127.0.0.1:1".into();
        let fallback = p
            .model_entry(Some("OPENAI"), "openai/m", &scope, None)
            .await
            .unwrap();
        assert!(!fallback.priced);
        assert_eq!(fallback.pricing_pin.as_deref(), Some("registered-model"));
    }

    /// Batch 3i: the listing port posts the key owner scope to
    /// `POST /internal/v1/model-list` (`[org_id]` for an org key, `[]` for a
    /// personal one) with §3 headers + deadline, and parses `items` into
    /// `CatalogModel` (`created_at` stays unix seconds).
    #[tokio::test]
    async fn model_list_posts_owner_scope_and_parses_items() {
        let (base, cap) = mock_internal().await;
        let mut p = ports();
        p.catalog = base;
        let org = p
            .list_models(
                &ModelEntryScope {
                    user_id: "22222222-2222-4222-8222-222222222222".into(),
                    org_ids: vec!["33333333-3333-4333-8333-333333333333".into()],
                },
                Some(1234),
            )
            .await
            .unwrap();
        let personal = p
            .list_models(
                &ModelEntryScope {
                    user_id: "22222222-2222-4222-8222-222222222222".into(),
                    org_ids: vec![],
                },
                None,
            )
            .await
            .unwrap();

        // Exact wire body: user_id + org_ids only - the endpoint owns the
        // org-only filter, the gateway never widens the scope.
        let hits = cap.hits.lock().unwrap();
        let bodies: Vec<serde_json::Value> = hits
            .iter()
            .filter(|(path, _, _)| path == "model-list")
            .map(|(_, _, body)| body.clone())
            .collect();
        assert_eq!(
            bodies[0],
            serde_json::json!({
                "user_id": "22222222-2222-4222-8222-222222222222",
                "org_ids": ["33333333-3333-4333-8333-333333333333"],
            })
        );
        assert_eq!(
            bodies[1],
            serde_json::json!({
                "user_id": "22222222-2222-4222-8222-222222222222",
                "org_ids": [],
            })
        );

        // §3 headers + deadline on the listing call.
        drop(hits);
        let h = headers_of(&cap, "model-list");
        assert!(h
            .get("x-request-id")
            .map(|s| !s.is_empty())
            .unwrap_or(false));
        assert_eq!(h.get("x-service-name").map(String::as_str), Some("gateway"));
        assert_eq!(
            h.get("x-service-version").map(String::as_str),
            Some("0.1.0")
        );
        assert_eq!(h.get("x-deadline-ms").map(String::as_str), Some("1234"));
        assert!(h
            .get("authorization")
            .and_then(|v| v.strip_prefix("Bearer "))
            .is_some());

        // Response parsed field-for-field; created_at is unix seconds.
        assert_eq!(org.len(), 2);
        assert_eq!(org[0].provider_id, "11111111-1111-4111-8111-111111111111");
        assert_eq!(org[0].provider_name, "Zeta");
        assert_eq!(org[0].model_row_id, "22222222-2222-4222-8222-222222222222");
        assert_eq!(org[0].model_id, "z-model");
        assert_eq!(org[0].name, "Zed");
        assert_eq!(org[0].created_at, Some(1_700_000_000));
        assert_eq!(org[1].provider_name, "Alpha");
        assert_eq!(org[1].created_at, Some(0));
        assert_eq!(personal.len(), 2);
    }

    /// Listing failures are Err (503 MODEL_UNAVAILABLE): `/v1/models` surfaces
    /// the 503 and `/v1/me` omits the fields - never a fabricated empty list.
    #[tokio::test]
    async fn model_list_failures_are_errors_never_empty_lists() {
        let app = axum::Router::new().route(
            "/internal/v1/model-list",
            axum::routing::post(|| async {
                (axum::http::StatusCode::INTERNAL_SERVER_ERROR, "boom")
            }),
        );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        tokio::spawn(async move { axum::serve(listener, app).await });
        let mut p = ports();
        p.catalog = format!("http://{addr}");
        let scope = ModelEntryScope {
            user_id: "22222222-2222-4222-8222-222222222222".into(),
            org_ids: vec![],
        };
        let err = p.list_models(&scope, None).await.unwrap_err();
        assert_eq!(err.status, 503);
        assert_eq!(err.code, ErrorCode::ModelUnavailable);
        // Transport failure is the same Err, never Ok(vec![]).
        p.catalog = "http://127.0.0.1:1".into();
        assert!(p.list_models(&scope, None).await.is_err());
    }

    fn guardrail_call(stage: &str) -> crate::guardrails::GuardrailCall {
        crate::guardrails::GuardrailCall {
            stage: stage.into(),
            text: "scan me".into(),
            action_text: Some("tool_call:run".into()),
            user_id: Some("11111111-1111-4111-8111-111111111111".into()),
            provider_id: Some("22222222-2222-4222-8222-222222222222".into()),
            model_id: Some("33333333-3333-4333-8333-333333333333".into()),
            api_key_id: Some("44444444-4444-4444-8444-444444444444".into()),
            source: "external".into(),
            endpoint: Some("chat".into()),
            request_id: Some("req-1".into()),
            allow_block: true,
            deadline_ms: Some(1234),
            ..Default::default()
        }
    }

    fn guardrail_body(cap: &Capture) -> serde_json::Value {
        cap.hits
            .lock()
            .unwrap()
            .iter()
            .find(|(p, _, _)| p == "guardrail-eval")
            .map(|(_, _, b)| b.clone())
            .unwrap()
    }

    /// S4 guardrail-eval seam: §3 headers (X-Request-ID required by the
    /// endpoint), deadline clamp, and the GuardrailEvalRequest metadata.
    #[tokio::test]
    async fn guardrail_eval_carries_contract_metadata_and_section3_headers() {
        use crate::guardrails::RemoteEvaluator;
        let (base, cap) = mock_internal().await;
        let mut p = ports();
        p.catalog = base;

        let out = p.evaluate(&guardrail_call("pre")).await.unwrap();
        assert_eq!(out.action(), "blocked");
        assert_eq!(out.blocked_message(), "guardrail_blocked: pii-block: pii");

        let h = headers_of(&cap, "guardrail-eval");
        assert_eq!(h.get("x-request-id").map(String::as_str), Some("req-1"));
        assert_eq!(h.get("x-deadline-ms").map(String::as_str), Some("1234"));
        assert_eq!(h.get("x-service-name").map(String::as_str), Some("gateway"));
        assert_eq!(
            h.get("x-service-version").map(String::as_str),
            Some("0.1.0")
        );
        let bearer = h
            .get("authorization")
            .and_then(|v| v.strip_prefix("Bearer "))
            .expect("guardrail bearer");
        assert_eq!(
            crate::service_auth::verify_service_token(bearer, "test-secret")
                .unwrap()
                .sub,
            "gateway/0.1.0"
        );

        let body = guardrail_body(&cap);
        assert_eq!(body["stage"], "pre");
        assert_eq!(body["text"], "scan me");
        assert_eq!(body["action_text"], "tool_call:run");
        assert_eq!(body["user_id"], "11111111-1111-4111-8111-111111111111");
        assert_eq!(body["provider_id"], "22222222-2222-4222-8222-222222222222");
        assert_eq!(body["model_id"], "33333333-3333-4333-8333-333333333333");
        assert_eq!(body["api_key_id"], "44444444-4444-4444-8444-444444444444");
        assert_eq!(body["source"], "external");
        assert_eq!(body["endpoint"], "chat");
        assert_eq!(body["request_id"], "req-1");
        // Pre omits allow_block (`_http_guardrail` only passes it post).
        assert!(body.get("allow_block").is_none());
    }

    #[tokio::test]
    async fn guardrail_eval_post_carries_allow_block() {
        use crate::guardrails::RemoteEvaluator;
        let (base, cap) = mock_internal().await;
        let mut p = ports();
        p.catalog = base;
        p.evaluate(&guardrail_call("post")).await.unwrap();
        let body = guardrail_body(&cap);
        assert_eq!(body["stage"], "post");
        assert_eq!(body["allow_block"], true);
    }

    #[tokio::test]
    async fn guardrail_eval_failures_are_errors_never_fake_verdicts() {
        use crate::guardrails::RemoteEvaluator;
        let app = axum::Router::new().route(
            "/internal/v1/guardrail-eval",
            axum::routing::post(|| async {
                (axum::http::StatusCode::INTERNAL_SERVER_ERROR, "boom")
            }),
        );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        tokio::spawn(async move { axum::serve(listener, app).await });
        let mut p = ports();
        p.catalog = format!("http://{addr}");
        assert!(p.evaluate(&guardrail_call("pre")).await.is_err());
        p.catalog = "http://127.0.0.1:1".into();
        assert!(p.evaluate(&guardrail_call("pre")).await.is_err());
    }

    #[tokio::test]
    async fn prompt_log_failures_are_errors_never_silent_success() {
        // Fail-open lives at the CALLER; the port must report 5xx/transport
        // as Err so the warning is truthful (never a fabricated Ok).
        let app = axum::Router::new().route(
            "/internal/v1/prompt-log-append",
            axum::routing::post(|| async {
                (axum::http::StatusCode::INTERNAL_SERVER_ERROR, "boom")
            }),
        );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        tokio::spawn(async move { axum::serve(listener, app).await });
        let mut p = ports();
        p.catalog = format!("http://{addr}");
        let err = p
            .prompt_log_append("req-1", &serde_json::json!({"request_id": "req-1"}), None)
            .await
            .unwrap_err();
        assert_eq!(err.status, 503);
        assert_eq!(err.code, ErrorCode::DatabaseError);
        // Transport failure is the same Err, never a panic.
        p.catalog = "http://127.0.0.1:1".into();
        assert!(p
            .prompt_log_append("req-1", &serde_json::json!({"request_id": "req-1"}), None)
            .await
            .is_err());
    }

    /// Fan-out routing: each target goes to its owner's base URL, and the
    /// envelope carries the matching `target` string. The other owner is dead,
    /// so a mis-route fails the call instead of passing silently.
    #[tokio::test]
    async fn ledger_targets_route_to_their_owner() {
        let (base, cap) = mock_internal().await;
        let mut p = ports();
        p.broker = base.clone();
        p.catalog = "http://127.0.0.1:1".into();
        p.ledger_append(
            LedgerTarget::ApiRequestLogs,
            "req-a",
            &serde_json::json!({}),
            None,
        )
        .await
        .unwrap();
        p.broker = "http://127.0.0.1:1".into();
        p.catalog = base;
        p.ledger_append(
            LedgerTarget::RequestLogs,
            "req-b",
            &serde_json::json!({}),
            None,
        )
        .await
        .unwrap();
        let hits = cap.hits.lock().unwrap();
        let targets: Vec<&str> = hits
            .iter()
            .filter(|(path, _, _)| path == "ledger-append")
            .filter_map(|(_, _, body)| body.get("target").and_then(|v| v.as_str()))
            .collect();
        assert_eq!(targets, ["api_request_logs", "request_logs"]);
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
            .ledger_append(
                LedgerTarget::ApiRequestLogs,
                "r1",
                &serde_json::json!({}),
                None,
            )
            .await
            .unwrap_err();
        assert_eq!(err.status, 503);
        assert_eq!(err.code, ErrorCode::DatabaseError);

        // Mint against unreachable broker → 503 (fail closed, never unbacked).
        p.broker = "http://127.0.0.1:1".into();
        let err = p
            .mint_credential_ref("11111111-1111-4111-8111-111111111111", "r1", None)
            .await
            .unwrap_err();
        assert_eq!(err.status, 503);
        let _ = base;
    }

    /// W1 QA pin: a whitespace-only bearer short-circuits locally to 401
    /// with zero network hits (never a hash lookup on the wire).
    #[tokio::test]
    async fn whitespace_bearer_short_circuits_with_zero_network_hits() {
        let (base, cap) = mock_internal().await;
        let mut p = ports();
        p.broker = base;
        let err = p.key_context("   ", "req-1", None).await.unwrap_err();
        assert_eq!(err.status, 401);
        assert!(
            cap.hits.lock().unwrap().is_empty(),
            "whitespace bearer must short-circuit before any network call"
        );
    }

    /// W1 QA pin: a blank ledger envelope id fails closed 503 with zero
    /// network hits (it can never match the required X-Request-ID header).
    #[tokio::test]
    async fn blank_ledger_request_id_fails_closed_without_network() {
        let (base, cap) = mock_internal().await;
        let mut p = ports();
        p.broker = base.clone();
        p.catalog = base;
        for target in [LedgerTarget::ApiRequestLogs, LedgerTarget::RequestLogs] {
            let err = p
                .ledger_append(target, "", &serde_json::json!({}), None)
                .await
                .unwrap_err();
            assert_eq!(err.status, 503);
            assert_eq!(err.code, ErrorCode::DatabaseError);
        }
        assert!(
            cap.hits.lock().unwrap().is_empty(),
            "blank ledger request_id must not reach the network"
        );
    }

    /// W1 QA pin: a blank prompt-log request id fails 503 with zero network
    /// hits (local guard mirrors the server shape rule, not a header match:
    /// post_prompt_log_append takes no X-Request-ID header — an empty
    /// request_id fails shape validation server-side, min_length → 422 → 503).
    #[tokio::test]
    async fn blank_prompt_log_request_id_fails_without_network() {
        let (base, cap) = mock_internal().await;
        let mut p = ports();
        p.catalog = base;
        let err = p
            .prompt_log_append("", &serde_json::json!({"request_id": ""}), None)
            .await
            .unwrap_err();
        assert_eq!(err.status, 503);
        assert_eq!(err.code, ErrorCode::DatabaseError);
        assert!(
            cap.hits.lock().unwrap().is_empty(),
            "blank prompt-log request_id must not reach the network"
        );
    }

    /// W1 QA pin: a 200 with stored=false (policy-disabled workspace) is
    /// still Ok — never a retry. Fail-open lives at the caller by design.
    #[tokio::test]
    async fn prompt_log_stored_false_is_ok_without_retry() {
        use std::sync::atomic::{AtomicUsize, Ordering};
        let hits = Arc::new(AtomicUsize::new(0));
        let counter = hits.clone();
        let app = axum::Router::new().route(
            "/internal/v1/prompt-log-append",
            axum::routing::post(move || {
                let counter = counter.clone();
                async move {
                    counter.fetch_add(1, Ordering::SeqCst);
                    axum::Json(serde_json::json!({
                        "ok": true, "request_id": "req-1",
                        "generation_id": None::<String>, "id": None::<String>,
                        "deduped": false, "stored": false,
                    }))
                }
            }),
        );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        tokio::spawn(async move { axum::serve(listener, app).await });
        let mut p = ports();
        p.catalog = format!("http://{addr}");
        p.prompt_log_append("req-1", &serde_json::json!({"request_id": "req-1"}), None)
            .await
            .unwrap();
        assert_eq!(
            hits.load(Ordering::SeqCst),
            1,
            "stored=false must not retry"
        );
    }

    #[tokio::test]
    async fn pool_check_failures_are_errors_never_faked_breaches() {
        // 5xx and transport failures surface as Err; the gate maps Err to
        // "no breach" (fail-open), so the port itself must never invent one.
        let app = axum::Router::new().route(
            "/internal/v1/pool-check",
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
            .check_pools("k", "u", None, Decimal::ZERO, "r", None)
            .await
            .unwrap_err();
        assert_eq!(err.status, 503);
        assert_eq!(err.code, ErrorCode::DatabaseError);
        p.broker = "http://127.0.0.1:1".into();
        let err = p
            .check_pools("k", "u", None, Decimal::ZERO, "r", None)
            .await
            .unwrap_err();
        assert_eq!(err.status, 503);
    }

    #[tokio::test]
    async fn fallback_spend_missing_counter_is_zero() {
        let cache = crate::store::MemoryCache::new();
        let spent = fallback_spend(&cache, "spend:missing").await.unwrap();
        assert_eq!(spent, Decimal::ZERO);
    }

    #[tokio::test]
    async fn fallback_spend_reads_micros_as_usd() {
        let cache = crate::store::MemoryCache::new();
        cache.set("spend:k", "250000", None).await;
        let spent = fallback_spend(&cache, "spend:k").await.unwrap();
        assert_eq!(spent, Decimal::from_str_exact("0.25").unwrap());
    }

    #[tokio::test]
    async fn fallback_spend_corrupt_counter_is_503() {
        let cache = crate::store::MemoryCache::new();
        cache.set("spend:bad", "not-a-number", None).await;
        let err = fallback_spend(&cache, "spend:bad").await.unwrap_err();
        assert_eq!(err.status, 503);
        assert_eq!(err.code, ErrorCode::DatabaseError);
    }

    /// Raw-only wrapper: the old parsed `read_many` reports the corrupt value
    /// as missing and `get` simulates an outage onset at a second read. The
    /// counter pins that `fallback_spend` never takes that second read.
    #[derive(Clone)]
    struct RawOnlyCache {
        raw: Option<Vec<Option<String>>>,
        gets: Arc<std::sync::atomic::AtomicUsize>,
    }

    #[async_trait::async_trait]
    impl Cache for RawOnlyCache {
        async fn get(&self, _: &str) -> Option<String> {
            self.gets.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
            None
        }
        async fn getdel(&self, _: &str) -> Option<String> {
            None
        }
        async fn incr_by(&self, _: &str, _: i64, _: Option<u64>) -> Option<i64> {
            None
        }
        async fn incr_many(&self, _: &[(String, i64, Option<u64>)]) -> Option<Vec<Option<i64>>> {
            None
        }
        async fn read_many(&self, keys: &[String]) -> Option<Vec<Option<i64>>> {
            // Old parsed read: corrupt raw looks like an unparsable/missing entry.
            Some(vec![None; keys.len()])
        }
        async fn read_many_raw(&self, _: &[String]) -> Option<Vec<Option<String>>> {
            self.raw.clone()
        }
        async fn set_many_zero(&self, _: &[String]) {}
        async fn set_nx(&self, _: &str, _: &str, _: u64) -> Option<bool> {
            None
        }
        async fn set(&self, _: &str, _: &str, _: Option<u64>) {}
        async fn set_keep_ttl(&self, _: &str, _: &str) {}
        async fn del(&self, _: &str) {}
        async fn ping(&self) -> bool {
            false
        }
    }

    #[tokio::test]
    async fn fallback_spend_corrupt_counter_never_does_a_second_read() {
        let cache = RawOnlyCache {
            raw: Some(vec![Some("not-an-int".into())]),
            gets: Arc::new(std::sync::atomic::AtomicUsize::new(0)),
        };
        let err = fallback_spend(&cache, "spend:bad").await.unwrap_err();
        assert_eq!(err.status, 503);
        assert_eq!(err.code, ErrorCode::DatabaseError);
        assert_eq!(
            cache.gets.load(std::sync::atomic::Ordering::SeqCst),
            0,
            "fallback_spend must not issue a second read after MGET"
        );
    }

    #[tokio::test]
    async fn fallback_spend_raw_outage_is_503_with_one_read() {
        let cache = RawOnlyCache {
            raw: None,
            gets: Arc::new(std::sync::atomic::AtomicUsize::new(0)),
        };
        let err = fallback_spend(&cache, "spend:k").await.unwrap_err();
        assert_eq!(err.status, 503);
        assert_eq!(err.code, ErrorCode::DatabaseError);
        assert_eq!(
            cache.gets.load(std::sync::atomic::Ordering::SeqCst),
            0,
            "outage must not fall through to get"
        );
    }

    async fn spend_snapshot_ports(status: axum::http::StatusCode, body: &'static str) -> HttpPorts {
        let app = axum::Router::new().route(
            "/internal/v1/spend-snapshot",
            axum::routing::get(move || async move { (status, body) }),
        );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        tokio::spawn(async move { axum::serve(listener, app).await });
        let mut p = ports();
        p.spend_source = SpendSource::BrokerSnapshot {
            url: format!("http://{addr}/internal/v1/spend-snapshot"),
        };
        p
    }

    #[tokio::test]
    async fn broker_spend_snapshot_polarity_is_preserved() {
        let ctx = KeyContext::default();
        let p = spend_snapshot_ports(axum::http::StatusCode::OK, r#"{"spent_usd":"0"}"#).await;
        assert_eq!(p.spend_since(&ctx, "r", None).await.unwrap(), Decimal::ZERO);
        let p = spend_snapshot_ports(axum::http::StatusCode::OK, r#"{"spent_usd":"1.25"}"#).await;
        assert_eq!(
            p.spend_since(&ctx, "r", None).await.unwrap(),
            Decimal::from_str_exact("1.25").unwrap()
        );
        let p = spend_snapshot_ports(axum::http::StatusCode::INTERNAL_SERVER_ERROR, "boom").await;
        let err = p.spend_since(&ctx, "r", None).await.unwrap_err();
        assert_eq!(err.status, 503);
        assert_eq!(err.code, ErrorCode::DatabaseError);
        let p = spend_snapshot_ports(axum::http::StatusCode::OK, r#"{"spent_usd":123}"#).await;
        let err = p.spend_since(&ctx, "r", None).await.unwrap_err();
        assert_eq!(err.status, 503);
        assert_eq!(err.code, ErrorCode::DatabaseError);
        let p = spend_snapshot_ports(axum::http::StatusCode::OK, "not json").await;
        assert_eq!(
            p.spend_since(&ctx, "r", None).await.unwrap_err().status,
            503
        );
    }

    #[tokio::test]
    async fn org_cap_comes_from_the_key_context() {
        let p = ports();
        let capped = KeyContext {
            org_id: Some("o1".into()),
            org_max_spend_usd: Some(Decimal::from_str_exact("25.5").unwrap()),
            ..Default::default()
        };
        assert_eq!(
            p.org_cap_usd(&capped).await.unwrap(),
            Some(Decimal::from_str_exact("25.5").unwrap())
        );
        // Personal key: platform-workspace sends null -> no cap.
        assert_eq!(p.org_cap_usd(&KeyContext::default()).await.unwrap(), None);
    }
}

#[cfg(test)]
mod timeout_and_masking_tests {
    use super::*;
    use crate::providers::KeyContextProvider;
    use axum::http::StatusCode;

    async fn mock_status(status: StatusCode, body: &'static str) -> String {
        let app = axum::Router::new().route(
            "/internal/v1/key-context",
            axum::routing::post(move || async move { (status, body) }),
        );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        tokio::spawn(async move { axum::serve(listener, app).await });
        format!("http://{addr}")
    }

    fn ports_at(broker: String) -> HttpPorts {
        HttpPorts::new(HttpPortsConfig {
            invoke: "http://invoke".into(),
            broker,
            catalog: "http://catalog".into(),
            valkey: crate::store::ValkeyCache::new("redis://127.0.0.1:1/0", false).unwrap(),
            spend_snapshot_url: None,
            service_identity: "gateway/0.1.0".into(),
            service_secret: "s".into(),
            internal_token: "tok".into(),
            internal_timeout_ms: DEFAULT_INTERNAL_TIMEOUT_MS,
        })
    }

    #[tokio::test]
    async fn key_context_masks_only_invalid_credentials() {
        // Valid context → Ok.
        let p = ports_at(
            mock_status(
                StatusCode::OK,
                r#"{"key_id":"k1","user_id":"u1","enabled":true}"#,
            )
            .await,
        );
        assert_eq!(p.key_context("tok", "r", None).await.unwrap().key_id, "k1");
        // Miss (200 null) → 401.
        let p = ports_at(mock_status(StatusCode::OK, "null").await);
        assert_eq!(
            p.key_context("tok", "r", None).await.unwrap_err().status,
            401
        );
        // 404 → 401: key existence never leaks past authentication.
        let p = ports_at(mock_status(StatusCode::NOT_FOUND, "{}").await);
        assert_eq!(
            p.key_context("tok", "r", None).await.unwrap_err().status,
            401
        );
        // 5xx → 503, never masked as an invalid key.
        let p = ports_at(mock_status(StatusCode::INTERNAL_SERVER_ERROR, "boom").await);
        assert_eq!(
            p.key_context("tok", "r", None).await.unwrap_err().status,
            503
        );
        // Transport failure → 503.
        let p = ports_at("http://127.0.0.1:1".into());
        assert_eq!(
            p.key_context("tok", "r", None).await.unwrap_err().status,
            503
        );
    }

    #[tokio::test]
    async fn internal_call_deadline_clamps_the_50s_default() {
        // Accepts the connection, never answers: only the clamped deadline
        // can end this quickly.
        let app = axum::Router::new().route(
            "/internal/v1/key-context",
            axum::routing::post(|| async {
                futures::future::pending::<()>().await;
            }),
        );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        tokio::spawn(async move { axum::serve(listener, app).await });
        let p = ports_at(format!("http://{addr}"));
        let started = std::time::Instant::now();
        let err = p.key_context("tok", "r", Some(100)).await.unwrap_err();
        assert_eq!(err.status, 503);
        assert!(
            started.elapsed() < std::time::Duration::from_secs(5),
            "deadline clamps the 50s default (elapsed {:?})",
            started.elapsed()
        );
        // No deadline → the 50s default applies; the clamp helper proves it.
        assert_eq!(
            p.call_timeout(None),
            std::time::Duration::from_millis(DEFAULT_INTERNAL_TIMEOUT_MS)
        );
        assert_eq!(
            p.call_timeout(Some(100)),
            std::time::Duration::from_millis(100)
        );
    }
}
