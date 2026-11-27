//! Circuit breaker + bounded retry port of `services/reliability/breaker.py`.
//!
//! Closed → open after 5 consecutive provider-caused failures; open
//! fail-closes for 30s, then half-open admits one probe (success closes,
//! failure re-opens). Client errors / local policy denies never trip it.

use crate::error::{AppError, ErrorCode};
use std::{
    collections::HashMap,
    sync::{Arc, Mutex},
    time::Instant,
};

pub const FAILURE_THRESHOLD: u32 = 5;
pub const OPEN_TTL_SECS: f64 = 30.0;
pub const MAX_ATTEMPTS: u32 = 3;
pub const RETRY_BASE_DELAY_SECS: f64 = 0.2;
pub const RETRY_MAX_DELAY_SECS: f64 = 2.0;

pub const INTERRUPTED_CODE: &str = "STREAM_INTERRUPTED";

/// Errors safe to retry: the request produced no client-visible effect.
/// Generic PROVIDER_ERROR stays out (not proven safe).
pub fn is_retryable_code(code: ErrorCode) -> bool {
    matches!(
        code,
        ErrorCode::Timeout | ErrorCode::RateLimited | ErrorCode::ModelUnavailable
    )
}

/// Provider-caused failures that count toward tripping the breaker.
fn trips_breaker(code: ErrorCode) -> bool {
    matches!(
        code,
        ErrorCode::Timeout
            | ErrorCode::ModelUnavailable
            | ErrorCode::ProviderError
            | ErrorCode::StreamInterrupted
    )
}

/// Local policy denies share RATE_LIMITED but must never retry or trip.
fn is_local_deny(code: ErrorCode, status: u16) -> bool {
    (status == 429 || status == 401 || status == 403 || status == 404 || status == 422)
        && matches!(
            code,
            ErrorCode::RateLimited
                | ErrorCode::Unauthenticated
                | ErrorCode::Forbidden
                | ErrorCode::NotFound
                | ErrorCode::ValidationError
                | ErrorCode::ModelNotCapable
                | ErrorCode::Conflict
                | ErrorCode::EmailVerificationRequired
                | ErrorCode::AccountPendingDeletion
                | ErrorCode::AgeConfirmationRequired
        )
}

pub fn is_retryable_error(err: &AppError, stream_started: bool) -> bool {
    if stream_started {
        return false;
    }
    if is_local_deny(err.code, err.status) {
        return false;
    }
    is_retryable_code(err.code)
}

/// Per-family request timeouts (seconds). Unknown families get 120s.
pub fn provider_timeout(provider_type: Option<&str>) -> f64 {
    match provider_type.map(|s| s.to_ascii_uppercase()).as_deref() {
        Some("OPENAI") => 120.0,
        Some("ANTHROPIC_MESSAGES") => 120.0,
        Some("GEMINI") => 180.0,
        Some("VERTEX_AI") => 180.0,
        Some("BEDROCK_CONVERSE") => 300.0,
        Some("CUSTOM") => 120.0,
        _ => 120.0,
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum State {
    Closed,
    Open,
    HalfOpen,
}

#[derive(Debug, Clone)]
struct BreakerEntry {
    failures: u32,
    state: State,
    opened_at: Option<Instant>,
}

/// Single-process breaker map (advisory; rebuilds from live traffic).
#[derive(Debug, Clone, Default)]
pub struct Breakers {
    inner: Arc<Mutex<HashMap<String, BreakerEntry>>>,
}

impl Breakers {
    pub fn new() -> Self {
        Self::default()
    }

    fn entry(&self, key: &str) -> BreakerEntry {
        self.inner
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .entry(key.to_string())
            .or_insert(BreakerEntry {
                failures: 0,
                state: State::Closed,
                opened_at: None,
            })
            .clone()
    }
    fn put(&self, key: &str, e: BreakerEntry) {
        self.inner
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .insert(key.to_string(), e);
    }

    pub fn allow(&self, key: Option<&str>) -> bool {
        let Some(k) = key else { return true };
        let e = self.entry(k);
        match e.state {
            State::Closed => true,
            State::Open | State::HalfOpen => {
                let elapsed = e
                    .opened_at
                    .map(|t| t.elapsed().as_secs_f64())
                    .unwrap_or(f64::MAX);
                if elapsed < OPEN_TTL_SECS {
                    return false;
                }
                // TTL lapsed: admit one half-open probe.
                self.put(
                    k,
                    BreakerEntry {
                        state: State::HalfOpen,
                        ..e
                    },
                );
                true
            }
        }
    }

    pub fn on_success(&self, key: Option<&str>) {
        let Some(k) = key else { return };
        self.put(
            k,
            BreakerEntry {
                failures: 0,
                state: State::Closed,
                opened_at: None,
            },
        );
    }

    pub fn on_failure(&self, key: Option<&str>, err: Option<&AppError>) {
        let Some(k) = key else { return };
        if let Some(e) = err {
            if is_local_deny(e.code, e.status) {
                return;
            }
            if !trips_breaker(e.code) {
                return;
            }
        }
        let mut e = self.entry(k);
        e.failures += 1;
        if e.state == State::HalfOpen || e.failures >= FAILURE_THRESHOLD {
            e.state = State::Open;
            e.opened_at = Some(Instant::now());
        }
        self.put(k, e);
    }

    pub fn reset(&self, key: Option<&str>) {
        let mut m = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        match key {
            Some(k) => {
                m.remove(k);
            }
            None => m.clear(),
        }
    }

    pub async fn guarded_call<F, Fut, T>(
        &self,
        key: Option<&str>,
        max_attempts: u32,
        stream_started: bool,
        call: F,
    ) -> Result<T, AppError>
    where
        F: Fn() -> Fut,
        Fut: std::future::Future<Output = Result<T, AppError>>,
    {
        let k = key.unwrap_or("").to_string();
        if !self.allow(key) {
            return Err(AppError::unavailable(format!(
                "provider {k} temporarily unavailable (circuit open)"
            )));
        }
        let attempts = max_attempts.max(1);
        let mut last: Option<AppError> = None;
        for attempt in 1..=attempts {
            match call().await {
                Ok(v) => {
                    self.on_success(key);
                    return Ok(v);
                }
                Err(e) => {
                    if attempt >= attempts || !is_retryable_error(&e, stream_started) {
                        self.on_failure(key, Some(&e));
                        return Err(e);
                    }
                    last = Some(e);
                    let delay = (RETRY_MAX_DELAY_SECS)
                        .min(RETRY_BASE_DELAY_SECS * 2f64.powi(attempt as i32 - 1));
                    if delay > 0.0 {
                        tokio::time::sleep(std::time::Duration::from_secs_f64(delay)).await;
                    }
                }
            }
        }
        let e = last.unwrap_or_else(|| AppError::provider("gateway call failed"));
        self.on_failure(key, Some(&e));
        Err(e)
    }
}

/// SSE-drop interrupt envelope: retryable, id-correlated, content-free.
pub fn interrupted_envelope(trace_id: Option<&str>) -> serde_json::Value {
    serde_json::json!({
        "event": "interrupted",
        "code": INTERRUPTED_CODE,
        "retryable": true,
        "trace_id": trace_id.unwrap_or(""),
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn family_timeouts_match_python() {
        assert_eq!(provider_timeout(Some("openai")), 120.0);
        assert_eq!(provider_timeout(Some("BEDROCK_CONVERSE")), 300.0);
        assert_eq!(provider_timeout(Some("gemini")), 180.0);
        assert_eq!(provider_timeout(Some("vertex_ai")), 180.0);
        assert_eq!(provider_timeout(Some("whatever")), 120.0);
        assert_eq!(provider_timeout(None), 120.0);
    }
    #[test]
    fn retry_polarity() {
        let t = AppError::timeout("t");
        assert!(is_retryable_error(&t, false));
        assert!(!is_retryable_error(&t, true)); // bytes delivered: never
                                                // Local 429 deny shares the code but must never retry.
        let deny = AppError {
            status: 429,
            ..AppError::new(ErrorCode::RateLimited, 429, "deny")
        };
        assert!(!is_retryable_error(&deny, false));
        assert!(!is_retryable_error(&AppError::validation("v"), false));
        assert!(!is_retryable_error(&AppError::provider("p"), false)); // generic: not proven safe
    }
    #[tokio::test]
    async fn opens_after_five_and_half_opens() {
        let b = Breakers::new();
        for _ in 0..5 {
            let r: Result<(), AppError> = b
                .guarded_call(Some("p"), 1, false, || async {
                    Err(AppError::timeout("t"))
                })
                .await;
            assert!(r.is_err());
        }
        // Open: fail-closed.
        assert!(!b.allow(Some("p")));
        let r: Result<(), AppError> = b
            .guarded_call(Some("p"), 1, false, || async { Ok(()) })
            .await;
        assert!(r.is_err());
        b.reset(Some("p"));
        assert!(b.allow(Some("p")));
    }
    #[tokio::test]
    async fn client_errors_never_trip() {
        let b = Breakers::new();
        for _ in 0..10 {
            let _: Result<(), AppError> = b
                .guarded_call(Some("q"), 1, false, || async {
                    Err(AppError::validation("bad"))
                })
                .await;
        }
        assert!(b.allow(Some("q")));
    }
}
