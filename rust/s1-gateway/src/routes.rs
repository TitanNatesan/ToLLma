//! Unified ingress: authenticate → resolve → policy → reserve → S2 invoke
//! → finalize costing → ledger-append → settle/refund.
//!
//! Routes:
//! - `GET /health/live`, `GET /health/ready` (Valkey ping + S2/S3/S4
//!   reachability reported, never gating)
//! - `POST /v1/chat/completions` (+ `stream:true` SSE, OpenAI shape)
//! - `POST /v1/responses`, `POST /v1/messages` (same flow, other shapes)
//! - `POST /api/v1/gateway/chat` (internal non-stream JSON)
//! - images/video endpoints → 422 (Rust cutover scope: chat first)
//!
//! Status-code ruling: internal S2/S3/S4 calls surface provider signals via
//! `provider_status`/`provider_code`; the edge keeps today's public mappings
//! byte-identical (incl. S4 422s where the Python edge surfaces them).

use crate::{
    breaker::Breakers,
    config::Settings,
    costing::{calculate, PriceSet},
    ctx::{request_context_middleware, CtxConfig, RequestContext},
    error::{AppError, ErrorCode},
    guardrails::{self, EvalResult, PolicyView},
    idempotency,
    limits::{self, LimitsDecision},
    providers::{KeyContext, LedgerSink, ModelCatalog, SpendProvider},
    s2::{ChatResultData, InvokeMessage, InvokeRequest, StreamUpstream},
    sse,
    store::Cache,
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

#[async_trait]
pub trait Ports:
    crate::providers::KeyContextProvider
    + SpendProvider
    + ModelCatalog
    + LedgerSink
    + StreamUpstream
    + PolicySource
{
}
#[async_trait]
impl<T> Ports for T where
    T: crate::providers::KeyContextProvider
        + SpendProvider
        + ModelCatalog
        + LedgerSink
        + StreamUpstream
        + PolicySource
{
}

#[derive(Debug, Clone)]
pub struct AppState<C: Cache, D: Ports> {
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

async fn health_live<C: Cache, D: Ports>(
    State(state): State<Arc<AppState<C, D>>>,
) -> Json<serde_json::Value> {
    Json(serde_json::json!({"status": "ok", "service": state.config.service_identity}))
}

async fn reachability(url: &str) -> (&'static str, Option<String>) {
    let client = reqwest::Client::new();
    match client
        .get(url)
        .timeout(std::time::Duration::from_secs(2))
        .send()
        .await
    {
        Ok(r) => ("reachable", Some(r.status().as_u16().to_string())),
        Err(e) => (
            "unreachable",
            Some(e.to_string().chars().take(120).collect()),
        ),
    }
}

async fn health_ready<C: Cache, D: Ports>(
    State(state): State<Arc<AppState<C, D>>>,
) -> Json<serde_json::Value> {
    let valkey = state.cache.ping().await;
    let (s2s, s2d) = reachability(&state.config.s2_base_url).await;
    let (s3s, s3d) = reachability(&state.config.s3_base_url).await;
    let (s4s, s4d) = reachability(&state.config.s4_base_url).await;
    // Reported, never gating: always 200 (Python /health/ready gates on PG,
    // which S1 does not own — S1 has no database).
    Json(serde_json::json!({
        "status": "ok",
        "service": state.config.service_identity,
        "valkey": {"status": if valkey { "reachable" } else { "unreachable" }},
        "s2": {"status": s2s, "detail": s2d},
        "s3": {"status": s3s, "detail": s3d},
        "s4": {"status": s4s, "detail": s4d},
    }))
}

// --- request shapes ------------------------------------------------------------

#[derive(Debug, Clone, serde::Deserialize)]
pub struct ChatMessageIn {
    pub role: String,
    #[serde(default)]
    pub content: serde_json::Value,
}

#[derive(Debug, Clone, serde::Deserialize)]
pub struct ChatCompletionsIn {
    pub model: String,
    pub messages: Vec<ChatMessageIn>,
    #[serde(default)]
    pub stream: bool,
    #[serde(default)]
    pub max_tokens: Option<i64>,
    #[serde(default)]
    pub temperature: Option<f64>,
    #[serde(default)]
    pub top_p: Option<f64>,
    #[serde(default)]
    pub tools: Option<serde_json::Value>,
}

fn text_of(content: &serde_json::Value) -> String {
    match content {
        serde_json::Value::String(s) => s.clone(),
        serde_json::Value::Array(parts) => parts
            .iter()
            .filter_map(|p| {
                p.get("text")
                    .and_then(|t| t.as_str())
                    .or_else(|| p.get("content").and_then(|t| t.as_str()))
            })
            .collect::<Vec<_>>()
            .join(""),
        _ => String::new(),
    }
}

// --- pipeline ------------------------------------------------------------------

struct Prepared {
    ctx: KeyContext,
    bearer_key_id: String,
    provider_id: String,
    model_id: String,
    entry_prices: PriceSet,
    pricing_pin: Option<String>,
    priced: bool,
    org_cap: Option<Decimal>,
    invoke: InvokeRequest,
    fingerprint: String,
}

fn denied(decision: &LimitsDecision, message: &str) -> (StatusCode, HeaderMap, serde_json::Value) {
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
    (status, headers, err.payload())
}

/// Ordered key-policy gate (owner → enabled/expired 404-oracle → IP →
/// allow-list → PG-spend → pools → Valkey). Pools stay behind S3 (stubbed
/// allow); spend fallback is fail-closed when unreadable.
struct Gate<'a> {
    provider_id: &'a str,
    model_id: &'a str,
    estimated_tokens: i64,
    estimated_cost: &'a Decimal,
    request_id: &'a str,
    client_ip: Option<&'a str>,
}

/// Boxed denial triple (clippy::result_large_err): status + headers + payload.
type Denied = Box<(StatusCode, HeaderMap, serde_json::Value)>;

async fn enforce<C: Cache, D: Ports>(
    state: &AppState<C, D>,
    key_ctx: &KeyContext,
    gate: Gate<'_>,
) -> Result<Prepared, Denied> {
    if key_ctx.owner_is_deleted || !key_ctx.owner_is_active {
        let e = AppError::forbidden("API key owner account is disabled");
        return Err(Box::new((
            StatusCode::FORBIDDEN,
            HeaderMap::new(),
            e.payload(),
        )));
    }
    if key_ctx.owner_pending_deletion {
        let e = AppError::forbidden("Account scheduled for deletion.");
        return Err(Box::new((
            StatusCode::FORBIDDEN,
            HeaderMap::new(),
            e.payload(),
        )));
    }
    if !key_ctx.enabled || key_ctx.is_expired(None) {
        // 404-oracle: key existence never leaks.
        let e = AppError::not_found("api key not found");
        return Err(Box::new((
            StatusCode::NOT_FOUND,
            HeaderMap::new(),
            e.payload(),
        )));
    }
    if !ip_allowed(&key_ctx.allow_rules, &key_ctx.deny_rules, gate.client_ip) {
        let e = AppError::forbidden("ip_blocked: request blocked by API key IP rules");
        return Err(Box::new((
            StatusCode::FORBIDDEN,
            HeaderMap::new(),
            e.payload(),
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
            e.payload(),
        )));
    }
    // Postgres spend fallback (fail-closed when unreadable).
    let org_cap = state.deps.org_cap_usd(key_ctx).await.unwrap_or(None);
    let since = chrono::Utc::now().to_rfc3339();
    match state.deps.spend_since(key_ctx, &since).await {
        Ok(spent) => {
            for (limit, reason) in [
                (
                    &key_ctx.policy.daily_spend_limit,
                    "daily_spend_budget_exceeded",
                ),
                (
                    &key_ctx.policy.monthly_spend_limit,
                    "monthly_spend_budget_exceeded",
                ),
                (&key_ctx.policy.max_budget_usd, "budget_exceeded"),
            ] {
                if let Some(lim) = limit {
                    if spent + *gate.estimated_cost > *lim {
                        let e = AppError::forbidden(reason);
                        return Err(Box::new((
                            StatusCode::FORBIDDEN,
                            HeaderMap::new(),
                            e.payload(),
                        )));
                    }
                }
            }
        }
        Err(_) => {
            let e = AppError::new(ErrorCode::DatabaseError, 503, "spend ledger unreachable");
            return Err(Box::new((
                StatusCode::SERVICE_UNAVAILABLE,
                HeaderMap::new(),
                e.payload(),
            )));
        }
    }
    // Model resolution (S4): miss ⇒ registered-model prices, never blocks.
    let entry = state
        .deps
        .model_entry(gate.model_id)
        .await
        .unwrap_or_default_entry(gate.model_id);
    let entry_prices = entry.price_set();
    let priced = entry.priced || crate::costing::is_priced(&entry_prices);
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
    let fingerprint = idempotency::fingerprint_value(&serde_json::json!({
        "model": gate.model_id, "provider": gate.provider_id,
        "tokens": gate.estimated_tokens, "cost": gate.estimated_cost.to_string(),
    }));
    Ok(Prepared {
        bearer_key_id: key_ctx.key_id.clone(),
        provider_id: gate.provider_id.into(),
        model_id: gate.model_id.into(),
        entry_prices,
        pricing_pin: entry.pricing_pin.clone(),
        priced,
        org_cap,
        invoke: InvokeRequest {
            endpoint: "chat_completions".into(),
            model_identifier: gate.model_id.into(),
            messages: vec![],
            stream: false,
            system: None,
            max_tokens: None,
            temperature: None,
            top_p: None,
            tools: None,
            request_id: gate.request_id.into(),
            deadline_ms: 0,
            credential_ref: None,
            service_identity: state.config.service_identity.clone(),
            idempotency_key: None,
            response_format: "openai".into(),
        },
        fingerprint,
        ctx: key_ctx.clone(),
    })
}

#[async_trait]
trait DefaultEntry {
    fn unwrap_or_default_entry(self, model_id: &str) -> crate::providers::ModelEntry;
}
#[async_trait]
impl DefaultEntry for Result<crate::providers::ModelEntry, AppError> {
    fn unwrap_or_default_entry(self, model_id: &str) -> crate::providers::ModelEntry {
        self.unwrap_or(crate::providers::ModelEntry {
            model_id: model_id.into(),
            name: model_id.into(),
            priced: false,
            pricing_pin: None,
            ..Default::default()
        })
    }
}

/// Deterministic pre-guardrail gate. Worst verdict wins; blocks raise 403
/// `guardrail_blocked: <policy>: <category>` (category only — external/model
/// text never reaches the message). Remote evaluators run only when the
/// policy configures them; their failure degrades per `failure_action`.
/// Bridge death fail-closes only when a blocking pre policy demands it.
async fn guardrail_pre<C: Cache, D: Ports>(
    state: &AppState<C, D>,
    policies: &[PolicyView],
    text: &str,
) -> Result<Option<String>, AppError> {
    let mut notices = vec![];
    let mut blocked: Vec<(&PolicyView, EvalResult)> = vec![];
    for policy in policies.iter().filter(|p| guardrails::policy_allows_pre(p)) {
        let mut remote = vec![];
        let mut failure = None;
        if !policy_remote_kinds(policy).is_empty() {
            // Remote evaluators stay remote; the stub degrades per failure_action.
            match RemoteEval::remote_eval(state, text, policy).await {
                Ok(r) => remote.push(r),
                Err(kind) => failure = Some(kind),
            }
        }
        let result = guardrails::evaluate_deterministic(policy, text, &remote, failure);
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

#[async_trait]
trait RemoteEval {
    async fn remote_eval(&self, text: &str, policy: &PolicyView) -> Result<EvalResult, String>;
}
#[async_trait]
impl<C: Cache, D: Ports> RemoteEval for AppState<C, D> {
    async fn remote_eval(&self, _text: &str, _policy: &PolicyView) -> Result<EvalResult, String> {
        // No remote evaluators wired in-process: degrade per failure_action.
        Err("remote evaluator unavailable".into())
    }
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
        let result = guardrails::evaluate_deterministic(policy, text, &[], None);
        let action = guardrails::effective_action(policy, &result);
        if guardrails::action_rank(action) > guardrails::action_rank(worst) {
            worst = action;
        }
    }
    worst
}

fn money_or_null(priced: bool, amount: Decimal) -> serde_json::Value {
    if priced {
        serde_json::Value::String(amount.to_string())
    } else {
        serde_json::Value::Null
    }
}

async fn ledger_or_fail<C: Cache, D: Ports>(
    state: &AppState<C, D>,
    target: &str,
    request_id: &str,
    row: &serde_json::Value,
) -> Result<(), AppError> {
    // S3/S4 down ⇒ fail closed (no unlogged success). Never raises otherwise.
    state.deps.ledger_append(target, request_id, row).await
}

// --- handlers ------------------------------------------------------------------

async fn chat_completions<C: Cache, D: Ports>(
    State(state): State<Arc<AppState<C, D>>>,
    Extension(rctx): Extension<RequestContext>,
    headers: HeaderMap,
    Json(body): Json<ChatCompletionsIn>,
) -> Response {
    let started = Instant::now();
    let request_id = rctx.request_id.clone();
    let bearer = headers
        .get("authorization")
        .and_then(|v| v.to_str().ok())
        .unwrap_or("");
    let token = bearer
        .strip_prefix("Bearer ")
        .or_else(|| bearer.strip_prefix("bearer "))
        .unwrap_or("")
        .trim();
    // 1. authenticate
    let key_ctx = match state.deps.key_context(token).await {
        Ok(k) => k,
        Err(_) => return AppError::unauthenticated("invalid api key").into_response(),
    };
    let (provider_id, model_id) = match body.model.split_once('/') {
        Some((p, m)) => (p.to_string(), m.to_string()),
        None => ("default".to_string(), body.model.clone()),
    };
    // Rough estimate: 4 chars/token over input; mirrors the estimator role.
    let input_text: String = body
        .messages
        .iter()
        .map(|m| text_of(&m.content))
        .collect::<Vec<_>>()
        .join("\n");
    let estimated_tokens = ((input_text.len() as i64 + 3) / 4) + body.max_tokens.unwrap_or(256);
    let entry_hint = state
        .deps
        .model_entry(&body.model)
        .await
        .unwrap_or_default_entry(&body.model);
    let hint_prices = entry_hint.price_set();
    let estimated_cost = Decimal::from(estimated_tokens)
        * hint_prices.input.max(hint_prices.output)
        / Decimal::from(crate::costing::UNIT);
    // 2-6. ordered gate
    let ip = client_ip(&headers).await;
    let mut prep = match enforce(
        &state,
        &key_ctx,
        Gate {
            provider_id: &provider_id,
            model_id: &model_id,
            estimated_tokens,
            estimated_cost: &estimated_cost,
            request_id: &request_id,
            client_ip: ip.as_deref(),
        },
    )
    .await
    {
        Ok(p) => p,
        Err(e) => {
            let (s, h, payload) = *e;
            return (s, h, Json(payload)).into_response();
        }
    };
    prep.invoke.messages = body
        .messages
        .iter()
        .map(|m| InvokeMessage {
            role: m.role.clone(),
            content: text_of(&m.content),
        })
        .collect();
    prep.invoke.max_tokens = body.max_tokens;
    prep.invoke.temperature = body.temperature;
    prep.invoke.top_p = body.top_p;
    prep.invoke.tools = body.tools.clone();
    prep.invoke.stream = body.stream;
    prep.invoke.deadline_ms = rctx.outgoing_deadline_ms();
    // 7. idempotency
    let idem_key = match idempotency::normalize_key(rctx.idempotency_key.as_deref()) {
        Ok(k) => k,
        Err(e) => return e.into_response(),
    };
    let claim = match idempotency::begin(
        &state.cache,
        &prep.bearer_key_id,
        idem_key.as_deref(),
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
                let out = idempotency::replay_response(claim.stored.as_ref().unwrap());
                return Json(out).into_response(); // zero provider I/O, zero accounting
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
                        let out = idempotency::replay_response(&stored);
                        return Json(out).into_response();
                    }
                    None => return idempotency::conflict_in_progress(5).into_response(),
                }
            }
            idempotency::ClaimStatus::Execute => {}
        }
    }
    // 8. guardrail pre
    let policies = state.deps.policies("pre").await;
    if let Err(e) = guardrail_pre(&state, &policies, &input_text).await {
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
    // 9. S2 invoke (breaker-guarded; family timeout vs remaining deadline)
    let timeout = state.config.call_timeout_secs(
        rctx.remaining_ms(),
        crate::breaker::provider_timeout(Some("openai")),
    );
    let provider_key = format!("{}:{}", prep.provider_id, prep.model_id);
    if body.stream {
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
    let result = state
        .breakers
        .guarded_call(Some(&provider_key), 3, false, || {
            let state = state.clone();
            let req = prep.invoke.clone();
            async move { state.deps.invoke_once(&req, timeout).await }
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
            // Proxy provider signal unchanged; edge mapping stays byte-identical.
            return provider_error_response(e);
        }
    };
    // 10. finalize costing (terminal usage), NULL-when-unpriced
    let usage = result.usage();
    let breakdown = calculate(&usage, &prep.entry_prices);
    let total = usage.prompt + usage.completion;
    // 10b. post guardrail audit (never raises; recorded, never downgraded).
    let post_action = guardrail_post(&state.deps.policies("post").await, &result.text);
    // 11. ledger-append (fail-closed), 12. settle/refund
    let latency_ms = started.elapsed().as_secs_f64() * 1000.0;
    let row = serde_json::json!({
        "request_id": request_id, "key_id": prep.bearer_key_id,
        "provider": prep.provider_id, "model": prep.model_id,
        "status": "success", "streaming": false,
        "prompt_tokens": usage.prompt, "completion_tokens": usage.completion,
        "total_tokens": total,
        "input_cost": money_or_null(prep.priced, breakdown.input_cost),
        "output_cost": money_or_null(prep.priced, breakdown.output_cost),
        "total_cost": money_or_null(prep.priced, breakdown.total_cost),
        "priced": prep.priced, "pricing_pin": prep.pricing_pin,
        "usage_estimated": false, "latency_ms": latency_ms,
        "guardrail_action": post_action,
    });
    if let Err(e) = ledger_or_fail(&state, "api_request_logs", &request_id, &row).await {
        if let Some(claim) = &claim {
            idempotency::fail(&state.cache, &claim.redis_key).await;
        }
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
    let outcome = serde_json::json!({
        "request_id": request_id, "text": result.text,
        "usage": {"prompt": usage.prompt, "completion": usage.completion, "total": total,
                  "cache_read": usage.cache_read, "cache_write": usage.cache_write,
                  "reasoning": usage.reasoning},
        "breakdown": {"input": money_or_null(prep.priced, breakdown.input_cost),
                      "output": money_or_null(prep.priced, breakdown.output_cost),
                      "total": money_or_null(prep.priced, breakdown.total_cost)},
        "tool_calls": result.tool_calls, "finish_reason": result.finish_reason,
    });
    if let Some(claim) = &claim {
        idempotency::complete(&state.cache, &claim.redis_key, &claim.fingerprint, &outcome).await;
    }
    let payload = sse::chat_completion_payload(
        &body.model,
        &result.text,
        &result.tool_calls,
        &usage,
        total,
        chrono::Utc::now().timestamp(),
        &format!(
            "chatcmpl-{}",
            &uuid::Uuid::new_v4().simple().to_string()[..24]
        ),
    );
    Json(payload).into_response()
}

async fn stream_chat<C: Cache, D: Ports>(
    state: Arc<AppState<C, D>>,
    prep: Prepared,
    claim_key: Option<(String, String)>, // (redis_key, fingerprint)
    timeout: f64,
    provider_key: &str,
    rctx: RequestContext,
    started: Instant,
) -> Response {
    let ids = sse::ChatStreamIds::new(&prep.model_id, "chatcmpl-");
    let request_id = rctx.request_id.clone();
    let provider_key = provider_key.to_string();
    let stream = async_stream::stream! {
        let mut acc = ChatResultData::default();
        let mut delivered = false;
        // Breaker guard for the initial call; no retry after first byte.
        if !state.breakers.allow(Some(&provider_key)) {
            for f in sse::openai_error("MODEL_UNAVAILABLE",
                &format!("provider {provider_key} temporarily unavailable (circuit open)")) {
                yield Ok::<_, AppError>(axum::body::Bytes::from(f));
            }
            return;
        }
        let mut upstream = match state.deps.invoke_stream(&prep.invoke, timeout).await {
            Ok(s) => s,
            Err(e) => {
                state.breakers.on_failure(Some(&provider_key), Some(&e));
                for f in sse::openai_error(&e.code_str(), &e.message) {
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
                    delivered = true;
                    acc.absorb(&chunk);
                    if !chunk.delta.is_empty() {
                        yield Ok(axum::body::Bytes::from(sse::openai_delta(&ids, &chunk.delta)));
                    }
                    if let Some(fr) = &chunk.finish_reason {
                        if fr == "tool_calls" || fr == "tool_use" {
                            yield Ok(axum::body::Bytes::from(sse::openai_tool_close(&ids, Some(fr))));
                        }
                    }
                    if chunk.finish_reason.is_some() { break; }
                }
                Some(Err(e)) => {
                    // Mid-stream failure after bytes ⇒ interrupt envelope first.
                    if delivered {
                        yield Ok(axum::body::Bytes::from(sse::interrupted_frame(Some(&request_id))));
                    } else {
                        state.breakers.on_failure(Some(&provider_key), Some(&e));
                        for f in sse::openai_error(&e.code_str(), &e.message) {
                            yield Ok(axum::body::Bytes::from(f));
                        }
                    }
                    break;
                }
                None => break,
            }
        }
        if stream_started { state.breakers.on_success(Some(&provider_key)); }
        // Finalize: costing → ledger → settle (exactly once, terminal path).
        let usage = acc.usage();
        let breakdown = calculate(&usage, &prep.entry_prices);
        let total = usage.prompt + usage.completion;
        let post_action = guardrail_post(&state.deps.policies("post").await, &acc.text);
        let latency_ms = started.elapsed().as_secs_f64() * 1000.0;
        let row = serde_json::json!({
            "request_id": request_id, "key_id": prep.bearer_key_id,
            "provider": prep.provider_id, "model": prep.model_id,
            "status": "success", "streaming": true,
            "prompt_tokens": usage.prompt, "completion_tokens": usage.completion,
            "total_tokens": total,
            "input_cost": money_or_null(prep.priced, breakdown.input_cost),
            "output_cost": money_or_null(prep.priced, breakdown.output_cost),
            "total_cost": money_or_null(prep.priced, breakdown.total_cost),
            "priced": prep.priced, "pricing_pin": prep.pricing_pin,
            "usage_estimated": false, "latency_ms": latency_ms,
            "guardrail_action": post_action,
        });
        if state.deps.ledger_append("api_request_logs", &request_id, &row).await.is_ok() {
            limits::record_usage(&state.cache, &prep.ctx, total,
                if prep.priced { &breakdown.total_cost } else { &Decimal::ZERO },
                &prep.provider_id, &prep.model_id, Some(&request_id), prep.org_cap.as_ref(),
                &chrono::Utc::now()).await;
            if let Some((ck, fp)) = claim_key {
                let outcome = serde_json::json!({"text": acc.text, "usage": usage});
                idempotency::complete(&state.cache, &ck, &fp, &outcome).await;
            }
        }
        for f in sse::openai_close(&ids, &usage, total) {
            yield Ok(axum::body::Bytes::from(f));
        }
        let _ = rctx;
    };
    Response::builder()
        .status(StatusCode::OK)
        .header("content-type", "text/event-stream")
        .header("cache-control", "no-cache")
        .header("x-accel-buffering", "no")
        .body(Body::from_stream(stream))
        .unwrap()
}

/// Provider errors pass through with the taxonomy code; `Retry-After`
/// preserved on 429/503 (edge mapping byte-identical to Python).
fn provider_error_response(e: AppError) -> Response {
    e.into_response()
}

async fn internal_chat<C: Cache, D: Ports>(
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
    let pseudo = ChatCompletionsIn {
        model: model.into(),
        messages: vec![ChatMessageIn {
            role: "user".into(),
            content: serde_json::Value::String(text.into()),
        }],
        stream: false,
        max_tokens: None,
        temperature: None,
        top_p: None,
        tools: None,
    };
    chat_completions(State(state), Extension(rctx), headers, Json(pseudo)).await
}

async fn not_implemented() -> Response {
    // INTENDED DELTA: images/video stay on the Python edge until S1-Rust
    // covers media endpoints (chat first per S2-01 scope).
    AppError::validation("endpoint not yet implemented in the Rust gateway").into_response()
}

pub fn app<C: Cache, D: Ports>(state: Arc<AppState<C, D>>) -> Router {
    let cfg = CtxConfig {
        service_identity: state.config.service_identity.clone(),
        default_deadline_ms: state.config.default_deadline_ms,
    };
    Router::new()
        .route("/health/live", get(health_live::<C, D>))
        .route("/health/ready", get(health_ready::<C, D>))
        .route("/v1/chat/completions", post(chat_completions::<C, D>))
        .route("/v1/responses", post(chat_completions::<C, D>))
        .route("/v1/messages", post(chat_completions::<C, D>))
        .route("/api/v1/gateway/chat", post(internal_chat::<C, D>))
        .route("/v1/images/generations", post(not_implemented))
        .route("/v1/images/edits", post(not_implemented))
        .route("/v1/videos", post(not_implemented))
        .layer(middleware::from_fn_with_state(cfg.clone(), move |s: axum::extract::State<CtxConfig>, req: Request<Body>, next: middleware::Next| {
            let cfg = s.0.clone();
            async move { request_context_middleware(axum::extract::State(cfg), req, next).await }
        }))
        .with_state(state)
}

#[cfg(test)]
mod tests {
    use super::*;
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
