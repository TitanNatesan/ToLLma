//! SSE framing, byte-compatible with the Python edge
//! (`api/public_gateway/service.py::_sse` + `_stream_chat`).
//!
//! - `_sse` = `data: <compact-json>\n\n` (`json.dumps(separators=(',',':'))`
//!   parity — `serde_json::to_string` is compact by construction.
//! - OpenAI chat: delta chunks, terminal usage chunk, `data: [DONE]`.
//! - Anthropic messages + Responses API variants.
//! - Mid-stream failure after delivered bytes ⇒ interrupt envelope first.
//!
//! INTENTIONAL DELTA (recorded): non-ASCII delta text. Python `json.dumps`
//! escapes non-ASCII (`\uXXXX`); serde emits raw UTF-8. Tests cover ASCII;
//! the wire remains semantically identical and `serde_json`-parseable.

use crate::{breaker::interrupted_envelope, costing::UsageTokens};

/// `data: {...}\n\n` with an optional `event:` line. Field order follows the
/// Python dict insertion order via ordered structs (never `json!` maps for
/// order-sensitive frames).
pub fn sse_frame(payload: &str, event: Option<&str>) -> String {
    match event {
        Some(e) => format!("event: {e}\ndata: {payload}\n\n"),
        None => format!("data: {payload}\n\n"),
    }
}

pub fn sse_json(payload: &serde_json::Value, event: Option<&str>) -> String {
    sse_frame(&serde_json::to_string(payload).unwrap_or_default(), event)
}

pub const DONE: &str = "data: [DONE]\n\n";

// --- OpenAI chat completions streaming --------------------------------------

#[derive(Debug, Clone)]
pub struct ChatStreamIds {
    pub stream_id: String,
    pub model: String,
    pub created: i64,
}

impl ChatStreamIds {
    pub fn new(model: &str, prefix: &str) -> Self {
        Self {
            stream_id: format!(
                "{prefix}{}",
                &uuid::Uuid::new_v4().simple().to_string()[..24]
            ),
            model: model.into(),
            created: chrono::Utc::now().timestamp(),
        }
    }
}

fn delta_choice(ids: &ChatStreamIds, text: &str) -> String {
    // Field order mirrors the Python `_delta` openai branch exactly.
    let payload = format!(
        "{{\"id\":\"{}\",\"object\":\"chat.completion.chunk\",\"created\":{},\"model\":\"{}\",\"choices\":[{{\"index\":0,\"delta\":{{\"content\":{}}},\"finish_reason\":null}}]}}",
        ids.stream_id, ids.created, ids.model,
        serde_json::to_string(text).unwrap_or_default(),
    );
    sse_frame(&payload, None)
}

pub fn openai_delta(ids: &ChatStreamIds, text: &str) -> String {
    delta_choice(ids, text)
}

pub fn openai_close(ids: &ChatStreamIds, tokens: &UsageTokens, total: i64) -> Vec<String> {
    // Python key order: prompt_tokens, completion_tokens, total_tokens,
    // then prompt_tokens_details / completion_tokens_details.
    let mut usage = format!(
        "{{\"prompt_tokens\":{},\"completion_tokens\":{},\"total_tokens\":{total}}}",
        tokens.prompt, tokens.completion,
    );
    if tokens.cache_read != 0 || tokens.reasoning != 0 {
        // Re-emit in Python order (serde Map sorts; rebuild manually).
        let mut parts = vec![
            format!("\"prompt_tokens\":{}", tokens.prompt),
            format!("\"completion_tokens\":{}", tokens.completion),
            format!("\"total_tokens\":{total}"),
        ];
        if tokens.cache_read != 0 {
            parts.push(format!(
                "\"prompt_tokens_details\":{{\"cached_tokens\":{}}}",
                tokens.cache_read
            ));
        }
        if tokens.reasoning != 0 {
            parts.push(format!(
                "\"completion_tokens_details\":{{\"reasoning_tokens\":{}}}",
                tokens.reasoning
            ));
        }
        usage = format!("{{{}}}", parts.join(","));
    }
    let payload = format!(
        "{{\"id\":\"{}\",\"object\":\"chat.completion.chunk\",\"created\":{},\"model\":\"{}\",\"choices\":[],\"usage\":{usage}}}",
        ids.stream_id, ids.created, ids.model,
    );
    vec![sse_frame(&payload, None), DONE.to_string()]
}

/// Terminal tool_calls chunk (`finish_reason` normalized: `tool_use`→`tool_calls`).
pub fn openai_tool_close(ids: &ChatStreamIds, finish_reason: Option<&str>) -> String {
    let mut reason = finish_reason.unwrap_or("tool_calls");
    if reason == "tool_use" {
        reason = "tool_calls";
    }
    let payload = format!(
        "{{\"id\":\"{}\",\"object\":\"chat.completion.chunk\",\"created\":{},\"model\":\"{}\",\"choices\":[{{\"index\":0,\"delta\":{{}},\"finish_reason\":\"{reason}\"}}]}}",
        ids.stream_id, ids.created, ids.model,
    );
    sse_frame(&payload, None)
}

pub fn openai_error(code: &str, message: &str) -> Vec<String> {
    // Python insertion order: message, type, code (json! sorts — build manually).
    let payload = format!(
        "{{\"error\":{{\"message\":{},\"type\":{},\"code\":{}}}}}",
        serde_json::to_string(message).unwrap_or_default(),
        serde_json::to_string(&code.to_lowercase()).unwrap_or_default(),
        serde_json::to_string(code).unwrap_or_default(),
    );
    vec![sse_frame(&payload, None), DONE.to_string()]
}

pub fn interrupted_frame(trace_id: Option<&str>) -> String {
    sse_json(&interrupted_envelope(trace_id), None)
}

// --- non-streaming payloads (router serialization parity) --------------------

pub fn chat_completion_payload(
    model_identifier: &str,
    text: &str,
    tool_calls: &[serde_json::Value],
    tokens: &UsageTokens,
    total_tokens: i64,
    created: i64,
    completion_id: &str,
) -> serde_json::Value {
    let mut message = serde_json::json!({"role": "assistant", "content": text});
    let finish_reason = if tool_calls.is_empty() {
        "stop"
    } else {
        let calls: Vec<serde_json::Value> = tool_calls.iter().enumerate().map(|(pos, call)| {
            let args = call.get("arguments");
            let text_args = match args {
                Some(serde_json::Value::String(s)) => s.clone(),
                Some(v) => serde_json::to_string(v).unwrap_or_default(),
                None => String::new(),
            };
            serde_json::json!({
                "id": call.get("id").and_then(|v| v.as_str()).unwrap_or(""),
                "type": "function",
                "function": {
                    "name": call.get("name").and_then(|v| v.as_str()).unwrap_or(""),
                    "arguments": if text_args.is_empty() && call.get("id").and_then(|v| v.as_str()).map(|s| s.is_empty()).unwrap_or(true) {
                        format!("call_{pos}")
                    } else { text_args },
                }
            })
        }).collect();
        message["tool_calls"] = serde_json::Value::Array(calls);
        "tool_calls"
    };
    let mut usage = serde_json::json!({
        "prompt_tokens": tokens.prompt,
        "completion_tokens": tokens.completion,
        "total_tokens": total_tokens,
    });
    if tokens.cache_read != 0 {
        usage["prompt_tokens_details"] = serde_json::json!({"cached_tokens": tokens.cache_read});
    }
    serde_json::json!({
        "id": completion_id,
        "object": "chat.completion",
        "created": created,
        "model": model_identifier,
        "choices": [{"index": 0, "message": message, "finish_reason": finish_reason}],
        "usage": usage,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn delta_frame_matches_python_shape() {
        let ids = ChatStreamIds {
            stream_id: "chatcmpl-abc".into(),
            model: "m".into(),
            created: 1700000000,
        };
        let frame = openai_delta(&ids, "Hello");
        let body = frame
            .strip_prefix("data: ")
            .unwrap()
            .strip_suffix("\n\n")
            .unwrap();
        let v: serde_json::Value = serde_json::from_str(body).unwrap();
        assert_eq!(v["object"], "chat.completion.chunk");
        assert_eq!(v["choices"][0]["delta"]["content"], "Hello");
        assert!(v["choices"][0]["finish_reason"].is_null());
        // Compact separators: no `": ` sequences.
        assert!(!body.contains("\": "));
    }
    #[test]
    fn close_then_done() {
        let ids = ChatStreamIds {
            stream_id: "chatcmpl-abc".into(),
            model: "m".into(),
            created: 1,
        };
        let t = UsageTokens {
            prompt: 18,
            completion: 24,
            cache_read: 0,
            cache_write: 0,
            reasoning: 0,
        };
        let frames = openai_close(&ids, &t, 42);
        assert_eq!(frames.len(), 2);
        assert_eq!(frames[1], "data: [DONE]\n\n");
        let body = frames[0]
            .strip_prefix("data: ")
            .unwrap()
            .strip_suffix("\n\n")
            .unwrap();
        let v: serde_json::Value = serde_json::from_str(body).unwrap();
        assert_eq!(v["usage"]["total_tokens"], 42);
        assert!(v["choices"].as_array().unwrap().is_empty());
    }
    #[test]
    fn tool_use_normalized_to_tool_calls() {
        let ids = ChatStreamIds {
            stream_id: "x".into(),
            model: "m".into(),
            created: 1,
        };
        assert!(openai_tool_close(&ids, Some("tool_use")).contains("\"tool_calls\""));
    }
}
