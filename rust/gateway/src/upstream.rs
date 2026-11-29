//! Provider-runtime invoke client (`POST /internal/v1/invoke`, §4).
//!
//! Contract: `UnifiedProviderRequest` (+ `credential_ref`, never raw secrets),
//! streaming relay of `ProviderStreamChunk` frames with backpressure, cancel =
//! connection drop, provider timeout family table, no retry after the first
//! streamed byte. Stubbed for tests; `ReqwestUpstream` is the cutover path.

use crate::{
    costing::UsageTokens,
    error::{classify_provider_failure, AppError},
};
use async_trait::async_trait;
use futures::{StreamExt, TryStreamExt};
use serde::{Deserialize, Serialize};
use std::pin::Pin;

/// Subset of `UnifiedProviderRequest` the edge forwards (§4).
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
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
    pub stop: Option<Vec<String>>,
    #[serde(default)]
    pub tools: Option<serde_json::Value>,
    #[serde(default)]
    pub tool_choice: Option<serde_json::Value>,
    #[serde(default)]
    pub reasoning_level: Option<String>,
    #[serde(default)]
    pub prompt: String,
    #[serde(default = "empty_json_object")]
    pub media_options: serde_json::Value,
    #[serde(default = "empty_json_object")]
    pub raw: serde_json::Value,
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

fn empty_json_object() -> serde_json::Value {
    serde_json::Value::Object(serde_json::Map::new())
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct InvokeMessage {
    pub role: String,
    pub content: String,
    /// Wire tool payloads the translators stash here (`adapters/base.py:31-36`).
    #[serde(default = "empty_json_object")]
    pub extra: serde_json::Value,
    /// Media parts (fingerprint uses kind/mime/len only, never bytes).
    #[serde(default)]
    pub media: Vec<MediaFingerprint>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct MediaFingerprint {
    #[serde(default)]
    pub kind: String,
    #[serde(default)]
    pub mime: String,
    #[serde(default)]
    pub len: i64,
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
    /// Terminal usage extraction: last-seen wins (`adapters/base.py:218-245`).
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

/// Normalized tool calls with the fragment `index` stripped
/// (`adapters/base.py:242-243`): `[{id, name, arguments}]` (arguments is a JSON string).
/// Empty ids fall back to `call_{pos}` at the call site (Python parity).
pub fn normalized_tool_calls(calls: &[serde_json::Value]) -> Vec<serde_json::Value> {
    calls
        .iter()
        .map(|c| {
            serde_json::json!({
                "id": c.get("id").and_then(|v| v.as_str()).unwrap_or(""),
                "name": c.get("name").and_then(|v| v.as_str()).unwrap_or(""),
                "arguments": c.get("arguments").and_then(|v| v.as_str()).unwrap_or(""),
            })
        })
        .collect()
}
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
pub struct StubUpstream {
    pub chunks: Vec<ProviderStreamChunk>,
    pub error: Option<String>,
    pub calls: std::sync::Arc<tokio::sync::Mutex<Vec<InvokeRequest>>>,
}

impl StubUpstream {
    pub fn with_chunks(chunks: Vec<ProviderStreamChunk>) -> Self {
        Self {
            chunks,
            ..Default::default()
        }
    }
}

#[async_trait]
impl StreamUpstream for StubUpstream {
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

/// Cutover HTTP client: `POST {invoke}/internal/v1/invoke`, SSE `data:` frames.
///
/// BUG-1: every request carries `Authorization: Bearer <INTERNAL_SERVICE_TOKEN>`
/// (provider-runtime `require_internal_auth`: 401 without it, 503 when unset server-side)
/// plus the split §3 service headers. An empty token fails closed with 503
/// locally — provider-runtime is never sent an unauthenticated request.
#[derive(Debug, Clone)]
pub struct ReqwestUpstream {
    pub base_url: String,
    pub internal_token: String,
    client: reqwest::Client,
}

/// Split `gateway/0.1.0` into (`gateway`, `0.1.0`) for the separate
/// `X-Service-Name` / `X-Service-Version` headers (`clients/transport.py` parity).
pub fn split_service_identity(identity: &str) -> (String, String) {
    match identity.split_once('/') {
        Some((name, version)) => (name.to_string(), version.to_string()),
        None => (identity.to_string(), "0.1.0".to_string()),
    }
}

impl ReqwestUpstream {
    pub fn new(base_url: &str, internal_token: &str) -> Self {
        Self {
            base_url: base_url.trim_end_matches('/').into(),
            internal_token: internal_token.to_string(),
            client: reqwest::Client::new(),
        }
    }

    async fn post(
        &self,
        req: &InvokeRequest,
        timeout_secs: f64,
    ) -> Result<reqwest::Response, AppError> {
        // Fail closed before sending: no token ⇒ 503, never an unauthenticated
        // request on the wire.
        if self.internal_token.trim().is_empty() {
            return Err(AppError::new(
                crate::error::ErrorCode::DatabaseError,
                503,
                "internal service token not configured",
            ));
        }
        let (service_name, service_version) = split_service_identity(&req.service_identity);
        let resp = self
            .client
            .post(format!("{}/internal/v1/invoke", self.base_url))
            .timeout(std::time::Duration::from_secs_f64(timeout_secs.max(0.001)))
            .header("x-request-id", &req.request_id)
            .header("x-deadline-ms", req.deadline_ms.max(1).to_string())
            .header("x-service-name", service_name)
            .header("x-service-version", service_version)
            .header(
                "authorization",
                format!("Bearer {}", self.internal_token.trim()),
            )
            .json(req)
            .send()
            .await
            .map_err(|e| {
                // M2: the transport timeout flag travels with the error even
                // when the message carries no timeout wording.
                crate::error::classify_provider_failure_with_timeout(
                    &e.to_string(),
                    e.status().map(|s| s.as_u16() as i64),
                    e.is_timeout(),
                )
            })?;
        if !resp.status().is_success() {
            let status = resp.status().as_u16() as i64;
            let text = resp.text().await.unwrap_or_default();
            return Err(classify_upstream_error(status, &text));
        }
        Ok(resp)
    }
}

/// Gateway→provider-runtime contract §7 error mapping (pure, unit-tested): a 502 carrying the
/// classified internal envelope propagates provider-runtime's code/message/retryable
/// (provider taxonomy), never re-derived from the transport status — the
/// same classification the same-process Python edge surfaces.
/// Infra statuses (401/404/503) keep transport classification (fail-closed;
/// internal auth/topology never leaks to edge clients).
pub fn classify_upstream_error(status: i64, text: &str) -> AppError {
    if status == 502 {
        if let Ok(v) = serde_json::from_str::<serde_json::Value>(text) {
            let code = v
                .get("error")
                .and_then(|e| e.get("code"))
                .and_then(|c| c.as_str())
                .unwrap_or("");
            let provider_taxonomy = matches!(
                code,
                "PROVIDER_ERROR"
                    | "MODEL_UNAVAILABLE"
                    | "MODEL_NOT_FOUND"
                    | "INVALID_CREDENTIALS"
                    | "TIMEOUT"
                    | "RATE_LIMITED"
            );
            if provider_taxonomy {
                let msg = v
                    .get("error")
                    .and_then(|e| e.get("message"))
                    .and_then(|m| m.as_str())
                    .unwrap_or("provider failed");
                let retry = v
                    .get("error")
                    .and_then(|e| e.get("retryable"))
                    .and_then(|r| r.as_bool())
                    .unwrap_or(true);
                let err_code: crate::error::ErrorCode =
                    serde_json::from_value(serde_json::Value::String(code.into()))
                        .unwrap_or(crate::error::ErrorCode::ProviderError);
                let pst = v.get("provider_status").and_then(|s| s.as_i64());
                let pcode = v
                    .get("provider_code")
                    .and_then(|c| c.as_str())
                    .map(str::to_string);
                let mut e = AppError::new(err_code, 502, msg);
                e.retryable = retry;
                return e.with_provider(pst, pcode);
            }
        }
    }
    // Proxy backend status codes unchanged on internal calls: surface
    // the body, keep the provider signal on provider_status.
    classify_provider_failure(text, Some(status)).with_provider(Some(status), None)
}

#[async_trait]
impl StreamUpstream for ReqwestUpstream {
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
    fn s2_envelope_propagates_provider_taxonomy() {
        // Live provider-runtime 502 envelope (stub 500 through runtime_app): the edge
        // surfaces provider-runtime's code/message, not a transport re-classification.
        let body = r#"{"success":false,"error":{"code":"PROVIDER_ERROR","message":"provider error 500: boom","retryable":true,"timestamp":"2026-11-27T00:00:00Z"},"provider_status":500,"provider_code":null,"request_id":"r"}"#;
        let e = classify_upstream_error(502, body);
        assert_eq!(e.code, crate::error::ErrorCode::ProviderError);
        assert_eq!(e.status, 502);
        assert_eq!(e.message, "provider error 500: boom");
        assert!(e.retryable);
        assert_eq!(e.provider_status, Some(500));
        // Non-envelope 502 still maps transport-side (MODEL_UNAVAILABLE).
        let e2 = classify_upstream_error(502, "upstream exploded");
        assert_eq!(e2.code, crate::error::ErrorCode::ModelUnavailable);
        // provider-runtime infra 404 (redeem) never becomes an edge 404: transport
        // classification keeps it a 502 MODEL_NOT_FOUND (fail-closed).
        let e3 = classify_upstream_error(
            404,
            r#"{"success":false,"error":{"code":"NOT_FOUND","message":"credential ref unknown","retryable":false}}"#,
        );
        assert_eq!(e3.status, 502);
        assert_eq!(e3.code, crate::error::ErrorCode::ModelNotFound);
        // provider-runtime infra 401 (bad internal token) never becomes an edge 401.
        let e4 = classify_upstream_error(
            401,
            r#"{"success":false,"error":{"code":"UNAUTHENTICATED","message":"invalid internal service token"}}"#,
        );
        assert_eq!(e4.status, 502);
    }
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

#[cfg(test)]
mod live_shape_tests {
    use super::*;
    use std::{
        collections::HashMap,
        sync::{Arc, Mutex},
    };

    type Hit = (HashMap<String, String>, serde_json::Value);

    async fn mock_upstream() -> (String, Arc<Mutex<Vec<Hit>>>) {
        let hits: Arc<Mutex<Vec<Hit>>> = Arc::new(Mutex::new(vec![]));
        let h = hits.clone();
        let app = axum::Router::new().route(
            "/internal/v1/invoke",
            axum::routing::post(
                move |headers: axum::http::HeaderMap, body: axum::Json<serde_json::Value>| async move {
                    let mut map = HashMap::new();
                    for (k, v) in &headers {
                        map.insert(k.to_string(), v.to_str().unwrap_or("").to_string());
                    }
                    h.lock().unwrap().push((map, body.0.clone()));
                    // Minimal §6 body; provider-runtime would stream SSE for stream=true.
                    axum::Json(serde_json::json!({
                        "text": "ok", "prompt_tokens": 1, "completion_tokens": 1,
                        "total_tokens": 2, "finish_reason": "stop",
                    }))
                },
            ),
        );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        tokio::spawn(async move { axum::serve(listener, app).await });
        (format!("http://{addr}"), hits)
    }

    fn invoke() -> InvokeRequest {
        InvokeRequest {
            endpoint: "chat_completions".into(),
            model_identifier: "openai/m".into(),
            messages: vec![InvokeMessage {
                role: "user".into(),
                content: "hi".into(),
                ..Default::default()
            }],
            stream: false,
            request_id: "req-9".into(),
            deadline_ms: 5000,
            credential_ref: Some(CredentialRef {
                reference: "vault:s3-cred:abc".into(),
                expires_at: Some("2026-11-27T00:05:00+00:00".into()),
            }),
            service_identity: "gateway/0.1.0".into(),
            response_format: "openai".into(),
            ..Default::default()
        }
    }

    #[tokio::test]
    async fn invoke_sends_auth_headers_and_credential_ref_dict() {
        let (base, hits) = mock_upstream().await;
        let s2 = ReqwestUpstream::new(&base, "internal-test-token");
        let out = s2.invoke_once(&invoke(), 5.0).await.unwrap();
        assert_eq!(out.text, "ok");
        let (headers, body) = &hits.lock().unwrap()[0];
        // BUG-1: internal bearer present (provider-runtime 401s without it).
        assert_eq!(
            headers.get("authorization").map(String::as_str),
            Some("Bearer internal-test-token")
        );
        // BUG-2: §3 headers present, split service name/version.
        assert_eq!(
            headers.get("x-request-id").map(String::as_str),
            Some("req-9")
        );
        assert_eq!(
            headers.get("x-deadline-ms").map(String::as_str),
            Some("5000")
        );
        assert_eq!(
            headers.get("x-service-name").map(String::as_str),
            Some("gateway")
        );
        assert_eq!(
            headers.get("x-service-version").map(String::as_str),
            Some("0.1.0")
        );
        // BUG-1: credential_ref is a dict (provider-runtime 422s on None/missing).
        let cref = body.get("credential_ref").expect("credential_ref attached");
        assert!(cref.is_object(), "ref must be a dict, never None");
        assert_eq!(
            cref.get("ref").and_then(|v| v.as_str()),
            Some("vault:s3-cred:abc")
        );
        assert!(cref.get("expires_at").and_then(|v| v.as_str()).is_some());
    }

    #[tokio::test]
    async fn empty_token_fails_closed_without_sending() {
        let (base, hits) = mock_upstream().await;
        let s2 = ReqwestUpstream::new(&base, "   ");
        let err = s2.invoke_once(&invoke(), 5.0).await.unwrap_err();
        assert_eq!(err.status, 503);
        assert!(
            hits.lock().unwrap().is_empty(),
            "nothing sent unauthenticated"
        );
        let err = s2
            .invoke_stream(&invoke(), 5.0)
            .await
            .map(|_| ())
            .unwrap_err();
        assert_eq!(err.status, 503);
        assert!(hits.lock().unwrap().is_empty());
    }
}
