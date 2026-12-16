# 05 — Request Lifecycle

ToLLma has **two authoritative public API edges** plus the in-app/agent planes today: the **Rust public LLM chat edge** (`gateway :8101`, external `/v1/*` chat/responses/messages/models/me), the **platform-workspace public media API edge** (`platform-workspace :8000`, `/v1/images/*`, `/v1/videos/generations` with its own API-key policy/guardrail/idempotency/accounting pipeline), the **platform-workspace in-app plane** (`:8000`, serving frontend session streaming, attachments and pickers), and **agent runs** queued on the platform origin and executed by the durable worker. All provider I/O on both public edges flows through `provider-runtime` via the canonical `provider_runtime` client; persistence and canonical accounting are owned by `platform-workspace` (Rust reaches them over `/internal/v1/*` seams). Both public edges converge on canonical provider execution and PostgreSQL accounting, but their API-key policy/guardrail/idempotency orchestration is implemented separately (policy-drift risk tracked in [`TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md`](TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md) §14.1).

## Public LLM chat request through the Rust edge

## Public LLM chat request through the Rust edge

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
    G->>P: POST /internal/v1/key-context (hash)
    P-->>G: KeyContext (local 30s cache, tombstone/invalidation checked per hit)
    G->>V: check Valkey keytomb and apikey markers (fail closed if unavailable)
    G->>P: POST /internal/v1/model-entry (owner scope)
    P-->>G: model metadata + prices/pin
    G->>G: key policy + model allow-list
    G->>P: POST /internal/v1/accounting/reserve
    P->>P: cap/pool checks vs usage_ledger + open holds, insert budget_holds
    P-->>G: hold_id
    G->>V: operational rate-limit check/reserve
    G->>P: POST /internal/v1/credential-mint (vault:s3-cred:*)
    P-->>G: single-use credential_ref (60s TTL)
    G->>P: POST /internal/v1/guardrail-eval (pre)
    P-->>G: verdict / action
    G->>R: POST /internal/v1/invoke + credential_ref (JSON or SSE)
    R->>P: POST /internal/v1/credential/redeem
    P-->>R: decrypted provider material (server-side only)
    R->>L: provider API call (retries/breaker owned by runtime)
    L-->>R: completion / stream
    R-->>G: ProviderResponse or SSE chunks
    G->>P: POST /internal/v1/accounting/finalize (usage_ledger + hold + outbox + projections)
    P-->>G: committed ledger result
    G->>P: POST /internal/v1/guardrail-eval (post) + prompt-log-append
    G-->>C: response / SSE frames
```

### Step details

1. **Ingress & request context** — `request_context.rs` normalizes/propagates `X-Request-ID` and `X-Deadline-Ms`, parses optional `Idempotency-Key`/`X-Tollma-Session-Key`; default deadline 120000 ms. Route translators (`translate.rs`) normalize OpenAI Chat/Responses/Anthropic Messages bodies and preserve 422 validation messages.
2. **Key authentication** — `Authorization: Bearer <key>` or `x-api-key` (`x-api-key` wins when non-blank), SHA-256 hash lookup via `POST /internal/v1/key-context` on platform-workspace. Compiled `KeyContext` (owner status, org/scope, limits, IP allow/deny rules, model permissions) is cached locally ≤30 s bounded to 10,000 entries; every cached hit checks Valkey revocation tombstone (`tollma:keytomb:<hash>`) and platform context invalidation/version (`tollma:apikey:<hash>`) before serving, and fails closed 503 if that store check is unavailable. Revocation/policy invalidation therefore takes effect immediately on cached hits (valid non-revoked entries still served locally). Unknown/invalid credentials return 401 `UNAUTHENTICATED`; dependency failures surface as 503 `DATABASE_ERROR`, never masked as 401.
3. **Catalog resolution & policy gates** — owner-scoped `POST /internal/v1/model-entry` returns provider-model row + repository metadata + per-1M pricing snapshot and pin (scoped 404 is a deny; unknown model maps to HTTP 404 error code `MODEL_NOT_FOUND` while generic unmatched routes remain `NOT_FOUND`; other failure falls back to registered-model pricing); key policy checks owner active/deleted/pending, enabled/expiry, IP allow/deny (deny wins; missing/unparseable IP fails closed when rules exist), model allow-list by canonical row UUIDs.
4. **Canonical accounting reserve** — `POST /internal/v1/accounting/reserve` transactionally/idempotently checks caps and pools for key lifetime/daily/monthly/reset windows and org/model/user/key pools against `usage_ledger` actuals + open holds, and inserts a durable held `budget_holds` row (`request_id` + deterministic fingerprint). Money denials return 403/429; DB/accounting failure fails closed 503 before provider I/O.
5. **Operational limits** — Valkey `tollma:apilim:*` fixed-window rate limits (never money authority); a denial releases the canonical hold and returns 429/403 with `Retry-After` where applicable.
6. **Credential mint** — gateway requests `POST /internal/v1/credential-mint` after the hold exists and passes only `credential_ref` (`{ref, expires_at}`, single-use `vault:s3-cred:*`, 60 s TTL). A mint failure releases the hold and fails closed 503.
7. **Guardrails** — deterministic scans run in the edge; policy resolution/remote evaluators go through `POST /internal/v1/guardrail-eval`. LLM-judge output is parsed strictly: invalid/unparseable/malformed judge output raises `GuardrailEvaluationError` so policy `failure_action` (allow fallback vs fail-closed block) and `failure_kind` decide. Pre-policy blocks return 403 before provider I/O and release the canonical hold; post evaluation is audit-first (non-stream may withhold, stream is audit-only). See [`../design/guardrails/README.md`](../design/guardrails/README.md).
8. **Provider execution** — gateway sends **one logical invoke** to `provider-runtime` (`POST /internal/v1/invoke` with unified envelope). The runtime dispatches refs through `CredentialProviderRouter` (`vault:s3-cred:*` → broker redeem; `provider:<uuid>` → local resolve), builds the adapter, forwards sampling/tools/tool_choice, owns bounded provider retries/circuit breaker, maps typed `ProviderHTTPError` (401/403→`INVALID_CREDENTIALS`, 404→`MODEL_NOT_FOUND`, 402→`PROVIDER_ERROR` non-retryable fixed sanitized message `provider payment required` with `provider_status`/`provider_code` preserved and no raw body, 429→`RATE_LIMITED`, 5xx→`MODEL_UNAVAILABLE`), and returns typed JSON or SSE `StreamChunk` frames. Provider-family timeouts: OpenAI/Anthropic 120 s, Gemini/Vertex 180 s, Bedrock 300 s, clamped by explicit inbound deadline. Mid-stream failure emits an `interrupted` envelope; no retry after first client-visible byte.
9. **Finalization** — Rust gateway computes costs with `rust_decimal` (unpriced → NULL), then sends **one transactional finalize** `POST /internal/v1/accounting/finalize`: platform commits `usage_ledger` + hold terminal transition + same-transaction `outbox_events` (durable audit/idempotency rows; daily 180-day retention sweep, no consumer; money events only via owning-transaction append) + legacy projections (`api_request_logs`/`request_logs`). Success is never returned without a committed ledger response; finalize failure refunds the hold and fails closed 503. Failed/cancelled/provider-error paths call canonical refund or finalize with partial observed usage; stream disconnect finalizes observed usage or refunds zero usage. Prompt-log append is best-effort fail-open after ledger/guardrail.

### Streaming lifecycle

- **Public SSE**: gateway forwards runtime SSE chunks as OpenAI/Anthropic/Responses frames; Rust OpenAI Chat SSE always emits a terminal finish chunk with non-null `finish_reason` (provider reason preserved; text-only fallback `stop`, tools `tool_calls`, `tool_use` normalized to `tool_calls`) before the usage chunk and `data: [DONE]`; terminal usage triggers one canonical finalize; client cancellation/disconnect uses canonical finalize (observed partial usage) or refund (zero usage).
- **In-app chat streaming (platform-owned)**: `POST /api/v1/gateway/stream` on platform-workspace `:8000` starts a generation and returns a `generation_id`; `GET /api/v1/gateway/stream/{id}` reattaches to buffered/live events; `POST /api/v1/gateway/generations/{id}/cancel` sets a cancel flag; status/by-client endpoints expose active generation state. `services/generation/` persists assistant message rows (`QUEUED → RUNNING → COMPLETED|CANCELLED|FAILED`), buffers partial output, and **platform-workspace** owns the startup/shutdown sweep of dead `QUEUED/RUNNING` rows to `FAILED`.
- **Active generation query**: `GET /api/v1/conversations/{id}/active-generation` returns `200 null` when the conversation exists with no active/terminal generation; unknown/foreign conversations still return 404.

## In-app chat request (platform-workspace)

1. Browser calls `platform-workspace :8000` via `apiBase()` for conversation/message management, chat key/model pickers (`/api/v1/chat/keys`, `/api/v1/chat/models`), attachments (`/api/v1/chat/attachments*`), and generation (`/api/v1/gateway/stream`, reattach, cancel, status; non-stream `/api/v1/gateway/chat` also available on platform for session users).
2. Session cookie/Bearer → `require_active_user` (verified email, not pending deletion, age confirmed).
3. Service resolves selected provider/model/key, runs policy/guardrails/accounting checks, creates user/assistant message rows (tree versioning), starts generation task via `services/generation`; the driver calls the canonical `provider_runtime` client (`chat_stream` with unified envelope + broker credential ref → HTTP SSE to `provider-runtime` in Compose).
4. Tree edits/regenerations create sibling message nodes (`POST /api/v1/messages/{id}/regenerate`, `PATCH /api/v1/messages/{id}`); switching branches uses `POST /api/v1/conversations/{id}/select` and persists `conversations.active_leaf_message_id`.
5. Compaction (`POST /api/v1/conversations/{id}/compact`) creates `Role.SUMMARY` message nodes and summarizes via the selected model through the canonical provider client; auto compaction triggers pre-send near 80% context window.
6. Public media requests use the separate public media API edge below, not the session in-app pipeline.

## Public media API edge (platform-workspace :8000)

The public media API edge is authoritative for `POST /v1/images/generations`, `POST /v1/images/edits`, and `POST /v1/videos/generations` (`api/public_gateway/router.py`); Rust gateway media routes are 422 stubs by design. Pipeline:

1. API-key authentication (`api_key_required`) against PostgreSQL (`Authorization: Bearer` or `x-api-key`, non-blank `x-api-key` wins); invalid/revoked key → 401 `UNAUTHENTICATED`.
2. Optional `Idempotency-Key` Valkey claim (`tollma:idem:*`), fingerprint-bound: replay returns stored outcome; mismatch 422; in-flight wait/replay/conflict.
3. Owner/org-scoped model resolution direct from PostgreSQL, scope pin (404-oracle), model allow-list and endpoint capability checks; key policy/IP rules and org spend cap.
4. In-process guardrail pre (platform enforcement): blocking verdict → 403 category-only before provider I/O.
5. Canonical accounting reserve (`POST` internal seam not used; `services.accounting.reserve` in-process) against PostgreSQL `usage_ledger` + durable `budget_holds`; money denial fail-closed; operational Valkey limits then run with `include_money=False` (denial releases the canonical hold).
6. Canonical provider execution via `provider_runtime_client.call_endpoint` with unified envelope (`provider-runtime /internal/v1/invoke` for media endpoint).
7. Canonical accounting finalize/refund (transactional ledger + hold terminal + same-transaction outbox + legacy projections), synchronous fail-open prompt-log capture, and idempotency completion; response is a base64 media payload (`data[]`, `created`, `model`; video shape adds `id`/`object`/`status`).

This edge shares canonical `provider-runtime` execution and PostgreSQL accounting with the Rust LLM chat edge but not its policy/guardrail/idempotency pipeline (cross-edge drift risk and contract-test ownership: [`TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md`](TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md) §13.3/§14.1).

## Agent invoke request (async queue + durable worker)

- `POST /v1/agents/{agent_id}/invoke` is served **only by `platform-workspace`** (`api/agent_runs/router.py`); the Rust edge returns 404 and no duplicate route is planned. Public callers authenticate with an API key; session test path is `POST /api/v1/agent-runs/test`. Both authorize agent ownership/grants, org membership, model permissions, budget pools, and idempotency (`Idempotency-Key`), persist a `queued` `agent_runs` row with **Fernet-encrypted input**, and return **HTTP 202** immediately.
- The platform **single durable worker** (`services/jobs/worker.py` → `services/agents/worker.py`) claims queued runs (`FOR UPDATE SKIP LOCKED`), reclaims stale running runs with bounded attempts, decrypts input, and runs `services/agents/executor.py::run_loop` with production defaults: model calls via `provider_runtime` client (canonical boundary), tools via `services/tools` registry/MCP/approvals with stored HTTP tool endpoint, KB retrieval via `services/kb/rag.py`, guardrail bindings, memory recall hook (refs only, scope/consent checked).
- The executor persists each step (`agent_steps`), parks guarded tool calls for approvals (no self-approve), expires pending approvals via `approval-expiry` job, resumes/re-prompts after decisions, supports cancel, and enforces `execution_limits` (`max_iterations`, `max_tool_calls`, `max_cost_usd`, `max_duration_s`) with per-run accounting. Failed start transitions run to `failed` (`error_code="invocation_failed"`). Direct test-invoke of an approval-required tool remains honestly 422 (`tool requires human approval: invoke it from an agent run`).

## Eval run lifecycle

- `POST /api/v1/evals/datasets/{dataset_id}/runs` persists a queued `eval_runs` row (`model_id`, `finished_at` columns) and returns HTTP 202.
- The durable worker `eval-runs` pass claims queued rows, authorizes the target owner scope, and executes all 9 targets (`model_behavior`, `prompt_version`, `agent_version`, `retrieval_quality`, `retrieval_config`, `embedding_quality`, `ocr_quality`, `guardrail`, `tool_execution`) with the documented `input_ref` contract. Unsupported/unresolvable targets yield explicit errors (API unsupported target type → 422); deterministic per-case failures land terminal `partial`; whole-run infrastructure failure retries then fails.

## Failure and recovery semantics

| Failure | Behavior |
|---|---|
| Invalid/revoked API key | 401 `UNAUTHENTICATED` (`x-api-key` accepted; non-blank wins) |
| Provider 4xx/5xx/timeout | Normalized provider error envelope with `provider_status`/`provider_code` preserved; 402 payment required → non-retryable `PROVIDER_ERROR` fixed message `provider payment required`, no raw body; runtime retries bounded once-per-logical invoke; no retry after bytes |
| Circuit breaker open | 503 `MODEL_UNAVAILABLE` for that provider key; half-open probe recovery |
| Valkey outage | Sessions/auth fail closed; per-principal high-risk/mutation limits fail closed 503; operational rate windows/idempotency fail open; Rust readiness 503 when cache enabled; accounting remains PostgreSQL-authoritative |
| Postgres/accounting unavailable or migration mismatch | Python `/health/ready` 503; accounting reserve/finalize/refund fail closed 503 (no success without committed ledger) |
| Finalize/ledger failure | Request fails closed (503) and hold is refunded; no unlogged success |
| Client cancel | Generation transitions `CANCELLED` with partial content persisted; canonical accounting finalizes observed partial usage or refunds zero usage |
| Process restart mid-generation | `platform-workspace` startup/shutdown sweep marks `QUEUED/RUNNING` rows `FAILED`; Rust gateway holds no generation state |
| Worker crash mid-run | Row-claimed passes recover at startup: agent runs requeued/failed by attempt cap, stalled eval runs reclaimed/exhausted, KB jobs recovered, memory embeddings retried bounded |

For exact API shapes see [`../design/api/README.md`](../design/api/README.md); for accounting internals see [`../design/usage-and-billing/README.md`](../design/usage-and-billing/README.md).
