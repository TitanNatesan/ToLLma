//! Unified ingress: authenticate → resolve → policy → reserve → provider-runtime invoke
//! → finalize costing → ledger-append → settle/refund.
//!
//! Routes:
//! - `GET /health/live`, `GET /health/ready` (Valkey ping + invoke/broker/catalog
//!   reachability reported, never gating)
//! - `POST /v1/chat/completions` (+ `stream:true` SSE, OpenAI shape)
//! - `POST /v1/responses`, `POST /v1/messages` (same flow, other shapes)
//! - `POST /api/v1/gateway/chat` (internal non-stream JSON)
//! - images/video endpoints → 422 (Rust cutover scope: chat first)
//!
//! Status-code ruling: internal invoke/broker/catalog calls surface provider signals via
//! `provider_status`/`provider_code`; the edge keeps today's public mappings
//! byte-identical (incl. catalog 422s where the Python edge surfaces them).

use crate::{
    breaker::Breakers,
    config::Settings,
    costing::{calculate, PriceSet},
    error::{AppError, ErrorCode, WireError},
    guardrails::{self, GuardrailEval, PolicyView},
    idempotency,
    limits::{self, LimitsDecision},
    providers::{KeyContext, LedgerSink, LedgerTarget, ModelCatalog, SpendProvider},
    request_context::{request_context_middleware, ContextConfig, RequestContext},
    sse::{self, format_of, StreamFormat, StreamFormatter},
    store::Cache,
    translate::{from_anthropic_messages, from_openai_chat, from_responses, TranslatedRequest},
    upstream::{normalized_tool_calls, ChatResultData, InvokeRequest, StreamUpstream},
};
use async_trait::async_trait;
use axum::{
    body::Body,
    extract::{Request, State},
    http::{HeaderMap, StatusCode},
    middleware,
    response::{IntoResponse, Response},
    routing::{get, post},
    Extension, Json, Router,
};
use futures::StreamExt;
use rust_decimal::Decimal;
use std::{net::IpAddr, str::FromStr, sync::Arc, time::Instant};

// --- combined ports ----------------------------------------------------------

#[async_trait]
pub trait PolicySource: Clone + Send + Sync + 'static {
    async fn policies(&self, stage: &str) -> Vec<PolicyView>;
}

/// Cutover port bundle (RS-06: kept deliberately, not split per handler).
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
    + crate::providers::CredentialBroker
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
        + crate::providers::CredentialBroker
{
}

#[derive(Debug, Clone)]
pub struct AppState<C: Cache, D: ProviderPorts> {
    pub cache: C,
    pub deps: D,
    pub breakers: Breakers,
    pub config: Arc<Settings>,
}

async fn client_ip(headers: &HeaderMap) -> Option<String> {
    // Policy-grade IP: first X-Forwarded-For entry, else None (trust boundary
    // is the platform edge; same simplification as `gateway_client_ip`).
    headers
        .get("x-forwarded-for")
        .and_then(|v| v.to_str().ok())
        .and_then(|s| s.split(',').next())
        .map(|s| s.trim().to_string())
        .filter(|s| !s.is_empty())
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
) -> Json<serde_json::Value> {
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
    // Reported, never gating: always 200 (Python /health/ready gates on PG,
    // which the gateway does not own — the gateway has no database).
    Json(serde_json::json!({
        "status": "ok",
        "service": state.config.service_identity,
        "valkey": {"status": if valkey { "reachable" } else { "unreachable" }},
        // Canonical role-noun keys only.
        "invoke": {"status": invoke_status, "detail": invoke_detail},
        "broker": {"status": broker_status, "detail": broker_detail},
        "catalog": {"status": catalog_status, "detail": catalog_detail},
    }))
}

// --- pipeline ------------------------------------------------------------------

struct Prepared {
    ctx: KeyContext,
    bearer_key_id: String,
    provider_id: String,
    model_id: String,
    /// Full `provider/model` identifier for frames and ledger rows.
    model_identifier: String,
    /// Resolved provider UUID (catalog model-entry): mint input for the single-use
    /// credential ref. Retained so retries can mint a FRESH ref per attempt —
    /// a redeemed ref can never be reused (ADR-11 single-use).
    provider_uuid: String,
    /// Ledger labels (`model.model_id` / provider-type lower, Python
    /// `_Prepared.model_label` / `provider_label` parity — never the raw
    /// request hint).
    entry_model_id: String,
    entry_provider_label: String,
    entry_prices: PriceSet,
    /// Cost-version pin (`models.dev:<ts>` / `registered-model`). No catalog
    /// ledger sink consumes it yet (relay staged) — retained so the settle
    /// path can attach it without re-resolving the entry.
    #[allow(dead_code)]
    pricing_pin: Option<String>,
    priced: bool,
    org_cap: Option<Decimal>,
    invoke: InvokeRequest,
    fingerprint: String,
    /// System + message text (estimate fallback + guardrail pre corpus).
    history_text: String,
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
            "media": m.media, "extra": m.extra,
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

/// Ordered key-policy gate (owner → enabled/expired 404-oracle → IP →
/// allow-list → PG-spend → pools → Valkey). Pools stay behind platform-workspace (stubbed
/// allow); spend fallback is fail-closed when unreadable.
struct Gate<'a> {
    provider_id: &'a str,
    model_id: &'a str,
    model_identifier: &'a str,
    estimated_tokens: i64,
    estimated_cost: &'a Decimal,
    request_id: &'a str,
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
    if key_ctx.owner_is_deleted || !key_ctx.owner_is_active {
        let e = AppError::forbidden("API key owner account is disabled");
        return Err(Box::new((
            StatusCode::FORBIDDEN,
            HeaderMap::new(),
            Json(e.wire()),
        )));
    }
    if key_ctx.owner_pending_deletion {
        let e = AppError::forbidden("Account scheduled for deletion.");
        return Err(Box::new((
            StatusCode::FORBIDDEN,
            HeaderMap::new(),
            Json(e.wire()),
        )));
    }
    // B2: the public edge denies disabled/expired keys with 403 and the
    // exact `api_key_required` messages ("API key is disabled" /
    // "API key is expired") — never the 404 oracle (existence already leaked
    // by successful authentication). Unknown keys stay 401 upstream.
    if !key_ctx.enabled {
        let e = AppError::forbidden("API key is disabled");
        return Err(Box::new((
            StatusCode::FORBIDDEN,
            HeaderMap::new(),
            Json(e.wire()),
        )));
    }
    if key_ctx.is_expired(None) {
        let e = AppError::forbidden("API key is expired");
        return Err(Box::new((
            StatusCode::FORBIDDEN,
            HeaderMap::new(),
            Json(e.wire()),
        )));
    }
    if !ip_allowed(&key_ctx.allow_rules, &key_ctx.deny_rules, gate.client_ip) {
        // Verbatim public-edge message (no `ip_blocked:` prefix on the wire).
        let e = AppError::forbidden("request blocked by API key IP rules");
        return Err(Box::new((
            StatusCode::FORBIDDEN,
            HeaderMap::new(),
            Json(e.wire()),
        )));
    }
    if !key_ctx.model_allowed(gate.provider_id, gate.model_id) {
        let e = AppError::forbidden(format!(
            "model_not_allowed: model {} is not allowed for this API key",
            gate.model_id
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
    match state.deps.spend_since(key_ctx, gate.request_id).await {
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
    // Model resolution (catalog): miss ⇒ registered-model prices, never blocks.
    // BUG-4: the catalog takes the FULL model identifier (`model: model_label`,
    // workspace.py:42) — never the split tail.
    let entry = default_entry(
        state
            .deps
            .model_entry(gate.provider_id, gate.model_identifier)
            .await,
        gate.model_identifier,
    );
    let entry_prices = entry.price_set();
    let priced = entry.priced || crate::costing::is_priced(&entry_prices);
    // BUG-1: mint one single-use credential ref per request (platform-workspace broker,
    // ADR-11). The invoke contract requires `credential_ref` (422 without it),
    // so a missing/unresolvable provider or a broker failure fails closed
    // here with 503 — before any reservation exists to roll back, and provider-runtime is
    // never sent an unauthenticated request.
    let provider_uuid = entry.provider_id.clone().unwrap_or_default();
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
        .mint_credential_ref(&provider_uuid, gate.request_id)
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
        gate.provider_id,
        gate.model_id,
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
    let fingerprint = idempotency::fingerprint_value(&idempotency_fingerprint_parts(gate.invoke));
    let mut invoke = gate.invoke.clone();
    invoke.request_id = gate.request_id.into();
    invoke.deadline_ms = 0; // filled by the caller from the RequestContext
    invoke.service_identity = state.config.service_identity.clone();
    invoke.credential_ref = Some(credential_ref);
    Ok(Prepared {
        bearer_key_id: key_ctx.key_id.clone(),
        provider_id: gate.provider_id.into(),
        model_id: gate.model_id.into(),
        model_identifier: gate.model_identifier.into(),
        provider_uuid: provider_uuid.clone(),
        entry_model_id: entry.model_id.clone(),
        entry_provider_label: entry
            .provider_type
            .clone()
            .unwrap_or_else(|| gate.provider_id.into())
            .to_lowercase(),
        entry_prices,
        pricing_pin: entry.pricing_pin.clone(),
        priced,
        org_cap,
        invoke,
        fingerprint,
        history_text: gate.history_text.into(),
        ctx: key_ctx.clone(),
    })
}

/// m11: catalog miss ⇒ pin `registered-model` (contract §9), never blocks.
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

/// Deterministic pre-guardrail gate. Worst verdict wins; blocks raise 403
/// `guardrail_blocked: <policy>: <category>` (category only — external/model
/// text never reaches the message). Remote evaluators run only when the
/// policy configures them; their failure degrades per `failure_action`.
/// Bridge death fail-closes only when a blocking pre policy demands it.
async fn guardrail_pre(policies: &[PolicyView], text: &str) -> Result<Option<String>, AppError> {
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
            // M4: no invocation corpus exists at pre-time on the stateless
            // edge (invocations are model output); None preserves the legacy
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

/// Post-guardrail audit: never raises, never touches usage counters.
/// Blocked post verdicts are recorded (never downgraded); streaming delivery
/// cannot be withheld — the row says what happened.
pub fn guardrail_post(policies: &[PolicyView], text: &str) -> &'static str {
    let mut worst = "allowed";
    for policy in policies
        .iter()
        .filter(|p| guardrails::policy_allows_post(p))
    {
        let result = guardrails::evaluate_deterministic(policy, text, &[], None, None);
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
) -> Result<(), AppError> {
    // platform-workspace down ⇒ fail closed (no unlogged success). Never raises otherwise.
    state.deps.ledger_append(target, request_id, row).await
}

// --- handlers ------------------------------------------------------------------

/// Ingress shape decoder (kept as an alias: 4 use sites — `run_chat` plus the
/// three shape handlers — inlining would repeat the fn type each time).
type Translator = fn(&serde_json::Value) -> Result<TranslatedRequest, AppError>;

async fn openai_chat<C: Cache, D: ProviderPorts>(
    State(state): State<Arc<AppState<C, D>>>,
    Extension(rctx): Extension<RequestContext>,
    headers: HeaderMap,
    Json(body): Json<serde_json::Value>,
) -> Response {
    run_chat(state, rctx, headers, body, from_openai_chat).await
}

async fn responses_chat<C: Cache, D: ProviderPorts>(
    State(state): State<Arc<AppState<C, D>>>,
    Extension(rctx): Extension<RequestContext>,
    headers: HeaderMap,
    Json(body): Json<serde_json::Value>,
) -> Response {
    run_chat(state, rctx, headers, body, from_responses).await
}

async fn anthropic_chat<C: Cache, D: ProviderPorts>(
    State(state): State<Arc<AppState<C, D>>>,
    Extension(rctx): Extension<RequestContext>,
    headers: HeaderMap,
    Json(body): Json<serde_json::Value>,
) -> Response {
    run_chat(state, rctx, headers, body, from_anthropic_messages).await
}

#[allow(clippy::too_many_lines)]
async fn run_chat<C: Cache, D: ProviderPorts>(
    state: Arc<AppState<C, D>>,
    rctx: RequestContext,
    headers: HeaderMap,
    payload: serde_json::Value,
    translate: Translator,
) -> Response {
    let started = Instant::now();
    let request_id = rctx.request_id.clone();
    // Ingress translation first (422 on shape violations, verbatim messages).
    let t = match translate(&payload) {
        Ok(t) => t,
        Err(e) => return e.into_response(),
    };
    let bearer = headers
        .get("authorization")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("");
    let token = bearer
        .strip_prefix("Bearer ")
        .or_else(|| bearer.strip_prefix("bearer "))
        .unwrap_or("")
        .trim();
    // 1. authenticate (unknown stays 401 upstream; verbatim messages).
    let key_ctx = match state.deps.key_context(token, &request_id).await {
        Ok(k) => k,
        Err(_) => {
            return AppError::unauthenticated(if token.is_empty() {
                "missing API key"
            } else {
                "invalid API key"
            })
            .into_response()
        }
    };
    let (provider_id, model_id) = match t.model_identifier.split_once('/') {
        Some((p, m)) => (p.to_string(), m.to_string()),
        None => ("default".to_string(), t.model_identifier.clone()),
    };
    // history text = system + message contents (`as_chat_messages` parity).
    let mut history_parts = vec![];
    if let Some(system) = &t.system {
        history_parts.push(system.clone());
    }
    history_parts.extend(t.messages.iter().map(|m| m.content.clone()));
    let history_text = history_parts.join("\n");
    // m9: prompt-only token estimate priced through the shared engine.
    let estimated_tokens = estimate_tokens(&history_text);
    let entry_hint = default_entry(
        state
            .deps
            .model_entry(&provider_id, &t.model_identifier)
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
    // 2-6. ordered gate
    let ip = client_ip(&headers).await;
    let mut prep = match enforce(
        &state,
        &key_ctx,
        Gate {
            provider_id: &provider_id,
            model_id: &model_id,
            model_identifier: &t.model_identifier,
            estimated_tokens,
            estimated_cost: &estimated_cost,
            request_id: &request_id,
            client_ip: ip.as_deref(),
            invoke: &invoke,
            history_text: &history_text,
        },
    )
    .await
    {
        Ok(p) => p,
        Err(e) => {
            let (s, h, payload) = *e;
            return (s, h, payload).into_response();
        }
    };
    prep.invoke.deadline_ms = rctx.outgoing_deadline_ms();
    // 7. idempotency (B4: shape-exact fingerprint; mismatch under same key → 422)
    let idempotency_key = match idempotency::normalize_key(rctx.idempotency_key.as_deref()) {
        Ok(k) => k,
        Err(e) => return e.into_response(),
    };
    let claim = match idempotency::begin(
        &state.cache,
        &prep.bearer_key_id,
        idempotency_key.as_deref(),
        &prep.fingerprint,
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
                // body degrades to 500 rather than panicking (m6).
                match claim.stored.as_ref() {
                    Some(stored) => {
                        // Rebuilt through the live per-format builders
                        // (`_replay_stored` parity): full success shape,
                        // zero provider I/O, zero accounting.
                        return replay_stored(
                            t.stream,
                            &prep.invoke.response_format,
                            &prep.model_identifier,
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
                            &prep.invoke.response_format,
                            &prep.model_identifier,
                            &stored,
                        );
                    }
                    None => return idempotency::conflict_in_progress(5).into_response(),
                }
            }
            idempotency::ClaimStatus::Execute => {}
        }
    }
    // 8. guardrail pre
    let policies = state.deps.policies("pre").await;
    if let Err(e) = guardrail_pre(&policies, &history_text).await {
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
    // 9. provider-runtime invoke (breaker-guarded; family timeout vs remaining deadline)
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
    // Single-use refs (ADR-11) die on first redemption: each retry attempt
    // mints a FRESH ref, or the retry reuses a consumed ref, always 404s,
    // and masks the real provider error with MODEL_NOT_FOUND.
    let attempts = std::sync::Arc::new(std::sync::atomic::AtomicU32::new(0));
    let result = state
        .breakers
        .guarded_call(Some(&provider_key), 3, false, || {
            let state = state.clone();
            let mut req = prep.invoke.clone();
            let attempts = attempts.clone();
            let provider_uuid = prep.provider_uuid.clone();
            let request_id = request_id.clone();
            async move {
                let n = attempts.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
                if n > 0 {
                    req.credential_ref = Some(
                        state
                            .deps
                            .mint_credential_ref(&provider_uuid, &request_id)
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
                .ledger_append(LedgerTarget::ApiRequestLogs, &request_id, &failed_row)
                .await;
            // Proxy provider signal unchanged; edge mapping stays byte-identical.
            return provider_error_response(e);
        }
    };
    // 10. finalize costing (terminal usage, NULL-when-unpriced, estimate fallback)
    let (usage, estimated) = finalize_usage(&result, &history_text);
    let breakdown = calculate(&usage, &prep.entry_prices);
    let total = usage.prompt + usage.completion;
    // Post-guardrail audit stays staged with `policies()` (m7): evaluation
    // has no catalog record sink yet, so nothing is computed here.
    // 11. ledger-append (fail-closed), 12. settle/refund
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
    if let Err(e) = ledger_or_fail(&state, LedgerTarget::ApiRequestLogs, &request_id, &row).await {
        if let Some(claim) = &claim {
            idempotency::fail(&state.cache, &claim.redis_key).await;
        }
        // BUG-3: fail closed with NO settle — release the reservation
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
    // Stored outcome mirrors Python `_stored_chat_outcome` field-for-field
    // so either edge can rebuild a replay from it (cross-edge Valkey).
    let outcome = serde_json::json!({
        "kind": "chat", "text": result.text,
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
    });
    if let Some(claim) = &claim {
        idempotency::complete(&state.cache, &claim.redis_key, &claim.fingerprint, &outcome).await;
    }
    let tool_calls = normalized_tool_calls(&result.tool_calls);
    let payload = match format_of(&prep.invoke.response_format) {
        StreamFormat::Openai => sse::chat_completion_payload(
            &prep.model_identifier,
            &result.text,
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
            &result.text,
            &tool_calls,
            &usage,
            total,
            chrono::Utc::now().timestamp(),
            &format!("resp_{}", &uuid::Uuid::new_v4().simple().to_string()[..24]),
        ),
        StreamFormat::Anthropic => sse::anthropic_payload(
            &prep.model_identifier,
            &result.text,
            &tool_calls,
            &usage,
            &format!("msg_{}", &uuid::Uuid::new_v4().simple().to_string()[..24]),
        ),
    };
    Json(payload).into_response()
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
    let history_text = prep.history_text.clone();
    let provider_key = provider_key.to_string();
    let stream = async_stream::stream! {
        let mut acc = ChatResultData::default();
        for frame in formatter.open_frames() {
            yield Ok::<_, AppError>(axum::body::Bytes::from(frame));
        }
        // Breaker guard for the initial call; no retry after first byte.
        // BUG-6: pre-bytes exits mirror the non-stream path — release the
        // reservation (0/0 refund) and fail the idempotency claim so a
        // same-key retry executes fresh instead of 409ing.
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
            if let Some((redis_key, _)) = &claim_key {
                idempotency::fail(&state.cache, redis_key).await;
            }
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
                .ledger_append(LedgerTarget::ApiRequestLogs, &request_id, &failed_row)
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
                if let Some((redis_key, _)) = &claim_key {
                    idempotency::fail(&state.cache, redis_key).await;
                }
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
                    .ledger_append(LedgerTarget::ApiRequestLogs, &request_id, &failed_row)
                    .await;
                for f in formatter.error_frames(&e.code_str(), &e.message) {
                    yield Ok(axum::body::Bytes::from(f));
                }
                return;
            }
        };
        let mut stream_started = false;
        loop {
            match upstream.next().await {
                Some(Ok(chunk)) => {
                    stream_started = true;
                    acc.absorb(&chunk);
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
                    // Provider failure mid- or pre-stream (Python `except`
                    // parity): breaker records, reservation refunds (no
                    // settle — partial bytes are never billed), claim fails
                    // so a retry executes fresh, and a FAILED audit row lands
                    // best-effort. Frames: interrupt envelope when bytes were
                    // already delivered, else the per-format error frame —
                    // then end of stream (no close frames after a failure).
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
                    if let Some((redis_key, _)) = &claim_key {
                        idempotency::fail(&state.cache, redis_key).await;
                    }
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
                        .ledger_append(LedgerTarget::ApiRequestLogs, &request_id, &failed_row)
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
        if stream_started { state.breakers.on_success(Some(&provider_key)); }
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
        if state.deps.ledger_append(LedgerTarget::ApiRequestLogs, &request_id, &row).await.is_ok() {
            limits::record_usage(&state.cache, &prep.ctx, total,
                if prep.priced { &breakdown.total_cost } else { &Decimal::ZERO },
                &prep.provider_id, &prep.model_id, Some(&request_id), prep.org_cap.as_ref(),
                &chrono::Utc::now()).await;
            if let Some((ck, fp)) = claim_key {
                // Same `_stored_chat_outcome` shape as the non-stream path.
                let outcome = serde_json::json!({
                    "kind": "chat", "text": acc.text,
                    "usage": {"prompt": usage.prompt, "completion": usage.completion, "total": total,
                              "cache_read": usage.cache_read, "cache_write": usage.cache_write,
                              "reasoning": usage.reasoning},
                    "total": total,
                    "tool_calls": normalized_tool_calls(&acc.tool_calls),
                    "finish_reason": acc.finish_reason,
                    "estimated": estimated,
                    "model_identifier": prep.model_identifier,
                    "endpoint": prep.invoke.endpoint,
                });
                idempotency::complete(&state.cache, &ck, &fp, &outcome).await;
            }
        } else {
            // BUG-3: ledger failed ⇒ 503 terminal with NO settle; release
            // the reservation so the estimate is refunded.
            limits::record_usage(&state.cache, &prep.ctx, 0, &Decimal::ZERO,
                &prep.provider_id, &prep.model_id, Some(&request_id), prep.org_cap.as_ref(),
                &chrono::Utc::now()).await;
        }
        let tool_calls = normalized_tool_calls(&acc.tool_calls);
        for f in formatter.close_frames(&usage, total, &acc.text, &tool_calls, acc.finish_reason.as_deref()) {
            yield Ok(axum::body::Bytes::from(f));
        }
    };
    // Static status/headers are infallible; degrade to 500 if the
    // builder ever rejects (m6: no unwrap on the request path).
    Response::builder()
        .status(StatusCode::OK)
        .header("content-type", "text/event-stream")
        .header("cache-control", "no-cache")
        .header("x-accel-buffering", "no")
        .body(Body::from_stream(stream))
        .unwrap_or_else(|_| StatusCode::INTERNAL_SERVER_ERROR.into_response())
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
        "api_key_id": prep.bearer_key_id,
        "user_id": opt_uuid(&prep.ctx.user_id),
        "org_id": prep
            .ctx
            .org_id
            .as_deref()
            .filter(|s| !s.trim().is_empty())
            .map_or(serde_json::Value::Null, |s| {
                serde_json::Value::String(s.into())
            }),
        "provider": prep.entry_provider_label,
        "model": prep.entry_model_id,
        "endpoint": prep.invoke.endpoint,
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

/// Provider errors pass through with the taxonomy code; `Retry-After`
/// preserved on 429/503 (edge mapping byte-identical to Python).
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

async fn internal_chat<C: Cache, D: ProviderPorts>(
    State(state): State<Arc<AppState<C, D>>>,
    Extension(rctx): Extension<RequestContext>,
    headers: HeaderMap,
    Json(body): Json<serde_json::Value>,
) -> Response {
    // Internal `/api/v1/gateway/chat`: same pipeline, JSON outcome.
    let model = body
        .get("model")
        .and_then(|v| v.as_str())
        .unwrap_or("default/model");
    let text = body.get("message").and_then(|v| v.as_str()).unwrap_or("");
    let pseudo = serde_json::json!({
        "model": model,
        "messages": [{"role": "user", "content": text}],
        "stream": false,
    });
    run_chat(state, rctx, headers, pseudo, from_openai_chat).await
}

async fn not_implemented() -> Response {
    // INTENDED DELTA: images/video stay on the Python edge until gateway-Rust
    // covers media endpoints (chat first per invoke scope).
    AppError::validation("endpoint not yet implemented in the Rust gateway").into_response()
}

pub fn app<C: Cache, D: ProviderPorts>(state: Arc<AppState<C, D>>) -> Router {
    let cfg = ContextConfig {
        service_identity: state.config.service_identity.clone(),
        default_deadline_ms: state.config.default_deadline_ms,
    };
    Router::new()
        .route("/health/live", get(health_live::<C, D>))
        .route("/health/ready", get(health_ready::<C, D>))
        .route("/v1/chat/completions", post(openai_chat::<C, D>))
        .route("/v1/responses", post(responses_chat::<C, D>))
        .route("/v1/messages", post(anthropic_chat::<C, D>))
        .route("/api/v1/gateway/chat", post(internal_chat::<C, D>))
        .route("/v1/images/generations", post(not_implemented))
        .route("/v1/images/edits", post(not_implemented))
        .route("/v1/videos", post(not_implemented))
        .layer(middleware::from_fn_with_state(cfg.clone(), move |s: axum::extract::State<ContextConfig>, req: Request<Body>, next: middleware::Next| {
            let cfg = s.0.clone();
            async move { request_context_middleware(axum::extract::State(cfg), req, next).await }
        }))
        .with_state(state)
}

#[cfg(test)]
mod tests {
    use super::*;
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
}
