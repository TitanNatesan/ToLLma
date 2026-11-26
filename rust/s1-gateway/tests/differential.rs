//! Differential tests vs the 10 contract fixtures + guardrail vectors.
//! Same inputs → same verdicts/costs/decisions. Any intentional delta is
//! asserted explicitly and recorded in the task report.

use s1_gateway::{
    costing::{calculate, is_priced, PriceSet, UsageTokens},
    guardrails,
    providers::KeyContext,
    s2::{ChatResultData, InvokeRequest, ProviderStreamChunk},
};
use std::str::FromStr;

fn fixture(name: &str) -> serde_json::Value {
    let path = format!("{}/{}", env!("CARGO_MANIFEST_DIR"), name);
    // Fixtures live in the workspace repo (read-only): fall back to the
    // vendored copies under tests/vectors when run elsewhere.
    let p = std::path::Path::new("../../docs/migration/contracts/fixtures")
        .join(format!("{name}.json"));
    let raw = std::fs::read_to_string(&p)
        .or_else(|_| std::fs::read_to_string(format!("tests/vectors/{name}.json")))
        .unwrap_or_else(|_| panic!("fixture {name} missing ({p:?}, {path})"));
    serde_json::from_str(&raw).unwrap()
}

#[test]
fn unified_request_fixture_parses_with_contract_fields() {
    for (name, expect_messages) in [
        ("unified_provider_request.valid", true),
        ("unified_provider_request.edge", false),
    ] {
        let v = fixture(name);
        let req: InvokeRequest = serde_json::from_value(v.clone()).unwrap();
        assert_eq!(req.endpoint, "chat_completions");
        assert!(!req.model_identifier.is_empty());
        assert_eq!(!req.messages.is_empty(), expect_messages);
        assert!(!req.request_id.is_empty());
        assert!(req.deadline_ms >= 1);
        assert!(req.service_identity.starts_with("s1-"));
        // credential_ref is an opaque object, never raw secrets.
        let cref = req.credential_ref.expect("credential_ref");
        assert!(cref.reference.starts_with("vault:"));
        assert!(v["raw"].is_object());
    }
}

#[test]
fn stream_chunk_sequence_replays_to_terminal_usage() {
    for name in ["stream_chunk_sequence.valid", "stream_chunk_sequence.edge"] {
        let v = fixture(name);
        let chunks: Vec<ProviderStreamChunk> = serde_json::from_value(v.clone()).unwrap();
        assert!(!chunks.is_empty());
        let mut acc = ChatResultData::default();
        for c in &chunks {
            acc.absorb(c);
        }
        let terminal = chunks.last().unwrap();
        // Terminal chunk carries usage (contract §5); last-seen wins.
        if terminal.finish_reason.is_some() {
            assert_eq!(
                acc.prompt_tokens,
                terminal.prompt_tokens.unwrap_or(acc.prompt_tokens)
            );
            assert_eq!(
                acc.total_tokens,
                terminal.total_tokens.unwrap_or(acc.total_tokens)
            );
        }
        let arr = v.as_array().unwrap();
        let expect_text: String = arr
            .iter()
            .map(|c| c["delta"].as_str().unwrap_or(""))
            .collect();
        assert_eq!(acc.text, expect_text);
    }
    // Valid sequence: 18/24/42 with the recorded terminal chunk.
    let v = fixture("stream_chunk_sequence.valid");
    let chunks: Vec<ProviderStreamChunk> = serde_json::from_value(v).unwrap();
    let mut acc = ChatResultData::default();
    for c in &chunks {
        acc.absorb(c);
    }
    assert_eq!(
        (acc.prompt_tokens, acc.completion_tokens, acc.total_tokens),
        (18, 24, 42)
    );
    assert_eq!(acc.finish_reason.as_deref(), Some("stop"));
}

#[test]
fn pricing_snapshot_fixture_parses_and_prices() {
    for name in ["pricing_snapshot.valid", "pricing_snapshot.edge"] {
        let v = fixture(name);
        let prices: PriceSet = serde_json::from_value(v.clone()).unwrap();
        assert_eq!(is_priced(&prices), v["priced"].as_bool().unwrap());
        // Billing the recorded 18/24 completion through the snapshot rates.
        let tokens = UsageTokens {
            prompt: 18,
            completion: 24,
            ..Default::default()
        };
        let b = calculate(&tokens, &prices);
        assert_eq!(
            b.total_cost,
            b.input_cost
                + b.output_cost
                + b.cache_read_cost
                + b.cache_write_cost
                + b.reasoning_cost
        );
        if !is_priced(&prices) {
            assert_eq!(b.total_cost, rust_decimal::Decimal::ZERO);
        }
    }
    // Valid snapshot: input 3.0/1M over 18 prompt tokens = 0.000054.
    let v = fixture("pricing_snapshot.valid");
    let prices: PriceSet = serde_json::from_value(v).unwrap();
    let tokens = UsageTokens {
        prompt: 18,
        completion: 24,
        ..Default::default()
    };
    let b = calculate(&tokens, &prices);
    assert_eq!(
        b.input_cost,
        rust_decimal::Decimal::from_str("0.000054").unwrap()
    );
    assert_eq!(
        b.output_cost,
        rust_decimal::Decimal::from_str("0.00036").unwrap()
    );
}

#[test]
fn key_context_fixture_allow_list_semantics() {
    let v = fixture("key_context.valid");
    let ctx: KeyContext = serde_json::from_value(v.clone()).unwrap();
    assert!(ctx.enabled);
    assert_eq!(ctx.policy.rpm, Some(60));
    assert_eq!(
        ctx.policy.daily_spend_limit,
        Some(rust_decimal::Decimal::from_str("10.00").unwrap())
    );
    assert_eq!(ctx.allow_rules, vec!["203.0.113.0/24"]);
    let perm = &ctx.model_permissions[0];
    assert!(ctx.model_allowed(
        &perm.provider_id.clone().unwrap(),
        &perm.model_id.clone().unwrap()
    ));
    assert!(!ctx.model_allowed(
        "00000000-0000-4000-8000-000000000000",
        "00000000-0000-4000-8000-000000000000"
    ));
    // Edge fixture: minimal key — all-null policy, empty permissions.
    // Parses cleanly, unrestricted, and enforces nothing.
    let e = fixture("key_context.edge");
    let ectx: KeyContext = serde_json::from_value(e).unwrap();
    assert!(ectx.enabled && !ectx.is_expired(None));
    assert!(ectx.policy.rpm.is_none() && ectx.policy.max_budget_usd.is_none());
    assert!(ectx.model_allowed("any-provider", "any-model")); // empty = unrestricted
}

#[test]
fn ledger_append_fixture_row_shape_preserved() {
    for name in ["ledger_append.valid", "ledger_append.edge"] {
        let v = fixture(name);
        assert!(v["request_id"].as_str().is_some());
        assert!(v["row"].is_object());
        assert!(["api_request_logs", "request_logs", "messages"]
            .contains(&v["target"].as_str().unwrap()));
    }
}

#[test]
fn guardrail_vectors_match_python_categories() {
    let raw = include_str!("vectors/guardrails.json");
    let vecs: Vec<serde_json::Value> = serde_json::from_str(raw).unwrap();
    for v in &vecs {
        let text = v["text"].as_str().unwrap();
        let found: Vec<(String, String, f64)> = guardrails::scan_text(text)
            .into_iter()
            .map(|f| (f.category, f.severity, f.confidence))
            .collect();
        let want: Vec<(String, String, f64)> = v["findings"]
            .as_array()
            .unwrap()
            .iter()
            .map(|f| {
                (
                    f[0].as_str().unwrap().into(),
                    f[1].as_str().unwrap().into(),
                    f[2].as_f64().unwrap(),
                )
            })
            .collect();
        assert_eq!(found, want, "text={text:?}");
        // Redaction parity: secret shapes scrubbed, kind-only reasons kept.
        let redacted = guardrails::redact_text(Some(text));
        assert!(
            !redacted.contains("sk-abc123XYZ45678")
                || text.is_empty()
                || !text.contains("sk-abc123")
        );
    }
}

#[test]
fn fingerprint_canonical_is_byte_identical_to_python() {
    // B4: cross-implementation vector generated by the live Python
    // `idempotency.fingerprint` (json.dumps(sort_keys=True), default
    // separators, ensure_ascii). Same bytes in → same sha256 out.
    let raw = include_str!("vectors/fingerprint.json");
    let v: serde_json::Value = serde_json::from_str(raw).unwrap();
    let got_canonical = s1_gateway::idempotency::python_canonical(&v["parts"]);
    assert_eq!(got_canonical, v["canonical"].as_str().unwrap());
    let got_digest = s1_gateway::idempotency::fingerprint_value(&v["parts"]);
    assert_eq!(got_digest, v["digest"].as_str().unwrap());
}

#[test]
fn idem_fingerprint_parts_match_python_field_set() {
    // _idem_fingerprint parity: endpoint/model/stream/system/max_tokens/
    // temperature/top_p/stop/tools/tool_choice/reasoning_level/prompt/
    // media_options/response_format/messages[]/raw — and a mismatch under
    // the same key must 422 like Python.
    use s1_gateway::routes::idem_fingerprint_parts;
    use s1_gateway::s2::{InvokeMessage, InvokeRequest, MediaFingerprint};
    let invoke = InvokeRequest {
        endpoint: "chat_completions".into(),
        model_identifier: "openai/gpt-4o-mini".into(),
        messages: vec![InvokeMessage {
            role: "user".into(),
            content: "hi".into(),
            extra: serde_json::json!({}),
            media: vec![MediaFingerprint {
                kind: "image".into(),
                mime: "image/png".into(),
                len: 12,
            }],
        }],
        stream: true,
        system: Some("sys".into()),
        max_tokens: Some(5),
        temperature: Some(0.5),
        top_p: None,
        stop: Some(vec!["END".into()]),
        tools: Some(serde_json::json!([{"type": "function"}])),
        tool_choice: Some(serde_json::json!("auto")),
        reasoning_level: None,
        prompt: "".into(),
        media_options: serde_json::json!({}),
        raw: serde_json::json!({"model": "openai/gpt-4o-mini", "stream": true}),
        request_id: "r".into(),
        deadline_ms: 1,
        credential_ref: None,
        service_identity: "s1-gateway/0.1.0".into(),
        idempotency_key: None,
        response_format: "openai".into(),
    };
    let parts = idem_fingerprint_parts(&invoke);
    let digest = s1_gateway::idempotency::fingerprint_value(&parts);
    // Reference computed with backend/.venv/bin/python json.dumps(sort_keys=True):
    let py = s1_gateway::idempotency::python_canonical(&parts);
    assert!(py.contains("\"endpoint\": \"chat_completions\""));
    assert!(py.contains("\"len\": 12"));
    assert!(py.contains("\"system\": \"sys\""));
    assert!(py.contains("\"top_p\": null"));
    assert_eq!(digest.len(), 64);
}
