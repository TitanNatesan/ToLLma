# 05 — Request Lifecycle

ToLLma has three generation planes today: the **Rust public edge** (external `/v1/*`, chat-first), the **Python legacy edge** (`gateway-python-legacy`, fallback + in-app streaming/media), and **agent runs** on the platform origin. All provider I/O flows through `provider-runtime`; persistence and accounting are owned by `platform-workspace` seams (or the Python edge's in-process legacy path for generation rows).

## Public chat request through the Rust edge

```mermaid
sequenceDiagram
    participant C as Client
    participant G as gateway (Rust)
    participant P as platform-workspace
    participant R as provider-runtime
    participant V as Valkey
    participant L as LLM provider

    C->>G: POST /v1/chat/completions + API key
    G->>G: request context (X-Request-ID, deadline, idempotency)
    G->>P: key-context (auth / policy / owner verdict)
    P-->>G: KeyContext (cached 30s in-process)
    G->>P: budget-reserve + pool-check
    P->>V: counters + durable hold mirror
    P-->>G: reservation / hold
    G->>P: model-entry + pricing-snapshot
    P-->>G: model metadata + prices
    G->>P: guardrail-eval (if applicable)
    G->>P: credential-mint (vault:s3-cred:*)
    P-->>G: single-use credential_ref (60s TTL)
    G->>R: POST /internal/v1/invoke + credential_ref
    R->>P: POST /internal/v1/credential/redeem
    P-->>R: decrypted provider material (server-side only)
    R->>L: provider API call (SSE or JSON)
    L-->>R: completion / stream
    R-->>G: ProviderResponse or SSE chunks
    G-->>C: response / SSE frames
    G->>P: ledger-append + prompt-log-append
    G->>P: budget-settle or refund
    P->>V: reconcile spend counters
```

### Step details

1. **Ingress & request context** — `request_context_middleware` stamps a request context, enforces the deadline (`DEFAULT_DEADLINE_MS` 120000 default), and propagates `X-Request-ID`, `X-Deadline-Ms`, `X-Service-Name`, `X-Service-Version`. Route translators (`translate.rs`) normalize OpenAI Chat/Responses/Anthropic Messages bodies and preserve 422 validation messages.
2. **Key authentication** — `Authorization: Bearer <key>` or `x-api-key` (`x-api-key` wins when non-blank), SHA-256 hash lookup via `GET/POST /internal/v1/key-context` on platform-workspace. Compiled `KeyContext` (owner status, org/skope, limits, IP allow/deny rules, model permissions, credential ref info) is cached in-process for ≤30 s bounded to 10,000 entries. Unknown/invalid credentials return 401 `UNAUTHENTICATED`; dependency failures surface as 503 `DATABASE_ERROR`, never masked as 401.
3. **Policy gates** — IP allow/deny rules (deny wins; missing/unparseable IP fails closed when rules exist), key enabled/expiry, owner active/deleted/pending checks, model allow-list/capability gates.
4. **Reservation & budget** — Readable spend comes from the platform spend-snapshot broker (`SPEND_SNAPSHOT_URL`) when configured, otherwise the Valkey lifetime counter fallback (missing counter = zero, corrupt counter or read outage = 503; see [`06-ai-gateway-architecture.md`](06-ai-gateway-architecture.md#spend-source-and-fallback-polarity)). Reservation slots keyed by `(key, provider, model, request_id)` reserve estimate counters; readable spend + estimate over cap denies 403 and rolls back. Post-call reconciliation moves counters to actuals and can trip the overbudget flag (Valkey TTL to next UTC day) but never denies the completed request.
5. **Idempotency** — optional `Idempotency-Key` (≤128 chars, `^[A-Za-z0-9:_\-.]{1,128}$`) is fingerprint-bound per key/scope. Same fingerprint replays completed outcome, mismatch returns 422, in-flight duplicate waits and returns 409 if unresolved. No provider I/O or extra accounting on replay.
6. **Model resolution & pricing** — `POST /internal/v1/model-entry` returns provider-model row + repository metadata + per-1M pricing snapshot and pin. Repository prices override per field; null pricing means unpriced (money fields stay null; never zero). Endpoint routing chooses adapter by provider family + model `primary_endpoint`.
7. **Guardrails** — deterministic scans run in the edge; policy resolution/remote evaluators go through `POST /internal/v1/guardrail-eval`. Pre-policy blocks return 403 before provider I/O; post evaluation is audit-first. See [`../design/guardrails/README.md`](../design/guardrails/README.md).
8. **Credential exchange** — gateway requests `POST /internal/v1/credential-mint` and passes only `credential_ref` (`{ref, expires_at}`). `provider-runtime` dispatches refs through `CredentialProviderRouter`: `vault:s3-cred:*` → broker redeem (`POST /internal/v1/credential/redeem`); `provider:<uuid>` → local resolve (`POST /internal/v1/credential/resolve`). Decrypted material stays in provider-runtime memory for the call and is never logged/persisted.
9. **Provider execution** — runtime invokes adapter via `dispatch.call_endpoint` (breaker + bounded pre-byte retry) or streams `chat_stream` chunks as SSE `data:` frames. Mid-stream failure emits an `interrupted` envelope; no retry after first client-visible byte.
10. **Finalization** — Rust gateway computes costs with `rust_decimal`, appends ledger rows via `POST /internal/v1/ledger-append` (`api_request_logs` target) and optional `prompt-log-append`, then settles (`POST /internal/v1/budget-settle`) or refunds (`/budget-refund`) the reservation. Ledger append failure is fail-closed: request surfaces 503 and reservation is refunded.

## Streaming lifecycle (Rust edge / Python edge)

- **Public SSE**: gateway forwards provider chunks as SSE frames; terminal usage reconciles reservations and writes exactly one ledger row; client cancellation closes the upstream connection and triggers refund/settlement with any partial usage.
- **In-app chat streaming (Python-only)**: `POST /api/v1/gateway/stream` starts a generation and returns a `generation_id`; `GET /api/v1/gateway/stream/{id}` reattaches to buffered/live events; `POST /api/v1/gateway/generations/{id}/cancel` sets a cancel flag; status/by-client endpoints expose active generation state. `services/generation/` persists assistant message rows (`QUEUED → RUNNING → COMPLETED|CANCELLED|FAILED`), buffers partial output, and on startup sweeps dead `QUEUED/RUNNING` rows to `FAILED` (only `gateway-python-legacy` owns this sweep).
- **Active generation query**: `GET /api/v1/conversations/{id}/active-generation` returns `200 null` when the conversation exists with no active/terminal generation; unknown/foreign conversations still return 404.

## In-app chat request (platform workspace + legacy edge)

1. Browser calls `platform-workspace` for conversation/message management and key picker (`/api/v1/chat/keys`, `/api/v1/chat/models`) and `gateway-python-legacy` (or Rust `/api/v1/gateway/chat` non-stream JSON) for generation.
2. Session cookie/Bearer → `require_active_user` (verified email, not pending deletion, age confirmed).
3. Service resolves selected provider/model/key, runs policy/guardrails/budget checks, creates user/assistant message rows (tree versioning), starts generation task via `services/generation` (adapter build + dispatch through provider-runtime HTTP client or same-process fallback).
4. Tree edits/regenerations create sibling message nodes (`POST /api/v1/messages/{id}/regenerate`, `PATCH /api/v1/messages/{id}`); switching branches uses `POST /api/v1/conversations/{id}/select` and persists `conversations.active_leaf_message_id`.
5. Compaction (`POST /api/v1/conversations/{id}/compact`) creates `Role.SUMMARY` message nodes and summarizes via the selected model; auto compaction triggers pre-send near 80% context window.

## Agent invoke request

- `POST /v1/agents/{agent_id}/invoke` is served **only by `platform-workspace`** (`api/agent_runs/router.py`); the Rust edge returns 404 and no duplicate route is planned. Public callers authenticate with an API key; `agent_runs` checks agent ownership/grants, org membership, model permissions, budget pools, and idempotency (`Idempotency-Key`), creates a persisted `agent_runs` row, and runs `services/agents/executor.run_loop` in a background task.
- Session-authenticated test path `POST /api/v1/agent-runs/test` builds the gateway model call via `_gateway_model_call` (same path as public invoke). If starting the run fails, the run transitions to `failed` (`error_code="invocation_failed"`, DEF-QA-03 fix).
- The executor persists each step (`agent_steps`), calls model through the existing gateway adapter/dispatch path (no second provider engine), calls tools through the tools registry seam, pauses for approvals on guarded tools, and enforces `execution_limits` (`max_iterations`, `max_tool_calls`, `max_cost_usd`, `max_duration_s`).

## Failure and recovery semantics

| Failure | Behavior |
|---|---|
| Invalid/revoked API key | 401 `UNAUTHENTICATED` (Python supports `x-api-key` too; Rust now accepts both) |
| Provider 4xx/5xx/timeout | Normalized provider error envelope with provider code/status preserved; safe codes retried up to 3 attempts before client-visible bytes |
| Circuit breaker open | 503 `MODEL_UNAVAILABLE` for that provider key; half-open probe recovery |
| Valkey outage | Sessions auth fails closed (503); rate windows and unreadable budget counters fail open; idempotency fails open (accepted risk); Rust edge readiness 503 when cache required (cache disabled = satisfied) |
| Postgres/migration mismatch | Python `/health/ready` 503; platform seams fail closed (503) |
| Ledger append failure | Request fails closed (503) and reservation is refunded; no unlogged success |
| Client cancel | Generation transitions `CANCELLED` with partial content persisted (usage estimated where needed) |
| Process restart mid-generation | Only `gateway-python-legacy` startup/shutdown sweep marks `QUEUED/RUNNING` rows `FAILED`; Rust edge has no generation state |

For exact API shapes see [`../design/api/README.md`](../design/api/README.md); for accounting internals see [`../design/usage-and-billing/README.md`](../design/usage-and-billing/README.md).
