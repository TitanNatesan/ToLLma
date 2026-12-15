//! Ingress translators port (`services/gateway/translators.py`):
//! `from_openai_chat` / `from_responses` / `from_anthropic_messages`.
//!
//! Validation messages are verbatim (422 parity). `raw` carries the full
//! body. Media parts carry the full base64 payload for provider-runtime
//! (`MediaPartIn`); the idempotency fingerprint hashes only the derived
//! kind/mime/len fingerprint, and `MediaPart`'s Debug redacts the bytes.

use crate::{
    error::AppError,
    upstream::{InvokeMessage, MediaPart},
};
use serde_json::Value;

const OPENAI_TOOL_KEYS: [&str; 5] = [
    "tool_calls",
    "function_call",
    "tool_call_id",
    "name",
    "call_id",
];
const TEXT_BLOCK_TYPES: [&str; 6] = [
    "text",
    "input_text",
    "output_text",
    "summary_text",
    "thinking",
    "tool_result",
];

/// A client request translated into the unified provider-invoke shape.
/// `raw` is the schema-normalized body that idempotency fingerprinting
/// hashes; `media_options` is always a JSON object (never null).
#[derive(Debug, Clone, Default)]
pub struct TranslatedRequest {
    pub endpoint: String,
    pub model_identifier: String,
    pub messages: Vec<InvokeMessage>,
    pub stream: bool,
    pub system: Option<String>,
    pub max_tokens: Option<i64>,
    pub temperature: Option<f64>,
    pub top_p: Option<f64>,
    pub stop: Option<Vec<String>>,
    pub tools: Option<Value>,
    pub tool_choice: Option<Value>,
    pub reasoning_level: Option<String>,
    pub prompt: String,
    pub media_options: Value,
    pub raw: Value,
    pub response_format: String,
}

fn body_of(payload: &Value) -> Result<&serde_json::Map<String, Value>, AppError> {
    payload
        .as_object()
        .ok_or_else(|| AppError::validation("request body must be a JSON object"))
}

fn required_str(body: &serde_json::Map<String, Value>, key: &str) -> Result<String, AppError> {
    match body.get(key) {
        Some(Value::String(s)) if !s.trim().is_empty() => Ok(s.trim().to_string()),
        _ => Err(AppError::validation(format!("{key} is required"))),
    }
}

// Numeric fields accept JSON numbers and numeric strings; integer fields
// truncate fractional numbers toward zero. Booleans are rejected with the
// same message as other non-numeric values.
fn optional_int(body: &serde_json::Map<String, Value>, key: &str) -> Result<Option<i64>, AppError> {
    match body.get(key) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::Bool(_)) => Err(AppError::validation(format!("{key} must be an integer"))),
        Some(Value::Number(n)) => n
            .as_i64()
            .or_else(|| n.as_f64().map(|f| f as i64))
            .map(Some)
            .ok_or_else(|| AppError::validation(format!("{key} must be an integer"))),
        Some(Value::String(s)) => s
            .trim()
            .parse::<i64>()
            .map(Some)
            .map_err(|_| AppError::validation(format!("{key} must be an integer"))),
        _ => Err(AppError::validation(format!("{key} must be an integer"))),
    }
}

fn optional_float(
    body: &serde_json::Map<String, Value>,
    key: &str,
) -> Result<Option<f64>, AppError> {
    match body.get(key) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::Bool(_)) => Err(AppError::validation(format!("{key} must be a number"))),
        Some(Value::Number(n)) => n
            .as_f64()
            .map(Some)
            .ok_or_else(|| AppError::validation(format!("{key} must be a number"))),
        Some(Value::String(s)) => s
            .trim()
            .parse::<f64>()
            .map(Some)
            .map_err(|_| AppError::validation(format!("{key} must be a number"))),
        _ => Err(AppError::validation(format!("{key} must be a number"))),
    }
}

fn stop_list(value: Option<&Value>, field: &str) -> Result<Option<Vec<String>>, AppError> {
    match value {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(s)) => Ok(Some(vec![s.clone()])),
        Some(Value::Array(items)) => {
            if items.iter().all(|i| i.is_string()) {
                Ok(Some(
                    items
                        .iter()
                        .filter_map(|i| i.as_str().map(str::to_string))
                        .collect(),
                ))
            } else {
                Err(AppError::validation(format!(
                    "{field} must be a string or a list of strings"
                )))
            }
        }
        _ => Err(AppError::validation(format!(
            "{field} must be a string or a list of strings"
        ))),
    }
}

fn tool_list(value: Option<&Value>) -> Result<Option<Value>, AppError> {
    match value {
        None | Some(Value::Null) => Ok(None),
        Some(Value::Array(items)) => {
            if items.iter().all(|i| i.is_object()) {
                Ok(Some(Value::Array(items.clone())))
            } else {
                Err(AppError::validation("tools entries must be objects"))
            }
        }
        _ => Err(AppError::validation("tools must be a list")),
    }
}

fn reasoning_level(body: &serde_json::Map<String, Value>) -> Result<Option<String>, AppError> {
    match body.get("reasoning_level") {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(s)) => Ok(if s.trim().is_empty() {
            None
        } else {
            Some(s.trim().to_string())
        }),
        _ => Err(AppError::validation("reasoning_level must be a string")),
    }
}

/// Pydantic `model_dump()` parity for the fingerprint-critical `raw` field.
///
/// The Python edge fingerprints `data.model_dump()`, not the verbatim body:
/// every schema-declared field is present (client value or schema default),
/// extras pass through (`extra="allow"`). Absent optionals therefore hash as
/// explicit nulls — `payload.clone()` alone diverges. `defaults` lists the
/// schema's `(field, default)` pairs; integer `temperature`/`top_p` values
/// are rewritten as floats (Pydantic coerces `1` → `1.0`).
fn dump_raw(payload: &Value, defaults: &[(&str, Value)]) -> Value {
    let mut map = payload.as_object().cloned().unwrap_or_default();
    for (key, default) in defaults {
        if !map.contains_key(*key) {
            map.insert((*key).to_string(), default.clone());
        }
    }
    for key in ["temperature", "top_p"] {
        if let Some(Value::Number(n)) = map.get(key) {
            if n.is_i64() || n.is_u64() {
                let f = n.as_f64().unwrap_or(0.0);
                if let Some(flt) = serde_json::Number::from_f64(f) {
                    map.insert(key.to_string(), Value::Number(flt));
                }
            }
        }
    }
    Value::Object(map)
}

fn content_text(content: Option<&Value>, field: &str) -> Result<String, AppError> {
    match content {
        None | Some(Value::Null) => Ok(String::new()),
        Some(Value::String(s)) => Ok(s.clone()),
        Some(Value::Array(blocks)) => {
            let mut parts = vec![];
            for (index, block) in blocks.iter().enumerate() {
                match block {
                    Value::String(s) => parts.push(s.clone()),
                    Value::Object(_) => {
                        let block_type = block.get("type").and_then(|v| v.as_str());
                        match block_type {
                            Some("image_url") | Some("input_image") => {} // media parts
                            // Parity with Python `_content_text` differs in both
                            // directions: (a) more permissive — the
                            // `text`-or-`content` fallback keeps untyped
                            // `{"content":"hi"}` blocks Python drops (it reads
                            // `text` only); (b) stricter — the TEXT_BLOCK_TYPES gate
                            // drops unknown typed blocks (`{"type":"foo","text":"hi"}`)
                            // that Python's else-branch keeps via `block.get("text")`.
                            // Neither direction has a failing vector; tightening
                            // either way would be a behavior change, so both stay.
                            _ => {
                                if let Some(Value::String(t)) =
                                    block.get("text").or_else(|| block.get("content"))
                                {
                                    if block_type
                                        .map(|t| TEXT_BLOCK_TYPES.contains(&t))
                                        .unwrap_or(true)
                                    {
                                        parts.push(t.clone());
                                    }
                                }
                            }
                        }
                    }
                    _ => {
                        return Err(AppError::validation(format!(
                            "{field}[{index}] must be a string or an object"
                        )));
                    }
                }
            }
            Ok(parts
                .into_iter()
                .filter(|p| !p.is_empty())
                .collect::<Vec<_>>()
                .join("\n"))
        }
        _ => Err(AppError::validation(format!(
            "{field} must be a string or a list of content parts"
        ))),
    }
}

/// `media_parts_from_openai` parity: data-URL images only. The full base64
/// payload rides along; `MediaPart::fingerprint` derives kind/mime/len.
/// Remote (non-`data:`) image URLs and malformed data URLs are silently
/// dropped — this translator never fetches URLs. A data URL whose header
/// carries no MIME type defaults to `image/png`.
fn media_from_openai(content: Option<&Value>) -> Vec<MediaPart> {
    let mut out = vec![];
    if let Some(Value::Array(blocks)) = content {
        for block in blocks {
            let is_image = matches!(
                block.get("type").and_then(|v| v.as_str()),
                Some("image_url") | Some("input_image")
            );
            if !is_image {
                continue;
            }
            let mut url = block.get("image_url");
            if let Some(Value::Object(o)) = url {
                url = o.get("url");
            }
            if let Some(Value::String(u)) = url {
                if let Some(rest) = u.strip_prefix("data:") {
                    if let Some((header, data)) = rest.split_once(',') {
                        let mime = header.split(';').next().unwrap_or("").to_string();
                        out.push(MediaPart {
                            kind: "image".into(),
                            mime_type: if mime.is_empty() {
                                "image/png".into()
                            } else {
                                mime
                            },
                            data_b64: data.to_string(),
                            filename: String::new(),
                        });
                    }
                }
            }
        }
    }
    out
}

fn openai_message(item: &Value, index: usize) -> Result<InvokeMessage, AppError> {
    let obj = item
        .as_object()
        .ok_or_else(|| AppError::validation(format!("messages[{index}] must be an object")))?;
    let role = match obj.get("role") {
        Some(Value::String(s)) if !s.trim().is_empty() => s.trim().to_string(),
        _ => {
            return Err(AppError::validation(format!(
                "messages[{index}].role is required"
            )))
        }
    };
    let mut extra = serde_json::Map::new();
    for key in OPENAI_TOOL_KEYS {
        if let Some(v) = obj.get(key) {
            if !v.is_null() {
                extra.insert(key.into(), v.clone());
            }
        }
    }
    Ok(InvokeMessage {
        role,
        content: content_text(obj.get("content"), &format!("messages[{index}].content"))?,
        extra: Value::Object(extra),
        media: media_from_openai(obj.get("content")),
    })
}

fn empty_obj() -> Value {
    Value::Object(serde_json::Map::new())
}

/// `POST /v1/chat/completions` body → unified fields (verbatim messages).
pub fn from_openai_chat(payload: &Value) -> Result<TranslatedRequest, AppError> {
    let body = body_of(payload)?;
    let model = required_str(body, "model")?;
    let messages = body.get("messages");
    let messages = match messages {
        Some(Value::Array(items)) if !items.is_empty() => items
            .iter()
            .enumerate()
            .map(|(i, item)| openai_message(item, i))
            .collect::<Result<Vec<_>, _>>()?,
        _ => return Err(AppError::validation("messages must be a non-empty list")),
    };
    let max_tokens = match optional_int(body, "max_tokens")? {
        Some(n) => Some(n),
        None => optional_int(body, "max_completion_tokens")?,
    };
    Ok(TranslatedRequest {
        endpoint: "chat_completions".into(),
        model_identifier: model,
        messages,
        stream: body
            .get("stream")
            .and_then(|v| v.as_bool())
            .unwrap_or(false),
        max_tokens,
        temperature: optional_float(body, "temperature")?,
        top_p: optional_float(body, "top_p")?,
        stop: stop_list(body.get("stop"), "stop")?,
        tools: tool_list(body.get("tools"))?,
        tool_choice: body.get("tool_choice").cloned(),
        reasoning_level: reasoning_level(body)?,
        // Provider-runtime requires `media_options` to be a JSON object;
        // an explicit null is rejected downstream with 422, so emit an
        // empty object when the public body carries no media options.
        media_options: empty_obj(),
        raw: dump_raw(
            payload,
            &[
                ("stream", Value::Bool(false)),
                ("max_tokens", Value::Null),
                ("max_completion_tokens", Value::Null),
                ("temperature", Value::Null),
                ("top_p", Value::Null),
                ("stop", Value::Null),
                ("tools", Value::Null),
                ("tool_choice", Value::Null),
            ],
        ),
        response_format: "openai".into(),
        ..Default::default()
    })
}

fn responses_item(item: &Value, index: usize) -> Result<Option<InvokeMessage>, AppError> {
    if let Some(s) = item.as_str() {
        return Ok(Some(InvokeMessage {
            role: "user".into(),
            content: s.to_string(),
            extra: empty_obj(),
            media: vec![],
        }));
    }
    let obj = item.as_object().ok_or_else(|| {
        AppError::validation(format!("input[{index}] must be a string or an object"))
    })?;
    match obj.get("type").and_then(|v| v.as_str()) {
        Some("function_call") | Some("function_call_output") => {
            let role = if obj.get("type").and_then(|v| v.as_str()) == Some("function_call") {
                "assistant"
            } else {
                "tool"
            };
            return Ok(Some(InvokeMessage {
                role: role.into(),
                content: String::new(),
                extra: serde_json::json!({"response_item": item}),
                media: vec![],
            }));
        }
        _ => {}
    }
    // Python `role = item.get("role") or "user"`: a missing, null, or empty
    // role coerces to "user"; a whitespace-only or non-string role is 422.
    // INTENTIONAL STRICTNESS (no oracle change): other falsy non-strings
    // (`0`/`False`/`[]`/`{}`) fall through Python's `or` to `"user"`, but
    // Rust 422s them like any non-string — a mistyped role is surfaced
    // verbatim instead of silently becoming `"user"`.
    let role = match obj.get("role") {
        None | Some(Value::Null) => "user".to_string(),
        Some(Value::String(s)) if s.is_empty() => "user".to_string(),
        Some(Value::String(s)) if !s.trim().is_empty() => s.trim().to_string(),
        _ => {
            return Err(AppError::validation(format!(
                "input[{index}].role must be a string"
            )))
        }
    };
    let content = obj.get("content").or_else(|| obj.get("text"));
    let mut extra = serde_json::Map::new();
    for key in OPENAI_TOOL_KEYS {
        if let Some(v) = obj.get(key) {
            if !v.is_null() {
                extra.insert(key.into(), v.clone());
            }
        }
    }
    Ok(Some(InvokeMessage {
        role,
        content: content_text(content, &format!("input[{index}].content"))?,
        extra: Value::Object(extra),
        media: media_from_openai(content),
    }))
}

/// `POST /v1/responses` body → unified fields.
pub fn from_responses(payload: &Value) -> Result<TranslatedRequest, AppError> {
    let body = body_of(payload)?;
    let model = required_str(body, "model")?;
    let messages = match body.get("input") {
        // Verbatim 422 parity: absent/null is "input is required"; a present
        // but misshapen value (incl. an empty list) is "must be ...".
        None | Some(Value::Null) => {
            return Err(AppError::validation("input is required"));
        }
        Some(Value::String(s)) => vec![InvokeMessage {
            role: "user".into(),
            content: s.clone(),
            extra: empty_obj(),
            media: vec![],
        }],
        Some(Value::Array(items)) if !items.is_empty() => items
            .iter()
            .enumerate()
            .map(|(i, item)| responses_item(item, i))
            .collect::<Result<Vec<_>, _>>()?
            .into_iter()
            .flatten()
            .collect(),
        _ => {
            return Err(AppError::validation(
                "input must be a string or a non-empty list of items",
            ))
        }
    };
    if messages.is_empty() {
        return Err(AppError::validation(
            "input must be a string or a non-empty list of items",
        ));
    }
    match body.get("instructions") {
        None | Some(Value::Null) | Some(Value::String(_)) => {}
        _ => return Err(AppError::validation("instructions must be a string")),
    }
    Ok(TranslatedRequest {
        endpoint: "responses".into(),
        model_identifier: model,
        messages,
        stream: body
            .get("stream")
            .and_then(|v| v.as_bool())
            .unwrap_or(false),
        system: body
            .get("instructions")
            .and_then(|v| v.as_str())
            .map(str::to_string),
        max_tokens: optional_int(body, "max_output_tokens")?,
        temperature: optional_float(body, "temperature")?,
        top_p: optional_float(body, "top_p")?,
        tools: tool_list(body.get("tools"))?,
        tool_choice: body.get("tool_choice").cloned(),
        reasoning_level: reasoning_level(body)?,
        // Provider-runtime requires `media_options` to be a JSON object;
        // an explicit null is rejected downstream with 422, so emit an
        // empty object when the public body carries no media options.
        media_options: empty_obj(),
        raw: dump_raw(
            payload,
            &[
                ("instructions", Value::Null),
                ("stream", Value::Bool(false)),
                ("max_output_tokens", Value::Null),
                ("temperature", Value::Null),
                ("top_p", Value::Null),
                ("tools", Value::Null),
                ("tool_choice", Value::Null),
            ],
        ),
        response_format: "responses".into(),
        ..Default::default()
    })
}

fn anthropic_system(value: Option<&Value>) -> Result<Option<String>, AppError> {
    match value {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(s)) => Ok(Some(s.clone())),
        Some(Value::Array(blocks)) => {
            let text = content_text(Some(&Value::Array(blocks.clone())), "system")?;
            Ok(if text.is_empty() { None } else { Some(text) })
        }
        _ => Err(AppError::validation(
            "system must be a string or a list of content blocks",
        )),
    }
}

/// Extract a base64 image from an Anthropic `image` block. Sources that
/// are not base64 (for example URL sources) return `None` and are not
/// carried into the invoke request; a base64 source without data is a 422.
fn anthropic_image(
    block: &serde_json::Map<String, Value>,
    field: &str,
) -> Result<Option<MediaPart>, AppError> {
    let source = block.get("source");
    match source {
        Some(Value::Object(s)) if s.get("type").and_then(|v| v.as_str()) == Some("base64") => {
            match s.get("data") {
                Some(Value::String(d)) if !d.is_empty() => Ok(Some(MediaPart {
                    kind: "image".into(),
                    mime_type: s
                        .get("media_type")
                        .and_then(|v| v.as_str())
                        .unwrap_or("image/png")
                        .to_string(),
                    data_b64: d.clone(),
                    filename: String::new(),
                })),
                _ => Err(AppError::validation(format!(
                    "{field}.source.data is required"
                ))),
            }
        }
        _ => Ok(None),
    }
}

fn anthropic_message(item: &Value, index: usize) -> Result<InvokeMessage, AppError> {
    let obj = item
        .as_object()
        .ok_or_else(|| AppError::validation(format!("messages[{index}] must be an object")))?;
    let role = match obj.get("role") {
        Some(Value::String(s)) if !s.trim().is_empty() => s.trim().to_string(),
        _ => {
            return Err(AppError::validation(format!(
                "messages[{index}].role is required"
            )))
        }
    };
    match obj.get("content") {
        None | Some(Value::Null) | Some(Value::String(_)) => Ok(InvokeMessage {
            role,
            content: obj
                .get("content")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string(),
            extra: empty_obj(),
            media: vec![],
        }),
        Some(Value::Array(blocks)) => {
            let mut texts = vec![];
            let mut media = vec![];
            let mut tool_blocks = vec![];
            for (block_index, block) in blocks.iter().enumerate() {
                let field = format!("messages[{index}].content[{block_index}]");
                match block {
                    Value::String(s) => texts.push(s.clone()),
                    Value::Object(b) => match b.get("type").and_then(|v| v.as_str()) {
                        Some("image") => {
                            if let Some(m) = anthropic_image(b, &field)? {
                                media.push(m);
                            }
                        }
                        Some("tool_use") => tool_blocks.push(Value::Object(b.clone())),
                        Some("tool_result") => {
                            tool_blocks.push(serde_json::json!({
                                "type": "tool_result",
                                "tool_use_id": b.get("tool_use_id"),
                                "content": b.get("content"),
                            }));
                            // Carried both ways: verbatim in the `extra` tool
                            // blocks above, and flattened to text here for
                            // consumers that only read message text.
                            texts
                                .push(content_text(b.get("content"), &format!("{field}.content"))?);
                        }
                        _ => {
                            if let Some(Value::String(t)) = b.get("text") {
                                texts.push(t.clone());
                            }
                        }
                    },
                    _ => {
                        return Err(AppError::validation(format!(
                            "{field} must be a string or an object"
                        )));
                    }
                }
            }
            Ok(InvokeMessage {
                role,
                content: texts.join("\n"),
                extra: if tool_blocks.is_empty() {
                    empty_obj()
                } else {
                    serde_json::json!({"blocks": tool_blocks})
                },
                media,
            })
        }
        _ => Err(AppError::validation(format!(
            "messages[{index}].content must be a string or a list of blocks"
        ))),
    }
}

/// `POST /v1/messages` body → unified fields (max_tokens required).
pub fn from_anthropic_messages(payload: &Value) -> Result<TranslatedRequest, AppError> {
    let body = body_of(payload)?;
    let model = required_str(body, "model")?;
    let max_tokens = optional_int(body, "max_tokens")?;
    match max_tokens {
        Some(n) if n > 0 => {}
        _ => return Err(AppError::validation("max_tokens is required")),
    }
    let messages = match body.get("messages") {
        Some(Value::Array(items)) if !items.is_empty() => items
            .iter()
            .enumerate()
            .map(|(i, item)| anthropic_message(item, i))
            .collect::<Result<Vec<_>, _>>()?,
        _ => return Err(AppError::validation("messages must be a non-empty list")),
    };
    Ok(TranslatedRequest {
        endpoint: "messages".into(),
        model_identifier: model,
        messages,
        stream: body
            .get("stream")
            .and_then(|v| v.as_bool())
            .unwrap_or(false),
        system: anthropic_system(body.get("system"))?,
        max_tokens,
        temperature: optional_float(body, "temperature")?,
        top_p: optional_float(body, "top_p")?,
        stop: stop_list(body.get("stop_sequences"), "stop_sequences")?,
        tools: tool_list(body.get("tools"))?,
        tool_choice: body.get("tool_choice").cloned(),
        reasoning_level: reasoning_level(body)?,
        // Provider-runtime requires `media_options` to be a JSON object;
        // an explicit null is rejected downstream with 422, so emit an
        // empty object when the public body carries no media options.
        media_options: empty_obj(),
        raw: dump_raw(
            payload,
            &[
                ("system", Value::Null),
                ("stream", Value::Bool(false)),
                ("temperature", Value::Null),
                ("top_p", Value::Null),
                ("stop_sequences", Value::Null),
                ("tools", Value::Null),
                ("tool_choice", Value::Null),
            ],
        ),
        response_format: "anthropic".into(),
        ..Default::default()
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn openai_body() -> Value {
        serde_json::json!({
            "model": "openai/gpt-4o-mini",
            "messages": [{"role": "user", "content": "hi"}],
        })
    }

    fn responses_body() -> Value {
        serde_json::json!({"model": "openai/gpt-4o-mini", "input": "hi"})
    }

    fn anthropic_body() -> Value {
        serde_json::json!({
            "model": "openai/gpt-4o-mini",
            "max_tokens": 64,
            "messages": [{"role": "user", "content": "hi"}],
        })
    }

    #[test]
    fn responses_input_absent_is_required_verbatim() {
        // Python `_responses`: missing/null input is "input is required";
        // a present but misshapen value keeps "must be ...".
        for body in [
            serde_json::json!({"model": "m"}),
            serde_json::json!({"model": "m", "input": null}),
        ] {
            let e = from_responses(&body).unwrap_err();
            assert_eq!(e.message, "input is required");
        }
        let e = from_responses(&serde_json::json!({"model": "m", "input": 42})).unwrap_err();
        assert_eq!(
            e.message,
            "input must be a string or a non-empty list of items"
        );
        let e = from_responses(&serde_json::json!({"model": "m", "input": []})).unwrap_err();
        assert_eq!(
            e.message,
            "input must be a string or a non-empty list of items"
        );
    }
    #[test]
    fn responses_blank_role_coerces_to_user() {
        // Python `item.get("role") or "user"`: "" coerces; whitespace and
        // non-string still 422 with the verbatim message.
        // Missing, explicit null, and "" all coerce to "user".
        let mut body = responses_body();
        body["input"] = serde_json::json!([{"content": "hi"}]);
        let t = from_responses(&body).unwrap();
        assert_eq!(t.messages[0].role, "user");
        for role in [serde_json::Value::Null, serde_json::json!("")] {
            let mut body = responses_body();
            body["input"] = serde_json::json!([{"role": role, "content": "hi"}]);
            let t = from_responses(&body).unwrap();
            assert_eq!(t.messages[0].role, "user");
        }
        let mut body = responses_body();
        body["input"] = serde_json::json!([{"role": "   ", "content": "hi"}]);
        let e = from_responses(&body).unwrap_err();
        assert!(e.message.contains("input[0].role must be a string"));
        let mut body = responses_body();
        body["input"] = serde_json::json!([{"role": 42, "content": "hi"}]);
        let e = from_responses(&body).unwrap_err();
        assert!(e.message.contains("input[0].role must be a string"));
    }
    #[test]
    fn translators_emit_dict_media_options_never_null() {
        // Provider-runtime rejects a null `media_options` with 422, so
        // translators must emit a JSON object.
        for t in [
            from_openai_chat(&openai_body()).unwrap(),
            from_responses(&responses_body()).unwrap(),
            from_anthropic_messages(&anthropic_body()).unwrap(),
        ] {
            assert!(
                t.media_options.is_object(),
                "media_options must be a dict, got {}",
                t.media_options
            );
            assert!(t.raw.is_object(), "raw must be the full body object");
            for m in &t.messages {
                assert!(m.extra.is_object(), "message extra must be a dict");
            }
        }
    }

    #[test]
    fn media_parts_carry_bytes_and_fingerprint_the_len() {
        let data = "aGVsbG8="; // base64 "hello"
        let body = serde_json::json!({
            "model": "openai/gpt-4o-mini",
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": "see"},
                {"type": "image_url", "image_url": {"url": format!("data:image/png;base64,{data}")}},
            ]}],
        });
        let t = from_openai_chat(&body).unwrap();
        let media = &t.messages[0].media;
        assert_eq!(media.len(), 1);
        assert_eq!(media[0].mime_type, "image/png");
        assert_eq!(media[0].data_b64, data);
        let fp = media[0].fingerprint();
        assert_eq!(fp.len, data.len() as i64);
        assert_eq!(fp.mime, "image/png");
    }

    #[test]
    fn translators_reject_bad_shapes_verbatim() {
        assert!(from_openai_chat(&serde_json::json!({"messages": []})).is_err());
        assert!(from_anthropic_messages(
            &serde_json::json!({"model": "m", "messages": [{"role": "user", "content": "x"}]})
        )
        .is_err());
        let e = from_openai_chat(&serde_json::json!({"model": "m", "messages": [{"role": 1}]}))
            .unwrap_err();
        assert!(e.message.contains("messages[0].role is required"));
    }
}
