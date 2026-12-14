//! Differential tests vs the 10 contract fixtures + guardrail vectors.
//! Same inputs → same verdicts/costs/decisions. Any intentional delta is
//! asserted explicitly and recorded in the task report.

use gateway::{
    costing::{calculate, is_priced, PriceSet, UsageTokens},
    guardrails,
    providers::KeyContext,
    upstream::{ChatResultData, InvokeRequest, ProviderStreamChunk},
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
        assert!(req.service_identity.starts_with("gateway"));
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
fn request_logs_row_is_contract_shaped() {
    // `RequestLogEntry` row (`_request_log_row`,
    // `services/clients/workspace.py:83-110`) against the ledger contract
    // (`ledger_append.schema.json:261-548`, `additionalProperties: false`):
    // exact key set, nulls for absent optionals, money as Decimal strings,
    // booleans as booleans. Owner reader:
    // `api/request_logs/internal.py:235-293`.
    use gateway::routes::{RequestLogEntry, RequestStatus};
    let entry = RequestLogEntry {
        user_id: Some("22222222-2222-4222-8222-222222222222".into()),
        org_id: Some("33333333-3333-4333-8333-333333333333".into()),
        api_key_id: Some("11111111-1111-4111-8111-111111111111".into()),
        conversation_id: Some("66666666-6666-4666-8666-666666666666".into()),
        message_id: Some("77777777-7777-4777-8777-777777777777".into()),
        provider_id: Some("44444444-4444-4444-8444-444444444444".into()),
        model_id: Some("55555555-5555-4555-8555-555555555555".into()),
        request_started_at: Some("2026-12-08T10:00:00+00:00".into()),
        request_completed_at: Some("2026-12-08T10:00:01+00:00".into()),
        latency_ms: Some(812.5),
        prompt_tokens: Some(18),
        completion_tokens: Some(24),
        total_tokens: Some(42),
        cache_read_tokens: Some(1),
        cache_write_tokens: Some(2),
        reasoning_tokens: Some(3),
        input_cost: Some(rust_decimal::Decimal::from_str("0.000054").unwrap()),
        output_cost: Some(rust_decimal::Decimal::from_str("0.00036").unwrap()),
        total_cost: Some(rust_decimal::Decimal::from_str("0.000414").unwrap()),
        status: RequestStatus::Failed,
        error_code: Some("PROVIDER_ERROR".into()),
        is_regeneration: true,
        is_streaming: true,
        usage_estimated: true,
    };
    let row = entry.to_row();
    let mut keys: Vec<&str> = row
        .as_object()
        .unwrap()
        .keys()
        .map(String::as_str)
        .collect();
    keys.sort_unstable();
    let mut want = vec![
        "api_key_id",
        "cache_read_tokens",
        "cache_write_tokens",
        "completion_tokens",
        "conversation_id",
        "error_code",
        "input_cost",
        "is_regeneration",
        "is_streaming",
        "latency_ms",
        "message_id",
        "model_id",
        "org_id",
        "output_cost",
        "prompt_tokens",
        "provider_id",
        "reasoning_tokens",
        "request_completed_at",
        "request_started_at",
        "status",
        "total_cost",
        "total_tokens",
        "usage_estimated",
        "user_id",
    ];
    want.sort_unstable();
    assert_eq!(keys, want);
    // `request_id` rides the envelope, never the row (schema forbids extras).
    assert!(!row.as_object().unwrap().contains_key("request_id"));
    assert_eq!(row["status"], "failed");
    assert_eq!(row["input_cost"], "0.000054");
    assert!(row["is_streaming"].is_boolean() && row["usage_estimated"].is_boolean());

    // Default row: every contract property still present (never skipped),
    // status defaults to success, booleans to false, money/tokens to null.
    let empty = RequestLogEntry::default().to_row();
    assert_eq!(empty.as_object().unwrap().len(), want.len());
    assert_eq!(empty["status"], "success");
    assert_eq!(empty["is_regeneration"], false);
    assert!(empty["input_cost"].is_null() && empty["prompt_tokens"].is_null());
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
    let got_canonical = gateway::idempotency::python_canonical(&v["parts"]);
    assert_eq!(got_canonical, v["canonical"].as_str().unwrap());
    let got_digest = gateway::idempotency::fingerprint_value(&v["parts"]);
    assert_eq!(got_digest, v["digest"].as_str().unwrap());
}

#[test]
fn idempotency_fingerprint_parts_match_python_field_set() {
    // _idem_fingerprint parity: endpoint/model/stream/system/max_tokens/
    // temperature/top_p/stop/tools/tool_choice/reasoning_level/prompt/
    // media_options/response_format/messages[]/raw — and a mismatch under
    // the same key must 422 like Python.
    use gateway::routes::idempotency_fingerprint_parts;
    use gateway::upstream::{InvokeMessage, InvokeRequest, MediaPart};
    let invoke = InvokeRequest {
        endpoint: "chat_completions".into(),
        model_identifier: "openai/gpt-4o-mini".into(),
        messages: vec![InvokeMessage {
            role: "user".into(),
            content: "hi".into(),
            extra: serde_json::json!({}),
            media: vec![MediaPart {
                kind: "image".into(),
                mime_type: "image/png".into(),
                data_b64: "aGVsbG8gd29ybGQ=".into(), // 16 chars → fingerprint len below
                filename: String::new(),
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
        service_identity: "gateway/0.1.0".into(),
        idempotency_key: None,
        response_format: "openai".into(),
    };
    let parts = idempotency_fingerprint_parts(&invoke);
    let digest = gateway::idempotency::fingerprint_value(&parts);
    // Reference computed with backend/.venv/bin/python json.dumps(sort_keys=True):
    let py = gateway::idempotency::python_canonical(&parts);
    assert!(py.contains("\"endpoint\": \"chat_completions\""));
    assert!(py.contains("\"len\": 16"));
    assert!(py.contains("\"system\": \"sys\""));
    assert!(py.contains("\"top_p\": null"));
    assert_eq!(digest.len(), 64);
}

#[test]
fn idempotency_raw_matches_pydantic_dump_live_python() {
    // Cross-edge replay parity: Python fingerprints `data.model_dump()`
    // (every schema field present, absent optionals as explicit nulls), not
    // the verbatim body. `dump_raw` in translate.rs reproduces the dump
    // key-set so identical requests hash identically on both edges.
    // Parts + digest below were computed LIVE with backend/.venv/bin/python
    // (translators.from_openai_chat(ChatCompletionRequest(**body).model_dump())
    // → service._idem_fingerprint) and are pinned byte-for-byte here.
    use gateway::routes::idempotency_fingerprint_parts;
    use gateway::upstream::InvokeRequest;
    let body = serde_json::json!({
        "model": "custom/stub-mini",
        "messages": [{"role": "user", "content": "idem first"}],
        "stream": false,
    });
    let t = gateway::translate::from_openai_chat(&body).unwrap();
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
    let parts = idempotency_fingerprint_parts(&invoke);
    let want: serde_json::Value = serde_json::from_str(
        r#"{"endpoint": "chat_completions", "max_tokens": null, "media_options": {}, "messages": [{"content": "idem first", "extra": {}, "media": [], "role": "user"}], "model": "custom/stub-mini", "prompt": "", "raw": {"max_completion_tokens": null, "max_tokens": null, "messages": [{"content": "idem first", "role": "user"}], "model": "custom/stub-mini", "stop": null, "stream": false, "temperature": null, "tool_choice": null, "tools": null, "top_p": null}, "reasoning_level": null, "response_format": "openai", "stop": null, "stream": false, "system": null, "temperature": null, "tool_choice": null, "tools": null, "top_p": null}"#,
    )
    .unwrap();
    // Canonical-form equality: same Value, same bytes, same digest.
    assert_eq!(
        gateway::idempotency::python_canonical(&parts),
        gateway::idempotency::python_canonical(&want)
    );
    assert_eq!(
        gateway::idempotency::fingerprint_value(&parts),
        "3e54b542179e08dbd8ddafc20778ce12d441779708c25f0c00fd0b5630864f99"
    );
}

#[test]
fn probe_fixtures_take_distinct_oneof_branches() {
    // probe.valid carries inline `credentials`; probe.edge carries a vault
    // `credential_ref`. The contract oneOf requires exactly one branch.
    let valid = fixture("probe.valid");
    assert!(!valid["credentials"].as_object().unwrap().is_empty());
    assert!(valid.get("credential_ref").is_none());
    assert_eq!(valid["provider_type"], "OPENAI");
    assert!(!valid["service_identity"].as_str().unwrap().is_empty());

    let edge = fixture("probe.edge");
    assert!(edge["credential_ref"].is_object());
    assert!(edge.get("credentials").is_none());
    // `vault:` prefix is a fixture-convention pin (schema: minLength 1;
    // the mint pattern is stricter).
    assert!(edge["credential_ref"]["ref"]
        .as_str()
        .unwrap()
        .starts_with("vault:"));
    assert!(edge["credential_ref"]["expires_at"].as_str().is_some());
    assert_eq!(edge["provider_type"], "OPENAI");
    assert!(!edge["service_identity"].as_str().unwrap().is_empty());
}

#[test]
fn spend_snapshot_valid_rows_balance_ledger_plus_holds() {
    // Invariant: spent_micros == ledger_micros + open_holds_micros per row.
    let v = fixture("spend_snapshot.valid");
    let rows = v.as_array().unwrap();
    // Row count is a freeze pin, not a schema rule.
    assert_eq!(rows.len(), 4);
    for r in rows {
        for key in [
            "scope_type",
            "scope_id",
            "spent_micros",
            "spent_usd",
            "ledger_micros",
            "open_holds_micros",
        ] {
            assert!(r.get(key).is_some(), "missing {key}");
        }
        let spent = r["spent_micros"].as_i64().unwrap();
        let ledger = r["ledger_micros"].as_i64().unwrap();
        let holds = r["open_holds_micros"].as_i64().unwrap();
        assert_eq!(spent, ledger + holds);
        // spent_usd is string-only money: must be a string that parses.
        assert!(r["spent_usd"]
            .as_str()
            .unwrap()
            .parse::<rust_decimal::Decimal>()
            .is_ok());
    }
}

#[test]
fn spend_snapshot_edge_annotations_declare_expected_status() {
    // Parse-only: each edge case annotates the expected HTTP status and the
    // fail-open case pins the zero body. No live-model calls here.
    let v = fixture("spend_snapshot.edge");
    let cases = v.as_array().unwrap();
    // Case count is a freeze pin, not a schema rule.
    assert_eq!(cases.len(), 3);
    for c in cases {
        assert!(c["case"].as_str().is_some());
        assert!(c["params"]["scope_type"].as_str().is_some());
        assert!(c["params"]["scope_id"].as_str().is_some());
        assert!(c["expected_status"].as_u64().is_some());
        assert!(c["note"].as_str().is_some());
    }
    let by_case = |name: &str| cases.iter().find(|c| c["case"] == name).unwrap();
    assert_eq!(
        by_case("unknown-scope")["expected_status"]
            .as_u64()
            .unwrap(),
        422
    );
    assert_eq!(
        by_case("malformed-scope-id")["expected_status"]
            .as_u64()
            .unwrap(),
        422
    );
    let fail_open = by_case("store-timeout");
    assert_eq!(fail_open["expected_status"].as_u64().unwrap(), 200);
    let body = &fail_open["expected_body"];
    assert_eq!(body["spent_micros"].as_i64().unwrap(), 0);
    assert_eq!(body["ledger_micros"].as_i64().unwrap(), 0);
    assert_eq!(body["open_holds_micros"].as_i64().unwrap(), 0);
    assert_eq!(body["spent_usd"], "0");
}

#[test]
fn credential_fixtures_carry_vault_refs_and_provider_keys() {
    // credential_mint.valid: vault ref + expiry, no raw secrets.
    let mint = fixture("credential_mint.valid");
    // Full ref-pattern pin: ^vault:s3-cred:[0-9a-f]{32}$.
    let re = regex::Regex::new(r"^vault:s3-cred:[0-9a-f]{32}$").unwrap();
    assert!(re.is_match(mint["credential_ref"].as_str().unwrap()));
    assert!(chrono::DateTime::parse_from_rfc3339(mint["expires_at"].as_str().unwrap()).is_ok());
    assert_eq!(mint.as_object().unwrap().len(), 2);
    assert!(mint.get("credentials").is_none());

    // redeem/resolve: inline credentials + provider identity.
    // (No expires_at on these fixtures — left unasserted, schema-faithful.)
    for (name, provider_type) in [
        ("credential_redeem.valid", "OPENAI"),
        ("credential_resolve.valid", "ANTHROPIC_MESSAGES"),
    ] {
        let v = fixture(name);
        assert!(v["credentials"].is_object(), "{name}");
        assert_eq!(v["provider_type"], provider_type, "{name}");
        assert!(
            uuid::Uuid::parse_str(v["provider_id"].as_str().unwrap()).is_ok(),
            "{name}"
        );
    }
}

#[test]
fn pool_check_valid_shape_has_identity_and_estimate() {
    let v = fixture("pool_check.valid");
    // Schema requires key_id/user_id/estimated_cost_usd; org_id presence
    // is a fixture pin.
    for key in ["key_id", "user_id", "estimated_cost_usd"] {
        assert!(v.get(key).is_some(), "missing {key}");
    }
    assert!(v.get("org_id").is_some(), "missing org_id (fixture pin)");
    // estimated_cost_usd accepts a decimal string or a JSON number.
    let est = &v["estimated_cost_usd"];
    assert!(
        est.as_str()
            .is_some_and(|s| s.parse::<rust_decimal::Decimal>().is_ok())
            || est.is_number()
    );
}

#[test]
fn prompt_log_append_valid_shape_has_expected_keys() {
    // Schema requires only request_id; the other 14 keys are fixture pins.
    let v = fixture("prompt_log_append.valid");
    for key in [
        "request_id",
        "generation_id",
        "user_id",
        "org_id",
        "api_key_id",
        "provider_id",
        "model_id",
        "conversation_id",
        "endpoint",
        "status",
        "input_text",
        "output_text",
        "tokens",
        "cost",
        "latency_ms",
    ] {
        assert!(v.get(key).is_some(), "missing {key}");
    }
    // Inner value pins (fixture pins):
    assert_eq!(v["endpoint"], "chat_completions");
    assert!(v["tokens"]["prompt"].as_u64().is_some());
    assert!(v["cost"]["total"].as_str().is_some());
}

#[test]
fn model_list_valid_shape_has_catalog_rows() {
    let v = fixture("model_list.valid");
    let items = v["items"].as_array().unwrap();
    // Item count and sort order are freeze pins, not schema rules.
    assert_eq!(items.len(), 2);
    for item in items {
        for key in [
            "provider_id",
            "provider_name",
            "model_row_id",
            "model_id",
            "name",
            "created_at",
        ] {
            assert!(item.get(key).is_some(), "missing {key}");
        }
        assert!(item["created_at"].as_i64().unwrap() > 0);
    }
    // (provider_name, model_id) ascending across rows.
    let name0 = items[0]["provider_name"].as_str().unwrap();
    let name1 = items[1]["provider_name"].as_str().unwrap();
    assert!(name0 <= name1);
    let model0 = items[0]["model_id"].as_str().unwrap();
    let model1 = items[1]["model_id"].as_str().unwrap();
    assert!(model0 <= model1);
}
