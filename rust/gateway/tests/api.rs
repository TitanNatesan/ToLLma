//! End-to-end ingress tests over the Axum app with stubbed ports:
//! health, auth, policy order, reservation, idempotency, SSE shape,
//! Retry-After preservation, guardrail blocks.

use axum::{
    body::Body,
    http::{header, Request, StatusCode},
};
use gateway::{
    config::Settings,
    costing::PriceSet,
    guardrails::{GuardrailVerdict, PolicyView, RemoteEvalOutcome},
    providers::{KeyContext, KeyPolicy, TestPorts},
    routes::{guardrail_post_local, ip_allowed, AppState},
    store::MemoryCache,
    upstream::{ProviderStreamChunk, StubUpstream},
};
use std::str::FromStr;
use tower::ServiceExt;

fn test_settings() -> Settings {
    Settings {
        project_name: "t".into(),
        environment: "test".into(),
        bind_addr: "127.0.0.1:0".into(),
        service_identity: "gateway/0.1.0".into(),
        valkey_url: "redis://localhost:6379/0".into(),
        cache_enabled: false,
        invoke_base_url: "http://invoke".into(),
        broker_base_url: "http://broker".into(),
        catalog_base_url: "http://catalog".into(),
        default_deadline_ms: 120_000,
        internal_timeout_ms: 50_000,
        evaluator_timeout_ms: 5000,
        internal_service_token: "test-internal".into(),
        cors_allowed_origins: vec!["http://localhost:3000".into()],
        log_level: "INFO".into(),
    }
}

fn key_ctx() -> KeyContext {
    KeyContext {
        key_id: "k1".into(),
        user_id: "u1".into(),
        org_id: None,
        name: "t".into(),
        key_prefix: "sk-t".into(),
        enabled: true,
        expires_at: None,
        policy: KeyPolicy {
            rpm: Some(100),
            max_budget_usd: Some(rust_decimal::Decimal::from_str("100").unwrap()),
            ..Default::default()
        },
        model_permissions: vec![],
        allow_rules: vec![],
        deny_rules: vec![],
        owner_is_active: true,
        owner_is_deleted: false,
        owner_pending_deletion: false,
        org_max_spend_usd: None,
    }
}

fn chunks() -> Vec<ProviderStreamChunk> {
    vec![
        ProviderStreamChunk {
            delta: "Hello".into(),
            ..Default::default()
        },
        ProviderStreamChunk {
            delta: " world".into(),
            prompt_tokens: Some(10),
            completion_tokens: Some(5),
            total_tokens: Some(15),
            finish_reason: Some("stop".into()),
            ..Default::default()
        },
    ]
}

fn app_with(invoke: StubUpstream, mutate: impl Fn(&mut TestPorts)) -> axum::Router {
    app_probe(invoke, mutate).0
}

/// `app_with` plus a clone of the ports, so tests can inspect what the
/// pipeline recorded (shared Arcs survive the move into `AppState`).
fn app_probe(invoke: StubUpstream, mutate: impl Fn(&mut TestPorts)) -> (axum::Router, TestPorts) {
    let mut ports = TestPorts {
        invoke,
        ..Default::default()
    };
    ports.base.ctx = Some(key_ctx());
    // Priced so money is non-null in assertions. BUG-1: a resolved provider
    // UUID + canned broker ref, or enforce fails closed 503 before upstream I/O.
    ports.base.entry = Some(gateway::providers::ModelEntry {
        model_id: "default/m".into(),
        name: "m".into(),
        provider_id: Some("44444444-4444-4444-8444-444444444444".into()),
        input_price: Some(rust_decimal::Decimal::from_str("2.5").unwrap()),
        output_price: Some(rust_decimal::Decimal::from_str("10").unwrap()),
        priced: true,
        pricing_pin: Some("registered-model".into()),
        ..Default::default()
    });
    ports.base.credential_ref = Some(gateway::upstream::CredentialRef {
        reference: "vault:s3-cred:test".into(),
        expires_at: Some("2026-11-27T00:00:00+00:00".into()),
    });
    mutate(&mut ports);
    let probe = ports.clone();
    let state = std::sync::Arc::new(AppState {
        cache: MemoryCache::new(),
        deps: ports,
        breakers: gateway::breaker::Breakers::new(),
        config: std::sync::Arc::new(test_settings()),
    });
    (gateway::routes::app(state), probe)
}

fn chat_body(model: &str, stream: bool) -> serde_json::Value {
    serde_json::json!({
        "model": model,
        "messages": [{"role": "user", "content": "hi"}],
        "stream": stream,
    })
}

async fn post_json(
    app: axum::Router,
    path: &str,
    body: serde_json::Value,
    headers: &[(&str, &str)],
) -> (StatusCode, axum::http::HeaderMap, Vec<u8>) {
    let mut req = Request::builder()
        .method("POST")
        .uri(path)
        .header(header::CONTENT_TYPE, "application/json");
    for (k, v) in headers {
        req = req.header(*k, *v);
    }
    let req = req
        .body(Body::from(serde_json::to_vec(&body).unwrap()))
        .unwrap();
    let resp = app.oneshot(req).await.unwrap();
    let status = resp.status();
    let h = resp.headers().clone();
    let bytes = axum::body::to_bytes(resp.into_body(), 1024 * 1024)
        .await
        .unwrap()
        .to_vec();
    (status, h, bytes)
}

async fn get(app: axum::Router, uri: &str) -> (StatusCode, Vec<u8>) {
    let req = Request::builder().uri(uri).body(Body::empty()).unwrap();
    let resp = app.oneshot(req).await.unwrap();
    let status = resp.status();
    let bytes = axum::body::to_bytes(resp.into_body(), 65536)
        .await
        .unwrap()
        .to_vec();
    (status, bytes)
}

async fn get_headers(
    app: axum::Router,
    uri: &str,
    headers: &[(&str, &str)],
) -> (StatusCode, axum::http::HeaderMap, Vec<u8>) {
    let mut req = Request::builder().uri(uri);
    for (k, v) in headers {
        req = req.header(*k, *v);
    }
    let req = req.body(Body::empty()).unwrap();
    let resp = app.oneshot(req).await.unwrap();
    let status = resp.status();
    let h = resp.headers().clone();
    let bytes = axum::body::to_bytes(resp.into_body(), 65536)
        .await
        .unwrap()
        .to_vec();
    (status, h, bytes)
}

async fn get_with(app: axum::Router, uri: &str, headers: &[(&str, &str)]) -> (StatusCode, Vec<u8>) {
    let mut req = Request::builder().uri(uri);
    for (k, v) in headers {
        req = req.header(*k, *v);
    }
    let req = req.body(Body::empty()).unwrap();
    let resp = app.oneshot(req).await.unwrap();
    let status = resp.status();
    let bytes = axum::body::to_bytes(resp.into_body(), 65536)
        .await
        .unwrap()
        .to_vec();
    (status, bytes)
}

/// One owner-visible catalog row for the listing port.
fn catalog_model(
    provider_id: &str,
    provider_name: &str,
    model_row_id: &str,
    model_id: &str,
    name: &str,
    created_at: Option<i64>,
) -> gateway::providers::CatalogModel {
    gateway::providers::CatalogModel {
        provider_id: provider_id.into(),
        provider_name: provider_name.into(),
        model_row_id: model_row_id.into(),
        model_id: model_id.into(),
        name: name.into(),
        created_at,
    }
}

#[tokio::test]
async fn video_generations_path_is_parity_and_still_not_implemented() {
    // Python serves `/v1/videos/generations`
    // (`api/public_gateway/router.py:329`): the path must match even while
    // media stays on the Python edge (422 not implemented).
    let app = app_with(StubUpstream::default(), |_| {});
    let (s, _, _) = post_json(
        app.clone(),
        "/v1/videos/generations",
        serde_json::json!({}),
        &[],
    )
    .await;
    assert_eq!(s, StatusCode::UNPROCESSABLE_ENTITY);
    // The old non-parity path is gone, not aliased.
    let (s, _, _) = post_json(app, "/v1/videos", serde_json::json!({}), &[]).await;
    assert_eq!(s, StatusCode::NOT_FOUND);
}

#[tokio::test]
async fn health_endpoints() {
    // Liveness never gates: 200 even with every dependency URL unreachable.
    let app = app_with(StubUpstream::default(), |_| {});
    let (s, _) = get(app.clone(), "/health/live").await;
    assert_eq!(s, StatusCode::OK);
    let (s, b) = get(app.clone(), "/health").await;
    assert_eq!(s, StatusCode::OK);
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    assert_eq!(v["status"], "ok");
    // Cache endpoint: Valkey ping reported; degraded is still 200, never 500.
    let (s, b) = get(app.clone(), "/health/cache").await;
    assert_eq!(s, StatusCode::OK);
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    assert_eq!(v["status"], "healthy"); // MemoryCache ping = true
                                        // Readiness gates: unreachable downstreams → 503, never a 200 hiding it.
    let (s, b) = get(app, "/health/ready").await;
    assert_eq!(s, StatusCode::SERVICE_UNAVAILABLE);
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    assert_eq!(v["status"], "degraded");
    // Canonical role-noun keys only.
    for k in ["invoke", "broker", "catalog"] {
        assert!(v.get(k).is_some(), "health ready missing key: {k}");
    }
}

fn dep_app<C: gateway::store::Cache>(cache: C, base: &str, cache_enabled: bool) -> axum::Router {
    use gateway::routes::AppState;
    use std::sync::Arc;
    let mut settings = test_settings();
    settings.cache_enabled = cache_enabled;
    settings.invoke_base_url = base.into();
    settings.broker_base_url = base.into();
    settings.catalog_base_url = base.into();
    let mut ports = TestPorts {
        invoke: StubUpstream::default(),
        ..Default::default()
    };
    ports.base.ctx = Some(key_ctx());
    gateway::routes::app(Arc::new(AppState {
        cache,
        deps: ports,
        breakers: gateway::breaker::Breakers::new(),
        config: Arc::new(settings),
    }))
}

#[tokio::test]
async fn readiness_gates_on_valkey_and_downstreams() {
    // One reachable server stands in for every HTTP dependency.
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    tokio::spawn(async move {
        axum::serve(listener, axum::Router::new().fallback(|| async { "ok" })).await
    });
    let base = format!("http://{addr}");
    // Up: Valkey reachable + every downstream reachable.
    let (s, b) = get(dep_app(MemoryCache::new(), &base, true), "/health/ready").await;
    assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));
    // F1: a deliberately DISABLED cache is not a required dependency
    // (fail-open deployment) → ready 200 even though ping is false...
    let valkey = gateway::store::ValkeyCache::new("redis://127.0.0.1:1/0", false).unwrap();
    let app = dep_app(valkey, &base, false);
    let (s, b) = get(app.clone(), "/health/ready").await;
    assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));
    // ...while /health/cache still reports it degraded (200, never 500).
    let (s, b) = get(app, "/health/cache").await;
    assert_eq!(s, StatusCode::OK);
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    assert_eq!(v["status"], "degraded");
    // Cache REQUIRED but unreachable → 503 even with downstreams up.
    let valkey = gateway::store::ValkeyCache::new("redis://127.0.0.1:1/0", false).unwrap();
    let (s, _) = get(dep_app(valkey, &base, true), "/health/ready").await;
    assert_eq!(s, StatusCode::SERVICE_UNAVAILABLE);
    // Downstream down → 503 even with Valkey up.
    let (s, _) = get(
        dep_app(MemoryCache::new(), "http://127.0.0.1:1", true),
        "/health/ready",
    )
    .await;
    assert_eq!(s, StatusCode::SERVICE_UNAVAILABLE);
}

#[tokio::test]
async fn chat_non_stream_full_pipeline() {
    let app = app_with(StubUpstream::with_chunks(chunks()), |_| {});
    let (s, h, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));
    assert_eq!(h.get("x-request-id").unwrap().len(), 32); // generated + propagated
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    assert_eq!(v["object"], "chat.completion");
    assert_eq!(v["choices"][0]["message"]["content"], "Hello world");
    assert_eq!(v["usage"]["total_tokens"], 15);
}

#[tokio::test]
async fn chat_stream_sse_shape() {
    let app = app_with(StubUpstream::with_chunks(chunks()), |_| {});
    let (s, h, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", true),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::OK);
    assert!(h
        .get("content-type")
        .unwrap()
        .to_str()
        .unwrap()
        .contains("text/event-stream"));
    let text = String::from_utf8(b).unwrap();
    assert!(text.contains("\"delta\":{\"content\":\"Hello\"}"));
    assert!(text.contains("\"total_tokens\":15"));
    assert!(text.ends_with("data: [DONE]\n\n"));
    // Text-only completed stream emits a terminal finish chunk before usage
    // and [DONE] (OpenWebUI/OpenAI clients rely on non-null finish_reason).
    let finish = text
        .find("\"finish_reason\":\"stop\"")
        .expect("terminal finish_reason frame");
    let usage = text.find("\"usage\"").expect("usage chunk");
    let done = text.rfind("data: [DONE]").expect("[DONE]");
    assert!(
        finish < usage && usage < done,
        "order finish < usage < [DONE]"
    );
}

#[tokio::test]
async fn stream_without_provider_finish_reason_defaults_to_stop() {
    let invoke = StubUpstream::with_chunks(vec![ProviderStreamChunk {
        delta: "Hello".into(),
        prompt_tokens: Some(10),
        completion_tokens: Some(5),
        total_tokens: Some(15),
        finish_reason: None,
        ..Default::default()
    }]);
    let app = app_with(invoke, |_| {});
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", true),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::OK);
    let text = String::from_utf8(b).unwrap();
    assert_eq!(text.matches("\"finish_reason\":\"stop\"").count(), 1);
    let finish = text.find("\"finish_reason\":\"stop\"").unwrap();
    let usage = text.find("\"usage\"").unwrap();
    assert!(finish < usage, "{text}");
}

#[tokio::test]
async fn auth_and_policy_order() {
    // No bearer → 401.
    let app = app_with(StubUpstream::with_chunks(chunks()), |_| {});
    let (s, h, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[],
    )
    .await;
    assert_eq!(s, StatusCode::UNAUTHORIZED);
    // Wire-order parity with Python `to_payload`: `success` precedes `error`.
    let text = String::from_utf8(b).unwrap();
    assert!(text.contains(r#"{"success":false,"error":{"#), "{text}");
    assert!(h
        .get("content-type")
        .unwrap()
        .to_str()
        .unwrap()
        .contains("application/json"));
    // Disabled key → 403 with the exact public-edge message (B2).
    let app = app_with(StubUpstream::with_chunks(chunks()), |p| {
        p.base.ctx.as_mut().unwrap().enabled = false;
    });
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::FORBIDDEN);
    assert!(String::from_utf8_lossy(&b).contains("API key is disabled"));
    // Expired key → 403 with the exact public-edge message (B2).
    let app = app_with(StubUpstream::with_chunks(chunks()), |p| {
        p.base.ctx.as_mut().unwrap().policy.expires_at = Some("2000-01-01T00:00:00Z".into());
    });
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::FORBIDDEN);
    assert!(String::from_utf8_lossy(&b).contains("API key is expired"));
    // Disallowed model → 403.
    let app = app_with(StubUpstream::with_chunks(chunks()), |p| {
        p.base.ctx.as_mut().unwrap().model_permissions =
            vec![gateway::providers::ModelPermission {
                provider_id: Some("other".into()),
                model_id: None,
                enabled: true,
                ..Default::default()
            }];
    });
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::FORBIDDEN);
    assert!(String::from_utf8_lossy(&b).contains("model_not_allowed"));
    // IP rule blocks → 403.
    let app = app_with(StubUpstream::with_chunks(chunks()), |p| {
        p.base.ctx.as_mut().unwrap().allow_rules = vec!["10.0.0.0/8".into()];
    });
    let (s, _, _) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[
            ("authorization", "Bearer tok"),
            ("x-forwarded-for", "11.0.0.1"),
        ],
    )
    .await;
    assert_eq!(s, StatusCode::FORBIDDEN);
}

#[tokio::test]
async fn spoofed_forwarding_headers_from_private_or_loopback_peer_are_ignored() {
    use axum::extract::ConnectInfo;
    use std::net::SocketAddr;
    // Key allows only 10/8; spoofed XFF/X-Real-IP claims 10.1.2.3 from a
    // private bridge / loopback socket peer. No implicit private trust exists,
    // so the socket peer is used and IP policy denies (403).
    for peer in ["172.17.0.2", "127.0.0.1", "192.168.1.5"] {
        let app = app_with(StubUpstream::with_chunks(chunks()), |p| {
            p.base.ctx.as_mut().unwrap().allow_rules = vec!["10.0.0.0/8".into()];
        });
        let req = Request::builder()
            .method("POST")
            .uri("/v1/chat/completions")
            .header(header::CONTENT_TYPE, "application/json")
            .header("authorization", "Bearer tok")
            .header("x-forwarded-for", "10.1.2.3")
            .header("x-real-ip", "10.1.2.3")
            .body(Body::from(
                serde_json::to_vec(&chat_body("default/m", false)).unwrap(),
            ))
            .unwrap();
        let mut req = req;
        let addr: SocketAddr = format!("{peer}:40000").parse().unwrap();
        req.extensions_mut().insert(ConnectInfo(addr));
        let resp = app.oneshot(req).await.unwrap();
        assert_eq!(
            resp.status(),
            StatusCode::FORBIDDEN,
            "spoofed XFF from {peer} must not bypass IP allow-list"
        );
        let b = axum::body::to_bytes(resp.into_body(), 65536).await.unwrap();
        let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
        assert_eq!(v["error"]["code"], "FORBIDDEN");
        assert!(v["error"]["message"].as_str().unwrap().contains("IP rules"));
    }
}

#[tokio::test]
async fn rate_limit_denial_carries_retry_after() {
    let app = app_with(StubUpstream::with_chunks(chunks()), |p| {
        p.base.ctx.as_mut().unwrap().policy.rpm = Some(1);
    });
    let (s, _, _) = post_json(
        app.clone(),
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::OK);
    let (second, h2, b2) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(
        second,
        StatusCode::TOO_MANY_REQUESTS,
        "{}",
        String::from_utf8_lossy(&b2)
    );
    assert!(h2.contains_key(header::RETRY_AFTER)); // never dropped
}

#[tokio::test]
async fn idempotency_replay_is_zero_touch() {
    let invoke = StubUpstream::with_chunks(chunks());
    let calls = invoke.calls.clone();
    let timeouts = invoke.timeouts.clone();
    let app = app_with(invoke, |_| {});
    let headers = [("authorization", "Bearer tok"), ("idempotency-key", "k-1")];
    let (s, _, _b1) = post_json(
        app.clone(),
        "/v1/chat/completions",
        chat_body("default/m", false),
        &headers,
    )
    .await;
    assert_eq!(s, StatusCode::OK);
    let (s, _, b2) = post_json(
        app.clone(),
        "/v1/chat/completions",
        chat_body("default/m", false),
        &headers,
    )
    .await;
    assert_eq!(s, StatusCode::OK);
    // Replay rebuilds the full success shape (`_replay_stored` parity),
    // not the stored envelope — identical content, zero provider I/O.
    let v2: serde_json::Value = serde_json::from_slice(&b2).unwrap();
    assert_eq!(v2["object"], "chat.completion");
    assert_eq!(v2["model"], "default/m");
    assert_eq!(v2["choices"][0]["message"]["content"], "Hello world");
    assert_eq!(v2["choices"][0]["finish_reason"], "stop");
    assert_eq!(v2["usage"]["prompt_tokens"], 10);
    assert_eq!(v2["usage"]["completion_tokens"], 5);
    assert_eq!(v2["usage"]["total_tokens"], 15);
    assert!(v2.get("replayed").is_none());
    assert_eq!(calls.lock().await.len(), 1); // zero provider I/O on replay
    assert_eq!(timeouts.lock().await.len(), 1);
    // Fingerprint mismatch → 422.
    let (s, _, _) = post_json(
        app,
        "/v1/chat/completions",
        serde_json::json!({"model": "other/m", "messages": [{"role": "user", "content": "x"}]}),
        &headers,
    )
    .await;
    assert_eq!(s, StatusCode::UNPROCESSABLE_ENTITY);
}

#[tokio::test]
async fn provider_error_passthrough_preserves_signal() {
    let invoke = StubUpstream {
        error: Some("Rate limit exceeded".into()),
        ..Default::default()
    };
    let app = app_with(invoke, |_| {});
    let (s, h, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::BAD_GATEWAY); // edge mapping, provider code inside
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    assert_eq!(v["error"]["code"], "RATE_LIMITED");
    let _ = h;
}

#[tokio::test]
async fn retryable_invoke_error_is_single_attempt_no_outer_retry() {
    // Provider-runtime owns provider retries; the gateway makes exactly one
    // logical /internal/v1/invoke call per request even on a retryable error
    // (no outer guarded_call retry loop, no fresh credential ref minting).
    let invoke = StubUpstream {
        error: Some("Rate limit exceeded".into()),
        ..Default::default()
    };
    let calls = invoke.calls.clone();
    let (app, _) = app_probe(invoke, |_| {});
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(
        s,
        StatusCode::BAD_GATEWAY,
        "{}",
        String::from_utf8_lossy(&b)
    );
    let recorded = calls.lock().await;
    assert_eq!(
        recorded.len(),
        1,
        "retryable provider error must not retry at the Rust edge"
    );
    assert_eq!(
        recorded[0]
            .credential_ref
            .as_ref()
            .expect("credential ref attached")
            .reference,
        "vault:s3-cred:test"
    );
}

#[tokio::test]
async fn guardrail_block_returns_403_category_only() {
    let app = app_with(StubUpstream::with_chunks(chunks()), |p| {
        p.base.policies = vec![PolicyView {
            name: "pii-block".into(),
            enforcement: "block".into(),
            failure_action: "allow".into(),
            stage: "pre".into(),
            severity: "high".into(),
            delivery_mode: "".into(),
            categories: Some(vec!["pii".into()]),
        }];
    });
    // Pre-policy only scans configured categories; inject PII via message.
    let body = serde_json::json!({
        "model": "default/m",
        "messages": [{"role": "user", "content": "mail me at a@b.com"}],
    });
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        body,
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::FORBIDDEN, "{}", String::from_utf8_lossy(&b));
    assert!(String::from_utf8_lossy(&b).contains("guardrail_blocked: pii-block: pii"));
}

#[test]
fn post_guardrail_never_raises_and_records_block() {
    let policies = vec![PolicyView {
        name: "sec".into(),
        enforcement: "block".into(),
        failure_action: "allow".into(),
        stage: "post".into(),
        severity: "high".into(),
        delivery_mode: "".into(),
        categories: Some(vec!["secret_leakage".into()]),
    }];
    assert_eq!(
        guardrail_post_local(&policies, "leak sk-abc123XYZ45678", None),
        "blocked"
    );
    assert_eq!(
        guardrail_post_local(&policies, "hello world", None),
        "allowed"
    );
    assert_eq!(guardrail_post_local(&[], "anything", None), "allowed");
}

/// Canned enforcement-level response, no narrowed verdicts (the hot path
/// sends no policy_id, so S4 returns only the action).
fn outcome(action: &str) -> RemoteEvalOutcome {
    RemoteEvalOutcome {
        action: action.into(),
        ..Default::default()
    }
}

/// Canonical row ids the catalog returns for the default stub entry.
const ROW_PROVIDER: &str = "44444444-4444-4444-8444-444444444444";
const ROW_MODEL: &str = "55555555-5555-4555-8555-555555555555";
const KEY_ORG: &str = "33333333-3333-4333-8333-333333333333";

fn row_entry() -> gateway::providers::ModelEntry {
    gateway::providers::ModelEntry {
        model_id: "default/m".into(),
        name: "m".into(),
        provider_id: Some(ROW_PROVIDER.into()),
        model_row_id: Some(ROW_MODEL.into()),
        input_price: Some(rust_decimal::Decimal::from_str("2.5").unwrap()),
        output_price: Some(rust_decimal::Decimal::from_str("10").unwrap()),
        priced: true,
        pricing_pin: Some("registered-model".into()),
        ..Default::default()
    }
}

#[tokio::test]
async fn catalog_scope_is_pinned_to_the_keys_own_org() {
    // CALLER RULE: user_id from KeyContext, org_ids = [key.org_id] for org
    // keys and [] for personal keys - never the assignee's other orgs.
    let (app, probe) = app_probe(StubUpstream::with_chunks(chunks()), |p| {
        p.base.ctx.as_mut().unwrap().org_id = Some(KEY_ORG.into());
    });
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));
    let calls = probe.base.entry_calls.lock().await;
    assert!(
        !calls.is_empty(),
        "catalog must be consulted on the request path"
    );
    for (provider_type, identifier, scope) in calls.iter() {
        assert_eq!(identifier, "default/m", "full identifier, never the tail");
        assert_eq!(scope.user_id, "u1");
        assert_eq!(scope.org_ids, vec![KEY_ORG.to_string()]);
        // "default" is not a ProviderType: omitted, never sent as a label.
        assert_eq!(*provider_type, None);
    }
    drop(calls);
    // Personal key: no org pin.
    let (app, probe) = app_probe(StubUpstream::with_chunks(chunks()), |_| {});
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));
    for (_, _, scope) in probe.base.entry_calls.lock().await.iter() {
        assert_eq!(scope.org_ids, Vec::<String>::new());
        assert_eq!(scope.user_id, "u1");
    }
}

#[tokio::test]
async fn model_permissions_key_on_catalog_row_uuids() {
    use gateway::providers::ModelPermission;
    // An enabled permission row addressed by the catalog row UUIDs permits
    // the model and its rpm override applies (keyed by UUID, not label).
    let (app, _) = app_probe(StubUpstream::with_chunks(chunks()), |p| {
        p.base.entry = Some(row_entry());
        p.base.ctx.as_mut().unwrap().model_permissions = vec![ModelPermission {
            provider_id: Some(ROW_PROVIDER.into()),
            model_id: Some(ROW_MODEL.into()),
            enabled: true,
            rpm: Some(1),
            ..Default::default()
        }];
    });
    let (s, _, b) = post_json(
        app.clone(),
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));
    // Second request trips the UUID-keyed model rpm override.
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(
        s,
        StatusCode::TOO_MANY_REQUESTS,
        "{}",
        String::from_utf8_lossy(&b)
    );
    assert!(String::from_utf8_lossy(&b).contains("model_rpm"));
}

#[tokio::test]
async fn disabled_model_permissions_restrict() {
    use gateway::providers::ModelPermission;
    // Non-empty list with no enabled/matching row restricts (Python
    // `_eligible_model_ids`: empty enabled set -> []); an empty list is
    // unrestricted.
    let (app, _) = app_probe(StubUpstream::with_chunks(chunks()), |p| {
        p.base.entry = Some(row_entry());
        p.base.ctx.as_mut().unwrap().model_permissions = vec![ModelPermission {
            enabled: false,
            ..Default::default()
        }];
    });
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::FORBIDDEN);
    assert!(String::from_utf8_lossy(&b).contains("model_not_allowed"));
    let (app, _) = app_probe(StubUpstream::with_chunks(chunks()), |p| {
        p.base.entry = Some(row_entry());
    });
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));
}

#[tokio::test]
async fn cross_org_catalog_row_404_denies() {
    // Scoped resolution: an out-of-scope row is a 404 denial, never a global
    // fallback and never provider I/O.
    let invoke = StubUpstream::with_chunks(chunks());
    let provider_calls = invoke.calls.clone();
    let app = app_with(invoke, |p| {
        p.base.entry_error = Some(gateway::error::AppError::not_found(
            "model not found: default/m",
        ));
    });
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::NOT_FOUND, "{}", String::from_utf8_lossy(&b));
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    assert_eq!(v["error"]["code"], "MODEL_NOT_FOUND");
    assert_eq!(v["error"]["retryable"], false);
    assert!(v["error"]["message"]
        .as_str()
        .unwrap()
        .contains("model not found"));
    assert_eq!(provider_calls.lock().await.len(), 0);
}

#[tokio::test]
async fn unknown_model_maps_to_model_not_found_while_other_404s_stay_not_found() {
    let invoke = StubUpstream::with_chunks(chunks());
    let provider_calls = invoke.calls.clone();
    let app = app_with(invoke, |p| {
        p.base.entry_error = Some(gateway::error::AppError::not_found(
            "model not found: nope/missing",
        ));
    });
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("nope/missing", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::NOT_FOUND);
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    assert_eq!(v["error"]["code"], "MODEL_NOT_FOUND");
    assert_eq!(provider_calls.lock().await.len(), 0);
    // Unmatched-route 404 keeps generic NOT_FOUND (unchanged).
    let (app, _) = app_probe(StubUpstream::default(), |_| {});
    let (s, b) = get_with(app, "/definitely-not-a-route", &[]).await;
    assert_eq!(s, StatusCode::NOT_FOUND);
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    assert_eq!(v["error"]["code"], "NOT_FOUND");
}

fn blocked_outcome() -> RemoteEvalOutcome {
    RemoteEvalOutcome {
        action: "blocked".into(),
        request_id: Some("req-1".into()),
        verdicts: vec![GuardrailVerdict {
            action: "blocked".into(),
            categories: vec!["pii".into()],
            policy_name: "pii-block".into(),
            enforcement: "block".into(),
            stage: "pre".into(),
            ..Default::default()
        }],
    }
}

#[tokio::test]
async fn remote_pre_block_returns_403_category_only_and_skips_provider() {
    let invoke = StubUpstream::with_chunks(chunks());
    let provider_calls = invoke.calls.clone();
    let (app, probe) = app_probe(invoke, |p| {
        p.base.ctx = Some(KeyContext {
            key_id: "11111111-1111-4111-8111-111111111111".into(),
            user_id: "22222222-2222-4222-8222-222222222222".into(),
            org_id: Some("33333333-3333-4333-8333-333333333333".into()),
            ..key_ctx()
        });
        p.base.entry.as_mut().unwrap().model_row_id =
            Some("55555555-5555-4555-8555-555555555555".into());
        p.base.remote_eval.outcome = Some(blocked_outcome());
    });
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::FORBIDDEN, "{}", String::from_utf8_lossy(&b));
    let body = String::from_utf8_lossy(&b);
    assert!(body.contains("guardrail_blocked: pii-block: pii"), "{body}");
    assert!(
        !body.contains("sk-") && !body.contains("a@b.com"),
        "category only, never raw text: {body}"
    );
    assert_eq!(
        provider_calls.lock().await.len(),
        0,
        "a pre-block must deny before provider I/O"
    );
    // Metadata on the wire: GuardrailEvalRequest fields, UUID-typed only.
    let calls = probe.base.remote_eval.calls.lock().await;
    assert_eq!(calls.len(), 1, "one enforcement-level call, not per policy");
    let call = &calls[0];
    assert_eq!(call.stage, "pre");
    assert_eq!(call.source, "external");
    assert_eq!(call.endpoint.as_deref(), Some("chat_completions"));
    assert_eq!(call.text, "hi");
    assert_eq!(
        call.api_key_id.as_deref(),
        Some("11111111-1111-4111-8111-111111111111")
    );
    assert_eq!(
        call.user_id.as_deref(),
        Some("22222222-2222-4222-8222-222222222222")
    );
    assert_eq!(
        call.org_id.as_deref(),
        Some("33333333-3333-4333-8333-333333333333")
    );
    assert_eq!(
        call.provider_id.as_deref(),
        Some("44444444-4444-4444-8444-444444444444")
    );
    // The endpoint's model_id field is uuid.UUID: the canonical catalog row
    // UUID is forwarded, never the display label.
    assert_eq!(
        call.model_id.as_deref(),
        Some("55555555-5555-4555-8555-555555555555")
    );
    assert_eq!(
        call.payload()["model_id"],
        serde_json::json!("55555555-5555-4555-8555-555555555555")
    );
    assert_eq!(call.request_id.as_deref().map(str::len), Some(32));
    assert!(call.deadline_ms.is_some());
    // Pre never sends allow_block (`_http_guardrail` omits it for pre).
    assert!(call.payload().get("allow_block").is_none());
}

#[tokio::test]
async fn remote_pre_warn_allows_and_notice_is_logged() {
    let (app, probe) = app_probe(StubUpstream::with_chunks(chunks()), |p| {
        p.base.remote_eval.outcome = Some(RemoteEvalOutcome {
            action: "warned".into(),
            verdicts: vec![GuardrailVerdict {
                action: "warned".into(),
                categories: vec!["pii".into()],
                policy_name: "pii-warn".into(),
                enforcement: "warn".into(),
                stage: "pre".into(),
                ..Default::default()
            }],
            ..Default::default()
        });
    });
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    assert_eq!(v["choices"][0]["message"]["content"], "Hello world");
    assert_eq!(probe.base.remote_eval.calls.lock().await.len(), 2); // pre + post
}

#[tokio::test]
async fn remote_evaluator_unavailable_fails_open_without_blocking_policy() {
    // `enforcement.py:361-412` bridge rule: no applied blocking policy with
    // failure_action=block ⇒ fail-open; post never raises.
    let (app, _) = app_probe(StubUpstream::with_chunks(chunks()), |p| {
        p.base.remote_eval.error = Some("evaluator down".into());
    });
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    assert_eq!(v["choices"][0]["message"]["content"], "Hello world");
}

#[tokio::test]
async fn remote_post_block_withholds_non_stream_text() {
    let (app, probe) = app_probe(StubUpstream::with_chunks(chunks()), |p| {
        p.base
            .remote_eval
            .by_stage
            .insert("pre".into(), Ok(outcome("allowed")));
        p.base
            .remote_eval
            .by_stage
            .insert("post".into(), Ok(outcome("blocked")));
    });
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    // `_shared.py:882-884`: the non-stream path withholds a blocked verdict.
    assert_eq!(
        v["choices"][0]["message"]["content"],
        "[withheld by guardrail policy]"
    );
    // Usage is untouched by the guardrail.
    assert_eq!(v["usage"]["total_tokens"], 15);
    let calls = probe.base.remote_eval.calls.lock().await;
    let post = calls.iter().find(|c| c.stage == "post").unwrap();
    assert!(post.allow_block, "non-stream post may withhold");
}

#[tokio::test]
async fn remote_post_block_on_stream_keeps_framing() {
    let (app, probe) = app_probe(StubUpstream::with_chunks(chunks()), |p| {
        p.base
            .remote_eval
            .by_stage
            .insert("pre".into(), Ok(outcome("allowed")));
        p.base
            .remote_eval
            .by_stage
            .insert("post".into(), Ok(outcome("blocked")));
    });
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", true),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::OK);
    let text = String::from_utf8(b).unwrap();
    // Byte framing unchanged: deltas, usage, DONE; no error frame for a
    // post-block (delivery already happened, `_shared.py:1525-1536`).
    assert!(text.contains("\"delta\":{\"content\":\"Hello\"}"));
    assert!(text.contains("\"total_tokens\":15"));
    assert!(text.ends_with("data: [DONE]\n\n"));
    assert!(!text.contains("\"error\""));
    let calls = probe.base.remote_eval.calls.lock().await;
    let post = calls.iter().find(|c| c.stage == "post").unwrap();
    assert!(!post.allow_block, "streams are audit-only");
}

#[tokio::test]
async fn resolved_policies_skip_the_remote_evaluator() {
    // No double evaluation: when the catalog resolves policies locally the
    // in-process engine decides and the remote seam is never called.
    let (app, probe) = app_probe(StubUpstream::with_chunks(chunks()), |p| {
        p.base.policies = vec![PolicyView {
            name: "local-warn".into(),
            enforcement: "warn".into(),
            stage: "both".into(),
            ..Default::default()
        }];
    });
    let (s, _, _) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::OK);
    assert!(probe.base.remote_eval.calls.lock().await.is_empty());
}

#[test]
fn ip_helper_matches_python_polarity() {
    assert!(ip_allowed(&[], &[], None));
    assert!(!ip_allowed(&["10.0.0.0/8".into()], &[], None));
    assert!(ip_allowed(
        &["203.0.113.0/24".into()],
        &[],
        Some("203.0.113.7")
    ));
    assert!(!ip_allowed(
        &["203.0.113.0/24".into()],
        &[],
        Some("198.51.100.1")
    ));
}

#[test]
fn unused_price_set_helper_compiles() {
    let _ = PriceSet::default();
}

#[tokio::test]
async fn responses_format_payloads_match_python() {
    // M1: /v1/responses serves the Responses shape (never OpenAI framing).
    let app = app_with(StubUpstream::with_chunks(chunks()), |_| {});
    let body = serde_json::json!({"model": "default/m", "input": "hi"});
    let (s, _, b) = post_json(
        app,
        "/v1/responses",
        body,
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    assert_eq!(v["object"], "response");
    assert_eq!(v["status"], "completed");
    assert!(v["id"].as_str().unwrap().starts_with("resp_"));
    assert_eq!(v["output"][0]["content"][0]["text"], "Hello world");
    assert_eq!(v["output_text"], "Hello world");
    assert_eq!(v["usage"]["total_tokens"], 15);

    // Streaming: response.created / output_text.delta / response.completed.
    let app = app_with(StubUpstream::with_chunks(chunks()), |_| {});
    let body = serde_json::json!({"model": "default/m", "input": "hi", "stream": true});
    let (s, _, b) = post_json(
        app,
        "/v1/responses",
        body,
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::OK);
    let text = String::from_utf8(b).unwrap();
    assert!(text.contains("event: response.created\n"));
    assert!(text.contains("event: response.output_text.delta\n"));
    assert!(text.contains("event: response.completed\n"));
    assert!(
        !text.contains("[DONE]"),
        "responses streams never emit [DONE]"
    );
}

#[tokio::test]
async fn anthropic_format_payloads_match_python() {
    // M1: /v1/messages serves the Anthropic shape (never OpenAI framing).
    let app = app_with(StubUpstream::with_chunks(chunks()), |_| {});
    let body = serde_json::json!({
        "model": "default/m", "max_tokens": 64,
        "messages": [{"role": "user", "content": "hi"}],
    });
    let (s, _, b) = post_json(
        app,
        "/v1/messages",
        body,
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    assert_eq!(v["type"], "message");
    assert!(v["id"].as_str().unwrap().starts_with("msg_"));
    assert_eq!(v["stop_reason"], "end_turn");
    assert_eq!(v["content"][0]["text"], "Hello world");
    assert_eq!(v["usage"]["input_tokens"], 10);

    // Streaming: message_start / content_block_delta / message_stop.
    let app = app_with(StubUpstream::with_chunks(chunks()), |_| {});
    let body = serde_json::json!({
        "model": "default/m", "max_tokens": 64, "stream": true,
        "messages": [{"role": "user", "content": "hi"}],
    });
    let (s, _, b) = post_json(
        app,
        "/v1/messages",
        body,
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::OK);
    let text = String::from_utf8(b).unwrap();
    assert!(text.contains("event: message_start\n"));
    assert!(text.contains("event: content_block_delta\n"));
    assert!(text.contains("event: message_stop\n"));
    assert!(
        !text.contains("[DONE]"),
        "anthropic streams never emit [DONE]"
    );
}

#[tokio::test]
async fn translator_rejects_bad_bodies_with_422() {
    let app = app_with(StubUpstream::with_chunks(chunks()), |_| {});
    // Missing model.
    let (s, _, _) = post_json(
        app.clone(),
        "/v1/chat/completions",
        serde_json::json!({"messages": []}),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::UNPROCESSABLE_ENTITY);
    // Empty messages.
    let (s, _, _) = post_json(
        app.clone(),
        "/v1/chat/completions",
        serde_json::json!({"model": "default/m", "messages": []}),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::UNPROCESSABLE_ENTITY);
    // Anthropic without max_tokens.
    let (s, _, b) = post_json(
        app,
        "/v1/messages",
        serde_json::json!({"model": "default/m", "messages": [{"role": "user", "content": "hi"}]}),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(
        s,
        StatusCode::UNPROCESSABLE_ENTITY,
        "{}",
        String::from_utf8_lossy(&b)
    );
}

#[tokio::test]
async fn internal_gateway_chat_json_outcome() {
    let app = app_with(StubUpstream::with_chunks(chunks()), |_| {});
    let (s, _, b) = post_json(
        app,
        "/api/v1/gateway/chat",
        serde_json::json!({"model": "default/m", "message": "hi"}),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    assert_eq!(v["object"], "chat.completion");
    assert_eq!(v["choices"][0]["message"]["content"], "Hello world");
}

#[tokio::test]
async fn broker_failure_fails_closed_before_invoke() {
    // BUG-1: no broker ref ⇒ 503 before any upstream I/O, no reservation to settle.
    let invoke = StubUpstream::with_chunks(chunks());
    let calls = invoke.calls.clone();
    let app = app_with(invoke, |p| {
        p.base.credential_ref = None;
    });
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(
        s,
        StatusCode::SERVICE_UNAVAILABLE,
        "{}",
        String::from_utf8_lossy(&b)
    );
    assert_eq!(
        calls.lock().await.len(),
        0,
        "provider-runtime must never be touched without a ref"
    );
}

#[tokio::test]
async fn unresolved_provider_fails_closed_before_invoke() {
    // BUG-1: model entry without a provider UUID cannot mint ⇒ 503.
    let invoke = StubUpstream::with_chunks(chunks());
    let calls = invoke.calls.clone();
    let app = app_with(invoke, |p| {
        p.base.entry.as_mut().unwrap().provider_id = None;
    });
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(
        s,
        StatusCode::SERVICE_UNAVAILABLE,
        "{}",
        String::from_utf8_lossy(&b)
    );
    assert_eq!(calls.lock().await.len(), 0);
}

#[tokio::test]
async fn ledger_failure_refunds_with_no_settle() {
    // BUG-3 (strong form): failed ledger-append refunds the estimate
    // reservation and appends nothing. Spend returns to pre-request zero.
    use gateway::routes::AppState;
    use std::sync::Arc;
    let invoke = StubUpstream::with_chunks(chunks());
    let invoke_calls = invoke.calls.clone();
    let mut ports = TestPorts {
        invoke,
        ..Default::default()
    };
    ports.base.ctx = Some(key_ctx());
    ports.base.entry = Some(gateway::providers::ModelEntry {
        model_id: "default/m".into(),
        name: "m".into(),
        provider_id: Some("44444444-4444-4444-8444-444444444444".into()),
        input_price: Some(rust_decimal::Decimal::from_str("2.5").unwrap()),
        output_price: Some(rust_decimal::Decimal::from_str("10").unwrap()),
        priced: true,
        pricing_pin: Some("registered-model".into()),
        ..Default::default()
    });
    ports.base.credential_ref = Some(gateway::upstream::CredentialRef {
        reference: "vault:s3-cred:test".into(),
        expires_at: Some("2026-11-27T00:00:00+00:00".into()),
    });
    ports.base.fail_ledger = true;
    let accounting_calls = ports.base.accounting_calls.clone();
    let cache = MemoryCache::new();
    let state = Arc::new(AppState {
        cache,
        deps: ports,
        breakers: gateway::breaker::Breakers::new(),
        config: Arc::new(test_settings()),
    });
    let app = gateway::routes::app(state);
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(
        s,
        StatusCode::SERVICE_UNAVAILABLE,
        "{}",
        String::from_utf8_lossy(&b)
    );
    assert_eq!(invoke_calls.lock().await.len(), 1);
    let calls = accounting_calls.lock().await.clone();
    assert_eq!(
        calls.iter().filter(|(op, _)| op == "finalize").count(),
        1,
        "finalize attempted once: {calls:?}"
    );
    assert_eq!(
        calls.iter().filter(|(op, _)| op == "refund").count(),
        1,
        "failed finalize releases the hold via refund: {calls:?}"
    );
}

#[tokio::test]
async fn credential_ref_attached_to_invoke() {
    // BUG-1 handler-level proof: the minted ref rides the upstream body.
    use gateway::routes::AppState;
    use std::sync::Arc;
    let invoke = StubUpstream::with_chunks(chunks());
    let invoke_calls = invoke.calls.clone();
    let mut ports = TestPorts {
        invoke,
        ..Default::default()
    };
    ports.base.ctx = Some(key_ctx());
    ports.base.entry = Some(gateway::providers::ModelEntry {
        model_id: "default/m".into(),
        name: "m".into(),
        provider_id: Some("44444444-4444-4444-8444-444444444444".into()),
        input_price: Some(rust_decimal::Decimal::from_str("2.5").unwrap()),
        output_price: Some(rust_decimal::Decimal::from_str("10").unwrap()),
        priced: true,
        pricing_pin: Some("registered-model".into()),
        ..Default::default()
    });
    ports.base.credential_ref = Some(gateway::upstream::CredentialRef {
        reference: "vault:s3-cred:test".into(),
        expires_at: Some("2026-11-27T00:00:00+00:00".into()),
    });
    let state = Arc::new(AppState {
        cache: MemoryCache::new(),
        deps: ports,
        breakers: gateway::breaker::Breakers::new(),
        config: Arc::new(test_settings()),
    });
    let app = gateway::routes::app(state);
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));
    let sent = &invoke_calls.lock().await[0];
    let cref = sent.credential_ref.as_ref().expect("BUG-1: ref attached");
    assert_eq!(cref.reference, "vault:s3-cred:test");
    assert_eq!(
        cref.expires_at.as_deref(),
        Some("2026-11-27T00:00:00+00:00")
    );
    assert_eq!(sent.service_identity, "gateway/0.1.0");
    assert!(!sent.request_id.is_empty());
}

#[tokio::test]
async fn stream_prebytes_failure_releases_and_fails_claim() {
    // Pre-bytes upstream failure on a stream must refund the canonical hold
    // with a failed zero ledger + projection and fail the idempotency claim,
    // so a same-key retry never 409s on a stale in-progress claim.
    use gateway::routes::AppState;
    use std::sync::Arc;
    fn failing_ports() -> TestPorts {
        let invoke = StubUpstream {
            error: Some("Rate limit exceeded".into()),
            ..Default::default()
        };
        let mut ports = TestPorts {
            invoke,
            ..Default::default()
        };
        ports.base.ctx = Some(key_ctx());
        ports.base.entry = Some(gateway::providers::ModelEntry {
            model_id: "default/m".into(),
            name: "m".into(),
            provider_id: Some("44444444-4444-4444-8444-444444444444".into()),
            input_price: Some(rust_decimal::Decimal::from_str("2.5").unwrap()),
            output_price: Some(rust_decimal::Decimal::from_str("10").unwrap()),
            priced: true,
            pricing_pin: Some("registered-model".into()),
            ..Default::default()
        });
        ports.base.credential_ref = Some(gateway::upstream::CredentialRef {
            reference: "vault:s3-cred:test".into(),
            expires_at: Some("2026-11-27T00:00:00+00:00".into()),
        });
        ports
    }
    let cache = MemoryCache::new();
    let ports = failing_ports();
    let accounting_calls = ports.base.accounting_calls.clone();
    let make_app = |cache: MemoryCache, ports: TestPorts| {
        gateway::routes::app(Arc::new(AppState {
            cache,
            deps: ports,
            breakers: gateway::breaker::Breakers::new(),
            config: Arc::new(test_settings()),
        }))
    };
    let headers = [
        ("authorization", "Bearer tok"),
        ("idempotency-key", "stream-fail-1"),
    ];
    let (s, _, b) = post_json(
        make_app(cache.clone(), ports.clone()),
        "/v1/chat/completions",
        chat_body("default/m", true),
        &headers,
    )
    .await;
    assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));
    let text = String::from_utf8_lossy(&b).into_owned();
    assert!(
        text.contains("RATE_LIMITED"),
        "error frame surfaced: {text}"
    );
    let calls = accounting_calls.lock().await.clone();
    assert_eq!(calls.iter().filter(|(op, _)| op == "reserve").count(), 1);
    assert_eq!(calls.iter().filter(|(op, _)| op == "refund").count(), 1);
    assert_eq!(calls.iter().filter(|(op, _)| op == "finalize").count(), 0);
    let refund = calls.iter().find(|(op, _)| op == "refund").unwrap();
    assert_eq!(refund.1["reason"], "fail");
    assert_eq!(refund.1["error_code"], "RATE_LIMITED");
    assert_eq!(refund.1["projection"], "api_request_logs");
    // Same-key retry must not 409 on a stale in-progress claim.
    let (retry_status, _, b2) = post_json(
        make_app(cache, ports),
        "/v1/chat/completions",
        chat_body("default/m", true),
        &headers,
    )
    .await;
    assert_ne!(
        retry_status,
        StatusCode::CONFLICT,
        "retry must not 409: {}",
        String::from_utf8_lossy(&b2)
    );
}

#[tokio::test]
async fn full_model_identifier_reaches_entry_and_ledger() {
    // BUG-4 (orchestrator ruling: FULL identifier wins): with a slashed
    // identifier the catalog model-entry call and the ledger row must carry the
    // full form (service.py:1162, workspace.py:42), never the split tail.
    use gateway::routes::AppState;
    use std::sync::Arc;
    let mut ports = TestPorts {
        invoke: StubUpstream::with_chunks(chunks()),
        ..Default::default()
    };
    ports.base.ctx = Some(key_ctx());
    ports.base.entry = Some(gateway::providers::ModelEntry {
        model_id: "openai/gpt-4o".into(),
        name: "gpt-4o".into(),
        provider_id: Some("44444444-4444-4444-8444-444444444444".into()),
        input_price: Some(rust_decimal::Decimal::from_str("2.5").unwrap()),
        output_price: Some(rust_decimal::Decimal::from_str("10").unwrap()),
        priced: true,
        pricing_pin: Some("registered-model".into()),
        ..Default::default()
    });
    ports.base.credential_ref = Some(gateway::upstream::CredentialRef {
        reference: "vault:s3-cred:test".into(),
        expires_at: Some("2026-11-27T00:00:00+00:00".into()),
    });
    let accounting_calls = ports.base.accounting_calls.clone();
    let entry_calls = ports.base.entry_calls.clone();
    let state = Arc::new(AppState {
        cache: MemoryCache::new(),
        deps: ports,
        breakers: gateway::breaker::Breakers::new(),
        config: Arc::new(test_settings()),
    });
    let app = gateway::routes::app(state);
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("openai/gpt-4o", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));
    let calls = accounting_calls.lock().await.clone();
    let (_, fin) = calls
        .iter()
        .find(|(op, _)| op == "finalize")
        .expect("finalize recorded");
    assert_eq!(
        fin.get("model_label").and_then(|v| v.as_str()),
        Some("openai/gpt-4o"),
        "ledger model label must be the full identifier"
    );
    assert_eq!(fin["projection"], "api_request_logs");
    // Valid hint resolves unchanged AND maps to the ProviderType spelling
    // (uppercase enum), never the bare "openai" label.
    let calls = entry_calls.lock().await;
    assert!(!calls.is_empty());
    assert_eq!(calls[0].0.as_deref(), Some("OPENAI"));
    assert_eq!(calls[0].1, "openai/gpt-4o");
}

#[tokio::test]
async fn idempotency_replay_never_reserves_counters() {
    use gateway::routes::AppState;
    use std::sync::Arc;
    let cache = MemoryCache::new();
    let invoke = StubUpstream::with_chunks(chunks());
    let calls = invoke.calls.clone();
    let mut ports = TestPorts {
        invoke,
        ..Default::default()
    };
    ports.base.ctx = Some(key_ctx());
    ports.base.entry = Some(gateway::providers::ModelEntry {
        model_id: "default/m".into(),
        name: "m".into(),
        provider_id: Some("44444444-4444-4444-8444-444444444444".into()),
        input_price: Some(rust_decimal::Decimal::from_str("2.5").unwrap()),
        output_price: Some(rust_decimal::Decimal::from_str("10").unwrap()),
        priced: true,
        ..Default::default()
    });
    ports.base.credential_ref = Some(gateway::upstream::CredentialRef {
        reference: "vault:s3-cred:test".into(),
        expires_at: Some("2026-11-27T00:00:00+00:00".into()),
    });
    let make_app = |cache: MemoryCache, ports: TestPorts| {
        gateway::routes::app(Arc::new(AppState {
            cache,
            deps: ports,
            breakers: gateway::breaker::Breakers::new(),
            config: Arc::new(test_settings()),
        }))
    };
    let accounting_calls = ports.base.accounting_calls.clone();
    let headers = [("authorization", "Bearer tok"), ("idempotency-key", "k-1")];
    let (s, _, _) = post_json(
        make_app(cache.clone(), ports.clone()),
        "/v1/chat/completions",
        chat_body("default/m", false),
        &headers,
    )
    .await;
    assert_eq!(s, StatusCode::OK);
    let after_first = accounting_calls.lock().await.clone();
    assert_eq!(
        after_first.iter().filter(|(op, _)| op == "reserve").count(),
        1
    );
    assert_eq!(
        after_first
            .iter()
            .filter(|(op, _)| op == "finalize")
            .count(),
        1
    );
    // Replay through a fresh app sharing the same cache: zero provider I/O and
    // zero accounting calls (claim-first: replays never touch money).
    let (s, _, _) = post_json(
        make_app(cache.clone(), ports),
        "/v1/chat/completions",
        chat_body("default/m", false),
        &headers,
    )
    .await;
    assert_eq!(s, StatusCode::OK);
    assert_eq!(
        calls.lock().await.len(),
        1,
        "replay performs no provider I/O"
    );
    let after_replay = accounting_calls.lock().await.clone();
    assert_eq!(after_replay.len(), after_first.len());
    assert_eq!(
        after_replay
            .iter()
            .filter(|(op, _)| op == "reserve")
            .count(),
        1
    );
    assert_eq!(
        after_replay
            .iter()
            .filter(|(op, _)| op == "finalize")
            .count(),
        1
    );
}

#[tokio::test]
async fn key_context_dependency_outage_is_503_not_401() {
    use gateway::error::{AppError, ErrorCode};
    // platform-workspace outage surfaces as 503, never masked as invalid key.
    let app = app_with(StubUpstream::with_chunks(chunks()), |p| {
        p.base.key_context_error = Some(AppError::new(
            ErrorCode::DatabaseError,
            503,
            "key resolution unavailable",
        ));
    });
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::SERVICE_UNAVAILABLE);
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    assert_eq!(v["error"]["code"], "DATABASE_ERROR");
    // Invalid credentials still 401 with the verbatim public message.
    let app = app_with(StubUpstream::with_chunks(chunks()), |p| {
        p.base.key_context_error = Some(AppError::unauthenticated("api key not found"));
    });
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::UNAUTHORIZED);
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    assert_eq!(v["error"]["message"], "invalid API key");
}

#[tokio::test]
async fn fallback_and_malformed_json_use_app_error_shape() {
    let app = app_with(StubUpstream::with_chunks(chunks()), |_| {});
    // Unmatched route → NOT_FOUND envelope (never axum's empty-text 404).
    let (s, b) = get(app.clone(), "/definitely-not-a-route").await;
    assert_eq!(s, StatusCode::NOT_FOUND);
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    assert_eq!(v["success"], false);
    assert_eq!(v["error"]["code"], "NOT_FOUND");
    // Malformed JSON with valid auth → VALIDATION_ERROR envelope (422).
    let req = Request::builder()
        .method("POST")
        .uri("/v1/chat/completions")
        .header(header::CONTENT_TYPE, "application/json")
        .header("authorization", "Bearer tok")
        .body(Body::from("{not json"))
        .unwrap();
    let resp = app.clone().oneshot(req).await.unwrap();
    assert_eq!(resp.status(), StatusCode::UNPROCESSABLE_ENTITY);
    let b = axum::body::to_bytes(resp.into_body(), 65536).await.unwrap();
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    assert_eq!(v["success"], false);
    assert_eq!(v["error"]["code"], "VALIDATION_ERROR");
    assert_eq!(v["error"]["message"], "JSON decode error");
    // Malformed JSON without auth → 401 (auth-before-validation parity).
    let req = Request::builder()
        .method("POST")
        .uri("/v1/chat/completions")
        .header(header::CONTENT_TYPE, "application/json")
        .body(Body::from("{not json"))
        .unwrap();
    let resp = app.oneshot(req).await.unwrap();
    assert_eq!(resp.status(), StatusCode::UNAUTHORIZED);
    let b = axum::body::to_bytes(resp.into_body(), 65536).await.unwrap();
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    assert_eq!(v["error"]["code"], "UNAUTHENTICATED");
    assert_eq!(v["error"]["message"], "missing API key");
}

#[tokio::test]
async fn auth_before_validation_no_key_invalid_body_is_401() {
    // Python parity: no-key + invalid body → 401 first, never 422.
    let app = app_with(StubUpstream::with_chunks(chunks()), |_| {});
    for (path, body) in [
        ("/v1/chat/completions", serde_json::json!({"messages": []})),
        ("/v1/responses", serde_json::json!({"model": "default/m"})),
        (
            "/v1/messages",
            serde_json::json!({"model": "default/m", "messages": []}),
        ),
        (
            "/api/v1/gateway/chat",
            serde_json::json!({"model": "default/m", "message": "hi"}),
        ),
    ] {
        let (s, _, b) = post_json(app.clone(), path, body, &[]).await;
        assert_eq!(s, StatusCode::UNAUTHORIZED, "{path}");
        let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
        assert_eq!(v["error"]["code"], "UNAUTHENTICATED", "{path}");
        assert_eq!(v["error"]["message"], "missing API key", "{path}");
    }
}

#[tokio::test]
async fn stream_ledger_failure_fails_claim() {
    // F4: ledger append fails after a successful stream → the claim must be
    // failed (and the reservation refunded), so a same-key retry executes
    // instead of waiting 30s then 409ing.
    use gateway::routes::AppState;
    use gateway::store::Cache;
    use std::sync::Arc;
    let cache = MemoryCache::new();
    let mut ports = TestPorts {
        invoke: StubUpstream::with_chunks(chunks()),
        ..Default::default()
    };
    ports.base.ctx = Some(key_ctx());
    ports.base.entry = Some(gateway::providers::ModelEntry {
        model_id: "default/m".into(),
        name: "m".into(),
        provider_id: Some("44444444-4444-4444-8444-444444444444".into()),
        input_price: Some(rust_decimal::Decimal::from_str("2.5").unwrap()),
        output_price: Some(rust_decimal::Decimal::from_str("10").unwrap()),
        priced: true,
        ..Default::default()
    });
    ports.base.credential_ref = Some(gateway::upstream::CredentialRef {
        reference: "vault:s3-cred:test".into(),
        expires_at: Some("2026-11-27T00:00:00+00:00".into()),
    });
    ports.base.fail_ledger = true;
    let accounting_calls = ports.base.accounting_calls.clone();
    let app = gateway::routes::app(Arc::new(AppState {
        cache: cache.clone(),
        deps: ports,
        breakers: gateway::breaker::Breakers::new(),
        config: Arc::new(test_settings()),
    }));
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", true),
        &[
            ("authorization", "Bearer tok"),
            ("idempotency-key", "stream-ledger-fail"),
        ],
    )
    .await;
    assert_eq!(s, StatusCode::OK);
    let text = String::from_utf8(b).unwrap();
    // Accounting failed ⇒ the success termination (usage chunk / close) is
    // never emitted; the client gets the interrupt envelope (bytes were
    // delivered) then the error frame, like Python's except path
    // (`_shared.py:1619-1624`).
    assert!(!text.contains("\"usage\""), "no success close: {text}");
    assert!(!text.contains("\"choices\":[]"), "no success close: {text}");
    assert!(text.contains("\"event\":\"interrupted\""), "{text}");
    assert!(text.contains("DATABASE_ERROR"), "error frame: {text}");
    assert!(
        text.find("\"event\":\"interrupted\"").unwrap() < text.find("DATABASE_ERROR").unwrap(),
        "interrupt envelope precedes the error frame: {text}"
    );
    // Accounting failed closed: finalize attempted, refund attempted.
    let calls = accounting_calls.lock().await.clone();
    assert_eq!(calls.iter().filter(|(op, _)| op == "finalize").count(), 1);
    assert_eq!(calls.iter().filter(|(op, _)| op == "refund").count(), 1);
    // Stored record contract (`idempotency::record_key`): tollma:idem:{key}:{idem}.
    let rec = cache
        .get("tollma:idem:k1:stream-ledger-fail")
        .await
        .expect("claim recorded");
    let v: serde_json::Value = serde_json::from_str(&rec).unwrap();
    assert_eq!(v["status"], "failed", "claim released: {v}");
}

#[tokio::test]
async fn canonical_reserve_cap_denial_preserves_status_retry_after_and_allows_none() {
    // Cap enforcement lives in canonical accounting reserve; a 403 budget
    // denial preserves the backend reason and Retry-After header.
    use gateway::error::{AppError, ErrorCode};
    let app = app_with(StubUpstream::with_chunks(chunks()), |p| {
        p.base.reserve_error =
            Some(AppError::new(ErrorCode::Forbidden, 403, "org_budget").with_retry_after(42));
    });
    let (s, h, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::FORBIDDEN, "{}", String::from_utf8_lossy(&b));
    assert!(String::from_utf8_lossy(&b).contains("org_budget"));
    assert_eq!(h.get(header::RETRY_AFTER).unwrap(), "42");
    // No reserve error → allowed.
    let app = app_with(StubUpstream::with_chunks(chunks()), |_| {});
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));
}

#[tokio::test]
async fn canonical_pool_breach_denies_429_and_reserve_db_failure_fails_closed() {
    use gateway::error::{AppError, ErrorCode};
    let app = app_with(StubUpstream::with_chunks(chunks()), |p| {
        p.base.reserve_error = Some(AppError::new(
            ErrorCode::RateLimited,
            429,
            "pool_limit_exceeded:key",
        ));
    });
    let (s, h, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(
        s,
        StatusCode::TOO_MANY_REQUESTS,
        "{}",
        String::from_utf8_lossy(&b)
    );
    assert!(String::from_utf8_lossy(&b).contains("pool_limit_exceeded:key"));
    // Backend pool denial has retry_after=None: no forced Retry-After.
    assert!(!h.contains_key(header::RETRY_AFTER));
    // Unreadable accounting/database position FAILS CLOSED (503), never
    // fail-open.
    let app = app_with(StubUpstream::with_chunks(chunks()), |p| {
        p.base.reserve_error = Some(AppError::new(
            ErrorCode::DatabaseError,
            503,
            "accounting reserve unavailable",
        ));
    });
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(
        s,
        StatusCode::SERVICE_UNAVAILABLE,
        "fail-closed: {}",
        String::from_utf8_lossy(&b)
    );
}

#[tokio::test]
async fn prompt_log_appends_once_after_success_with_real_attribution() {
    // The capture payload carries only attested facts: envelope request id,
    // null generation id (§18), key/owner/org attribution, the AIModel ROW
    // UUID (never the label), the prompt-log status vocabulary, prompt and
    // delivered text, sampling knobs, full token accounting, and
    // Decimal-as-string money with its currency and pricing pin.
    let (app, probe) = app_probe(StubUpstream::with_chunks(chunks()), |p| {
        let c = p.base.ctx.as_mut().unwrap();
        c.user_id = "22222222-2222-4222-8222-222222222222".into();
        c.org_id = Some("33333333-3333-4333-8333-333333333333".into());
        p.base.entry.as_mut().unwrap().model_row_id =
            Some("55555555-5555-4555-8555-555555555555".into());
    });
    let mut body = chat_body("default/m", false);
    body["temperature"] = serde_json::json!(0.2);
    let (s, h, b) = post_json(
        app,
        "/v1/chat/completions",
        body,
        &[
            ("authorization", "Bearer tok"),
            ("x-tollma-session-key", "sess-1"),
        ],
    )
    .await;
    assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));
    let logs = probe.base.prompt_logs.lock().await.clone();
    assert_eq!(logs.len(), 1, "exactly one capture, never duplicates");
    let (request_id, payload) = &logs[0];
    assert_eq!(
        request_id,
        h.get("x-request-id").unwrap().to_str().unwrap(),
        "the envelope id is the ingress request id"
    );
    assert_eq!(payload["request_id"], request_id.as_str());
    assert!(
        payload["generation_id"].is_null(),
        "§18: no generation lifecycle"
    );
    assert_eq!(payload["user_id"], "22222222-2222-4222-8222-222222222222");
    assert_eq!(payload["org_id"], "33333333-3333-4333-8333-333333333333");
    assert_eq!(payload["api_key_id"], "k1");
    assert_eq!(payload["key_provenance"], "organization");
    assert_eq!(
        payload["provider_id"],
        "44444444-4444-4444-8444-444444444444"
    );
    assert_eq!(payload["model_id"], "55555555-5555-4555-8555-555555555555");
    assert_ne!(
        payload["model_id"], "default/m",
        "row UUID, never the label"
    );
    assert_eq!(payload["status"], "completed");
    assert_eq!(payload["source"], "external");
    assert_eq!(payload["endpoint"], "chat_completions");
    assert_eq!(payload["session_key"], "sess-1");
    assert_eq!(payload["input_text"], "hi");
    assert_eq!(payload["output_text"], "Hello world");
    assert_eq!(payload["finish_reason"], "stop");
    assert_eq!(payload["estimated"], false);
    assert_eq!(payload["model_params"]["temperature"], 0.2);
    assert_eq!(payload["tokens"]["prompt"], 10);
    assert_eq!(payload["tokens"]["completion"], 5);
    assert_eq!(payload["full_tokens"]["total"], 15);
    assert!(
        payload["cost"]["total"].is_string(),
        "money is a decimal string"
    );
    assert_eq!(payload["currency"], "USD");
    assert_eq!(payload["pricing_version"], "registered-model");
    assert!(payload["allow_store"].as_bool().unwrap());
}

#[tokio::test]
async fn prompt_log_failure_is_fail_open_on_success_and_failure_paths() {
    // A capture error (HTTP 500/transport is Err at the port) never changes
    // the response: success stays 200...
    let (app, probe) = app_probe(StubUpstream::with_chunks(chunks()), |p| {
        p.base.fail_prompt_log = true;
    });
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));
    assert!(probe.base.prompt_logs.lock().await.is_empty());
    // ...and the provider error passes through unchanged.
    let (app, _) = app_probe(
        StubUpstream {
            error: Some("Rate limit exceeded".into()),
            ..Default::default()
        },
        |p| p.base.fail_prompt_log = true,
    );
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(
        s,
        StatusCode::BAD_GATEWAY,
        "{}",
        String::from_utf8_lossy(&b)
    );
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    assert_eq!(v["error"]["code"], "RATE_LIMITED");
}

#[tokio::test]
async fn prompt_log_failed_attempt_uses_the_prompt_log_vocabulary() {
    let (app, probe) = app_probe(
        StubUpstream {
            error: Some("Rate limit exceeded".into()),
            ..Default::default()
        },
        |_| {},
    );
    let (s, _, _) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::BAD_GATEWAY);
    let logs = probe.base.prompt_logs.lock().await.clone();
    assert_eq!(logs.len(), 1);
    assert_eq!(logs[0].1["status"], "failed");
    assert_ne!(logs[0].1["status"], "success", "never the ledger word");
    assert_eq!(logs[0].1["error_code"], "RATE_LIMITED");
    assert_eq!(logs[0].1["input_text"], "hi");
    assert_eq!(logs[0].1["output_text"], "");
    assert!(
        logs[0].1.get("status_message").is_some(),
        "the error message is attested"
    );
    assert!(
        logs[0].1.get("tokens").is_none(),
        "nothing measured, nothing invented"
    );
    assert!(logs[0].1.get("cost").is_none());
}

#[tokio::test]
async fn prompt_log_stream_success_appends_once() {
    let (app, probe) = app_probe(StubUpstream::with_chunks(chunks()), |_| {});
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", true),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::OK);
    assert!(String::from_utf8(b).unwrap().ends_with("data: [DONE]\n\n"));
    let logs = probe.base.prompt_logs.lock().await.clone();
    assert_eq!(logs.len(), 1, "one capture per stream, never duplicates");
    assert_eq!(logs[0].1["status"], "completed");
    assert!(logs[0].1["generation_id"].is_null());
}

#[tokio::test]
async fn prompt_log_disconnect_appends_one_cancelled() {
    // Dropping the SSE body before any assistant text is the cancellation
    // path: exactly one `cancelled` capture from the Drop guard, never a
    // duplicate. A tool-call frame is delivered but `result.text` stays
    // blank, so Python's `partial` condition (`_shared.py:1544`) is false.
    use futures::StreamExt;
    let (app, probe) = app_probe(
        StubUpstream::with_chunks(vec![ProviderStreamChunk {
            tool_call_delta: Some(serde_json::json!({
                "id": "call_1", "name": "f", "arguments_delta": "{}"
            })),
            ..Default::default()
        }]),
        |_| {},
    );
    let req = Request::builder()
        .method("POST")
        .uri("/v1/chat/completions")
        .header(header::CONTENT_TYPE, "application/json")
        .header("authorization", "Bearer tok")
        .body(Body::from(
            serde_json::to_vec(&chat_body("default/m", true)).unwrap(),
        ))
        .unwrap();
    let resp = app.oneshot(req).await.unwrap();
    let mut body = resp.into_body().into_data_stream();
    assert!(body.next().await.is_some(), "first frame consumed");
    drop(body); // client went away
    for _ in 0..100 {
        if !probe.base.prompt_logs.lock().await.is_empty() {
            break;
        }
        tokio::task::yield_now().await;
    }
    let logs = probe.base.prompt_logs.lock().await.clone();
    assert_eq!(logs.len(), 1, "one cancelled capture, never duplicates");
    assert_eq!(logs[0].1["status"], "cancelled");
}

#[tokio::test]
async fn prompt_log_disconnect_after_delivered_text_appends_partial() {
    // F3: once assistant text was delivered, dropping the SSE body is
    // `partial` (with the text kept), not `cancelled`
    // (`_shared.py:1544,1567`: `partial` iff `result.text` is non-blank).
    use futures::StreamExt;
    let (app, probe) = app_probe(StubUpstream::with_chunks(chunks()), |_| {});
    let req = Request::builder()
        .method("POST")
        .uri("/v1/chat/completions")
        .header(header::CONTENT_TYPE, "application/json")
        .header("authorization", "Bearer tok")
        .body(Body::from(
            serde_json::to_vec(&chat_body("default/m", true)).unwrap(),
        ))
        .unwrap();
    let resp = app.oneshot(req).await.unwrap();
    let mut body = resp.into_body().into_data_stream();
    let mut seen = String::new();
    while !seen.contains("Hello") {
        let frame = body.next().await.expect("delta frame is emitted").unwrap();
        seen.push_str(&String::from_utf8_lossy(&frame));
    }
    drop(body); // client went away after text was delivered
    for _ in 0..100 {
        if !probe.base.prompt_logs.lock().await.is_empty() {
            break;
        }
        tokio::task::yield_now().await;
    }
    let logs = probe.base.prompt_logs.lock().await.clone();
    assert_eq!(logs.len(), 1, "one terminal capture, never duplicates");
    assert_eq!(logs[0].1["status"], "partial");
    assert_eq!(logs[0].1["output_text"], "Hello");
}

#[tokio::test]
async fn prompt_log_captures_failed_when_the_ledger_write_fails() {
    // F2: a failed ledger write is captured as `failed` before the terminal
    // response (the Python except path prompt-logs it, `_shared.py:930-934`).
    // Fail-open: the capture never changes the 503 the ledger failure yields.
    let (app, probe) = app_probe(StubUpstream::with_chunks(chunks()), |p| {
        p.base.fail_ledger = true;
    });
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(
        s,
        StatusCode::SERVICE_UNAVAILABLE,
        "{}",
        String::from_utf8_lossy(&b)
    );
    let logs = probe.base.prompt_logs.lock().await.clone();
    assert_eq!(logs.len(), 1, "the failed ledger write is captured once");
    assert_eq!(logs[0].1["status"], "failed");
    assert_eq!(logs[0].1["error_code"], "DATABASE_ERROR");
    assert_eq!(logs[0].1["input_text"], "hi");
    assert_eq!(logs[0].1["output_text"], "");
    assert!(logs[0].1.get("tokens").is_none());
    assert!(logs[0].1.get("cost").is_none());
}

#[tokio::test]
async fn prompt_log_stream_captures_failed_when_the_ledger_write_fails() {
    // F2 on the stream terminal path (`_shared.py:1580-1608`): the failed
    // ledger write still leaves one failed capture with the delivered text,
    // and the frames continue (the response is already committed).
    let (app, probe) = app_probe(StubUpstream::with_chunks(chunks()), |p| {
        p.base.fail_ledger = true;
    });
    let (s, _, _) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", true),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::OK);
    let logs = probe.base.prompt_logs.lock().await.clone();
    assert_eq!(logs.len(), 1, "the failed ledger write is captured once");
    assert_eq!(logs[0].1["status"], "failed");
    assert_eq!(logs[0].1["error_code"], "DATABASE_ERROR");
    assert_eq!(logs[0].1["output_text"], "Hello world");
}

#[tokio::test]
async fn stream_client_disconnect_refunds_or_bills_partial_once() {
    // Dropping before any output/usage: zero-usage refund(cancel). Dropping
    // after assistant text was delivered: finalize cancelled with estimated
    // partial consumption (never an unconditional 0/0 refund after output).
    use futures::StreamExt;
    use gateway::routes::AppState;
    use std::sync::Arc;
    let cache = MemoryCache::new();
    let mut ports = TestPorts {
        invoke: StubUpstream::with_chunks(chunks()),
        ..Default::default()
    };
    ports.base.ctx = Some(key_ctx());
    ports.base.entry = Some(row_entry());
    ports.base.credential_ref = Some(gateway::upstream::CredentialRef {
        reference: "vault:s3-cred:test".into(),
        expires_at: Some("2026-11-27T00:00:00+00:00".into()),
    });
    let accounting_calls = ports.base.accounting_calls.clone();
    let state = Arc::new(AppState {
        cache: cache.clone(),
        deps: ports,
        breakers: gateway::breaker::Breakers::new(),
        config: Arc::new(test_settings()),
    });
    let app = gateway::routes::app(state);
    for (i, read_first_frame) in [false, true].into_iter().enumerate() {
        let before = accounting_calls.lock().await.len();
        let req = Request::builder()
            .method("POST")
            .uri("/v1/chat/completions")
            .header(header::CONTENT_TYPE, "application/json")
            .header("authorization", "Bearer tok")
            .body(Body::from(
                serde_json::to_vec(&chat_body("default/m", true)).unwrap(),
            ))
            .unwrap();
        let resp = app.clone().oneshot(req).await.unwrap();
        assert_eq!(resp.status(), StatusCode::OK);
        if read_first_frame {
            let mut body = resp.into_body().into_data_stream();
            let first = body.next().await.expect("first frame").unwrap();
            assert!(String::from_utf8_lossy(&first).contains("Hello"));
            drop(body);
        } else {
            drop(resp.into_body());
        }
        for _ in 0..500 {
            let new_calls = accounting_calls.lock().await.len().saturating_sub(before);
            if new_calls >= 2 {
                break;
            }
            tokio::time::sleep(std::time::Duration::from_millis(1)).await;
        }
        let calls = accounting_calls.lock().await[before..].to_vec();
        if read_first_frame {
            let finals: Vec<_> = calls.iter().filter(|(op, _)| op == "finalize").collect();
            let refunds: Vec<_> = calls.iter().filter(|(op, _)| op == "refund").collect();
            assert_eq!(finals.len(), 1, "partial finalize once: {calls:?}");
            assert_eq!(refunds.len(), 0, "no 0/0 refund after output: {calls:?}");
            let fin = &finals[0].1;
            assert_eq!(fin["status"], "cancelled");
            assert_eq!(fin["reason"], "cancel");
            assert_eq!(fin["usage_estimated"], true);
            assert!(fin["total_tokens"].as_i64().unwrap() > 0);
            assert!(fin["total_cost_usd"].is_string());
            assert_eq!(fin["is_streaming"], true);
        } else {
            let refunds: Vec<_> = calls.iter().filter(|(op, _)| op == "refund").collect();
            assert_eq!(refunds.len(), 1, "drop-before-poll refund once: {calls:?}");
            assert_eq!(calls.iter().filter(|(op, _)| op == "finalize").count(), 0);
            assert_eq!(refunds[0].1["reason"], "cancel");
            assert_eq!(refunds[0].1["projection"], "api_request_logs");
        }
        let _ = i;
    }
}

// --- public edge surface parity: credential headers, /v1/me, /v1/models ---

#[tokio::test]
async fn auth_accepts_x_api_key_and_bearer_with_python_precedence() {
    // `keys.py::parse_bearer`: x-api-key wins when non-blank, else Bearer.
    let (app, probe) = app_probe(StubUpstream::with_chunks(chunks()), |_| {});
    let calls = probe.base.key_calls.clone();
    let cases: Vec<(Vec<(&str, &str)>, &str)> = vec![
        (vec![("authorization", "Bearer from-bearer")], "from-bearer"),
        (vec![("x-api-key", "from-xkey")], "from-xkey"),
        // x-api-key wins over a valid Bearer...
        (
            vec![
                ("x-api-key", "from-xkey"),
                ("authorization", "Bearer from-bearer"),
            ],
            "from-xkey",
        ),
        // ...and over a malformed one.
        (
            vec![("x-api-key", "from-xkey"), ("authorization", "Token nope")],
            "from-xkey",
        ),
        // Blank x-api-key falls through to Bearer.
        (
            vec![
                ("x-api-key", "   "),
                ("authorization", "Bearer from-bearer"),
            ],
            "from-bearer",
        ),
        // Surrounding whitespace stripped.
        (vec![("x-api-key", "  padded  ")], "padded"),
        // Scheme is case-insensitive.
        (vec![("authorization", "BEARER up")], "up"),
    ];
    for (headers, expected) in cases {
        let (s, _, b) = post_json(
            app.clone(),
            "/v1/chat/completions",
            chat_body("default/m", false),
            &headers,
        )
        .await;
        assert_eq!(
            s,
            StatusCode::OK,
            "{headers:?}: {}",
            String::from_utf8_lossy(&b)
        );
        let seen = calls.lock().await.last().cloned();
        assert_eq!(seen.as_deref(), Some(expected), "{headers:?}");
    }
}

#[tokio::test]
async fn auth_rejects_malformed_credentials_without_an_existence_oracle() {
    // No parsable credential → 401 "missing API key" (Python message).
    let app = app_with(StubUpstream::with_chunks(chunks()), |_| {});
    let malformed: Vec<Vec<(&str, &str)>> = vec![
        vec![],
        vec![("authorization", "Bearer")],
        vec![("authorization", "Bearer ")],
        vec![("authorization", "Token abcdef")],
        vec![("authorization", "")],
        vec![("authorization", "   ")],
        vec![("x-api-key", "")],
    ];
    for headers in malformed {
        let (s, _, b) = post_json(
            app.clone(),
            "/v1/chat/completions",
            chat_body("default/m", false),
            &headers,
        )
        .await;
        assert_eq!(s, StatusCode::UNAUTHORIZED, "{headers:?}");
        let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
        assert_eq!(v["error"]["code"], "UNAUTHENTICATED", "{headers:?}");
        assert_eq!(v["error"]["message"], "missing API key", "{headers:?}");
    }
    // A rejected key is ONE indistinguishable 401 whatever header carried it:
    // same code + message, and the credential never echoes back.
    let app = app_with(StubUpstream::with_chunks(chunks()), |p| {
        p.base.key_context_error = Some(gateway::error::AppError::unauthenticated(
            "api key not found",
        ));
    });
    let mut signatures = std::collections::HashSet::new();
    for headers in [
        vec![("authorization", "Bearer secret-unknown")],
        vec![("x-api-key", "secret-unknown")],
        vec![
            ("x-api-key", "secret-unknown"),
            ("authorization", "Bearer other-secret"),
        ],
    ] {
        let (s, _, b) = post_json(
            app.clone(),
            "/v1/chat/completions",
            chat_body("default/m", false),
            &headers,
        )
        .await;
        assert_eq!(s, StatusCode::UNAUTHORIZED, "{headers:?}");
        let text = String::from_utf8_lossy(&b).to_string();
        assert!(!text.contains("secret"), "credential leaked: {text}");
        let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
        signatures.insert((
            s.as_u16(),
            v["error"]["code"].as_str().unwrap().to_string(),
            v["error"]["message"].as_str().unwrap().to_string(),
        ));
    }
    assert_eq!(
        signatures,
        std::collections::HashSet::from([(
            401,
            "UNAUTHENTICATED".into(),
            "invalid API key".into()
        )])
    );
}

#[tokio::test]
async fn me_returns_key_identity_shape() {
    let (app, probe) = app_probe(StubUpstream::default(), |p| {
        p.base.models = vec![
            catalog_model("p2", "Zeta", "m2", "z-model", "Zed", Some(1_700_000_000)),
            catalog_model(
                "p1",
                "MockSDK",
                "m1",
                "mock-model",
                "Mock Model",
                Some(1_600_000_000),
            ),
        ];
    });
    let (s, b) = get_with(app, "/v1/me", &[("authorization", "Bearer tok")]).await;
    assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    assert_eq!(
        v,
        serde_json::json!({
            "object": "api_key",
            "id": "sk-t",
            "name": "t",
            "enabled": true,
            // Ordered (provider.name, model.model_id) like the Python query.
            "models": ["MockSDK/mock-model", "Zeta/z-model"],
            "model_count": 2,
            "spend_usd": "0",
            "budget_usd": "100",
        })
    );
    // Owner scope sent to the listing port: the key's user, no org.
    let calls = probe.base.list_calls.lock().await;
    assert_eq!(calls.len(), 1);
    assert_eq!(calls[0].user_id, "u1");
    assert!(calls[0].org_ids.is_empty());
}

#[tokio::test]
async fn me_omits_only_listing_fields_when_catalog_listing_is_unavailable() {
    // Listing failure: the fields it would fill are omitted, never invented
    // as an empty list; everything else still answers.
    let (app, _) = app_probe(StubUpstream::default(), |p| {
        p.base.ctx.as_mut().unwrap().policy.max_budget_usd = None;
        p.base.models_error = Some(gateway::error::AppError::new(
            gateway::error::ErrorCode::ModelUnavailable,
            503,
            "model listing unavailable",
        ));
    });
    let (s, b) = get_with(app, "/v1/me", &[("x-api-key", "tok")]).await;
    assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    assert_eq!(v["object"], "api_key");
    assert_eq!(v["id"], "sk-t");
    assert!(v.get("models").is_none());
    assert!(v.get("model_count").is_none());
    assert_eq!(v["spend_usd"], "0");
    assert_eq!(v["budget_usd"], serde_json::Value::Null);
}

#[tokio::test]
async fn me_reports_spend_from_canonical_snapshot() {
    // Canonical snapshot response is authoritative; stub derives scale-6
    // decimal string from its spend hook.
    let mut ports = TestPorts {
        invoke: StubUpstream::default(),
        ..Default::default()
    };
    ports.base.ctx = Some(key_ctx());
    ports.base.spend = rust_decimal::Decimal::from_str("2.5").unwrap();
    let accounting_calls = ports.base.accounting_calls.clone();
    let app = gateway::routes::app(std::sync::Arc::new(gateway::routes::AppState {
        cache: MemoryCache::new(),
        deps: ports,
        breakers: gateway::breaker::Breakers::new(),
        config: std::sync::Arc::new(test_settings()),
    }));
    let (s, b) = get_with(app, "/v1/me", &[("authorization", "Bearer tok")]).await;
    assert_eq!(s, StatusCode::OK);
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    assert_eq!(v["spend_usd"], "2.500000");
    let calls = accounting_calls.lock().await.clone();
    let snap = calls
        .iter()
        .find(|(op, _)| op == "snapshot")
        .expect("snapshot called");
    assert_eq!(snap.1["scope_type"], "key");
    assert_eq!(snap.1["scope_id"], "k1");
    assert_eq!(snap.1["include_holds"], true);
}

#[tokio::test]
async fn me_snapshot_failure_is_503_never_fabricated_zero() {
    use gateway::error::{AppError, ErrorCode};
    let (app, _) = app_probe(StubUpstream::default(), |p| {
        p.base.snapshot_error = Some(AppError::new(
            ErrorCode::DatabaseError,
            503,
            "accounting snapshot unavailable",
        ));
    });
    let (s, b) = get_with(app, "/v1/me", &[("authorization", "Bearer tok")]).await;
    assert_eq!(s, StatusCode::SERVICE_UNAVAILABLE);
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    assert_eq!(v["error"]["code"], "DATABASE_ERROR");
    assert!(v.get("spend_usd").is_none());
}

#[tokio::test]
async fn models_lists_allowed_models_in_openai_shape() {
    let (app, _) = app_probe(StubUpstream::default(), |p| {
        p.base.models = vec![
            catalog_model("p2", "Zeta", "m2", "z-model", "Zed", None),
            catalog_model(
                "p1",
                "MockSDK",
                "m1",
                "mock-model",
                "Mock Model",
                Some(1_700_000_000),
            ),
        ];
    });
    let (s, b) = get_with(app, "/v1/models", &[("authorization", "Bearer tok")]).await;
    assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    assert_eq!(v["object"], "list");
    assert_eq!(
        v["data"][0],
        serde_json::json!({
            "id": "MockSDK/mock-model",
            "object": "model",
            "created": 1_700_000_000,
            "owned_by": "MockSDK",
            "display_name": "Mock Model",
            "type": "model",
        })
    );
    assert_eq!(v["data"][1]["id"], "Zeta/z-model");
    assert_eq!(v["data"][1]["created"], 0); // no created_at → 0
}

#[tokio::test]
async fn models_are_scoped_to_the_key_owner_and_allow_list() {
    let (app, probe) = app_probe(StubUpstream::default(), |p| {
        let ctx = p.base.ctx.as_mut().unwrap();
        ctx.org_id = Some("org-1".into());
        ctx.model_permissions = vec![gateway::providers::ModelPermission {
            provider_id: Some("p1".into()),
            model_id: None,
            enabled: true,
            ..Default::default()
        }];
        p.base.models = vec![
            catalog_model("p1", "A", "m1", "a-model", "A", None),
            catalog_model("p2", "B", "m2", "b-model", "B", None),
        ];
    });
    let (s, b) = get_with(app, "/v1/models", &[("x-api-key", "tok")]).await;
    assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    let data = v["data"].as_array().unwrap();
    assert_eq!(data.len(), 1, "allow-list filters the listing");
    assert_eq!(data[0]["id"], "A/a-model");
    // Owner scope: the key's user + its OWN org only.
    let calls = probe.base.list_calls.lock().await;
    assert_eq!(calls[0].user_id, "u1");
    assert_eq!(calls[0].org_ids, vec!["org-1".to_string()]);
}

#[tokio::test]
async fn models_requires_a_key_and_surfaces_listing_failure() {
    // No credential → same 401 as every key-authenticated route.
    let (app, _) = app_probe(StubUpstream::default(), |_| {});
    let (s, b) = get_with(app, "/v1/models", &[]).await;
    assert_eq!(s, StatusCode::UNAUTHORIZED);
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    assert_eq!(v["error"]["message"], "missing API key");
    // Policy half applies too: a disabled key is 403, not a listing.
    let (app, _) = app_probe(StubUpstream::default(), |p| {
        p.base.ctx.as_mut().unwrap().enabled = false;
    });
    let (s, b) = get_with(app, "/v1/models", &[("authorization", "Bearer tok")]).await;
    assert_eq!(s, StatusCode::FORBIDDEN);
    assert!(String::from_utf8_lossy(&b).contains("API key is disabled"));
    // Listing dependency missing → 503, never an invented empty list.
    let (app, _) = app_probe(StubUpstream::default(), |p| {
        p.base.models_error = Some(gateway::error::AppError::new(
            gateway::error::ErrorCode::ModelUnavailable,
            503,
            "model listing unavailable",
        ));
    });
    let (s, b) = get_with(app, "/v1/models", &[("authorization", "Bearer tok")]).await;
    assert_eq!(s, StatusCode::SERVICE_UNAVAILABLE);
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    assert_eq!(v["error"]["code"], "MODEL_UNAVAILABLE");
}

#[tokio::test]
async fn stored_outcomes_carry_cost_and_labels_for_either_edge() {
    // Python `_stored_chat_outcome` (`public_gateway/idempotency.py:86-120`)
    // always writes kind/text/usage/total/cost/tool_calls/finish_reason/
    // estimated/model_identifier/endpoint/provider_label/model_label, so
    // either edge can rebuild a replay from the winner's row (cross-edge
    // Valkey). Both Rust terminal paths must store the same key set.
    use gateway::store::Cache;
    for (stream, key) in [(false, "outcome-ns"), (true, "outcome-stream")] {
        let cache = MemoryCache::new();
        let mut ports = TestPorts {
            invoke: StubUpstream::with_chunks(chunks()),
            ..Default::default()
        };
        ports.base.ctx = Some(key_ctx());
        ports.base.entry = Some(row_entry());
        ports.base.credential_ref = Some(gateway::upstream::CredentialRef {
            reference: "vault:s3-cred:test".into(),
            expires_at: Some("2026-11-27T00:00:00+00:00".into()),
        });
        let app = gateway::routes::app(std::sync::Arc::new(gateway::routes::AppState {
            cache: cache.clone(),
            deps: ports,
            breakers: gateway::breaker::Breakers::new(),
            config: std::sync::Arc::new(test_settings()),
        }));
        let (s, _, _) = post_json(
            app,
            "/v1/chat/completions",
            chat_body("default/m", stream),
            &[("authorization", "Bearer tok"), ("idempotency-key", key)],
        )
        .await;
        assert_eq!(s, StatusCode::OK, "stream={stream}");
        let rec = cache
            .get(&format!("tollma:idem:k1:{key}"))
            .await
            .expect("claim recorded");
        let v: serde_json::Value = serde_json::from_str(&rec).unwrap();
        assert_eq!(v["status"], "completed", "stream={stream}: {v}");
        let o = &v["outcome"];
        for k in [
            "kind",
            "text",
            "usage",
            "total",
            "cost",
            "tool_calls",
            "finish_reason",
            "estimated",
            "model_identifier",
            "endpoint",
            "provider_label",
            "model_label",
        ] {
            assert!(o.get(k).is_some(), "stream={stream}: missing key {k}: {o}");
        }
        assert_eq!(o["kind"], "chat", "stream={stream}");
        assert_eq!(o["text"], "Hello world", "stream={stream}");
        assert_eq!(o["total"], 15, "stream={stream}");
        assert_eq!(o["model_label"], "default/m", "stream={stream}");
        for k in ["input", "output", "total"] {
            assert!(o["cost"][k].is_string(), "stream={stream}: cost.{k}: {o}");
        }
    }
}

#[tokio::test]
async fn disconnect_refunds_one_cancelled_hold_without_duplicate_projection() {
    // Dropping the SSE body before output/usage releases the hold once via
    // canonical refund(reason=cancel, projection=api_request_logs); no separate
    // cancelled ledger append exists anymore.
    use gateway::routes::AppState;
    use std::sync::Arc;
    let cache = MemoryCache::new();
    let mut ports = TestPorts {
        invoke: StubUpstream::with_chunks(chunks()),
        ..Default::default()
    };
    ports.base.ctx = Some(key_ctx());
    ports.base.entry = Some(row_entry());
    ports.base.credential_ref = Some(gateway::upstream::CredentialRef {
        reference: "vault:s3-cred:test".into(),
        expires_at: Some("2026-11-27T00:00:00+00:00".into()),
    });
    let accounting_calls = ports.base.accounting_calls.clone();
    let app = gateway::routes::app(Arc::new(AppState {
        cache,
        deps: ports,
        breakers: gateway::breaker::Breakers::new(),
        config: Arc::new(test_settings()),
    }));
    let req = Request::builder()
        .method("POST")
        .uri("/v1/chat/completions")
        .header(header::CONTENT_TYPE, "application/json")
        .header("authorization", "Bearer tok")
        .body(Body::from(
            serde_json::to_vec(&chat_body("default/m", true)).unwrap(),
        ))
        .unwrap();
    let resp = app.oneshot(req).await.unwrap();
    assert_eq!(resp.status(), StatusCode::OK);
    drop(resp.into_body()); // dropped before its first poll: no output/usage
    for _ in 0..500 {
        if accounting_calls
            .lock()
            .await
            .iter()
            .any(|(op, _)| op == "refund")
        {
            break;
        }
        tokio::time::sleep(std::time::Duration::from_millis(1)).await;
    }
    let calls = accounting_calls.lock().await.clone();
    assert_eq!(calls.iter().filter(|(op, _)| op == "refund").count(), 1);
    assert_eq!(calls.iter().filter(|(op, _)| op == "finalize").count(), 0);
    let (_, refund) = calls.iter().find(|(op, _)| op == "refund").unwrap();
    assert_eq!(refund["reason"], "cancel");
    assert_eq!(refund["projection"], "api_request_logs");
    assert_eq!(refund["error_code"], serde_json::Value::Null);
}

#[tokio::test]
async fn stream_success_finalizes_once_without_cancelled_duplicate() {
    let (app, probe) = app_probe(StubUpstream::with_chunks(chunks()), |_| {});
    let (s, _, _) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", true),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::OK);
    tokio::time::sleep(std::time::Duration::from_millis(50)).await;
    let calls = probe.base.accounting_calls.lock().await.clone();
    assert_eq!(calls.iter().filter(|(op, _)| op == "finalize").count(), 1);
    assert_eq!(calls.iter().filter(|(op, _)| op == "refund").count(), 0);
    let (_, fin) = calls.iter().find(|(op, _)| op == "finalize").unwrap();
    assert_eq!(fin["status"], "success");
    assert_eq!(fin["is_streaming"], true);
    assert_eq!(fin["projection"], "api_request_logs");
}

#[tokio::test]
async fn mid_stream_error_finalizes_partial_estimated_consumption() {
    // Mid-stream provider failure after delivered text bills partial
    // consumption with finalize(partial) using the estimate fallback — not a
    // zero-usage refund.
    let invoke = StubUpstream {
        chunks: chunks(),
        error_after_chunks: Some(1),
        ..Default::default()
    };
    let (app, probe) = app_probe(invoke, |_| {});
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", true),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::OK);
    let text = String::from_utf8_lossy(&b).into_owned();
    assert!(text.contains("MODEL_UNAVAILABLE"), "{text}");
    let calls = probe.base.accounting_calls.lock().await.clone();
    assert_eq!(calls.iter().filter(|(op, _)| op == "refund").count(), 0);
    let (_, fin) = calls
        .iter()
        .find(|(op, _)| op == "finalize")
        .expect("partial finalize recorded");
    assert_eq!(fin["status"], "partial");
    assert_eq!(fin["error_code"], "MODEL_UNAVAILABLE");
    assert_eq!(fin["usage_estimated"], true);
    assert!(fin["total_tokens"].as_i64().unwrap() > 0);
    assert!(fin["total_cost_usd"].is_string());
    assert_eq!(fin["projection"], "api_request_logs");
    assert_eq!(fin["is_streaming"], true);
}

#[tokio::test]
async fn mid_stream_error_with_provider_usage_bills_actual() {
    let invoke = StubUpstream {
        chunks: vec![ProviderStreamChunk {
            delta: "Hi".into(),
            prompt_tokens: Some(10),
            completion_tokens: Some(5),
            total_tokens: Some(15),
            ..Default::default()
        }],
        error_after_chunks: Some(1),
        ..Default::default()
    };
    let (app, probe) = app_probe(invoke, |_| {});
    let (s, _, _) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", true),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::OK);
    let calls = probe.base.accounting_calls.lock().await.clone();
    let (_, fin) = calls
        .iter()
        .find(|(op, _)| op == "finalize")
        .expect("finalize recorded");
    assert_eq!(fin["status"], "partial");
    assert_eq!(fin["usage_estimated"], false);
    assert_eq!(fin["prompt_tokens"], 10);
    assert_eq!(fin["completion_tokens"], 5);
    assert_eq!(fin["total_tokens"], 15);
}

#[tokio::test]
async fn rate_limits_never_enforce_money_and_reserve_denial_releases_on_rate_block() {
    // Money caps live in canonical accounting: a tiny policy cap does not
    // deny when accounting reserve allows.
    let app = app_with(StubUpstream::with_chunks(chunks()), |p| {
        p.base.ctx.as_mut().unwrap().policy.max_budget_usd =
            Some(rust_decimal::Decimal::from_str("0.000001").unwrap());
        p.base.ctx.as_mut().unwrap().policy.rpm = Some(100);
    });
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));

    // Operational rpm=0 denies 429 after reserve and refunds the hold; the
    // provider is never invoked.
    let invoke = StubUpstream::with_chunks(chunks());
    let calls = invoke.calls.clone();
    let (app, probe) = app_probe(invoke, |p| {
        p.base.ctx.as_mut().unwrap().policy.rpm = Some(0);
    });
    let (s, h, _) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::TOO_MANY_REQUESTS);
    assert!(h.contains_key(header::RETRY_AFTER));
    assert_eq!(
        calls.lock().await.len(),
        0,
        "no provider I/O on rate denial"
    );
    let acct = probe.base.accounting_calls.lock().await.clone();
    assert_eq!(acct.iter().filter(|(op, _)| op == "reserve").count(), 1);
    assert_eq!(acct.iter().filter(|(op, _)| op == "refund").count(), 1);
    assert_eq!(
        acct.iter().find(|(op, _)| op == "refund").unwrap().1["projection"],
        "none"
    );
}

#[tokio::test]
async fn guardrail_block_refunds_the_reserved_hold() {
    let (app, probe) = app_probe(StubUpstream::with_chunks(chunks()), |p| {
        p.base.policies = vec![PolicyView {
            name: "pii-block".into(),
            enforcement: "block".into(),
            failure_action: "allow".into(),
            stage: "pre".into(),
            severity: "high".into(),
            delivery_mode: "".into(),
            categories: Some(vec!["pii".into()]),
        }];
    });
    let (s, _, _) = post_json(
        app,
        "/v1/chat/completions",
        serde_json::json!({
            "model": "default/m",
            "messages": [{"role": "user", "content": "mail me at a@b.com"}],
        }),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::FORBIDDEN);
    let calls = probe.base.accounting_calls.lock().await.clone();
    assert_eq!(calls.iter().filter(|(op, _)| op == "reserve").count(), 1);
    assert_eq!(calls.iter().filter(|(op, _)| op == "refund").count(), 1);
    assert_eq!(calls.iter().filter(|(op, _)| op == "finalize").count(), 0);
    let refund = &calls.iter().find(|(op, _)| op == "refund").unwrap().1;
    assert_eq!(refund["projection"], "none");
}

#[tokio::test]
async fn edge_security_headers_match_gateway_variant() {
    // `api/middleware.py:58-79` with the gateway constants: always-on headers
    // on every response; CSP only on /api/ + /v1/; no HSTS outside prod.
    let app = app_with(StubUpstream::with_chunks(chunks()), |_| {});
    let (s, h, _) = get_headers(app.clone(), "/health", &[]).await;
    assert_eq!(s, StatusCode::OK);
    assert_eq!(h.get("x-content-type-options").unwrap(), "nosniff");
    assert_eq!(h.get("x-frame-options").unwrap(), "DENY");
    assert_eq!(h.get("referrer-policy").unwrap(), "no-referrer");
    assert_eq!(
        h.get("permissions-policy").unwrap(),
        "camera=(), microphone=(), geolocation()"
    );
    assert!(!h.contains_key("strict-transport-security"));
    assert!(!h.contains_key("content-security-policy"));
    // API path (even a 401): the same always-on set plus CSP.
    let (s, h, _) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[],
    )
    .await;
    assert_eq!(s, StatusCode::UNAUTHORIZED);
    assert_eq!(h.get("x-content-type-options").unwrap(), "nosniff");
    assert_eq!(
        h.get("content-security-policy").unwrap(),
        "default-src 'none'; frame-ancestors 'none'"
    );
    assert!(!h.contains_key("strict-transport-security"));
}

#[tokio::test]
async fn edge_hsts_only_in_prod() {
    // `middleware.py:73-74`: the gateway HSTS value spells `includeSubdomains`
    // and is prod-only (exact match).
    let mut settings = test_settings();
    settings.environment = "prod".into();
    let mut ports = TestPorts {
        invoke: StubUpstream::default(),
        ..Default::default()
    };
    ports.base.ctx = Some(key_ctx());
    let app = gateway::routes::app(std::sync::Arc::new(AppState {
        cache: MemoryCache::new(),
        deps: ports,
        breakers: gateway::breaker::Breakers::new(),
        config: std::sync::Arc::new(settings),
    }));
    let (s, h, _) = get_headers(app, "/health", &[]).await;
    assert_eq!(s, StatusCode::OK);
    assert_eq!(
        h.get("strict-transport-security").unwrap(),
        "max-age=31536000; includeSubdomains"
    );
}

#[tokio::test]
async fn edge_cors_echoes_allowlisted_origins_and_answers_preflight() {
    // Gateway CORS (`apps/gateway_app/main.py:111-119`): explicit-allowlist
    // echo + credentials; preflights short-circuit 200 with max-age.
    let app = app_with(StubUpstream::with_chunks(chunks()), |_| {});
    // Simple request with an allowlisted origin.
    let (s, h, _) = get_headers(
        app.clone(),
        "/health",
        &[("origin", "http://localhost:3000")],
    )
    .await;
    assert_eq!(s, StatusCode::OK);
    assert_eq!(
        h.get("access-control-allow-origin").unwrap(),
        "http://localhost:3000"
    );
    assert_eq!(h.get("access-control-allow-credentials").unwrap(), "true");
    assert!(
        h.get("vary").unwrap().to_str().unwrap().contains("Origin"),
        "Vary must include Origin"
    );
    // No gateway expose-headers (monolith-only surface).
    assert!(!h.contains_key("access-control-expose-headers"));
    // Disallowed origin: no CORS headers at all.
    let (_, h, _) = get_headers(app.clone(), "/health", &[("origin", "http://evil.example")]).await;
    assert!(!h.contains_key("access-control-allow-origin"));
    // No origin: no CORS headers.
    let (_, h, _) = get_headers(app.clone(), "/health", &[]).await;
    assert!(!h.contains_key("access-control-allow-origin"));
    // Preflight: short-circuits 200 with echo + max-age + security headers.
    let preflight = Request::builder()
        .method("OPTIONS")
        .uri("/v1/chat/completions")
        .header("origin", "http://localhost:3000")
        .header("access-control-request-method", "POST")
        .header(
            "access-control-request-headers",
            "authorization, content-type",
        )
        .body(Body::empty())
        .unwrap();
    let resp = app.oneshot(preflight).await.unwrap();
    assert_eq!(resp.status(), StatusCode::OK);
    let h = resp.headers();
    assert_eq!(
        h.get("access-control-allow-origin").unwrap(),
        "http://localhost:3000"
    );
    assert_eq!(h.get("access-control-allow-methods").unwrap(), "POST");
    assert_eq!(
        h.get("access-control-allow-headers").unwrap(),
        "authorization, content-type"
    );
    assert_eq!(h.get("access-control-max-age").unwrap(), "86400");
    // The short-circuit still passes through the security layer.
    assert_eq!(h.get("x-content-type-options").unwrap(), "nosniff");
    assert_eq!(
        h.get("content-security-policy").unwrap(),
        "default-src 'none'; frame-ancestors 'none'"
    );
}

async fn recorded_provider_call(
    model: &str,
    provider_type: Option<&str>,
    deadline_ms: Option<&str>,
    stream: bool,
) -> (f64, u64) {
    let invoke = StubUpstream::with_chunks(chunks());
    let timeouts = invoke.timeouts.clone();
    let calls = invoke.calls.clone();
    let app = app_with(invoke, |p| {
        p.base.entry.as_mut().unwrap().provider_type = provider_type.map(str::to_string);
    });
    let mut headers = vec![("authorization", "Bearer tok")];
    if let Some(deadline) = deadline_ms {
        headers.push(("x-deadline-ms", deadline));
    }
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body(model, stream),
        &headers,
    )
    .await;
    assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));
    let recorded = timeouts.lock().await.clone();
    assert_eq!(recorded.len(), 1, "one upstream call");
    let sent_deadline_ms = calls.lock().await[0].deadline_ms;
    (recorded[0], sent_deadline_ms)
}

#[tokio::test]
async fn provider_family_timeout_resolution_and_deadline_clamp() {
    // No inbound X-Deadline-Ms: the resolved provider family timeout governs
    // the invoke (never truncated to the configured 120s default), and the
    // outgoing deadline_ms mirrors the effective timeout for body/header and
    // the stream read budget.
    for (model, provider_type, stream, expected) in [
        ("gemini/m", Some("GEMINI"), false, 180.0),
        ("vertex_ai/m", Some("VERTEX_AI"), true, 180.0),
        ("bedrock_converse/m", Some("BEDROCK_CONVERSE"), false, 300.0),
        (
            "anthropic_messages/m",
            Some("ANTHROPIC_MESSAGES"),
            false,
            120.0,
        ),
    ] {
        let (got, sent_deadline_ms) =
            recorded_provider_call(model, provider_type, None, stream).await;
        assert!(
            (got - expected).abs() < 1.0,
            "{model} ({provider_type:?}) timeout {got}, expected {expected}"
        );
        assert_eq!(
            sent_deadline_ms,
            (expected * 1000.0) as u64,
            "{model} outgoing deadline_ms must match effective timeout"
        );
    }
    // An explicit deadline longer than the family cap still stops at the cap.
    let (got, deadline_ms) =
        recorded_provider_call("gemini/m", Some("GEMINI"), Some("600000"), false).await;
    assert!(
        (got - 180.0).abs() < 1.0,
        "explicit 600s must still cap at Gemini 180s, got {got}"
    );
    assert_eq!(deadline_ms, 180_000);
    // Without a catalog provider_type, the model identifier hint resolves the
    // family; unknown inputs keep the 120s fallback.
    let (hinted, hinted_deadline) =
        recorded_provider_call("bedrock_converse/m", None, None, false).await;
    assert!((hinted - 300.0).abs() < 1.0, "hint fallback: {hinted}");
    assert_eq!(hinted_deadline, 300_000);
    let (unknown, _) = recorded_provider_call("mystery/m", None, None, false).await;
    assert!((unknown - 120.0).abs() < 1.0, "unknown fallback: {unknown}");
    // A caller-explicit deadline clamps the family timeout — including an
    // explicit 120s deadline that equals the configured default.
    let (clamped, clamped_deadline) =
        recorded_provider_call("gemini/m", Some("GEMINI"), Some("5000"), false).await;
    assert!(
        clamped > 4.5 && clamped <= 5.0,
        "deadline must clamp Gemini 180s to ~5s, got {clamped}"
    );
    assert!(
        clamped_deadline <= 5_000 && clamped_deadline > 4_500,
        "explicit deadline must also clamp outgoing deadline_ms, got {clamped_deadline}"
    );
    let (explicit_default, explicit_deadline) =
        recorded_provider_call("gemini/m", Some("GEMINI"), Some("120000"), false).await;
    assert!(
        explicit_default > 119.0 && explicit_default <= 120.0,
        "explicit 120s deadline must clamp Gemini 180s, got {explicit_default}"
    );
    assert!(
        explicit_deadline <= 120_000 && explicit_deadline > 119_000,
        "explicit 120s deadline must clamp outgoing deadline_ms, got {explicit_deadline}"
    );
}

#[tokio::test]
async fn request_id_is_validated_propagated_and_echoed_consistently() {
    let id = "client-Req_01.A-B:C";
    let (app, probe) = app_probe(StubUpstream::with_chunks(chunks()), |_| {});
    let (s, h, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok"), ("x-request-id", id)],
    )
    .await;
    assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));
    assert_eq!(h.get("x-request-id").unwrap(), id);
    let calls = probe.base.accounting_calls.lock().await.clone();
    let (_, fin) = calls
        .iter()
        .find(|(op, _)| op == "finalize")
        .expect("canonical finalize recorded");
    assert_eq!(
        fin["request_id"], id,
        "accounting request id matches propagated id"
    );
    let entry_ids = probe.base.entry_request_ids.lock().await.clone();
    assert!(!entry_ids.is_empty());
    assert!(
        entry_ids.iter().all(|v| v == id),
        "model-entry must propagate the ingress id, got {entry_ids:?}"
    );

    // /v1/models propagates the ingress id to model-list too.
    let (app, probe) = app_probe(StubUpstream::default(), |p| {
        p.base.models = vec![catalog_model(
            "p1", "Prov", "m1", "model-a", "Model A", None,
        )];
    });
    let (s, h, b) = get_headers(
        app,
        "/v1/models",
        &[
            ("authorization", "Bearer tok"),
            ("x-request-id", "list-req-9"),
        ],
    )
    .await;
    assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));
    assert_eq!(h.get("x-request-id").unwrap(), "list-req-9");
    assert_eq!(
        probe.base.list_request_ids.lock().await.clone(),
        vec!["list-req-9".to_string()]
    );

    // Invalid (space/unsupported char) and overlong ids are regenerated; the
    // response echo, ledger, and downstream calls all share the new id.
    for bad in ["has spaces", &"a".repeat(200)] {
        let (app, probe) = app_probe(StubUpstream::with_chunks(chunks()), |_| {});
        let (s, h, b) = post_json(
            app,
            "/v1/chat/completions",
            chat_body("default/m", false),
            &[("authorization", "Bearer tok"), ("x-request-id", bad)],
        )
        .await;
        assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));
        let echoed = h.get("x-request-id").unwrap().to_str().unwrap().to_string();
        assert_eq!(echoed.len(), 32, "bad id regenerated: {bad:?}");
        assert!(echoed.bytes().all(|c| c.is_ascii_hexdigit()));
        let calls = probe.base.accounting_calls.lock().await.clone();
        let (_, fin) = calls
            .iter()
            .find(|(op, _)| op == "finalize")
            .expect("canonical finalize recorded");
        assert_eq!(fin["request_id"], echoed.as_str());
        let entry_ids = probe.base.entry_request_ids.lock().await.clone();
        assert!(!entry_ids.is_empty());
        assert!(
            entry_ids.iter().all(|v| v == &echoed),
            "downstream id must match regenerated echo: {entry_ids:?} vs {echoed}"
        );
    }
}

#[tokio::test]
async fn readiness_hides_internal_transport_details() {
    let mut settings = test_settings();
    let base = "http://user:secret@127.0.0.1:1/internal?token=sk-leak12345678";
    settings.invoke_base_url = base.into();
    settings.broker_base_url = base.into();
    settings.catalog_base_url = base.into();
    let ports = TestPorts {
        invoke: StubUpstream::default(),
        ..Default::default()
    };
    let app = gateway::routes::app(std::sync::Arc::new(AppState {
        cache: MemoryCache::new(),
        deps: ports,
        breakers: gateway::breaker::Breakers::new(),
        config: std::sync::Arc::new(settings),
    }));
    let (s, b) = get(app, "/health/ready").await;
    assert_eq!(s, StatusCode::SERVICE_UNAVAILABLE);
    let text = String::from_utf8_lossy(&b);
    for leak in ["127.0.0.1", "secret", "http", "sk-leak"] {
        assert!(
            !text.contains(leak),
            "internal detail leaked ({leak}): {text}"
        );
    }
    let v: serde_json::Value = serde_json::from_slice(&b).unwrap();
    for key in ["invoke", "broker", "catalog"] {
        assert_eq!(v[key]["status"], "unreachable");
        assert!(
            v[key]["detail"].is_null(),
            "{key} detail must be null, got {}",
            v[key]["detail"]
        );
    }
}

#[tokio::test]
async fn provider_error_wire_message_is_sanitized() {
    let invoke = StubUpstream {
        error: Some(
            "upstream failed Authorization: Bearer super-secret-token api_key=sk-live-WIRE123456"
                .into(),
        ),
        ..Default::default()
    };
    let app = app_with(invoke, |_| {});
    let (s, _, b) = post_json(
        app,
        "/v1/chat/completions",
        chat_body("default/m", false),
        &[("authorization", "Bearer tok")],
    )
    .await;
    assert_eq!(s, StatusCode::BAD_GATEWAY);
    let text = String::from_utf8_lossy(&b);
    assert!(!text.contains("super-secret-token"), "{text}");
    assert!(!text.contains("sk-live-WIRE123456"), "{text}");
    assert!(text.contains("[redacted]"), "{text}");
}
