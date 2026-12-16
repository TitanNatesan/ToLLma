//! SSE framing, byte-compatible with the Python edge
//! (`api/public_gateway/service.py::_sse` + `_stream_chat`).
//!
//! - `_sse` = `data: <compact-json>\n\n` (`json.dumps(separators=(',',':'))`
//!   parity — `serde_json::to_string` is compact by construction.
//! - OpenAI chat: delta chunks, terminal finish chunk, usage chunk, `data: [DONE]`.
//! - Anthropic messages + Responses API variants.
//! - Mid-stream failure after delivered bytes ⇒ interrupt envelope first.
//!
//! INTENTIONAL DELTA (recorded): non-ASCII delta text. Python `json.dumps`
//! escapes non-ASCII (`\uXXXX`); serde emits raw UTF-8. Tests cover ASCII;
//! the wire remains semantically identical and `serde_json`-parseable.

use crate::{breaker::interrupted_envelope, costing::UsageTokens};

/// Frame one payload as `data: <payload>\n\n`, preceded by an
/// `event: <event>\n` line when an event name is given. The payload is
/// sent verbatim: callers that need Python dict insertion order build it
/// by hand rather than serializing a map.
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
    /// Random stream id (`<prefix>` followed by 24 hex chars), the model
    /// identifier, and the current Unix time in seconds.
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
    // UTF-8 DELTA (emission site): Python `json.dumps` escapes non-ASCII
    // (`\uXXXX`); `serde_json::to_string` below emits raw UTF-8. The bytes
    // differ, the parsed value is identical and `serde_json`-parseable.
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

/// Terminal usage chunk for OpenAI streaming, followed by exactly one
/// `data: [DONE]`. Cache-read and reasoning detail objects are included
/// only when the corresponding token count is non-zero.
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

/// Resolve the OpenAI terminal `finish_reason`: preserve a provider-supplied
/// non-blank reason, normalize Anthropic's `tool_use` to `tool_calls`, and
/// fall back to `tool_calls` for tool streams / `stop` for text streams.
pub fn resolve_openai_finish_reason(finish_reason: Option<&str>, has_tools: bool) -> &str {
    match finish_reason {
        Some(r) if !r.is_empty() => {
            if r == "tool_use" {
                "tool_calls"
            } else {
                r
            }
        }
        _ => {
            if has_tools {
                "tool_calls"
            } else {
                "stop"
            }
        }
    }
}

/// Terminal `finish_reason` chunk (`delta: {}`), emitted before the usage
/// chunk and `[DONE]` on every completed OpenAI-format stream.
pub fn openai_tool_close(ids: &ChatStreamIds, finish_reason: Option<&str>) -> String {
    // Legacy/tool caller shape: blank falls back to `tool_calls` (tools path).
    let reason = resolve_openai_finish_reason(finish_reason, true);
    openai_finish_close(ids, reason)
}

/// Terminal finish chunk for an arbitrary resolved reason (`stop`, `length`,
/// `tool_calls`, ...).
pub fn openai_finish_close(ids: &ChatStreamIds, reason: &str) -> String {
    let payload = format!(
        "{{\"id\":\"{}\",\"object\":\"chat.completion.chunk\",\"created\":{},\"model\":\"{}\",\"choices\":[{{\"index\":0,\"delta\":{{}},\"finish_reason\":\"{reason}\"}}]}}",
        ids.stream_id, ids.created, ids.model,
    );
    sse_frame(&payload, None)
}

/// OpenAI error frame (message/type/code in Python key order), followed
/// by exactly one `data: [DONE]`.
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

/// Mid-stream interruption envelope. Callers emit this before the
/// per-format error frame when a failure occurs after assistant text
/// was already delivered.
pub fn interrupted_frame(trace_id: Option<&str>) -> String {
    sse_json(&interrupted_envelope(trace_id), None)
}

// --- non-streaming payloads (router serialization parity) --------------------

/// Non-streaming OpenAI `chat.completion` body. Assistant text is always
/// present; when tool calls exist the finish reason is `tool_calls` and
/// each call is normalized to id/type/function (see the inline note on
/// the `call_{pos}` id fallback).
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
        // `_chat_completion_payload` parity (`public_gateway/router.py:85-94`):
        // a missing/blank id falls back to `call_{pos}`; arguments travel
        // verbatim (a non-string is re-serialized with sorted keys, like
        // Python `json.dumps(sort_keys=True)`), never the fallback.
        let calls: Vec<serde_json::Value> = tool_calls
            .iter()
            .enumerate()
            .map(|(pos, call)| {
                let text_args = match call.get("arguments") {
                    Some(serde_json::Value::String(s)) => s.clone(),
                    Some(v) => crate::idempotency::python_canonical(v),
                    None => String::new(),
                };
                let id = call
                    .get("id")
                    .and_then(|v| v.as_str())
                    .filter(|s| !s.is_empty())
                    .map(str::to_string)
                    .unwrap_or_else(|| format!("call_{pos}"));
                serde_json::json!({
                    "id": id,
                    "type": "function",
                    "function": {
                        "name": call.get("name").and_then(|v| v.as_str()).unwrap_or(""),
                        "arguments": text_args,
                    }
                })
            })
            .collect();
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
    fn chat_payload_missing_id_falls_back_to_call_position() {
        // `_chat_completion_payload` parity (`public_gateway/router.py:85-94`):
        // the `call_{pos}` fallback belongs on `id`; arguments stay verbatim.
        let t = UsageTokens {
            prompt: 10,
            completion: 5,
            ..Default::default()
        };
        let payload = chat_completion_payload(
            "m",
            "hi",
            &[serde_json::json!({"name": "f"})],
            &t,
            15,
            1,
            "chatcmpl-x",
        );
        let call = &payload["choices"][0]["message"]["tool_calls"][0];
        assert_eq!(call["id"], "call_0");
        assert_eq!(call["function"]["arguments"], "");
        assert_eq!(call["function"]["name"], "f");
        assert_eq!(payload["choices"][0]["finish_reason"], "tool_calls");
        // A blank id falls back too; a present id is kept verbatim.
        let payload = chat_completion_payload(
            "m",
            "hi",
            &[serde_json::json!({"id": "", "name": "f", "arguments": "{}"})],
            &t,
            15,
            1,
            "chatcmpl-x",
        );
        assert_eq!(
            payload["choices"][0]["message"]["tool_calls"][0]["id"],
            "call_0"
        );
        let payload = chat_completion_payload(
            "m",
            "hi",
            &[serde_json::json!({"id": "c9", "name": "f", "arguments": "{}"})],
            &t,
            15,
            1,
            "chatcmpl-x",
        );
        assert_eq!(
            payload["choices"][0]["message"]["tool_calls"][0]["id"],
            "c9"
        );
    }
    #[test]
    fn termination_is_exactly_once_per_format() {
        // OpenAI: terminal finish chunk, usage chunk, then exactly one [DONE].
        let mut f = StreamFormatter::with_ids(StreamFormat::Openai, "s", "i", "m", 1);
        let t = UsageTokens {
            prompt: 10,
            completion: 5,
            ..Default::default()
        };
        let close = f.close_frames(&t, 15, "hi", &[], Some("stop"));
        assert_eq!(close.len(), 3);
        assert!(close[0].contains("\"finish_reason\":\"stop\""));
        assert!(close[1].contains("\"usage\""));
        assert_eq!(close[2], "data: [DONE]\n\n");
        assert_eq!(
            close
                .iter()
                .filter(|c| c.as_str() == "data: [DONE]\n\n")
                .count(),
            1
        );
        // OpenAI errors also terminate with exactly one [DONE].
        let err = f.error_frames("PROVIDER_ERROR", "boom");
        assert_eq!(err.len(), 2);
        assert_eq!(err[1], "data: [DONE]\n\n");
        // Anthropic: message_stop last, never [DONE].
        let mut f = StreamFormatter::with_ids(StreamFormat::Anthropic, "s", "i", "m", 1);
        let close = f.close_frames(&t, 15, "hi", &[], Some("end_turn"));
        assert!(close.iter().all(|c| c != "data: [DONE]\n\n"));
        assert!(close.last().unwrap().contains("message_stop"));
        let err = f.error_frames("PROVIDER_ERROR", "boom");
        assert_eq!(err.len(), 1);
        // Responses: response.completed last, never [DONE].
        let mut f = StreamFormatter::with_ids(StreamFormat::Responses, "s", "i", "m", 1);
        let close = f.close_frames(&t, 15, "hi", &[], Some("stop"));
        assert!(close.iter().all(|c| c != "data: [DONE]\n\n"));
        assert!(close.last().unwrap().contains("response.completed"));
        // Mid-stream failure after delivered bytes: interrupt envelope first,
        // then the per-format error frame (Python `_stream_chat` except path).
        let frames = [
            interrupted_frame(Some("req-1")),
            f.error_frames("TIMEOUT", "slow").pop().unwrap(),
        ];
        assert!(frames[0].contains("interrupted"));
        assert!(!frames[1].contains("interrupted"));
    }
    #[test]
    fn blank_and_tool_use_finish_reasons_fall_back() {
        let ids = ChatStreamIds {
            stream_id: "x".into(),
            model: "m".into(),
            created: 1,
        };
        // Python `result.finish_reason or "tool_calls"` + tool_use normalization.
        for reason in [None, Some(""), Some("tool_use"), Some("tool_calls")] {
            let frame = openai_tool_close(&ids, reason);
            assert!(frame.contains("\"tool_calls\""), "reason={reason:?}");
        }
        // Duplicate site (`close_frames` OpenAI branch): blank ⇒ fallback
        // with non-empty tool_blocks, so the tool-close chunk is exercised.
        let mut f = StreamFormatter::with_ids(StreamFormat::Openai, "s", "i", "m", 1);
        f.tool_frames(&serde_json::json!({"index": 0, "id": "c1", "name": "fn"}));
        let t = UsageTokens::default();
        let close = f.close_frames(
            &t,
            0,
            "",
            &[serde_json::json!({"id": "c1", "name": "fn", "arguments": ""})],
            Some(""),
        );
        assert!(close[0].contains("\"tool_calls\""), "blank close reason");
    }
    #[test]
    fn text_only_close_emits_resolved_finish_reason_before_usage_done() {
        let ids = ChatStreamIds {
            stream_id: "s".into(),
            model: "m".into(),
            created: 1,
        };
        let t = UsageTokens {
            prompt: 10,
            completion: 5,
            ..Default::default()
        };
        // Provider-supplied reasons are preserved verbatim (length,
        // content_filter, tool_calls...) exactly like the tool-close chunk.
        for reason in ["stop", "length", "content_filter", "tool_calls"] {
            let mut f = StreamFormatter::with_ids(StreamFormat::Openai, "s", "i", "m", 1);
            let close = f.close_frames(&t, 15, "hi", &[], Some(reason));
            assert_eq!(close.len(), 3, "reason={reason}");
            let frame = openai_finish_close(&ids, reason);
            assert_eq!(close[0], frame, "reason={reason}");
            assert!(close[0].contains(&format!("\"finish_reason\":\"{reason}\"")));
            assert!(close[1].contains("\"usage\""));
            assert_eq!(close[2], "data: [DONE]\n\n");
        }
        // Missing/blank reason on a text-only stream resolves to `stop`.
        for reason in [None, Some("")] {
            let mut f = StreamFormatter::with_ids(StreamFormat::Openai, "s", "i", "m", 1);
            let close = f.close_frames(&t, 15, "hi", &[], reason);
            assert_eq!(close.len(), 3, "reason={reason:?}");
            assert_eq!(close[0], openai_finish_close(&ids, "stop"));
            assert!(close[1].contains("\"usage\""));
            assert_eq!(close[2], "data: [DONE]\n\n");
        }
        // `tool_use` normalizes to `tool_calls` for OpenAI wire parity.
        assert_eq!(
            resolve_openai_finish_reason(Some("tool_use"), false),
            "tool_calls"
        );
    }

    #[test]
    fn openai_tool_frames_omit_blank_name() {
        // Python `if delta.get("name")`: "" carries no name key.
        let mut f = StreamFormatter::with_ids(StreamFormat::Openai, "s", "i", "m", 1);
        let frames = f.tool_frames(
            &serde_json::json!({"index": 0, "id": "c1", "name": "", "arguments_delta": "{\"a\":1}"}),
        );
        assert_eq!(frames.len(), 1);
        let body = frames[0]
            .strip_prefix("data: ")
            .unwrap()
            .strip_suffix("\n\n")
            .unwrap();
        let v: serde_json::Value = serde_json::from_str(body).unwrap();
        let function = &v["choices"][0]["delta"]["tool_calls"][0]["function"];
        assert!(
            function.get("name").is_none(),
            "blank name omitted: {function}"
        );
        assert_eq!(function["arguments"], "{\"a\":1}");
    }
    #[test]
    fn non_ascii_delta_round_trips_parseable() {
        // UTF-8 DELTA: serde emits raw UTF-8 (Python emits \uXXXX); the frame
        // must parse back to the exact text with compact separators.
        let ids = ChatStreamIds {
            stream_id: "chatcmpl-abc".into(),
            model: "m".into(),
            created: 1700000000,
        };
        let text = "héllo 🌍";
        let frame = openai_delta(&ids, text);
        // Split multi-byte chars stay intact: byte-split + rejoin is lossless.
        let bytes = frame.as_bytes();
        let mid = bytes.len() / 2;
        let (a, b) = (bytes[..mid].to_vec(), bytes[mid..].to_vec());
        let mut rejoined = a;
        rejoined.extend_from_slice(&b);
        assert_eq!(String::from_utf8(rejoined).unwrap(), frame);
        let body = frame
            .strip_prefix("data: ")
            .unwrap()
            .strip_suffix("\n\n")
            .unwrap();
        let v: serde_json::Value = serde_json::from_str(body).unwrap();
        assert_eq!(v["choices"][0]["delta"]["content"], text);
        assert!(!body.contains("\": "));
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

// --- multi-format streaming (OpenAI | Anthropic | Responses) -----------------

/// Response shape selector (`response_format`: openai | anthropic | responses).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum StreamFormat {
    Openai,
    Anthropic,
    Responses,
}

/// Map a `response_format` value to its stream shape. Anything other
/// than `anthropic` or `responses` — including empty or unknown values —
/// is OpenAI.
pub fn format_of(response_format: &str) -> StreamFormat {
    match response_format {
        "anthropic" => StreamFormat::Anthropic,
        "responses" => StreamFormat::Responses,
        _ => StreamFormat::Openai,
    }
}

#[derive(Debug, Clone)]
struct ToolBlock {
    id: String,
    name: String,
}

/// Stateful per-request stream formatter — exact port of the `_stream_chat`
/// closures (`_open`, `_delta`, `_tool_frame`, `_close`, `_error`).
/// All frames preserve Python dict insertion order via `format!`.
/// `sequence` numbers Responses-format frames monotonically and is unused
/// by the other formats. `text_open` tracks whether the Anthropic text
/// content block (index 0) still needs its `content_block_stop` before
/// tool blocks or close. Tool deltas are keyed by id when present, else
/// by index (see `tool_key`).
#[derive(Debug, Clone)]
pub struct StreamFormatter {
    fmt: StreamFormat,
    stream_id: String,
    item_id: String,
    model: String,
    created: i64,
    sequence: u64,
    text_open: bool,
    tool_blocks: Vec<ToolBlock>,
    tool_index: std::collections::HashMap<String, usize>,
}

impl StreamFormatter {
    pub fn new(fmt: StreamFormat, model: &str) -> Self {
        let prefix = match fmt {
            StreamFormat::Openai => "chatcmpl-",
            StreamFormat::Anthropic => "msg_",
            StreamFormat::Responses => "resp_",
        };
        let rand24 = || uuid::Uuid::new_v4().simple().to_string()[..24].to_string();
        Self {
            fmt,
            stream_id: format!("{prefix}{}", rand24()),
            item_id: format!("msg_{}", rand24()),
            model: model.into(),
            created: chrono::Utc::now().timestamp(),
            sequence: 0,
            text_open: true,
            tool_blocks: vec![],
            tool_index: std::collections::HashMap::new(),
        }
    }

    /// Deterministic ids/created for byte-compare tests.
    pub fn with_ids(
        fmt: StreamFormat,
        stream_id: &str,
        item_id: &str,
        model: &str,
        created: i64,
    ) -> Self {
        Self {
            fmt,
            stream_id: stream_id.into(),
            item_id: item_id.into(),
            model: model.into(),
            created,
            sequence: 0,
            text_open: true,
            tool_blocks: vec![],
            tool_index: std::collections::HashMap::new(),
        }
    }

    pub fn open_frames(&mut self) -> Vec<String> {
        match self.fmt {
            StreamFormat::Openai => vec![],
            StreamFormat::Anthropic => vec![
                anthropic_message_start(&self.stream_id, &self.model),
                sse_frame(
                    r#"{"type":"content_block_start","index":0,"content_block":{"type":"text","text":""}}"#,
                    Some("content_block_start"),
                ),
            ],
            StreamFormat::Responses => {
                let payload = format!(
                    concat!(
                        r#"{{"type":"response.created","sequence_number":{seq},"response":{{"#,
                        r#""id":"{id}","object":"response","created_at":{created},"status":"in_progress","model":{model}"#,
                        r#"}}}}"#
                    ),
                    seq = self.sequence,
                    id = self.stream_id,
                    created = self.created,
                    model = esc(&self.model),
                );
                self.sequence += 1;
                vec![sse_frame(&payload, Some("response.created"))]
            }
        }
    }

    pub fn delta_frames(&mut self, text: &str) -> Vec<String> {
        match self.fmt {
            StreamFormat::Openai => vec![openai_delta(
                &ChatStreamIds {
                    stream_id: self.stream_id.clone(),
                    model: self.model.clone(),
                    created: self.created,
                },
                text,
            )],
            StreamFormat::Anthropic => vec![sse_frame(
                &format!(
                    r#"{{"type":"content_block_delta","index":0,"delta":{{"type":"text_delta","text":{}}}}}"#,
                    esc(text),
                ),
                Some("content_block_delta"),
            )],
            StreamFormat::Responses => {
                let payload = format!(
                    concat!(
                        r#"{{"type":"response.output_text.delta","sequence_number":{seq},"item_id":"{item}","output_index":0,"content_index":0,"delta":{text}}}"#
                    ),
                    seq = self.sequence,
                    item = self.item_id,
                    text = esc(text),
                );
                self.sequence += 1;
                vec![sse_frame(&payload, Some("response.output_text.delta"))]
            }
        }
    }

    /// Identity of a tool-call delta: its `id` when non-empty, otherwise
    /// its `index`, otherwise the next free position. Deltas with empty or
    /// missing ids therefore accumulate onto the call at their declared
    /// index (or the next free slot).
    fn tool_key(&self, delta: &serde_json::Value, fallback_pos: usize) -> String {
        if let Some(id) = delta.get("id").and_then(|v| v.as_str()) {
            if !id.is_empty() {
                return format!("id:{id}");
            }
        }
        let index = delta
            .get("index")
            .and_then(|v| v.as_i64())
            .unwrap_or(fallback_pos as i64);
        format!("index:{index}")
    }

    /// Port of `_tool_frame`. OpenAI emits per-delta tool_calls chunks;
    /// Anthropic emits content_block_start/input_json_delta; Responses emits
    /// output_item.added/arguments.delta with sequence numbers.
    pub fn tool_frames(&mut self, delta: &serde_json::Value) -> Vec<String> {
        let key = self.tool_key(delta, self.tool_blocks.len());
        let is_new = !self.tool_index.contains_key(&key);
        if is_new {
            self.tool_index.insert(key.clone(), self.tool_blocks.len());
            self.tool_blocks.push(ToolBlock {
                id: delta
                    .get("id")
                    .and_then(|v| v.as_str())
                    .unwrap_or("")
                    .into(),
                name: delta
                    .get("name")
                    .and_then(|v| v.as_str())
                    .unwrap_or("")
                    .into(),
            });
        }
        let pos = self.tool_index[&key];
        if let Some(id) = delta.get("id").and_then(|v| v.as_str()) {
            if !id.is_empty() {
                self.tool_blocks[pos].id = id.into();
            }
        }
        // String-only scope: a non-string `name` is dropped where Python
        // truthiness (`if delta.get("name")`) would emit it verbatim; every
        // string case (incl. `""` ⇒ skip) matches exactly.
        if let Some(name) = delta.get("name").and_then(|v| v.as_str()) {
            if !name.is_empty() && self.tool_blocks[pos].name.is_empty() {
                self.tool_blocks[pos].name = name.into();
            }
        }
        let args = delta
            .get("arguments_delta")
            .and_then(|v| v.as_str())
            .unwrap_or("");
        match self.fmt {
            StreamFormat::Openai => {
                let mut entry = format!(r#"{{"index":{pos}"#);
                if let Some(id) = delta.get("id").and_then(|v| v.as_str()) {
                    if !id.is_empty() {
                        entry.push_str(&format!(r#","id":{id}"#, id = esc(id)));
                    }
                }
                // String-only scope (see above): non-string `name`/`id` are
                // dropped; Python would emit truthy non-strings verbatim.
                // String cases — incl. `""` ⇒ omitted — match exactly.
                let name = delta
                    .get("name")
                    .and_then(|v| v.as_str())
                    .filter(|n| !n.is_empty());
                if !args.is_empty() || name.is_some() {
                    let mut function = String::from("{");
                    let mut parts = vec![];
                    if let Some(name) = name {
                        parts.push(format!(r#""name":{}"#, esc(name)));
                    }
                    if !args.is_empty() {
                        parts.push(format!(r#""arguments":{}"#, esc(args)));
                    }
                    function.push_str(&parts.join(","));
                    function.push('}');
                    entry.push_str(&format!(r#","function":{function}"#));
                }
                entry.push('}');
                let mut delta_payload = format!(r#"{{"tool_calls":[{entry}]"#);
                if is_new {
                    delta_payload.push_str(r#","role":"assistant""#);
                }
                delta_payload.push('}');
                let payload = format!(
                    concat!(
                        r#"{{"id":"{id}","object":"chat.completion.chunk","created":{created},"model":{model},"choices":[{{"index":0,"delta":{delta},"finish_reason":null}}]}}"#
                    ),
                    id = self.stream_id,
                    created = self.created,
                    model = esc(&self.model),
                    delta = delta_payload,
                );
                vec![sse_frame(&payload, None)]
            }
            StreamFormat::Anthropic => {
                let mut frames = vec![];
                if is_new {
                    if self.text_open {
                        frames.push(sse_frame(
                            r#"{"type":"content_block_stop","index":0}"#,
                            Some("content_block_stop"),
                        ));
                        self.text_open = false;
                    }
                    frames.push(sse_frame(
                        &format!(
                            concat!(
                                r#"{{"type":"content_block_start","index":{idx},"content_block":{{"#,
                                r#""type":"tool_use","id":{id},"name":{name}}}}}"#
                            ),
                            idx = 1 + pos,
                            id = esc(&self.tool_blocks[pos].id),
                            name = esc(&self.tool_blocks[pos].name),
                        ),
                        Some("content_block_start"),
                    ));
                }
                if !args.is_empty() {
                    frames.push(sse_frame(
                        &format!(
                            r#"{{"type":"content_block_delta","index":{idx},"delta":{{"type":"input_json_delta","partial_json":{args}}}}}"#,
                            idx = 1 + pos,
                            args = esc(args),
                        ),
                        Some("content_block_delta"),
                    ));
                }
                frames
            }
            StreamFormat::Responses => {
                let mut frames = vec![];
                let call_id = if self.tool_blocks[pos].id.is_empty() {
                    format!("call_{pos}")
                } else {
                    self.tool_blocks[pos].id.clone()
                };
                if is_new {
                    frames.push(sse_frame(
                        &format!(
                            concat!(
                                r#"{{"type":"response.output_item.added","sequence_number":{seq},"output_index":{pos},"item":{{"#,
                                r#""type":"function_call","id":{id},"call_id":{id},"name":{name},"arguments":""}}}}"#
                            ),
                            seq = self.sequence,
                            pos = pos,
                            id = esc(&call_id),
                            name = esc(&self.tool_blocks[pos].name),
                        ),
                        Some("response.output_item.added"),
                    ));
                    self.sequence += 1;
                }
                if !args.is_empty() {
                    frames.push(sse_frame(
                        &format!(
                            r#"{{"type":"response.function_call_arguments.delta","sequence_number":{seq},"item_id":{id},"output_index":{pos},"delta":{args}}}"#,
                            seq = self.sequence,
                            id = esc(&call_id),
                            pos = pos,
                            args = esc(args),
                        ),
                        Some("response.function_call_arguments.delta"),
                    ));
                    self.sequence += 1;
                }
                frames
            }
        }
    }

    /// Terminal frames for this format on successful completion. OpenAI
    /// emits a terminal finish chunk (resolved reason) before usage/[DONE];
    /// Anthropic derives its stop reason from streamed tool blocks and
    /// ignores the `text`/`tool_calls` arguments; Responses emits a
    /// `function_call_arguments.done` per entry in `tool_calls` and ends
    /// with `response.completed` carrying `text` plus those calls.
    pub fn close_frames(
        &mut self,
        tokens: &UsageTokens,
        total: i64,
        text: &str,
        tool_calls: &[serde_json::Value],
        finish_reason: Option<&str>,
    ) -> Vec<String> {
        match self.fmt {
            StreamFormat::Openai => {
                let ids = ChatStreamIds {
                    stream_id: self.stream_id.clone(),
                    model: self.model.clone(),
                    created: self.created,
                };
                let mut frames = vec![];
                // Every completed OpenAI stream emits a terminal finish chunk
                // before usage/[DONE]: preserve stop/length/tool_calls etc.;
                // blank falls back to tool_calls for tool streams, stop for
                // text-only streams (`tool_use` normalized to tool_calls).
                let has_tools = !self.tool_blocks.is_empty();
                let reason = resolve_openai_finish_reason(finish_reason, has_tools);
                frames.push(openai_finish_close(&ids, reason));
                frames.extend(openai_close(&ids, tokens, total));
                frames
            }
            StreamFormat::Anthropic => {
                let mut frames = vec![];
                if self.text_open {
                    frames.push(sse_frame(
                        r#"{"type":"content_block_stop","index":0}"#,
                        Some("content_block_stop"),
                    ));
                }
                for pos in 0..self.tool_blocks.len() {
                    frames.push(sse_frame(
                        &format!(r#"{{"type":"content_block_stop","index":{}}}"#, 1 + pos),
                        Some("content_block_stop"),
                    ));
                }
                let stop_reason = if self.tool_blocks.is_empty() {
                    "end_turn"
                } else {
                    "tool_use"
                };
                let mut usage = format!(
                    r#""input_tokens":{},"output_tokens":{}"#,
                    tokens.prompt, tokens.completion,
                );
                if tokens.cache_write != 0 {
                    usage.push_str(&format!(
                        r#","cache_creation_input_tokens":{}"#,
                        tokens.cache_write
                    ));
                }
                if tokens.cache_read != 0 {
                    usage.push_str(&format!(
                        r#","cache_read_input_tokens":{}"#,
                        tokens.cache_read
                    ));
                }
                frames.push(sse_frame(
                    &format!(
                        concat!(
                            r#"{{"type":"message_delta","delta":{{"stop_reason":"{stop}","stop_sequence":null}},"usage":{{{usage}}}}}"#
                        ),
                        stop = stop_reason,
                        usage = usage,
                    ),
                    Some("message_delta"),
                ));
                frames.push(sse_frame(
                    r#"{"type":"message_stop"}"#,
                    Some("message_stop"),
                ));
                let _ = (text, tool_calls);
                frames
            }
            StreamFormat::Responses => {
                let mut frames = vec![];
                for (pos, call) in tool_calls.iter().enumerate() {
                    let id = call.get("id").and_then(|v| v.as_str()).unwrap_or("");
                    let id = if id.is_empty() {
                        format!("call_{pos}")
                    } else {
                        id.into()
                    };
                    let arguments = call.get("arguments").and_then(|v| v.as_str()).unwrap_or("");
                    frames.push(sse_frame(
                        &format!(
                            concat!(
                                r#"{{"type":"response.function_call_arguments.done","sequence_number":{seq},"item_id":{id},"output_index":{pos},"arguments":{args}}}"#
                            ),
                            seq = self.sequence,
                            id = esc(&id),
                            pos = pos,
                            args = esc(arguments),
                        ),
                        Some("response.function_call_arguments.done"),
                    ));
                    self.sequence += 1;
                }
                // output message + function_call items, in order.
                let mut output_items = vec![format!(
                    concat!(
                        r#"{{"type":"message","id":"{item}","status":"completed","role":"assistant","content":[{{"type":"output_text","text":{text},"annotations":[]}}]}}"#
                    ),
                    item = self.item_id,
                    text = esc(text),
                )];
                for (pos, call) in tool_calls.iter().enumerate() {
                    let id = call.get("id").and_then(|v| v.as_str()).unwrap_or("");
                    let id = if id.is_empty() {
                        format!("call_{pos}")
                    } else {
                        id.into()
                    };
                    let name = call.get("name").and_then(|v| v.as_str()).unwrap_or("");
                    let arguments = call.get("arguments").and_then(|v| v.as_str()).unwrap_or("");
                    output_items.push(format!(
                        concat!(
                            r#"{{"type":"function_call","id":{id},"call_id":{id},"name":{name},"arguments":{args}}}"#
                        ),
                        id = esc(&id),
                        name = esc(name),
                        args = esc(arguments),
                    ));
                }
                let mut usage = format!(
                    r#""input_tokens":{},"output_tokens":{},"total_tokens":{total}"#,
                    tokens.prompt, tokens.completion,
                );
                if tokens.cache_read != 0 {
                    usage.push_str(&format!(
                        r#","input_tokens_details":{{"cached_tokens":{}}}"#,
                        tokens.cache_read
                    ));
                }
                if tokens.reasoning != 0 {
                    usage.push_str(&format!(
                        r#","output_tokens_details":{{"reasoning_tokens":{}}}"#,
                        tokens.reasoning
                    ));
                }
                let mut completed =
                    String::from("{\"type\":\"response.completed\",\"sequence_number\":");
                completed.push_str(&self.sequence.to_string());
                completed.push_str(",\"response\":{\"id\":");
                completed.push_str(&esc(&self.stream_id));
                completed.push_str(",\"object\":\"response\",\"created_at\":");
                completed.push_str(&self.created.to_string());
                completed.push_str(",\"status\":\"completed\",\"model\":");
                completed.push_str(&esc(&self.model));
                completed.push_str(",\"output\":[");
                completed.push_str(&output_items.join(","));
                completed.push_str("],\"usage\":{");
                completed.push_str(&usage);
                completed.push_str("}}}");
                frames.push(sse_frame(&completed, Some("response.completed")));
                self.sequence += 1;
                frames
            }
        }
    }

    /// Per-format error frame(s) after a failure. Only the OpenAI shape
    /// ends with `data: [DONE]`; Anthropic and Responses end with the
    /// single error event and no terminal marker.
    pub fn error_frames(&self, code: &str, message: &str) -> Vec<String> {
        match self.fmt {
            StreamFormat::Openai => openai_error(code, message),
            StreamFormat::Anthropic => vec![sse_frame(
                &format!(
                    r#"{{"type":"error","error":{{"type":"api_error","message":{}}}}}"#,
                    esc(message),
                ),
                Some("error"),
            )],
            StreamFormat::Responses => vec![sse_frame(
                &format!(
                    r#"{{"type":"error","code":{code},"message":{msg}}}"#,
                    code = esc(code),
                    msg = esc(message),
                ),
                Some("error"),
            )],
        }
    }
}

/// Anthropic `message_start` frame (insertion order preserved).
pub fn anthropic_message_start(stream_id: &str, model: &str) -> String {
    sse_frame(
        &format!(
            concat!(
                r#"{{"type":"message_start","message":{{"id":"{id}","type":"message","role":"assistant","model":{model},"content":[],"stop_reason":null,"stop_sequence":null,"usage":{{"input_tokens":0,"output_tokens":0}}}}}}"#
            ),
            id = stream_id,
            model = esc(model),
        ),
        Some("message_start"),
    )
}

fn esc(s: &str) -> String {
    serde_json::to_string(s).unwrap_or_default()
}

// --- non-streaming per-format payloads ---------------------------------------

/// `_responses_payload` parity (router.py).
pub fn responses_payload(
    model_identifier: &str,
    text: &str,
    tool_calls: &[serde_json::Value],
    tokens: &UsageTokens,
    total_tokens: i64,
    created_at: i64,
    response_id: &str,
) -> serde_json::Value {
    let mut output_items = vec![serde_json::json!({
        "type": "message",
        "id": format!("msg_{}", &uuid::Uuid::new_v4().simple().to_string()[..24]),
        "status": "completed",
        "role": "assistant",
        "content": [{"type": "output_text", "text": text, "annotations": []}],
    })];
    for (pos, call) in tool_calls.iter().enumerate() {
        let id = call.get("id").and_then(|v| v.as_str()).unwrap_or("");
        let id = if id.is_empty() {
            format!("call_{pos}")
        } else {
            id.to_string()
        };
        let name = call
            .get("name")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();
        let arguments = match call.get("arguments") {
            Some(serde_json::Value::String(s)) => s.clone(),
            Some(v) => serde_json::to_string(v).unwrap_or_default(),
            None => String::new(),
        };
        output_items.push(serde_json::json!({
            "type": "function_call",
            "id": id, "call_id": id, "name": name, "arguments": arguments,
        }));
    }
    let mut usage = serde_json::json!({
        "input_tokens": tokens.prompt,
        "output_tokens": tokens.completion,
        "total_tokens": total_tokens,
    });
    if tokens.cache_read != 0 {
        usage["input_tokens_details"] = serde_json::json!({"cached_tokens": tokens.cache_read});
    }
    // NOTE: Python dict order is id, object, created_at, status, model,
    // output, output_text, usage. serde_json::Map sorts keys; consumers
    // parse JSON so order is not wire-significant for non-streaming bodies.
    serde_json::json!({
        "id": response_id,
        "object": "response",
        "created_at": created_at,
        "status": "completed",
        "model": model_identifier,
        "output": output_items,
        "output_text": text,
        "usage": usage,
    })
}

/// `_anthropic_payload` parity (router.py). Tool `arguments` are parsed
/// as JSON when they are a non-blank string; unparseable arguments travel
/// as the raw string, and missing or blank arguments become `{}`.
pub fn anthropic_payload(
    model_identifier: &str,
    text: &str,
    tool_calls: &[serde_json::Value],
    tokens: &UsageTokens,
    message_id: &str,
) -> serde_json::Value {
    let mut content = vec![];
    if !text.is_empty() {
        content.push(serde_json::json!({"type": "text", "text": text}));
    }
    for (pos, call) in tool_calls.iter().enumerate() {
        let id = call.get("id").and_then(|v| v.as_str()).unwrap_or("");
        let id = if id.is_empty() {
            format!("call_{pos}")
        } else {
            id.to_string()
        };
        let name = call
            .get("name")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string();
        let input = match call.get("arguments").and_then(|v| v.as_str()) {
            Some(s) if !s.trim().is_empty() => {
                serde_json::from_str(s).unwrap_or(serde_json::Value::String(s.to_string()))
            }
            _ => serde_json::json!({}),
        };
        content
            .push(serde_json::json!({"type": "tool_use", "id": id, "name": name, "input": input}));
    }
    let mut usage = serde_json::json!({
        "input_tokens": tokens.prompt,
        "output_tokens": tokens.completion,
    });
    if tokens.cache_read != 0 {
        usage["cache_read_input_tokens"] = serde_json::Value::from(tokens.cache_read);
    }
    if tokens.cache_write != 0 {
        usage["cache_creation_input_tokens"] = serde_json::Value::from(tokens.cache_write);
    }
    serde_json::json!({
        "id": message_id,
        "type": "message",
        "role": "assistant",
        "model": model_identifier,
        "content": content,
        "stop_reason": if tool_calls.is_empty() { "end_turn" } else { "tool_use" },
        "stop_sequence": serde_json::Value::Null,
        "usage": usage,
    })
}
