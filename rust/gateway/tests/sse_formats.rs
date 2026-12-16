//! M1: per-format SSE byte-compare vs Python-recorded frames
//! (`tests/vectors/sse_formats.json`, built with the live `_sse`).
//! Replays the exact `_stream_chat` frame order per format.

use gateway::costing::UsageTokens;
use gateway::sse::*;

fn frames() -> serde_json::Value {
    serde_json::from_str(include_str!("vectors/sse_formats.json")).unwrap()
}

fn meta() -> (String, String, i64, String) {
    let v = frames();
    let m = &v["meta"];
    (
        m["stream_id"].as_str().unwrap().into(),
        m["item_id"].as_str().unwrap().into(),
        m["created"].as_i64().unwrap(),
        m["model"].as_str().unwrap().into(),
    )
}

fn tool_delta() -> serde_json::Value {
    serde_json::json!({"index": 0, "id": "c1", "name": "f", "arguments_delta": "{\"a\":1}"})
}

#[test]
fn openai_stream_matches_python_frames() {
    let v = frames();
    let want: Vec<String> = serde_json::from_value(v["frames"]["openai"].clone()).unwrap();
    let (sid, _iid, created, model) = meta();
    let mut f = StreamFormatter::with_ids(StreamFormat::Openai, &sid, "unused", &model, created);
    let mut got = vec![];
    got.extend(f.open_frames()); // openai emits nothing
    got.extend(f.delta_frames("Hello"));
    got.extend(f.tool_frames(&tool_delta()));
    got.extend(f.delta_frames(" world"));
    let usage = UsageTokens {
        prompt: 10,
        completion: 5,
        ..Default::default()
    };
    got.extend(f.close_frames(
        &usage,
        15,
        "Hello world",
        &[serde_json::json!({"id": "c1", "name": "f", "arguments": "{\"a\":1}"})],
        Some("tool_calls"),
    ));
    got.extend(f.error_frames("PROVIDER_ERROR", "boom"));
    assert_eq!(got, want);
}

#[test]
fn openai_text_stream_emits_terminal_finish_before_usage_done() {
    let v = frames();
    let want: Vec<String> = serde_json::from_value(v["frames"]["openai_text"].clone()).unwrap();
    let (sid, _iid, created, model) = meta();
    let mut f = StreamFormatter::with_ids(StreamFormat::Openai, &sid, "unused", &model, created);
    let mut got = vec![];
    got.extend(f.open_frames());
    got.extend(f.delta_frames("Hello"));
    got.extend(f.delta_frames(" world"));
    let usage = UsageTokens {
        prompt: 10,
        completion: 5,
        ..Default::default()
    };
    got.extend(f.close_frames(&usage, 15, "Hello world", &[], Some("stop")));
    got.extend(f.error_frames("PROVIDER_ERROR", "boom"));
    assert_eq!(got, want);
    // Finish chunk precedes the usage chunk and [DONE].
    let finish_idx = got
        .iter()
        .position(|frame| frame.contains("\"finish_reason\":\"stop\""))
        .expect("terminal finish frame present");
    let usage_idx = got
        .iter()
        .position(|frame| frame.contains("\"usage\""))
        .expect("usage frame present");
    let done_idx = got
        .iter()
        .position(|frame| frame == "data: [DONE]\n\n")
        .expect("[DONE] frame present");
    assert!(finish_idx < usage_idx && usage_idx < done_idx);
}

#[test]
fn anthropic_stream_matches_python_frames() {
    let v = frames();
    let want: Vec<String> = serde_json::from_value(v["frames"]["anthropic"].clone()).unwrap();
    let (sid, _iid, created, model) = meta();
    let mut f = StreamFormatter::with_ids(StreamFormat::Anthropic, &sid, "unused", &model, created);
    let mut got = vec![];
    got.extend(f.open_frames());
    got.extend(f.delta_frames("Hello"));
    got.extend(f.tool_frames(&tool_delta()));
    got.extend(f.delta_frames(" world"));
    let usage = UsageTokens {
        prompt: 10,
        completion: 5,
        cache_read: 2,
        cache_write: 3,
        ..Default::default()
    };
    got.extend(f.close_frames(
        &usage,
        15,
        "Hello world",
        &[serde_json::json!({"id": "c1", "name": "f", "arguments": "{\"a\":1}"})],
        Some("tool_use"),
    ));
    got.extend(f.error_frames("PROVIDER_ERROR", "boom"));
    assert_eq!(got, want);
}

#[test]
fn responses_stream_matches_python_frames() {
    let v = frames();
    let want: Vec<String> = serde_json::from_value(v["frames"]["responses"].clone()).unwrap();
    let (sid, iid, created, model) = meta();
    let mut f = StreamFormatter::with_ids(StreamFormat::Responses, &sid, &iid, &model, created);
    let mut got = vec![];
    got.extend(f.open_frames());
    got.extend(f.delta_frames("Hello"));
    got.extend(f.tool_frames(&tool_delta()));
    got.extend(f.delta_frames(" world"));
    let usage = UsageTokens {
        prompt: 10,
        completion: 5,
        cache_read: 2,
        reasoning: 4,
        ..Default::default()
    };
    got.extend(f.close_frames(
        &usage,
        15,
        "Hello world",
        &[serde_json::json!({"id": "c1", "name": "f", "arguments": "{\"a\":1,\"b\":2}"})],
        Some("stop"),
    ));
    got.extend(f.error_frames("PROVIDER_ERROR", "boom"));
    assert_eq!(got, want);
}
