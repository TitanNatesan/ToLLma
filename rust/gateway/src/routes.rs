//! Unified ingress: authenticate → resolve → policy → reserve → provider-runtime invoke
//! → finalize costing → ledger-append → settle/refund.
//!
//! Routes:
//! - `GET /health`, `GET /health/cache` (Valkey ping; degraded is still 200)
//! - `GET /health/live` (never gates), `GET /health/ready` (503 unless the
//!   Valkey cache (when enabled) and the invoke/broker/catalog base URLs
//!   all answer)
//! - `POST /v1/chat/completions` (+ `stream:true` SSE, OpenAI shape)
//! - `POST /v1/responses`, `POST /v1/messages` (same flow, other shapes)
//! - `POST /api/v1/gateway/chat` (internal non-stream JSON)
//! - `GET /v1/me`, `GET /v1/models` (key identity and callable models)
//! - images/video endpoints → 422 (chat-first cutover scope)
//!
//! Status-code ruling: internal invoke/broker/catalog failures keep their
//! provider signal on `provider_status`/`provider_code`; the public edge
//! status and body stay byte-identical to the established Python mappings.

use crate::{
    breaker::Breakers,
    config::Settings,
    costing::{calculate, PriceSet},
    error::{AppError, ErrorCode, WireError},
    guardrails::{self, GuardrailCall, GuardrailEval, PolicyView},
    idempotency,
    limits::{self, LimitsDecision},
    providers::{
        CatalogModel, KeyContext, LedgerSink, LedgerTarget, ModelCatalog, ModelEntryScope,
        PromptLogSink, SpendProvider,
    },
    request_context::{request_context_middleware, ContextConfig, RequestContext},
    sse::{self, format_of, StreamFormat, StreamFormatter},
    store::Cache,
    translate::{from_anthropic_messages, from_openai_chat, from_responses, TranslatedRequest},
    upstream::{normalized_tool_calls, ChatResultData, InvokeRequest, StreamUpstream},
};
use async_trait::async_trait;
use axum::{
    body::{Body, Bytes},
    extract::{ConnectInfo, FromRequestParts, Request, State},
    http::{header, HeaderMap, HeaderName, HeaderValue, Method, StatusCode},
    middleware,
    response::{IntoResponse, Response},
    routing::{get, post},
    Extension, Json, Router,
};
use futures::StreamExt;
use rust_decimal::Decimal;
use serde::Serialize;
use std::{
    net::{IpAddr, SocketAddr},
    str::FromStr,
    sync::Arc,
    time::Instant,
};

// --- combined ports ----------------------------------------------------------

#[async_trait]
pub trait PolicySource: Clone + Send + Sync + 'static {
    async fn policies(&self, stage: &str) -> Vec<PolicyView>;
}

/// Cutover port bundle, kept as one trait rather than split per handler.
/// Every handler runs the full authenticate → spend → catalog → broker →
/// upstream → ledger pipeline, so per-handler narrower bounds would only split
/// `AppState`'s single `D` into N params threaded through `app`/`run_chat`/
/// `stream_chat`/`enforce` with no isolation gain — fakes already swap at the
/// whole-`D` level via `TestPorts`/`StubProviders`. Revisit only if a handler
/// ever needs a subset in production (none does today).
#[async_trait]
pub trait ProviderPorts:
    crate::providers::KeyContextProvider
    + SpendProvider
    + ModelCatalog
    + LedgerSink
    + StreamUpstream
    + PolicySource
    + crate::guardrails::RemoteEvaluator
    + crate::providers::CredentialBroker
    + crate::providers::PoolChecker
    + PromptLogSink
{
}
#[async_trait]
impl<T> ProviderPorts for T where
    T: crate::providers::KeyContextProvider
        + SpendProvider
        + ModelCatalog
        + LedgerSink
        + StreamUpstream
        + PolicySource
        + crate::guardrails::RemoteEvaluator
        + crate::providers::CredentialBroker
        + crate::providers::PoolChecker
        + PromptLogSink
{
}

#[derive(Debug, Clone)]
pub struct AppState<C: Cache, D: ProviderPorts> {
    pub cache: C,
    pub deps: D,
    pub breakers: Breakers,
    pub config: Arc<Settings>,
}

/// Direct TCP peer as an optional extractor: `axum::serve` always sets
/// `ConnectInfo<SocketAddr>`, but oneshot-style tests (and any fronting stack
/// that strips it) carry none — where a missing peer must mean "untrusted"
/// (XFF ignored, key IP rules fail closed), never a 500 rejection. axum 0.8
/// has no `Option<ConnectInfo<_>>` impl, so this reads the extension by hand.
struct PeerIp(Option<IpAddr>);

impl<S: Send + Sync> FromRequestParts<S> for PeerIp {
    type Rejection = std::convert::Infallible;

    async fn from_request_parts(
        parts: &mut axum::http::request::Parts,
        _state: &S,
    ) -> Result<Self, Self::Rejection> {
        Ok(PeerIp(
            parts
                .extensions
                .get::<ConnectInfo<SocketAddr>>()
                .map(|c| c.0.ip()),
        ))
    }
}

/// `TRUSTED_PROXIES` (`core/config.py:123-126`): extra trusted direct peers
/// (IPs or CIDRs, comma-separated) beyond the loopback/private default. Read
/// live — never snapshotted — so deploys rotate it without a rebuild and the
/// edge never carries a stale trust list.
fn trusted_proxies_raw() -> String {
    std::env::var("TRUSTED_PROXIES").unwrap_or_default()
}

/// `_peer_trusted` (`core/sessions.py:124-141`): true when X-Forwarded-For may
/// be honored from this direct peer. Loopback and private peers (RFC 1918
/// incl. the docker bridge; v6 unique-local) are trusted by default — the
/// gateway normally sits behind such a hop. Anything else must be listed in
/// `TRUSTED_PROXIES`; an unparsable rule never matches (same as
/// [`match_network`]). Unparsable peers never trust XFF.
fn peer_trusted(peer: &IpAddr, trusted_proxies: &str) -> bool {
    let local = match peer {
        IpAddr::V4(v) => v.is_loopback() || v.is_private(),
        IpAddr::V6(v) => v.is_loopback() || v.is_unique_local(),
    };
    if local {
        return true;
    }
    trusted_proxies
        .split(',')
        .any(|rule| !rule.trim().is_empty() && match_network(peer, rule))
}

/// `gateway_client_ip` (`core/sessions.py:144-162`): policy-grade client IP —
/// XFF only behind a trusted direct peer, else the peer itself. Never trust
/// X-Forwarded-For blindly: any client can forge it. No peer (oneshot-style
/// tests, proxy misconfig) never elects XFF — returns `None` so key IP rules
/// fail closed exactly like the Python empty-string path.
fn client_ip(headers: &HeaderMap, peer: Option<IpAddr>, trusted_proxies: &str) -> Option<String> {
    let first_xff = headers
        .get("x-forwarded-for")
        .and_then(|v| v.to_str().ok())
        .and_then(|s| s.split(',').next())
        .map(str::trim)
        .filter(|s| !s.is_empty());
    if let (Some(xff), Some(peer)) = (first_xff, peer) {
        if peer_trusted(&peer, trusted_proxies) {
            // Code-point clip like Python's `[:64]`.
            return Some(xff.chars().take(64).collect());
        }
    }
    peer.map(|p| p.to_string().chars().take(64).collect())
}

/// Port of `key_policy.ip_allowed` + `_match_network` (deny wins; fail-closed
/// when an address cannot be evaluated against existing rules).
pub fn ip_allowed(allow_rules: &[String], deny_rules: &[String], ip_text: Option<&str>) -> bool {
    if allow_rules.is_empty() && deny_rules.is_empty() {
        return true;
    }
    let Some(ip_text) = ip_text else { return false };
    let Ok(addr) = IpAddr::from_str(ip_text.trim()) else {
        return false;
    };
    if deny_rules.iter().any(|r| match_network(&addr, r)) {
        return false;
    }
    if allow_rules.is_empty() {
        return true;
    }
    allow_rules.iter().any(|r| match_network(&addr, r))
}

fn match_network(addr: &IpAddr, rule: &str) -> bool {
    let rule = rule.trim();
    if let Ok(exact) = IpAddr::from_str(rule) {
        return &exact == addr;
    }
    let (net, bits) = match rule.split_once('/') {
        Some((n, b)) => (n, b.parse::<u8>().unwrap_or(255)),
        None => return false, // unparsable rule never matches (Python parity)
    };
    let Ok(net_addr) = IpAddr::from_str(net) else {
        return false;
    };
    match (addr, net_addr) {
        (IpAddr::V4(a), IpAddr::V4(n)) if bits <= 32 => {
            let mask = if bits == 0 {
                0u32
            } else {
                u32::MAX << (32 - bits)
            };
            (u32::from(*a) & mask) == (u32::from(n) & mask)
        }
        (IpAddr::V6(a), IpAddr::V6(n)) if bits <= 128 => {
            let mask = if bits == 0 {
                0u128
            } else {
                u128::MAX << (128 - bits)
            };
            (u128::from(*a) & mask) == (u128::from(n) & mask)
        }
        _ => false, // v4/v6 mismatch never matches (TypeError parity)
    }
}

// --- health -------------------------------------------------------------------

async fn health_live<C: Cache, D: ProviderPorts>(
    State(state): State<Arc<AppState<C, D>>>,
) -> Json<serde_json::Value> {
    Json(serde_json::json!({"status": "ok", "service": state.config.service_identity}))
}

/// `GET /health` liveness (`api/health/router.py:60-62`): always ok, no
/// dependency checks.
async fn health() -> Json<serde_json::Value> {
    Json(serde_json::json!({"status": "ok"}))
}

/// `GET /health/cache` (`api/health/router.py:113-138`): Valkey ping;
/// degraded is still 200 (the gateway fails open without cache).
async fn health_cache<C: Cache, D: ProviderPorts>(
    State(state): State<Arc<AppState<C, D>>>,
) -> Json<serde_json::Value> {
    let reachable = state.cache.ping().await;
    Json(serde_json::json!({
        "status": if reachable { "healthy" } else { "degraded" },
        "valkey": {"status": if reachable { "reachable" } else { "unreachable" }},
    }))
}

/// Shared probe client: one connection pool for every readiness probe, with a
/// client-level timeout so no single dependency can stall the handler. The
/// `OnceLock` literal init is the only `get_or_init` on a request path
/// (builder failure falls back to a default client — never panics).
fn probe_client() -> reqwest::Client {
    static CLIENT: std::sync::OnceLock<reqwest::Client> = std::sync::OnceLock::new();
    CLIENT
        .get_or_init(|| {
            reqwest::Client::builder()
                .timeout(std::time::Duration::from_secs(2))
                .build()
                .unwrap_or_else(|_| reqwest::Client::new())
        })
        .clone()
}

async fn reachability(client: &reqwest::Client, url: &str) -> (&'static str, Option<String>) {
    match client.get(url).send().await {
        Ok(r) => ("reachable", Some(r.status().as_u16().to_string())),
        Err(e) => (
            "unreachable",
            Some(e.to_string().chars().take(120).collect()),
        ),
    }
}

async fn health_ready<C: Cache, D: ProviderPorts>(
    State(state): State<Arc<AppState<C, D>>>,
) -> Response {
    let valkey = state.cache.ping().await;
    // Join, never sequence: worst case stays one probe timeout (~2s), not 3x.
    let client = probe_client();
    let (
        (invoke_status, invoke_detail),
        (broker_status, broker_detail),
        (catalog_status, catalog_detail),
    ) = tokio::join!(
        reachability(&client, &state.config.invoke_base_url),
        reachability(&client, &state.config.broker_base_url),
        reachability(&client, &state.config.catalog_base_url),
    );
    // Gates like Python `/health/ready` (503, never a 200 hiding an outage):
    // every REQUIRED downstream must be reachable. A deliberately disabled
    // cache is not required (fail-open deployments run without it:
    // `limits.rs`/`idempotency.rs` fail open); `/health/cache` still reports
    // it degraded.
    let cache_ok = !state.config.cache_enabled || valkey;
    let deps_up = invoke_status == "reachable"
        && broker_status == "reachable"
        && catalog_status == "reachable";
    let ready = cache_ok && deps_up;
    let body = serde_json::json!({
        "status": if ready { "ok" } else { "degraded" },
        "service": state.config.service_identity,
        "valkey": {"status": if valkey { "reachable" } else { "unreachable" }},
        // Canonical role-noun keys only.
        "invoke": {"status": invoke_status, "detail": invoke_detail},
        "broker": {"status": broker_status, "detail": broker_detail},
        "catalog": {"status": catalog_status, "detail": catalog_detail},
    });
    let status = if ready {
        StatusCode::OK
    } else {
        StatusCode::SERVICE_UNAVAILABLE
    };
    (status, Json(body)).into_response()
}

// --- wire-shape extractors / fallbacks -------------------------------------------

/// Parse the raw ingress body AFTER authentication (auth-before-validation
/// parity: no-key + any body → 401, never a 422 from body shape or JSON
/// syntax). Any serde failure reads `JSON decode error` (FastAPI-shaped
/// detail, Python `RequestValidationError` handler parity).
fn parse_json_body(raw: &Bytes) -> Result<serde_json::Value, AppError> {
    serde_json::from_slice(raw).map_err(|_| AppError::validation("JSON decode error"))
}

/// Unmatched route → the AppError envelope (`NOT_FOUND`, message `Not Found`
/// like Starlette's default detail), never axum's empty-text 404.
async fn route_not_found() -> Response {
    AppError::not_found("Not Found").into_response()
}

// --- pipeline ------------------------------------------------------------------

struct Prepared {
    ctx: KeyContext,
    bearer_key_id: String,
    /// Canonical provider row UUID (catalog `provider_id`): the only value
    /// UUID-typed consumers (allow-list, limits scope, guardrail metadata,
    /// credential mint) may see. Retained so retries can mint a fresh ref
    /// per attempt — a redeemed single-use ref can never be reused.
    provider_id: String,
    /// Canonical model row UUID (catalog `model_row_id`): allow-list and
    /// model-scoped limit overrides key on it and guardrail `model_id`
    /// forwards it. The label never enters a UUID field.
    model_id: String,
    /// Full `provider/model` identifier for frames and ledger rows.
    model_identifier: String,
    /// Ledger labels (`model.model_id` / provider-type lower, Python
    /// `_Prepared.model_label` / `provider_label` parity — never the raw
    /// request hint).
    entry_model_id: String,
    entry_provider_label: String,
    entry_prices: PriceSet,
    /// Cost-version pin (`models.dev:<ts>` / `registered-model`): prompt-log
    /// `pricing_version` when priced (`accounting.py:147`).
    pricing_pin: Option<String>,
    priced: bool,
    org_cap: Option<Decimal>,
    invoke: InvokeRequest,
    /// System + message text (estimate fallback + guardrail pre corpus).
    history_text: String,
    /// Ingress plane (`external` | `internal`): guardrail `source` metadata
    /// (`_shared.py:639,707` parity). Set by `run_chat` after `enforce`.
    source: String,
    /// `X-Tollma-Session-Key` from ingress: prompt-log `session_key`
    /// (`accounting.py:134`).
    session_key: Option<String>,
}

/// `_estimate_tokens` parity (`services/tokens.py:12-22` +
/// `public_gateway/service.py:289-290`): `max(1, len(text) // 4)` where
/// Python `len()` counts Unicode codepoints — Rust `chars().count()`, never
/// UTF-8 byte length (CJK/emoji would otherwise inflate the estimate).
pub fn estimate_tokens(text: &str) -> i64 {
    std::cmp::max(1, text.chars().count() as i64 / 4)
}

/// `_idem_fingerprint` parity: the exact request shape the idempotency key
/// maps to (endpoint + model + body). Canonical JSON is byte-identical to
/// `json.dumps(sort_keys=True)` (see `idempotency::python_canonical`).
pub fn idempotency_fingerprint_parts(invoke: &InvokeRequest) -> serde_json::Value {
    serde_json::json!({
        "endpoint": invoke.endpoint,
        "model": invoke.model_identifier,
        "stream": invoke.stream,
        "system": invoke.system,
        "max_tokens": invoke.max_tokens,
        "temperature": invoke.temperature,
        "top_p": invoke.top_p,
        "stop": invoke.stop,
        "tools": invoke.tools,
        "tool_choice": invoke.tool_choice,
        "reasoning_level": invoke.reasoning_level,
        "prompt": invoke.prompt,
        "media_options": invoke.media_options,
        "response_format": invoke.response_format,
        "messages": invoke.messages.iter().map(|m| serde_json::json!({
            "role": m.role, "content": m.content,
            // Python `_idem_fingerprint` hashes kind/mime/len, never the bytes.
            "media": m.media.iter().map(|p| {
                let fp = p.fingerprint();
                serde_json::json!({"kind": fp.kind, "mime": fp.mime, "len": fp.len})
            }).collect::<Vec<_>>(),
            "extra": m.extra,
        })).collect::<Vec<_>>(),
        "raw": invoke.raw,
    })
}

/// `_finalize_usage` parity (missing usage ⇒ estimate from text, flagged).
/// Returns `(usage, estimated)`.
pub fn finalize_usage(
    result: &ChatResultData,
    history_text: &str,
) -> (crate::costing::UsageTokens, bool) {
    let mut usage = result.usage();
    if result.prompt_tokens == 0 && result.completion_tokens == 0 && result.total_tokens == 0 {
        usage.prompt = estimate_tokens(history_text);
        usage.completion = estimate_tokens(&result.text);
        return (usage, true);
    }
    (usage, false)
}

fn denied(decision: &LimitsDecision, message: &str) -> (StatusCode, HeaderMap, Json<WireError>) {
    let err = if decision.status_code == 429 {
        AppError {
            status: 429,
            ..AppError::new(ErrorCode::RateLimited, 429, message)
        }
        .with_retry_after(decision.retry_after.unwrap_or(1))
    } else {
        AppError::forbidden(message)
    };
    let status = StatusCode::from_u16(err.status).unwrap_or(StatusCode::FORBIDDEN);
    let mut headers = HeaderMap::new();
    if let Some(ra) = err.retry_after {
        if let Ok(v) = axum::http::HeaderValue::from_str(&ra.to_string()) {
            headers.insert(axum::http::header::RETRY_AFTER, v);
        }
    }
    (status, headers, Json(err.wire()))
}

/// `api_keys/keys.py::parse_bearer`: extract a raw key from
/// `Authorization: Bearer …` or `x-api-key`. Precedence is Python's exact
/// order: a non-blank `x-api-key` wins; otherwise the Authorization scheme
/// must be `bearer` (any case) with a non-blank value. Surrounding whitespace
/// is stripped; a blank result is no credential at all.
pub fn parse_bearer(authorization: Option<&str>, x_api_key: Option<&str>) -> Option<String> {
    if let Some(raw) = x_api_key {
        let raw = raw.trim();
        if !raw.is_empty() {
            return Some(raw.to_string());
        }
    }
    let authorization = authorization?;
    let (scheme, value) = authorization.split_once(' ').unwrap_or((authorization, ""));
    if !scheme.eq_ignore_ascii_case("bearer") || value.trim().is_empty() {
        return None;
    }
    Some(value.trim().to_string())
}

/// `api_key_required` policy half (`service.py:171-186`): owner → pending
/// deletion → enabled → expiry → IP. Authentication (the 401 half) happens
/// first in [`authenticate_key`]; chat routes run the policy half once inside
/// [`enforce`], identity routes via [`require_key`].
fn key_policy_denial(key_ctx: &KeyContext, client_ip: Option<&str>) -> Option<AppError> {
    if key_ctx.owner_is_deleted || !key_ctx.owner_is_active {
        return Some(AppError::forbidden("API key owner account is disabled"));
    }
    if key_ctx.owner_pending_deletion {
        return Some(AppError::forbidden("Account scheduled for deletion."));
    }
    if !key_ctx.enabled {
        return Some(AppError::forbidden("API key is disabled"));
    }
    if key_ctx.is_expired(None) {
        return Some(AppError::forbidden("API key is expired"));
    }
    if !ip_allowed(&key_ctx.allow_rules, &key_ctx.deny_rules, client_ip) {
        return Some(AppError::forbidden("request blocked by API key IP rules"));
    }
    None
}

/// The 401 half of `api_key_required` (`service.py:161-170`) over
/// [`parse_bearer`]. Never says which credential was wrong: no parsable
/// credential → "missing API key"; a rejected one → "invalid API key".
async fn authenticate_key<C: Cache, D: ProviderPorts>(
    state: &AppState<C, D>,
    headers: &HeaderMap,
    rctx: &RequestContext,
) -> Result<KeyContext, AppError> {
    let raw = parse_bearer(
        headers.get("authorization").and_then(|v| v.to_str().ok()),
        headers.get("x-api-key").and_then(|v| v.to_str().ok()),
    );
    match state
        .deps
        .key_context(
            raw.as_deref().unwrap_or(""),
            &rctx.request_id,
            Some(rctx.remaining_ms()),
        )
        .await
    {
        Ok(k) => Ok(k),
        Err(e) if e.status == 401 => Err(AppError::unauthenticated(if raw.is_none() {
            "missing API key"
        } else {
            "invalid API key"
        })),
        Err(e) => Err(e),
    }
}

/// Full `api_key_required` dependency (`service.py:161-186`) for routes with
/// no model/limit pipeline of their own (`GET /v1/me`, `GET /v1/models`).
async fn require_key<C: Cache, D: ProviderPorts>(
    state: &AppState<C, D>,
    headers: &HeaderMap,
    peer: Option<IpAddr>,
    rctx: &RequestContext,
) -> Result<KeyContext, AppError> {
    let key_ctx = authenticate_key(state, headers, rctx).await?;
    let ip = client_ip(headers, peer, &trusted_proxies_raw());
    if let Some(e) = key_policy_denial(&key_ctx, ip.as_deref()) {
        return Err(e);
    }
    Ok(key_ctx)
}

/// Ordered key-policy gate: owner/enabled/expiry/IP policy → scoped catalog
/// resolution → allow-list → Postgres spend → pool check → credential mint →
/// Valkey limits. Pool checks call platform-workspace `/internal/v1/pool-check`
/// and fail open on an unreadable position (`pools.py:228`; the Valkey limits
/// stay the live gate); the spend fallback fails closed when unreadable.
/// Policy denials on this public edge are 403 with the Python messages (see
/// `enforce`), not the Python dependency's 404 oracle.
struct Gate<'a> {
    /// Provider-family hint from the identifier prefix (never a ProviderType
    /// by itself; mapped by `provider_type_for_hint`).
    provider_hint: &'a str,
    model_identifier: &'a str,
    estimated_tokens: i64,
    estimated_cost: &'a Decimal,
    request_id: &'a str,
    /// Live request context: remaining budget is recomputed per internal
    /// call, never snapshotted once for the whole pipeline.
    rctx: &'a RequestContext,
    client_ip: Option<&'a str>,
    invoke: &'a InvokeRequest,
    /// System + message text, stored on `Prepared` by `enforce` (never
    /// caller-mutated after).
    history_text: &'a str,
}

async fn enforce<C: Cache, D: ProviderPorts>(
    state: &AppState<C, D>,
    key_ctx: &KeyContext,
    gate: Gate<'_>,
    // Boxed denial triple (clippy::result_large_err): status + headers + payload.
) -> Result<Prepared, Box<(StatusCode, HeaderMap, Json<WireError>)>> {
    // The public edge denies owner/disabled/expired/IP keys with 403 and
    // the exact `api_key_required` messages — never the 404 oracle (existence
    // already leaked by successful authentication). Unknown keys stay 401
    // upstream.
    if let Some(e) = key_policy_denial(key_ctx, gate.client_ip) {
        return Err(Box::new((
            StatusCode::FORBIDDEN,
            HeaderMap::new(),
            Json(e.wire()),
        )));
    }
    // Catalog resolution (owner-scoped) FIRST: its canonical row ids are the
    // only identity authorization may use (allow-list, limit scopes,
    // guardrail metadata). Best-effort for transport/malformed misses, but a
    // scoped 404 is a DENY: never fall back to an ownerless row
    // (API_CONTRACTS scoped model-entry).
    let scope = ModelEntryScope::from_key_context(key_ctx);
    let entry_result = state
        .deps
        .model_entry(
            provider_type_for_hint(gate.provider_hint),
            gate.model_identifier,
            &scope,
            Some(gate.rctx.remaining_ms()),
        )
        .await;
    if let Err(e) = &entry_result {
        if e.code == ErrorCode::NotFound {
            return Err(Box::new((
                StatusCode::NOT_FOUND,
                HeaderMap::new(),
                Json(e.clone().wire()),
            )));
        }
    }
    let entry = default_entry(entry_result, gate.model_identifier);
    let provider_uuid = entry.provider_id.clone().unwrap_or_default();
    let model_row_uuid = entry.model_row_id.clone().unwrap_or_default();
    // owner_scope is attribution for logs, never authorization.
    tracing::debug!(
        provider_id = %provider_uuid,
        model_row_id = %model_row_uuid,
        owner_scope = entry.owner_scope.as_deref().unwrap_or(""),
        "catalog model identity"
    );
    // Allow-list compares canonical row UUIDs (Python
    // `ctx.model_allowed(provider.id, model.id)`); an unresolved row can only
    // match a row-less permission, so restricted keys fail closed.
    if !key_ctx.model_allowed(&provider_uuid, &model_row_uuid) {
        let e = AppError::forbidden(format!(
            "model_not_allowed: model {} is not allowed for this API key",
            gate.model_identifier
        ));
        return Err(Box::new((
            StatusCode::FORBIDDEN,
            HeaderMap::new(),
            Json(e.wire()),
        )));
    }
    // Spend gate (fail-closed when unreadable): one lifetime-spend call
    // reused across caps (over-denying windowed caps, never under).
    let org_cap = state.deps.org_cap_usd(key_ctx).await.unwrap_or(None);
    match state
        .deps
        .spend_since(key_ctx, gate.request_id, Some(gate.rctx.remaining_ms()))
        .await
    {
        Ok(spent) => {
            // Verbatim `_deny_over_postgres` order + reasons: budget,
            // daily_spend, monthly_spend. Daily/monthly carry their
            // day/month-end Retry-After via the shared denied() helper.
            let now = chrono::Utc::now();
            for (limit, reason, retry_after) in [
                (&key_ctx.policy.max_budget_usd, "budget", None),
                (
                    &key_ctx.policy.daily_spend_limit,
                    "daily_spend",
                    Some(crate::limits::seconds_until_utc_day_end(&now)),
                ),
                (
                    &key_ctx.policy.monthly_spend_limit,
                    "monthly_spend",
                    Some(crate::limits::seconds_until_utc_month_end(&now)),
                ),
            ] {
                if let Some(lim) = limit {
                    if spent + *gate.estimated_cost > *lim {
                        let decision = LimitsDecision {
                            allowed: false,
                            reason: Some(reason.into()),
                            retry_after,
                            status_code: 403,
                        };
                        return Err(Box::new(denied(&decision, reason)));
                    }
                }
            }
        }
        Err(_) => {
            let e = AppError::new(ErrorCode::DatabaseError, 503, "spend ledger unreachable");
            return Err(Box::new((
                StatusCode::SERVICE_UNAVAILABLE,
                HeaderMap::new(),
                Json(e.wire()),
            )));
        }
    }
    // Pool gate (`key_policy._deny_over_pools` parity: after the Postgres
    // spend fallback, before the Valkey limits). FAIL-OPEN: an unreadable pool
    // position is not a breach (`pools.py:228`) because the Valkey limits below
    // stay the live gate. A breach is 429 with the pool reason and no forced
    // Retry-After (Python passes `retry_after=None`).
    let pool = match state
        .deps
        .check_pools(
            &key_ctx.key_id,
            &key_ctx.user_id,
            key_ctx.org_id.as_deref(),
            *gate.estimated_cost,
            gate.request_id,
            Some(gate.rctx.remaining_ms()),
        )
        .await
    {
        Ok(v) => v,
        Err(e) => {
            tracing::warn!(error = %e, "pool check failed (fail-open)");
            crate::providers::PoolVerdict::default()
        }
    };
    if pool.breached {
        let reason = pool.reason.unwrap_or_else(|| "pool_limit_exceeded".into());
        let e = AppError::new(ErrorCode::RateLimited, 429, reason);
        return Err(Box::new((
            StatusCode::TOO_MANY_REQUESTS,
            HeaderMap::new(),
            Json(e.wire()),
        )));
    }
    let entry_prices = entry.price_set();
    let priced = entry.priced || crate::costing::is_priced(&entry_prices);
    // Mint the first single-use credential ref via the platform-workspace
    // broker. The invoke contract requires `credential_ref` (422 without
    // one), so a missing/unresolvable provider row or a broker failure
    // fails closed here with 503 — before any reservation exists to roll
    // back, and provider-runtime is never sent an unauthenticated request.
    // Retry attempts mint fresh refs (see `run_chat`).
    if provider_uuid.is_empty() {
        let e = AppError::new(
            ErrorCode::DatabaseError,
            503,
            "credential broker requires a resolved provider",
        );
        return Err(Box::new((
            StatusCode::SERVICE_UNAVAILABLE,
            HeaderMap::new(),
            Json(e.wire()),
        )));
    }
    let credential_ref = match state
        .deps
        .mint_credential_ref(
            &provider_uuid,
            gate.request_id,
            Some(gate.rctx.remaining_ms()),
        )
        .await
    {
        Ok(r) => r,
        Err(e) => {
            // Fail closed 503: never send provider-runtime an unbacked request. The broker
            // stub/HTTP layer already classifies (503 when unreachable).
            let status = StatusCode::from_u16(e.status).unwrap_or(StatusCode::SERVICE_UNAVAILABLE);
            return Err(Box::new((status, HeaderMap::new(), Json(e.wire()))));
        }
    };
    let decision = limits::check_request(
        &state.cache,
        key_ctx,
        &provider_uuid,
        &model_row_uuid,
        gate.estimated_tokens,
        gate.estimated_cost,
        Some(gate.request_id),
        org_cap.as_ref(),
        &chrono::Utc::now(),
    )
    .await;
    if !decision.allowed {
        return Err(Box::new(denied(
            &decision,
            decision
                .reason
                .clone()
                .unwrap_or_else(|| "rate_limited".into())
                .as_str(),
        )));
    }
    let mut invoke = gate.invoke.clone();
    invoke.request_id = gate.request_id.into();
    invoke.deadline_ms = 0; // filled by the caller from the RequestContext
    invoke.service_identity = state.config.service_identity.clone();
    invoke.credential_ref = Some(credential_ref);
    Ok(Prepared {
        bearer_key_id: key_ctx.key_id.clone(),
        provider_id: provider_uuid,
        model_id: model_row_uuid,
        model_identifier: gate.model_identifier.into(),
        entry_model_id: entry.model_id.clone(),
        entry_provider_label: entry
            .provider_type
            .clone()
            .unwrap_or_else(|| gate.provider_hint.into())
            .to_lowercase(),
        entry_prices,
        pricing_pin: entry.pricing_pin.clone(),
        priced,
        org_cap,
        invoke,
        history_text: gate.history_text.into(),
        source: String::new(),
        session_key: gate.rctx.session_key.clone(),
        ctx: key_ctx.clone(),
    })
}

/// Catalog miss ⇒ unpriced entry pinned `registered-model`, never blocks on
/// transport or malformed-catalog errors. (A scoped 404 is denied in
/// `enforce` before this fallback is reached.)
fn default_entry(
    result: Result<crate::providers::ModelEntry, AppError>,
    model_id: &str,
) -> crate::providers::ModelEntry {
    result.unwrap_or(crate::providers::ModelEntry {
        model_id: model_id.into(),
        name: model_id.into(),
        priced: false,
        pricing_pin: Some("registered-model".into()),
        ..Default::default()
    })
}

/// Guardrail pre gate: resolve (catalog) then evaluate. Blocks raise 403
/// `guardrail_blocked: <policy>: <category>` (category only — external/model
/// text never reaches the message).
///
/// Exactly one evaluator runs per stage: when the catalog resolves
/// policies locally the in-process deterministic engine decides (remote kinds
/// still degrade via [`remote_eval_unavailable`], never via the
/// `RemoteEvaluator` seam); when nothing is resolved, one enforcement-level
/// `guardrail-eval` call decides. Never both (no double evaluation and no
/// double trigger writes). Live `HttpPorts::policies()` returns `vec![]` by
/// construction, so the live path always takes the remote branch.
///
/// Fail polarity (`enforcement.py:333-412`): a dead evaluator is fail-open
/// unless an applied blocking pre policy demands `failure_action == block`,
/// in which case it is a 403 `guardrail_blocked: <policy>: blocked`.
async fn guardrail_pre<C: Cache, D: ProviderPorts>(
    state: &AppState<C, D>,
    prep: &Prepared,
    text: &str,
    rctx: &RequestContext,
) -> Result<Option<String>, AppError> {
    let policies = state.deps.policies("pre").await;
    if !policies.is_empty() {
        return guardrail_pre_local(&policies, text).await;
    }
    let call = guardrail_call(prep, "pre", text, None, false, rctx);
    match state.deps.evaluate(&call).await {
        Ok(outcome) => match outcome.action() {
            "blocked" => Err(AppError::forbidden(outcome.blocked_message())),
            "warned" => {
                let notice = outcome
                    .warned_notice()
                    .unwrap_or_else(|| "guardrail: warned".into());
                tracing::info!(notice = %notice, "guardrail warn");
                Ok(Some(notice))
            }
            "fallback_continued" => {
                tracing::warn!(
                    request_id = %rctx.request_id,
                    "guardrail evaluator degraded (fallback_continued)"
                );
                Ok(None)
            }
            _ => Ok(None),
        },
        Err(kind) => {
            // Live transport death is fail-open by construction: `policies` is
            // always empty here (early return above), so this is `Ok(())`
            // today — policy resolution is not wired on the live path, and
            // this edge has no guardrail tables to re-resolve. The call keeps
            // `bridge_fail_closed` total for staged non-empty callers (none
            // in-tree) without blocking live.
            bridge_fail_closed(&policies)?;
            tracing::warn!(
                failure = %kind,
                request_id = %rctx.request_id,
                "guardrail pre evaluation failed (fail-open)"
            );
            Ok(None)
        }
    }
}

/// `_bridge_fail_closed` (`enforcement.py:361-412`): evaluator death becomes
/// a 403 only when an applied blocking pre policy has
/// `failure_action == block`; otherwise the caller stays fail-open. Trigger
/// row recording is not implemented on this edge (it has no guardrail tables).
fn bridge_fail_closed(policies: &[PolicyView]) -> Result<(), AppError> {
    let candidates: Vec<&PolicyView> = policies
        .iter()
        .filter(|p| {
            p.enforcement == "block"
                && p.failure_action == "block"
                && guardrails::policy_allows_pre(p)
        })
        .collect();
    let Some(top) = candidates
        .into_iter()
        .max_by_key(|p| guardrails::severity_rank(&p.severity))
    else {
        return Ok(());
    };
    Err(AppError::forbidden(format!(
        "guardrail_blocked: {}: blocked",
        top.name
    )))
}

/// In-process deterministic pre gate (policy rows resolved locally). Worst
/// verdict wins; mandatory-wins: no allow from another policy overrides.
/// Category allow-list only — structured validation (`invalid_structure`)
/// is never evaluated on this path (see `PolicyView`).
async fn guardrail_pre_local(
    policies: &[PolicyView],
    text: &str,
) -> Result<Option<String>, AppError> {
    let mut notices = vec![];
    let mut blocked: Vec<(&PolicyView, GuardrailEval)> = vec![];
    for policy in policies.iter().filter(|p| guardrails::policy_allows_pre(p)) {
        let mut remote = vec![];
        let mut failure = None;
        if !policy_remote_kinds(policy).is_empty() {
            // Remote evaluators stay remote; the stub degrades per failure_action.
            match remote_eval_unavailable().await {
                Ok(r) => remote.push(r),
                Err(kind) => failure = Some(kind),
            }
        }
        let result = guardrails::evaluate_deterministic(
            policy, text, &remote, failure,
            // No invocation corpus exists at pre-time on the stateless edge
            // (invocations are model output); None preserves the legacy
            // full-text path per evaluation.py.
            None,
        );
        match guardrails::effective_action(policy, &result) {
            "blocked" => blocked.push((policy, result)),
            "warned" => notices.push(format!(
                "guardrail {}: {}",
                policy.name,
                result
                    .categories
                    .first()
                    .cloned()
                    .unwrap_or_else(|| "warn".into())
            )),
            _ => {}
        }
    }
    if let Some((policy, result)) = blocked
        .into_iter()
        .max_by_key(|(p, _)| guardrails::severity_rank(&p.severity))
    {
        let category = result
            .categories
            .first()
            .cloned()
            .unwrap_or_else(|| "blocked".into());
        return Err(AppError::forbidden(format!(
            "guardrail_blocked: {}: {category}",
            policy.name
        )));
    }
    Ok(if notices.is_empty() {
        None
    } else {
        Some(notices.join("; "))
    })
}

fn policy_remote_kinds(policy: &PolicyView) -> Vec<String> {
    // Kinds are encoded as `remote:<kind>` category markers by the resolver.
    // Staged-test-only contract: markers share the `categories` vec with
    // the allow-list (no in-tree producer separates them), so a remote-only
    // policy also filters deterministic findings and any future
    // plain-category remote verdicts. Kept deliberately: splitting
    // `remote_kinds` off `PolicyView` buys nothing while the stub is the
    // only producer.
    policy
        .categories
        .clone()
        .unwrap_or_default()
        .into_iter()
        .filter_map(|c| c.strip_prefix("remote:").map(str::to_string))
        .collect()
}

/// No remote evaluators wired in-process: degrade per failure_action.
async fn remote_eval_unavailable() -> Result<GuardrailEval, String> {
    Err("remote evaluator unavailable".into())
}

/// Provider-family hint → the `ProviderType` enum spelling
/// (`models/provider.py:22-32`), or None when the hint is not a known family.
/// `provider_type` is only a repository/pricing hint for the catalog: never
/// send a bare label, and never guess an ambiguous alias (`google` addresses
/// both GEMINI and VERTEX_AI).
fn provider_type_for_hint(hint: &str) -> Option<&'static str> {
    match hint.trim().to_ascii_lowercase().as_str() {
        "openai" => Some("OPENAI"),
        "anthropic" | "anthropic_messages" => Some("ANTHROPIC_MESSAGES"),
        "gemini" => Some("GEMINI"),
        "vertex" | "vertex_ai" => Some("VERTEX_AI"),
        "bedrock" | "bedrock_converse" => Some("BEDROCK_CONVERSE"),
        "custom" => Some("CUSTOM"),
        _ => None,
    }
}

/// UUID-typed metadata only: the endpoint's Pydantic fields are `uuid.UUID`
/// (`api/evals/internal.py:57-65`), so a label (e.g. a model slug) would 422
/// the whole call. Python always has row UUIDs; this edge forwards what it has.
fn uuid_field(value: &str) -> Option<String> {
    uuid::Uuid::parse_str(value.trim())
        .ok()
        .map(|u| u.to_string())
}

/// One guardrail-eval call built from the prepared request + ingress context.
fn guardrail_call(
    prep: &Prepared,
    stage: &str,
    text: &str,
    action_text: Option<String>,
    allow_block: bool,
    rctx: &RequestContext,
) -> GuardrailCall {
    GuardrailCall {
        stage: stage.into(),
        text: text.into(),
        action_text,
        user_id: uuid_field(&prep.ctx.user_id),
        org_id: prep.ctx.org_id.as_deref().and_then(uuid_field),
        provider_id: uuid_field(&prep.provider_id),
        model_id: uuid_field(&prep.model_id),
        api_key_id: uuid_field(&prep.bearer_key_id),
        source: prep.source.clone(),
        endpoint: Some(prep.invoke.endpoint.clone()),
        request_id: Some(rctx.request_id.clone()),
        generation_id: None,
        allow_block,
        deadline_ms: Some(rctx.remaining_ms()),
    }
}

/// Post-stage action corpus: assistant text + emitted tool_use
/// (`_shared.py::_guardrail_post_action_text` parity). Tool definitions
/// never exist post-side.
fn guardrail_post_action_text(text: &str, tool_calls: &[serde_json::Value]) -> Option<String> {
    let mut parts = vec![];
    if !text.trim().is_empty() {
        parts.push(text.to_string());
    }
    for call in tool_calls {
        if let Some(name) = call
            .get("name")
            .and_then(|v| v.as_str())
            .filter(|s| !s.is_empty())
        {
            parts.push(format!("tool_call:{name}"));
        }
        if let Some(args) = call
            .get("arguments")
            .and_then(|v| v.as_str())
            .filter(|s| !s.is_empty())
        {
            parts.push(args.chars().take(2000).collect());
        }
    }
    if parts.is_empty() {
        None
    } else {
        Some(parts.join("\n"))
    }
}

/// Guardrail post audit: never raises, never touches usage counters, never
/// changes delivered bytes. Returns the worst action so a non-streaming
/// caller can withhold a blocked `buffer_then_inspect` output. Streaming
/// callers pass `allow_block=false`: a blocked verdict is logged here and
/// never downgraded (`enforcement.py:100-156`).
///
/// Exactly one evaluator runs per stage: local policies resolve to
/// `guardrail_post_local`, otherwise one enforcement-level `guardrail-eval`
/// call decides. Never both.
async fn guardrail_post<C: Cache, D: ProviderPorts>(
    state: &AppState<C, D>,
    prep: &Prepared,
    text: &str,
    tool_calls: &[serde_json::Value],
    allow_block: bool,
    rctx: &RequestContext,
) -> &'static str {
    let action_text = guardrail_post_action_text(text, tool_calls);
    if text.trim().is_empty()
        && action_text
            .as_deref()
            .map(str::trim)
            .unwrap_or("")
            .is_empty()
    {
        // An emitted tool_use with no surrounding text is still an invocation
        // attempt; only a fully empty corpus short-circuits
        // (`enforcement.py:119-122`).
        return "allowed";
    }
    let policies = state.deps.policies("post").await;
    if !policies.is_empty() {
        return guardrail_post_local(&policies, text, action_text.as_deref());
    }
    let call = guardrail_call(prep, "post", text, action_text, allow_block, rctx);
    match state.deps.evaluate(&call).await {
        Ok(outcome) => match outcome.action() {
            "blocked" => {
                if !allow_block {
                    tracing::warn!(
                        request_id = %rctx.request_id,
                        "guardrail post block unactionable (delivery already happened)"
                    );
                }
                "blocked"
            }
            "warned" => "warned",
            "fallback_continued" => "fallback_continued",
            _ => "allowed",
        },
        Err(kind) => {
            // Post never raises: an evaluator failure is an audit miss, not a
            // request failure (`enforcement.py:415-422`).
            tracing::warn!(failure = %kind, request_id = %rctx.request_id, "guardrail post evaluation failed");
            "allowed"
        }
    }
}

/// In-process deterministic post audit (policy rows resolved locally).
/// Remote kinds degrade per `failure_action` without touching the
/// `RemoteEvaluator` seam (no double-eval): the in-process stub always fails,
/// so a remote-kind policy with `failure_action == block` blocks here, exactly
/// like `guardrail_pre_local` (`evaluation.py:93-99` parity). Sync by
/// construction — no await, no transport, never raises.
/// Like the pre path, structured validation (`invalid_structure`) is
/// never evaluated here (see `PolicyView`).
pub fn guardrail_post_local(
    policies: &[PolicyView],
    text: &str,
    action_text: Option<&str>,
) -> &'static str {
    let mut worst = "allowed";
    for policy in policies
        .iter()
        .filter(|p| guardrails::policy_allows_post(p))
    {
        // Mirror `guardrail_pre_local`: remote evaluators stay remote; the
        // stub degrades per failure_action. Sync (no `await`): the stub always
        // fails, so inline the failure without a transport call.
        let failure = if policy_remote_kinds(policy).is_empty() {
            None
        } else {
            Some("remote evaluator unavailable".to_string())
        };
        let result = guardrails::evaluate_deterministic(policy, text, &[], failure, action_text);
        let action = guardrails::effective_action(policy, &result);
        if guardrails::action_rank(action) > guardrails::action_rank(worst) {
            worst = action;
        }
    }
    worst
}

async fn ledger_or_fail<C: Cache, D: ProviderPorts>(
    state: &AppState<C, D>,
    target: LedgerTarget,
    request_id: &str,
    row: &serde_json::Value,
    deadline_ms: Option<u64>,
) -> Result<(), AppError> {
    // Fail closed: propagate the append error so callers release the
    // reservation and never settle against an unaudited success.
    state
        .deps
        .ledger_append(target, request_id, row, deadline_ms)
        .await
}

// --- prompt-log capture (fail-open) ------------------------------------------

/// Prompt-log terminal status (`STATUSES`, `models/prompt_logging.py:24`).
/// Deliberately a separate vocabulary from the ledger's [`RequestStatus`]
/// (`success|failed|cancelled|regenerated`): the ledger word never crosses.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum PromptLogStatus {
    /// The API default (`PromptLogAppendRequest.status`, `internal.py:439`);
    /// every capture site still sets the status explicitly.
    #[default]
    Completed,
    Cancelled,
    Failed,
    /// Some assistant text was delivered before the stream died
    /// (`_shared.py:1544,1567`: `partial` when `result.text` is non-blank).
    Partial,
}

impl PromptLogStatus {
    /// Ledger word → prompt-log word. `regenerated` has no counterpart
    /// (`prompt_log_append.schema.json`) and maps to `failed` rather than
    /// inventing one; no call site produces it today.
    pub fn from_ledger(status: &str) -> Self {
        match status {
            "success" => Self::Completed,
            "cancelled" => Self::Cancelled,
            _ => Self::Failed,
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Self::Completed => "completed",
            Self::Cancelled => "cancelled",
            Self::Failed => "failed",
            Self::Partial => "partial",
        }
    }
}

/// Attribution the ledger row and the prompt-log delivery share, plus the
/// request-scoped values every capture repeats.
#[derive(Debug, Clone, Default)]
struct PromptLogFacts {
    user_id: String,
    org_id: Option<String>,
    api_key_id: String,
    provider_id: String,
    model_id: String,
    /// Prompt-log `SOURCES` (`models/prompt_logging.py:25`): the ingress
    /// plane, never a made-up "gateway" value the owner would 422.
    source: String,
    /// Ingress endpoint (`accounting.py:130`); the owner clips it to 64.
    endpoint: String,
    /// Unified sampling knobs, Python's `{temperature,max_tokens,top_p,stop}`
    /// filtered to the set ones (`accounting.py:115-122`).
    model_params: Option<serde_json::Value>,
    /// Cost-version pin; sent only when priced (`accounting.py:147`).
    pricing_version: Option<String>,
    priced: bool,
    /// `X-Tollma-Session-Key` from the ingress context (`accounting.py:134`).
    session_key: Option<String>,
}

impl PromptLogFacts {
    fn from_prepared(prep: &Prepared) -> Self {
        let inv = &prep.invoke;
        let mut params = serde_json::Map::new();
        if let Some(v) = inv.temperature {
            params.insert("temperature".into(), v.into());
        }
        if let Some(v) = inv.max_tokens {
            params.insert("max_tokens".into(), v.into());
        }
        if let Some(v) = inv.top_p {
            params.insert("top_p".into(), v.into());
        }
        if let Some(v) = &inv.stop {
            params.insert("stop".into(), serde_json::json!(v));
        }
        Self {
            user_id: prep.ctx.user_id.clone(),
            org_id: prep.ctx.org_id.clone(),
            api_key_id: prep.bearer_key_id.clone(),
            provider_id: prep.provider_id.clone(),
            model_id: prep.model_id.clone(),
            source: if prep.source == "internal" {
                "internal".into()
            } else {
                "external".into()
            },
            endpoint: inv.endpoint.clone(),
            model_params: (!params.is_empty()).then_some(serde_json::Value::Object(params)),
            pricing_version: prep.pricing_pin.clone(),
            priced: prep.priced,
            session_key: prep.session_key.clone(),
        }
    }
}

/// One capture's variable facts beyond attribution: the keyword arguments of
/// `_promptlog_capture` (`accounting.py:91-102`). Defaults mean "unknown" and
/// the field is omitted from the payload, never 0-filled or invented.
#[derive(Default)]
struct PromptLogCapture<'a> {
    status: PromptLogStatus,
    latency_ms: f64,
    input_text: Option<&'a str>,
    output_text: Option<&'a str>,
    error_code: Option<&'a str>,
    status_message: Option<&'a str>,
    usage: Option<&'a crate::costing::UsageTokens>,
    estimated: Option<bool>,
    total_tokens: Option<i64>,
    cost: Option<&'a crate::costing::CostBreakdown>,
    finish_reason: Option<&'a str>,
}

/// One capture payload for `POST /internal/v1/prompt-log-append`
/// (`PromptLogAppendRequest`, `internal.py:418-454`). Only what the gateway
/// can attest is sent: blank ids stay JSON null (a blank string would 422 the
/// uuid fields) and unknown fields are omitted, never invented.
///
/// `model_identifier` has no field in the contract
/// (`prompt_log_append.schema.json`, `additionalProperties: false`): the
/// prompt log keys the `AIModel` row UUID (`model_id`) only, never the label.
/// Fields Python sends that are omitted here, and why:
/// - `trace_id`: the gateway has no span/OTel id to attest.
/// - `conversation_id`: the gateway has no conversation lifecycle.
/// - `level`: no logging-level concept exists on this edge.
/// - `generation_id`: sent as null (no generation lifecycle on this edge).
///
/// Bodies (`input_text`/`output_text`) travel as plain text exactly like
/// Python: the owner clips and encrypts them (`capture.py:88-115`). The
/// gateway NEVER logs their content locally.
fn prompt_log_payload(
    facts: &PromptLogFacts,
    request_id: &str,
    capture: PromptLogCapture<'_>,
) -> serde_json::Value {
    use serde_json::Value;
    let uuid = |s: &str| {
        if s.trim().is_empty() {
            Value::Null
        } else {
            Value::String(s.into())
        }
    };
    // Persisted as String(128) (`capture.py:108`) and bounded by the API field
    // (`internal.py:437`); the ingress X-Request-ID is unbounded, so clip by
    // code points exactly like Python's `[:128]`.
    let request_id: String = request_id.chars().take(128).collect();
    let mut payload = serde_json::json!({
        "request_id": request_id,
        // Generations are a platform-workspace lifecycle the gateway does
        // not own yet, so this is always null. A null generation id never
        // dedupes (`internal.py:411-413`), so each delivery stays its own row.
        "generation_id": Value::Null,
        "user_id": uuid(&facts.user_id),
        "org_id": facts.org_id.as_deref().map_or(Value::Null, uuid),
        "api_key_id": uuid(&facts.api_key_id),
        // Server-derived from the resolving key's org, never client input
        // (`accounting.py:127-128`).
        "key_provenance": if facts.org_id.is_some() { "organization" } else { "personal" },
        "provider_id": uuid(&facts.provider_id),
        "model_id": uuid(&facts.model_id),
        "source": facts.source,
        // `capture.py:106`: endpoint is stored as `(endpoint or "")[:64]`.
        "endpoint": facts.endpoint.chars().take(64).collect::<String>(),
        "status": capture.status.as_str(),
        "latency_ms": capture.latency_ms,
        "allow_store": true,
    });
    if let Some(text) = capture.input_text {
        payload["input_text"] = Value::String(text.into());
    }
    if let Some(text) = capture.output_text {
        payload["output_text"] = Value::String(text.into());
    }
    if let Some(usage) = capture.usage {
        payload["tokens"] = serde_json::json!({
            "prompt": usage.prompt,
            "completion": usage.completion,
        });
        // Accounting breakdown (`accounting.py:139-142`): total is null when
        // the provider never reported one, never 0-filled.
        payload["full_tokens"] = serde_json::json!({
            "total": capture.total_tokens,
            "cache_read": usage.cache_read,
            "cache_write": usage.cache_write,
            "reasoning": usage.reasoning,
        });
    }
    if let Some(estimated) = capture.estimated {
        payload["estimated"] = Value::Bool(estimated);
    }
    // Money only when priced (`accounting.py:143-147`): an unpriced call must
    // never look like a $0.00 one.
    if let Some(cost) = capture.cost.filter(|_| facts.priced) {
        // Decimal-as-string, matching the ledger envelope convention: a JSON
        // float round-trip can shift money by a micro.
        payload["cost"] = serde_json::json!({
            "input": crate::costing::py_money_str(cost.input_cost),
            "output": crate::costing::py_money_str(cost.output_cost),
            "total": crate::costing::py_money_str(cost.total_cost),
        });
        payload["currency"] = Value::String("USD".into());
    }
    if let Some(version) = facts.pricing_version.as_deref().filter(|_| facts.priced) {
        payload["pricing_version"] = Value::String(version.into());
    }
    if let Some(reason) = capture.finish_reason {
        payload["finish_reason"] = Value::String(reason.into());
    }
    if let Some(params) = &facts.model_params {
        payload["model_params"] = params.clone();
    }
    if let Some(key) = &facts.session_key {
        payload["session_key"] = Value::String(key.clone());
    }
    if let Some(message) = capture.status_message {
        payload["status_message"] = Value::String(message.into());
    }
    if let Some(code) = capture.error_code {
        payload["error_code"] = Value::String(code.into());
    }
    payload
}

/// Deliver one capture payload, fail-open: a prompt-log error is a warning
/// only and never changes the response or the ledger outcome
/// (`capture.py:1-6`). The call stays bounded by the caller's deadline.
async fn prompt_log_append<C: Cache, D: ProviderPorts>(
    state: &AppState<C, D>,
    request_id: &str,
    payload: &serde_json::Value,
    deadline_ms: Option<u64>,
) {
    if let Err(e) = state
        .deps
        .prompt_log_append(request_id, payload, deadline_ms)
        .await
    {
        tracing::warn!(
            error = %e,
            request_id = %request_id,
            "prompt-log append failed (fail-open)"
        );
    }
}

/// Client-disconnect capture: dropping the SSE body between terminal appends
/// leaves one terminal delivery, like Python's `CancelledError` /
/// `GeneratorExit` paths (`_shared.py:1536-1579`): `partial` when assistant
/// text was already delivered, `cancelled` when nothing was. `Drop` cannot
/// await, so the append is spawned; every explicit append disarms first so a
/// request never logs twice (with a null generation_id the owner cannot
/// dedupe).
struct PromptLogGuard<C: Cache, D: ProviderPorts> {
    state: Arc<AppState<C, D>>,
    facts: PromptLogFacts,
    rctx: RequestContext,
    started: Instant,
    armed: bool,
    /// Prompt text for the terminal capture (the owner encrypts it; the
    /// gateway never logs it).
    input_text: String,
    /// Assistant text delivered so far: the stream loop appends each delta,
    /// `Drop` reads it for `output_text` and the `partial`/`cancelled` split.
    delivered: Arc<std::sync::Mutex<String>>,
}

impl<C: Cache, D: ProviderPorts> PromptLogGuard<C, D> {
    fn new(
        state: Arc<AppState<C, D>>,
        facts: PromptLogFacts,
        rctx: RequestContext,
        started: Instant,
        input_text: String,
        delivered: Arc<std::sync::Mutex<String>>,
    ) -> Self {
        Self {
            state,
            facts,
            rctx,
            started,
            armed: true,
            input_text,
            delivered,
        }
    }
    fn disarm(&mut self) {
        self.armed = false;
    }
}

impl<C: Cache, D: ProviderPorts> Drop for PromptLogGuard<C, D> {
    fn drop(&mut self) {
        if !self.armed {
            return;
        }
        let output = match self.delivered.lock() {
            Ok(text) => text.clone(),
            Err(poisoned) => poisoned.into_inner().clone(),
        };
        // `partial` iff text was delivered: Python's
        // `"partial" if (result.text or "").strip() else "cancelled"`
        // (`_shared.py:1544,1567`).
        let status = if output.trim().is_empty() {
            PromptLogStatus::Cancelled
        } else {
            PromptLogStatus::Partial
        };
        let payload = prompt_log_payload(
            &self.facts,
            &self.rctx.request_id,
            PromptLogCapture {
                status,
                latency_ms: self.started.elapsed().as_secs_f64() * 1000.0,
                input_text: Some(&self.input_text),
                output_text: Some(&output),
                ..Default::default()
            },
        );
        let state = self.state.clone();
        let request_id = self.rctx.request_id.clone();
        let deadline_ms = Some(self.rctx.remaining_ms());
        // Drop cannot await: hand the append to the runtime (same pattern as
        // `ClaimGuard`); outside a runtime there is nothing to notify anyway.
        if let Ok(handle) = tokio::runtime::Handle::try_current() {
            handle.spawn(async move {
                prompt_log_append(&state, &request_id, &payload, deadline_ms).await;
            });
        }
    }
}

// --- handlers ------------------------------------------------------------------

/// Ingress shape decoder (kept as an alias: 4 use sites — `run_chat` plus the
/// three shape handlers — inlining would repeat the fn type each time).
type Translator = fn(&serde_json::Value) -> Result<TranslatedRequest, AppError>;

async fn openai_chat<C: Cache, D: ProviderPorts>(
    State(state): State<Arc<AppState<C, D>>>,
    Extension(rctx): Extension<RequestContext>,
    peer: PeerIp,
    headers: HeaderMap,
    body: Bytes,
) -> Response {
    let peer = peer.0;
    run_chat(
        state,
        rctx,
        headers,
        peer,
        body,
        from_openai_chat,
        "external",
    )
    .await
}

async fn responses_chat<C: Cache, D: ProviderPorts>(
    State(state): State<Arc<AppState<C, D>>>,
    Extension(rctx): Extension<RequestContext>,
    peer: PeerIp,
    headers: HeaderMap,
    body: Bytes,
) -> Response {
    let peer = peer.0;
    run_chat(state, rctx, headers, peer, body, from_responses, "external").await
}

async fn anthropic_chat<C: Cache, D: ProviderPorts>(
    State(state): State<Arc<AppState<C, D>>>,
    Extension(rctx): Extension<RequestContext>,
    peer: PeerIp,
    headers: HeaderMap,
    body: Bytes,
) -> Response {
    let peer = peer.0;
    run_chat(
        state,
        rctx,
        headers,
        peer,
        body,
        from_anthropic_messages,
        "external",
    )
    .await
}

#[allow(clippy::too_many_lines)]
async fn run_chat<C: Cache, D: ProviderPorts>(
    state: Arc<AppState<C, D>>,
    rctx: RequestContext,
    headers: HeaderMap,
    peer: Option<IpAddr>,
    raw_body: Bytes,
    translate: Translator,
    // `external` for the public edge, `internal` for `/api/v1/gateway/chat`
    // (`_shared.py:639,707` guardrail source parity).
    source: &'static str,
) -> Response {
    let started = Instant::now();
    let request_id = rctx.request_id.clone();
    // 1. authenticate first (401 before any 422; invalid stays 401 verbatim;
    // dependency outage is 503, never masked as an invalid key). `x-api-key`
    // and Bearer share one parse.
    let key_ctx = match authenticate_key(&state, &headers, &rctx).await {
        Ok(k) => k,
        Err(e) => return e.into_response(),
    };
    // Body-shape validation after auth (422 on JSON syntax or shape
    // violations, verbatim messages).
    let payload = match parse_json_body(&raw_body) {
        Ok(v) => v,
        Err(e) => return e.into_response(),
    };
    let t = match translate(&payload) {
        Ok(t) => t,
        Err(e) => return e.into_response(),
    };
    // Provider-family hint only: model identity is the catalog row UUID
    // resolved inside `enforce`. A bare identifier carries no hint.
    let provider_hint = t
        .model_identifier
        .split_once('/')
        .map(|(p, _)| p.to_string())
        .unwrap_or_default();
    // history text = system + message contents (`as_chat_messages` parity).
    let mut history_parts = vec![];
    if let Some(system) = &t.system {
        history_parts.push(system.clone());
    }
    history_parts.extend(t.messages.iter().map(|m| m.content.clone()));
    let history_text = history_parts.join("\n");
    // Prompt-only token estimate, priced through the shared engine using
    // a pre-claim catalog hint (unpriced when the catalog cannot answer).
    let estimated_tokens = estimate_tokens(&history_text);
    let entry_hint = default_entry(
        state
            .deps
            .model_entry(
                provider_type_for_hint(&provider_hint),
                &t.model_identifier,
                &ModelEntryScope::from_key_context(&key_ctx),
                Some(rctx.remaining_ms()),
            )
            .await,
        &t.model_identifier,
    );
    let hint_prices = entry_hint.price_set();
    let estimated_cost = calculate(
        &crate::costing::UsageTokens {
            prompt: estimated_tokens,
            ..Default::default()
        },
        &hint_prices,
    )
    .total_cost;
    let invoke = InvokeRequest {
        endpoint: t.endpoint.clone(),
        model_identifier: t.model_identifier.clone(),
        messages: t.messages.clone(),
        stream: t.stream,
        system: t.system.clone(),
        max_tokens: t.max_tokens,
        temperature: t.temperature,
        top_p: t.top_p,
        stop: t.stop.clone(),
        tools: t.tools.clone(),
        tool_choice: t.tool_choice.clone(),
        reasoning_level: t.reasoning_level.clone(),
        prompt: t.prompt.clone(),
        media_options: t.media_options.clone(),
        raw: t.raw.clone(),
        request_id: String::new(),
        deadline_ms: 0,
        credential_ref: None,
        service_identity: String::new(),
        idempotency_key: None,
        response_format: t.response_format.clone(),
    };
    // 2. Idempotency claim, before the gate/reservation (Python
    // `execute_unified` claims before `_prepare`): shape-exact fingerprint,
    // mismatch under the same key → 422. Replays and waits return here, so
    // losers never reserve counters.
    let idempotency_key = match idempotency::normalize_key(rctx.idempotency_key.as_deref()) {
        Ok(k) => k,
        Err(e) => return e.into_response(),
    };
    let fingerprint = idempotency::fingerprint_value(&idempotency_fingerprint_parts(&invoke));
    let claim = match idempotency::begin(
        &state.cache,
        &key_ctx.key_id,
        idempotency_key.as_deref(),
        &fingerprint,
    )
    .await
    {
        Ok(c) => c,
        Err(e) => return e.into_response(),
    };
    if let Some(claim) = &claim {
        match claim.status {
            idempotency::ClaimStatus::Replay => {
                // `stored` is Some by construction for replays; a missing
                // body degrades to 500 rather than panicking.
                match claim.stored.as_ref() {
                    Some(stored) => {
                        // Rebuilt through the live per-format builders
                        // (`_replay_stored` parity): full success shape,
                        // zero provider I/O, zero accounting.
                        return replay_stored(
                            t.stream,
                            &t.response_format,
                            &t.model_identifier,
                            stored,
                        );
                    }
                    None => {
                        return AppError::new(
                            ErrorCode::DatabaseError,
                            500,
                            "idempotency replay unavailable",
                        )
                        .into_response();
                    }
                }
            }
            idempotency::ClaimStatus::Wait => {
                match idempotency::wait_for_result(
                    &state.cache,
                    &claim.redis_key,
                    std::time::Duration::from_secs_f64(idempotency::WAIT_TIMEOUT_SECS),
                )
                .await
                {
                    Some(stored) => {
                        return replay_stored(
                            t.stream,
                            &t.response_format,
                            &t.model_identifier,
                            &stored,
                        );
                    }
                    None => return idempotency::conflict_in_progress(5).into_response(),
                }
            }
            idempotency::ClaimStatus::Execute => {}
        }
    }
    // 3-7. ordered gate (winner only: reserves counters)
    let ip = client_ip(&headers, peer, &trusted_proxies_raw());
    let mut prep = match enforce(
        &state,
        &key_ctx,
        Gate {
            provider_hint: &provider_hint,
            model_identifier: &t.model_identifier,
            estimated_tokens,
            estimated_cost: &estimated_cost,
            request_id: &request_id,
            rctx: &rctx,
            client_ip: ip.as_deref(),
            invoke: &invoke,
            history_text: &history_text,
        },
    )
    .await
    {
        Ok(p) => p,
        Err(e) => {
            // A denied winner never keeps its claim (Python fails it on
            // `_LimitsDenied`): same-key retries resolve instead of waiting.
            if let Some(claim) = &claim {
                idempotency::fail(&state.cache, &claim.redis_key).await;
            }
            let (s, h, payload) = *e;
            return (s, h, payload).into_response();
        }
    };
    prep.invoke.deadline_ms = rctx.outgoing_deadline_ms();
    prep.source = source.into();
    // 8. guardrail pre
    if let Err(e) = guardrail_pre(&state, &prep, &history_text, &rctx).await {
        if let Some(claim) = &claim {
            idempotency::fail(&state.cache, &claim.redis_key).await;
        }
        limits::record_usage(
            &state.cache,
            &prep.ctx,
            0,
            &Decimal::ZERO,
            &prep.provider_id,
            &prep.model_id,
            Some(&request_id),
            prep.org_cap.as_ref(),
            &chrono::Utc::now(),
        )
        .await;
        return e.into_response();
    }
    // 9. Provider-runtime invoke (breaker-guarded). The timeout is computed
    // once here — the OpenAI family timeout clamped to the remaining
    // request deadline — and passed to both paths below; it is not derived
    // from the resolved provider family.
    let timeout = state.config.call_timeout_secs(
        rctx.remaining_ms(),
        crate::breaker::provider_timeout(Some("openai")),
    );
    let provider_key = format!("{}:{}", prep.provider_id, prep.model_id);
    if t.stream {
        return stream_chat(
            state,
            prep,
            claim.map(|c| (c.redis_key, c.fingerprint)),
            timeout,
            &provider_key,
            rctx,
            started,
        )
        .await;
    }
    // Single-use refs die on first redemption: each retry attempt
    // mints a FRESH ref, or the retry reuses a consumed ref, always 404s,
    // and masks the real provider error with MODEL_NOT_FOUND.
    let attempts = std::sync::Arc::new(std::sync::atomic::AtomicU32::new(0));
    let result = state
        .breakers
        .guarded_call(Some(&provider_key), 3, false, || {
            let state = state.clone();
            let mut req = prep.invoke.clone();
            let attempts = attempts.clone();
            let provider_uuid = prep.provider_id.clone();
            let request_id = request_id.clone();
            let retry_ctx = rctx.clone();
            async move {
                let n = attempts.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
                if n > 0 {
                    // Fresh remaining budget per attempt, never the ingress snapshot.
                    req.credential_ref = Some(
                        state
                            .deps
                            .mint_credential_ref(
                                &provider_uuid,
                                &request_id,
                                Some(retry_ctx.remaining_ms()),
                            )
                            .await?,
                    );
                }
                state.deps.invoke_once(&req, timeout).await
            }
        })
        .await;
    let result: ChatResultData = match result {
        Ok(r) => r,
        Err(e) => {
            if let Some(claim) = &claim {
                idempotency::fail(&state.cache, &claim.redis_key).await;
            }
            limits::record_usage(
                &state.cache,
                &prep.ctx,
                0,
                &Decimal::ZERO,
                &prep.provider_id,
                &prep.model_id,
                Some(&request_id),
                prep.org_cap.as_ref(),
                &chrono::Utc::now(),
            )
            .await;
            // Failed-attempt audit row (Python `_log_request(status="failed")`
            // parity): zero usage, NULL cost — best-effort, never masks the
            // provider error.
            let failed_row = api_log_row(
                &prep,
                &request_id,
                "failed",
                Some(&e.code_str()),
                None,
                None,
                None,
                false,
                started.elapsed().as_secs_f64() * 1000.0,
                false,
            );
            let _ = state
                .deps
                .ledger_append(
                    LedgerTarget::ApiRequestLogs,
                    &request_id,
                    &failed_row,
                    Some(rctx.remaining_ms()),
                )
                .await;
            // Prompt-log capture mirrors the failed attempt (fail-open):
            // the prompt the gateway saw, the empty output the failure never
            // generated, the attested error code and message
            // (`_shared.py:930-934`).
            let payload = prompt_log_payload(
                &PromptLogFacts::from_prepared(&prep),
                &request_id,
                PromptLogCapture {
                    status: PromptLogStatus::Failed,
                    latency_ms: started.elapsed().as_secs_f64() * 1000.0,
                    input_text: Some(&history_text),
                    output_text: Some(""),
                    error_code: Some(&e.code_str()),
                    status_message: Some(&e.message),
                    ..Default::default()
                },
            );
            prompt_log_append(&state, &request_id, &payload, Some(rctx.remaining_ms())).await;
            // Proxy provider signal unchanged; edge mapping stays byte-identical.
            return provider_error_response(e);
        }
    };
    // 10. Finalize costing (terminal usage, NULL-when-unpriced, estimate fallback).
    let (usage, estimated) = finalize_usage(&result, &history_text);
    let breakdown = calculate(&usage, &prep.entry_prices);
    let total = usage.prompt + usage.completion;
    // 11. Ledger append (fail-closed), then settle (refund on ledger
    // failure). The guardrail post audit further below runs after both
    // and does not feed these values.
    let latency_ms = started.elapsed().as_secs_f64() * 1000.0;
    let priced_total = if prep.priced {
        Some(breakdown.total_cost)
    } else {
        None
    };
    let row = api_log_row(
        &prep,
        &request_id,
        "success",
        None,
        Some(&usage),
        Some(total),
        priced_total,
        estimated,
        latency_ms,
        false,
    );
    if let Err(e) = ledger_or_fail(
        &state,
        LedgerTarget::ApiRequestLogs,
        &request_id,
        &row,
        Some(rctx.remaining_ms()),
    )
    .await
    {
        if let Some(claim) = &claim {
            idempotency::fail(&state.cache, &claim.redis_key).await;
        }
        // Fail closed with NO settle — release the reservation
        // (`_release_reservation` parity: reconcile 0/0 so the estimate is
        // refunded and nothing billable is recorded).
        limits::record_usage(
            &state.cache,
            &prep.ctx,
            0,
            &Decimal::ZERO,
            &prep.provider_id,
            &prep.model_id,
            Some(&request_id),
            prep.org_cap.as_ref(),
            &chrono::Utc::now(),
        )
        .await;
        // The failed ledger write is still captured before the terminal
        // response (fail-open), matching the Python except path that logs the
        // failure and prompt-logs it (`_shared.py:930-934`): failed status,
        // attested error, no invented usage.
        let payload = prompt_log_payload(
            &PromptLogFacts::from_prepared(&prep),
            &request_id,
            PromptLogCapture {
                status: PromptLogStatus::Failed,
                latency_ms: started.elapsed().as_secs_f64() * 1000.0,
                input_text: Some(&history_text),
                output_text: Some(""),
                error_code: Some(&e.code_str()),
                status_message: Some(&e.message),
                ..Default::default()
            },
        );
        prompt_log_append(&state, &request_id, &payload, Some(rctx.remaining_ms())).await;
        return e.into_response();
    }
    limits::record_usage(
        &state.cache,
        &prep.ctx,
        total,
        if prep.priced {
            &breakdown.total_cost
        } else {
            &Decimal::ZERO
        },
        &prep.provider_id,
        &prep.model_id,
        Some(&request_id),
        prep.org_cap.as_ref(),
        &chrono::Utc::now(),
    )
    .await;
    // Guardrail post audit (never raises, never touches counters): this
    // non-streaming path may withhold a blocked buffer_then_inspect verdict.
    // A blocked verdict replaces the delivered text with a withheld marker
    // in the response, the prompt-log capture, and the stored idempotency
    // outcome — never the blocked text (`_shared.py:878-899`). The ledger
    // row above carries no text and is unaffected.
    let post_action =
        guardrail_post(&state, &prep, &result.text, &result.tool_calls, true, &rctx).await;
    let result_text = if post_action == "blocked" {
        "[withheld by guardrail policy]".to_string()
    } else {
        result.text.clone()
    };
    // Prompt-log capture of the delivered generation (fail-open, after the
    // ledger write and the guardrail verdict): never changes the response or
    // the settle above. `output_text` is what the client gets, withheld
    // marker included, like Python (`_shared.py:885-891`).
    let payload = prompt_log_payload(
        &PromptLogFacts::from_prepared(&prep),
        &request_id,
        PromptLogCapture {
            status: PromptLogStatus::Completed,
            latency_ms,
            input_text: Some(&history_text),
            output_text: Some(&result_text),
            usage: Some(&usage),
            estimated: Some(estimated),
            total_tokens: Some(total),
            cost: Some(&breakdown),
            finish_reason: result.finish_reason.as_deref(),
            ..Default::default()
        },
    );
    prompt_log_append(&state, &request_id, &payload, Some(rctx.remaining_ms())).await;
    // Stored outcome mirrors Python `_stored_chat_outcome` field-for-field
    // so either edge can rebuild a replay from it (cross-edge Valkey).
    let outcome = serde_json::json!({
        "kind": "chat", "text": result_text,
        "usage": {"prompt": usage.prompt, "completion": usage.completion, "total": total,
                  "cache_read": usage.cache_read, "cache_write": usage.cache_write,
                  "reasoning": usage.reasoning},
        "total": total,
        "cost": {"input": crate::costing::py_money_str(breakdown.input_cost),
                 "output": crate::costing::py_money_str(breakdown.output_cost),
                 "total": crate::costing::py_money_str(breakdown.total_cost),
                 "cache_read": crate::costing::py_money_str(breakdown.cache_read_cost),
                 "cache_write": crate::costing::py_money_str(breakdown.cache_write_cost),
                 "reasoning": crate::costing::py_money_str(breakdown.reasoning_cost)},
        "tool_calls": normalized_tool_calls(&result.tool_calls),
        "finish_reason": result.finish_reason,
        "estimated": estimated,
        "model_identifier": prep.model_identifier,
        "endpoint": prep.invoke.endpoint,
        "provider_label": prep.entry_provider_label,
        "model_label": prep.entry_model_id,
    });
    if let Some(claim) = &claim {
        idempotency::complete(&state.cache, &claim.redis_key, &claim.fingerprint, &outcome).await;
    }
    let tool_calls = normalized_tool_calls(&result.tool_calls);
    let payload = match format_of(&prep.invoke.response_format) {
        StreamFormat::Openai => sse::chat_completion_payload(
            &prep.model_identifier,
            &result_text,
            &result.tool_calls,
            &usage,
            total,
            chrono::Utc::now().timestamp(),
            &format!(
                "chatcmpl-{}",
                &uuid::Uuid::new_v4().simple().to_string()[..24]
            ),
        ),
        StreamFormat::Responses => sse::responses_payload(
            &prep.model_identifier,
            &result_text,
            &tool_calls,
            &usage,
            total,
            chrono::Utc::now().timestamp(),
            &format!("resp_{}", &uuid::Uuid::new_v4().simple().to_string()[..24]),
        ),
        StreamFormat::Anthropic => sse::anthropic_payload(
            &prep.model_identifier,
            &result_text,
            &tool_calls,
            &usage,
            &format!("msg_{}", &uuid::Uuid::new_v4().simple().to_string()[..24]),
        ),
    };
    Json(payload).into_response()
}

/// Fails an in-flight idempotency claim when its stream ends without an
/// explicit outcome (client disconnect / task cancellation). Disarmed on
/// every path that already completed or failed the claim. Python parity:
/// `_shared.py:1536-1538,1580-1583` marks the claim failed on disconnect and
/// ledger failure, so same-key retries never wait 30s and 409.
struct ClaimGuard<C: Cache> {
    cache: C,
    key: Option<String>,
}

impl<C: Cache> ClaimGuard<C> {
    fn new(cache: C, key: Option<String>) -> Self {
        Self { cache, key }
    }
    fn disarm(&mut self) {
        self.key = None;
    }
}

impl<C: Cache> Drop for ClaimGuard<C> {
    fn drop(&mut self) {
        let Some(key) = self.key.take() else { return };
        let cache = self.cache.clone();
        // Drop cannot await: hand the fail-mark to the runtime; outside a
        // runtime there is nothing to notify anyway.
        if let Ok(handle) = tokio::runtime::Handle::try_current() {
            handle.spawn(async move { idempotency::fail(&cache, &key).await });
        }
    }
}

/// Refund backstop for the pre-flight reservation: an SSE body dropped before
/// a terminal outcome (client disconnect, task cancellation) refunds the
/// reservation exactly once, mirroring Python's `CancelledError` /
/// `GeneratorExit` release (`_shared.py:1536-1579`). Disarmed on every
/// explicit settle or refund, so a completed request never refunds twice. The
/// refund pops the request-scoped reservation (`limits.py:783-795`), so a
/// stale guard can never touch another request's slot.
struct ReservationGuard<C: Cache> {
    cache: C,
    ctx: KeyContext,
    provider_id: String,
    model_id: String,
    request_id: String,
    org_cap: Option<Decimal>,
    armed: bool,
    /// Effective refunds dispatched; asserted by tests to prove exactly-once.
    #[cfg(test)]
    refunds: Arc<std::sync::atomic::AtomicUsize>,
}

impl<C: Cache> ReservationGuard<C> {
    fn new(
        cache: C,
        ctx: KeyContext,
        provider_id: String,
        model_id: String,
        request_id: String,
        org_cap: Option<Decimal>,
    ) -> Self {
        Self {
            cache,
            ctx,
            provider_id,
            model_id,
            request_id,
            org_cap,
            armed: true,
            #[cfg(test)]
            refunds: Arc::new(std::sync::atomic::AtomicUsize::new(0)),
        }
    }
    fn disarm(&mut self) {
        self.armed = false;
    }
    #[cfg(test)]
    fn refunds(&self) -> Arc<std::sync::atomic::AtomicUsize> {
        self.refunds.clone()
    }
}

impl<C: Cache> Drop for ReservationGuard<C> {
    fn drop(&mut self) {
        if !self.armed {
            return;
        }
        let cache = self.cache.clone();
        let ctx = self.ctx.clone();
        let provider_id = self.provider_id.clone();
        let model_id = self.model_id.clone();
        let request_id = self.request_id.clone();
        let org_cap = self.org_cap;
        #[cfg(test)]
        let refunds = self.refunds.clone();
        // Drop cannot await: hand the 0/0 refund to the runtime (same pattern
        // as `ClaimGuard`); outside a runtime there is nothing to release.
        if let Ok(handle) = tokio::runtime::Handle::try_current() {
            handle.spawn(async move {
                let refunded = limits::record_usage(
                    &cache,
                    &ctx,
                    0,
                    &Decimal::ZERO,
                    &provider_id,
                    &model_id,
                    Some(&request_id),
                    org_cap.as_ref(),
                    &chrono::Utc::now(),
                )
                .await;
                #[cfg(test)]
                if refunded {
                    refunds.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
                }
                #[cfg(not(test))]
                let _ = refunded;
            });
        }
    }
}

/// Disconnect ledger backstop: an SSE body dropped before a terminal outcome
/// still leaves its `cancelled` audit row, mirroring Python's `CancelledError` /
/// `GeneratorExit` paths (`_shared.py:1536-1579`: a best-effort
/// `status="cancelled"` record beside the refund and the prompt-log capture).
/// Disarmed on every explicit terminal append, so a finished request never
/// logs twice. The write is best-effort — the cancel record never masks a
/// response — and outside a runtime there is nothing to notify.
struct LedgerCancelGuard<C: Cache, D: ProviderPorts> {
    state: Arc<AppState<C, D>>,
    ident: LedgerIdentity,
    request_id: String,
    rctx: RequestContext,
    started: Instant,
    armed: bool,
}

impl<C: Cache, D: ProviderPorts> LedgerCancelGuard<C, D> {
    fn new(
        state: Arc<AppState<C, D>>,
        ident: LedgerIdentity,
        request_id: String,
        rctx: RequestContext,
        started: Instant,
    ) -> Self {
        Self {
            state,
            ident,
            request_id,
            rctx,
            started,
            armed: true,
        }
    }
    fn disarm(&mut self) {
        self.armed = false;
    }
}

impl<C: Cache, D: ProviderPorts> Drop for LedgerCancelGuard<C, D> {
    fn drop(&mut self) {
        if !self.armed {
            return;
        }
        let row = api_log_row_parts(
            &self.ident,
            &self.request_id,
            "cancelled",
            None,
            None,
            None,
            None,
            false,
            self.started.elapsed().as_secs_f64() * 1000.0,
            true,
        );
        let state = self.state.clone();
        let request_id = self.request_id.clone();
        let deadline_ms = Some(self.rctx.remaining_ms());
        // Drop cannot await: hand the best-effort append to the runtime (same
        // pattern as `ClaimGuard`); outside a runtime there is nothing to log.
        if let Ok(handle) = tokio::runtime::Handle::try_current() {
            handle.spawn(async move {
                let _ = state
                    .deps
                    .ledger_append(LedgerTarget::ApiRequestLogs, &request_id, &row, deadline_ms)
                    .await;
            });
        }
    }
}

async fn stream_chat<C: Cache, D: ProviderPorts>(
    state: Arc<AppState<C, D>>,
    prep: Prepared,
    claim_key: Option<(String, String)>, // (redis_key, fingerprint)
    timeout: f64,
    provider_key: &str,
    rctx: RequestContext,
    started: Instant,
) -> Response {
    let fmt = format_of(&prep.invoke.response_format);
    let mut formatter = StreamFormatter::new(fmt, &prep.model_identifier);
    let request_id = rctx.request_id.clone();
    // Owned clone: `remaining_ms()` recomputes against the same absolute
    // deadline at every ledger call inside the stream.
    let deadline_ctx = rctx.clone();
    let history_text = prep.history_text.clone();
    let provider_key = provider_key.to_string();
    // Disconnect backstop for the pre-flight reservation, armed before the
    // stream exists: even an SSE body dropped without its first poll still
    // releases the reservation (Python starts refunding at its first terminal
    // path, `_shared.py:1536-1579`). Disarmed on every explicit settle/refund.
    let mut reservation_guard = ReservationGuard::new(
        state.cache.clone(),
        prep.ctx.clone(),
        prep.provider_id.clone(),
        prep.model_id.clone(),
        request_id.clone(),
        prep.org_cap,
    );
    // Same disconnect backstop for the ledger audit (fail-open): armed until
    // a terminal path appends explicitly, like the reservation/prompt-log
    // guards above.
    let mut ledger_guard = LedgerCancelGuard::new(
        state.clone(),
        LedgerIdentity::from_prepared(&prep),
        request_id.clone(),
        rctx.clone(),
        started,
    );
    let stream = async_stream::stream! {
        // Cancellation backstop: if the client drops us, fail the claim.
        let mut claim_guard = ClaimGuard::new(
            state.cache.clone(),
            claim_key.as_ref().map(|(k, _)| k.clone()),
        );
        // Same disconnect backstop for prompt-log capture (fail-open): armed
        // until a terminal path appends explicitly. `delivered` is the text
        // handed to the client so far, read by the guard on drop to pick
        // `partial` vs `cancelled`.
        let delivered = Arc::new(std::sync::Mutex::new(String::new()));
        let mut promptlog_guard = PromptLogGuard::new(
            state.clone(),
            PromptLogFacts::from_prepared(&prep),
            deadline_ctx.clone(),
            started,
            history_text.clone(),
            delivered.clone(),
        );
        let mut acc = ChatResultData::default();
        for frame in formatter.open_frames() {
            yield Ok::<_, AppError>(axum::body::Bytes::from(frame));
        }
        // The breaker admits (or denies) this single streaming attempt up
        // front; a stream is never retried. Pre-bytes exits mirror the
        // non-stream path: release the reservation (0/0 refund) and fail
        // the idempotency claim so a same-key retry executes fresh instead
        // of conflicting.
        if !state.breakers.allow(Some(&provider_key)) {
            limits::record_usage(
                &state.cache,
                &prep.ctx,
                0,
                &Decimal::ZERO,
                &prep.provider_id,
                &prep.model_id,
                Some(&request_id),
                prep.org_cap.as_ref(),
                &chrono::Utc::now(),
            )
            .await;
            reservation_guard.disarm();
            ledger_guard.disarm();
            if let Some((redis_key, _)) = &claim_key {
                idempotency::fail(&state.cache, redis_key).await;
            }
            claim_guard.disarm();
            let failed_row = api_log_row(
                &prep,
                &request_id,
                "failed",
                Some("MODEL_UNAVAILABLE"),
                None,
                None,
                None,
                false,
                started.elapsed().as_secs_f64() * 1000.0,
                true,
            );
            let _ = state
                .deps
                .ledger_append(
                    LedgerTarget::ApiRequestLogs,
                    &request_id,
                    &failed_row,
                    Some(deadline_ctx.remaining_ms()),
                )
                .await;
            promptlog_guard.disarm();
            let payload = prompt_log_payload(
                &PromptLogFacts::from_prepared(&prep),
                &request_id,
                PromptLogCapture {
                    status: PromptLogStatus::Failed,
                    latency_ms: started.elapsed().as_secs_f64() * 1000.0,
                    input_text: Some(&history_text),
                    output_text: Some(&acc.text),
                    error_code: Some("MODEL_UNAVAILABLE"),
                    ..Default::default()
                },
            );
            prompt_log_append(&state, &request_id, &payload, Some(deadline_ctx.remaining_ms()))
                .await;
            for f in formatter.error_frames("MODEL_UNAVAILABLE",
                &format!("provider {provider_key} temporarily unavailable (circuit open)")) {
                yield Ok(axum::body::Bytes::from(f));
            }
            return;
        }
        let mut upstream = match state.deps.invoke_stream(&prep.invoke, timeout).await {
            Ok(s) => s,
            Err(e) => {
                state.breakers.on_failure(Some(&provider_key), Some(&e));
                limits::record_usage(
                    &state.cache,
                    &prep.ctx,
                    0,
                    &Decimal::ZERO,
                    &prep.provider_id,
                    &prep.model_id,
                    Some(&request_id),
                    prep.org_cap.as_ref(),
                    &chrono::Utc::now(),
                )
                .await;
                reservation_guard.disarm();
            ledger_guard.disarm();
                if let Some((redis_key, _)) = &claim_key {
                    idempotency::fail(&state.cache, redis_key).await;
                }
                claim_guard.disarm();
                let failed_row = api_log_row(
                    &prep,
                    &request_id,
                    "failed",
                    Some(&e.code_str()),
                    None,
                    None,
                    None,
                    false,
                    started.elapsed().as_secs_f64() * 1000.0,
                    true,
                );
                let _ = state
                    .deps
                    .ledger_append(
                        LedgerTarget::ApiRequestLogs,
                        &request_id,
                        &failed_row,
                        Some(deadline_ctx.remaining_ms()),
                    )
                    .await;
                promptlog_guard.disarm();
                let payload = prompt_log_payload(
                    &PromptLogFacts::from_prepared(&prep),
                    &request_id,
                    PromptLogCapture {
                        status: PromptLogStatus::Failed,
                        latency_ms: started.elapsed().as_secs_f64() * 1000.0,
                        input_text: Some(&history_text),
                        output_text: Some(&acc.text),
                        error_code: Some(&e.code_str()),
                        status_message: Some(&e.message),
                        ..Default::default()
                    },
                );
                prompt_log_append(&state, &request_id, &payload, Some(deadline_ctx.remaining_ms()))
                    .await;
                for f in formatter.error_frames(&e.code_str(), &e.message) {
                    yield Ok(axum::body::Bytes::from(f));
                }
                return;
            }
        };
        loop {
            match upstream.next().await {
                Some(Ok(chunk)) => {
                    acc.absorb(&chunk);
                    if !chunk.delta.is_empty() {
                        if let Ok(mut text) = delivered.lock() {
                            text.push_str(&chunk.delta);
                        }
                    }
                    if chunk.tool_call_delta.is_some() {
                        if let Some(delta) = chunk.tool_call_delta.as_ref() {
                            for frame in formatter.tool_frames(delta) {
                                yield Ok(axum::body::Bytes::from(frame));
                            }
                        }
                    }
                    if !chunk.delta.is_empty() {
                        for frame in formatter.delta_frames(&chunk.delta) {
                            yield Ok(axum::body::Bytes::from(frame));
                        }
                    }
                    // No break on finish: provider-runtime emits usage AFTER the finish
                    // chunk (adapter yields finish then usage as separate
                    // chunks). Draining to stream end matches Python, which
                    // never breaks on finish_reason (`_stream_chat`).
                }
                Some(Err(e)) => {
                    // Provider failure from the chunk stream (Python
                    // `except` parity): breaker records the failure, the
                    // reservation refunds (no settle — partial output is
                    // never billed), the claim fails so a retry executes
                    // fresh, and a FAILED audit row lands best-effort. If
                    // assistant text was accumulated, the interrupt
                    // envelope is emitted first; the per-format error
                    // frame(s) always follow, and no close frames are sent.
                    state.breakers.on_failure(Some(&provider_key), Some(&e));
                    limits::record_usage(
                        &state.cache,
                        &prep.ctx,
                        0,
                        &Decimal::ZERO,
                        &prep.provider_id,
                        &prep.model_id,
                        Some(&request_id),
                        prep.org_cap.as_ref(),
                        &chrono::Utc::now(),
                    )
                    .await;
                    reservation_guard.disarm();
            ledger_guard.disarm();
                    if let Some((redis_key, _)) = &claim_key {
                        idempotency::fail(&state.cache, redis_key).await;
                    }
                    claim_guard.disarm();
                    let failed_row = api_log_row(
                        &prep,
                        &request_id,
                        "failed",
                        Some(&e.code_str()),
                        None,
                        None,
                        None,
                        false,
                        started.elapsed().as_secs_f64() * 1000.0,
                        true,
                    );
                    let _ = state
                        .deps
                        .ledger_append(
                            LedgerTarget::ApiRequestLogs,
                            &request_id,
                            &failed_row,
                            Some(deadline_ctx.remaining_ms()),
                        )
                        .await;
                    promptlog_guard.disarm();
                    let payload = prompt_log_payload(
                        &PromptLogFacts::from_prepared(&prep),
                        &request_id,
                        PromptLogCapture {
                            status: PromptLogStatus::Failed,
                            latency_ms: started.elapsed().as_secs_f64() * 1000.0,
                            input_text: Some(&history_text),
                            output_text: Some(&acc.text),
                            error_code: Some(&e.code_str()),
                            status_message: Some(&e.message),
                            ..Default::default()
                        },
                    );
                    prompt_log_append(&state, &request_id, &payload, Some(deadline_ctx.remaining_ms()))
                        .await;
                    if !acc.text.is_empty() {
                        yield Ok(axum::body::Bytes::from(sse::interrupted_frame(Some(&request_id))));
                    }
                    for f in formatter.error_frames(&e.code_str(), &e.message) {
                        yield Ok(axum::body::Bytes::from(f));
                    }
                    return;
                }
                None => break,
            }
        }
        // A stream that ends cleanly always settles the breaker as a
        // success — including an empty stream (zero chunks, no error),
        // which is still a healthy upstream interaction. Gating success on
        // delivered text left a half-open probe slot occupied forever
        // (half-open denies later callers until reset/restart). The unit
        // test for this gate uses a closed-state counting proxy, not a
        // literal half-open slot.
        state.breakers.on_success(Some(&provider_key));
        // Finalize: costing (with estimate fallback) → ledger → settle.
        let (usage, estimated) = finalize_usage(&acc, &history_text);
        let breakdown = calculate(&usage, &prep.entry_prices);
        let total = usage.prompt + usage.completion;
        let latency_ms = started.elapsed().as_secs_f64() * 1000.0;
        let priced_total = if prep.priced {
            Some(breakdown.total_cost)
        } else {
            None
        };
        let row = api_log_row(
            &prep,
            &request_id,
            "success",
            None,
            Some(&usage),
            Some(total),
            priced_total,
            estimated,
            latency_ms,
            true,
        );
        // Built before the outcome JSON moves `prep.model_identifier`.
        let prompt_facts = PromptLogFacts::from_prepared(&prep);
        match state
            .deps
            .ledger_append(
                LedgerTarget::ApiRequestLogs,
                &request_id,
                &row,
                Some(deadline_ctx.remaining_ms()),
            )
            .await
        {
            Ok(()) => {
                limits::record_usage(&state.cache, &prep.ctx, total,
                    if prep.priced { &breakdown.total_cost } else { &Decimal::ZERO },
                    &prep.provider_id, &prep.model_id, Some(&request_id), prep.org_cap.as_ref(),
                    &chrono::Utc::now()).await;
                reservation_guard.disarm();
            ledger_guard.disarm();
                // Prompt-log capture of the delivered stream (fail-open, after
                // the ledger write): never changes the settle or the frames.
                promptlog_guard.disarm();
                let payload = prompt_log_payload(
                    &prompt_facts,
                    &request_id,
                    PromptLogCapture {
                        status: PromptLogStatus::Completed,
                        latency_ms,
                        input_text: Some(&history_text),
                        output_text: Some(&acc.text),
                        usage: Some(&usage),
                        estimated: Some(estimated),
                        total_tokens: Some(total),
                        cost: Some(&breakdown),
                        finish_reason: acc.finish_reason.as_deref(),
                        ..Default::default()
                    },
                );
                prompt_log_append(&state, &request_id, &payload, Some(deadline_ctx.remaining_ms()))
                    .await;
                // Guardrail post audit on the delivered stream: audit-only
                // (`allow_block=false`), bytes already went out, a blocked verdict
                // is never downgraded. Runs before the close frames, like
                // `_shared.py:1525-1536`.
                let _action = guardrail_post(
                    &state, &prep, &acc.text, &acc.tool_calls, false, &deadline_ctx,
                ).await;
                if let Some((ck, fp)) = claim_key {
                    let outcome = serde_json::json!({
                        "kind": "chat", "text": acc.text,
                        "usage": {"prompt": usage.prompt, "completion": usage.completion, "total": total,
                                  "cache_read": usage.cache_read, "cache_write": usage.cache_write,
                                  "reasoning": usage.reasoning},
                        "total": total,
                        // Same `_stored_chat_outcome` shape as the non-stream path
                        // (idempotency.py:86-120): money as Decimal strings plus
                        // the ledger labels, so either edge can rebuild a replay.
                        "cost": {"input": crate::costing::py_money_str(breakdown.input_cost),
                                 "output": crate::costing::py_money_str(breakdown.output_cost),
                                 "total": crate::costing::py_money_str(breakdown.total_cost),
                                 "cache_read": crate::costing::py_money_str(breakdown.cache_read_cost),
                                 "cache_write": crate::costing::py_money_str(breakdown.cache_write_cost),
                                 "reasoning": crate::costing::py_money_str(breakdown.reasoning_cost)},
                        "tool_calls": normalized_tool_calls(&acc.tool_calls),
                        "finish_reason": acc.finish_reason,
                        "estimated": estimated,
                        "model_identifier": prep.model_identifier,
                        "endpoint": prep.invoke.endpoint,
                        "provider_label": prep.entry_provider_label,
                        "model_label": prep.entry_model_id,
                    });
                    idempotency::complete(&state.cache, &ck, &fp, &outcome).await;
                }
                claim_guard.disarm();
            }
            Err(e) => {
                // Ledger failed: terminal error frames with NO settle and
                // no failure recorded — the breaker keeps the success from
                // above (a ledger outage must not trip the provider
                // breaker). Release the
                // reservation so the estimate is refunded, and fail the claim
                // so a same-key retry executes instead of waiting then 409ing.
                limits::record_usage(&state.cache, &prep.ctx, 0, &Decimal::ZERO,
                    &prep.provider_id, &prep.model_id, Some(&request_id), prep.org_cap.as_ref(),
                    &chrono::Utc::now()).await;
                reservation_guard.disarm();
            ledger_guard.disarm();
                if let Some((rk, _)) = &claim_key {
                    idempotency::fail(&state.cache, rk).await;
                }
                claim_guard.disarm();
                // The failed ledger write is still captured (fail-open)
                // before the terminal frames, mirroring the Python except path
                // (`_shared.py:1580-1608`): failed status, attested error, the
                // text the client already got. Never changes the outcome.
                promptlog_guard.disarm();
                let payload = prompt_log_payload(
                    &prompt_facts,
                    &request_id,
                    PromptLogCapture {
                        status: PromptLogStatus::Failed,
                        latency_ms: started.elapsed().as_secs_f64() * 1000.0,
                        input_text: Some(&history_text),
                        output_text: Some(&acc.text),
                        error_code: Some(&e.code_str()),
                        status_message: Some(&e.message),
                        ..Default::default()
                    },
                );
                prompt_log_append(&state, &request_id, &payload, Some(deadline_ctx.remaining_ms()))
                    .await;
                // Accounting failed: the client must never see the success
                // termination. Python's except path yields the interrupt
                // envelope first when bytes were delivered, then the
                // per-format error frame and stops (`_shared.py:1619-1624`);
                // the OpenAI error frame ends with `[DONE]` (`_shared.py:1353`).
                if !acc.text.is_empty() {
                    yield Ok(axum::body::Bytes::from(sse::interrupted_frame(Some(&request_id))));
                }
                for f in formatter.error_frames(&e.code_str(), &e.message) {
                    yield Ok(axum::body::Bytes::from(f));
                }
                return;
            }
        }
        let tool_calls = normalized_tool_calls(&acc.tool_calls);
        for f in formatter.close_frames(&usage, total, &acc.text, &tool_calls, acc.finish_reason.as_deref()) {
            yield Ok(axum::body::Bytes::from(f));
        }
    };
    // Static status/headers are infallible; degrade to 500 if the builder
    // ever rejects one (no unwrap on the request path).
    Response::builder()
        .status(StatusCode::OK)
        .header("content-type", "text/event-stream")
        .header("cache-control", "no-cache")
        .header("x-accel-buffering", "no")
        .body(Body::from_stream(stream))
        .unwrap_or_else(|_| StatusCode::INTERNAL_SERVER_ERROR.into_response())
}

/// Ledger identity snapshot for the disconnect cancel row: the scalar fields
/// `api_log_row` needs, captured up front so the guard never clones the
/// request messages (media base64) on a path that only writes NULL
/// tokens/cost.
#[derive(Debug, Clone)]
struct LedgerIdentity {
    api_key_id: String,
    user_id: String,
    org_id: Option<String>,
    provider_label: String,
    model_label: String,
    endpoint: String,
}

impl LedgerIdentity {
    fn from_prepared(prep: &Prepared) -> Self {
        Self {
            api_key_id: prep.bearer_key_id.clone(),
            user_id: prep.ctx.user_id.clone(),
            org_id: prep.ctx.org_id.clone(),
            provider_label: prep.entry_provider_label.clone(),
            model_label: prep.entry_model_id.clone(),
            endpoint: prep.invoke.endpoint.clone(),
        }
    }
}

/// `api_request_logs` ledger row in the exact catalog contract shape
/// (`ledger_append.schema.json` + `_append_api_log` readers): attribution
/// (`api_key_id`, `user_id`), money (`cost`), and token breakdown. Python
/// writes the same keys from `_log_request`; any renamed key lands as NULL
/// downstream (spend/audit blind). `priced_total=None` ⇒ NULL cost.
#[allow(clippy::too_many_arguments)]
fn api_log_row(
    prep: &Prepared,
    request_id: &str,
    status: &str,
    error_code: Option<&str>,
    usage: Option<&crate::costing::UsageTokens>,
    total: Option<i64>,
    priced_total: Option<rust_decimal::Decimal>,
    estimated: bool,
    latency_ms: f64,
    is_streaming: bool,
) -> serde_json::Value {
    api_log_row_parts(
        &LedgerIdentity::from_prepared(prep),
        request_id,
        status,
        error_code,
        usage,
        total,
        priced_total,
        estimated,
        latency_ms,
        is_streaming,
    )
}

/// Single key-set definition behind [`api_log_row`] and the disconnect
/// cancel guard: cancel rows carry NULL tokens/cost like Python's
/// best-effort `_log_request(status="cancelled")` (`_shared.py:1548-1555`).
#[allow(clippy::too_many_arguments)]
fn api_log_row_parts(
    ident: &LedgerIdentity,
    request_id: &str,
    status: &str,
    error_code: Option<&str>,
    usage: Option<&crate::costing::UsageTokens>,
    total: Option<i64>,
    priced_total: Option<rust_decimal::Decimal>,
    estimated: bool,
    latency_ms: f64,
    is_streaming: bool,
) -> serde_json::Value {
    let opt_uuid = |s: &str| {
        if s.trim().is_empty() {
            serde_json::Value::Null
        } else {
            serde_json::Value::String(s.into())
        }
    };
    // Python `_log_request` parity: failed rows carry NULL tokens/cost
    // (nothing billable, nothing measured) — never zeros.
    let toks = |f: fn(&crate::costing::UsageTokens) -> i64| {
        usage
            .map(f)
            .map_or(serde_json::Value::Null, serde_json::Value::from)
    };
    serde_json::json!({
        "request_id": request_id,
        "api_key_id": ident.api_key_id,
        "user_id": opt_uuid(&ident.user_id),
        "org_id": ident
            .org_id
            .as_deref()
            .filter(|s| !s.trim().is_empty())
            .map_or(serde_json::Value::Null, |s| {
                serde_json::Value::String(s.into())
            }),
        "provider": ident.provider_label,
        "model": ident.model_label,
        "endpoint": ident.endpoint,
        "status": status,
        "error_code": error_code,
        "latency_ms": latency_ms,
        "cost": priced_total.map(crate::costing::py_money_str),
        "input_tokens": toks(|u| u.prompt),
        "output_tokens": toks(|u| u.completion),
        "cache_read_tokens": toks(|u| u.cache_read),
        "cache_write_tokens": toks(|u| u.cache_write),
        "reasoning_tokens": toks(|u| u.reasoning),
        "total_tokens": total.map_or(serde_json::Value::Null, serde_json::Value::from),
        "is_streaming": is_streaming,
        "usage_estimated": estimated,
    })
}

/// `request_logs` terminal status (`models/request_log.py`):
/// success|failed|cancelled|regenerated. Enum keeps the wire value checked.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum RequestStatus {
    #[default]
    Success,
    Failed,
    Cancelled,
    Regenerated,
}

impl RequestStatus {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Success => "success",
            Self::Failed => "failed",
            Self::Cancelled => "cancelled",
            Self::Regenerated => "regenerated",
        }
    }
}

/// One `request_logs` ledger row (`RequestLogEntry`,
/// `services/request_logs.py:24-50`). Plain data: the row builder and the
/// `LedgerTarget::RequestLogs` envelope are the only wire concerns.
/// `request_id` is deliberately not a field: it rides the envelope, and the
/// row schema is `additionalProperties: false`
/// (`docs/migration/contracts/ledger_append.schema.json:261-548`).
#[derive(Debug, Clone, Default)]
pub struct RequestLogEntry {
    pub user_id: Option<String>,
    pub org_id: Option<String>,
    pub api_key_id: Option<String>,
    pub conversation_id: Option<String>,
    pub message_id: Option<String>,
    pub provider_id: Option<String>,
    pub model_id: Option<String>,
    pub request_started_at: Option<String>,
    pub request_completed_at: Option<String>,
    pub latency_ms: Option<f64>,
    pub prompt_tokens: Option<i64>,
    pub completion_tokens: Option<i64>,
    pub total_tokens: Option<i64>,
    pub cache_read_tokens: Option<i64>,
    pub cache_write_tokens: Option<i64>,
    pub reasoning_tokens: Option<i64>,
    pub input_cost: Option<Decimal>,
    pub output_cost: Option<Decimal>,
    pub total_cost: Option<Decimal>,
    pub status: RequestStatus,
    pub error_code: Option<String>,
    pub is_regeneration: bool,
    pub is_streaming: bool,
    pub usage_estimated: bool,
}

impl RequestLogEntry {
    /// Exact HTTP row the workspace client sends (`_request_log_row`,
    /// `services/clients/workspace.py:83-110`): every contract property is
    /// present on the wire (null when absent), money is Decimal-as-string,
    /// booleans stay JSON booleans (the schema has defaults, not null).
    /// Owner-side readers (`_append_request_log`,
    /// `api/request_logs/internal.py:235-293`) map these keys 1:1; a renamed
    /// key lands NULL and money authority goes blind.
    pub fn to_row(&self) -> serde_json::Value {
        use serde_json::Value;
        let uuid = |v: &Option<String>| v.clone().map_or(Value::Null, Value::String);
        let int = |v: Option<i64>| v.map_or(Value::Null, Value::from);
        let float = |v: Option<f64>| v.map_or(Value::Null, Value::from);
        let money = |v: Option<Decimal>| {
            v.map_or(Value::Null, |d| {
                Value::String(crate::costing::py_money_str(d))
            })
        };
        serde_json::json!({
            "user_id": uuid(&self.user_id),
            "org_id": uuid(&self.org_id),
            "api_key_id": uuid(&self.api_key_id),
            "conversation_id": uuid(&self.conversation_id),
            "message_id": uuid(&self.message_id),
            "provider_id": uuid(&self.provider_id),
            "model_id": uuid(&self.model_id),
            "request_started_at": uuid(&self.request_started_at),
            "request_completed_at": uuid(&self.request_completed_at),
            "latency_ms": float(self.latency_ms),
            "prompt_tokens": int(self.prompt_tokens),
            "completion_tokens": int(self.completion_tokens),
            "total_tokens": int(self.total_tokens),
            "cache_read_tokens": int(self.cache_read_tokens),
            "cache_write_tokens": int(self.cache_write_tokens),
            "reasoning_tokens": int(self.reasoning_tokens),
            "input_cost": money(self.input_cost),
            "output_cost": money(self.output_cost),
            "total_cost": money(self.total_cost),
            "status": self.status.as_str(),
            "error_code": uuid(&self.error_code),
            "is_regeneration": self.is_regeneration,
            "is_streaming": self.is_streaming,
            "usage_estimated": self.usage_estimated,
        })
    }
}

fn provider_error_response(e: AppError) -> Response {
    e.into_response()
}

/// Idempotency replay rebuild (Python `_replay_stored` parity): the stored
/// winner outcome is re-serialized through the SAME per-format builders as a
/// live success — full OpenAI/Responses/Anthropic body (fresh ids, fresh
/// timestamps) for non-stream requests, fresh SSE frames for streams. Zero
/// provider I/O, zero accounting. No `replayed` marker: Python drops it when
/// rebuilding (it lives only on the stored envelope both sides ignore here).
fn replay_stored(
    stream: bool,
    response_format: &str,
    model_fallback: &str,
    stored: &serde_json::Value,
) -> Response {
    use serde_json::Value;
    // `claim.stored` is the `{"status", "fingerprint", "outcome"}` envelope;
    // the rebuild reads the outcome (same unwrap as `replay_response`).
    let stored = stored.get("outcome").unwrap_or(stored);
    let str_field = |key: &str| stored.get(key).and_then(|v| v.as_str()).unwrap_or("");
    let model = {
        let m = str_field("model_identifier");
        if m.is_empty() {
            model_fallback
        } else {
            m
        }
    };
    let text = str_field("text");
    let u = stored.get("usage");
    let num = |o: Option<&Value>, key: &str| {
        o.and_then(|v| v.get(key))
            .and_then(|v| v.as_i64())
            .unwrap_or(0)
    };
    let usage = crate::costing::UsageTokens {
        prompt: num(u, "prompt"),
        completion: num(u, "completion"),
        cache_read: num(u, "cache_read"),
        cache_write: num(u, "cache_write"),
        reasoning: num(u, "reasoning"),
    };
    let total = stored
        .get("total")
        .and_then(|v| v.as_i64())
        .unwrap_or(usage.prompt + usage.completion);
    let tool_calls: Vec<Value> = stored
        .get("tool_calls")
        .and_then(|v| v.as_array())
        .cloned()
        .unwrap_or_default();
    let finish = stored.get("finish_reason").and_then(|v| v.as_str());
    let now = chrono::Utc::now().timestamp();
    let fmt = format_of(response_format);
    if stream {
        let mut formatter = StreamFormatter::new(fmt, model);
        let mut frames = formatter.open_frames();
        // `_ReplayAdapter` parity: tool deltas (arguments_delta form), then
        // the full text as one delta, then usage-driven close frames.
        for (pos, call) in tool_calls.iter().enumerate() {
            let delta = serde_json::json!({
                "index": pos,
                "id": call.get("id").and_then(|v| v.as_str()).unwrap_or(""),
                "name": call.get("name").and_then(|v| v.as_str()).unwrap_or(""),
                "arguments_delta": call.get("arguments").and_then(|v| v.as_str()).unwrap_or(""),
            });
            frames.extend(formatter.tool_frames(&delta));
        }
        if !text.is_empty() {
            frames.extend(formatter.delta_frames(text));
        }
        frames.extend(formatter.close_frames(&usage, total, text, &tool_calls, finish));
        let body = futures::stream::iter(
            frames
                .into_iter()
                .map(|f| Ok::<_, AppError>(axum::body::Bytes::from(f))),
        );
        return Response::builder()
            .status(StatusCode::OK)
            .header("content-type", "text/event-stream")
            .header("cache-control", "no-cache")
            .header("x-accel-buffering", "no")
            .body(axum::body::Body::from_stream(body))
            .unwrap_or_else(|_| StatusCode::INTERNAL_SERVER_ERROR.into_response());
    }
    let payload = match fmt {
        StreamFormat::Openai => sse::chat_completion_payload(
            model,
            text,
            &tool_calls,
            &usage,
            total,
            now,
            &format!(
                "chatcmpl-{}",
                &uuid::Uuid::new_v4().simple().to_string()[..24]
            ),
        ),
        StreamFormat::Responses => sse::responses_payload(
            model,
            text,
            &tool_calls,
            &usage,
            total,
            now,
            &format!("resp_{}", &uuid::Uuid::new_v4().simple().to_string()[..24]),
        ),
        StreamFormat::Anthropic => sse::anthropic_payload(
            model,
            text,
            &tool_calls,
            &usage,
            &format!("msg_{}", &uuid::Uuid::new_v4().simple().to_string()[..24]),
        ),
    };
    Json(payload).into_response()
}

/// Active models this key may call (`list_public_models` parity): the catalog
/// port applies owner scope; the allow-list filter and the
/// `(provider.name, model.model_id)` order stay here (Python filters after its
/// ordered query, `service.py:339-343`).
async fn allowed_models<C: Cache, D: ProviderPorts>(
    state: &AppState<C, D>,
    key_ctx: &KeyContext,
    rctx: &RequestContext,
) -> Result<Vec<CatalogModel>, AppError> {
    let scope = ModelEntryScope::from_key_context(key_ctx);
    let mut rows = state
        .deps
        .list_models(&scope, Some(rctx.remaining_ms()))
        .await?;
    rows.retain(|m| key_ctx.model_allowed(&m.provider_id, &m.model_row_id));
    rows.sort_by(|a, b| (&a.provider_name, &a.model_id).cmp(&(&b.provider_name, &b.model_id)));
    Ok(rows)
}

/// `GET /v1/me` wire body (`service.py:301-315`): identity + budget snapshot.
/// Field order matches the Python dict so serialized bytes do too.
#[derive(Serialize)]
struct KeyIdentityView {
    object: &'static str,
    id: String,
    name: String,
    enabled: bool,
    /// Omitted only when the catalog listing fails
    /// (`ModelCatalog::list_models`) rather than invented as empty.
    #[serde(skip_serializing_if = "Option::is_none")]
    models: Option<Vec<String>>,
    #[serde(skip_serializing_if = "Option::is_none")]
    model_count: Option<usize>,
    spend_usd: String,
    budget_usd: Option<String>,
}

/// One `data[]` item of `GET /v1/models` (`router.py:286-294`).
#[derive(Serialize)]
struct ModelObjectView {
    id: String,
    object: &'static str,
    created: i64,
    owned_by: String,
    display_name: String,
    #[serde(rename = "type")]
    kind: &'static str,
}

#[derive(Serialize)]
struct ModelListView {
    object: &'static str,
    data: Vec<ModelObjectView>,
}

/// `GET /v1/me` (`router.py:269-275` → `service.py:301-315`): key identity +
/// budget snapshot, no provider I/O.
async fn key_identity<C: Cache, D: ProviderPorts>(
    State(state): State<Arc<AppState<C, D>>>,
    Extension(rctx): Extension<RequestContext>,
    peer: PeerIp,
    headers: HeaderMap,
) -> Response {
    let peer = peer.0;
    let key_ctx = match require_key(&state, &headers, peer, &rctx).await {
        Ok(k) => k,
        Err(e) => return e.into_response(),
    };
    let (models, model_count) = match allowed_models(&state, &key_ctx, &rctx).await {
        Ok(rows) => (
            Some(
                rows.iter()
                    .map(|m| format!("{}/{}", m.provider_name, m.model_id))
                    .collect(),
            ),
            Some(rows.len()),
        ),
        Err(e) => {
            tracing::warn!(
                error = %e.message,
                "model listing unavailable; omitting models/model_count from /v1/me"
            );
            (None, None)
        }
    };
    Json(KeyIdentityView {
        object: "api_key",
        id: key_ctx.key_prefix.clone(),
        name: key_ctx.name.clone(),
        enabled: key_ctx.enabled,
        models,
        model_count,
        spend_usd: limits::current_spend(&state.cache, &key_ctx, &chrono::Utc::now())
            .await
            .to_string(),
        budget_usd: key_ctx.policy.max_budget_usd.map(|d| d.to_string()),
    })
    .into_response()
}

/// `GET /v1/models` (`router.py:278-296`): OpenAI-shaped list of the active
/// models this key may call.
async fn list_models<C: Cache, D: ProviderPorts>(
    State(state): State<Arc<AppState<C, D>>>,
    Extension(rctx): Extension<RequestContext>,
    peer: PeerIp,
    headers: HeaderMap,
) -> Response {
    let peer = peer.0;
    let key_ctx = match require_key(&state, &headers, peer, &rctx).await {
        Ok(k) => k,
        Err(e) => return e.into_response(),
    };
    match allowed_models(&state, &key_ctx, &rctx).await {
        Ok(rows) => Json(ModelListView {
            object: "list",
            data: rows
                .into_iter()
                .map(|m| ModelObjectView {
                    id: format!("{}/{}", m.provider_name, m.model_id),
                    object: "model",
                    created: m.created_at.unwrap_or(0),
                    owned_by: m.provider_name,
                    display_name: m.name,
                    kind: "model",
                })
                .collect(),
        })
        .into_response(),
        Err(e) => e.into_response(),
    }
}

/// Internal `/api/v1/gateway/chat` outer shape → OpenAI pseudo body. Applied
/// inside `run_chat` AFTER authentication, so no-key + any body stays 401.
fn from_internal_chat(outer: &serde_json::Value) -> Result<TranslatedRequest, AppError> {
    let model = outer
        .get("model")
        .and_then(|v| v.as_str())
        .unwrap_or("default/model");
    let text = outer.get("message").and_then(|v| v.as_str()).unwrap_or("");
    let pseudo = serde_json::json!({
        "model": model,
        "messages": [{"role": "user", "content": text}],
        "stream": false,
    });
    from_openai_chat(&pseudo)
}

async fn internal_chat<C: Cache, D: ProviderPorts>(
    State(state): State<Arc<AppState<C, D>>>,
    Extension(rctx): Extension<RequestContext>,
    peer: PeerIp,
    headers: HeaderMap,
    body: Bytes,
) -> Response {
    let peer = peer.0;
    run_chat(
        state,
        rctx,
        headers,
        peer,
        body,
        from_internal_chat,
        "internal",
    )
    .await
}

async fn not_implemented() -> Response {
    // Media endpoints are outside the Rust gateway's chat-first scope and
    // stay on the Python edge; this edge answers 422.
    AppError::validation("endpoint not yet implemented in the Rust gateway").into_response()
}

// --- edge: CORS / security headers / access log --------------------------------
// Rust-native edge behavior mirroring the Python gateway app
// (`apps/gateway_app/main.py:111-133` + `api/middleware.py`); pure axum
// middleware, no new dependencies.

/// HSTS scope (`middleware.py:73-74`): prod only, exact match.
fn hsts_applies(environment: &str) -> bool {
    environment == "prod"
}

/// CSP scope (`middleware.py:75`): `/api/` or `/v1/` prefixes only.
fn csp_applies(path: &str) -> bool {
    path.starts_with("/api/") || path.starts_with("/v1/")
}

/// CORS origin check against the edge allowlist. Both sides normalized
/// (`normalize_origin`): the same compare-equal semantic the CSRF check uses.
fn origin_allowed(allowed: &[String], origin: &str) -> bool {
    let norm = crate::config::normalize_origin(origin);
    !norm.is_empty() && allowed.iter().any(|a| a == &norm)
}

/// Merge a token into `Vary` without duplicating it.
fn append_vary(headers: &mut HeaderMap, token: &str) {
    let merged = match headers.get(header::VARY).and_then(|v| v.to_str().ok()) {
        Some(existing)
            if existing
                .split(',')
                .any(|p| p.trim().eq_ignore_ascii_case(token)) =>
        {
            return;
        }
        Some(existing) if !existing.trim().is_empty() => format!("{existing}, {token}"),
        _ => token.to_string(),
    };
    if let Ok(v) = HeaderValue::from_str(&merged) {
        headers.insert(header::VARY, v);
    }
}

/// Simple-request CORS headers: echo the allowed origin (credentials are on,
/// so `*` is never valid) plus `Vary: Origin`.
fn attach_cors_simple(headers: &mut HeaderMap, origin: &str) {
    if let Ok(v) = HeaderValue::from_str(origin.trim()) {
        headers.insert(header::ACCESS_CONTROL_ALLOW_ORIGIN, v);
    }
    headers.insert(
        header::ACCESS_CONTROL_ALLOW_CREDENTIALS,
        HeaderValue::from_static("true"),
    );
    append_vary(headers, "Origin");
}

/// Preflight short-circuit (`CORSMiddleware` with `allow_methods/headers =
/// ["*"]`, `max-age=86400`, and no expose-headers — the gateway variant). The
/// wildcard method/headers echo the requested values; a missing
/// `Access-Control-Request-Headers` simply sends no allow-headers line.
fn preflight_response(req_headers: &HeaderMap, origin: &str) -> Response {
    let mut headers = HeaderMap::new();
    if let Ok(v) = HeaderValue::from_str(origin.trim()) {
        headers.insert(header::ACCESS_CONTROL_ALLOW_ORIGIN, v);
    }
    headers.insert(
        header::ACCESS_CONTROL_ALLOW_CREDENTIALS,
        HeaderValue::from_static("true"),
    );
    if let Some(m) = req_headers
        .get(header::ACCESS_CONTROL_REQUEST_METHOD)
        .and_then(|v| v.to_str().ok())
        .map(str::trim)
        .filter(|m| !m.is_empty())
    {
        if let Ok(v) = HeaderValue::from_str(m) {
            headers.insert(header::ACCESS_CONTROL_ALLOW_METHODS, v);
        }
    }
    if let Some(h) = req_headers
        .get(header::ACCESS_CONTROL_REQUEST_HEADERS)
        .and_then(|v| v.to_str().ok())
        .map(str::trim)
        .filter(|h| !h.is_empty())
    {
        if let Ok(v) = HeaderValue::from_str(h) {
            headers.insert(header::ACCESS_CONTROL_ALLOW_HEADERS, v);
        }
    }
    if let Ok(v) = HeaderValue::from_str(&crate::config::CORS_MAX_AGE_SECS.to_string()) {
        headers.insert(header::ACCESS_CONTROL_MAX_AGE, v);
    }
    append_vary(&mut headers, "Origin");
    append_vary(&mut headers, "Access-Control-Request-Method");
    append_vary(&mut headers, "Access-Control-Request-Headers");
    let mut resp = Response::new(Body::empty());
    *resp.status_mut() = StatusCode::OK;
    *resp.headers_mut() = headers;
    resp
}

/// Edge CORS (`apps/gateway_app/main.py:111-119`): explicit-allowlist echo +
/// credentials for simple requests; short-circuit for preflights. A
/// disallowed origin passes through headerless (the browser reports the CORS
/// failure itself — never invent a 4xx); the allowlist source, wildcard
/// methods/headers, and max-age mirror the gateway wiring.
async fn cors_middleware<C: Cache, D: ProviderPorts>(
    State(state): State<Arc<AppState<C, D>>>,
    req: Request<Body>,
    next: middleware::Next,
) -> Response {
    let origin = req
        .headers()
        .get(header::ORIGIN)
        .and_then(|v| v.to_str().ok())
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(str::to_string);
    let is_preflight = req.method() == Method::OPTIONS
        && origin.is_some()
        && req
            .headers()
            .contains_key(header::ACCESS_CONTROL_REQUEST_METHOD);
    if is_preflight {
        if let Some(o) = origin
            .clone()
            .filter(|o| origin_allowed(&state.config.cors_allowed_origins, o))
        {
            return preflight_response(req.headers(), &o);
        }
    }
    let mut resp = next.run(req).await;
    if let Some(o) = origin.filter(|o| origin_allowed(&state.config.cors_allowed_origins, o)) {
        attach_cors_simple(resp.headers_mut(), &o);
    }
    resp
}

/// Edge security headers, gateway variant (`api/middleware.py:58-79` with
/// `GATEWAY_PERMISSIONS_POLICY` / `GATEWAY_HSTS_VALUE`): always nosniff +
/// DENY + no-referrer + the gateway permissions-policy; HSTS prod-only;
/// CSP on `/api/` + `/v1/` paths only.
async fn security_headers_middleware<C: Cache, D: ProviderPorts>(
    State(state): State<Arc<AppState<C, D>>>,
    req: Request<Body>,
    next: middleware::Next,
) -> Response {
    let scoped = csp_applies(req.uri().path());
    let prod = hsts_applies(&state.config.environment);
    let mut resp = next.run(req).await;
    let headers = resp.headers_mut();
    headers.insert(
        HeaderName::from_static("x-content-type-options"),
        HeaderValue::from_static("nosniff"),
    );
    headers.insert(
        HeaderName::from_static("x-frame-options"),
        HeaderValue::from_static("DENY"),
    );
    headers.insert(
        HeaderName::from_static("referrer-policy"),
        HeaderValue::from_static("no-referrer"),
    );
    if let Ok(v) = HeaderValue::from_str(crate::config::GATEWAY_PERMISSIONS_POLICY) {
        headers.insert(HeaderName::from_static("permissions-policy"), v);
    }
    if prod {
        if let Ok(v) = HeaderValue::from_str(crate::config::GATEWAY_HSTS_VALUE) {
            headers.insert(HeaderName::from_static("strict-transport-security"), v);
        }
    }
    if scoped {
        if let Ok(v) = HeaderValue::from_str(crate::config::GATEWAY_CSP_VALUE) {
            headers.insert(HeaderName::from_static("content-security-policy"), v);
        }
    }
    resp
}

/// Pure renderer for the gateway access-log line (`middleware.py:98-102`):
/// `"<id> <METHOD> <path> -> <status> <ms>ms"` — path only (never the query
/// string), latency rounded like Python `%.0f`. No headers, bodies, or keys:
/// the only values logged are the ones in this signature.
pub fn format_access_log(
    request_id: &str,
    method: &str,
    path: &str,
    status: u16,
    latency_ms: f64,
) -> String {
    format!(
        "{request_id} {method} {path} -> {status} {:.0}ms",
        latency_ms.round()
    )
}

/// Gateway access log (`middleware.py:90-108`, `emit_admin_events=False`):
/// log-only, one structured line per request — short id, method, path,
/// status, latency. No `user-agent` (monolith-only), no admin tracking, no
/// query string, no headers or bodies. Outermost layer, so preflights and
/// error responses are logged too.
async fn access_log_middleware<C: Cache, D: ProviderPorts>(
    State(_state): State<Arc<AppState<C, D>>>,
    req: Request<Body>,
    next: middleware::Next,
) -> Response {
    // Python parity: a fresh short id per line (`uuid4().hex[:8]`),
    // independent of the propagated `X-Request-ID`.
    let id: String = uuid::Uuid::new_v4()
        .simple()
        .to_string()
        .chars()
        .take(8)
        .collect();
    let method = req.method().clone();
    // `path()` strips the query string: secrets in `?key=...` never reach logs.
    let path = req.uri().path().to_string();
    let start = Instant::now();
    let resp = next.run(req).await;
    let status = resp.status().as_u16();
    let latency_ms = start.elapsed().as_secs_f64() * 1000.0;
    tracing::info!(
        request_id = %id,
        method = %method,
        path = %path,
        status = status,
        latency_ms = latency_ms.round(),
        "{}",
        format_access_log(&id, method.as_str(), &path, status, latency_ms)
    );
    resp
}

pub fn app<C: Cache, D: ProviderPorts>(state: Arc<AppState<C, D>>) -> Router {
    let cfg = ContextConfig {
        service_identity: state.config.service_identity.clone(),
        default_deadline_ms: state.config.default_deadline_ms,
    };
    Router::new()
        .route("/health", get(health))
        .route("/health/live", get(health_live::<C, D>))
        .route("/health/ready", get(health_ready::<C, D>))
        .route("/health/cache", get(health_cache::<C, D>))
        .route("/v1/chat/completions", post(openai_chat::<C, D>))
        .route("/v1/responses", post(responses_chat::<C, D>))
        .route("/v1/messages", post(anthropic_chat::<C, D>))
        .route("/v1/me", get(key_identity::<C, D>))
        .route("/v1/models", get(list_models::<C, D>))
        .route("/api/v1/gateway/chat", post(internal_chat::<C, D>))
        .route("/v1/images/generations", post(not_implemented))
        .route("/v1/images/edits", post(not_implemented))
        .route("/v1/videos/generations", post(not_implemented))
        .fallback(route_not_found)
        .layer(middleware::from_fn_with_state(cfg.clone(), move |s: axum::extract::State<ContextConfig>, req: Request<Body>, next: middleware::Next| {
            let cfg = s.0.clone();
            async move { request_context_middleware(axum::extract::State(cfg), req, next).await }
        }))
        // Edge order, innermost -> outermost: request-context (echoes the id),
        // CORS (preflights short-circuit here), security headers (still stamp
        // short-circuits), access log (logs everything, errors included).
        .layer(middleware::from_fn_with_state(
            state.clone(),
            cors_middleware::<C, D>,
        ))
        .layer(middleware::from_fn_with_state(
            state.clone(),
            security_headers_middleware::<C, D>,
        ))
        .layer(middleware::from_fn_with_state(
            state.clone(),
            access_log_middleware::<C, D>,
        ))
        .with_state(state)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn reservation_ctx() -> KeyContext {
        KeyContext {
            key_id: "k1".into(),
            user_id: "u1".into(),
            name: "t".into(),
            key_prefix: "sk-t".into(),
            enabled: true,
            policy: crate::providers::KeyPolicy {
                max_budget_usd: Some(Decimal::from(100)),
                ..Default::default()
            },
            ..Default::default()
        }
    }

    /// Poll a test-visible counter without a fixed sleep budget.
    async fn wait_for(mut cond: impl FnMut() -> bool) {
        for _ in 0..500 {
            if cond() {
                return;
            }
            tokio::time::sleep(std::time::Duration::from_millis(1)).await;
        }
    }

    #[test]
    fn parse_bearer_matches_python_precedence_and_malformed_classes() {
        // `api_keys/keys.py::parse_bearer` verbatim cases.
        assert_eq!(parse_bearer(None, None), None);
        assert_eq!(parse_bearer(Some("Bearer tok"), None), Some("tok".into()));
        assert_eq!(parse_bearer(Some("BEARER tok"), None), Some("tok".into()));
        assert_eq!(parse_bearer(Some("Bearer"), None), None);
        assert_eq!(parse_bearer(Some("Bearer "), None), None);
        assert_eq!(parse_bearer(Some("Bearer   "), None), None);
        assert_eq!(parse_bearer(Some("Token abc"), None), None);
        assert_eq!(parse_bearer(Some(""), None), None);
        assert_eq!(parse_bearer(Some("   "), None), None);
        // x-api-key wins when non-blank, falls through when blank.
        assert_eq!(parse_bearer(None, Some("alt")), Some("alt".into()));
        assert_eq!(
            parse_bearer(Some("Bearer tok"), Some(" alt ")),
            Some("alt".into())
        );
        assert_eq!(
            parse_bearer(Some("Token abc"), Some("alt")),
            Some("alt".into())
        );
        assert_eq!(
            parse_bearer(Some("Bearer tok"), Some("   ")),
            Some("tok".into())
        );
        assert_eq!(parse_bearer(None, Some("")), None);
    }

    fn xff_headers(value: &str) -> HeaderMap {
        let mut h = HeaderMap::new();
        h.insert("x-forwarded-for", value.parse().unwrap());
        h
    }

    #[test]
    fn client_ip_honors_xff_only_behind_trusted_peers() {
        // `core/sessions.py:144-162` parity: XFF only behind a trusted peer.
        let loopback: IpAddr = "127.0.0.1".parse().unwrap();
        let bridge: IpAddr = "172.17.0.2".parse().unwrap();
        let public: IpAddr = "203.0.113.7".parse().unwrap();
        // Trusted peers (loopback, docker bridge): leftmost XFF entry wins.
        assert_eq!(
            client_ip(&xff_headers("1.2.3.4, 5.6.7.8"), Some(loopback), ""),
            Some("1.2.3.4".into())
        );
        assert_eq!(
            client_ip(&xff_headers("1.2.3.4"), Some(bridge), ""),
            Some("1.2.3.4".into())
        );
        // Forged XFF from an untrusted peer is ignored: the peer itself is used.
        assert_eq!(
            client_ip(&xff_headers("1.2.3.4"), Some(public), ""),
            Some("203.0.113.7".into())
        );
        // ... unless the peer is listed in TRUSTED_PROXIES (IP or CIDR).
        assert_eq!(
            client_ip(&xff_headers("1.2.3.4"), Some(public), "203.0.113.0/24"),
            Some("1.2.3.4".into())
        );
        assert_eq!(
            client_ip(
                &xff_headers("1.2.3.4"),
                Some(public),
                "198.51.100.9, 203.0.113.7"
            ),
            Some("1.2.3.4".into())
        );
        // No peer (tests/proxy misconfig): never elect XFF — fail closed.
        assert_eq!(client_ip(&xff_headers("1.2.3.4"), None, ""), None);
        assert_eq!(client_ip(&HeaderMap::new(), None, ""), None);
        // No XFF: the peer itself (or nothing).
        assert_eq!(
            client_ip(&HeaderMap::new(), Some(public), ""),
            Some("203.0.113.7".into())
        );
        // Blank/whitespace XFF never becomes an identity.
        assert_eq!(
            client_ip(&xff_headers("   "), Some(loopback), ""),
            Some("127.0.0.1".into())
        );
        // Identities clip at 64 code points like Python's `[:64]`.
        let long = format!("{}, 9.9.9.9", "a".repeat(100));
        let got = client_ip(&xff_headers(&long), Some(loopback), "").unwrap();
        assert_eq!(got.chars().count(), 64);
    }

    #[test]
    fn peer_trust_matches_python_oracle() {
        // `core/sessions.py:124-141`: loopback/private default, configured
        // nets, unparsable never trusted.
        for peer in [
            "127.0.0.1",
            "::1",
            "10.0.0.5",
            "172.17.0.2",
            "192.168.1.10",
            "fd00::1",
        ] {
            let addr: IpAddr = peer.parse().unwrap();
            assert!(peer_trusted(&addr, ""), "{peer} is trusted by default");
        }
        for peer in ["203.0.113.7", "8.8.8.8", "2001:db8::1"] {
            let addr: IpAddr = peer.parse().unwrap();
            assert!(!peer_trusted(&addr, ""), "{peer} is untrusted");
            assert!(
                peer_trusted(&addr, "203.0.113.0/24, 8.8.8.8, 2001:db8::/32"),
                "{peer} is trusted when listed"
            );
        }
        // Unparsable TRUSTED_PROXIES entries never match (warn-free here;
        // Python logs a warning — same fail-closed shape).
        let addr: IpAddr = "203.0.113.7".parse().unwrap();
        assert!(!peer_trusted(&addr, "banana, 999.999.0.0/99"));
    }

    #[tokio::test]
    async fn reservation_guard_refunds_once_on_drop_and_never_another_requests() {
        // Disconnect backstop: drop refunds exactly once, and the refund is
        // scoped to this request's reservation slot.
        use crate::store::MemoryCache;
        use std::sync::atomic::Ordering;
        let cache = MemoryCache::new();
        let ctx = reservation_ctx();
        let now = chrono::Utc::now();
        for rid in ["req-1", "req-2"] {
            let d = limits::check_request(
                &cache,
                &ctx,
                "p",
                "m",
                0,
                &Decimal::from(1),
                Some(rid),
                None,
                &now,
            )
            .await;
            assert!(d.allowed);
        }
        assert_eq!(
            limits::current_spend(&cache, &ctx, &now).await,
            Decimal::from(2)
        );
        let guard = ReservationGuard::new(
            cache.clone(),
            ctx.clone(),
            "p".into(),
            "m".into(),
            "req-1".into(),
            None,
        );
        let refunds = guard.refunds();
        drop(guard);
        wait_for(|| refunds.load(Ordering::SeqCst) == 1).await;
        assert_eq!(
            refunds.load(Ordering::SeqCst),
            1,
            "exactly one refund on drop"
        );
        // Only req-1 was released: req-2's slot and estimate stay untouched.
        assert!(cache
            .get(&limits::reservation_key("k1", "p", "m", Some("req-1")))
            .await
            .is_none());
        assert!(cache
            .get(&limits::reservation_key("k1", "p", "m", Some("req-2")))
            .await
            .is_some());
        assert_eq!(
            limits::current_spend(&cache, &ctx, &now).await,
            Decimal::from(1)
        );
        // Replay of the same request: the slot is gone, so nothing refunds.
        let guard = ReservationGuard::new(
            cache.clone(),
            ctx.clone(),
            "p".into(),
            "m".into(),
            "req-1".into(),
            None,
        );
        let replay = guard.refunds();
        drop(guard);
        tokio::time::sleep(std::time::Duration::from_millis(20)).await;
        assert_eq!(replay.load(Ordering::SeqCst), 0, "nothing left to refund");
        assert_eq!(
            limits::current_spend(&cache, &ctx, &now).await,
            Decimal::from(1)
        );
    }

    #[tokio::test]
    async fn reservation_guard_disarmed_after_settle_refunds_nothing() {
        use crate::store::MemoryCache;
        use std::sync::atomic::Ordering;
        let cache = MemoryCache::new();
        let ctx = reservation_ctx();
        let now = chrono::Utc::now();
        let d = limits::check_request(
            &cache,
            &ctx,
            "p",
            "m",
            0,
            &Decimal::from(1),
            Some("req-1"),
            None,
            &now,
        )
        .await;
        assert!(d.allowed);
        let settled = Decimal::from_str("0.4").unwrap();
        limits::record_usage(
            &cache,
            &ctx,
            0,
            &settled,
            "p",
            "m",
            Some("req-1"),
            None,
            &now,
        )
        .await;
        let mut guard = ReservationGuard::new(
            cache.clone(),
            ctx.clone(),
            "p".into(),
            "m".into(),
            "req-1".into(),
            None,
        );
        let refunds = guard.refunds();
        guard.disarm();
        drop(guard);
        tokio::time::sleep(std::time::Duration::from_millis(20)).await;
        assert_eq!(refunds.load(Ordering::SeqCst), 0, "settled: no refund");
        assert_eq!(
            limits::current_spend(&cache, &ctx, &now).await,
            settled,
            "a refund would have moved the settled counter"
        );
    }

    #[tokio::test]
    async fn disconnect_refunds_once_with_the_claim_guard() {
        // Both disconnect guards drop together: the claim fails and the
        // reservation refunds, exactly once.
        use crate::store::MemoryCache;
        use std::sync::atomic::Ordering;
        let cache = MemoryCache::new();
        let ctx = reservation_ctx();
        let now = chrono::Utc::now();
        let claim = idempotency::begin(&cache, "k1", Some("idem-disconnect"), "fp")
            .await
            .unwrap()
            .unwrap();
        let d = limits::check_request(
            &cache,
            &ctx,
            "p",
            "m",
            0,
            &Decimal::from(1),
            Some("req-1"),
            None,
            &now,
        )
        .await;
        assert!(d.allowed);
        let refunds;
        {
            let _claim_guard = ClaimGuard::new(cache.clone(), Some(claim.redis_key.clone()));
            let guard = ReservationGuard::new(
                cache.clone(),
                ctx.clone(),
                "p".into(),
                "m".into(),
                "req-1".into(),
                None,
            );
            refunds = guard.refunds();
        }
        wait_for(|| refunds.load(Ordering::SeqCst) == 1).await;
        tokio::time::sleep(std::time::Duration::from_millis(20)).await;
        assert_eq!(refunds.load(Ordering::SeqCst), 1, "never a double refund");
        assert_eq!(
            limits::current_spend(&cache, &ctx, &now).await,
            Decimal::ZERO
        );
        let rec: serde_json::Value =
            serde_json::from_str(&cache.get(&claim.redis_key).await.unwrap()).unwrap();
        assert_eq!(rec["status"], "failed");
    }
    #[tokio::test]
    async fn claim_guard_fails_the_claim_on_drop() {
        // A stream dropped mid-flight (client disconnect) must fail the
        // claim, not leave it in-progress for the 30s wait.
        use crate::store::MemoryCache;
        let cache = MemoryCache::new();
        let claim = idempotency::begin(&cache, "k1", Some("idem-drop"), "fp")
            .await
            .unwrap()
            .unwrap();
        {
            let _guard = ClaimGuard::new(cache.clone(), Some(claim.redis_key.clone()));
        }
        tokio::time::sleep(std::time::Duration::from_millis(20)).await;
        let rec: serde_json::Value =
            serde_json::from_str(&cache.get(&claim.redis_key).await.unwrap()).unwrap();
        assert_eq!(rec["status"], "failed");
        // A disarmed guard leaves the record untouched.
        let claim2 = idempotency::begin(&cache, "k1", Some("idem-drop-2"), "fp")
            .await
            .unwrap()
            .unwrap();
        let mut guard = ClaimGuard::new(cache.clone(), Some(claim2.redis_key.clone()));
        guard.disarm();
        drop(guard);
        tokio::time::sleep(std::time::Duration::from_millis(10)).await;
        let rec: serde_json::Value =
            serde_json::from_str(&cache.get(&claim2.redis_key).await.unwrap()).unwrap();
        assert_eq!(rec["status"], "in-progress");
    }
    #[test]
    fn estimate_counts_codepoints_not_bytes() {
        // Python `len()` counts codepoints (`services/tokens.py:12-22`): CJK
        // and emoji each count 1, never their UTF-8 byte length.
        assert_eq!(estimate_tokens(""), 1);
        assert_eq!(estimate_tokens("hi"), 1);
        assert_eq!(estimate_tokens("abcdefgh"), 2);
        let cjk = "日本語テスト日本語テスト"; // 12 chars, 36 bytes
        assert_eq!(cjk.chars().count(), 12);
        assert_eq!(estimate_tokens(cjk), 3); // bytes would give 9
        let emoji = "😀😀😀😀"; // 4 chars, 16 bytes
        assert_eq!(estimate_tokens(emoji), 1); // bytes would give 4
    }
    #[test]
    fn bridge_death_fail_closed_only_for_blocking_block_policy() {
        // `enforcement.py:361-412` / `:412` message shape.
        let block = PolicyView {
            name: "p1".into(),
            enforcement: "block".into(),
            failure_action: "block".into(),
            stage: "pre".into(),
            severity: "high".into(),
            ..Default::default()
        };
        let err = bridge_fail_closed(std::slice::from_ref(&block)).unwrap_err();
        assert_eq!(err.status, 403);
        assert_eq!(err.message, "guardrail_blocked: p1: blocked");
        // Every other combination stays fail-open.
        assert!(bridge_fail_closed(&[]).is_ok());
        assert!(bridge_fail_closed(&[PolicyView {
            failure_action: "allow".into(),
            ..block.clone()
        }])
        .is_ok());
        assert!(bridge_fail_closed(&[PolicyView {
            enforcement: "warn".into(),
            ..block.clone()
        }])
        .is_ok());
        assert!(bridge_fail_closed(&[PolicyView {
            stage: "post".into(),
            ..block
        }])
        .is_ok());
    }
    #[test]
    fn post_local_remote_kind_degrades_per_failure_action() {
        // `remote:<kind>` categories stay remote: the in-process stub always
        // fails, so a remote-kind post policy blocks iff
        // `failure_action == block`; otherwise fail-open
        // (`fallback_continued` — post never raises).
        let blocking = PolicyView {
            name: "laya".into(),
            enforcement: "block".into(),
            failure_action: "block".into(),
            stage: "post".into(),
            severity: "high".into(),
            categories: Some(vec!["remote:laya".into()]),
            ..Default::default()
        };
        assert_eq!(
            guardrail_post_local(std::slice::from_ref(&blocking), "hello world", None),
            "blocked"
        );
        let open = PolicyView {
            failure_action: "allow".into(),
            ..blocking.clone()
        };
        assert_eq!(
            guardrail_post_local(std::slice::from_ref(&open), "hello world", None),
            "fallback_continued"
        );
    }
    #[test]
    fn provider_hint_maps_to_provider_type_or_is_omitted() {
        // ProviderType spellings are uppercase enums: a family hint maps to
        // the enum value, an ambiguous/unknown prefix is omitted, never sent
        // as a bare label.
        assert_eq!(provider_type_for_hint("openai"), Some("OPENAI"));
        assert_eq!(provider_type_for_hint("OpenAI"), Some("OPENAI"));
        assert_eq!(
            provider_type_for_hint("anthropic"),
            Some("ANTHROPIC_MESSAGES")
        );
        assert_eq!(provider_type_for_hint("gemini"), Some("GEMINI"));
        assert_eq!(provider_type_for_hint("vertex_ai"), Some("VERTEX_AI"));
        assert_eq!(
            provider_type_for_hint("bedrock_converse"),
            Some("BEDROCK_CONVERSE")
        );
        assert_eq!(provider_type_for_hint("google"), None); // GEMINI or VERTEX_AI
        assert_eq!(provider_type_for_hint("default"), None);
        assert_eq!(provider_type_for_hint("my-proxy"), None);
        assert_eq!(provider_type_for_hint(""), None);
    }
    #[test]
    fn ip_rules_deny_wins_and_fail_closed() {
        assert!(ip_allowed(&[], &[], None));
        assert!(!ip_allowed(&["10.0.0.0/8".into()], &[], None)); // missing ip + rules → closed
        assert!(!ip_allowed(&["10.0.0.0/8".into()], &[], Some("not-an-ip")));
        assert!(ip_allowed(&["10.0.0.0/8".into()], &[], Some("10.1.2.3")));
        assert!(!ip_allowed(&["10.0.0.0/8".into()], &[], Some("11.0.0.1")));
        assert!(!ip_allowed(
            &[],
            &["0.0.0.0/0".to_string()],
            Some("1.2.3.4")
        )); // deny wins
        assert!(ip_allowed(&["1.2.3.4".into()], &[], Some("1.2.3.4")));
        assert!(!ip_allowed(&["rule-zzz".into()], &[], Some("1.2.3.4"))); // unparsable rule never matches
    }

    #[test]
    fn prompt_log_status_maps_to_the_prompt_log_vocabulary() {
        // Ledger words never cross: success|failed|cancelled →
        // completed|failed|cancelled (`models/prompt_logging.py:24`).
        for (ledger, expected) in [
            ("success", "completed"),
            ("failed", "failed"), // the one word both vocabularies share
            ("cancelled", "cancelled"),
        ] {
            assert_eq!(PromptLogStatus::from_ledger(ledger).as_str(), expected);
        }
        // The ledger-only words never reach the wire.
        assert_ne!(PromptLogStatus::from_ledger("success").as_str(), "success");
        assert_ne!(
            PromptLogStatus::from_ledger("regenerated").as_str(),
            "regenerated"
        );
        // `partial` exists only in the prompt-log vocabulary
        // (`prompt_log_append.schema.json`: STATUSES), produced by the
        // disconnect guard when text was already delivered.
        assert_eq!(PromptLogStatus::Partial.as_str(), "partial");
    }

    #[test]
    fn prompt_log_payload_key_set_decimal_money_and_null_generation_id() {
        use crate::costing::{CostBreakdown, UsageTokens};
        let facts = PromptLogFacts {
            user_id: "22222222-2222-4222-8222-222222222222".into(),
            org_id: None,
            api_key_id: "44444444-4444-4444-8444-444444444444".into(),
            provider_id: "11111111-1111-4111-8111-111111111111".into(),
            model_id: "55555555-5555-4555-8555-555555555555".into(),
            source: "external".into(),
            endpoint: "/v1/chat/completions".into(),
            model_params: Some(serde_json::json!({"temperature": 0.2})),
            pricing_version: Some("registered-model".into()),
            priced: true,
            session_key: Some("sess-1".into()),
        };
        let usage = UsageTokens {
            prompt: 10,
            completion: 5,
            cache_read: 2,
            ..Default::default()
        };
        let cost = CostBreakdown {
            input_cost: "0.000025".parse().unwrap(),
            output_cost: "0.00005".parse().unwrap(),
            total_cost: "0.000075".parse().unwrap(),
            ..Default::default()
        };
        let v = prompt_log_payload(
            &facts,
            "req-1",
            PromptLogCapture {
                status: PromptLogStatus::Completed,
                latency_ms: 12.5,
                input_text: Some("hi"),
                output_text: Some("Hello"),
                usage: Some(&usage),
                estimated: Some(false),
                total_tokens: Some(15),
                cost: Some(&cost),
                finish_reason: Some("stop"),
                ..Default::default()
            },
        );
        let obj = v.as_object().unwrap();
        let mut keys: Vec<&str> = obj.keys().map(String::as_str).collect();
        keys.sort_unstable();
        assert_eq!(
            keys,
            [
                "allow_store",
                "api_key_id",
                "cost",
                "currency",
                "endpoint",
                "estimated",
                "finish_reason",
                "full_tokens",
                "generation_id",
                "input_text",
                "key_provenance",
                "latency_ms",
                "model_id",
                "model_params",
                "org_id",
                "output_text",
                "pricing_version",
                "provider_id",
                "request_id",
                "session_key",
                "source",
                "status",
                "tokens",
                "user_id",
            ]
        );
        // No generation lifecycle in Rust: null, never a fabricated id.
        assert!(obj["generation_id"].is_null());
        assert_eq!(obj["request_id"], "req-1");
        assert_eq!(obj["status"], "completed");
        assert_eq!(obj["source"], "external");
        assert!(obj["allow_store"].as_bool().unwrap());
        assert!(obj["org_id"].is_null());
        assert_eq!(obj["key_provenance"], "personal");
        assert_eq!(obj["endpoint"], "/v1/chat/completions");
        assert_eq!(obj["input_text"], "hi");
        assert_eq!(obj["output_text"], "Hello");
        assert_eq!(obj["finish_reason"], "stop");
        assert_eq!(obj["session_key"], "sess-1");
        assert_eq!(obj["model_params"], serde_json::json!({"temperature": 0.2}));
        assert_eq!(obj["estimated"], false);
        assert_eq!(
            obj["tokens"],
            serde_json::json!({"prompt": 10, "completion": 5})
        );
        assert_eq!(
            obj["full_tokens"],
            serde_json::json!({"total": 15, "cache_read": 2, "cache_write": 0, "reasoning": 0})
        );
        // Money is Decimal-as-string, never a JSON float.
        assert_eq!(obj["cost"]["input"], "0.000025");
        assert_eq!(obj["cost"]["output"], "0.00005");
        assert_eq!(obj["cost"]["total"], "0.000075");
        assert!(obj["cost"]["total"].is_string());
        assert_eq!(obj["currency"], "USD");
        assert_eq!(obj["pricing_version"], "registered-model");
        // Failure: no invented tokens/cost, error code carried, null gen id.
        let f = prompt_log_payload(
            &facts,
            "req-1",
            PromptLogCapture {
                status: PromptLogStatus::Failed,
                latency_ms: 3.0,
                input_text: Some("hi"),
                output_text: Some(""),
                error_code: Some("MODEL_UNAVAILABLE"),
                status_message: Some("provider down"),
                ..Default::default()
            },
        );
        assert_eq!(f["status"], "failed");
        assert_eq!(f["error_code"], "MODEL_UNAVAILABLE");
        assert_eq!(f["status_message"], "provider down");
        assert_eq!(f["output_text"], "");
        assert!(f.get("tokens").is_none());
        assert!(f.get("cost").is_none());
        assert!(f.get("currency").is_none());
        assert!(f["generation_id"].is_null());
    }

    #[test]
    fn prompt_log_payload_never_fakes_money_when_unpriced() {
        use crate::costing::{CostBreakdown, UsageTokens};
        let facts = PromptLogFacts {
            priced: false,
            pricing_version: Some("pin".into()),
            ..Default::default()
        };
        let usage = UsageTokens {
            prompt: 1,
            completion: 1,
            ..Default::default()
        };
        let cost = CostBreakdown {
            input_cost: "0.1".parse().unwrap(),
            ..Default::default()
        };
        let v = prompt_log_payload(
            &facts,
            "req-1",
            PromptLogCapture {
                usage: Some(&usage),
                cost: Some(&cost),
                ..Default::default()
            },
        );
        // Unpriced ⇒ no money fields at all: never a fake $0.00 row.
        assert!(v.get("cost").is_none());
        assert!(v.get("currency").is_none());
        assert!(v.get("pricing_version").is_none());
        assert!(v.get("tokens").is_some(), "tokens are not money");
    }

    #[test]
    fn prompt_log_payload_nulls_blank_ids() {
        // A blank string would 422 the uuid fields: blank is "unknown" (null).
        let facts = PromptLogFacts {
            user_id: String::new(),
            org_id: Some("   ".into()),
            ..Default::default()
        };
        let v = prompt_log_payload(
            &facts,
            "req-1",
            PromptLogCapture {
                status: PromptLogStatus::Cancelled,
                ..Default::default()
            },
        );
        for key in ["user_id", "org_id", "api_key_id", "provider_id", "model_id"] {
            assert!(v[key].is_null(), "{key} must be null, not a blank string");
        }
    }

    #[tokio::test]
    async fn prompt_log_guard_reports_cancellation_once_and_disarms() {
        // Client disconnect: one terminal capture from Drop - `cancelled`
        // when nothing was delivered, `partial` (with the text) when it was -
        // and a disarmed guard (every terminal path) appends nothing.
        use crate::providers::TestPorts;
        use crate::store::MemoryCache;
        use std::sync::Arc;
        let ports = TestPorts::default();
        let logs = ports.base.prompt_logs.clone();
        let state = Arc::new(AppState {
            cache: MemoryCache::new(),
            deps: ports,
            breakers: Breakers::new(),
            config: Arc::new(crate::config::tests::test_settings()),
        });
        let rctx = crate::request_context::from_headers(
            &axum::http::HeaderMap::new(),
            "gateway/0.1.0",
            120_000,
        );
        let facts = PromptLogFacts::default();
        let delivered = Arc::new(std::sync::Mutex::new(String::new()));
        {
            let mut guard = PromptLogGuard::new(
                state.clone(),
                facts.clone(),
                rctx.clone(),
                Instant::now(),
                "hi".into(),
                delivered,
            );
            guard.disarm();
        }
        tokio::task::yield_now().await;
        assert!(
            logs.lock().await.is_empty(),
            "disarmed guard appends nothing"
        );
        // Nothing delivered before the drop: `cancelled`.
        drop(PromptLogGuard::new(
            state.clone(),
            facts.clone(),
            rctx.clone(),
            Instant::now(),
            "hi".into(),
            Arc::new(std::sync::Mutex::new(String::new())),
        ));
        for _ in 0..50 {
            if !logs.lock().await.is_empty() {
                break;
            }
            tokio::task::yield_now().await;
        }
        {
            let rows = logs.lock().await;
            assert_eq!(rows.len(), 1, "one capture per request, never duplicates");
            assert_eq!(rows[0].0, rctx.request_id);
            assert_eq!(rows[0].1["status"], "cancelled");
            assert!(rows[0].1["generation_id"].is_null());
            assert_eq!(rows[0].1["input_text"], "hi");
            assert_eq!(rows[0].1["output_text"], "");
        }
        // Assistant text already delivered: `partial`, text kept for the
        // owner (`_shared.py:1544,1567`).
        let delivered = Arc::new(std::sync::Mutex::new(String::new()));
        delivered.lock().unwrap().push_str("Hello");
        drop(PromptLogGuard::new(
            state,
            facts,
            rctx.clone(),
            Instant::now(),
            "hi".into(),
            delivered,
        ));
        for _ in 0..50 {
            if logs.lock().await.len() >= 2 {
                break;
            }
            tokio::task::yield_now().await;
        }
        let rows = logs.lock().await;
        assert_eq!(rows.len(), 2);
        assert_eq!(rows[1].1["status"], "partial");
        assert_eq!(rows[1].1["output_text"], "Hello");
    }

    #[test]
    fn edge_predicates_match_python_scopes() {
        // `middleware.py:73-76`: HSTS prod-only exact; CSP on /api/ + /v1/.
        assert!(hsts_applies("prod"));
        assert!(!hsts_applies("production"));
        assert!(!hsts_applies("local"));
        assert!(!hsts_applies("test"));
        assert!(csp_applies("/v1/chat/completions"));
        assert!(csp_applies("/api/v1/gateway/chat"));
        assert!(!csp_applies("/health"));
        assert!(!csp_applies("/v1"));
        assert!(!csp_applies("/v10/x"));
        assert!(!csp_applies("/"));
    }

    #[test]
    fn cors_origin_check_normalizes_like_csrf() {
        let allowed = vec!["http://localhost:3000".to_string()];
        assert!(origin_allowed(&allowed, "http://localhost:3000"));
        assert!(origin_allowed(&allowed, "http://localhost:3000/"));
        assert!(!origin_allowed(&allowed, "http://evil.example"));
        assert!(!origin_allowed(&allowed, ""));
        assert!(!origin_allowed(&[], "http://localhost:3000"));
    }

    #[test]
    fn vary_merges_without_duplicates() {
        use axum::http::header;
        let mut h = HeaderMap::new();
        append_vary(&mut h, "Origin");
        assert_eq!(h.get(header::VARY).unwrap(), "Origin");
        append_vary(&mut h, "origin"); // case-insensitive: no duplicate
        assert_eq!(h.get(header::VARY).unwrap(), "Origin");
        append_vary(&mut h, "Access-Control-Request-Method");
        assert_eq!(
            h.get(header::VARY).unwrap(),
            "Origin, Access-Control-Request-Method"
        );
    }

    #[test]
    fn preflight_echoes_requested_method_and_headers() {
        use axum::http::header;
        let mut req = HeaderMap::new();
        req.insert(
            header::ACCESS_CONTROL_REQUEST_METHOD,
            HeaderValue::from_static("POST"),
        );
        req.insert(
            header::ACCESS_CONTROL_REQUEST_HEADERS,
            HeaderValue::from_static("authorization, content-type"),
        );
        let resp = preflight_response(&req, "http://localhost:3000");
        assert_eq!(resp.status(), StatusCode::OK);
        let h = resp.headers();
        assert_eq!(
            h.get(header::ACCESS_CONTROL_ALLOW_ORIGIN).unwrap(),
            "http://localhost:3000"
        );
        assert_eq!(
            h.get(header::ACCESS_CONTROL_ALLOW_CREDENTIALS).unwrap(),
            "true"
        );
        assert_eq!(h.get(header::ACCESS_CONTROL_ALLOW_METHODS).unwrap(), "POST");
        assert_eq!(
            h.get(header::ACCESS_CONTROL_ALLOW_HEADERS).unwrap(),
            "authorization, content-type"
        );
        assert_eq!(h.get(header::ACCESS_CONTROL_MAX_AGE).unwrap(), "86400");
        // No expose-headers on the gateway variant (monolith-only surface).
        assert!(!h.contains_key(header::ACCESS_CONTROL_EXPOSE_HEADERS));
    }

    #[test]
    fn access_log_line_matches_python_fields_and_hides_query() {
        // `middleware.py:98-102`: "<id> <METHOD> <path> -> <status> <ms>ms".
        assert_eq!(
            format_access_log("abc12345", "GET", "/v1/chat/completions", 200, 12.4),
            "abc12345 GET /v1/chat/completions -> 200 12ms"
        );
        assert_eq!(
            format_access_log("abc12345", "POST", "/health", 500, 99.6),
            "abc12345 POST /health -> 500 100ms"
        );
        // The middleware feeds `uri().path()`: query strings (often secrets)
        // never reach the line.
        let uri: axum::http::Uri = "/v1/chat/completions?api_key=secret".parse().unwrap();
        let line = format_access_log("id", "GET", uri.path(), 200, 1.0);
        assert!(!line.contains("secret"));
        assert!(line.contains("/v1/chat/completions"));
    }

    #[tokio::test]
    async fn empty_stream_still_settles_the_breaker_probe() {
        // Closed-state counting proxy for the breaker-settle gate — an
        // empty stream (zero chunks, no error) is a healthy upstream
        // interaction, so finalize settles success even with no delivered
        // bytes; gating on bytes left the probe slot set forever. The
        // literal half-open stuck-slot scenario is covered by design, not
        // by this test.
        use crate::providers::TestPorts;
        use crate::store::MemoryCache;
        use std::sync::Arc;
        let provider_key = "p:m";
        let ports = TestPorts {
            invoke: crate::upstream::StubUpstream::with_chunks(vec![]),
            ..Default::default()
        };
        let state = Arc::new(AppState {
            cache: MemoryCache::new(),
            deps: ports,
            breakers: Breakers::new(),
            config: Arc::new(crate::config::tests::test_settings()),
        });
        // Four pre-failures: Closed, one short of the 5-trip threshold. The
        // discriminator: without the settle the fifth failure below trips
        // Open (allow false); with it the empty success reset to 0 (allow
        // true). Public API only — HalfOpen internals stay breaker-private.
        for _ in 0..4 {
            state.breakers.on_failure(
                Some(provider_key),
                Some(&crate::error::AppError::timeout("t")),
            );
        }
        assert!(state.breakers.allow(Some(provider_key)));
        let prep = Prepared {
            ctx: reservation_ctx(),
            bearer_key_id: "k1".into(),
            provider_id: "p".into(),
            model_id: "m".into(),
            model_identifier: "openai/test".into(),
            entry_model_id: "test".into(),
            entry_provider_label: "openai".into(),
            entry_prices: Default::default(),
            pricing_pin: None,
            priced: false,
            org_cap: None,
            invoke: crate::upstream::InvokeRequest {
                endpoint: "/v1/chat/completions".into(),
                model_identifier: "openai/test".into(),
                stream: true,
                ..Default::default()
            },
            history_text: "hi".into(),
            source: "external".into(),
            session_key: None,
        };
        let rctx =
            crate::request_context::from_headers(&HeaderMap::new(), "gateway/0.1.0", 120_000);
        let resp = stream_chat(
            state.clone(),
            prep,
            None,
            5.0,
            provider_key,
            rctx,
            Instant::now(),
        )
        .await;
        assert_eq!(resp.status(), StatusCode::OK);
        // Drain the SSE body: the settle runs inside the generator as it polls.
        let bytes = axum::body::to_bytes(resp.into_body(), usize::MAX)
            .await
            .unwrap();
        assert!(!bytes.is_empty(), "open + close frames still emitted");
        state.breakers.on_failure(
            Some(provider_key),
            Some(&crate::error::AppError::timeout("t")),
        );
        assert!(
            state.breakers.allow(Some(provider_key)),
            "empty successful stream must settle the breaker (F1 probe wedge)"
        );
    }
}
