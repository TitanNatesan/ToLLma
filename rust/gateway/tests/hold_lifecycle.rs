//! Canonical accounting seam: reserve → finalize/refund/snapshot against a
//! mock platform-workspace (`/internal/v1/accounting/*`).
//!
//! The server owns the hold state machine, ledger, projection, and outbox.
//! The Rust edge is a thin HTTP seam: fail-closed 503 on transport/timeout/
//! malformed, honest 403/404/409/422/429 mapping, exact Decimal money strings,
//! §3 headers, and one attempt per call.

use axum::response::IntoResponse;
use gateway::{
    error::ErrorCode,
    live::{HttpPorts, HttpPortsConfig, DEFAULT_INTERNAL_TIMEOUT_MS},
    providers::{
        Accounting, AccountingFinalizeRequest, AccountingRefundRequest, AccountingReserveRequest,
        AccountingSnapshotRequest,
    },
};
use rust_decimal::Decimal;
use std::collections::HashMap;
use std::str::FromStr;
use std::sync::{Arc, Mutex};

#[derive(Default)]
struct BrokerState {
    holds_by_request: HashMap<String, serde_json::Value>,
    hits: HashMap<String, u64>,
    statuses: Vec<(String, u16)>,
    bodies: HashMap<String, Vec<serde_json::Value>>,
    headers: HashMap<String, Vec<HashMap<String, String>>>,
    seq: u64,
    finalize_delay_ms: u64,
    finalize_status: HashMap<String, (u16, Option<u16>, String)>,
}

#[derive(Clone, Default)]
struct MockBroker {
    state: Arc<Mutex<BrokerState>>,
}

impl MockBroker {
    fn hits(&self, path: &str) -> u64 {
        *self.state.lock().unwrap().hits.get(path).unwrap_or(&0)
    }
    fn body(&self, path: &str, i: usize) -> serde_json::Value {
        self.state.lock().unwrap().bodies[path][i].clone()
    }
    fn header(&self, path: &str, i: usize, name: &str) -> String {
        self.state.lock().unwrap().headers[path][i]
            .get(name)
            .cloned()
            .unwrap_or_default()
    }
    fn reserve_count(&self) -> usize {
        self.state.lock().unwrap().holds_by_request.len()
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
    let mut map = HashMap::new();
    for (k, v) in headers {
        map.insert(k.to_string(), v.to_str().unwrap_or("").to_string());
    }
    st.headers.entry(path.to_string()).or_default().push(map);
}

fn backend_error(
    status: u16,
    code: &str,
    message: &str,
) -> (axum::http::StatusCode, axum::Json<serde_json::Value>) {
    let code_status = axum::http::StatusCode::from_u16(status)
        .unwrap_or(axum::http::StatusCode::INTERNAL_SERVER_ERROR);
    (
        code_status,
        axum::Json(serde_json::json!({
            "success": false,
            "error": {
                "code": code,
                "message": message,
                "retryable": status >= 500 || status == 429,
                "timestamp": "2026-01-01T00:00:00Z",
            }
        })),
    )
}

async fn reserve_route(
    axum::extract::State(state): axum::extract::State<Arc<Mutex<BrokerState>>>,
    headers: axum::http::HeaderMap,
    body: axum::Json<serde_json::Value>,
) -> (axum::http::StatusCode, axum::Json<serde_json::Value>) {
    let mut st = state.lock().unwrap();
    let req = body.0;
    let Some(obj) = req.as_object() else {
        record(&mut st, "reserve", &headers, &req, 422);
        return backend_error(422, "VALIDATION_ERROR", "invalid reservation");
    };
    let request_id = obj
        .get("request_id")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();
    if request_id.trim().is_empty() {
        record(&mut st, "reserve", &headers, &req, 422);
        return backend_error(422, "VALIDATION_ERROR", "request_id required");
    }
    let has_scope = [
        "api_key_id",
        "user_id",
        "organization_id",
        "agent_run_id",
        "run_id",
    ]
    .iter()
    .any(|k| {
        obj.get(*k)
            .and_then(|v| v.as_str())
            .is_some_and(|s| !s.trim().is_empty())
    });
    if !has_scope {
        record(&mut st, "reserve", &headers, &req, 422);
        return backend_error(
            422,
            "VALIDATION_ERROR",
            "accounting reserve requires a scope",
        );
    }
    if let Some(row) = st.holds_by_request.get(&request_id).cloned() {
        record(&mut st, "reserve", &headers, &req, 201);
        let mut row = row;
        row["deduped"] = serde_json::json!(true);
        return (axum::http::StatusCode::CREATED, axum::Json(row));
    }
    st.seq += 1;
    let hold_id = format!("00000000-0000-4000-8000-{:012}", st.seq);
    let amount_micros = obj
        .get("estimated_cost_usd")
        .and_then(|v| v.as_str())
        .and_then(|s| s.parse::<Decimal>().ok())
        .map(|d| gateway::limits::to_micros(Some(&d)))
        .unwrap_or(0);
    let row = serde_json::json!({
        "hold_id": hold_id,
        "status": "held",
        "deduped": false,
        "expires_at": "2030-01-01T00:05:00Z",
        "amount_micros": amount_micros,
        "request_id": request_id,
        "scope_type": "key",
        "scope_id": obj.get("api_key_id").cloned().unwrap_or(serde_json::Value::Null),
    });
    st.holds_by_request.insert(request_id, row.clone());
    record(&mut st, "reserve", &headers, &req, 201);
    (axum::http::StatusCode::CREATED, axum::Json(row))
}

fn terminal_row(body: &serde_json::Value, status: &str) -> serde_json::Value {
    serde_json::json!({
        "id": "00000000-0000-4000-8000-000000000099",
        "ledger_id": "00000000-0000-4000-8000-000000000099",
        "request_id": body.get("request_id").and_then(|v| v.as_str()).unwrap_or("req"),
        "status": status,
        "deduped": false,
        "hold_id": body.get("hold_id").cloned().unwrap_or(serde_json::Value::Null),
        "hold_status": if status == "failed" || status == "cancelled" { "refunded" } else { "settled" },
        "cost_micros": 0,
        "projection_id": "p1",
        "projection_target": body.get("projection").cloned().unwrap_or(serde_json::Value::Null),
        "source": body.get("source").and_then(|v| v.as_str()).unwrap_or("unknown"),
        "error": body.get("error_code").cloned().unwrap_or(serde_json::Value::Null),
    })
}

async fn finalize_route(
    axum::extract::State(state): axum::extract::State<Arc<Mutex<BrokerState>>>,
    headers: axum::http::HeaderMap,
    body: axum::Json<serde_json::Value>,
) -> axum::response::Response {
    use axum::response::IntoResponse;
    let (resp, delay) = {
        let mut st = state.lock().unwrap();
        let req = body.0.clone();
        let request_id = req
            .get("request_id")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();
        if request_id.trim().is_empty() {
            record(&mut st, "finalize", &headers, &req, 422);
            return backend_error(422, "VALIDATION_ERROR", "request_id required").into_response();
        }
        if let Some((status, retry_after, message)) = st.finalize_status.get(&request_id).cloned() {
            record(&mut st, "finalize", &headers, &req, status);
            let mut resp = backend_error(status, "DATABASE_ERROR", &message).into_response();
            if let Some(ra) = retry_after {
                resp.headers_mut()
                    .insert("retry-after", ra.to_string().parse().unwrap());
            }
            return resp;
        }
        let status = req
            .get("status")
            .and_then(|v| v.as_str())
            .unwrap_or("success");
        let normalized = match status {
            "completed" | "ok" => "success",
            "error" => "failed",
            other => other,
        };
        let row = terminal_row(&req, normalized);
        record(&mut st, "finalize", &headers, &req, 200);
        (axum::Json(row).into_response(), st.finalize_delay_ms)
    };
    if delay > 0 {
        tokio::time::sleep(std::time::Duration::from_millis(delay)).await;
    }
    resp
}

async fn refund_route(
    axum::extract::State(state): axum::extract::State<Arc<Mutex<BrokerState>>>,
    headers: axum::http::HeaderMap,
    body: axum::Json<serde_json::Value>,
) -> (axum::http::StatusCode, axum::Json<serde_json::Value>) {
    let mut st = state.lock().unwrap();
    let req = body.0;
    let request_id = req
        .get("request_id")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();
    if request_id.trim().is_empty() {
        record(&mut st, "refund", &headers, &req, 422);
        return backend_error(422, "VALIDATION_ERROR", "request_id required");
    }
    let reason = req
        .get("reason")
        .and_then(|v| v.as_str())
        .unwrap_or("cancel");
    let status = if matches!(reason, "cancel" | "duplicate") {
        "cancelled"
    } else {
        "failed"
    };
    record(&mut st, "refund", &headers, &req, 200);
    (
        axum::http::StatusCode::OK,
        axum::Json(terminal_row(&req, status)),
    )
}

async fn snapshot_route(
    axum::extract::State(state): axum::extract::State<Arc<Mutex<BrokerState>>>,
    headers: axum::http::HeaderMap,
    body: axum::Json<serde_json::Value>,
) -> (axum::http::StatusCode, axum::Json<serde_json::Value>) {
    let mut st = state.lock().unwrap();
    let req = body.0;
    record(&mut st, "snapshot", &headers, &req, 200);
    let scope_id = req
        .get("scope_id")
        .and_then(|v| v.as_str())
        .unwrap_or("00000000-0000-4000-8000-000000000001");
    (
        axum::http::StatusCode::OK,
        axum::Json(serde_json::json!({
            "scope_type": req.get("scope_type").and_then(|v| v.as_str()).unwrap_or("key"),
            "scope_id": scope_id,
            "spent_micros": 2_500_000,
            "spent_usd": "2.50",
            "ledger_micros": 2_000_000,
            "open_holds_micros": 500_000,
            "include_holds": req.get("include_holds").and_then(|v| v.as_bool()).unwrap_or(true),
            "request_count": 1,
        })),
    )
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
            "/internal/v1/accounting/reserve",
            axum::routing::post(reserve_route),
        )
        .route(
            "/internal/v1/accounting/finalize",
            axum::routing::post(finalize_route),
        )
        .route(
            "/internal/v1/accounting/refund",
            axum::routing::post(refund_route),
        )
        .route(
            "/internal/v1/accounting/snapshot",
            axum::routing::post(snapshot_route),
        )
        .with_state(broker.state.clone());
    (serve(app).await, broker)
}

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
        evaluator_timeout_ms: 5_000,
    })
}

const KEY_ID: &str = "11111111-1111-4111-8111-111111111111";
const PROVIDER_ID: &str = "33333333-3333-4333-8333-333333333333";
const MODEL_ID: &str = "44444444-4444-4444-8444-444444444444";

fn reserve_req(request_id: &str) -> AccountingReserveRequest {
    AccountingReserveRequest {
        request_id: request_id.into(),
        source: "public".into(),
        request_fingerprint: Some("fp-1".into()),
        user_id: Some("22222222-2222-4222-8222-222222222222".into()),
        organization_id: None,
        api_key_id: Some(KEY_ID.into()),
        provider_id: Some(PROVIDER_ID.into()),
        model_id: Some(MODEL_ID.into()),
        endpoint: Some("chat_completions".into()),
        estimated_tokens: 10,
        estimated_cost_usd: Some(Decimal::from_str("1.25").unwrap()),
        provider_label: Some("openai".into()),
        model_label: Some("gpt-4o".into()),
        deadline_ms: Some(5_000),
        ..Default::default()
    }
}

fn finalize_req(hold_id: &str, request_id: &str) -> AccountingFinalizeRequest {
    AccountingFinalizeRequest {
        request_id: request_id.into(),
        hold_id: Some(hold_id.into()),
        source: Some("public".into()),
        status: "success".into(),
        request_fingerprint: Some("fp-1".into()),
        api_key_id: Some(KEY_ID.into()),
        provider_id: Some(PROVIDER_ID.into()),
        model_id: Some(MODEL_ID.into()),
        endpoint: Some("chat_completions".into()),
        prompt_tokens: Some(10),
        completion_tokens: Some(5),
        cache_read_tokens: Some(2),
        cache_write_tokens: Some(0),
        reasoning_tokens: Some(0),
        total_tokens: Some(15),
        input_cost_usd: Some(Decimal::from_str("0.000025").unwrap()),
        output_cost_usd: Some(Decimal::from_str("0.00005").unwrap()),
        total_cost_usd: Some(Decimal::from_str("0.000075").unwrap()),
        currency: "USD".into(),
        usage_estimated: false,
        latency_ms: Some(12.5),
        provider_label: Some("openai".into()),
        model_label: Some("gpt-4o".into()),
        projection: Some("api_request_logs".into()),
        deadline_ms: Some(5_000),
        ..Default::default()
    }
}

fn refund_req(hold_id: &str, request_id: &str) -> AccountingRefundRequest {
    AccountingRefundRequest {
        request_id: request_id.into(),
        hold_id: Some(hold_id.into()),
        reason: "fail".into(),
        source: Some("public".into()),
        projection: Some("api_request_logs".into()),
        request_fingerprint: Some("fp-1".into()),
        api_key_id: Some(KEY_ID.into()),
        provider_id: Some(PROVIDER_ID.into()),
        model_id: Some(MODEL_ID.into()),
        endpoint: Some("chat_completions".into()),
        provider_label: Some("openai".into()),
        model_label: Some("gpt-4o".into()),
        latency_ms: Some(5.0),
        error_code: Some("RATE_LIMITED".into()),
        deadline_ms: Some(5_000),
        ..Default::default()
    }
}

#[tokio::test]
async fn reserve_then_finalize_happy_path() {
    let (base, broker) = mock_broker().await;
    let p = ports_at(&base);
    let hold = p.reserve(&reserve_req("req-fin-1")).await.unwrap();
    assert_eq!(hold.status, "held");
    assert!(hold.hold_id.as_deref().unwrap().starts_with("00000000-"));
    assert_eq!(hold.amount_micros, 1_250_000);
    let hold_id = hold.hold_id.unwrap();
    let finalized = p
        .finalize(&finalize_req(&hold_id, "req-fin-1"))
        .await
        .unwrap();
    assert_eq!(finalized.status, "success");
    assert_eq!(finalized.hold_status.as_deref(), Some("settled"));
    assert_eq!(finalized.request_id, "req-fin-1");

    assert_eq!(
        broker.body("reserve", 0)["request_id"],
        serde_json::json!("req-fin-1")
    );
    assert_eq!(
        broker.body("reserve", 0)["estimated_cost_usd"],
        serde_json::json!("1.25")
    );
    assert_eq!(
        broker.body("reserve", 0)["estimated_tokens"],
        serde_json::json!(10)
    );
    assert!(broker.body("reserve", 0).get("scope_type").is_none());
    assert_eq!(broker.body("finalize", 0)["request_id"], "req-fin-1");
    assert_eq!(broker.body("finalize", 0)["hold_id"], hold_id.as_str());
    assert_eq!(broker.body("finalize", 0)["status"], "success");
    assert_eq!(broker.body("finalize", 0)["total_cost_usd"], "0.000075");
    assert_eq!(broker.body("finalize", 0)["total_tokens"], 15);
    assert_eq!(broker.header("reserve", 0, "x-request-id"), "req-fin-1");
    assert_eq!(broker.header("finalize", 0, "x-request-id"), "req-fin-1");
    assert_eq!(broker.header("reserve", 0, "x-service-name"), "gateway");
    assert_eq!(broker.header("reserve", 0, "x-service-version"), "0.1.0");
    assert!(!broker.header("reserve", 0, "x-deadline-ms").is_empty());
    assert!(broker
        .header("reserve", 0, "authorization")
        .starts_with("Bearer "));
}

#[tokio::test]
async fn reserve_then_refund_happy_path() {
    let (base, broker) = mock_broker().await;
    let p = ports_at(&base);
    let hold = p.reserve(&reserve_req("req-ref-1")).await.unwrap();
    let hold_id = hold.hold_id.unwrap();
    let refunded = p.refund(&refund_req(&hold_id, "req-ref-1")).await.unwrap();
    assert_eq!(refunded.status, "failed");
    assert_eq!(refunded.hold_status.as_deref(), Some("refunded"));
    assert_eq!(broker.body("refund", 0)["reason"], "fail");
    assert_eq!(broker.body("refund", 0)["error_code"], "RATE_LIMITED");
    assert_eq!(broker.body("refund", 0)["projection"], "api_request_logs");
    assert_eq!(broker.header("refund", 0, "x-request-id"), "req-ref-1");
}

#[tokio::test]
async fn snapshot_posts_scope_and_parses_authoritative_spend() {
    let (base, broker) = mock_broker().await;
    let p = ports_at(&base);
    let snap = p
        .snapshot(&AccountingSnapshotRequest {
            scope_type: "key".into(),
            scope_id: KEY_ID.into(),
            since: None,
            until: None,
            include_holds: true,
            request_id: "req-snap-1".into(),
            deadline_ms: Some(1234),
        })
        .await
        .unwrap();
    assert_eq!(snap.spent_usd, "2.50");
    assert_eq!(snap.spent_micros, 2_500_000);
    assert_eq!(snap.ledger_micros, 2_000_000);
    assert_eq!(snap.open_holds_micros, 500_000);
    assert_eq!(broker.body("snapshot", 0)["scope_type"], "key");
    assert_eq!(broker.body("snapshot", 0)["scope_id"], KEY_ID);
    assert_eq!(broker.body("snapshot", 0)["include_holds"], true);
    assert_eq!(broker.header("snapshot", 0, "x-request-id"), "req-snap-1");
    assert_eq!(broker.header("snapshot", 0, "x-deadline-ms"), "1234");
}

#[tokio::test]
async fn duplicate_reserve_is_idempotent_and_terminal_replay_is_stable() {
    let (base, broker) = mock_broker().await;
    let p = ports_at(&base);
    let req = reserve_req("req-dup-1");
    let first = p.reserve(&req).await.unwrap();
    let second = p.reserve(&req).await.unwrap();
    assert_eq!(second.hold_id, first.hold_id);
    assert_eq!(second.status, "held");
    assert_eq!(broker.hits("reserve"), 2);
    assert_eq!(broker.reserve_count(), 1);
    let hold_id = first.hold_id.unwrap();
    // Same request_id + payload replays without a second server row.
    let a = p
        .finalize(&finalize_req(&hold_id, "req-dup-1"))
        .await
        .unwrap();
    let b = p
        .finalize(&finalize_req(&hold_id, "req-dup-1"))
        .await
        .unwrap();
    assert_eq!(a.request_id, b.request_id);
    assert_eq!(broker.hits("finalize"), 2);
}

#[tokio::test]
async fn backend_denials_map_honestly() {
    use axum::http::StatusCode;
    // 403 budget denial with Retry-After.
    let app = axum::Router::new().route(
        "/internal/v1/accounting/reserve",
        axum::routing::post(|| async {
            let mut resp = backend_error(403, "FORBIDDEN", "daily_spend").into_response();
            resp.headers_mut()
                .insert("retry-after", "42".parse().unwrap());
            resp
        }),
    );
    let base = serve(app).await;
    let err = ports_at(&base)
        .reserve(&reserve_req("r-403"))
        .await
        .unwrap_err();
    assert_eq!(err.status, 403);
    assert_eq!(err.code, ErrorCode::Forbidden);
    assert_eq!(err.message, "daily_spend");
    assert_eq!(err.retry_after, Some(42));

    // 429 pool denial has no forced Retry-After.
    let app = axum::Router::new().route(
        "/internal/v1/accounting/reserve",
        axum::routing::post(|| async {
            backend_error(429, "RATE_LIMITED", "pool_limit_exceeded:key")
        }),
    );
    let base = serve(app).await;
    let err = ports_at(&base)
        .reserve(&reserve_req("r-429"))
        .await
        .unwrap_err();
    assert_eq!(err.status, 429);
    assert_eq!(err.code, ErrorCode::RateLimited);
    assert_eq!(err.retry_after, None);

    // 409 conflict.
    let app = axum::Router::new().route(
        "/internal/v1/accounting/reserve",
        axum::routing::post(|| async {
            backend_error(
                409,
                "CONFLICT",
                "request_id already exists with a different payload",
            )
        }),
    );
    let base = serve(app).await;
    let err = ports_at(&base)
        .reserve(&reserve_req("r-409"))
        .await
        .unwrap_err();
    assert_eq!(err.status, 409);
    assert_eq!(err.code, ErrorCode::Conflict);

    // 422 validation.
    let app = axum::Router::new().route(
        "/internal/v1/accounting/finalize",
        axum::routing::post(|| async { backend_error(422, "VALIDATION_ERROR", "invalid hold_id") }),
    );
    let base = serve(app).await;
    let err = ports_at(&base)
        .finalize(&finalize_req(
            "00000000-0000-4000-8000-000000000001",
            "r-422",
        ))
        .await
        .unwrap_err();
    assert_eq!(err.status, 422);
    assert_eq!(err.code, ErrorCode::ValidationError);

    // 404 hold not found.
    let app = axum::Router::new().route(
        "/internal/v1/accounting/finalize",
        axum::routing::post(|| async { backend_error(404, "NOT_FOUND", "hold not found") }),
    );
    let base = serve(app).await;
    let err = ports_at(&base)
        .finalize(&finalize_req(
            "00000000-0000-4000-8000-000000000099",
            "r-404",
        ))
        .await
        .unwrap_err();
    assert_eq!(err.status, 404);
    assert_eq!(err.code, ErrorCode::NotFound);

    // 503 DB error fail-closed.
    let app = axum::Router::new().route(
        "/internal/v1/accounting/finalize",
        axum::routing::post(|| async {
            backend_error(503, "DATABASE_ERROR", "accounting finalize unavailable")
        }),
    );
    let base = serve(app).await;
    let err = ports_at(&base)
        .finalize(&finalize_req(
            "00000000-0000-4000-8000-000000000001",
            "r-503",
        ))
        .await
        .unwrap_err();
    assert_eq!(err.status, 503);
    assert_eq!(err.code, ErrorCode::DatabaseError);
    let _ = StatusCode::OK;
}

#[tokio::test]
async fn local_validation_zero_network_and_malformed_503() {
    let (base, broker) = mock_broker().await;
    let p = ports_at(&base);
    let mut bad = reserve_req("r-noscope");
    bad.api_key_id = None;
    bad.user_id = None;
    bad.organization_id = None;
    let err = p.reserve(&bad).await.unwrap_err();
    assert_eq!(err.status, 422);
    let mut bad = reserve_req("r-ttl");
    bad.ttl_seconds = Some(0);
    assert_eq!(p.reserve(&bad).await.unwrap_err().status, 422);
    let mut bad = reserve_req("r-neg");
    bad.estimated_cost_usd = Some(Decimal::from(-1));
    assert_eq!(p.reserve(&bad).await.unwrap_err().status, 422);
    assert_eq!(broker.hits("reserve"), 0);
    let err = p.reserve(&reserve_req("")).await.unwrap_err();
    assert_eq!(err.status, 503);
    let err = p
        .finalize(&finalize_req("00000000-0000-4000-8000-000000000001", ""))
        .await
        .unwrap_err();
    assert_eq!(err.status, 503);
    let err = p
        .refund(&refund_req("00000000-0000-4000-8000-000000000001", ""))
        .await
        .unwrap_err();
    assert_eq!(err.status, 503);
    assert_eq!(broker.hits("finalize"), 0);
    assert_eq!(broker.hits("refund"), 0);

    // Malformed 200 bodies fail closed 503.
    let app = axum::Router::new().route(
        "/internal/v1/accounting/finalize",
        axum::routing::post(|| async { (axum::http::StatusCode::OK, "not json") }),
    );
    let base = serve(app).await;
    let err = ports_at(&base)
        .finalize(&finalize_req(
            "00000000-0000-4000-8000-000000000001",
            "r-garbled",
        ))
        .await
        .unwrap_err();
    assert_eq!(err.status, 503);
    assert_eq!(err.code, ErrorCode::DatabaseError);
    // Missing required fields in reserve/finalize/snapshot responses -> 503.
    let app = axum::Router::new().route(
        "/internal/v1/accounting/reserve",
        axum::routing::post(|| async {
            (
                axum::http::StatusCode::OK,
                axum::Json(serde_json::json!({})),
            )
        }),
    );
    let base = serve(app).await;
    assert_eq!(
        ports_at(&base)
            .reserve(&reserve_req("r-empty"))
            .await
            .unwrap_err()
            .status,
        503
    );
    let app = axum::Router::new().route(
        "/internal/v1/accounting/snapshot",
        axum::routing::post(|| async {
            (
                axum::http::StatusCode::OK,
                axum::Json(serde_json::json!({})),
            )
        }),
    );
    let base = serve(app).await;
    let err = ports_at(&base)
        .snapshot(&AccountingSnapshotRequest {
            scope_type: "key".into(),
            scope_id: KEY_ID.into(),
            request_id: "r-snap-empty".into(),
            ..Default::default()
        })
        .await
        .unwrap_err();
    assert_eq!(err.status, 503);
}

#[tokio::test]
async fn broker_outage_timeout_and_single_attempt() {
    let (base, broker) = mock_broker().await;
    let live = ports_at(&base);
    let (dead_base, dead_hits) = mock_blackhole().await;
    let dead = ports_at(&dead_base);
    let err = dead.reserve(&reserve_req("r-dead-1")).await.unwrap_err();
    assert_eq!(err.status, 503);
    assert_eq!(err.code, ErrorCode::DatabaseError);
    assert_eq!(*dead_hits.lock().unwrap(), 1);
    let err = dead
        .finalize(&finalize_req(
            "00000000-0000-4000-8000-000000000001",
            "r-dead-2",
        ))
        .await
        .unwrap_err();
    assert_eq!(err.status, 503);
    assert_eq!(*dead_hits.lock().unwrap(), 2);
    let err = dead
        .refund(&refund_req(
            "00000000-0000-4000-8000-000000000001",
            "r-dead-3",
        ))
        .await
        .unwrap_err();
    assert_eq!(err.status, 503);
    assert_eq!(*dead_hits.lock().unwrap(), 3);

    // Timeout ambiguity: server commits then delays bytes; deadline fires 503
    // with one attempt, replay resolves idempotently.
    broker.state.lock().unwrap().finalize_delay_ms = 1_000;
    let hold = live.reserve(&reserve_req("r-slow-1")).await.unwrap();
    let hold_id = hold.hold_id.unwrap();
    let mut slow = finalize_req(&hold_id, "r-slow-1");
    slow.deadline_ms = Some(250);
    let err = live.finalize(&slow).await.unwrap_err();
    assert_eq!(err.status, 503);
    assert_eq!(err.code, ErrorCode::DatabaseError);
    assert_eq!(broker.hits("finalize"), 1);
    broker.state.lock().unwrap().finalize_delay_ms = 0;
    let adopted = live
        .finalize(&finalize_req(&hold_id, "r-slow-1"))
        .await
        .unwrap();
    assert_eq!(adopted.status, "success");
    assert_eq!(broker.hits("finalize"), 2);
}

#[tokio::test]
async fn concurrent_reserves_same_request_id_share_one_hold() {
    let (base, broker) = mock_broker().await;
    let p = ports_at(&base);
    let req = reserve_req("req-conc-1");
    let handles: Vec<_> = (0..8)
        .map(|_| {
            let p = p.clone();
            let r = req.clone();
            tokio::spawn(async move { p.reserve(&r).await })
        })
        .collect();
    let mut ids = Vec::new();
    for h in handles {
        ids.push(h.await.unwrap().unwrap().hold_id.unwrap());
    }
    assert!(ids.iter().all(|id| *id == ids[0]));
    assert_eq!(broker.reserve_count(), 1);
    assert_eq!(broker.hits("reserve"), 8);
}
