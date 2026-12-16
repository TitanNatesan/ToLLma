//! Gateway (Rust) — port of the Python gateway edge.
//!
//! Module map (Python source in parens):
//! - [`config`] — env-based settings (`core/config.py` subset)
//! - [`request_context`] — RequestContext middleware (`X-Request-ID`, `X-Deadline-Ms`)
//! - [`error`] — ErrorCode taxonomy + ProviderError normalization (`core/exceptions.py`)
//! - [`breaker`] — circuit breaker + bounded retry (`services/reliability/breaker.py`)
//! - [`idempotency`] — Valkey idempotency claims (`services/reliability/idempotency.py`)
//! - [`limits`] — operational Valkey rate-limit windows only (no money authority)
//! - [`live`] — cutover HTTP ports (`HttpPorts`: platform-workspace + provider-runtime + Valkey)
//! - [`costing`] — pure billing math (`services/gateway/costing.py`)
//! - [`guardrails`] — deterministic scans + resolution (`services/guardrails/`)
//! - [`providers`] — KeyContext/spend/model-entry/pricing ports (`KeyContextProvider` trait etc.)
//! - [`sse`] — SSE framing, byte-compatible with the Python edge
//! - [`upstream`] — provider-runtime invoke client (`POST /internal/v1/invoke`)
//! - [`routes`] — Axum app: health + unified ingress
//! - [`service_auth`] — service-identity JWT mint/verify for internal calls
//! - [`store`] — `Cache` port (Valkey in production, in-memory in tests)
//! - [`translate`] — ingress translators (OpenAI Chat / Responses / Anthropic Messages)
//!
//! Cutover seam: everything behind `Cache` / provider traits is backed by an
//! in-memory implementation in tests and by Valkey/HTTP in production. Remote
//! guardrail evaluators (LLM/Laya/moderation/JEV) stay behind [`guardrails::RemoteEvaluator`]
//! and are NOT ported — they remain remote calls at cutover.

pub mod breaker;
pub mod config;
pub mod costing;
pub mod error;
pub mod guardrails;
pub mod idempotency;
pub mod limits;
pub mod live;
pub mod providers;
pub mod request_context;
pub mod routes;
pub mod service_auth;
pub mod sse;
pub mod store;
pub mod translate;
pub mod upstream;
