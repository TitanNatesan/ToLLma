//! W2-04: reserve→settle/refund lifecycle against a mock broker.
//!
//! The server owns the hold state machine (`holds.py:35-163`: row-guard
//! `status == "held"` + partial-UQ idempotency on `request_id`); the edge is
//! an HTTP seam only (`live.rs:490-669`), fail-closed 503 on
//! transport/timeout/malformed with honest 404/422 mapping. The mock below
//! behaves like the server (schema-shape 422s, reserves dedupe by
//! `request_id`, terminal replays return the current row), so every
//! assertion here would fail if the edge invented, retried, or re-mapped
//! anything.

use gateway::{
    error::ErrorCode,
    live::{HttpPorts, HttpPortsConfig, DEFAULT_INTERNAL_TIMEOUT_MS},
    providers::{BudgetHolds, BudgetRefund, BudgetRefundReason, BudgetReserve, BudgetSettle},
};
use rust_decimal::Decimal;
use std::collections::HashMap;
use std::str::FromStr;
use std::sync::{Arc, Mutex};

/// Server-side hold table (`holds.py` parity): reserves dedupe on
/// `request_id`, terminal transitions replay the current row with no move.
#[derive(Default)]
struct BrokerState {
    holds: HashMap<String, serde_json::Value>,
    by_request: HashMap<String, serde_json::Value>,
    terminal_by_request: HashMap<(String, String), serde_json::Value>,
    hits: HashMap<String, u64>,
    statuses: Vec<(String, u16)>,
    bodies: HashMap<String, Vec<serde_json::Value>>,
    req_headers: HashMap<String, Vec<String>>,
    auth_headers: HashMap<String, Vec<String>>,
    /// Full §3 header map per hit (service-identity / deadline probes).
    all_headers: HashMap<String, Vec<HashMap<String, String>>>,
    seq: u64,
    /// Fault injection: settle responses wait this long AFTER the row is
    /// written (timeout-ambiguity probe: the server did the work, the edge
    /// timed out waiting for the bytes).
    settle_delay_ms: u64,
}

#[derive(Clone, Default)]
struct MockBroker {
    state: Arc<Mutex<BrokerState>>,
}

impl MockBroker {
    fn hits(&self, path: &str) -> u64 {
        *self.state.lock().unwrap().hits.get(path).unwrap_or(&0)
    }
    fn statuses(&self) -> Vec<(String, u16)> {
        self.state.lock().unwrap().statuses.clone()
    }
    fn body(&self, path: &str, i: usize) -> serde_json::Value {
        self.state.lock().unwrap().bodies[path][i].clone()
    }
    fn req_header(&self, path: &str, i: usize) -> String {
        self.state.lock().unwrap().req_headers[path][i].clone()
    }
    fn auth_header(&self, path: &str, i: usize) -> String {
        self.state.lock().unwrap().auth_headers[path][i].clone()
    }
    fn header(&self, path: &str, i: usize, name: &str) -> String {
        self.state.lock().unwrap().all_headers[path][i]
            .get(name)
            .cloned()
            .unwrap_or_default()
    }
    fn hold_count(&self) -> usize {
        self.state.lock().unwrap().holds.len()
    }
    fn reserve_count(&self) -> usize {
        self.state.lock().unwrap().by_request.len()
    }
}

fn record(
    st: &mut BrokerState,
    path: &str,
    headers: &axum::http::HeaderMap,
    body: &serde_json::Value,
    status: u16,
) {
    *st.hits.entry(path.to_string()).or_insert(0) += 1;
    st.statuses.push((path.to_string(), status));
    st.bodies
        .entry(path.to_string())
        .or_default()
        .push(body.clone());
    let header = |name: &str| {
        headers
            .get(name)
            .and_then(|v| v.to_str().ok())
            .unwrap_or("")
            .to_string()
    };
    st.req_headers
        .entry(path.to_string())
        .or_default()
        .push(header("x-request-id"));
    st.auth_headers
        .entry(path.to_string())
        .or_default()
        .push(header("authorization"));
    let mut full = HashMap::new();
    for (k, v) in headers {
        full.insert(k.to_string(), v.to_str().unwrap_or("").to_string());
    }
    st.all_headers
        .entry(path.to_string())
        .or_default()
        .push(full);
}

/// 8-4-4-4-12 hex (`budget_*.schema.json` `format: uuid` parity).
/// Deliberately strict dashed-canonical-only and therefore fail-safe: exotic
/// but server-acceptable spellings (braced, urn:, dashless) 422 here instead
/// of passing. Strictness can only over-422 the mock, never mask an edge bug.
fn is_uuid(s: &str) -> bool {
    const LENS: [usize; 5] = [8, 4, 4, 4, 12];
    let parts: Vec<&str> = s.split('-').collect();
    parts.len() == 5
        && LENS
            .iter()
            .zip(parts.iter())
            .all(|(len, p)| p.len() == *len && p.bytes().all(|b| b.is_ascii_hexdigit()))
}

/// `^\d+(\.\d+)?$` (`budget_settlement.schema.json` `actual_cost_usd` parity).
fn is_decimal_string(s: &str) -> bool {
    let mut parts = s.split('.');
    let int = parts.next().unwrap_or("");
    let frac = parts.next();
    parts.next().is_none()
        && !int.is_empty()
        && int.bytes().all(|b| b.is_ascii_digit())
        && frac.is_none_or(|f| !f.is_empty() && f.bytes().all(|b| b.is_ascii_digit()))
}

fn unprocessable(
    body: serde_json::Value,
) -> (axum::http::StatusCode, axum::Json<serde_json::Value>) {
    (
        axum::http::StatusCode::UNPROCESSABLE_ENTITY,
        axum::Json(body),
    )
}

fn hold_row(
    hold_id: &str,
    scope_type: &str,
    scope_id: &str,
    micros: i64,
    status: &str,
) -> serde_json::Value {
    serde_json::json!({
        "hold_id": hold_id,
        "scope_type": scope_type,
        "scope_id": scope_id,
        "amount_micros": micros,
        "status": status,
        "expires_at": "2030-01-01T00:00:00Z",
    })
}

/// Frozen `budget_reservation.schema.json` keys (`additionalProperties: false`).
const RESERVE_KEYS: [&str; 7] = [
    "scope_type",
    "scope_id",
    "amount_micros",
    "request_id",
    "api_key_id",
    "run_id",
    "ttl_seconds",
];

fn handle_reserve(
    state: &Mutex<BrokerState>,
    headers: &axum::http::HeaderMap,
    body: serde_json::Value,
) -> (axum::http::StatusCode, axum::Json<serde_json::Value>) {
    use axum::http::StatusCode;
    let mut st = state.lock().unwrap();
    let Some(obj) = body.as_object() else {
        record(&mut st, "reserve", headers, &body, 422);
        return unprocessable(serde_json::json!({"detail": "invalid reservation"}));
    };
    if !obj.keys().all(|k| RESERVE_KEYS.contains(&k.as_str())) {
        record(&mut st, "reserve", headers, &body, 422);
        return unprocessable(serde_json::json!({"detail": "unknown reservation key"}));
    }
    let req_id = obj
        .get("request_id")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();
    // Blank idempotency keys never reach the mock through `HttpPorts` (the
    // edge 503s first, like the ledger guard); the 422 here is direct-wire
    // parity only, and blank keys are never deduped.
    if req_id.trim().is_empty() {
        record(&mut st, "reserve", headers, &body, 422);
        return unprocessable(serde_json::json!({"detail": "request_id required"}));
    }
    // Idempotent replay: the same `request_id` adopts the existing row.
    if let Some(row) = st.by_request.get(&req_id).cloned() {
        record(&mut st, "reserve", headers, &body, 200);
        return (StatusCode::OK, axum::Json(row));
    }
    let scope = obj.get("scope_type").and_then(|v| v.as_str()).unwrap_or("");
    let scope_id = obj.get("scope_id").and_then(|v| v.as_str()).unwrap_or("");
    let micros = obj
        .get("amount_micros")
        .and_then(|v| v.as_i64())
        .unwrap_or(0);
    // `ttl_seconds` rides only when the caller sets it; when present it must
    // be an integer >= 1 (schema `minimum: 1`, `default: 300` otherwise).
    let ttl_ok = match obj.get("ttl_seconds") {
        None => true,
        Some(v) => v.as_u64().is_some_and(|t| t >= 1),
    };
    // Optional UUID keys (`format: uuid`, `null` allowed): the edge omits them
    // when unset, so a present non-null value must be UUID-shaped.
    let key_ok = |name: &str| match obj.get(name) {
        None => true,
        Some(v) => v.is_null() || v.as_str().is_some_and(is_uuid),
    };
    if !["user", "org", "key", "agent"].contains(&scope)
        || !is_uuid(scope_id)
        || micros <= 0
        || !ttl_ok
        || !key_ok("api_key_id")
        || !key_ok("run_id")
    {
        record(&mut st, "reserve", headers, &body, 422);
        return unprocessable(serde_json::json!({"detail": "invalid reservation"}));
    }
    st.seq += 1;
    let hold_id = format!("00000000-0000-4000-8000-{:012}", st.seq);
    let row = hold_row(&hold_id, scope, scope_id, micros, "held");
    st.holds.insert(hold_id, row.clone());
    st.by_request.insert(req_id, row.clone());
    record(&mut st, "reserve", headers, &body, 201);
    (StatusCode::CREATED, axum::Json(row))
}

const REFUND_REASONS: [&str; 4] = ["cancel", "fail", "timeout", "duplicate"];

/// Frozen per-op keys (the settlement/refund schemas carry no
/// `additionalProperties`, so unknown keys are 422 like the reservation).
const SETTLE_KEYS: [&str; 4] = ["hold_id", "tokens", "actual_cost_usd", "request_id"];
const REFUND_KEYS: [&str; 3] = ["hold_id", "request_id", "reason"];

fn handle_terminal(
    state: &Mutex<BrokerState>,
    headers: &axum::http::HeaderMap,
    body: serde_json::Value,
    path: &str,
    settled_status: &str,
) -> (axum::http::StatusCode, axum::Json<serde_json::Value>) {
    use axum::http::StatusCode;
    let mut st = state.lock().unwrap();
    let Some(obj) = body.as_object() else {
        record(&mut st, path, headers, &body, 422);
        return unprocessable(serde_json::json!({"detail": "invalid hold op"}));
    };
    let allowed: &[&str] = if path == "settle" {
        &SETTLE_KEYS
    } else {
        &REFUND_KEYS
    };
    if !obj.keys().all(|k| allowed.contains(&k.as_str())) {
        record(&mut st, path, headers, &body, 422);
        return unprocessable(serde_json::json!({"detail": "unknown hold op key"}));
    }
    let req_id = body
        .get("request_id")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();
    // Unreachable via `HttpPorts` (blank request ids 503 locally); parity 422.
    if req_id.trim().is_empty() {
        record(&mut st, path, headers, &body, 422);
        return unprocessable(serde_json::json!({"detail": "request_id required"}));
    }
    let hold_id = body
        .get("hold_id")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();
    if !is_uuid(&hold_id) {
        record(&mut st, path, headers, &body, 422);
        return unprocessable(serde_json::json!({"detail": "invalid hold_id"}));
    }
    // Frozen-schema shape checks run before idempotency or lookup, like
    // server-side Pydantic validation.
    if path == "settle" {
        let actual_ok = body
            .get("actual_cost_usd")
            .and_then(|v| v.as_str())
            .is_some_and(is_decimal_string);
        // Schema `tokens: integer, minimum: 0`: negative / fractional /
        // stringified counts are 422 (the edge always sends a u64).
        let tokens_ok = body.get("tokens").and_then(|v| v.as_u64()).is_some();
        if !actual_ok || !tokens_ok {
            record(&mut st, path, headers, &body, 422);
            return unprocessable(serde_json::json!({"detail": "invalid actual_cost_usd"}));
        }
    } else {
        let reason_ok = body
            .get("reason")
            .and_then(|v| v.as_str())
            .is_some_and(|r| REFUND_REASONS.contains(&r));
        if !reason_ok {
            record(&mut st, path, headers, &body, 422);
            return unprocessable(serde_json::json!({"detail": "invalid refund reason"}));
        }
    }
    // Same-`request_id` replay adopts the stored row without touching state.
    let key = (path.to_string(), req_id);
    if let Some(row) = st.terminal_by_request.get(&key).cloned() {
        record(&mut st, path, headers, &body, 200);
        return (StatusCode::OK, axum::Json(row));
    }
    let Some(mut row) = st.holds.get(&hold_id).cloned() else {
        record(&mut st, path, headers, &body, 404);
        return (
            StatusCode::NOT_FOUND,
            axum::Json(serde_json::json!({"detail": "hold not found"})),
        );
    };
    // Row-guard: only `held` moves; a replayed terminal hold returns its
    // current row with no double-move.
    if row.get("status").and_then(|v| v.as_str()) == Some("held") {
        row["status"] = serde_json::Value::String(settled_status.to_string());
        st.holds.insert(hold_id, row.clone());
    }
    st.terminal_by_request.insert(key, row.clone());
    record(&mut st, path, headers, &body, 200);
    (StatusCode::OK, axum::Json(row))
}

async fn reserve_route(
    axum::extract::State(state): axum::extract::State<Arc<Mutex<BrokerState>>>,
    headers: axum::http::HeaderMap,
    body: axum::Json<serde_json::Value>,
) -> (axum::http::StatusCode, axum::Json<serde_json::Value>) {
    handle_reserve(&state, &headers, body.0)
}

async fn settle_route(
    axum::extract::State(state): axum::extract::State<Arc<Mutex<BrokerState>>>,
    headers: axum::http::HeaderMap,
    body: axum::Json<serde_json::Value>,
) -> (axum::http::StatusCode, axum::Json<serde_json::Value>) {
    let delay_ms = state.lock().unwrap().settle_delay_ms;
    let out = handle_terminal(&state, &headers, body.0, "settle", "settled");
    // Fault injection (timeout probe): the row is already written above; only
    // the response bytes are slow, so an edge timeout leaves server state
    // behind for the replay to adopt.
    if delay_ms > 0 {
        tokio::time::sleep(std::time::Duration::from_millis(delay_ms)).await;
    }
    out
}

async fn refund_route(
    axum::extract::State(state): axum::extract::State<Arc<Mutex<BrokerState>>>,
    headers: axum::http::HeaderMap,
    body: axum::Json<serde_json::Value>,
) -> (axum::http::StatusCode, axum::Json<serde_json::Value>) {
    handle_terminal(&state, &headers, body.0, "refund", "refunded")
}

async fn serve(app: axum::Router) -> String {
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    tokio::spawn(async move { axum::serve(listener, app).await });
    format!("http://{addr}")
}

async fn mock_broker() -> (String, MockBroker) {
    let broker = MockBroker::default();
    let app = axum::Router::new()
        .route(
            "/internal/v1/budget-reserve",
            axum::routing::post(reserve_route),
        )
        .route(
            "/internal/v1/budget-settle",
            axum::routing::post(settle_route),
        )
        .route(
            "/internal/v1/budget-refund",
            axum::routing::post(refund_route),
        )
        .with_state(broker.state.clone());
    (serve(app).await, broker)
}

/// Accepts TCP and immediately drops it (connection reset), counting accepts:
/// a countable severed broker, so the no-retry proof can assert attempts.
/// The accept loop lives until the test process exits (one ephemeral-port
/// listener per test); no cleanup needed and nothing leaks across tests.
async fn mock_blackhole() -> (String, Arc<Mutex<u64>>) {
    let hits = Arc::new(Mutex::new(0u64));
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    let h = hits.clone();
    tokio::spawn(async move {
        loop {
            let Ok((sock, _)) = listener.accept().await else {
                break;
            };
            *h.lock().unwrap() += 1;
            drop(sock);
        }
    });
    (format!("http://{addr}"), hits)
}

/// Settle path that always answers 500 with a hit counter (5xx→503 + no-retry).
async fn mock_500_settle() -> (String, Arc<Mutex<u64>>) {
    let hits = Arc::new(Mutex::new(0u64));
    let h = hits.clone();
    let app = axum::Router::new().route(
        "/internal/v1/budget-settle",
        axum::routing::post(move || {
            let h = h.clone();
            async move {
                *h.lock().unwrap() += 1;
                (
                    axum::http::StatusCode::INTERNAL_SERVER_ERROR,
                    axum::Json(serde_json::json!({"detail": "boom"})),
                )
            }
        }),
    );
    (serve(app).await, hits)
}

/// Settle path that answers 200 with an unparsable body (malformed→503 + no-retry).
async fn mock_garbled_settle() -> (String, Arc<Mutex<u64>>) {
    let hits = Arc::new(Mutex::new(0u64));
    let h = hits.clone();
    let app = axum::Router::new().route(
        "/internal/v1/budget-settle",
        axum::routing::post(move || {
            let h = h.clone();
            async move {
                *h.lock().unwrap() += 1;
                (axum::http::StatusCode::OK, "this is not a hold row")
            }
        }),
    );
    (serve(app).await, hits)
}

fn ports_at(broker: &str) -> HttpPorts {
    HttpPorts::new(HttpPortsConfig {
        invoke: "http://invoke".into(),
        broker: broker.into(),
        catalog: "http://catalog".into(),
        valkey: gateway::store::ValkeyCache::new("redis://127.0.0.1:1/0", false).unwrap(),
        spend_snapshot_url: None,
        service_identity: "gateway/0.1.0".into(),
        service_secret: "s".into(),
        internal_token: "tok".into(),
        internal_timeout_ms: DEFAULT_INTERNAL_TIMEOUT_MS,
    })
}

/// Raw POST of an already-shaped JSON value (pins mock schema parity directly).
async fn post_status(client: &reqwest::Client, url: &str, body: serde_json::Value) -> u16 {
    client
        .post(url)
        .json(&body)
        .send()
        .await
        .unwrap()
        .status()
        .as_u16()
}

/// Raw POST of a literal body (non-object JSON the typed edge can never
/// send, e.g. arrays/strings aimed at the reservation endpoint).
async fn post_raw_status(client: &reqwest::Client, url: &str, raw: &str) -> u16 {
    client
        .post(url)
        .header("content-type", "application/json")
        .body(raw.to_string())
        .send()
        .await
        .unwrap()
        .status()
        .as_u16()
}

const SCOPE_ID: &str = "33333333-3333-4333-8333-333333333333";

fn dec(s: &str) -> Decimal {
    Decimal::from_str(s).unwrap()
}

fn reserve_req(request_id: &str) -> BudgetReserve {
    BudgetReserve {
        scope_type: "org".into(),
        scope_id: SCOPE_ID.into(),
        amount_usd: dec("1.25"),
        request_id: request_id.into(),
        api_key_id: None,
        run_id: None,
        ttl_seconds: None,
        deadline_ms: Some(5_000),
    }
}

fn settle_req(hold_id: &str, request_id: &str) -> BudgetSettle {
    BudgetSettle {
        hold_id: hold_id.into(),
        tokens: 15,
        actual_cost_usd: dec("0.05"),
        request_id: request_id.into(),
        deadline_ms: Some(5_000),
    }
}

fn refund_req(hold_id: &str, request_id: &str) -> BudgetRefund {
    BudgetRefund {
        hold_id: hold_id.into(),
        request_id: request_id.into(),
        reason: BudgetRefundReason::Cancel,
        deadline_ms: Some(5_000),
    }
}

#[tokio::test]
async fn reserve_then_settle_happy_path() {
    let (base, broker) = mock_broker().await;
    let p = ports_at(&base);
    let hold = p.reserve_hold(&reserve_req("req-settle-1")).await.unwrap();
    assert_eq!(hold.status, "held");
    assert!(is_uuid(&hold.hold_id));
    assert_eq!(hold.scope_type.as_deref(), Some("org"));
    assert_eq!(hold.scope_id.as_deref(), Some(SCOPE_ID));
    assert!(is_uuid(hold.scope_id.as_deref().unwrap()));
    assert_eq!(hold.amount_micros, Some(1_250_000));
    let expires = hold.expires_at.as_deref().unwrap();
    assert!(chrono::DateTime::parse_from_rfc3339(expires).is_ok());

    let settled = p
        .settle_hold(&settle_req(&hold.hold_id, "req-settle-2"))
        .await
        .unwrap();
    assert_eq!(settled.status, "settled");
    assert_eq!(settled.hold_id, hold.hold_id);

    // The mock answered 201 then 200.
    assert_eq!(
        broker.statuses(),
        vec![("reserve".to_string(), 201), ("settle".to_string(), 200)]
    );
    // Wire honesty: micros as a JSON number, tokens as a JSON number,
    // actuals as a DECIMAL STRING (never a float), §3 headers echoing the
    // body request id, and a Bearer credential on every internal call.
    assert_eq!(
        broker.body("reserve", 0)["amount_micros"],
        serde_json::json!(1_250_000)
    );
    assert_eq!(broker.body("settle", 0)["tokens"], serde_json::json!(15));
    assert_eq!(
        broker.body("settle", 0)["actual_cost_usd"],
        serde_json::json!("0.05")
    );
    assert_eq!(broker.req_header("reserve", 0), "req-settle-1");
    assert_eq!(broker.req_header("settle", 0), "req-settle-2");
    // §3 service split rides every internal call; the deadline rides only
    // when the caller sets one (presence shape asserted, not the value).
    assert_eq!(broker.header("reserve", 0, "x-service-name"), "gateway");
    assert_eq!(broker.header("reserve", 0, "x-service-version"), "0.1.0");
    assert!(!broker.header("reserve", 0, "x-deadline-ms").is_empty());
    for (path, i) in [("reserve", 0), ("settle", 0)] {
        let auth = broker.auth_header(path, i);
        assert!(auth.starts_with("Bearer ") && auth.len() > "Bearer ".len());
    }
}

#[tokio::test]
async fn reserve_then_refund_happy_path() {
    let (base, broker) = mock_broker().await;
    let p = ports_at(&base);
    let hold = p.reserve_hold(&reserve_req("req-refund-1")).await.unwrap();
    assert_eq!(hold.status, "held");

    let refunded = p
        .refund_hold(&refund_req(&hold.hold_id, "req-refund-2"))
        .await
        .unwrap();
    assert_eq!(refunded.status, "refunded");
    assert_eq!(refunded.hold_id, hold.hold_id);
    assert_eq!(
        broker.body("refund", 0)["reason"],
        serde_json::json!("cancel")
    );
    assert_eq!(broker.req_header("refund", 0), "req-refund-2");
    let auth = broker.auth_header("refund", 0);
    assert!(auth.starts_with("Bearer ") && auth.len() > "Bearer ".len());
}

#[tokio::test]
async fn reserve_ttl_and_key_ids_pass_through() {
    let (base, broker) = mock_broker().await;
    let p = ports_at(&base);
    // Absent by default (the server default of 300s applies); unset UUID
    // keys are omitted from the wire, never sent null.
    p.reserve_hold(&reserve_req("req-ttl-1")).await.unwrap();
    assert!(broker.body("reserve", 0).get("ttl_seconds").is_none());
    assert!(broker.body("reserve", 0).get("api_key_id").is_none());
    assert!(broker.body("reserve", 0).get("run_id").is_none());
    // Present when set.
    let mut req = reserve_req("req-ttl-2");
    req.ttl_seconds = Some(45);
    req.api_key_id = Some("11111111-1111-4111-8111-111111111111".into());
    let hold = p.reserve_hold(&req).await.unwrap();
    assert_eq!(hold.status, "held");
    assert_eq!(
        broker.body("reserve", 1)["ttl_seconds"],
        serde_json::json!(45)
    );
    assert_eq!(
        broker.body("reserve", 1)["api_key_id"],
        serde_json::json!("11111111-1111-4111-8111-111111111111")
    );
    // No deadline set → no deadline header (never a blank/zero value).
    let mut no_deadline = reserve_req("req-ttl-3");
    no_deadline.deadline_ms = None;
    p.reserve_hold(&no_deadline).await.unwrap();
    assert_eq!(broker.header("reserve", 2, "x-deadline-ms"), "");
}

#[tokio::test]
async fn double_settle_replay_returns_current_row() {
    let (base, broker) = mock_broker().await;
    let p = ports_at(&base);
    let hold = p.reserve_hold(&reserve_req("req-replay-1")).await.unwrap();
    let first = p
        .settle_hold(&settle_req(&hold.hold_id, "req-replay-2"))
        .await
        .unwrap();
    assert_eq!(first.status, "settled");
    // Replay with a fresh idempotency key: the same row, no second move.
    let second = p
        .settle_hold(&settle_req(&hold.hold_id, "req-replay-3"))
        .await
        .unwrap();
    assert_eq!(second, first);
    // Same-`request_id` replay adopts the stored row without touching state.
    let third = p
        .settle_hold(&settle_req(&hold.hold_id, "req-replay-2"))
        .await
        .unwrap();
    assert_eq!(third, first);
    // One POST per call (the edge never retries internally), one row total.
    assert_eq!(broker.hits("settle"), 3);
    assert_eq!(broker.hold_count(), 1);
}

#[tokio::test]
async fn cross_terminal_replays_return_current_row_without_move() {
    let (base, broker) = mock_broker().await;
    let p = ports_at(&base);
    // settled → refund replays the settled row (no refund of a settled hold).
    let h1 = p.reserve_hold(&reserve_req("req-cross-1")).await.unwrap();
    let settled = p
        .settle_hold(&settle_req(&h1.hold_id, "req-cross-2"))
        .await
        .unwrap();
    let replay = p
        .refund_hold(&refund_req(&h1.hold_id, "req-cross-3"))
        .await
        .unwrap();
    assert_eq!(replay, settled);
    assert_eq!(replay.status, "settled");
    // refunded → settle replays the refunded row (no settle of a refund).
    let h2 = p.reserve_hold(&reserve_req("req-cross-4")).await.unwrap();
    let refunded = p
        .refund_hold(&refund_req(&h2.hold_id, "req-cross-5"))
        .await
        .unwrap();
    let replay2 = p
        .settle_hold(&settle_req(&h2.hold_id, "req-cross-6"))
        .await
        .unwrap();
    assert_eq!(replay2, refunded);
    assert_eq!(replay2.status, "refunded");
    assert_eq!(broker.hold_count(), 2);
}

#[tokio::test]
async fn duplicate_reserve_is_idempotent() {
    let (base, broker) = mock_broker().await;
    let p = ports_at(&base);
    let req = reserve_req("req-dup-1");
    let first = p.reserve_hold(&req).await.unwrap();
    let second = p.reserve_hold(&req).await.unwrap();
    assert_eq!(second.hold_id, first.hold_id);
    assert_eq!(second.status, "held");
    // Both POSTs reached the broker (dedup is server-side); still one hold.
    assert_eq!(broker.hits("reserve"), 2);
    assert_eq!(broker.hold_count(), 1);
    assert_eq!(broker.reserve_count(), 1);
}

#[tokio::test]
async fn invalid_transitions_map_honestly() {
    let (base, broker) = mock_broker().await;
    let p = ports_at(&base);
    // Unknown hold: the server 404 becomes NotFound, never a 503 or a row.
    let err = p
        .settle_hold(&settle_req(
            "00000000-0000-4000-8000-000000999999",
            "req-404-1",
        ))
        .await
        .unwrap_err();
    assert_eq!(err.status, 404);
    assert_eq!(err.code, ErrorCode::NotFound);
    let err = p
        .refund_hold(&refund_req(
            "00000000-0000-4000-8000-000000999999",
            "req-404-2",
        ))
        .await
        .unwrap_err();
    assert_eq!(err.status, 404);
    assert_eq!(err.code, ErrorCode::NotFound);
    // Bad scope never reaches the wire: the edge-local guard is a 422.
    let mut bad = reserve_req("req-bad-scope");
    bad.scope_type = "nobody".into();
    let err = p.reserve_hold(&bad).await.unwrap_err();
    assert_eq!(err.status, 422);
    assert_eq!(err.code, ErrorCode::ValidationError);
    assert_eq!(broker.hits("reserve"), 0);
    // Zero TTL likewise never posts (schema `minimum: 1`).
    let mut ttl = reserve_req("req-bad-ttl");
    ttl.ttl_seconds = Some(0);
    let err = p.reserve_hold(&ttl).await.unwrap_err();
    assert_eq!(err.status, 422);
    assert_eq!(broker.hits("reserve"), 0);
    // Blank hold id likewise never posts.
    let mut blank = settle_req("00000000-0000-4000-8000-000000000001", "req-blank");
    blank.hold_id = "   ".into();
    let err = p.settle_hold(&blank).await.unwrap_err();
    assert_eq!(err.status, 422);
    assert_eq!(broker.hits("settle"), 1);
}

#[tokio::test]
async fn mock_enforces_frozen_schema_shapes() {
    // Pins the stand-in itself: what the frozen schemas reject, the mock
    // 422s. The edge-guarded shapes are unreachable via `HttpPorts` (local
    // 503/422 first); this test drives the mock over raw HTTP instead.
    let (base, _) = mock_broker().await;
    let client = reqwest::Client::new();
    let reserve = format!("{base}/internal/v1/budget-reserve");
    let settle = format!("{base}/internal/v1/budget-settle");
    let refund = format!("{base}/internal/v1/budget-refund");
    let valid_reserve = || {
        serde_json::json!({
            "scope_type": "org", "scope_id": SCOPE_ID,
            "amount_micros": 100, "request_id": "req-raw-1",
        })
    };
    assert_eq!(post_status(&client, &reserve, valid_reserve()).await, 201);
    // `additionalProperties: false`: unknown keys are 422.
    let mut extra = valid_reserve();
    extra["request_id"] = serde_json::json!("req-raw-2");
    extra["nope"] = serde_json::json!(1);
    assert_eq!(post_status(&client, &reserve, extra).await, 422);
    // Non-UUID scope_id, zero TTL, and blank request_id are 422.
    for (i, mut body) in [valid_reserve(), valid_reserve(), valid_reserve()]
        .into_iter()
        .enumerate()
    {
        body["request_id"] = serde_json::json!(format!("req-raw-bad-{i}"));
        match i {
            0 => body["scope_id"] = serde_json::json!("not-a-uuid"),
            1 => body["ttl_seconds"] = serde_json::json!(0),
            _ => body["request_id"] = serde_json::json!("   "),
        }
        assert_eq!(post_status(&client, &reserve, body).await, 422, "case {i}");
    }
    // Terminal shapes: non-UUID hold ids are 422 on both paths.
    let hold_id = "00000000-0000-4000-8000-000000000001";
    let valid_settle = |suffix: &str| {
        serde_json::json!({
            "hold_id": hold_id, "tokens": 1,
            "actual_cost_usd": "0.01", "request_id": format!("req-raw-s{suffix}"),
        })
    };
    let valid_refund = |suffix: &str| {
        serde_json::json!({
            "hold_id": hold_id, "request_id": format!("req-raw-r{suffix}"),
            "reason": "cancel",
        })
    };
    let mut bad_hold = valid_settle("h");
    bad_hold["hold_id"] = serde_json::json!("nope");
    assert_eq!(post_status(&client, &settle, bad_hold).await, 422);
    let mut bad_hold = valid_refund("h");
    bad_hold["hold_id"] = serde_json::json!("nope");
    assert_eq!(post_status(&client, &refund, bad_hold).await, 422);
    // Non-decimal, negative, and numeric (non-string) actuals are 422.
    for (i, actual) in [
        serde_json::json!("abc"),
        serde_json::json!("-1"),
        serde_json::json!(0.05),
    ]
    .into_iter()
    .enumerate()
    {
        let mut bad = valid_settle(&format!("a{i}"));
        bad["actual_cost_usd"] = actual;
        assert_eq!(post_status(&client, &settle, bad).await, 422, "actual {i}");
    }
    // Non-u64 token counts (negative, stringified) are 422.
    for (i, tokens) in [serde_json::json!(-1), serde_json::json!("x")]
        .into_iter()
        .enumerate()
    {
        let mut bad = valid_settle(&format!("t{i}"));
        bad["tokens"] = tokens;
        assert_eq!(post_status(&client, &settle, bad).await, 422, "tokens {i}");
    }
    // Unknown terminal keys are 422 on both paths.
    let mut extra_settle = valid_settle("x");
    extra_settle["nope"] = serde_json::json!(1);
    assert_eq!(post_status(&client, &settle, extra_settle).await, 422);
    let mut extra_refund = valid_refund("x");
    extra_refund["nope"] = serde_json::json!(1);
    assert_eq!(post_status(&client, &refund, extra_refund).await, 422);
    // Off-enum refund reasons are 422.
    let mut bad_reason = valid_refund("reason");
    bad_reason["reason"] = serde_json::json!("sometimes");
    assert_eq!(post_status(&client, &refund, bad_reason).await, 422);
    // Malformed key ids are 422; explicit null stays allowed (schema `null`).
    let mut bad_key = valid_reserve();
    bad_key["request_id"] = serde_json::json!("req-raw-key");
    bad_key["api_key_id"] = serde_json::json!("not-a-uuid");
    assert_eq!(post_status(&client, &reserve, bad_key).await, 422);
    let mut null_key = valid_reserve();
    null_key["request_id"] = serde_json::json!("req-raw-null");
    null_key["api_key_id"] = serde_json::json!(null);
    assert_eq!(post_status(&client, &reserve, null_key).await, 201);
    // Non-object reservation bodies are 422 (the typed edge can never send
    // these; direct-wire parity only).
    assert_eq!(post_raw_status(&client, &reserve, "[1, 2]").await, 422);
    assert_eq!(post_raw_status(&client, &reserve, "\"str\"").await, 422);
}

#[tokio::test]
async fn broker_outage_fails_closed_without_state_change() {
    let (base, broker) = mock_broker().await;
    let live = ports_at(&base);
    // A severed broker fails closed 503 on every op — exactly one attempt
    // each (the edge never retries a unary internal call).
    let (dead_base, dead_hits) = mock_blackhole().await;
    let dead = ports_at(&dead_base);
    let err = dead
        .reserve_hold(&reserve_req("req-dead-1"))
        .await
        .unwrap_err();
    assert_eq!(err.status, 503);
    assert_eq!(err.code, ErrorCode::DatabaseError);
    assert_eq!(*dead_hits.lock().unwrap(), 1);
    let err = dead
        .settle_hold(&settle_req(
            "00000000-0000-4000-8000-000000000001",
            "req-dead-2",
        ))
        .await
        .unwrap_err();
    assert_eq!(err.status, 503);
    assert_eq!(err.code, ErrorCode::DatabaseError);
    assert_eq!(*dead_hits.lock().unwrap(), 2);
    let err = dead
        .refund_hold(&refund_req(
            "00000000-0000-4000-8000-000000000001",
            "req-dead-3",
        ))
        .await
        .unwrap_err();
    assert_eq!(err.status, 503);
    assert_eq!(err.code, ErrorCode::DatabaseError);
    assert_eq!(*dead_hits.lock().unwrap(), 3);
    // The failed settle moved nothing: the live broker still settles the hold.
    let hold = live
        .reserve_hold(&reserve_req("req-outage-1"))
        .await
        .unwrap();
    let err = dead
        .settle_hold(&settle_req(&hold.hold_id, "req-outage-2"))
        .await
        .unwrap_err();
    assert_eq!(err.status, 503);
    assert_eq!(err.code, ErrorCode::DatabaseError);
    let settled = live
        .settle_hold(&settle_req(&hold.hold_id, "req-outage-3"))
        .await
        .unwrap();
    assert_eq!(settled.status, "settled");
    assert_eq!(broker.hits("settle"), 1);
}

#[tokio::test]
async fn slow_broker_timeout_is_single_attempt_and_replay_adopts() {
    // Fault injection: settle responses wait 1s AFTER the row is written.
    let (base, broker) = mock_broker().await;
    broker.state.lock().unwrap().settle_delay_ms = 1_000;
    let p = ports_at(&base);
    let hold = p.reserve_hold(&reserve_req("req-slow-1")).await.unwrap();
    // The 250ms deadline fires mid-response: fail-closed 503, one POST.
    let mut slow = settle_req(&hold.hold_id, "req-slow-2");
    slow.deadline_ms = Some(250);
    let err = p.settle_hold(&slow).await.unwrap_err();
    assert_eq!(err.status, 503);
    assert_eq!(err.code, ErrorCode::DatabaseError);
    assert_eq!(broker.hits("settle"), 1);
    // Timeout ambiguity resolves by replay: the same `request_id` adopts the
    // row the first attempt wrote, with no second move.
    let adopted = p
        .settle_hold(&settle_req(&hold.hold_id, "req-slow-2"))
        .await
        .unwrap();
    assert_eq!(adopted.status, "settled");
    assert_eq!(adopted.hold_id, hold.hold_id);
    assert_eq!(broker.hits("settle"), 2);
    assert_eq!(broker.hold_count(), 1);
}

#[tokio::test]
async fn settle_5xx_fails_closed_with_single_attempt() {
    let (base, hits) = mock_500_settle().await;
    let p = ports_at(&base);
    let err = p
        .settle_hold(&settle_req(
            "00000000-0000-4000-8000-000000000001",
            "req-500-1",
        ))
        .await
        .unwrap_err();
    assert_eq!(err.status, 503);
    assert_eq!(err.code, ErrorCode::DatabaseError);
    assert_eq!(*hits.lock().unwrap(), 1);
}

#[tokio::test]
async fn settle_garbled_body_fails_closed_with_single_attempt() {
    let (base, hits) = mock_garbled_settle().await;
    let p = ports_at(&base);
    let err = p
        .settle_hold(&settle_req(
            "00000000-0000-4000-8000-000000000001",
            "req-garbled-1",
        ))
        .await
        .unwrap_err();
    assert_eq!(err.status, 503);
    assert_eq!(err.code, ErrorCode::DatabaseError);
    assert_eq!(*hits.lock().unwrap(), 1);
}

#[tokio::test]
async fn concurrent_reserves_same_request_id_share_one_hold() {
    let (base, broker) = mock_broker().await;
    let p = ports_at(&base);
    let req = reserve_req("req-concurrent-1");
    let handles: Vec<_> = (0..8)
        .map(|_| {
            let p = p.clone();
            let r = req.clone();
            tokio::spawn(async move { p.reserve_hold(&r).await })
        })
        .collect();
    let mut ids = Vec::new();
    for h in handles {
        ids.push(h.await.unwrap().unwrap().hold_id);
    }
    assert!(ids.iter().all(|id| *id == ids[0]));
    assert_eq!(broker.hold_count(), 1);
    assert_eq!(broker.reserve_count(), 1);
    assert_eq!(broker.hits("reserve"), 8);
}

#[tokio::test]
async fn concurrent_settles_share_single_move() {
    // Limitation: handlers serialize on a std Mutex, so this proves edge
    // fan-out (8 POSTs → 1 row, every caller sees the current row), not a
    // DB-level race — the server row-guard owns real serialization. The std
    // Mutex is deliberate: the critical sections are microseconds, and a
    // tokio Mutex would only hide the same test-level serialization.
    let (base, broker) = mock_broker().await;
    let p = ports_at(&base);
    let hold = p.reserve_hold(&reserve_req("req-race-1")).await.unwrap();
    let handles: Vec<_> = (0..8)
        .map(|i| {
            let p = p.clone();
            let h = hold.hold_id.clone();
            tokio::spawn(async move {
                p.settle_hold(&settle_req(&h, &format!("req-race-s{i}")))
                    .await
            })
        })
        .collect();
    let mut rows = Vec::new();
    for h in handles {
        let row = h.await.unwrap().unwrap();
        assert_eq!(row.status, "settled");
        assert_eq!(row.hold_id, hold.hold_id);
        rows.push(row);
    }
    assert!(rows.windows(2).all(|w| w[0] == w[1]));
    assert_eq!(broker.hits("settle"), 8);
    assert_eq!(broker.hold_count(), 1);
}
