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
        Accounting, AccountingFinalizeRequest, AccountingFinalizeResult, AccountingHold,
        AccountingRefundRequest, AccountingReserveRequest, AccountingSnapshotRequest,
        AccountingSnapshotResult, CatalogModel, KeyContext, ModelCatalog, ModelEntry,
        ModelEntryScope, PromptLogSink,
    },
    routes::PolicySource,
    service_auth::ServiceTokenSource,
    store::{Cache, CacheRead, MemoryCache, ValkeyCache},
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

/// Backing store for key-context security state (revocation tombstones and
/// platform-context cache invalidation). Production uses the configured
/// Valkey; tests may inject a `MemoryCache` via
/// [`HttpPorts::with_key_state_cache`].
#[derive(Clone, Debug)]
pub enum KeyStateCache {
    Valkey(ValkeyCache),
    Memory(MemoryCache),
}

impl From<ValkeyCache> for KeyStateCache {
    fn from(cache: ValkeyCache) -> Self {
        Self::Valkey(cache)
    }
}

impl From<MemoryCache> for KeyStateCache {
    fn from(cache: MemoryCache) -> Self {
        Self::Memory(cache)
    }
}

impl KeyStateCache {
    async fn lookup(&self, key: &str) -> CacheRead {
        match self {
            Self::Valkey(cache) => cache.get_checked(key).await,
            Self::Memory(cache) => cache.get_checked(key).await,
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
    /// Valkey-backed tombstone / platform-cache invalidation checks.
    pub key_state: KeyStateCache,
    pub service_identity: String,
    /// Default unary internal-call timeout (ms); request deadline clamps it.
    pub internal_timeout_ms: u64,
    /// Remote guardrail-evaluator call timeout (ms); clamped by the internal
    /// call timeout and the request deadline.
    pub evaluator_timeout_ms: u64,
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
    pub evaluator_timeout_ms: u64,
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
            .field("service_identity", &self.service_identity)
            .field("internal_timeout_ms", &self.internal_timeout_ms)
            .field("evaluator_timeout_ms", &self.evaluator_timeout_ms)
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
            .field("evaluator_timeout_ms", &self.evaluator_timeout_ms)
            .finish()
    }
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
            evaluator_timeout_ms,
        } = cfg;
        // Canonical accounting owns money + snapshot authority now
        // (`/internal/v1/accounting/*` on the platform-workspace base). The
        // legacy SPEND_SNAPSHOT_URL knob is accepted for config compatibility
        // but never used as a Valkey money fallback; never echo its value.
        if spend_snapshot_url
            .as_deref()
            .map(str::trim)
            .is_some_and(|u| !u.is_empty())
        {
            tracing::info!(
                "SPEND_SNAPSHOT_URL configured: spend reads use canonical /internal/v1/accounting/snapshot"
            );
        }
        let service_tokens = ServiceTokenSource::new(&service_secret);
        Self {
            client: reqwest::Client::new(),
            broker: broker.trim_end_matches('/').into(),
            catalog: catalog.trim_end_matches('/').into(),
            invoke: ReqwestUpstream::new(&invoke, &internal_token)
                .with_service_tokens(service_tokens.clone()),
            key_cache: MemoryCache::new(),
            key_state: KeyStateCache::Valkey(valkey),
            service_identity,
            internal_timeout_ms,
            evaluator_timeout_ms,
            service_tokens,
            internal_token,
        }
    }

    /// Inject a key-state cache (revocation tombstones / platform context
    /// invalidation) for tests or embedded setups.
    pub fn with_key_state_cache(mut self, cache: impl Into<KeyStateCache>) -> Self {
        self.key_state = cache.into();
        self
    }

    /// Unary internal-call timeout: 50s default, clamped by the request
    /// deadline when the caller knows it.
    fn call_timeout(&self, request_deadline_ms: Option<u64>) -> std::time::Duration {
        crate::config::clamp_internal_timeout(self.internal_timeout_ms, request_deadline_ms)
    }

    /// Remote guardrail-evaluator timeout: min(EVALUATOR_TIMEOUT_MS, internal
    /// call timeout, request deadline).
    fn evaluator_timeout(&self, request_deadline_ms: Option<u64>) -> std::time::Duration {
        crate::config::clamp_evaluator_timeout(
            self.evaluator_timeout_ms,
            self.internal_timeout_ms,
            request_deadline_ms,
        )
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

    async fn clear_cached_context(&self, cache_key: &str) {
        self.key_cache.del(cache_key).await;
        self.key_cache.del(&platform_version_key(cache_key)).await;
    }

    /// Record a fingerprint of the platform-workspace Valkey context entry
    /// alongside the local cached context. A later delete/change by the
    /// platform (policy/IP/model/owner update invalidates `tollma:apikey:*`)
    /// marks the local entry stale so the next hit refreshes via the broker.
    /// Absence is captured as a sentinel so cache-disabled/test setups keep
    /// working while a later re-population still triggers a refresh.
    async fn record_platform_context_baseline(&self, cache_key: &str, key_hash: &str) {
        match self.key_state.lookup(&platform_context_key(key_hash)).await {
            CacheRead::Present(value) => {
                self.key_cache
                    .set(
                        &platform_version_key(cache_key),
                        &sha256_hex(&value),
                        Some(30),
                    )
                    .await;
            }
            CacheRead::Missing => {
                self.key_cache
                    .set(
                        &platform_version_key(cache_key),
                        PLATFORM_CONTEXT_ABSENT,
                        Some(30),
                    )
                    .await;
            }
            CacheRead::Unavailable => {
                // Leave no baseline; tombstone checks still fail closed when
                // the store is unreadable.
                self.key_cache.del(&platform_version_key(cache_key)).await;
            }
        }
    }

    /// Validate a local key-context cache hit against Valkey:
    /// 1. revocation tombstone (`tollma:keytomb:<hash>`) always wins;
    /// 2. platform context invalidation/version (`tollma:apikey:<hash>`) if
    ///    a baseline was captured when the local entry was stored.
    async fn check_cached_context(&self, cache_key: &str, key_hash: &str) -> CachedContextStatus {
        match self.key_state.lookup(&tombstone_key(key_hash)).await {
            CacheRead::Present(_) => return CachedContextStatus::Revoked,
            CacheRead::Unavailable => return CachedContextStatus::Unavailable,
            CacheRead::Missing => {}
        }
        if let Some(baseline) = self.key_cache.get(&platform_version_key(cache_key)).await {
            match self.key_state.lookup(&platform_context_key(key_hash)).await {
                CacheRead::Present(current) => {
                    if baseline == PLATFORM_CONTEXT_ABSENT || sha256_hex(&current) != baseline {
                        return CachedContextStatus::Stale;
                    }
                }
                CacheRead::Missing => {
                    if baseline != PLATFORM_CONTEXT_ABSENT {
                        return CachedContextStatus::Stale;
                    }
                }
                CacheRead::Unavailable => return CachedContextStatus::Unavailable,
            }
        }
        CachedContextStatus::Fresh
    }
}

fn hex_encode(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

fn sha256_hex(input: &str) -> String {
    let mut h = Sha256::new();
    h.update(input.as_bytes());
    hex_encode(&h.finalize())
}

/// sha256 hex of the raw bearer — the broker key-hash form
/// (`services/clients/platform.py::_http_authenticate`). Raw secrets never move.
fn key_hash(bearer: &str) -> String {
    // Python `hash_key(raw)` strips surrounding whitespace.
    sha256_hex(bearer.trim())
}

/// Platform-workspace key revocation tombstone (`services/cache/keys.py::key_tombstone`).
fn tombstone_key(key_hash: &str) -> String {
    format!("tollma:keytomb:{key_hash}")
}

/// Platform-workspace compiled key-context cache key
/// (`services/api_keys/keys.py::_cache_key`). Deleted on key/policy updates.
fn platform_context_key(key_hash: &str) -> String {
    format!("tollma:apikey:{key_hash}")
}

fn platform_version_key(cache_key: &str) -> String {
    format!("{cache_key}:platform-version")
}

const PLATFORM_CONTEXT_ABSENT: &str = "-";

enum CachedContextStatus {
    Fresh,
    Stale,
    Revoked,
    Unavailable,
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
        let raw_key_hash = key_hash(bearer);
        // A cached hit (30s TTL, see `cache_insert`) is validated against
        // Valkey tombstone/invalidation state before being served: revoked
        // keys are rejected immediately (401), stale policy entries refresh
        // via the broker, and an unreadable tombstone store fails closed
        // (503) rather than serving a possibly revoked cached context.
        if let Some(hit) = self.key_cache.get(&cache_key).await {
            if let Ok(ctx) = serde_json::from_str::<KeyContext>(&hit) {
                match self.check_cached_context(&cache_key, &raw_key_hash).await {
                    CachedContextStatus::Fresh => return Ok(ctx),
                    CachedContextStatus::Revoked => {
                        self.clear_cached_context(&cache_key).await;
                        return Err(AppError::unauthenticated("api key not found"));
                    }
                    CachedContextStatus::Stale => {
                        self.clear_cached_context(&cache_key).await;
                    }
                    CachedContextStatus::Unavailable => {
                        return Err(AppError::new(
                            ErrorCode::DatabaseError,
                            503,
                            "key resolution unavailable",
                        ));
                    }
                }
            } else {
                self.clear_cached_context(&cache_key).await;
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
            .json(&serde_json::json!({"key_hash": raw_key_hash}))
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
        self.record_platform_context_baseline(&cache_key, &raw_key_hash)
            .await;
        Ok(ctx)
    }
}

/// Map a canonical accounting HTTP failure onto the Rust error taxonomy,
/// preserving status/code/message and `Retry-After` when the backend sent one.
fn accounting_http_error(
    status: reqwest::StatusCode,
    retry_after: Option<u64>,
    text: &str,
    fallback_message: &str,
) -> AppError {
    let parsed = serde_json::from_str::<serde_json::Value>(text).ok();
    let backend_message = parsed
        .as_ref()
        .and_then(|v| v.get("error"))
        .and_then(|e| e.get("message"))
        .and_then(|m| m.as_str())
        .filter(|s| !s.trim().is_empty())
        .map(str::to_string);
    let backend_code = parsed
        .as_ref()
        .and_then(|v| v.get("error"))
        .and_then(|e| e.get("code"))
        .and_then(|c| c.as_str());
    let message = backend_message.unwrap_or_else(|| fallback_message.to_string());
    let mut err = match status.as_u16() {
        403 => AppError::forbidden(message),
        404 => AppError::not_found(message),
        409 => AppError::conflict(message),
        422 => AppError::validation(message),
        429 => AppError::new(ErrorCode::RateLimited, 429, message),
        500..=599 => AppError::new(ErrorCode::DatabaseError, 503, message),
        401 => AppError::unauthenticated(message),
        _ => AppError::new(ErrorCode::DatabaseError, 503, message),
    };
    if let Some(code) = backend_code {
        if let Ok(c) = serde_json::from_value::<ErrorCode>(serde_json::Value::String(code.into())) {
            err.code = c;
        }
    }
    if status.as_u16() >= 500 {
        // Accounting/DB outage is fail-closed 503 DATABASE_ERROR, never a
        // provider-signal passthrough.
        err.status = 503;
        err.code = ErrorCode::DatabaseError;
    }
    if let Some(secs) = retry_after {
        err.retry_after = Some(secs);
    }
    err
}

fn retry_after_header(resp: &reqwest::Response) -> Option<u64> {
    resp.headers()
        .get(reqwest::header::RETRY_AFTER)
        .and_then(|v| v.to_str().ok())
        .and_then(|s| s.trim().parse::<u64>().ok())
}

fn parse_accounting_json<T: serde::de::DeserializeOwned>(
    status: reqwest::StatusCode,
    retry_after: Option<u64>,
    text: &str,
    fallback_message: &str,
) -> Result<T, AppError> {
    if !status.is_success() {
        return Err(accounting_http_error(
            status,
            retry_after,
            text,
            fallback_message,
        ));
    }
    serde_json::from_str::<T>(text).map_err(|_| {
        AppError::new(
            ErrorCode::DatabaseError,
            503,
            "accounting response malformed",
        )
    })
}

impl HttpPorts {
    async fn accounting_post(
        &self,
        path: &str,
        request_id: &str,
        deadline_ms: Option<u64>,
        body: &serde_json::Value,
        fallback_message: &str,
    ) -> Result<(reqwest::StatusCode, Option<u64>, String), AppError> {
        // Fail-closed local guard: a blank request id can never satisfy the
        // required X-Request-ID header; zero network I/O.
        if request_id.trim().is_empty() {
            return Err(AppError::new(
                ErrorCode::DatabaseError,
                503,
                fallback_message,
            ));
        }
        let resp = self
            .apply_headers(
                self.client
                    .post(format!("{}/internal/v1/accounting/{path}", self.broker))
                    .timeout(self.call_timeout(deadline_ms)),
                request_id,
                deadline_ms,
            )?
            .json(body)
            .send()
            .await
            .map_err(|_| AppError::new(ErrorCode::DatabaseError, 503, fallback_message))?;
        let status = resp.status();
        let retry_after = retry_after_header(&resp);
        let text = resp.text().await.unwrap_or_default();
        Ok((status, retry_after, text))
    }
}

#[async_trait]
impl Accounting for HttpPorts {
    async fn reserve(&self, req: &AccountingReserveRequest) -> Result<AccountingHold, AppError> {
        let fail_msg = "accounting reserve unavailable";
        if req.request_id.trim().is_empty() {
            return Err(AppError::new(ErrorCode::DatabaseError, 503, fail_msg));
        }
        if req.estimated_tokens < 0
            || req.estimated_cost_usd.is_some_and(|c| c < Decimal::ZERO)
            || req.estimated_micros.is_some_and(|m| m < 0)
            || req.ttl_seconds == Some(0)
        {
            return Err(AppError::validation("invalid accounting reserve"));
        }
        let has_scope = [
            req.user_id.as_deref(),
            req.organization_id.as_deref(),
            req.api_key_id.as_deref(),
            req.agent_run_id.as_deref(),
            req.run_id.as_deref(),
        ]
        .into_iter()
        .flatten()
        .any(|s| !s.trim().is_empty());
        if !has_scope {
            return Err(AppError::validation("accounting reserve requires a scope"));
        }
        let (status, retry_after, text) = self
            .accounting_post(
                "reserve",
                &req.request_id,
                req.deadline_ms,
                &req.to_wire(),
                fail_msg,
            )
            .await?;
        let hold: AccountingHold = parse_accounting_json(status, retry_after, &text, fail_msg)?;
        if hold.status.trim().is_empty()
            || hold
                .hold_id
                .as_deref()
                .map(str::trim)
                .unwrap_or("")
                .is_empty()
        {
            return Err(AppError::new(
                ErrorCode::DatabaseError,
                503,
                "accounting reserve response malformed",
            ));
        }
        Ok(hold)
    }

    async fn finalize(
        &self,
        req: &AccountingFinalizeRequest,
    ) -> Result<AccountingFinalizeResult, AppError> {
        let fail_msg = "accounting finalize unavailable";
        if req.request_id.trim().is_empty() {
            return Err(AppError::new(ErrorCode::DatabaseError, 503, fail_msg));
        }
        if req.hold_id.as_deref().is_some_and(|h| h.trim().is_empty()) {
            return Err(AppError::validation("invalid hold_id"));
        }
        let (status, retry_after, text) = self
            .accounting_post(
                "finalize",
                &req.request_id,
                req.deadline_ms,
                &req.to_wire(),
                fail_msg,
            )
            .await?;
        let result: AccountingFinalizeResult =
            parse_accounting_json(status, retry_after, &text, fail_msg)?;
        if result.status.trim().is_empty() {
            return Err(AppError::new(
                ErrorCode::DatabaseError,
                503,
                "accounting finalize response malformed",
            ));
        }
        Ok(result)
    }

    async fn refund(
        &self,
        req: &AccountingRefundRequest,
    ) -> Result<AccountingFinalizeResult, AppError> {
        let fail_msg = "accounting refund unavailable";
        if req.request_id.trim().is_empty() {
            return Err(AppError::new(ErrorCode::DatabaseError, 503, fail_msg));
        }
        if req.hold_id.as_deref().is_some_and(|h| h.trim().is_empty()) {
            return Err(AppError::validation("invalid hold_id"));
        }
        let (status, retry_after, text) = self
            .accounting_post(
                "refund",
                &req.request_id,
                req.deadline_ms,
                &req.to_wire(),
                fail_msg,
            )
            .await?;
        let result: AccountingFinalizeResult =
            parse_accounting_json(status, retry_after, &text, fail_msg)?;
        if result.status.trim().is_empty() {
            return Err(AppError::new(
                ErrorCode::DatabaseError,
                503,
                "accounting refund response malformed",
            ));
        }
        Ok(result)
    }

    async fn snapshot(
        &self,
        req: &AccountingSnapshotRequest,
    ) -> Result<AccountingSnapshotResult, AppError> {
        let fail_msg = "accounting snapshot unavailable";
        if req.request_id.trim().is_empty() {
            return Err(AppError::new(ErrorCode::DatabaseError, 503, fail_msg));
        }
        if ![
            "user",
            "org",
            "organization",
            "key",
            "agent",
            "provider",
            "model",
        ]
        .contains(&req.scope_type.as_str())
            || req.scope_id.trim().is_empty()
        {
            return Err(AppError::validation("invalid accounting snapshot scope"));
        }
        let (status, retry_after, text) = self
            .accounting_post(
                "snapshot",
                &req.request_id,
                req.deadline_ms,
                &req.to_wire(),
                fail_msg,
            )
            .await?;
        let result: AccountingSnapshotResult =
            parse_accounting_json(status, retry_after, &text, fail_msg)?;
        if result.spent_usd.trim().is_empty() {
            return Err(AppError::new(
                ErrorCode::DatabaseError,
                503,
                "accounting snapshot response malformed",
            ));
        }
        Ok(result)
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
        request_id: &str,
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
                request_id,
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
        request_id: &str,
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
                request_id,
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
                    .timeout(self.evaluator_timeout(call.deadline_ms)),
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
    use crate::guardrails::RemoteEvaluator;
    use crate::providers::{
        Accounting, CredentialBroker, KeyContextProvider, ModelCatalog, PromptLogSink,
    };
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
            evaluator_timeout_ms: 5_000,
        }
    }

    fn ports() -> HttpPorts {
        HttpPorts::new(ports_config())
    }

    #[test]
    fn cache_key_is_sha256_never_raw_bearer() {
        let a = HttpPorts::cache_key("sk-live-AAAAAAAAAAAAAAAA");
        let b = HttpPorts::cache_key("sk-live-BBBBBBBBBBBBBBBB");
        assert_ne!(a, b, "distinct same-length tokens must not collide");
        assert_eq!(a.len(), "tollma:gateway:keyctx:".len() + 64);
        assert!(!a.contains("sk-live"));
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

    fn key_context_hits(cap: &Capture) -> usize {
        cap.hits
            .lock()
            .unwrap()
            .iter()
            .filter(|(path, _, _)| path == "key-context")
            .count()
    }

    #[tokio::test]
    async fn cached_key_context_hit_serves_non_revoked_without_broker() {
        let (base, cap) = mock_internal().await;
        let mut p = ports();
        p.broker = base;
        let state = crate::store::MemoryCache::new();
        p = p.with_key_state_cache(state);

        assert_eq!(
            p.key_context("tok-live", "r1", None).await.unwrap().key_id,
            "k1"
        );
        assert_eq!(key_context_hits(&cap), 1);
        // Second request is a pure local cache hit: no broker round-trip.
        assert_eq!(
            p.key_context("tok-live", "r2", None).await.unwrap().key_id,
            "k1"
        );
        assert_eq!(key_context_hits(&cap), 1);
    }

    #[tokio::test]
    async fn cached_key_context_is_rejected_immediately_when_tombstoned() {
        use crate::store::Cache;
        let (base, cap) = mock_internal().await;
        let mut p = ports();
        p.broker = base;
        let state = crate::store::MemoryCache::new();
        p = p.with_key_state_cache(state.clone());

        assert_eq!(
            p.key_context("tok-revoked", "r1", None)
                .await
                .unwrap()
                .key_id,
            "k1"
        );
        assert_eq!(key_context_hits(&cap), 1);
        // Warm local cache hit works before revocation.
        assert_eq!(
            p.key_context("tok-revoked", "r2", None)
                .await
                .unwrap()
                .key_id,
            "k1"
        );
        assert_eq!(key_context_hits(&cap), 1);

        // Platform delete/rotate writes `tollma:keytomb:<sha256>`; the local
        // cache entry must stop authenticating immediately (401, no broker).
        let hash = key_hash("tok-revoked");
        state
            .set(
                &tombstone_key(&hash),
                r#"{"revoked_at":"2026-01-01T00:00:00Z"}"#,
                Some(90),
            )
            .await;
        let err = p.key_context("tok-revoked", "r3", None).await.unwrap_err();
        assert_eq!(err.status, 401);
        assert_eq!(err.code, ErrorCode::Unauthenticated);
        assert_eq!(
            key_context_hits(&cap),
            1,
            "tombstone check must not re-hit broker"
        );
        // Local entry was evicted; removing the tombstone requires a fresh
        // authoritative broker lookup (which would return null/401 for a
        // deleted key in production).
        state.del(&tombstone_key(&hash)).await;
        p.key_context("tok-revoked", "r4", None).await.unwrap();
        assert_eq!(key_context_hits(&cap), 2);
    }

    #[tokio::test]
    async fn revoked_cached_key_returns_401_on_route_without_model_resolution() {
        use crate::store::Cache;
        use tower::ServiceExt;
        let (base, cap) = mock_internal().await;
        let mut p = ports();
        p.broker = base.clone();
        p.catalog = base;
        let state = crate::store::MemoryCache::new();
        p = p.with_key_state_cache(state.clone());
        let app = crate::routes::app(Arc::new(crate::routes::AppState {
            cache: crate::store::MemoryCache::new(),
            deps: p,
            breakers: crate::breaker::Breakers::new(),
            config: Arc::new(crate::config::tests::test_settings()),
        }));
        let request = || {
            axum::http::Request::builder()
                .method("POST")
                .uri("/v1/chat/completions")
                .header("content-type", "application/json")
                .header("authorization", "Bearer tok-route")
                .body(axum::body::Body::from(
                    r#"{"model":"openai/m","messages":[{"role":"user","content":"hi"}]}"#,
                ))
                .unwrap()
        };
        let resp = app.clone().oneshot(request()).await.unwrap();
        // Auth succeeded (later catalog/provider resolution may fail with
        // another status, but never 401).
        assert_ne!(resp.status(), axum::http::StatusCode::UNAUTHORIZED);
        let h = key_hash("tok-route");
        state
            .set(
                &tombstone_key(&h),
                r#"{"revoked_at":"2026-01-01T00:00:00Z"}"#,
                Some(90),
            )
            .await;
        let resp = app.clone().oneshot(request()).await.unwrap();
        assert_eq!(resp.status(), axum::http::StatusCode::UNAUTHORIZED);
        let bytes = axum::body::to_bytes(resp.into_body(), 65536).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&bytes).unwrap();
        assert_eq!(v["error"]["code"], "UNAUTHENTICATED");
        assert_eq!(
            key_context_hits(&cap),
            1,
            "revoked hit served no broker refresh"
        );
    }

    #[tokio::test]
    async fn platform_context_invalidation_and_version_change_refresh_cache() {
        use crate::store::Cache;
        let (base, cap) = mock_internal().await;
        let state = crate::store::MemoryCache::new();
        let hash = key_hash("tok-policy");
        // Platform cache entry exists at initial fetch (production shape).
        state
            .set(&platform_context_key(&hash), "context-v1", Some(30))
            .await;
        let mut p = ports();
        p.broker = base;
        p = p.with_key_state_cache(state.clone());

        p.key_context("tok-policy", "r1", None).await.unwrap();
        assert_eq!(key_context_hits(&cap), 1);
        // Unchanged platform cache entry -> local cache hit.
        p.key_context("tok-policy", "r2", None).await.unwrap();
        assert_eq!(key_context_hits(&cap), 1);

        // Policy/key update invalidates `tollma:apikey:<hash>` (DEL): cached
        // hit refreshes through the broker immediately.
        state.del(&platform_context_key(&hash)).await;
        p.key_context("tok-policy", "r3", None).await.unwrap();
        assert_eq!(key_context_hits(&cap), 2);

        // Re-population with a changed context version also invalidates a
        // local entry whose baseline recorded absence.
        state
            .set(&platform_context_key(&hash), "context-v2", Some(30))
            .await;
        p.key_context("tok-policy", "r4", None).await.unwrap();
        assert_eq!(key_context_hits(&cap), 3);

        // And a changed value against a recorded fingerprint refreshes too.
        state
            .set(&platform_context_key(&hash), "context-v3", Some(30))
            .await;
        p.key_context("tok-policy", "r5", None).await.unwrap();
        assert_eq!(key_context_hits(&cap), 4);
    }

    #[tokio::test]
    async fn cached_key_context_fails_closed_when_tombstone_store_unavailable() {
        let (base, cap) = mock_internal().await;
        let mut cfg = ports_config();
        cfg.broker = base;
        cfg.valkey = crate::store::ValkeyCache::new("redis://127.0.0.1:1", true).unwrap();
        let p = HttpPorts::new(cfg);
        // Initial broker resolution succeeds and caches locally; tombstone
        // store unavailable at baseline means no baseline is recorded.
        p.key_context("tok-dead-store", "r1", None).await.unwrap();
        assert_eq!(key_context_hits(&cap), 1);
        // Cached hit cannot verify revocation -> fail closed 503, never stale.
        let err = p
            .key_context("tok-dead-store", "r2", None)
            .await
            .unwrap_err();
        assert_eq!(err.status, 503);
        assert_eq!(err.code, ErrorCode::DatabaseError);
        assert_eq!(key_context_hits(&cap), 1);
    }

    type Hit = (String, HashMap<String, String>, serde_json::Value);
    type HitLog = Arc<Mutex<Vec<Hit>>>;

    struct Capture {
        hits: HitLog,
    }

    fn record(
        hits: &HitLog,
        path: &str,
        headers: &axum::http::HeaderMap,
        body: &serde_json::Value,
    ) {
        let mut map = HashMap::new();
        for (k, v) in headers {
            map.insert(k.to_string(), v.to_str().unwrap_or("").to_string());
        }
        hits.lock().unwrap().push((path.into(), map, body.clone()));
    }

    fn headers_of(cap: &Capture, path: &str) -> HashMap<String, String> {
        cap.hits
            .lock()
            .unwrap()
            .iter()
            .find(|(p, _, _)| p == path)
            .map(|(_, h, _)| h.clone())
            .unwrap_or_else(|| panic!("no recorded hit for {path}"))
    }

    fn body_of(cap: &Capture, path: &str) -> serde_json::Value {
        cap.hits
            .lock()
            .unwrap()
            .iter()
            .find(|(p, _, _)| p == path)
            .map(|(_, _, b)| b.clone())
            .unwrap_or_else(|| panic!("no recorded hit for {path}"))
    }

    async fn mock_internal() -> (String, Capture) {
        let cap = Capture {
            hits: Arc::new(Mutex::new(vec![])),
        };
        let h = |name: &'static str| {
            let hits = cap.hits.clone();
            move |headers: axum::http::HeaderMap, body: axum::Json<serde_json::Value>| {
                let hits = hits.clone();
                async move {
                    record(&hits, name, &headers, &body.0);
                    match name {
                        "key-context" => axum::Json(serde_json::json!({
                            "key_id": "k1", "user_id": "u1", "enabled": true,
                            "policy": {}, "model_permissions": [],
                        })),
                        "credential-mint" => axum::Json(serde_json::json!({
                            "credential_ref": "vault:s3-cred:abc",
                            "expires_at": "2026-11-27T00:05:00+00:00",
                        })),
                        "model-entry" => axum::Json(serde_json::json!({
                            "model_id": "m", "name": "m", "priced": false,
                            "pricing_pin": "registered-model",
                            "model_row_id": "55555555-5555-4555-8555-555555555555",
                            "owner_scope": "org:33333333-3333-4333-8333-333333333333",
                        })),
                        "prompt-log-append" => axum::Json(serde_json::json!({
                            "ok": true, "request_id": "req-1",
                            "generation_id": null, "id": null,
                            "deduped": false, "stored": true,
                        })),
                        "guardrail-eval" => axum::Json(serde_json::json!({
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
                        })),
                        "model-list" => axum::Json(serde_json::json!({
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
                        })),
                        "accounting-reserve" => axum::Json(serde_json::json!({
                            "hold_id": "00000000-0000-4000-8000-000000000001",
                            "status": "held",
                            "deduped": false,
                            "expires_at": "2030-01-01T00:05:00Z",
                            "amount_micros": 100,
                            "request_id": body.0.get("request_id").and_then(|v| v.as_str()).unwrap_or("req-1"),
                            "scope_type": "key",
                            "scope_id": "k1",
                        })),
                        "accounting-finalize" | "accounting-refund" => {
                            axum::Json(serde_json::json!({
                                "id": "00000000-0000-4000-8000-000000000002",
                                "ledger_id": "00000000-0000-4000-8000-000000000002",
                                "request_id": body.0.get("request_id").and_then(|v| v.as_str()).unwrap_or("req-1"),
                                "status": body.0.get("status").and_then(|v| v.as_str()).unwrap_or(
                                    if name == "accounting-refund" { "cancelled" } else { "success" }
                                ),
                                "deduped": false,
                                "hold_id": body.0.get("hold_id").and_then(|v| v.as_str()),
                                "hold_status": "settled",
                                "cost_micros": 10,
                                "projection_id": "p1",
                                "projection_target": body.0.get("projection").and_then(|v| v.as_str()),
                                "source": "public",
                                "error": null,
                            }))
                        }
                        "accounting-snapshot" => axum::Json(serde_json::json!({
                            "scope_type": "key",
                            "scope_id": "k1",
                            "spent_micros": 1_250_000,
                            "spent_usd": "1.25",
                            "ledger_micros": 1_250_000,
                            "open_holds_micros": 0,
                            "include_holds": true,
                            "request_count": 1,
                            "prompt_tokens": 10,
                            "completion_tokens": 5,
                            "total_tokens": 15,
                            "cache_read_tokens": 0,
                            "cache_write_tokens": 0,
                            "reasoning_tokens": 0,
                        })),
                        _ => axum::Json(serde_json::json!({})),
                    }
                }
            }
        };
        let app = axum::Router::new()
            .route(
                "/internal/v1/key-context",
                axum::routing::post(h("key-context")),
            )
            .route(
                "/internal/v1/credential-mint",
                axum::routing::post(h("credential-mint")),
            )
            .route(
                "/internal/v1/model-entry",
                axum::routing::post(h("model-entry")),
            )
            .route(
                "/internal/v1/prompt-log-append",
                axum::routing::post(h("prompt-log-append")),
            )
            .route(
                "/internal/v1/guardrail-eval",
                axum::routing::post(h("guardrail-eval")),
            )
            .route(
                "/internal/v1/model-list",
                axum::routing::post(h("model-list")),
            )
            .route(
                "/internal/v1/accounting/reserve",
                axum::routing::post(h("accounting-reserve")),
            )
            .route(
                "/internal/v1/accounting/finalize",
                axum::routing::post(h("accounting-finalize")),
            )
            .route(
                "/internal/v1/accounting/refund",
                axum::routing::post(h("accounting-refund")),
            )
            .route(
                "/internal/v1/accounting/snapshot",
                axum::routing::post(h("accounting-snapshot")),
            );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        tokio::spawn(async move { axum::serve(listener, app).await });
        (format!("http://{addr}"), cap)
    }

    fn reserve_req(request_id: &str) -> AccountingReserveRequest {
        AccountingReserveRequest {
            request_id: request_id.into(),
            source: "public".into(),
            request_fingerprint: Some("fp-1".into()),
            user_id: Some("22222222-2222-4222-8222-222222222222".into()),
            organization_id: None,
            api_key_id: Some("11111111-1111-4111-8111-111111111111".into()),
            provider_id: Some("33333333-3333-4333-8333-333333333333".into()),
            model_id: Some("44444444-4444-4444-8444-444444444444".into()),
            endpoint: Some("chat_completions".into()),
            estimated_tokens: 12,
            estimated_cost_usd: Some(Decimal::from_str_exact("0.000025").unwrap()),
            provider_label: Some("openai".into()),
            model_label: Some("gpt-4o".into()),
            deadline_ms: Some(1234),
            ..Default::default()
        }
    }

    fn finalize_req(request_id: &str) -> AccountingFinalizeRequest {
        AccountingFinalizeRequest {
            request_id: request_id.into(),
            hold_id: Some("00000000-0000-4000-8000-000000000001".into()),
            source: Some("public".into()),
            status: "success".into(),
            request_fingerprint: Some("fp-1".into()),
            user_id: Some("22222222-2222-4222-8222-222222222222".into()),
            api_key_id: Some("11111111-1111-4111-8111-111111111111".into()),
            provider_id: Some("33333333-3333-4333-8333-333333333333".into()),
            model_id: Some("44444444-4444-4444-8444-444444444444".into()),
            endpoint: Some("chat_completions".into()),
            prompt_tokens: Some(10),
            completion_tokens: Some(5),
            cache_read_tokens: Some(2),
            cache_write_tokens: Some(0),
            reasoning_tokens: Some(0),
            total_tokens: Some(15),
            input_cost_usd: Some(Decimal::from_str_exact("0.000025").unwrap()),
            output_cost_usd: Some(Decimal::from_str_exact("0.00005").unwrap()),
            total_cost_usd: Some(Decimal::from_str_exact("0.000075").unwrap()),
            cache_read_cost_usd: Some(Decimal::from_str_exact("0").unwrap()),
            cache_write_cost_usd: Some(Decimal::from_str_exact("0").unwrap()),
            reasoning_cost_usd: Some(Decimal::from_str_exact("0").unwrap()),
            currency: "USD".into(),
            usage_estimated: false,
            pricing_version: Some("registered-model".into()),
            latency_ms: Some(12.5),
            request_started_at: Some("2026-01-01T00:00:00Z".into()),
            request_completed_at: Some("2026-01-01T00:00:01Z".into()),
            provider_label: Some("openai".into()),
            model_label: Some("gpt-4o".into()),
            is_streaming: false,
            ip_address: Some("1.2.3.4".into()),
            user_agent: Some("ua".into()),
            projection: Some("api_request_logs".into()),
            deadline_ms: Some(1234),
            ..Default::default()
        }
    }

    fn refund_req(request_id: &str) -> AccountingRefundRequest {
        AccountingRefundRequest {
            request_id: request_id.into(),
            hold_id: Some("00000000-0000-4000-8000-000000000001".into()),
            reason: "fail".into(),
            source: Some("public".into()),
            projection: Some("api_request_logs".into()),
            request_fingerprint: Some("fp-1".into()),
            api_key_id: Some("11111111-1111-4111-8111-111111111111".into()),
            provider_id: Some("33333333-3333-4333-8333-333333333333".into()),
            model_id: Some("44444444-4444-4444-8444-444444444444".into()),
            endpoint: Some("chat_completions".into()),
            provider_label: Some("openai".into()),
            model_label: Some("gpt-4o".into()),
            latency_ms: Some(5.0),
            error_code: Some("RATE_LIMITED".into()),
            deadline_ms: Some(1234),
            ..Default::default()
        }
    }

    #[tokio::test]
    async fn every_internal_path_carries_section3_headers_and_canonical_bodies() {
        let (base, cap) = mock_internal().await;
        let mut p = ports();
        p.broker = base.clone();
        p.catalog = base.clone();

        p.key_context("tok", "req-1", Some(1234)).await.unwrap();
        p.model_entry(
            Some("OPENAI"),
            "openai/m",
            &ModelEntryScope {
                user_id: "22222222-2222-4222-8222-222222222222".into(),
                org_ids: vec!["33333333-3333-4333-8333-333333333333".into()],
            },
            "req-1",
            None,
        )
        .await
        .unwrap();
        p.mint_credential_ref("11111111-1111-4111-8111-111111111111", "req-1", None)
            .await
            .unwrap();
        let plog = serde_json::json!({"request_id": "req-1", "allow_store": true});
        p.prompt_log_append("req-1", &plog, Some(1234))
            .await
            .unwrap();
        let hold = p.reserve(&reserve_req("req-1")).await.unwrap();
        assert_eq!(hold.status, "held");
        let finalized = p.finalize(&finalize_req("req-1")).await.unwrap();
        assert_eq!(finalized.status, "success");
        let refunded = p.refund(&refund_req("req-1")).await.unwrap();
        assert_eq!(refunded.status, "cancelled");
        let snap = p
            .snapshot(&AccountingSnapshotRequest {
                scope_type: "key".into(),
                scope_id: "k1".into(),
                include_holds: true,
                request_id: "req-1".into(),
                deadline_ms: Some(1234),
                ..Default::default()
            })
            .await
            .unwrap();
        assert_eq!(snap.spent_usd, "1.25");
        p.list_models(
            &ModelEntryScope {
                user_id: "22222222-2222-4222-8222-222222222222".into(),
                org_ids: vec!["33333333-3333-4333-8333-333333333333".into()],
            },
            "req-1",
            Some(1234),
        )
        .await
        .unwrap();
        p.evaluate(&crate::guardrails::GuardrailCall {
            stage: "pre".into(),
            text: "scan".into(),
            request_id: Some("req-1".into()),
            ..Default::default()
        })
        .await
        .unwrap();

        for path in [
            "key-context",
            "model-entry",
            "credential-mint",
            "prompt-log-append",
            "accounting-reserve",
            "accounting-finalize",
            "accounting-refund",
            "accounting-snapshot",
            "model-list",
            "guardrail-eval",
        ] {
            let h = headers_of(&cap, path);
            assert_eq!(
                h.get("x-request-id").map(String::as_str),
                Some("req-1"),
                "{path} missing X-Request-ID"
            );
            assert_eq!(h.get("x-service-name").map(String::as_str), Some("gateway"));
            assert_eq!(
                h.get("x-service-version").map(String::as_str),
                Some("0.1.0")
            );
            let bearer = h
                .get("authorization")
                .and_then(|v| v.strip_prefix("Bearer "))
                .unwrap_or_else(|| panic!("{path} missing bearer"));
            let claims = crate::service_auth::verify_service_token(bearer, "test-secret")
                .unwrap_or_else(|_| panic!("{path}: bearer is not a valid service JWT"));
            assert_eq!(claims.sub, "gateway/0.1.0");
        }
        assert_eq!(
            headers_of(&cap, "accounting-reserve")
                .get("x-deadline-ms")
                .map(String::as_str),
            Some("1234")
        );
        // Canonical reserve body: scope ids, fingerprint, labels, decimal
        // estimated_cost_usd string, and no legacy scope_type/amount_micros.
        let reserve = body_of(&cap, "accounting-reserve");
        assert_eq!(reserve["request_id"], "req-1");
        assert_eq!(reserve["source"], "public");
        assert_eq!(reserve["request_fingerprint"], "fp-1");
        assert_eq!(
            reserve["api_key_id"],
            "11111111-1111-4111-8111-111111111111"
        );
        assert_eq!(
            reserve["provider_id"],
            "33333333-3333-4333-8333-333333333333"
        );
        assert_eq!(reserve["model_id"], "44444444-4444-4444-8444-444444444444");
        assert_eq!(reserve["estimated_tokens"], 12);
        assert_eq!(reserve["estimated_cost_usd"], "0.000025");
        assert_eq!(reserve["provider_label"], "openai");
        assert_eq!(reserve["model_label"], "gpt-4o");
        assert!(reserve.get("scope_type").is_none());
        assert!(reserve.get("amount_micros").is_none());
        // Canonical finalize body: outcome/projection/tokens/costs/metadata.
        let fin = body_of(&cap, "accounting-finalize");
        assert_eq!(fin["request_id"], "req-1");
        assert_eq!(fin["status"], "success");
        assert_eq!(fin["hold_id"], "00000000-0000-4000-8000-000000000001");
        assert_eq!(fin["projection"], "api_request_logs");
        assert_eq!(fin["prompt_tokens"], 10);
        assert_eq!(fin["completion_tokens"], 5);
        assert_eq!(fin["cache_read_tokens"], 2);
        assert_eq!(fin["total_tokens"], 15);
        assert_eq!(fin["total_cost_usd"], "0.000075");
        assert_eq!(fin["is_streaming"], false);
        assert_eq!(fin["user_agent"], "ua");
        assert_eq!(fin["ip_address"], "1.2.3.4");
        // Refund body carries reason/fingerprint/error code.
        let refu = body_of(&cap, "accounting-refund");
        assert_eq!(refu["request_id"], "req-1");
        assert_eq!(refu["reason"], "fail");
        assert_eq!(refu["error_code"], "RATE_LIMITED");
        assert_eq!(refu["projection"], "api_request_logs");
        // Snapshot body is POST canonical scope request.
        let snap_body = body_of(&cap, "accounting-snapshot");
        assert_eq!(snap_body["scope_type"], "key");
        assert_eq!(snap_body["scope_id"], "k1");
        assert_eq!(snap_body["include_holds"], true);
    }

    #[tokio::test]
    async fn service_jwt_is_reused_and_shared_token_fallback_remains() {
        let (base, cap) = mock_internal().await;
        let mut p = ports();
        p.broker = base;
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
        let (base, cap) = mock_internal().await;
        let mut p = ports();
        p.broker = base;
        p.service_tokens = crate::service_auth::ServiceTokenSource::new("");
        p.key_context("tok-3", "req-3", None).await.unwrap();
        assert_eq!(
            headers_of(&cap, "key-context")
                .get("authorization")
                .map(String::as_str),
            Some("Bearer internal-test-token")
        );
    }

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
        let mut cfg_url = ports_config();
        cfg_url.spend_snapshot_url = Some("http://user:pass@broker.internal/spend".into());
        let dbg = format!("{:?}", cfg_url);
        assert!(!dbg.contains("user:pass"));
        assert!(!dbg.contains("broker.internal/spend"));
    }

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
            "req-entry-1",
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
            "req-entry-2",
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
            .model_entry(Some("OPENAI"), "openai/m", &scope, "req-404", None)
            .await
            .unwrap_err();
        assert_eq!(err.code, ErrorCode::NotFound);
        assert_eq!(err.status, 404);
        assert!(err.message.contains("model not found"));
        p.catalog = "http://127.0.0.1:1".into();
        let fallback = p
            .model_entry(Some("OPENAI"), "openai/m", &scope, "req-fallback", None)
            .await
            .unwrap();
        assert!(!fallback.priced);
        assert_eq!(fallback.pricing_pin.as_deref(), Some("registered-model"));
    }

    #[tokio::test]
    async fn model_list_posts_owner_scope_and_failures_are_errors() {
        let (base, cap) = mock_internal().await;
        let mut p = ports();
        p.catalog = base;
        let org = p
            .list_models(
                &ModelEntryScope {
                    user_id: "22222222-2222-4222-8222-222222222222".into(),
                    org_ids: vec!["33333333-3333-4333-8333-333333333333".into()],
                },
                "req-list-org",
                Some(1234),
            )
            .await
            .unwrap();
        assert_eq!(org.len(), 2);
        assert_eq!(org[0].provider_name, "Zeta");
        assert_eq!(org[0].created_at, Some(1_700_000_000));
        let h = headers_of(&cap, "model-list");
        assert_eq!(
            h.get("x-request-id").map(String::as_str),
            Some("req-list-org")
        );
        assert_eq!(h.get("x-deadline-ms").map(String::as_str), Some("1234"));
        let body = body_of(&cap, "model-list");
        assert_eq!(
            body["org_ids"],
            serde_json::json!(["33333333-3333-4333-8333-333333333333"])
        );

        let app = axum::Router::new().route(
            "/internal/v1/model-list",
            axum::routing::post(|| async {
                (axum::http::StatusCode::INTERNAL_SERVER_ERROR, "boom")
            }),
        );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        tokio::spawn(async move { axum::serve(listener, app).await });
        let mut p2 = ports();
        p2.catalog = format!("http://{addr}");
        let scope = ModelEntryScope {
            user_id: "22222222-2222-4222-8222-222222222222".into(),
            org_ids: vec![],
        };
        let err = p2.list_models(&scope, "req-fail", None).await.unwrap_err();
        assert_eq!(err.status, 503);
        assert_eq!(err.code, ErrorCode::ModelUnavailable);
        p2.catalog = "http://127.0.0.1:1".into();
        assert!(p2.list_models(&scope, "req-fail", None).await.is_err());
    }

    #[tokio::test]
    async fn guardrail_and_prompt_log_paths_keep_contract_shapes() {
        use crate::guardrails::RemoteEvaluator;
        let (base, cap) = mock_internal().await;
        let mut p = ports();
        p.catalog = base;
        let call = crate::guardrails::GuardrailCall {
            stage: "pre".into(),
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
        };
        let out = p.evaluate(&call).await.unwrap();
        assert_eq!(out.action(), "blocked");
        let body = body_of(&cap, "guardrail-eval");
        assert_eq!(body["stage"], "pre");
        assert_eq!(body["endpoint"], "chat");
        assert_eq!(body["request_id"], "req-1");
        assert!(body.get("allow_block").is_none());

        let plog = serde_json::json!({"request_id": "req-1", "allow_store": true});
        p.prompt_log_append("req-1", &plog, Some(1234))
            .await
            .unwrap();
        assert_eq!(body_of(&cap, "prompt-log-append"), plog);
    }

    #[tokio::test]
    async fn prompt_log_and_accounting_failures_are_errors_with_zero_network_on_blank_ids() {
        let (base, cap) = mock_internal().await;
        let mut p = ports();
        p.catalog = base.clone();
        p.broker = base.clone();
        let err = p
            .prompt_log_append("", &serde_json::json!({"request_id": ""}), None)
            .await
            .unwrap_err();
        assert_eq!(err.status, 503);
        let err = p.reserve(&reserve_req("")).await.unwrap_err();
        assert_eq!(err.status, 503);
        let err = p.finalize(&finalize_req("   ")).await.unwrap_err();
        assert_eq!(err.status, 503);
        let err = p.refund(&refund_req("")).await.unwrap_err();
        assert_eq!(err.status, 503);
        let err = p
            .snapshot(&AccountingSnapshotRequest {
                request_id: "".into(),
                scope_type: "key".into(),
                scope_id: "k1".into(),
                ..Default::default()
            })
            .await
            .unwrap_err();
        assert_eq!(err.status, 503);
        assert!(cap.hits.lock().unwrap().is_empty());
    }

    #[tokio::test]
    async fn accounting_error_mapping_preserves_taxonomy_and_retry_after() {
        async fn mock_route(
            path: &'static str,
            status: axum::http::StatusCode,
            headers: Vec<(&'static str, &'static str)>,
            body: String,
        ) -> String {
            let app = axum::Router::new().route(
                path,
                axum::routing::post(move || {
                    let body = body.clone();
                    let headers = headers.clone();
                    async move {
                        let mut resp = axum::response::Response::builder().status(status);
                        for (k, v) in headers {
                            resp = resp.header(k, v);
                        }
                        resp.body(axum::body::Body::from(body)).unwrap()
                    }
                }),
            );
            let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
            let addr = listener.local_addr().unwrap();
            tokio::spawn(async move { axum::serve(listener, app).await });
            format!("http://{addr}")
        }
        let p_at = |base: String| {
            let mut cfg = ports_config();
            cfg.broker = base;
            HttpPorts::new(cfg)
        };
        // 403 budget reason + Retry-After header.
        let base = mock_route(
            "/internal/v1/accounting/reserve",
            axum::http::StatusCode::FORBIDDEN,
            vec![("retry-after", "42")],
            r#"{"success":false,"error":{"code":"FORBIDDEN","message":"daily_spend","retryable":false}}"#.into(),
        )
        .await;
        let err = p_at(base).reserve(&reserve_req("r-403")).await.unwrap_err();
        assert_eq!(err.status, 403);
        assert_eq!(err.code, ErrorCode::Forbidden);
        assert_eq!(err.message, "daily_spend");
        assert_eq!(err.retry_after, Some(42));
        // 429 pool denial: no forced Retry-After.
        let base = mock_route(
            "/internal/v1/accounting/reserve",
            axum::http::StatusCode::TOO_MANY_REQUESTS,
            vec![],
            r#"{"success":false,"error":{"code":"RATE_LIMITED","message":"pool_limit_exceeded:key","retryable":true}}"#.into(),
        )
        .await;
        let err = p_at(base).reserve(&reserve_req("r-429")).await.unwrap_err();
        assert_eq!(err.status, 429);
        assert_eq!(err.code, ErrorCode::RateLimited);
        assert_eq!(err.message, "pool_limit_exceeded:key");
        assert_eq!(err.retry_after, None);
        // 409 conflict.
        let base = mock_route(
            "/internal/v1/accounting/finalize",
            axum::http::StatusCode::CONFLICT,
            vec![],
            r#"{"success":false,"error":{"code":"CONFLICT","message":"conflicting finalize payload for request_id"}}"#.into(),
        )
        .await;
        let err = p_at(base)
            .finalize(&finalize_req("r-409"))
            .await
            .unwrap_err();
        assert_eq!(err.status, 409);
        assert_eq!(err.code, ErrorCode::Conflict);
        // 422 validation.
        let base = mock_route(
            "/internal/v1/accounting/refund",
            axum::http::StatusCode::UNPROCESSABLE_ENTITY,
            vec![],
            r#"{"success":false,"error":{"code":"VALIDATION_ERROR","message":"invalid hold_id"}}"#
                .into(),
        )
        .await;
        let err = p_at(base).refund(&refund_req("r-422")).await.unwrap_err();
        assert_eq!(err.status, 422);
        assert_eq!(err.code, ErrorCode::ValidationError);
        // 503 database error stays 503 DATABASE_ERROR.
        let base = mock_route(
            "/internal/v1/accounting/finalize",
            axum::http::StatusCode::SERVICE_UNAVAILABLE,
            vec![],
            r#"{"success":false,"error":{"code":"DATABASE_ERROR","message":"accounting finalize unavailable"}}"#.into(),
        )
        .await;
        let err = p_at(base)
            .finalize(&finalize_req("r-503"))
            .await
            .unwrap_err();
        assert_eq!(err.status, 503);
        assert_eq!(err.code, ErrorCode::DatabaseError);
        // Malformed 200 body -> 503 fail-closed.
        let base = mock_route(
            "/internal/v1/accounting/finalize",
            axum::http::StatusCode::OK,
            vec![],
            "not json".into(),
        )
        .await;
        let err = p_at(base)
            .finalize(&finalize_req("r-malformed"))
            .await
            .unwrap_err();
        assert_eq!(err.status, 503);
        assert_eq!(err.code, ErrorCode::DatabaseError);
        // Malformed reserve response missing hold/status -> 503.
        let base = mock_route(
            "/internal/v1/accounting/reserve",
            axum::http::StatusCode::OK,
            vec![],
            r#"{}"#.into(),
        )
        .await;
        let err = p_at(base)
            .reserve(&reserve_req("r-empty"))
            .await
            .unwrap_err();
        assert_eq!(err.status, 503);
        // Snapshot parse + malformed fail-closed.
        let base = mock_route(
            "/internal/v1/accounting/snapshot",
            axum::http::StatusCode::OK,
            vec![],
            r#"{"spent_usd":"2.50"}"#.into(),
        )
        .await;
        let snap = p_at(base)
            .snapshot(&AccountingSnapshotRequest {
                scope_type: "key".into(),
                scope_id: "k1".into(),
                request_id: "r-snap".into(),
                ..Default::default()
            })
            .await
            .unwrap();
        assert_eq!(snap.spent_usd, "2.50");
        let base = mock_route(
            "/internal/v1/accounting/snapshot",
            axum::http::StatusCode::OK,
            vec![],
            r#"{"spent_usd":123}"#.into(),
        )
        .await;
        let err = p_at(base)
            .snapshot(&AccountingSnapshotRequest {
                scope_type: "key".into(),
                scope_id: "k1".into(),
                request_id: "r-snap-bad".into(),
                ..Default::default()
            })
            .await
            .unwrap_err();
        assert_eq!(err.status, 503);
        assert_eq!(err.code, ErrorCode::DatabaseError);
        // Transport failure -> 503.
        let p = p_at("http://127.0.0.1:1".into());
        let err = p
            .snapshot(&AccountingSnapshotRequest {
                scope_type: "key".into(),
                scope_id: "k1".into(),
                request_id: "r-dead".into(),
                ..Default::default()
            })
            .await
            .unwrap_err();
        assert_eq!(err.status, 503);
        assert_eq!(err.code, ErrorCode::DatabaseError);
    }

    #[tokio::test]
    async fn accounting_local_validation_fails_without_network() {
        let (base, cap) = mock_internal().await;
        let mut p = ports();
        p.broker = base;
        let mut bad = reserve_req("r-noscope");
        bad.api_key_id = None;
        bad.user_id = None;
        bad.organization_id = None;
        let err = p.reserve(&bad).await.unwrap_err();
        assert_eq!(err.status, 422);
        let mut bad = reserve_req("r-neg");
        bad.estimated_cost_usd = Some(Decimal::from(-1));
        assert_eq!(p.reserve(&bad).await.unwrap_err().status, 422);
        let mut bad = reserve_req("r-ttl");
        bad.ttl_seconds = Some(0);
        assert_eq!(p.reserve(&bad).await.unwrap_err().status, 422);
        let err = p
            .snapshot(&AccountingSnapshotRequest {
                scope_type: "bogus".into(),
                scope_id: "k1".into(),
                request_id: "r-scope".into(),
                ..Default::default()
            })
            .await
            .unwrap_err();
        assert_eq!(err.status, 422);
        assert!(cap.hits.lock().unwrap().is_empty());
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
            evaluator_timeout_ms: 5_000,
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
