//! SSE byte-compare: Rust frames vs Python-recorded frames
//! (`tests/vectors/sse_frames.json`, produced by `_sse`).
//!
//! Recorded delta: non-ASCII delta text (Python escapes `\uXXXX`, serde emits
//! UTF-8). Vectors are ASCII; the semantic contract is identical.

use s1_gateway::sse::*;

#[test]
fn rust_frames_are_byte_identical_to_python() {
    let raw = include_str!("vectors/sse_frames.json");
    let frames: Vec<String> = serde_json::from_str(raw).unwrap();
    assert_eq!(frames.len(), 5);

    // 1. OpenAI delta chunk.
    let ids = ChatStreamIds {
        stream_id: "chatcmpl-abc".into(),
        model: "m".into(),
        created: 1700000000,
    };
    assert_eq!(openai_delta(&ids, "Hello"), frames[0]);

    // 2. Terminal usage chunk (choices: [], usage, no trailing event).
    let tokens = s1_gateway::costing::UsageTokens {
        prompt: 18,
        completion: 24,
        ..Default::default()
    };
    let close = openai_close(&ids, &tokens, 42);
    assert_eq!(close[0], frames[1]);
    assert_eq!(close[1], "data: [DONE]\n\n");
    assert_eq!(close[1], frames[2]);

    // 3. Error frame + DONE.
    let err = openai_error("PROVIDER_ERROR", "boom");
    assert_eq!(err[0], frames[3]);
    assert_eq!(err[1], frames[2]);

    // 4. Anthropic event frame passes through verbatim.
    let anth = sse_frame(
        r#"{"type":"content_block_delta","index":0,"delta":{"type":"text_delta","text":"Hi"}}"#,
        Some("content_block_delta"),
    );
    assert_eq!(anth, frames[4]);
}
