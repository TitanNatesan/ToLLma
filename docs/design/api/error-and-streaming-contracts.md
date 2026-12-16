# Error and Streaming Contracts

## Error envelope (all HTTP surfaces)

```json
{
  "success": false,
  "error": {
    "code": "SCREAMING_SNAKE_CASE",
    "message": "human-readable, no stack traces/secrets",
    "retryable": true,
    "timestamp": "2026-01-01T00:00:00+00:00"
  }
}
```

- Implemented in `backend/src/tollms/core/exceptions.py` (`ErrorCode`, `ApplicationException`, `register_handlers`) and mirrored in `rust/gateway/src/error.rs`; both serialize the same envelope. `retryable` is true only for timeout, rate-limit, unavailable, stream-interrupt, database/cache/unknown classes — never for auth, not-found, validation, or local policy denials.
- Status mapping: 401 `UNAUTHENTICATED`/`INVALID_CREDENTIALS`; 403 `FORBIDDEN`/policy/model-not-allowed/guardrail-blocked/quota-exhausted; 404 `MODEL_NOT_FOUND` for unknown models and generic `NOT_FOUND` for unmatched routes (cross-owner/tenant misses use 404 oracle, never 403); 409 `CONFLICT` (in-flight duplicate, active generation, stale compaction); 422 `VALIDATION_ERROR`/`INVALID_CONFIGURATION`/`AMBIGUOUS_MODEL`; 429 `RATE_LIMITED` (includes `Retry-After`); 503 `DATABASE_ERROR`/`MODEL_UNAVAILABLE`/service-unavailable (includes `Retry-After` where applicable); 500 unhandled (sanitized).
- Gateways forward upstream provider failures through normalized codes preserving provider signal additively as `provider_status` and `provider_code`; the raw provider body/message never reaches clients verbatim. `ProviderHTTPError` maps provider 401/403/404/429/5xx into the canonical taxonomy at provider-runtime/classification, and provider 402 (payment required) maps to non-retryable `PROVIDER_ERROR` with the fixed sanitized message `"provider payment required"` (`provider_status`/`provider_code` preserved, raw body dropped). `Retry-After` header is set on 429/503.
- FastAPI 422 validation errors use the canonical envelope with field-safe messages. `X-Request-ID` uses exact charset parity (`1..128` ASCII `[A-Za-z0-9._:-]`) and is required only on routes that demand it (e.g. model-entry/model-list/guardrail-eval/ledger-append/accounting/runtime invoke binding); missing/invalid where required yields 422 on platform-workspace while Python optional seams generate a fresh UUID; Rust ingress replaces missing/invalid/overlong inbound values with a fresh UUID-v4 hex id so logs/echoed headers never carry injected/unbounded text. Internal service-identity headers are required and allowlisted by compile-time exact service name (env allowlist vars never widen/replace).
- Error responses never include stack traces, credentials, tokens, prompts, or message content; provider/runtime/edge error messages are sanitized (secret shapes redacted/truncated). Guardrail block messages carry category-only (reason redacted server-side).

## Idempotency semantics

Header `Idempotency-Key` optional on state-changing edge requests; shape `^[A-Za-z0-9:_\-.]{1,128}$` (invalid → 422, never silently truncated).

| Situation | Result |
|---|---|
| First request with key | Winner executes normally; claim/fingerprint recorded under key scope |
| Same key + same fingerprint, completed | Replay stored outcome; zero provider I/O and zero accounting touch |
| Same key + different fingerprint | 422 validation error |
| Same key, winner still in-flight | Waiter polls up to 30s; if unresolved → 409 conflict |
| Media outcome >256 KiB | Not replayable; same-key retry may re-execute/re-bill (accepted risk, logged 409/reuse limitation) |
| Valkey outage | Claims unavailable → fails open (duplicates may execute/re-bill; accepted risk — clients should not blind-retry timeouts) |

Implementation: `services/reliability/idempotency.py` / `api/public_gateway/idempotency.py` (Python platform public media API edge) and `rust/gateway/src/idempotency.rs` (Rust public LLM chat edge), both using fingerprint-bound `tollma:idem:*` Valkey claims; database-level `client_key` unique per user provides additional message adoption for generation retries. The separate edge implementations are part of the documented dual-edge policy-drift limitation (`../../architecture/TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md` §14.1).

## Deadlines, timeouts, retries, circuit breaker

- **Headers**: `X-Request-ID` always propagated; `X-Deadline-Ms` carries remaining budget and is decremented each hop; local timeouts take `min(remaining, family timeout)`. Default edge deadline 120000ms (`DEFAULT_DEADLINE_MS`); Python internal transport default 50s; Rust internal timeout default 50s.
- **Provider family timeouts**: OPENAI/CUSTOM 120s, ANTHROPIC 120s, GEMINI/VERTEX 180s, BEDROCK 300s (`services/reliability/breaker.py` / `rust/gateway/src/breaker.rs`), clamped by explicit inbound `X-Deadline-Ms`; provider-runtime owns bounded provider retries/circuit-breaker outcomes (single logical invoke at the Rust edge; canonical Python client sends one request).
- **Retries**: bounded safe retryable error codes only, never after first client-visible stream byte; circuit breaker per provider key opens/half-opens and runtime `guarded_call` records outcomes. Streaming failures after bytes delivered emit interrupted frame and stop retries.
- **Guardrail timeout/failure**: precedence per-evaluator config > policy `evaluator_timeout_ms` (default 5000ms) > Laya `LAYA_TIMEOUT_MS`/default; sync bridge waits up to 12s; bridge failure fails closed only when a blocking pre policy has `failure_action=block`, otherwise fails open + `bridge_timeout` trigger. LLM-judge invalid/unparseable/malformed output raises `GuardrailEvaluationError` so policy `failure_action` (allow fallback vs fail-closed block) and `failure_kind` decide — no fabricated allow verdict.

## Streaming SSE contracts

### Public LLM chat edge SSE (Rust gateway)

- Responses are `text/event-stream` with `data: <json>\n\n` frames and formats matching OpenAI Chat, Anthropic Messages, and OpenAI Responses (`sse.rs` / Python emitters). OpenAI Chat streams end with `data: [DONE]\n\n`.
- Rust `StreamChunk` payload fields mirror Python: `delta`, token counters (`prompt_tokens`, `completion_tokens`, `total_tokens`, `cache_read_tokens`, `cache_write_tokens`, `reasoning_tokens`, nullable until known), `images`, `tool_call_delta` `{index,id,name,arguments_delta}`, `finish_reason`.
- **Terminal finish chunk (Rust OpenAI Chat SSE):** completed streams always emit a terminal finish chunk with non-null `finish_reason` before the usage chunk and `data: [DONE]`: provider-supplied reason preserved; text-only streams fallback `stop`; tool calls `tool_calls`; Anthropic `tool_use` normalized to `tool_calls`. `sse_formats` vectors updated.
- Terminal usage may arrive in a chunk after `finish_reason`; consumers must drain to end-of-stream. Finalization/costing runs exactly once at terminal path.
- **Mid-stream error**: canonical `interrupted` event/payload with `code: STREAM_INTERRUPTED`, `retryable: true`, trace/request id; no retry after bytes; no silent partial-cost omission (terminal accounting persists partial usage as estimated where provider counts are missing).
- **Client disconnect/cancel**: stream closes upstream connection; generation cancellation sets Valkey `cancel_requested` flag (Python in-app path) and persists partial content as `CANCELLED`; in-flight chunks may still persist (documented limit). Rust stream disconnect uses canonical accounting finalize for observed partial usage or refund for zero usage.

### In-app streaming (platform-workspace)

`POST /api/v1/gateway/stream` on `platform-workspace :8000` starts generation; the response identifies `generation_id`. `GET /api/v1/gateway/stream/{generation_id}` reattaches (buffered current text + live deltas; durable row backfill after terminal). Cancel via `POST /api/v1/gateway/generations/{id}/cancel`; status/by-client endpoints expose active state; `conversations/{id}/active-generation` returns `200 null` when none (not 404). Provider execution uses the canonical `provider_runtime` client (HTTP SSE to provider-runtime when `PROVIDER_RUNTIME_BASE_URL` is set). Buffers/subscriber queues are in-process, Valkey pointers `tollma:generation:*` are non-durable; `platform-workspace` startup/shutdown sweep marks stale `QUEUED/RUNNING` rows `FAILED`.

### Public non-stream response

Canonical `ChatResult`/`ProviderResponseBody`: `text`, token counters, images, normalized `tool_calls` (`{id,name,arguments}`), finish reason. Responses are shaped to the requested API dialect (OpenAI Chat, OpenAI Responses, Anthropic Messages) by edge translators.

## Provider error normalization

| Provider signal | Normalized code | Retryable? |
|---|---|---|
| 401/403 invalid credentials | `INVALID_CREDENTIALS` | no |
| 402 payment required | `PROVIDER_ERROR` (fixed message `"provider payment required"`) | no |
| 404 model missing | `MODEL_NOT_FOUND` | no |
| 429 rate limited / quota | `RATE_LIMITED` | yes (before bytes) |
| Timeout/connection abort | `TIMEOUT` | yes (before bytes) |
| 5xx / unavailable | `MODEL_UNAVAILABLE` | yes (before bytes) |
| Validation / bad request | `VALIDATION_ERROR` (422) | no |
| Local guardrail/budget/IP deny | `FORBIDDEN` (403) | no |

`provider_status` and `provider_code` are additive diagnostic fields; downstream logic branches only on normalized `code`.

## Health error/readiness responses

- Python `/health`: liveness 200; `/health/live` is an alias returning the same liveness response.
- Python `/health/ready`: 200 `{status:"ok", database:"reachable", migration:{expected,live}, catalog_seeded}` or 503 `{status:"degraded", database:"unreachable"}` / migration-mismatch body with expected/live lists.
- `/health/cache`: always 200, `status:"healthy"|"degraded"`, hit rate/keys/server fields; Valkey outage degrades body, not HTTP status.
- Rust `/health/ready`: 503 unless Valkey (when cache enabled) and invoke/broker/catalog probes are reachable.
- `provider-runtime` `/health/ready`: 200 with `valkey:"reachable"|"bypass"` (probe cache best-effort; never 503 on Valkey).
- Sidecars: `embd` `/ready` 503 until model loaded/validated; `ocr` `/ready` 503 until warmup + `OCR_CAPABILITY_CONFIRMED=true`; `laya` `/ready` 200 only when checkpoint loaded + warmup succeeded and 503 while unloaded/failed (real readiness; `/health` also 503 when unloaded).
