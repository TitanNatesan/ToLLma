# Axum Gateway Rules (`rust/gateway`)

Ports, not clients: the Rust gateway re-implements infrastructure behavior
(ingress, rate limiting, costing, deterministic guardrails, streaming,
idempotency) against versioned contracts. It never re-implements provider
adapters, AI evaluators, or workspace logic.

---

## Ownership

- `rust/**` is owned by the `rust` agent. `backend/**` and `frontend/**`
  are read-only references (Python is the behavior oracle).
- Never edit Python, migrations, or compose files to make Rust pass —
  file a REQUEST with file:line instead.

## Module map — ports, state, seams (`src/lib.rs`)

Each module ports one Python behavior (source in parens):

- `config` — env-based settings (`core/config.py` subset), incl.
  per-family call timeouts clamped by the request deadline.
- `request_context` — `RequestContext` middleware (`X-Request-ID`,
  `X-Deadline-Ms`); `remaining_ms` / `outgoing_deadline_ms` /
  `downstream_headers`.
- `error` — `ErrorCode` taxonomy + provider-error normalization
  (`core/exceptions.py`).
- `breaker` — circuit breaker + bounded retry
  (`services/reliability/breaker.py`).
- `idempotency` — Valkey idempotency claims
  (`services/reliability/idempotency.py`).
- `limits` — reservation protocol (`services/gateway/limits.py`).
- `costing` — pure billing math (`services/gateway/costing.py`),
  `rust_decimal` only.
- `guardrails` — deterministic scans + resolution (`services/guardrails/`);
  remote (LLM/Laya/moderation/JEV) evaluators stay behind the
  `RemoteEvaluator` trait and are NOT ported — they remain remote calls at
  cutover.
- `providers` — `KeyContext` / spend / model-entry / pricing ports:
  `KeyContextProvider`, `SpendProvider`, `ModelCatalog`,
  `CredentialBroker`, `LedgerSink` traits.
- `sse` — SSE framing, byte-compatible with the Python edge.
- `upstream` — provider-runtime invoke client (`POST /internal/v1/invoke`);
  `StreamUpstream` trait, `CredentialRef`.
- `routes` — Axum app: health + unified ingress.
- `service_auth` — service-identity tokens.

State and seams: `AppState<C: Cache, D: ProviderPorts>` is generic over the
`Cache` port (`incr_by` / `set_nx` / `set` / `set_keep_ttl`) and the
provider ports. `MemoryCache` backs tests; `ValkeyCache` backs production
(fail-open on outage). Cutover wiring (`live.rs`) is inert until
platform-workspace + provider-runtime are live: auth/resolve/spend/
model-entry/ledger → platform-workspace HTTP, provider bytes →
provider-runtime, counters/claims → Valkey.

## HTTP surface — Axum router, middleware, SSE

`routes::app` serves: `GET /health/live`, `GET /health/ready`,
`POST /v1/chat/completions`, `POST /v1/responses`, `POST /v1/messages`,
`POST /api/v1/gateway/chat`, plus `not_implemented` stubs for
images-edits/videos. Ingress translators (`translate.rs`:
`from_openai_chat` / `from_responses` / `from_anthropic_messages`) keep
validation messages verbatim (422 parity); media fingerprints are
kind/mime/len only.

- `request_context_middleware` (via `from_fn_with_state`) stamps every
  request with its context and enforces the deadline; downstream calls
  propagate `X-Request-ID` / `X-Deadline-Ms` / `X-Service-Name` /
  `X-Service-Version` (`downstream_headers`, `clients/base.py` parity).
- `sse.rs` framing (`sse_frame`, `sse_json`, `openai_delta`, `openai_close`,
  `openai_tool_close`, `openai_error`, `interrupted_frame`,
  `chat_completion_payload`) is byte-compatible with the Python edge,
  proven by the `sse_frames` / `sse_formats` vectors.

## Concurrency — tokio primitives actually used

`#[tokio::main]` entrypoint with `TcpListener` bind; `time::sleep` backoff
in breaker retries and idempotency claim waits; `sync::Mutex` for the
in-memory cache and stub-provider ledger. Timeouts are always
deadline-derived (`call_timeout_secs`), never hardcoded sleeps on request
paths.

## Error taxonomy + idioms

`ErrorCode` is a `SCREAMING_SNAKE_CASE` port of Python's `ErrorCode`
(`InvalidCredentials` … `Conflict`, incl. `StreamInterrupted`,
`GenerationCancelled`). `AppError` carries `{code, message, status,
retryable, retry_after, provider_status?, provider_code?}` and serializes
to the byte-identical wire shape
`{"success": false, "error": {"code, message, retryable, timestamp"}}`;
429/503 responses carry `Retry-After`.

- Idiom: named constructors (`unauthenticated`, `forbidden`, `not_found`,
  `conflict`, `validation`) over bare `new`; additive builders
  (`with_retry_after`, `with_provider`).
- `retryable_by_default` is true only for timeout/rate-limit/unavailable/
  stream-interrupt/database/cache/unknown — never for auth, not-found,
  validation, or local-deny codes.
- `provider_status` / `provider_code` are additive (§7 signal): preserved on
  the struct, never branched on downstream.

## Networking — credential_ref, ledger polarity, spend sources

- Upstream execution goes through `StreamUpstream` /
  `POST /internal/v1/invoke` with a `CredentialRef`; the S2 broker redeem
  path mints short-lived refs per request. Every internal call sends
  `X-Request-ID` + split `X-Service-Name` / `X-Service-Version` +
  `Authorization: Bearer <INTERNAL_SERVICE_TOKEN>` — no headerless internal
  calls.
- `KeyContext` carries `credential_ref`, resolved spend, and daily/monthly
  limits. Spend reads go through `SpendProvider` (readable-spend + Postgres fallback, `key_policy.postgres_deny` parity).
- Reservation protocol (`limits.rs`): estimate-then-reserve slots keyed by
  `reservation_key`. Fail polarity is exact — readable spend + estimate over
  cap → deny 403 and roll the reservation back; post-call reconciliation
  moves counters only and never denies; over-cap actuals trip the Valkey
  overbudget flag (TTL to UTC midnight).

## Security gates

- Service identity: short-lived HS256 JWTs (`mint_service_token` /
  `verify_service_token`, `SERVICE_JWT_SECRET`, 60s TTL); unknown or expired
  callers are rejected.
- Invalid or unknown credentials yield 401 `UNAUTHENTICATED` on every path —
  fresh-miss and cached-hit alike. There is no 502-on-invalid-creds path by
  construction.
- Deterministic guardrail scans (secret-pattern, prompt-injection,
  tool-risk) compile once and resolve per `failure_action`: fail-open
  unless a blocking policy demands `block`.

## Breaker / reservation / stream failure

`is_retryable_code` / `is_retryable_error(err, stream_started)` with
per-family `provider_timeout`; `Breakers::{allow, on_success, on_failure,
reset, guarded_call}`. Each request tracks `stream_started` — once bytes
have flowed, retries stop and the outcome records against the breaker.

## Invariants (CI-verifiable)

- `cargo test --locked --offline` passes (87 tests at HEAD: 51 src unit +
  36 integration; do not gate on exact count — gate on zero failures).
- `cargo clippy --all-targets` reports zero warnings.
- `cargo fmt --check` is clean.
- `Cargo.lock` is committed; dependencies stay pinned (`=`).
- No `unsafe` blocks on request paths.
- No `unwrap`/`expect` on request paths. Two documented exceptions, both
  `OnceLock`-cached regex literals (a broken literal fails `cargo test`):
  the `res!` macro's `Regex::new($p).unwrap()` in `guardrails.rs`, and
  `.expect("literal idempotency-key regex")` in `idempotency.rs`.
- `rust_decimal` (never `f64`) for money math.
- Python behavioral parity is proven by differential vectors in
  `rust/gateway/tests/vectors/` (costing, micros, guardrails, fingerprint,
  SSE frames/formats) PLUS the contract fixtures in
  `docs/migration/contracts/fixtures/` — `differential.rs` reads the
  fixtures dir first and falls back to the vendored `tests/vectors/` copies.

## Contracts

- Wire shapes come from `docs/migration/contracts/*.schema.json`.
  If Rust and Python disagree, Python is the oracle unless an approved
  ADR records the delta.

## Testing layout

Unit tests live in each `src/` module; integration tests in `tests/`:
`api.rs` (ingress), `differential.rs` (fixtures + guardrail vectors),
`costing_oracle.rs` (precomputed Python `calculate` vectors),
`sse_bytes.rs` / `sse_formats.rs` (byte framing). Vectors:
`tests/vectors/*.json` (6 files), fixtures: `docs/migration/contracts/fixtures/`.

## Shared principles

- Reuse first: stdlib, platform feature, or an installed dependency before
  new code; never add a dependency for what a few lines do.
- No speculative scaffolding: no empty placeholders, no utils-until-two-callers.
- One-way dependencies: each layer (or crate module) points only at more
  stable cores; never invert.
- Fail-closed enforcement, fail-open telemetry: policy denials never retry
  and never leak existence; metrics/logging never raise.
- Gate on zero failures/warnings, never on exact counts.
- Cross-boundary changes are contract-first: wire shapes and error bodies
  are specified before either side implements.
