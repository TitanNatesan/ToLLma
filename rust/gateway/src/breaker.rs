//! Circuit breaker + bounded retry port of `services/reliability/breaker.py`.
//!
//! Closed → open after 5 consecutive provider-caused failures; open
//! fail-closes for 30s, then half-open admits one probe at a time
//! (success closes, failure re-opens). Concurrent callers while a probe
//! is in flight fail closed until the probe settles. Client errors /
//! local policy denies never trip it.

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

/// Code-level retry polarity only: Timeout / RateLimited / ModelUnavailable.
/// Caller-side gates live in `is_retryable_error` (a started stream and
/// local denies sharing these codes never retry). Generic PROVIDER_ERROR
/// stays out: retrying it is not proven safe.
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

/// Canonical breaker/provider family name for a catalog `provider_type`
/// spelling, identifier prefix, or alias. Unknown/ambiguous labels return
/// `None` so callers can fall back rather than guess.
pub fn normalize_provider_family(raw: &str) -> Option<&'static str> {
    match raw.trim().to_ascii_lowercase().as_str() {
        "openai" => Some("OPENAI"),
        "anthropic" | "anthropic_messages" | "anthropic-messages" => Some("ANTHROPIC_MESSAGES"),
        "gemini" => Some("GEMINI"),
        "vertex" | "vertex_ai" | "vertex-ai" => Some("VERTEX_AI"),
        "bedrock" | "bedrock_converse" | "bedrock-converse" => Some("BEDROCK_CONVERSE"),
        "custom" => Some("CUSTOM"),
        _ => None,
    }
}

/// Per-family request timeouts (seconds). Unknown families get 120s.
pub fn provider_timeout(provider_type: Option<&str>) -> f64 {
    match provider_type
        .and_then(normalize_provider_family)
        .unwrap_or("OPENAI")
    {
        "OPENAI" => 120.0,
        "ANTHROPIC_MESSAGES" => 120.0,
        "GEMINI" => 180.0,
        "VERTEX_AI" => 180.0,
        "BEDROCK_CONVERSE" => 300.0,
        "CUSTOM" => 120.0,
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
    /// Half-open probe in flight. Set when the TTL lapse admits the single
    /// probe; cleared when the probe settles (success closes, tripping
    /// failure re-opens, non-tripping failure releases). Serial behavior is
    /// unchanged; concurrent `allow` calls admit exactly one probe.
    probe_in_flight: bool,
}

impl BreakerEntry {
    fn closed() -> Self {
        BreakerEntry {
            failures: 0,
            state: State::Closed,
            opened_at: None,
            probe_in_flight: false,
        }
    }
}

/// Single-process breaker map (advisory; rebuilds from live traffic).
/// Process restart resets to closed: the map starts empty, so post-restart
/// calls are admitted until fresh failures re-trip it.
#[derive(Debug, Clone, Default)]
pub struct Breakers {
    inner: Arc<Mutex<HashMap<String, BreakerEntry>>>,
}

impl Breakers {
    pub fn new() -> Self {
        Self::default()
    }

    fn elapsed_opened(entry: &BreakerEntry) -> f64 {
        entry
            .opened_at
            .map(|t| t.elapsed().as_secs_f64())
            .unwrap_or(f64::MAX)
    }

    /// Release a half-open probe slot without tripping (non-provider error
    /// settled the probe). Next `allow` may then admit the following probe,
    /// matching the serial Python behavior where the breaker stays
    /// half-open and the next call proceeds.
    fn release_probe_if_half_open(&self, key: &str) {
        let mut m = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(e) = m.get_mut(key) {
            if e.state == State::HalfOpen && e.probe_in_flight {
                e.probe_in_flight = false;
            }
        }
    }

    pub fn allow(&self, key: Option<&str>) -> bool {
        let Some(k) = key else { return true };
        // Single critical section: check-and-claim is atomic, so concurrent
        // callers after a TTL lapse admit exactly one half-open probe.
        let mut m = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        let e = m.entry(k.to_string()).or_insert_with(BreakerEntry::closed);
        match e.state {
            State::Closed => true,
            State::Open => {
                if Self::elapsed_opened(e) < OPEN_TTL_SECS {
                    return false;
                }
                // TTL lapsed: admit one half-open probe.
                e.state = State::HalfOpen;
                e.probe_in_flight = true;
                true
            }
            State::HalfOpen => {
                if e.probe_in_flight {
                    return false;
                }
                if Self::elapsed_opened(e) < OPEN_TTL_SECS {
                    return false;
                }
                e.probe_in_flight = true;
                true
            }
        }
    }

    pub fn on_success(&self, key: Option<&str>) {
        let Some(k) = key else { return };
        self.inner
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .insert(k.to_string(), BreakerEntry::closed());
    }

    pub fn on_failure(&self, key: Option<&str>, err: Option<&AppError>) {
        let Some(k) = key else { return };
        if let Some(e) = err {
            if is_local_deny(e.code, e.status) {
                self.release_probe_if_half_open(k);
                return;
            }
            if !trips_breaker(e.code) {
                self.release_probe_if_half_open(k);
                return;
            }
        }
        // Single critical section: read-modify-write is atomic, so
        // concurrent failures cannot lose increments.
        let mut m = self.inner.lock().unwrap_or_else(|e| e.into_inner());
        let e = m.entry(k.to_string()).or_insert_with(BreakerEntry::closed);
        e.failures = e.failures.saturating_add(1);
        if e.state == State::HalfOpen || e.failures >= FAILURE_THRESHOLD {
            e.state = State::Open;
            e.opened_at = Some(Instant::now());
            e.probe_in_flight = false;
        }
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

    /// Attempt `call` up to `max_attempts` times (minimum 1) with bounded
    /// exponential backoff (`RETRY_BASE_DELAY_SECS`, capped at
    /// `RETRY_MAX_DELAY_SECS`), retrying only errors `is_retryable_error`
    /// accepts for the given `stream_started` flag. The breaker is recorded
    /// once per guarded call: success resets the entry, and only the
    /// terminal failure (attempts exhausted or non-retryable) reaches
    /// `on_failure` — intermediate retryable failures do not trip it.
    /// Provider-runtime owns provider retries in production; the gateway's
    /// provider invoke path always passes `max_attempts = 1`, using this
    /// breaker only for fast-fail/record.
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
        assert_eq!(normalize_provider_family("Vertex_AI"), Some("VERTEX_AI"));
        assert_eq!(
            normalize_provider_family("bedrock"),
            Some("BEDROCK_CONVERSE")
        );
        assert_eq!(normalize_provider_family("google"), None);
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
    #[test]
    fn half_open_admits_single_probe() {
        // F2: exactly one of N contenders is admitted after the TTL lapses.
        // Seeded directly (private fields are in-module accessible) with a
        // lapsed `opened_at`; serial N calls prove the slot logic, and the
        // single-lock check-and-claim in `allow` makes threaded contenders
        // equivalent.
        let b = Breakers::new();
        {
            let mut m = b.inner.lock().unwrap_or_else(|e| e.into_inner());
            m.insert(
                "probe-key".to_string(),
                BreakerEntry {
                    failures: FAILURE_THRESHOLD,
                    state: State::HalfOpen,
                    opened_at: Some(std::time::Instant::now() - std::time::Duration::from_secs(31)),
                    probe_in_flight: false,
                },
            );
        }
        let admits: Vec<bool> = (0..8).map(|_| b.allow(Some("probe-key"))).collect();
        assert_eq!(admits.iter().filter(|granted| **granted).count(), 1);
        assert!(admits[0]);
    }
    #[test]
    fn half_open_probe_released_on_non_tripping_failure() {
        // F2: a half-open probe settling with a client/local-deny error must
        // not trip and must release the slot so the next probe is admissible.
        let b = Breakers::new();
        for _ in 0..FAILURE_THRESHOLD {
            b.on_failure(Some("rel-key"), Some(&AppError::timeout("t")));
        }
        assert!(!b.allow(Some("rel-key")));
        {
            let mut m = b.inner.lock().unwrap_or_else(|e| e.into_inner());
            if let Some(e) = m.get_mut("rel-key") {
                e.opened_at = Some(std::time::Instant::now() - std::time::Duration::from_secs(31));
            }
        }
        assert!(b.allow(Some("rel-key")));
        assert!(!b.allow(Some("rel-key")));
        b.on_failure(Some("rel-key"), Some(&AppError::validation("bad")));
        {
            let m = b.inner.lock().unwrap_or_else(|e| e.into_inner());
            assert_eq!(
                m.get("rel-key").expect("entry present").failures,
                FAILURE_THRESHOLD
            );
        }
        assert!(b.allow(Some("rel-key")));
        let deny = AppError {
            status: 429,
            ..AppError::new(ErrorCode::RateLimited, 429, "deny")
        };
        b.on_failure(Some("rel-key"), Some(&deny));
        assert!(b.allow(Some("rel-key")));
    }
    #[test]
    fn failure_count_saturates_without_wrapping() {
        // F2: `saturating_add` pins at u32::MAX and still trips (never wraps
        // to 0 and stays closed).
        let b = Breakers::new();
        {
            let mut m = b.inner.lock().unwrap_or_else(|e| e.into_inner());
            m.insert(
                "sat-key".to_string(),
                BreakerEntry {
                    failures: u32::MAX,
                    state: State::Closed,
                    opened_at: None,
                    probe_in_flight: false,
                },
            );
        }
        b.on_failure(Some("sat-key"), Some(&AppError::timeout("t")));
        {
            let m = b.inner.lock().unwrap_or_else(|e| e.into_inner());
            let e = m.get("sat-key").expect("entry present");
            assert_eq!(e.failures, u32::MAX);
            assert_eq!(e.state, State::Open);
        }
        assert!(!b.allow(Some("sat-key")));
    }
}
