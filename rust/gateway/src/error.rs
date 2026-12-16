//! Error taxonomy port of `backend/src/tollms/core/exceptions.py`.
//!
//! Wire shape is byte-identical to Python, fields in exactly this order:
//! `{"success":false,"error":{"code":...,"message":...,"retryable":...,"timestamp":...}}`.
//! 429/503 responses carry `Retry-After`. `provider_status` / `provider_code`
//! are additive internal signals: preserved on the struct for inspection,
//! never branched on downstream and never serialized into the envelope.

use axum::{
    http::StatusCode,
    response::{IntoResponse, Response},
    Json,
};
use chrono::Utc;
use regex::Regex;
use serde::{Deserialize, Serialize};
use std::sync::OnceLock;

/// Maximum length (Unicode scalar values) of a sanitized error message before
/// truncation.
pub const MAX_ERROR_MESSAGE_CHARS: usize = 512;

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "SCREAMING_SNAKE_CASE")]
pub enum ErrorCode {
    InvalidCredentials,
    ModelNotFound,
    ModelUnavailable,
    RateLimited,
    Timeout,
    ProviderError,
    StreamInterrupted,
    GenerationCancelled,
    InvalidConfiguration,
    MessageTooLong,
    FileNotSupported,
    ModelNotCapable,
    ValidationError,
    DatabaseError,
    CacheError,
    UnknownError,
    NotFound,
    Unauthenticated,
    Forbidden,
    EmailVerificationRequired,
    AccountPendingDeletion,
    AgeConfirmationRequired,
    Conflict,
}

impl ErrorCode {
    /// `RETRYABLE_CODES` (`exceptions.py:53-61`). Never true for
    /// auth/not-found/validation/local-deny.
    pub fn retryable_by_default(self) -> bool {
        matches!(
            self,
            ErrorCode::Timeout
                | ErrorCode::RateLimited
                | ErrorCode::ModelUnavailable
                | ErrorCode::StreamInterrupted
                | ErrorCode::DatabaseError
                | ErrorCode::CacheError
                | ErrorCode::UnknownError
        )
    }
}

fn auth_value_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        Regex::new(
            r#"(?i)("?)\b(x-api-key|api[ _-]?key|authorization|access[_-]?token|refresh[_-]?token)\b("?)(\s*[:=]\s*)(?:[A-Za-z]+\s+)?(?:"[^"]*"|'[^']*'|[^\s,;"'}]+)"#,
        )
        .expect("literal auth-value sanitizer regex")
    })
}

fn bearer_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| {
        Regex::new(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]+").expect("literal bearer sanitizer regex")
    })
}

fn sk_key_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    RE.get_or_init(|| Regex::new(r"\bsk-[A-Za-z0-9_-]+").expect("literal sk-key sanitizer regex"))
}

/// Shared provider-error/raw-body sanitizer: redacts common secret shapes
/// (Bearer tokens, `sk-*` keys, API-key/authorization assignments) and
/// truncates overlong text before it reaches wire output or logs. Idempotent
/// enough for already-redacted strings and deterministic for tests.
pub fn sanitize_error_message(raw: &str) -> String {
    let mut out = auth_value_re()
        .replace_all(raw, "${1}${2}${3}${4}[redacted]")
        .into_owned();
    out = bearer_re()
        .replace_all(&out, "${1} [redacted]")
        .into_owned();
    out = sk_key_re().replace_all(&out, "[redacted]").into_owned();
    if out.chars().count() > MAX_ERROR_MESSAGE_CHARS {
        let mut clipped: String = out.chars().take(MAX_ERROR_MESSAGE_CHARS - 3).collect();
        clipped.push_str("...");
        return clipped;
    }
    out
}

#[derive(Debug, Clone)]
pub struct AppError {
    pub code: ErrorCode,
    pub message: String,
    pub status: u16,
    pub retryable: bool,
    pub retry_after: Option<u64>,
    /// Additive §7 signal: raw provider HTTP status. Informational only.
    pub provider_status: Option<i64>,
    /// Additive §7 signal: raw provider error code. Informational only.
    pub provider_code: Option<String>,
}

impl AppError {
    pub fn new(code: ErrorCode, status: u16, message: impl Into<String>) -> Self {
        let retryable = code.retryable_by_default();
        Self {
            code,
            message: message.into(),
            status,
            retryable,
            retry_after: None,
            provider_status: None,
            provider_code: None,
        }
    }
    pub fn with_retry_after(mut self, secs: u64) -> Self {
        self.retry_after = Some(secs);
        self
    }
    pub fn with_provider(mut self, status: Option<i64>, code: Option<String>) -> Self {
        self.provider_status = status;
        self.provider_code = code;
        self
    }

    pub fn unauthenticated(m: impl Into<String>) -> Self {
        Self::new(ErrorCode::Unauthenticated, 401, m)
    }
    pub fn forbidden(m: impl Into<String>) -> Self {
        Self::new(ErrorCode::Forbidden, 403, m)
    }
    pub fn not_found(m: impl Into<String>) -> Self {
        Self::new(ErrorCode::NotFound, 404, m)
    }
    pub fn conflict(m: impl Into<String>) -> Self {
        Self::new(ErrorCode::Conflict, 409, m)
    }
    pub fn validation(m: impl Into<String>) -> Self {
        Self::new(ErrorCode::ValidationError, 422, m)
    }
    pub fn provider(m: impl Into<String>) -> Self {
        Self {
            retryable: true,
            ..Self::new(ErrorCode::ProviderError, 502, m)
        }
    }
    pub fn timeout(m: impl Into<String>) -> Self {
        Self::new(ErrorCode::Timeout, 502, m)
    }
    pub fn unavailable(m: impl Into<String>) -> Self {
        Self::new(ErrorCode::ModelUnavailable, 502, m)
    }
    pub fn rate_limited(m: impl Into<String>) -> Self {
        Self::new(ErrorCode::RateLimited, 502, m)
    }
    pub fn invalid_credentials(m: impl Into<String>) -> Self {
        let mut e = Self::new(ErrorCode::InvalidCredentials, 502, m);
        e.retryable = false;
        e
    }
    pub fn model_not_found(m: impl Into<String>) -> Self {
        let mut e = Self::new(ErrorCode::ModelNotFound, 502, m);
        e.retryable = false;
        e
    }

    pub fn payload(&self) -> serde_json::Value {
        // Parsed-JSON view for internal/test equality checks only — never
        // used for wire bytes. The ordered bytes come from `wire()` below
        // (an ordered struct, `success` first, like Python). This crate
        // enables serde_json `preserve_order`, so this parsed map keeps
        // that order today, but callers must not rely on `Value` key order
        // for the wire format.
        serde_json::from_str(&self.payload_body()).unwrap_or(serde_json::Value::Null)
    }

    /// Ordered wire body. Struct serialization preserves declaration order,
    /// so bytes match Python's `to_payload` insertion order exactly.
    pub fn wire(&self) -> WireError {
        WireError {
            success: false,
            error: WireDetail {
                code: self.code_str(),
                message: sanitize_error_message(&self.message),
                retryable: self.retryable,
                timestamp: Utc::now().to_rfc3339_opts(chrono::SecondsFormat::AutoSi, true),
            },
        }
    }

    /// Pre-serialized ordered envelope bytes.
    pub fn payload_body(&self) -> String {
        serde_json::to_string(&self.wire()).unwrap_or_else(|_| r#"{"success":false}"#.into())
    }

    /// Code string in the SCREAMING taxonomy (matches serde + Python values).
    pub fn code_str(&self) -> String {
        serde_json::to_value(self.code)
            .ok()
            .and_then(|v| v.as_str().map(str::to_string))
            .unwrap_or_else(|| "UNKNOWN_ERROR".into())
    }
}

/// Wire envelope with Python-identical field order (`success` first).
/// Serialized directly (never via `serde_json::Value`, whose default
/// BTreeMap would alphabetize keys to `error`-first).
#[derive(Debug, Clone, Serialize)]
pub struct WireError {
    pub success: bool,
    pub error: WireDetail,
}

/// Inner error object: `code, message, retryable, timestamp` (Python order).
#[derive(Debug, Clone, Serialize)]
pub struct WireDetail {
    pub code: String,
    pub message: String,
    pub retryable: bool,
    pub timestamp: String,
}

impl std::fmt::Display for AppError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{}: {}", self.code_str(), self.message)
    }
}
impl std::error::Error for AppError {}

impl IntoResponse for AppError {
    fn into_response(self) -> Response {
        let status = StatusCode::from_u16(self.status).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR);
        let mut resp = (status, Json(self.wire())).into_response();
        if let Some(ra) = self.retry_after {
            if let Ok(v) = axum::http::HeaderValue::from_str(&ra.to_string()) {
                resp.headers_mut()
                    .insert(axum::http::header::RETRY_AFTER, v);
            }
        }
        resp
    }
}

/// Port of `classify_provider_failure` (`exceptions.py`): maps a raw
/// provider message + optional HTTP status onto the taxonomy. The Python
/// original also passes already-classified exceptions through untouched;
/// this Rust port takes raw signals only (no `AppError` input), and the raw
/// status survives on `provider_status`, never in `code`.
pub fn classify_provider_failure(message: &str, status: Option<i64>) -> AppError {
    classify_provider_failure_inner(message, status, false)
}

/// M2: timeout parity when provider-runtime signals timeout without the keyword —
///
/// - `timed_out = true`: the transport raised a timeout (plumbed from the
///   reqwest timeout path in `upstream.rs`), regardless of message text;
/// - status 408/504 (Request Timeout / Gateway Timeout) classifies TIMEOUT
///   even when the body carries no timeout wording.
///
/// Keyword matching is kept as a fallback. `provider_status` always records
/// the raw signal.
pub fn classify_provider_failure_with_timeout(
    message: &str,
    status: Option<i64>,
    timed_out: bool,
) -> AppError {
    classify_provider_failure_inner(message, status, timed_out)
}

fn classify_provider_failure_inner(
    message: &str,
    status: Option<i64>,
    timed_out: bool,
) -> AppError {
    let lower = message.to_lowercase();
    let has = |s: &str| lower.contains(s);
    let safe = sanitize_error_message(message);
    if status == Some(401)
        || status == Some(403)
        || has("invalid api key")
        || has("unauthorized")
        || has("authentication")
    {
        return AppError::invalid_credentials(safe).with_provider(status, None);
    }
    if status == Some(404) || has("model not found") || has("does not exist") {
        return AppError::model_not_found(safe).with_provider(status, None);
    }
    if status == Some(429) || has("rate limit") || has("too many requests") {
        return AppError::rate_limited(safe).with_provider(status, None);
    }
    if has("timeout") || has("timed out") || timed_out || status == Some(408) || status == Some(504)
    {
        return AppError::timeout(if message.is_empty() {
            "provider timed out".to_string()
        } else {
            safe
        })
        .with_provider(status, None);
    }
    if let Some(s) = status {
        if (500..600).contains(&s) {
            return AppError::unavailable(safe).with_provider(status, None);
        }
    }
    AppError::provider(safe).with_provider(status, None)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn payload_shape_matches_python() {
        let e = AppError::validation("bad shape");
        let p = e.payload();
        assert_eq!(p["success"], false);
        assert_eq!(p["error"]["code"], "VALIDATION_ERROR");
        assert_eq!(p["error"]["retryable"], false);
        assert!(p["error"]["timestamp"].is_string());
        assert_eq!(e.status, 422);
    }
    #[test]
    fn retry_never_for_local_denies() {
        assert!(!AppError::unauthenticated("x").retryable);
        assert!(!AppError::forbidden("x").retryable);
        assert!(!AppError::not_found("x").retryable);
        assert!(!AppError::validation("x").retryable);
        assert!(!AppError::invalid_credentials("x").retryable);
        assert!(!AppError::model_not_found("x").retryable);
        assert!(AppError::timeout("x").retryable);
        assert!(AppError::rate_limited("x").retryable);
        assert!(AppError::provider("x").retryable);
    }
    #[test]
    fn timeout_class_parity_covers_keywordless_signals() {
        // Keyword path (unchanged).
        assert_eq!(
            classify_provider_failure("request timed out", None).code,
            ErrorCode::Timeout
        );
        // M2: provider-runtime timeout without the keyword.
        let e =
            classify_provider_failure_with_timeout("upstream closed the connection", None, true);
        assert_eq!(e.code, ErrorCode::Timeout);
        assert!(e.retryable);
        // M2: 408/504 statuses classify TIMEOUT without wording.
        for status in [Some(408), Some(504)] {
            let e = classify_provider_failure("upstream error", status);
            assert_eq!(e.code, ErrorCode::Timeout, "status={status:?}");
            assert_eq!(e.provider_status, status);
        }
        // 500s stay MODEL_UNAVAILABLE; unknown stays PROVIDER_ERROR.
        assert_eq!(
            classify_provider_failure("weird failure", Some(500)).code,
            ErrorCode::ModelUnavailable
        );
        assert_eq!(
            classify_provider_failure("boom", None).code,
            ErrorCode::ProviderError
        );
    }
    #[test]
    fn classify_preserves_provider_signal() {
        let e = classify_provider_failure("invalid api key", Some(401));
        assert_eq!(e.code, ErrorCode::InvalidCredentials);
        assert_eq!(e.provider_status, Some(401));
        let e = classify_provider_failure("Rate limit exceeded", None);
        assert_eq!(e.code, ErrorCode::RateLimited);
        let e = classify_provider_failure("weird failure", Some(500));
        assert_eq!(e.code, ErrorCode::ModelUnavailable);
        assert_eq!(e.provider_status, Some(500));
        let e = classify_provider_failure("boom", None);
        assert_eq!(e.code, ErrorCode::ProviderError);
    }
    #[test]
    fn sanitizer_redacts_secret_shapes_and_truncates() {
        let raw = "upstream denied: Authorization: Bearer super-secret-bearer-token \
                   x-api-key: sk-live-abcdef1234567890 api_key=my-api-value";
        let scrubbed = sanitize_error_message(raw);
        for secret in [
            "super-secret-bearer-token",
            "sk-live-abcdef1234567890",
            "my-api-value",
        ] {
            assert!(!scrubbed.contains(secret), "secret leaked: {scrubbed}");
        }
        assert!(scrubbed.contains("[redacted]"), "{scrubbed}");
        // Standalone bearer and sk-* are redacted too.
        let scrubbed = sanitize_error_message("failed with bearer abc123 and sk-proj-xyz987");
        assert!(!scrubbed.contains("abc123"), "{scrubbed}");
        assert!(!scrubbed.contains("sk-proj-xyz987"), "{scrubbed}");
        // Overlong messages truncate to the cap.
        let long = "x".repeat(MAX_ERROR_MESSAGE_CHARS + 50);
        let clipped = sanitize_error_message(&long);
        assert!(clipped.chars().count() <= MAX_ERROR_MESSAGE_CHARS);
        assert!(clipped.ends_with("..."));
    }
    #[test]
    fn classified_provider_message_and_wire_are_sanitized() {
        let e = classify_provider_failure(
            "rate limit key sk-live-secretkey123 Authorization: Bearer tok999",
            Some(429),
        );
        assert!(!e.message.contains("sk-live-secretkey123"), "{}", e.message);
        assert!(!e.message.contains("tok999"), "{}", e.message);
        let wire = e.wire();
        assert!(!wire.error.message.contains("sk-live-secretkey123"));
        assert!(!wire.error.message.contains("tok999"));
        assert!(wire.error.message.contains("[redacted]"));
    }
}
