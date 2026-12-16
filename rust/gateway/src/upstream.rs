//! Provider-runtime invoke client (`POST /internal/v1/invoke`).
//!
//! The gateway forwards a `UnifiedProviderRequest` carrying a
//! `credential_ref` (an opaque broker reference, never raw provider
//! secrets). Streaming responses are relayed as `ProviderStreamChunk`
//! values parsed from SSE `data:` frames; dropping the stream cancels the
//! call because the connection closes with it. The caller supplies the
//! effective timeout and outgoing budget (provider-family timeout, clamped
//! only by an explicit request deadline). This client performs no retries
//! itself: provider-runtime owns provider retries/breaker, and a caller must
//! not retry once streaming has begun. `StubUpstream` replays canned chunks
//! for tests; `ReqwestUpstream` is the production path.

use crate::{
    costing::UsageTokens,
    error::{classify_provider_failure, sanitize_error_message, AppError, ErrorCode},
    service_auth::ServiceTokenSource,
};
use async_trait::async_trait;
use futures::{StreamExt, TryStreamExt};
use serde::{Deserialize, Serialize};
use std::{pin::Pin, sync::Arc};

/// Subset of `UnifiedProviderRequest` the edge forwards (§4).
#[derive(Clone, Default, Serialize, Deserialize)]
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

/// Log-safe message view: role + content length + media fingerprints, never
/// text. `MediaPart`'s own `Debug` already redacts bytes; `extra` (wire tool
/// payloads) is length-only.
struct DebugMessages<'a>(&'a [InvokeMessage]);

impl std::fmt::Debug for DebugMessages<'_> {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        let mut list = f.debug_list();
        for m in self.0 {
            list.entry(&DebugMessage(m));
        }
        list.finish()
    }
}

struct DebugMessage<'a>(&'a InvokeMessage);

impl std::fmt::Debug for DebugMessage<'_> {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        let extra_len = serde_json::to_string(&self.0.extra)
            .map(|s| s.chars().count())
            .unwrap_or(0);
        f.debug_struct("InvokeMessage")
            .field("role", &self.0.role)
            .field("content_len", &self.0.content.chars().count())
            .field("media", &self.0.media)
            .field("extra_len", &extra_len)
            .finish()
    }
}

impl std::fmt::Debug for InvokeRequest {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        // `raw` is the full ingress body (data-URL media included): never
        // printed. `messages`/`system`/`prompt` are lengths/fingerprints only —
        // prompt text must never reach a log line.
        f.debug_struct("InvokeRequest")
            .field("endpoint", &self.endpoint)
            .field("model_identifier", &self.model_identifier)
            .field("messages", &DebugMessages(&self.messages))
            .field("stream", &self.stream)
            .field(
                "system_len",
                &self.system.as_ref().map(|s| s.chars().count()),
            )
            .field("max_tokens", &self.max_tokens)
            .field("temperature", &self.temperature)
            .field("top_p", &self.top_p)
            .field("stop", &self.stop)
            .field("tools", &self.tools)
            .field("tool_choice", &self.tool_choice)
            .field("reasoning_level", &self.reasoning_level)
            .field("prompt_len", &self.prompt.chars().count())
            .field("media_options", &self.media_options)
            .field("raw", &"<redacted>")
            .field("request_id", &self.request_id)
            .field("deadline_ms", &self.deadline_ms)
            .field("credential_ref", &self.credential_ref)
            .field("service_identity", &self.service_identity)
            .field("idempotency_key", &self.idempotency_key)
            .field("response_format", &self.response_format)
            .finish()
    }
}

/// Short-lived single-use broker reference: opaque, minted for one
/// request (bound to its request id server-side), never the raw secret,
/// and never persisted outside the in-flight request. `Debug` redacts
/// the reference so it never reaches a log line.
#[derive(Clone, Default, Serialize, Deserialize)]
pub struct CredentialRef {
    #[serde(rename = "ref")]
    pub reference: String,
    #[serde(default)]
    pub expires_at: Option<String>,
}

impl std::fmt::Debug for CredentialRef {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        // Redaction contract: the opaque ref never reaches a log line.
        // `expires_at` is not secret and stays visible for expiry debugging.
        f.debug_struct("CredentialRef")
            .field("ref", &"<redacted>")
            .field("expires_at", &self.expires_at)
            .finish()
    }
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
    /// Full media parts: provider-runtime needs `mime_type` + `data_b64`
    /// (`runtime_app/schemas.py::MediaPartIn`), not a fingerprint.
    #[serde(default)]
    pub media: Vec<MediaPart>,
}

/// One non-text attachment on the invoke contract (`MediaPartIn`).
/// Serializes the bytes (an empty `filename` is omitted on the wire);
/// `Debug` redacts them so they never reach a log line.
#[derive(Clone, Default, Serialize, Deserialize)]
pub struct MediaPart {
    #[serde(default)]
    pub kind: String,
    #[serde(default)]
    pub mime_type: String,
    #[serde(default)]
    pub data_b64: String,
    #[serde(default, skip_serializing_if = "String::is_empty")]
    pub filename: String,
}

impl std::fmt::Debug for MediaPart {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        // Redaction contract: kind/mime/length only, never data_b64.
        f.debug_struct("MediaPart")
            .field("kind", &self.kind)
            .field("mime_type", &self.mime_type)
            .field("len", &self.data_b64.len())
            .finish()
    }
}

impl MediaPart {
    /// Log/redaction view (`kind`/`mime`/`len`) — what the idempotency
    /// fingerprint and any log line may carry. Never the bytes.
    pub fn fingerprint(&self) -> MediaFingerprint {
        MediaFingerprint {
            kind: self.kind.clone(),
            mime: self.mime_type.clone(),
            len: self.data_b64.len() as i64,
        }
    }
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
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
/// Fold one streamed tool-call delta into the accumulated calls. Deltas
/// are matched by the `id` they carry, else by `index`, else appended as
/// a new call; the internal `_key` field records that identity and is
/// stripped by [`normalized_tool_calls`]. `arguments_delta` fragments
/// append to the call's JSON-string arguments, the first non-empty
/// `name` wins, and a non-empty `id` overwrites.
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
    /// Test seam: emit this many chunks, then a mid-stream error (if set).
    pub error_after_chunks: Option<usize>,
    pub calls: std::sync::Arc<tokio::sync::Mutex<Vec<InvokeRequest>>>,
    /// Recorded timeout seconds for each invoke call (test seam).
    pub timeouts: std::sync::Arc<tokio::sync::Mutex<Vec<f64>>>,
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
    async fn invoke_stream(&self, req: &InvokeRequest, t: f64) -> Result<ChunkStream, AppError> {
        self.calls.lock().await.push(req.clone());
        self.timeouts.lock().await.push(t);
        match &self.error {
            Some(e) => Err(classify_provider_failure(e, None)),
            None => {
                let chunks = self.chunks.clone();
                if let Some(after) = self.error_after_chunks {
                    let mut items: Vec<Result<ProviderStreamChunk, AppError>> =
                        chunks.into_iter().take(after).map(Ok).collect();
                    items.push(Err(classify_provider_failure(
                        "mid-stream provider failure",
                        Some(500),
                    )));
                    Ok(Box::pin(futures::stream::iter(items)))
                } else {
                    Ok(Box::pin(futures::stream::iter(chunks.into_iter().map(Ok))))
                }
            }
        }
    }
    async fn invoke_once(&self, req: &InvokeRequest, t: f64) -> Result<ChatResultData, AppError> {
        self.calls.lock().await.push(req.clone());
        self.timeouts.lock().await.push(t);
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

/// Maximum concurrent provider-runtime calls. A streaming call holds its
/// permit until the stream ends (or is dropped), not merely until the
/// response headers arrive; see `ReqwestUpstream::acquire_upstream_permit`.
pub const MAX_INFLIGHT_UPSTREAM: usize = 64;

/// SSE frame bounds (RS-04, bytes): a delimiter-free tail past
/// `MAX_SSE_FRAME_BYTES` is rejected; `MAX_SSE_BUFFERED_BYTES` backstops the
/// total unparsed tail. Generous next to real `ProviderStreamChunk` JSON.
const MAX_SSE_FRAME_BYTES: usize = 256 * 1024;
const MAX_SSE_BUFFERED_BYTES: usize = 4 * 1024 * 1024;
/// Compact the consumed prefix once it passes this size, keeping rechunk
/// amortized-linear (no per-frame reallocation of the tail).
const SSE_COMPACT_AFTER: usize = 64 * 1024;

/// Production upstream client: `POST {base_url}/internal/v1/invoke`, with
/// SSE `data:` frames on streaming calls. Every request carries an
/// `Authorization: Bearer` credential — the short-lived service JWT when
/// `SERVICE_JWT_SECRET` is configured, otherwise the shared internal
/// service token — plus the split service name/version headers. With
/// neither credential configured the call fails closed with 503 locally;
/// provider-runtime is never sent an unauthenticated request.
#[derive(Clone)]
pub struct ReqwestUpstream {
    pub base_url: String,
    pub internal_token: String,
    service_tokens: ServiceTokenSource,
    client: reqwest::Client,
    inflight: Arc<tokio::sync::Semaphore>,
}

impl std::fmt::Debug for ReqwestUpstream {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("ReqwestUpstream")
            .field("base_url", &self.base_url)
            .field("internal_token", &"<redacted>")
            .field("service_tokens", &self.service_tokens)
            .finish()
    }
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
        Self::with_max_inflight(base_url, internal_token, MAX_INFLIGHT_UPSTREAM)
    }

    pub fn with_max_inflight(base_url: &str, internal_token: &str, max_inflight: usize) -> Self {
        Self {
            base_url: base_url.trim_end_matches('/').into(),
            internal_token: internal_token.to_string(),
            service_tokens: ServiceTokenSource::default(),
            client: reqwest::Client::new(),
            inflight: Arc::new(tokio::sync::Semaphore::new(max_inflight.max(1))),
        }
    }

    /// Present the cached service JWT on invoke calls (unconfigured keeps the
    /// shared internal token).
    pub fn with_service_tokens(mut self, service_tokens: ServiceTokenSource) -> Self {
        self.service_tokens = service_tokens;
        self
    }

    /// Fail closed (422) when `credential_ref` is missing or blank — before
    /// any network I/O, with the same validation code the server path
    /// surfaces for a missing ref. Single-use refs are minted once per
    /// logical invoke by the gate (`routes.rs`); an invoke without one is
    /// never sent.
    fn require_credential_ref(req: &InvokeRequest) -> Result<(), AppError> {
        let ok = req
            .credential_ref
            .as_ref()
            .map(|c| !c.reference.trim().is_empty())
            .unwrap_or(false);
        if ok {
            Ok(())
        } else {
            Err(AppError::validation("credential_ref is required"))
        }
    }

    /// Take one in-flight permit without waiting. When every permit is in
    /// use, fail fast with 429 and `Retry-After: 1` instead of queueing:
    /// unbounded queued streams would only move the pile-up in-process.
    fn acquire_upstream_permit(&self) -> Result<tokio::sync::OwnedSemaphorePermit, AppError> {
        self.inflight.clone().try_acquire_owned().map_err(|_| {
            AppError::new(
                ErrorCode::RateLimited,
                429,
                "provider-runtime saturated, retry shortly",
            )
            .with_retry_after(1)
        })
    }

    /// Send one invoke request and return the response head. Fails closed
    /// (503) before sending when no service credential is configured.
    /// Non-success statuses are mapped by [`classify_upstream_error`];
    /// transport failures carry the transport timeout flag into
    /// classification even when the error text has no timeout wording.
    async fn post(
        &self,
        req: &InvokeRequest,
        timeout_secs: f64,
    ) -> Result<reqwest::Response, AppError> {
        Self::require_credential_ref(req)?;
        // Service JWT when configured, else the shared token; fail closed
        // before sending: no credential ⇒ 503, never an unauthenticated
        // request on the wire.
        let authorization = match self.service_tokens.bearer(&req.service_identity)? {
            Some(jwt) => format!("Bearer {jwt}"),
            None if !self.internal_token.trim().is_empty() => {
                format!("Bearer {}", self.internal_token.trim())
            }
            None => {
                return Err(AppError::new(
                    crate::error::ErrorCode::DatabaseError,
                    503,
                    "internal service token not configured",
                ))
            }
        };
        let (service_name, service_version) = split_service_identity(&req.service_identity);
        let resp = self
            .client
            .post(format!("{}/internal/v1/invoke", self.base_url))
            .timeout(std::time::Duration::from_secs_f64(timeout_secs.max(0.001)))
            .header("x-request-id", &req.request_id)
            .header("x-deadline-ms", req.deadline_ms.max(1).to_string())
            .header("x-service-name", service_name)
            .header("x-service-version", service_version)
            .header("authorization", authorization)
            .json(req)
            .send()
            .await
            .map_err(|e| {
                // The transport timeout flag travels with the error even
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

/// Map a non-success provider-runtime response to an edge error (pure,
/// unit-tested).
///
/// A 502 carrying the classified internal envelope propagates
/// provider-runtime's code, message, and retryable flag for the provider
/// taxonomy codes (`PROVIDER_ERROR`, `MODEL_UNAVAILABLE`,
/// `MODEL_NOT_FOUND`, `INVALID_CREDENTIALS`, `TIMEOUT`, `RATE_LIMITED`)
/// instead of re-deriving a classification from the transport status —
/// the same classification the in-process Python edge surfaces. Any other
/// 502, and every other status, falls back to transport-side
/// classification of the body text, with the transport status preserved
/// on `provider_status`.
///
/// Credential redemption failures (403/404: expired, already redeemed, or
/// unknown ref, and request-bound refusals) fail closed as a
/// non-retryable 502 `MODEL_NOT_FOUND` with a fixed message: the edge
/// never surfaces 403/404 for them, never retries with the same
/// single-use ref, and never echoes server text that could carry the ref.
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
                let msg = sanitize_error_message(
                    v.get("error")
                        .and_then(|e| e.get("message"))
                        .and_then(|m| m.as_str())
                        .unwrap_or("provider failed"),
                );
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
    if status == 403 || status == 404 {
        // W2-06: redeem failures (expired / already-redeemed / unknown as 404,
        // request-bound 403) fail-closed as 502 MODEL_NOT_FOUND — never edge
        // 403/404, never retry with the same single-use ref. Fixed message:
        // never echo server text that could carry the ref.
        return AppError::model_not_found("credential ref invalid or expired")
            .with_provider(Some(status), None);
    }
    // Proxy backend status codes unchanged on internal calls: surface
    // the body, keep the provider signal on provider_status.
    classify_provider_failure(text, Some(status)).with_provider(Some(status), None)
}

/// Byte-level `\n\n` scan (Python parity: provider-runtime delimits SSE frames
/// with `\n\n`).
fn find_frame_end(haystack: &[u8]) -> Option<usize> {
    haystack.windows(2).position(|w| w == b"\n\n")
}

#[async_trait]
impl StreamUpstream for ReqwestUpstream {
    async fn invoke_stream(
        &self,
        req: &InvokeRequest,
        timeout_secs: f64,
    ) -> Result<ChunkStream, AppError> {
        Self::require_credential_ref(req)?;
        let permit = self.acquire_upstream_permit()?;
        let resp = self.post(req, timeout_secs).await?;
        let byte_stream = resp
            .bytes_stream()
            .map_err(|e| classify_provider_failure(&e.to_string(), None));
        // SSE `data:` frame splitter with backpressure; cancel = drop the
        // stream (no spawned tasks — dropping ends the connection).
        // Byte buffer + consumed offset: bytes accumulate until a blank line,
        // frames decode once (split multi-byte chars are safe), and the
        // consumed prefix is compacted in bulk — amortized-linear, no per-frame
        // tail copy. Both caps bound a delimiter-free sender.
        let budget_secs = if req.deadline_ms > 0 {
            req.deadline_ms as f64 / 1000.0
        } else {
            timeout_secs
        }
        .max(0.001);
        // The deadline clock starts here — after the response headers —
        // and bounds each subsequent read from the provider stream.
        let deadline =
            tokio::time::Instant::now() + std::time::Duration::from_secs_f64(budget_secs);
        let chunk_stream = async_stream::stream! {
            let _permit = permit;
            let mut buf: Vec<u8> = Vec::new();
            let mut start = 0usize;
            futures::pin_mut!(byte_stream);
            loop {
                while let Some(rel) = find_frame_end(&buf[start..]) {
                    let frame = String::from_utf8_lossy(&buf[start..start + rel]).into_owned();
                    start += rel + 2;
                    if start >= SSE_COMPACT_AFTER {
                        buf.drain(..start);
                        start = 0;
                    }
                    for line in frame.lines() {
                        let data = line.strip_prefix("data:").map(|s| s.trim()).unwrap_or("");
                        if data.is_empty() || data == "[DONE]" { continue; }
                        match serde_json::from_str::<ProviderStreamChunk>(data) {
                            Ok(chunk) => yield Ok(chunk),
                            Err(e) => yield Err(classify_provider_failure(&e.to_string(), None)),
                        }
                    }
                }
                let item = match tokio::time::timeout_at(deadline, byte_stream.next()).await {
                    Ok(item) => item,
                    Err(_) => {
                        yield Err(classify_provider_failure(
                            "provider-runtime stream deadline exceeded (timeout)",
                            None,
                        ));
                        return;
                    }
                };
                match item {
                    Some(Ok(bytes)) => {
                        buf.extend_from_slice(bytes.as_ref());
                        if buf.len() - start > MAX_SSE_BUFFERED_BYTES {
                            yield Err(classify_provider_failure(
                                "provider-runtime SSE buffer exceeded limit",
                                None,
                            ));
                            return;
                        }
                        if buf.len() - start > MAX_SSE_FRAME_BYTES
                            && find_frame_end(&buf[start..]).is_none()
                        {
                            yield Err(classify_provider_failure(
                                "provider-runtime SSE frame exceeded limit",
                                None,
                            ));
                            return;
                        }
                    }
                    Some(Err(e)) => {
                        yield Err(e);
                        return;
                    }
                    None => break,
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
        Self::require_credential_ref(req)?;
        // Held until the JSON body has been decoded, not just until the
        // response headers arrive.
        let _permit = self.acquire_upstream_permit()?;
        let resp = self
            .post(
                &InvokeRequest {
                    stream: false,
                    ..req.clone()
                },
                timeout_secs,
            )
            .await?;
        resp.json::<ChatResultData>().await.map_err(|e| {
            tracing::warn!(
                error = %e,
                "provider-runtime non-stream body undecodable (empty or malformed); classifying as provider failure"
            );
            classify_provider_failure(&e.to_string(), None)
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn invoke_envelope_propagates_provider_taxonomy() {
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
    fn classify_upstream_error_sanitizes_provider_and_fallback_text() {
        // 502 provider envelope message carrying secrets is scrubbed.
        let body = r#"{"success":false,"error":{"code":"PROVIDER_ERROR","message":"api_key=sk-live-ENVELOPE123 Authorization: Bearer envtok999 failed","retryable":true}}"#;
        let e = classify_upstream_error(502, body);
        assert!(!e.message.contains("sk-live-ENVELOPE123"), "{}", e.message);
        assert!(!e.message.contains("envtok999"), "{}", e.message);
        assert!(e.message.contains("[redacted]"), "{}", e.message);
        // Non-502 fallback raw body text is scrubbed on the wire too.
        let e = classify_upstream_error(500, "raw upstream failure sk-proj-RAWTEXT999");
        assert!(!e.message.contains("sk-proj-RAWTEXT999"), "{}", e.message);
        assert!(!e.wire().error.message.contains("sk-proj-RAWTEXT999"));
        // Oversized raw body is truncated before output.
        let huge = format!("upstream: {}", "z".repeat(2000));
        let e = classify_upstream_error(500, &huge);
        assert!(e.message.chars().count() <= crate::error::MAX_ERROR_MESSAGE_CHARS);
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
    fn media_parts_survive_serialization_but_never_log() {
        let part = MediaPart {
            kind: "image".into(),
            mime_type: "image/png".into(),
            data_b64: "c2VjcmV0LWJ5dGVz".into(),
            filename: String::new(),
        };
        let msg = InvokeMessage {
            role: "user".into(),
            content: "hi".into(),
            media: vec![part.clone()],
            ..Default::default()
        };
        // Bytes ride the upstream body under the contract field names.
        let wire = serde_json::to_value(&msg).unwrap();
        assert_eq!(wire["media"][0]["data_b64"], "c2VjcmV0LWJ5dGVz");
        assert_eq!(wire["media"][0]["mime_type"], "image/png");
        assert_eq!(wire["media"][0]["kind"], "image");
        assert!(wire["media"][0].get("filename").is_none());
        // Debug (the only log view) never contains the payload.
        let dbg = format!("{:?}", part);
        assert!(!dbg.contains("c2VjcmV0LWJ5dGVz"), "bytes leaked: {dbg}");
        assert!(dbg.contains("len"));
        let fp = part.fingerprint();
        assert_eq!(fp.mime, "image/png");
        assert_eq!(fp.len, 16);
        assert!(!format!("{:?}", fp).contains("c2VjcmV0"));
    }
    #[test]
    fn invoke_request_debug_redacts_prompt_system_and_message_text() {
        // Prompt/system/message bodies are lengths only — no content.
        let req = InvokeRequest {
            system: Some("canary-system-phrase".into()),
            prompt: "canary-prompt-phrase".into(),
            messages: vec![InvokeMessage {
                role: "user".into(),
                content: "canary-message-phrase".into(),
                extra: serde_json::json!({"canary": "canary-extra-phrase"}),
                media: vec![MediaPart {
                    kind: "image".into(),
                    mime_type: "image/png".into(),
                    data_b64: "c2VjcmV0LWJ5dGVz".into(),
                    filename: String::new(),
                }],
            }],
            ..Default::default()
        };
        let dbg = format!("{req:?}");
        for canary in [
            "canary-system-phrase",
            "canary-prompt-phrase",
            "canary-message-phrase",
            "canary-extra-phrase",
            "c2VjcmV0LWJ5dGVz",
        ] {
            assert!(!dbg.contains(canary), "content leaked: {dbg}");
        }
        // Lengths/fingerprints stay for debugging.
        assert!(dbg.contains("prompt_len"));
        assert!(dbg.contains("system_len"));
        assert!(dbg.contains("content_len"));
        assert!(dbg.contains("len"));
    }
    #[test]
    fn invoke_request_debug_redacts_raw_and_media_bytes() {
        let req = InvokeRequest {
            raw: serde_json::json!({
                "messages": [{"content": [{"image_url": {"url": "data:image/png;base64,c2VjcmV0LWJ5dGVz"}}]}]
            }),
            messages: vec![InvokeMessage {
                role: "user".into(),
                media: vec![MediaPart {
                    kind: "image".into(),
                    mime_type: "image/png".into(),
                    data_b64: "c2VjcmV0LWJ5dGVz".into(),
                    filename: String::new(),
                }],
                ..Default::default()
            }],
            ..Default::default()
        };
        let dbg = format!("{req:?}");
        assert!(!dbg.contains("c2VjcmV0LWJ5dGVz"), "bytes leaked: {dbg}");
        assert!(dbg.contains("<redacted>"));
        assert!(dbg.contains("media_options"));
    }
    #[test]
    fn credential_ref_debug_never_logs_the_ref() {
        // The opaque ref is never log-visible; expires_at stays for
        // expiry debugging.
        let cref = CredentialRef {
            reference: "vault:s3-cred:super-secret-abc123".into(),
            expires_at: Some("2026-11-27T00:05:00+00:00".into()),
        };
        let dbg = format!("{cref:?}");
        assert!(!dbg.contains("super-secret-abc123"), "ref leaked: {dbg}");
        assert!(!dbg.contains("vault:s3-cred"), "ref leaked: {dbg}");
        assert!(
            dbg.contains("<redacted>"),
            "redaction marker missing: {dbg}"
        );
        assert!(
            dbg.contains("2026-11-27"),
            "expires_at stays visible: {dbg}"
        );
        // The invoke Debug view inherits the redaction.
        let req = InvokeRequest {
            credential_ref: Some(cref),
            ..Default::default()
        };
        let dbg = format!("{req:?}");
        assert!(!dbg.contains("super-secret-abc123"), "ref leaked: {dbg}");
        assert!(
            dbg.contains("<redacted>"),
            "redaction marker missing: {dbg}"
        );
        // The wire body still carries the opaque ref (server needs it).
        let wire = serde_json::to_value(&req).unwrap();
        assert_eq!(
            wire["credential_ref"]["ref"],
            "vault:s3-cred:super-secret-abc123"
        );
    }
    #[test]
    fn redeem_failures_map_to_model_not_found_fail_closed() {
        // Expired / already-redeemed / unknown (404) and request-bound
        // (403) never surface as edge 403/404 and never retry with the same
        // single-use ref.
        for status in [403, 404] {
            let e = classify_upstream_error(
                status,
                r#"{"success":false,"error":{"code":"NOT_FOUND","message":"credential ref unknown, expired, or already redeemed","retryable":false}}"#,
            );
            assert_eq!(e.status, 502, "status={status}");
            assert_eq!(
                e.code,
                crate::error::ErrorCode::ModelNotFound,
                "status={status}"
            );
            assert!(!e.retryable, "same ref must never retry: status={status}");
            assert_eq!(e.provider_status, Some(status));
            assert!(
                !e.message.contains("vault:"),
                "ref must not echo: {}",
                e.message
            );
        }
        // Missing ref guards locally with the server-path code (422
        // VALIDATION_ERROR), never retryable.
        for req in [
            InvokeRequest::default(),
            InvokeRequest {
                credential_ref: Some(CredentialRef {
                    reference: "   ".into(),
                    expires_at: None,
                }),
                ..Default::default()
            },
        ] {
            let e = ReqwestUpstream::require_credential_ref(&req).unwrap_err();
            assert_eq!(e.status, 422);
            assert_eq!(e.code, crate::error::ErrorCode::ValidationError);
            assert!(!e.retryable);
        }
        let ok = InvokeRequest {
            credential_ref: Some(CredentialRef {
                reference: "vault:s3-cred:abc".into(),
                expires_at: None,
            }),
            ..Default::default()
        };
        assert!(ReqwestUpstream::require_credential_ref(&ok).is_ok());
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
        let upstream = ReqwestUpstream::new(&base, "internal-test-token");
        let out = upstream.invoke_once(&invoke(), 5.0).await.unwrap();
        assert_eq!(out.text, "ok");
        let (headers, body) = &hits.lock().unwrap()[0];
        // Internal bearer present (provider-runtime 401s without it).
        assert_eq!(
            headers.get("authorization").map(String::as_str),
            Some("Bearer internal-test-token")
        );
        // Request-context headers present, with split service name/version.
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
        // credential_ref is a dict (provider-runtime 422s on None/missing).
        let cref = body.get("credential_ref").expect("credential_ref attached");
        assert!(cref.is_object(), "ref must be a dict, never None");
        assert_eq!(
            cref.get("ref").and_then(|v| v.as_str()),
            Some("vault:s3-cred:abc")
        );
        assert!(cref.get("expires_at").and_then(|v| v.as_str()).is_some());
    }

    async fn mock_sse_server(body: Vec<u8>) -> String {
        let app = axum::Router::new().route(
            "/internal/v1/invoke",
            axum::routing::post(move || {
                let body = body.clone();
                async move {
                    (
                        [(axum::http::header::CONTENT_TYPE, "text/event-stream")],
                        axum::body::Body::from(body),
                    )
                }
            }),
        );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        tokio::spawn(async move { axum::serve(listener, app).await });
        format!("http://{addr}")
    }

    #[tokio::test]
    async fn sse_frames_parse_from_byte_stream() {
        // Two frames + [DONE]: the byte splitter must surface both chunks.
        let body = b"data: {\"delta\":\"Hello\"}\n\ndata: {\"delta\":\" world\",\"prompt_tokens\":10,\"completion_tokens\":5,\"total_tokens\":15,\"finish_reason\":\"stop\"}\n\ndata: [DONE]\n\n".to_vec();
        let base = mock_sse_server(body).await;
        let upstream = ReqwestUpstream::new(&base, "tok");
        let mut stream = upstream.invoke_stream(&invoke(), 5.0).await.unwrap();
        let mut got = vec![];
        while let Some(c) = stream.next().await {
            got.push(c.unwrap());
        }
        assert_eq!(got.len(), 2);
        assert_eq!(got[0].delta, "Hello");
        assert_eq!(got[1].delta, " world");
        assert_eq!(got[1].total_tokens, Some(15));
        assert_eq!(got[1].finish_reason.as_deref(), Some("stop"));
    }

    #[tokio::test]
    async fn sse_oversized_frame_without_delimiter_errors() {
        // 300KB with no blank line: past the frame cap, must error, not buffer forever.
        let mut body = b"data: ".to_vec();
        body.extend_from_slice(&vec![b'x'; 300 * 1024]);
        let base = mock_sse_server(body).await;
        let upstream = ReqwestUpstream::new(&base, "tok");
        let mut stream = upstream.invoke_stream(&invoke(), 5.0).await.unwrap();
        let mut saw_err = false;
        while let Some(c) = stream.next().await {
            if c.is_err() {
                saw_err = true;
                break;
            }
        }
        assert!(saw_err, "delimiter-free tail past the frame cap must error");
    }

    #[tokio::test]
    async fn sse_stream_enforces_deadline() {
        // One frame, then hang: the edge deadline must end the stream.
        let app = axum::Router::new().route(
            "/internal/v1/invoke",
            axum::routing::post(move || async move {
                let s = async_stream::stream! {
                    yield Ok::<_, std::io::Error>(axum::body::Bytes::from(
                        "data: {\"delta\":\"hi\"}\n\n",
                    ));
                    futures::future::pending::<()>().await;
                };
                axum::body::Body::from_stream(s)
            }),
        );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        tokio::spawn(async move { axum::serve(listener, app).await });
        let upstream = ReqwestUpstream::new(&format!("http://{addr}"), "tok");
        let mut req = invoke();
        req.deadline_ms = 200;
        let mut stream = upstream.invoke_stream(&req, 5.0).await.unwrap();
        assert_eq!(stream.next().await.unwrap().unwrap().delta, "hi");
        let err = stream.next().await.unwrap().unwrap_err();
        assert_eq!(err.code, crate::error::ErrorCode::Timeout);
    }

    #[tokio::test]
    async fn upstream_concurrency_bound_fails_fast_with_429() {
        // max_inflight=1 with a hung first call: the second call 429s with
        // Retry-After instead of queueing.
        use tokio::sync::Notify;
        let entered = std::sync::Arc::new(Notify::new());
        let release = std::sync::Arc::new(Notify::new());
        let e2 = entered.clone();
        let r2 = release.clone();
        let app = axum::Router::new().route(
            "/internal/v1/invoke",
            axum::routing::post(move |_: axum::Json<serde_json::Value>| {
                let e2 = e2.clone();
                let r2 = r2.clone();
                async move {
                    e2.notify_one();
                    r2.notified().await;
                    axum::Json(serde_json::json!({"text": "ok"}))
                }
            }),
        );
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        tokio::spawn(async move { axum::serve(listener, app).await });
        let upstream = ReqwestUpstream::with_max_inflight(&format!("http://{addr}"), "tok", 1);
        let upstream_b = upstream.clone();
        let req = || InvokeRequest {
            endpoint: "chat_completions".into(),
            model_identifier: "openai/m".into(),
            request_id: "req-sat".into(),
            deadline_ms: 5000,
            credential_ref: Some(CredentialRef {
                reference: "vault:s3-cred:sat".into(),
                expires_at: Some("2026-11-27T00:05:00+00:00".into()),
            }),
            service_identity: "gateway/0.1.0".into(),
            response_format: "openai".into(),
            ..Default::default()
        };
        let first = tokio::spawn(async move { upstream.invoke_once(&req(), 5.0).await });
        entered.notified().await; // server entered ⇒ permit held inside post()
        let err = upstream_b.invoke_once(&req(), 5.0).await.unwrap_err();
        assert_eq!(err.status, 429);
        assert_eq!(err.code, crate::error::ErrorCode::RateLimited);
        assert_eq!(err.retry_after, Some(1));
        release.notify_one();
        let ok = first.await.unwrap().unwrap();
        assert_eq!(ok.text, "ok");
    }

    #[tokio::test]
    async fn invoke_prefers_service_jwt_and_keeps_the_shared_fallback() {
        let (base, hits) = mock_upstream().await;
        // SERVICE_JWT_SECRET configured: the JWT is the bearer even when the
        // shared token is empty.
        let upstream = ReqwestUpstream::new(&base, "")
            .with_service_tokens(ServiceTokenSource::new("svc-secret"));
        upstream.invoke_once(&invoke(), 5.0).await.unwrap();
        // Clone out of the lock: holding the guard across the next lock deadlocks.
        let headers = hits.lock().unwrap()[0].0.clone();
        let bearer = headers
            .get("authorization")
            .and_then(|v| v.strip_prefix("Bearer "))
            .expect("service JWT bearer");
        let claims = crate::service_auth::verify_service_token(bearer, "svc-secret").unwrap();
        assert_eq!(claims.sub, "gateway/0.1.0");
        assert!(claims.exp as i64 <= chrono::Utc::now().timestamp() + 60);
        // Unconfigured: the shared token path is unchanged.
        let upstream = ReqwestUpstream::new(&base, "internal-test-token");
        upstream.invoke_once(&invoke(), 5.0).await.unwrap();
        let headers = hits.lock().unwrap()[1].0.clone();
        assert_eq!(
            headers.get("authorization").map(String::as_str),
            Some("Bearer internal-test-token")
        );
    }

    #[tokio::test]
    async fn service_jwt_cache_is_keyed_by_request_identity() {
        let (base, hits) = mock_upstream().await;
        let upstream = ReqwestUpstream::new(&base, "")
            .with_service_tokens(ServiceTokenSource::new("svc-secret"));
        let first = invoke();
        let mut second = invoke();
        second.service_identity = "provider-runtime/0.1.0".into();
        upstream.invoke_once(&first, 5.0).await.unwrap();
        upstream.invoke_once(&second, 5.0).await.unwrap();
        let hits = hits.lock().unwrap();
        let bearer = |idx: usize| {
            hits[idx]
                .0
                .get("authorization")
                .and_then(|v| v.strip_prefix("Bearer "))
                .unwrap()
        };
        let c1 = crate::service_auth::verify_service_token(bearer(0), "svc-secret").unwrap();
        let c2 = crate::service_auth::verify_service_token(bearer(1), "svc-secret").unwrap();
        assert_eq!(c1.sub, "gateway/0.1.0");
        assert_eq!(c2.sub, "provider-runtime/0.1.0");
        assert_ne!(bearer(0), bearer(1));
    }

    #[tokio::test]
    async fn missing_credential_ref_fails_422_before_network() {
        // Every invoke carries credential_ref; a missing/blank ref
        // fails closed locally with the server-path code (422
        // VALIDATION_ERROR) before any network I/O — unary and streaming.
        let (base, hits) = mock_upstream().await;
        let upstream = ReqwestUpstream::new(&base, "internal-test-token");
        for mut req in [
            InvokeRequest {
                credential_ref: None,
                ..invoke()
            },
            InvokeRequest {
                credential_ref: Some(CredentialRef {
                    reference: "   ".into(),
                    expires_at: None,
                }),
                ..invoke()
            },
        ] {
            // Unary: 422, nothing sent.
            let err = upstream.invoke_once(&req, 5.0).await.unwrap_err();
            assert_eq!(err.status, 422);
            assert_eq!(err.code, crate::error::ErrorCode::ValidationError);
            assert!(!err.retryable);
            // Streaming: same 422, nothing sent.
            req.stream = true;
            let err = upstream
                .invoke_stream(&req, 5.0)
                .await
                .map(|_| ())
                .unwrap_err();
            assert_eq!(err.status, 422);
            assert_eq!(err.code, crate::error::ErrorCode::ValidationError);
        }
        assert!(
            hits.lock().unwrap().is_empty(),
            "missing ref must never reach the wire"
        );
    }

    #[tokio::test]
    async fn empty_token_fails_closed_without_sending() {
        let (base, hits) = mock_upstream().await;
        let upstream = ReqwestUpstream::new(&base, "   ");
        let err = upstream.invoke_once(&invoke(), 5.0).await.unwrap_err();
        assert_eq!(err.status, 503);
        assert!(
            hits.lock().unwrap().is_empty(),
            "nothing sent unauthenticated"
        );
        let err = upstream
            .invoke_stream(&invoke(), 5.0)
            .await
            .map(|_| ())
            .unwrap_err();
        assert_eq!(err.status, 503);
        assert!(hits.lock().unwrap().is_empty());
    }
}
