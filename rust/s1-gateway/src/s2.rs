//! S1→S2 invoke client (`POST /internal/v1/invoke`, §4).
//!
//! Contract: `UnifiedProviderRequest` (+ `credential_ref`, never raw secrets),
//! streaming relay of `ProviderStreamChunk` frames with backpressure, cancel =
//! connection drop, provider timeout family table, no retry after the first
//! streamed byte. Stubbed for tests; `ReqwestS2` is the cutover path.

use crate::{
    costing::UsageTokens,
    error::{classify_provider_failure, AppError},
};
use async_trait::async_trait;
use futures::{StreamExt, TryStreamExt};
use serde::{Deserialize, Serialize};
use std::pin::Pin;

/// Subset of `UnifiedProviderRequest` the edge forwards (§4).
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct InvokeRequest {
    pub endpoint: String,
    pub model_identifier: String,
    pub messages: Vec<InvokeMessage>,
    #[serde(default)]
    pub stream: bool,
    #[serde(default)]
    pub system: Option<String>,
    #[serde(default)]
    pub max_tokens: Option<i64>,
    #[serde(default)]
    pub temperature: Option<f64>,
    #[serde(default)]
    pub top_p: Option<f64>,
    #[serde(default)]
    pub tools: Option<serde_json::Value>,
    #[serde(default)]
    pub request_id: String,
    #[serde(default)]
    pub deadline_ms: u64,
    #[serde(default)]
    pub credential_ref: Option<CredentialRef>,
    #[serde(default)]
    pub service_identity: String,
    #[serde(default)]
    pub idempotency_key: Option<String>,
    #[serde(default)]
    pub response_format: String,
}

/// Short-lived single-use broker ref (§17): opaque, bound to request_id,
/// never the secret, never persisted outside the in-flight span.
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct CredentialRef {
    #[serde(rename = "ref")]
    pub reference: String,
    #[serde(default)]
    pub expires_at: Option<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct InvokeMessage {
    pub role: String,
    pub content: String,
}

/// Verbatim `StreamChunk` (`adapters/base.py:40-53`).
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ProviderStreamChunk {
    #[serde(default)]
    pub delta: String,
    #[serde(default)]
    pub prompt_tokens: Option<i64>,
    #[serde(default)]
    pub completion_tokens: Option<i64>,
    #[serde(default)]
    pub total_tokens: Option<i64>,
    #[serde(default)]
    pub cache_read_tokens: Option<i64>,
    #[serde(default)]
    pub cache_write_tokens: Option<i64>,
    #[serde(default)]
    pub reasoning_tokens: Option<i64>,
    #[serde(default)]
    pub images: Vec<serde_json::Value>,
    #[serde(default)]
    pub tool_call_delta: Option<serde_json::Value>,
    #[serde(default)]
    pub finish_reason: Option<String>,
}

/// Verbatim `ChatResult` (`adapters/base.py:57-70`).
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ChatResultData {
    #[serde(default)]
    pub text: String,
    #[serde(default)]
    pub prompt_tokens: i64,
    #[serde(default)]
    pub completion_tokens: i64,
    #[serde(default)]
    pub total_tokens: i64,
    #[serde(default)]
    pub cache_read_tokens: i64,
    #[serde(default)]
    pub cache_write_tokens: i64,
    #[serde(default)]
    pub reasoning_tokens: i64,
    #[serde(default)]
    pub tool_calls: Vec<serde_json::Value>,
    #[serde(default)]
    pub finish_reason: Option<String>,
}

impl ChatResultData {
    pub fn usage(&self) -> UsageTokens {
        UsageTokens {
            prompt: self.prompt_tokens,
            completion: self.completion_tokens,
            cache_read: self.cache_read_tokens,
            cache_write: self.cache_write_tokens,
            reasoning: self.reasoning_tokens,
        }
    }
    /// Terminal usage extraction: last-seen wins (`base.py:218-245`).
    pub fn absorb(&mut self, chunk: &ProviderStreamChunk) {
        self.text.push_str(&chunk.delta);
        if chunk.finish_reason.is_some() {
            self.finish_reason = chunk.finish_reason.clone();
        }
        if let Some(v) = chunk.prompt_tokens {
            self.prompt_tokens = v;
        }
        if let Some(v) = chunk.completion_tokens {
            self.completion_tokens = v;
        }
        if let Some(v) = chunk.total_tokens {
            self.total_tokens = v;
        }
        if let Some(v) = chunk.cache_read_tokens {
            self.cache_read_tokens = v;
        }
        if let Some(v) = chunk.cache_write_tokens {
            self.cache_write_tokens = v;
        }
        if let Some(v) = chunk.reasoning_tokens {
            self.reasoning_tokens = v;
        }
        accumulate_tool_call(&mut self.tool_calls, chunk.tool_call_delta.as_ref());
    }
}

/// Tool-call fragments accumulate by id/index (`base.py:248-267`); the
/// fragment `index` is stripped in the normalized result.
pub fn accumulate_tool_call(calls: &mut Vec<serde_json::Value>, delta: Option<&serde_json::Value>) {
    let Some(d) = delta else { return };
    let key = d
        .get("id")
        .and_then(|v| v.as_str())
        .map(|s| format!("id:{s}"))
        .unwrap_or_else(|| {
            let idx = d
                .get("index")
                .and_then(|v| v.as_i64())
                .unwrap_or(calls.len() as i64);
            format!("index:{idx}")
        });
    let pos = calls
        .iter()
        .position(|c| c.get("_key").and_then(|v| v.as_str()) == Some(&key));
    let pos = match pos {
        Some(p) => p,
        None => {
            calls.push(serde_json::json!({
                "_key": key,
                "id": d.get("id").and_then(|v| v.as_str()).unwrap_or(""),
                "name": d.get("name").and_then(|v| v.as_str()).unwrap_or(""),
                "arguments": "",
            }));
            calls.len() - 1
        }
    };
    if let Some(id) = d.get("id").and_then(|v| v.as_str()) {
        if !id.is_empty() {
            calls[pos]["id"] = serde_json::Value::String(id.into());
        }
    }
    if let Some(name) = d.get("name").and_then(|v| v.as_str()) {
        if !name.is_empty() && calls[pos]["name"].as_str() == Some("") {
            calls[pos]["name"] = serde_json::Value::String(name.into());
        }
    }
    if let Some(args) = d.get("arguments_delta").and_then(|v| v.as_str()) {
        let cur = calls[pos]["arguments"].as_str().unwrap_or("").to_string();
        calls[pos]["arguments"] = serde_json::Value::String(cur + args);
    }
}

pub type ChunkStream =
    Pin<Box<dyn futures::Stream<Item = Result<ProviderStreamChunk, AppError>> + Send>>;

#[async_trait]
pub trait StreamUpstream: Clone + Send + Sync + 'static {
    /// Streaming invoke. Cancel = drop the stream (connection drop parity).
    /// No retry after the first yielded byte (`breaker` parity).
    async fn invoke_stream(
        &self,
        req: &InvokeRequest,
        timeout_secs: f64,
    ) -> Result<ChunkStream, AppError>;
    async fn invoke_once(
        &self,
        req: &InvokeRequest,
        timeout_secs: f64,
    ) -> Result<ChatResultData, AppError>;
}

/// Canned upstream for tests: replays a fixed chunk sequence.
#[derive(Debug, Clone, Default)]
pub struct StubS2 {
    pub chunks: Vec<ProviderStreamChunk>,
    pub error: Option<String>,
    pub calls: std::sync::Arc<tokio::sync::Mutex<Vec<InvokeRequest>>>,
}

impl StubS2 {
    pub fn with_chunks(chunks: Vec<ProviderStreamChunk>) -> Self {
        Self {
            chunks,
            ..Default::default()
        }
    }
}

#[async_trait]
impl StreamUpstream for StubS2 {
    async fn invoke_stream(&self, req: &InvokeRequest, _t: f64) -> Result<ChunkStream, AppError> {
        self.calls.lock().await.push(req.clone());
        match &self.error {
            Some(e) => Err(classify_provider_failure(e, None)),
            None => {
                let chunks = self.chunks.clone();
                Ok(Box::pin(futures::stream::iter(chunks.into_iter().map(Ok))))
            }
        }
    }
    async fn invoke_once(&self, req: &InvokeRequest, _t: f64) -> Result<ChatResultData, AppError> {
        self.calls.lock().await.push(req.clone());
        match &self.error {
            Some(e) => Err(classify_provider_failure(e, None)),
            None => {
                let mut acc = ChatResultData::default();
                for c in &self.chunks {
                    acc.absorb(c);
                }
                Ok(acc)
            }
        }
    }
}

/// Cutover HTTP client: `POST {s2}/internal/v1/invoke`, SSE `data:` frames.
#[derive(Debug, Clone)]
pub struct ReqwestS2 {
    pub base_url: String,
    client: reqwest::Client,
}

impl ReqwestS2 {
    pub fn new(base_url: &str) -> Self {
        Self {
            base_url: base_url.trim_end_matches('/').into(),
            client: reqwest::Client::new(),
        }
    }

    async fn post(
        &self,
        req: &InvokeRequest,
        timeout_secs: f64,
    ) -> Result<reqwest::Response, AppError> {
        let resp = self
            .client
            .post(format!("{}/internal/v1/invoke", self.base_url))
            .timeout(std::time::Duration::from_secs_f64(timeout_secs.max(0.001)))
            .header("x-request-id", &req.request_id)
            .header("x-deadline-ms", req.deadline_ms.max(1).to_string())
            .header("x-service-name", &req.service_identity)
            .json(req)
            .send()
            .await
            .map_err(|e| {
                if e.is_timeout() {
                    AppError::timeout(format!("s2 invoke timed out: {e}"))
                } else {
                    classify_provider_failure(&e.to_string(), e.status().map(|s| s.as_u16() as i64))
                }
            })?;
        if !resp.status().is_success() {
            let status = resp.status().as_u16() as i64;
            let text = resp.text().await.unwrap_or_default();
            // Proxy backend status codes unchanged on internal calls: surface
            // the body, keep the provider signal on provider_status.
            return Err(
                classify_provider_failure(&text, Some(status)).with_provider(Some(status), None)
            );
        }
        Ok(resp)
    }
}

#[async_trait]
impl StreamUpstream for ReqwestS2 {
    async fn invoke_stream(
        &self,
        req: &InvokeRequest,
        timeout_secs: f64,
    ) -> Result<ChunkStream, AppError> {
        let resp = self.post(req, timeout_secs).await?;
        let byte_stream = resp
            .bytes_stream()
            .map_err(|e| classify_provider_failure(&e.to_string(), None));
        // SSE `data:` frame splitter with backpressure; cancel = drop.
        let chunk_stream = async_stream::stream! {
            let mut buf = String::new();
            futures::pin_mut!(byte_stream);
            while let Some(item) = byte_stream.next().await {
                let bytes = item?;
                buf.push_str(&String::from_utf8_lossy(&bytes));
                while let Some(idx) = buf.find("\n\n") {
                    let frame = buf[..idx].to_string();
                    buf = buf[idx + 2..].to_string();
                    for line in frame.lines() {
                        let data = line.strip_prefix("data:").map(|s| s.trim()).unwrap_or("");
                        if data.is_empty() || data == "[DONE]" { continue; }
                        match serde_json::from_str::<ProviderStreamChunk>(data) {
                            Ok(chunk) => yield Ok(chunk),
                            Err(e) => yield Err(classify_provider_failure(&e.to_string(), None)),
                        }
                    }
                }
            }
        };
        Ok(Box::pin(chunk_stream))
    }
    async fn invoke_once(
        &self,
        req: &InvokeRequest,
        timeout_secs: f64,
    ) -> Result<ChatResultData, AppError> {
        let resp = self
            .post(
                &InvokeRequest {
                    stream: false,
                    ..req.clone()
                },
                timeout_secs,
            )
            .await?;
        resp.json::<ChatResultData>()
            .await
            .map_err(|e| classify_provider_failure(&e.to_string(), None))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn absorb_last_seen_wins_and_strips_index() {
        let mut acc = ChatResultData::default();
        acc.absorb(&ProviderStreamChunk {
            delta: "Hi".into(),
            prompt_tokens: Some(5),
            ..Default::default()
        });
        acc.absorb(&ProviderStreamChunk {
            delta: " there".into(),
            completion_tokens: Some(3),
            total_tokens: Some(8),
            finish_reason: Some("stop".into()),
            ..Default::default()
        });
        assert_eq!(acc.text, "Hi there");
        assert_eq!(acc.prompt_tokens, 5);
        assert_eq!(acc.total_tokens, 8);
        assert_eq!(acc.finish_reason.as_deref(), Some("stop"));
    }
    #[test]
    fn tool_call_fragments_accumulate_by_id() {
        let mut calls = vec![];
        accumulate_tool_call(
            &mut calls,
            Some(
                &serde_json::json!({"index": 0, "id": "c1", "name": "f", "arguments_delta": "{\"a\":"}),
            ),
        );
        accumulate_tool_call(
            &mut calls,
            Some(&serde_json::json!({"index": 0, "id": "c1", "arguments_delta": "1}"})),
        );
        assert_eq!(calls.len(), 1);
        assert_eq!(calls[0]["arguments"], "{\"a\":1}");
        assert!(calls[0].get("index").is_none());
    }
}
