# Final Architecture — ToLLma Consolidation

Date: 2026-12-16
Source of truth: repository working tree at `HEAD 04c8dc4` with mission changes staged (no commits by the mission).
See also: `docs/architecture/TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md` (source-verified reference, 5 Mermaid diagrams).

## 1. Final topology

12 Compose service definitions: **11 long-running services + one-shot `migrate`**.

| Service | Role / ownership |
|---|---|
| `gateway` (Rust/Axum) | Authoritative public LLM chat ingress: `/v1/chat/completions`, `/v1/responses`, `/v1/messages`, `/v1/models`, `/v1/me`, `/api/v1/gateway/chat` (API-key), health. Owns API-key auth/cache with tombstone/invalidations, request validation, deterministic guardrails, canonical accounting reserve/finalize/refund, idempotency, streaming SSE, provider-runtime orchestration, prompt-log append. |
| `platform-workspace` (Python/FastAPI) | Authoritative platform/application API: auth/orgs/users/teams/roles, virtual-key management, provider credentials/metadata, model catalog/config, pricing/budgets, usage/accounting ledger, conversations/messages, KB, agents/tools/MCP/skills, guardrails, evals/prompts, admin APIs, `/internal/v1/*` service seams, all background worker passes and maintenance schedulers. Also authoritative public media API edge (`/v1/images/*`, `/v1/videos/generations`) with its own API-key policy/idempotency/accounting pipeline sharing provider-runtime and canonical accounting. Owns session in-app chat/streaming/reattach/cancel/status, attachments, chat key/model pickers, and stale-generation sweep. |
| `provider-runtime` (Python/FastAPI) | Single canonical upstream provider execution boundary: `/internal/v1/invoke` for all 10 adapter endpoints (chat_completions, responses, messages, converse, embeddings, images/generations, images/edits, audio/transcriptions, audio/speech, video/generations) and `/internal/v1/probe`; owns adapters, wire translation, provider retries/breaker, typed provider errors, usage/media normalization, per-family deadlines and credential redeem/resolve via platform HTTP. No DB, no ML sidecar, no ml network. |
| `frontend` (Next.js 16.5 App Router) | UI. All browser API calls go through `apiBase()` to platform-workspace `:8000`; no legacy `:8103` base or `NEXT_PUBLIC_GATEWAY_URL`. Public SDK docs point chat to Rust `:8101` and media to platform `:8000`. |
| `embd` | Embedding orchestration/model catalog/download/admin: model hub, sentence-transformers runtime, multimodal Qwen runtime, TEI routing and prefixes/normalization. |
| `tei` | Specialized optimized CPU HTTP inference for the pinned BERT-compatible model snapshot shared read-only from `embd_model_cache`; consumed by `embd` (`EMBD_TEXT_BACKEND=auto|tei|st`). Distinct from embd model lifecycle/ST/multimodal responsibilities. |
| `ocr` | PaddleOCR PP-OCRv5 sidecar (operator capability gate `OCR_CAPABILITY_CONFIRMED`), used by platform KB ingest/evals; optional Qwen-VL adapter config-gated. |
| `laya` | Guardrail model server; `/health` and `/ready` return 503 when model is not loaded, 200 when loaded. |
| `postgres` | System of record: 101 tables including canonical `usage_ledger` and durable `budget_holds`; Alembic head `p4a_async_runtime`. |
| `valkey` | Operational state only: sessions/auth/rate-limit counters, idempotency claims, credential refs, key-context cache/tombstones/invalidation, locks, derived caches, metrics. No money authority. |
| `qdrant` | Vector store for KB chunk collections and memory fact collections (`kb_chunks__*`, `memory_facts__*`). |
| `migrate` | One-shot `alembic upgrade heads`, gates platform startup on completion. |

Non-Compose: `landing/` static Next.js export for GitHub Pages (no backend/API calls, retained separately).

## 2. Request execution flow

### Public LLM chat (Rust gateway `:8101`)
1. Client sends API key to `/v1/chat/completions|responses|messages`; Rust validates key header, extracts validated `X-Request-ID`/deadline, claims idempotency (`tollma:idem:*`).
2. Key context comes from platform `/internal/v1/key-context` (gateway-only exact service identity + JWT/header/body/request-ID binding); local 30s cache hits are checked against Valkey tombstone (`tollma:keytomb:<hash>`) and platform context invalidation (`tollma:apikey:<hash>`); revoked/changed keys refresh/fail immediately and Valkey outage fails closed.
3. Rust enforces owner/enabled/expiry/IP policy, model catalog/allow-list, client IP via trusted proxy allowlist only (`TRUSTED_PROXIES`, no implicit private trust).
4. Canonical accounting reserve (`POST /internal/v1/accounting/reserve`) atomically checks caps/pools in PostgreSQL against `usage_ledger` + open `budget_holds`, creates hold; denials return structured 403/429 without provider spend.
5. Rust runs deterministic guardrails + remote `/internal/v1/guardrail-eval` (gateway-only, evaluator timeout clamped), mints single-use `vault:s3-cred:*` credential ref via platform `/internal/v1/credential-mint` (gateway-only), and calls provider-runtime `/internal/v1/invoke` once (runtime owns provider retry/breaker; single logical invoke).
6. provider-runtime redeems credential ref via platform `/internal/v1/credential/redeem` (provider-runtime-only), builds adapter with full model metadata, calls upstream provider with family-aware timeout, normalizes usage/tool/media/errors.
7. On success/failed/partial/cancelled outcome Rust calls canonical accounting finalize/refund (same request/hold ID, idempotent); finalize commits `usage_ledger` row + hold terminal + legacy projection (`api_request_logs`) + same-tx outbox audit events; success is returned only after finalize commits. Streaming emits terminal finish chunk with `finish_reason` before usage chunk and `[DONE]`; mid-stream error/disconnect bills partial usage; no duplicate terminal finalize via drop guards.
8. Prompt-log append is fail-open observability after; no money authority in Valkey.
9. `/v1/me` reads authoritative accounting snapshot.

### In-app session streaming/chat (platform-workspace `:8000`)
1. Browser authenticates with session cookie/CSRF; `/api/v1/gateway/stream` selects/loads chat key directly from PostgreSQL (`_require_chat_key`), validates policy using canonical accounting reserve, runs guardrails/attachments/compaction.
2. Generation manager executes in platform process (single-worker policy); canonical provider_runtime client calls provider-runtime over HTTP (embedded transport only with explicit `PROVIDER_RUNTIME_ALLOW_EMBEDDED=true` test/offline opt-in; Compose pins URL).
3. Finalize writes message/conversation state + canonical accounting ledger/hold/projection/outbox; stale generations swept on platform startup/shutdown; reattach/cancel/status read in-process generation registry + persisted rows.
4. No Python public LLM chat gateway remains; legacy `gateway-python-legacy`/`gateway_app` removed.

### Public media edge (platform-workspace `:8000`)
`/v1/images/generations`, `/v1/images/edits`, `/v1/videos/generations` use platform API-key auth (`services/gateway/auth.py::api_key_required`), policy/guardrails/idempotency/accounting reserve/finalize, and provider-runtime canonical media invoke. Rust returns 422 for these media routes by design. This dual public edge split is an explicit documented limitation/roadmap item (policy-drift risk tracked; shared accounting and provider execution).

### Agent runs
- `test_invoke`/`public_invoke` validate auth/scope/idempotency, persist encrypted input, enqueue `queued` row, return 202 immediately.
- Platform durable worker claims queued runs (`FOR UPDATE SKIP LOCKED`), marks running, runs guardrail pre, real tool call seam (tools registry/MCP/approvals), full tool definitions/history, AgentVersion instructions/prompt slots, KB retrieval via `services/kb/rag.py`, memory recall hook, guardrail bindings (`source="agent"`), per-step canonical accounting reserve/finalize, terminal status; stale reclaim/retry, approval expiry/resume, cooperative cancel.
- `DEFAULT_TOOL_CALL=None` gap removed; stored HTTP tool endpoint (`tools.endpoint`) supported; test-invoke approval-gated tools return explicit 422 (approvals occur in agent runs).

### Evals
- Durable eval runs claimed by worker pass; real services-layer executor supports all 9 target types (`model_behavior`, `prompt_version`, `agent_version`, `retrieval_quality`, `retrieval_config`, `embedding_quality`, `ocr_quality`, `guardrail`, `tool_execution`) with documented `input_ref` contract, real engines/fixtures, caller-supplied judge scoring only; unsupported target rejected at creation 422; `model_id`/`finished_at` persisted/exposed; partial terminal honored in frontend.

## 3. Provider execution flow

- Platform owns provider rows/encrypted credentials/metadata/validation state; provider-runtime owns all upstream provider network execution.
- Contract additive fields: `provider_type`, `model_metadata`, `prompt_cache` on `UnifiedProviderRequest`; response adds `embeddings`, `media` (`kind/mime_type/data_b64/filename`), `media_usage`; top-level usage includes cache read/write/reasoning tokens. Sampling (`max_tokens/temperature/top_p/stop`), tools/tool_choice, reasoning, prompt cache and model metadata forwarded unary + streaming.
- Typed `ProviderHTTPError` preserves provider status/code; mapping normalizes 401/403 → invalid credentials, 404 → model not found, 429 → rate limited, 5xx → model unavailable, 402 → non-retryable `PROVIDER_ERROR` with sanitized `"provider payment required"` (no raw body), 400 → provider error; Rust sanitizes public provider/error text.
- Retry/breaker owner is runtime/dispatch (bounded retryable errors only; no retry after stream bytes); Rust makes one logical invoke and keeps breaker fast-fail/record; timeouts family-aware (OpenAI/Anthropic 120s, Gemini/Vertex 180s, Bedrock 300s; explicit request deadline clamps; evaluator timeout wired).
- Credentials: platform mints single-use `vault:s3-cred:*` refs (gateway-only caller); runtime redeems atomically GETDEL (provider-runtime-only caller); runtime resolve returns provider material only for runtime identity. Platform Python callers use canonical client with credential refs; embedded execution core is offline/test-only behind explicit opt-in.
- Specialized non-provider boundaries: `embd` (embeddings; external BYOK embedding rows also route through canonical provider-runtime embeddings via shared embedding executor), `ocr`, Laya/JEV/OpenAI moderation as safety evaluators.

## 4. Accounting flow

- **Authoritative store:** PostgreSQL `usage_ledger` (unique `request_id`, nullable costs for unpriced, source/status/token/cost/attribution/hold links, indexes) + durable `budget_holds` (attribution, fingerprint, actuals, terminal reason, expiry, unique request id).
- **Service:** `services/accounting/` provides transactional/idempotent `reserve`, `finalize`, `refund`, `snapshot`, race-safe expiry, pool/cap checks (key lifetime/daily/monthly/reset window, org/model/user/key pools) using ledger + open holds; DB errors fail closed; advisory/row locks serialize concurrent reservations.
- **Endpoints:** `/internal/v1/accounting/{reserve,finalize,refund,snapshot}`, gateway-only exact internal identity. Legacy `/internal/v1/budget-reserve|settle|refund`, `/spend-snapshot`, `/pool-check`, `/ledger-append` are compatibility shims; `messages` ledger target retired.
- **Semantics:** reserve creates hold and denies over cap without provider call; success settles actual (or estimate if unpriced/estimated); failed/cancelled zero usage refunds; provider-reported usage on failure bills actual; partial/cancelled stream with output bills partial; unknown pricing cost NULL; duplicate reserve/finalize/refund idempotent; conflicting payload rejected; finalize failure never reports success.
- **Projections/events:** finalize writes `usage_ledger` + hold terminal + legacy `api_request_logs`/`request_logs` projections + same-transaction `outbox_events` audit/idempotency rows (`usage.recorded`, `hold.settled/refunded`, `ledger.persisted`); best-effort outbox path rejects money event types; outbox is a durable audit/idempotency table (no stream consumer) with 180-day retention purge in daily retention job.
- **Valkey:** operational only (rate windows, idempotency, credential refs, caches, locks, derived spend display best-effort); no money admission/settlement authority.
- **Reads:** analytics, org/key spend, admin rollup/usage/costs, `usage_daily_aggregates`, request-log API read canonical `usage_ledger`; org key list filters public gateway sources (`public`, `public_media`, `public_chat`) for legacy semantics; NULL labels folded safely.
- **Migrations:** `sec05_kek_status_index → acct_p3_canonical_ledger` (create ledger/holds extensions, batched non-destructive legacy backfill, guarded downgrade, indexes, maintenance-window notes) → `p4a_async_runtime` (async agent input/state, tool endpoint, eval model/finished, KB retry column). Independent db review final verdict: **APPROVE_WITH_NOTES** (operational lock/backfill scale and narrow downgrade-guard edge documented).

## 5. Background execution flow

- **Single platform durable worker** (`services/jobs/worker.py`) started/stopped in platform lifespan, per-pass exception isolation, row claims `FOR UPDATE SKIP LOCKED`, bounded stop: passes `agent-runs`, `eval-runs`, `kb-ingest`, `kb-embedding-migrations`, `memory-embeddings`; KB ingest includes bounded retry/backoff/recovery.
- **APScheduler** platform maintenance with per-job locks (no single shared lock starvation): budget-holds expiry, provider-health, usage-rollup, ops-cleanup, account-deletion, promptlog-cleanup, memory-sweep, retention-purge (incl outbox 180-day purge), approval-expiry, plus model-repository scheduler (startup + 6h); `eval-worker` scheduler job removed because worker owns eval runs.
- **Removed:** in-memory prompt-log queue (synchronous fail-open append now), outbox Valkey stream relay/`tollma:events` (no consumer), eval fake `NO_EXECUTOR`, KB migration missing worker, memory queued-without-worker, legacy stale-sweep ownership (moved to platform).
- **KB/RAG/embeddings:** shared embedding executor local embd + external BYOK via runtime canonical embeddings; per-model dual-write indexing; migration backfill pass; RAG `services/kb/rag.py` wired to agent retrieval; `migration_status` GET read-only; cutover real count gate.
- **Memory:** generalized Qdrant memory payload/filter/upsert; memory embedding worker with retries/stale cleanup; vector recall with PG auth/consent/zero-retention gates first and documented lexical fallback only when no indexed mappings; reembed/rollback routes; agent recall hook refs-only.
- **Prompt logs:** synchronous fail-open capture (bounded/scrubbed) with retention cleanup; observability only, never billing.

## 6. Storage architecture

- PostgreSQL: all relational/accounting/audit/projection state (100+ tables, canonical `usage_ledger`, `budget_holds`, `outbox_events`, `kb_ingest_jobs`, mappings, eval/agent rows).
- Qdrant: KB chunk vectors (`kb_chunks__<model_key>`) and memory facts (`memory_facts__<model_key>`); payloads contain IDs/scope/model only, never content/secrets; dimension/space checks fail closed.
- Local filesystem: bind-backed `STORAGE_DIR` (`backend/storage`) for attachments and KB blobs (`backend:/app` bind); no S3/named volume; persistent host directory; documented ephemerality if image run without mount.
- Named volumes retained untouched: postgres/valkey/qdrant/model caches/frontend caches; no volumes deleted during mission.
- Valkey: operational ephemeral/AOF state; Redis keys namespaces documented; no money truth.

## 7. Security and isolation summary

- Exact compile-time internal service identity allowlists (`gateway`, `provider-runtime`, runtime `gateway`/`platform-workspace`), JWT `sub`/header/body request-ID binding, no env widening; shared-token trust boundary documented (no mTLS).
- Org-root gates on org-owned destructive agent/secret/tool/MCP/KB/memory/eval mutations; same-owner-scope MCP↔tool binding; memory sensitive list/get consent gates, direct/team grants, viewer read-only, agent_id scope validation; org audit events; per-principal 20/60s fail-closed rate limits on new high-risk routes.
- SSRF: JEV and provider image fetch validate DNS/numeric/encoded/NAT64/IPv4-mapped forms, redirects revalidated, no provider auth headers to image hosts; tools/MCP pinned DNS; residual connect-time DNS TOCTOU outside tools/MCP documented.
- Provider credential masking masks all non-base_url fields and redacts URL userinfo/query/fragment secrets; error text/health details sanitized; Rust request-ID validation and key revocation tombstone/invalidation checks.
- Guardrail LLM judge now raises on malformed output (policy `failure_action` handles); deterministic guardrail scans/remote eval remain fail-closed per policy.
- Accepted limitations: dual public edge (Rust LLM vs platform media) policy-drift risk; shared internal token/no mTLS; operational Rust rate limits fail open if Valkey unavailable (canonical money caps still DB-enforced); single-active-replica/process-local streaming locality; no production overlay/TLS/backups/OTel/S3; external live MCP/SMTP/OAuth/paid media unverified; contract JSON fixtures test-pinned drift; migration operational notes.

## 8. Final ownership table

| Responsibility | Authoritative owner |
|---|---|
| Public LLM chat ingress/auth/limits/idempotency/streaming | Rust `gateway` |
| Public media API edge (`/v1/images/*`, `/v1/videos/generations`) | `platform-workspace` (documented split) |
| Platform APIs, orgs, credentials, models, budgets, conversations, KB, agents/tools, evals, guardrails config, admin | `platform-workspace` |
| Upstream provider execution/adapters/probe/retries/errors/usage | `provider-runtime` |
| Financial ledger/holds/pools/snapshots/usage reads | `platform-workspace` PostgreSQL canonical accounting |
| Durable background jobs | `platform-workspace` worker passes + APScheduler maintenance |
| Embedding inference hub / OCR / guardrail model | `embd`/`tei` (behind embd) / `ocr` / `laya` |
| Operational cache/queues-refs/rate windows | `valkey` |
| Vectors | `qdrant` |
| UI | `frontend` |
| Static marketing site | `landing` (outside Compose) |
