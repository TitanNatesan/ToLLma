//! Request context propagated across every hop of a request.
//!
//! - `X-Request-ID`: created at ingress (UUID v4 hex with hyphens removed)
//!   when absent or empty, propagated downstream, and echoed on the response.
//! - `X-Deadline-Ms`: the remaining budget in milliseconds. The value stored
//!   here is the budget as received (or the configured default); each hop
//!   recomputes what is left from that absolute deadline, so downstream
//!   headers always carry elapsed-time-adjusted values.
//! - `X-Service-Name` / `X-Service-Version`: this gateway's split service
//!   identity (for example `gateway` / `0.1.0`), sent on internal calls.

use axum::{
    body::Body,
    extract::Request,
    http::{HeaderName, HeaderValue},
    middleware::Next,
    response::Response,
};
use std::time::Instant;
use uuid::Uuid;

pub const HDR_REQUEST_ID: &str = "x-request-id";
pub const HDR_DEADLINE_MS: &str = "x-deadline-ms";

#[derive(Debug, Clone)]
pub struct RequestContext {
    pub request_id: String,
    /// Remaining budget (ms) as received at ingress.
    pub deadline_ms: u64,
    pub service_identity: String,
    pub idempotency_key: Option<String>,
    pub session_key: Option<String>,
    started: Instant,
}

impl RequestContext {
    /// Milliseconds left of the ingress budget right now.
    pub fn remaining_ms(&self) -> u64 {
        self.deadline_ms
            .saturating_sub(self.started.elapsed().as_millis() as u64)
    }

    /// Outgoing deadline header for the next hop: the recomputed remaining
    /// budget, clamped to at least 1 so a downstream hop never receives a
    /// zero deadline.
    pub fn outgoing_deadline_ms(&self) -> u64 {
        self.remaining_ms().max(1)
    }

    /// Headers to attach to an internal downstream call: request id,
    /// current remaining deadline, and the split service name/version pair
    /// (never a combined `name/version` value).
    pub fn downstream_headers(&self) -> Vec<(String, String)> {
        let (name, version) = crate::upstream::split_service_identity(&self.service_identity);
        vec![
            (HDR_REQUEST_ID.into(), self.request_id.clone()),
            (
                HDR_DEADLINE_MS.into(),
                self.outgoing_deadline_ms().to_string(),
            ),
            ("x-service-name".into(), name),
            ("x-service-version".into(), version),
        ]
    }
}

/// Build a context from ingress headers. A missing or empty request id
/// gets a fresh UUID; a missing, unparsable, or zero `X-Deadline-Ms` falls
/// back to `default_deadline_ms`. Also captures `Idempotency-Key` and
/// `X-Tollma-Session-Key` when present.
pub fn from_headers(
    headers: &axum::http::HeaderMap,
    service_identity: &str,
    default_deadline_ms: u64,
) -> RequestContext {
    let request_id = headers
        .get(HDR_REQUEST_ID)
        .and_then(|v| v.to_str().ok())
        .filter(|s| !s.is_empty())
        .map(str::to_string)
        .unwrap_or_else(|| Uuid::new_v4().simple().to_string());
    let deadline_ms = headers
        .get(HDR_DEADLINE_MS)
        .and_then(|v| v.to_str().ok())
        .and_then(|s| s.parse::<u64>().ok())
        .filter(|&ms| ms >= 1)
        .unwrap_or(default_deadline_ms);
    let idempotency_key = headers
        .get("idempotency-key")
        .and_then(|v| v.to_str().ok())
        .map(str::to_string);
    let session_key = headers
        .get("x-tollma-session-key")
        .and_then(|v| v.to_str().ok())
        .map(str::to_string);
    RequestContext {
        request_id,
        deadline_ms,
        service_identity: service_identity.into(),
        idempotency_key,
        session_key,
        started: Instant::now(),
    }
}

#[derive(Debug, Clone)]
pub struct ContextConfig {
    pub service_identity: String,
    pub default_deadline_ms: u64,
}

/// Axum middleware: build the context, store it in request extensions for
/// handlers, and echo the request id on the response when it is a valid
/// header value.
pub async fn request_context_middleware(
    axum::extract::State(cfg): axum::extract::State<ContextConfig>,
    mut req: Request<Body>,
    next: Next,
) -> Response {
    let ctx = from_headers(
        req.headers(),
        &cfg.service_identity,
        cfg.default_deadline_ms,
    );
    req.extensions_mut().insert(ctx.clone());
    let mut resp = next.run(req).await;
    if let Ok(v) = HeaderValue::from_str(&ctx.request_id) {
        resp.headers_mut()
            .insert(HeaderName::from_static(HDR_REQUEST_ID), v);
    }
    resp
}

#[cfg(test)]
mod tests {
    use super::*;
    use axum::http::HeaderMap;
    #[test]
    fn generates_id_when_absent() {
        let ctx = from_headers(&HeaderMap::new(), "gateway/0.1.0", 120_000);
        assert_eq!(ctx.request_id.len(), 32);
        assert_eq!(ctx.deadline_ms, 120_000);
    }
    #[test]
    fn propagates_and_outgoing_decrements() {
        let mut h = HeaderMap::new();
        h.insert(HDR_REQUEST_ID, HeaderValue::from_static("abc"));
        h.insert(HDR_DEADLINE_MS, HeaderValue::from_static("5000"));
        let ctx = from_headers(&h, "gateway/0.1.0", 120_000);
        assert_eq!(ctx.request_id, "abc");
        assert!(ctx.outgoing_deadline_ms() <= 5000 && ctx.outgoing_deadline_ms() >= 1);
        let dh = ctx.downstream_headers();
        assert!(dh.iter().any(|(k, v)| k == HDR_REQUEST_ID && v == "abc"));
        // Split service headers, never the combined "name/version" form.
        assert!(dh
            .iter()
            .any(|(k, v)| k == "x-service-name" && v == "gateway"));
        assert!(dh
            .iter()
            .any(|(k, v)| k == "x-service-version" && v == "0.1.0"));
        assert!(!dh.iter().any(|(_, v)| v == "gateway/0.1.0"));
    }
    #[tokio::test]
    async fn remaining_recomputes_over_time_never_a_snapshot() {
        // Later internal calls must see the reduced remaining budget; a
        // snapshot taken once at ingress would keep reporting 1000.
        let mut h = HeaderMap::new();
        h.insert(HDR_DEADLINE_MS, HeaderValue::from_static("1000"));
        let ctx = from_headers(&h, "gateway/0.1.0", 120_000);
        assert_eq!(ctx.remaining_ms(), 1000);
        let clone = ctx.clone();
        tokio::time::sleep(std::time::Duration::from_millis(30)).await;
        let later = ctx.remaining_ms();
        assert!(
            later <= 1000 - 30,
            "remaining_ms must recompute from the absolute deadline, got {later}"
        );
        // Clones share the same absolute deadline (owned clone for streams).
        assert!(clone.remaining_ms() <= later);
    }
    #[test]
    fn bad_deadline_falls_back_to_default() {
        let mut h = HeaderMap::new();
        h.insert(HDR_DEADLINE_MS, HeaderValue::from_static("0"));
        let ctx = from_headers(&h, "gateway/0.1.0", 120_000);
        assert_eq!(ctx.deadline_ms, 120_000);
    }
}
