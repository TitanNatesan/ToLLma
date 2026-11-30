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
    guardrails::PolicyView,
    providers::{KeyContext, KeyPolicy, TestPorts},
    routes::{guardrail_post, ip_allowed, AppState},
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
        evaluator_timeout_ms: 5000,
        internal_service_token: "test-internal".into(),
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
    let state = std::sync::Arc::new(AppState {
        cache: MemoryCache::new(),
        deps: ports,
        breakers: gateway::breaker::Breakers::new(),
        config: std::sync::Arc::new(test_settings()),
    });
    gateway::routes::app(state)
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

#[tokio::test]
async fn health_endpoints() {
    let app = app_with(StubUpstream::default(), |_| {});
    let resp = app
        .clone()
        .oneshot(
            Request::builder()
                .uri("/health/live")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    assert_eq!(resp.status(), StatusCode::OK);
    let resp = app
        .oneshot(
            Request::builder()
                .uri("/health/ready")
                .body(Body::empty())
                .unwrap(),
        )
        .await
        .unwrap();
    // Ready reports (never gates): always 200 with per-dep statuses.
    assert_eq!(resp.status(), StatusCode::OK);
    let body = axum::body::to_bytes(resp.into_body(), 65536).await.unwrap();
    let v: serde_json::Value = serde_json::from_slice(&body).unwrap();
    // Canonical role-noun keys only.
    for k in ["invoke", "broker", "catalog"] {
        assert!(v.get(k).is_some(), "health ready missing key: {k}");
    }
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
        guardrail_post(&policies, "leak sk-abc123XYZ45678"),
        "blocked"
    );
    assert_eq!(guardrail_post(&policies, "hello world"), "allowed");
    assert_eq!(guardrail_post(&[], "anything"), "allowed");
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
    let cache = MemoryCache::new();
    let ledger = ports.base.ledger.clone();
    let state = Arc::new(AppState {
        cache: cache.clone(),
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
    assert!(
        ledger.lock().await.is_empty(),
        "no ledger row on failed append"
    );
    let spent = gateway::limits::current_spend(&cache, &key_ctx(), &chrono::Utc::now()).await;
    assert_eq!(
        spent,
        rust_decimal::Decimal::ZERO,
        "estimate refunded, no settle"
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
    // BUG-6: pre-bytes upstream failure on a stream must mirror the non-stream
    // path — reservation released (0/0 refund) + idempotency claim failed,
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
    let make_app = |cache: MemoryCache| {
        gateway::routes::app(Arc::new(AppState {
            cache,
            deps: failing_ports(),
            breakers: gateway::breaker::Breakers::new(),
            config: Arc::new(test_settings()),
        }))
    };
    let headers = [
        ("authorization", "Bearer tok"),
        ("idempotency-key", "stream-fail-1"),
    ];
    let (s, _, b) = post_json(
        make_app(cache.clone()),
        "/v1/chat/completions",
        chat_body("default/m", true),
        &headers,
    )
    .await;
    // Streams surface provider errors as SSE error frames on 200.
    assert_eq!(s, StatusCode::OK, "{}", String::from_utf8_lossy(&b));
    let text = String::from_utf8_lossy(&b).into_owned();
    assert!(
        text.contains("RATE_LIMITED"),
        "error frame surfaced: {text}"
    );
    // Reservation released: spend back at pre-request zero.
    let spent = gateway::limits::current_spend(&cache, &key_ctx(), &chrono::Utc::now()).await;
    assert_eq!(
        spent,
        rust_decimal::Decimal::ZERO,
        "pre-bytes failure refunds the reservation"
    );
    // Same-key retry must not 409 on a stale in-progress claim: the claim
    // was failed, so the duplicate resolves immediately (422 under the
    // fail-drop fingerprint rule, never a 30s wait into 409).
    let (retry_status, _, b2) = post_json(
        make_app(cache.clone()),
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
    let ledger = ports.base.ledger.clone();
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
    let rows = ledger.lock().await;
    assert_eq!(rows.len(), 1);
    assert_eq!(rows[0].0, "api_request_logs");
    assert_eq!(
        rows[0].2.get("model").and_then(|v| v.as_str()),
        Some("openai/gpt-4o"),
        "ledger model must be the full identifier"
    );
}
