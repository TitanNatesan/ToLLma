# 04 — Component Architecture

This document maps the code-level components of ToLLma and their responsibilities. Detailed low-level designs for each domain are under `docs/design/`.

## Backend: layered Python architecture

```text
backend/apps/*_app/main.py        ASGI entrypoints: platform_app, runtime_app
        │
backend/src/tollms/api/<feature>/
  router.py                       FastAPI endpoints, dependencies, response models
  service.py / submodules         feature/application logic (CRUD, orchestration, validation)
  schemas.py                      Pydantic request/response DTOs
        │
backend/src/tollms/services/<engine>/   reusable engines (no imports from api/ or app mains)
        │
backend/src/tollms/models/*.py          SQLAlchemy ORM entities (101 tables)
backend/src/tollms/db/session.py        engine + request-scoped SessionLocal
backend/src/tollms/core/*               config, password/JWT, sessions, dependencies, exceptions,
                                        crypto (KEK), egress (SSRF), rate-limit, sanitization
```

**Dependency rule:** `api/*` → `services/*` → `models/*` + `db/*`; `core/*` is importable from every layer; engines never import `api/*` or app mains; the removed `tollms.modules` package must not reappear. Routers never touch the database directly; services own transactions and commits (`get_db()` yields a session without committing).

### App entrypoints

| App module | Compose service | Mounted routers | Lifespan responsibilities |
|---|---|---|---|
| `backend/apps/platform_app/main.py` | `platform-workspace` | All 43 API feature packages (platform + workspace + in-app chat/attachments + **authoritative public media API edge**; health mounts `/health`, `/health/live` alias, `/health/ready`, `/health/cache`) + internal seam routers (`accounting`, `keys`, legacy `budgets`, `repository`, `request_logs`, `evals`) — 51 `include_router` calls | Configure core ports, connect Valkey, sweep stale `QUEUED/RUNNING` generations to `FAILED` (single owner), clear non-durable generation cache, register KB purge backends, start model-repository + operations schedulers, start single durable worker; shutdown stops worker, drains generations ≤10 s, sweeps stale rows, stops schedulers. |
| `backend/apps/runtime_app/main.py` | `provider-runtime` | `/health/live`, `/health/ready`, `/internal/v1/invoke`, `/internal/v1/probe` | Connect Valkey (probe cache only), inject `CredentialProvider` (`CredentialProviderRouter` by default), canonical adapter factory/execution wiring, probe function. No DB engine, no workers, no sidecar clients. |

Both apps call fail-closed boot gates (`ensure_prod_secrets`, `ensure_internal_service_token`, `ensure_prod_debug_off`). Platform installs shared middleware (`register_handlers`, `add_csrf_protection`, `add_security_headers`, `add_access_log`). The deleted `gateway_app` is not replaced by a Python public LLM chat edge; the Rust `gateway` is the authoritative public LLM chat ingress, while `platform-workspace` hosts the authoritative public media API edge (`api/public_gateway`) and platform/app APIs. Dual-edge policy-drift risk is tracked in `TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md` §14.1.

### API feature packages (43)

`accounting`, `admin`, `agent_runs`, `agents`, `analytics`, `analytics_api`, `attachments`, `auth`, `benchmarks`, `budgets`, `catalog`, `conversations`, `embedding_models`, `embedding_service`, `evals`, `exports`, `gateway`, `governance`, `guardrails`, `health`, `incidents`, `kb`, `keys`, `legal`, `memory`, `messages`, `models`, `notifications`, `orgs` (subpackages `overview`, `members`, `teams`, `permissions`, `providers`, `keys`, `budgets`, `requests`, `invitations`, `analytics`, `audit`), `privacy`, `prompt_logging`, `prompts`, `providers`, `public_gateway`, `repository`, `request_logs`, `scores`, `search`, `security`, `settings`, `shares`, `tools`, `traces`.

Internal seam routers live beside their owner: `api/accounting/router.py`, `api/keys/internal.py`, `api/budgets/internal.py` (legacy compatibility shims), `api/repository/internal.py`, `api/request_logs/internal.py` (legacy ledger-append + prompt-log-append), `api/evals/internal.py`. `api/providers/internal.py` (`provider-entry`) was removed; `api/conversations/internal.py` has no mounted summarize route; GET key-context/model-entry, GET pricing-snapshot, and `messages` ledger target were removed.

### Service engines

| Engine | Modules | Responsibility |
|---|---|---|
| `services/accounting/` | `service.py`, `money.py`, `projections.py`, `types.py` | Canonical PostgreSQL accounting: reserve (caps/pools against `usage_ledger` + open holds, durable hold insert), transactional/idempotent finalize (ledger + hold terminal + same-tx outbox + legacy projections), refund, snapshot, expire; USD↔micro-USD ceiling math |
| `services/adapters/` | `base.py`, `openai.py`, `anthropic.py`, `gemini.py`, `bedrock.py`, `execution.py`, `dispatch.py`, `factory.py`, `translators.py`, `unified.py`, `caching.py` | Provider-family wire adapters, 10-endpoint dispatch/execution (sampling/tools forwarding, typed usage/media fields, typed `ProviderHTTPError` classification), canonical shared execution core used by provider-runtime and offline Python clients |
| `services/clients/` | `transport.py`, `provider_runtime.py`, `platform.py`, `workspace.py` | Internal HTTP client/headers/pooling (outbound `X-Request-ID` normalized to `[A-Za-z0-9._:-]{1,128}` with fresh UUID on invalid); canonical `provider_runtime` client (`invoke_envelope`, chat/stream/call_endpoint/probe, mint ref; HTTP when `PROVIDER_RUNTIME_BASE_URL` set; embedded canonical core only with explicit `PROVIDER_RUNTIME_ALLOW_EMBEDDED=true` tests/offline opt-in; missing both raises `ConfigurationError`) |
| `services/gateway/` | `costing.py`, `limits.py`, `key_policy.py`, `auth.py`, `model_resolution.py`, `api_logs.py`, `attachments.py` | Pricing math, operational per-key rate limits, key policy gate, model resolution, legacy API log projection, attachment engine |
| `services/api_keys/` | `keys.py` | API key generation/hash, auth parsing, compiled `KeyContext`, tombstone/invalidation |
| `services/auth/` | `sessions.py` | Session record helpers (core/sessions owns Valkey lifecycle) |
| `services/orgs/` | `guards.py`, `audit.py`, `lookup.py`, `membership.py`, `teams.py` | Permission checks, org-root guards, org audit helpers, membership/team resolution |
| `services/budgets/` | `holds.py`, `pools.py` | Budget pool caps/spend math; in-process hold helpers used by compatibility paths/tests (canonical accounting owns production reserve/finalize) |
| `services/reliability/` | `breaker.py`, `idempotency.py`, `reconcile.py` | Circuit breaker/half-open, bounded retries, provider timeouts, idempotency claims |
| `services/routing/` | `selector.py` | Deterministic allow-list → capability → strategy → override model selector |
| `services/generation/` | `__init__.py`, `driver.py`, `finalize.py`, `runs.py` | In-process generation manager, streaming driver via canonical provider_runtime client, terminal persistence/accounting, stale sweep |
| `services/jobs/` | `worker.py`, `scheduler.py` | Single durable row-claimed worker passes (agent-runs, eval-runs, kb-ingest, kb-embedding-migrations, memory-embeddings) and 9 per-job-locked APScheduler clock jobs (incl approval-expiry) |
| `services/embeddings/` | `client.py`, `executor.py`, `worker.py`, `errors.py` | Local embd client, external BYOK embeddings via runtime canonical embeddings endpoint, memory-embedding durable worker |
| `services/embedding_mappings/` | mapping helpers | Per-model collection naming (`<kind>__<model_key>`) and mapping tables |
| `services/kb/` | `ingestion.py`, `chunking.py`, `indexing.py`, `retrieval.py`, `runtime.py`, `rag.py`, `qdrant_store.py`, `ingest_worker.py`, `migration_worker.py`, `sweeper.py`, `raster.py`, `storage.py`, `eval.py` | KB validation/extraction/chunking/per-model dual-write indexing, PG-first retrieval, Qdrant REST transport, purge sweeper, PDF rasterization, background ingest + embedding-migration backfill, agent RAG assembly |
| `services/ocr/` | `client.py`, `routing.py` | OCR service client and native-vs-OCR routing |
| `services/guardrails/` | `deterministic.py`, `evaluation.py`, `resolution.py`, `enforcement.py`, `laya.py`, `llm.py`, `openai_moderation.py`, `jev.py`, `notify.py` | Deterministic scans, evaluator orchestration, policy resolution, pre/post enforcement, remote evaluators, timeout precedence, notifications |
| `services/agents/` | `worker.py`, `runtime.py`, `executor.py`, `attribution.py`, `membership.py`, `retrieval.py` | Durable agent run claim/execution, default model/tool/memory builders, bounded executor, approvals, retrieval pins, ownership attribution |
| `services/tools/` | `registry.py`, `mcp.py`, `approvals.py`, `security.py` | Tool registry and invocation, stored HTTP endpoint, MCP discovery/calls, approval decisions/expiry, egress guard/DNS pinning/guardrails |
| `services/prompts/` | `execution.py` | Template rendering/execution helpers |
| `services/model_repository/` | `sources.py`, `sync.py`, `canonical.py`, `mapping.py`, `lookup.py`, `reading.py`, `scheduler.py` | Models.dev fetch/merge/store, lookup/suggest, source schema handling, periodic sync |
| `services/evals/` | `executor.py`, `runner.py`, `worker.py`, `store.py`, `metrics.py`, `analysis.py`, `fixtures.py`, `embedding_eval.py`, `ocr_eval.py` | Eval datasets/runs/results, real executor for all 9 targets with `input_ref` contract, metrics/comparisons, queued worker |
| `services/outbox/` | `append.py` | Same-transaction durable `outbox_events` append (`append_event`), durable audit/idempotency record; daily hard-purge older than `OUTBOX_RETENTION_DAYS=180` via `purge_old_events`; no consumer/relay; `append_best_effort` refuses money events (`ValueError`) |
| `services/prompt_logging/` | `resolution.py`, `capture.py`, `retention.py` | Capture policy precedence, synchronous fail-open encrypted row capture, body-expiry retention (no in-memory queue) |
| `services/observability/`, `services/tracing/` | `events.py`, `spans.py`, `recorder.py`, `inspector.py` | Structured JSON events, Valkey counters, ref-only span recorder |
| `services/admin/` | `dashboard.py`, `usage.py`, `costs.py`, `tokens.py`, `cache.py`, `media.py`, `errors.py`, `models.py`, `providers.py`, `users.py`, `health.py`, `live_health.py`, `rollup.py`, `activity.py`, `api_keys.py`, `rollback.py` | Aggregate-only admin analytics (usage_ledger-backed) and health, daily rollup |
| `services/memory_runtime.py` | — | Memory scope model resolution, Qdrant vector recall with lexical fallback for unindexed facts |
| `services/analytics/`, `services/exporters.py`, `services/search.py`, `services/memory_expiry.py`, `services/provider_health.py`, `services/request_logs.py`, `services/secrets/`, `services/email/`, `services/cache/`, `services/ledger/` | — | User/key analytics, exports, full-text search, memory expiry, provider health sweep, legacy request-log compatibility, secrets resolution, email routing, Valkey cache/locks, legacy ledger/credential seam helpers |

### Core infrastructure (`backend/src/tollms/core/`)

- `config.py` — pydantic-settings surface with required secrets (`SECRET_KEY`, `JWT_SECRET`, `POSTGRES_*`), optional integrations, boot gates (`ensure_prod_secrets`, `ensure_internal_service_token`, `ensure_prod_debug_off`), CORS origin normalizer, JWT and session settings, internal-only `embedding_provider`/`ocr_provider` validation.
- `passwords.py` / `sessions.py` / `dependencies.py` — argon2 passwords, JWT cookies/tokens, Valkey session store, auth dependencies (`get_current_user`, `require_verified_user`, `require_active_user`, `platform_admin_required`, `require_fresh_confirmation`).
- `crypto.py` — Fernet encryption with versioned KEK envelopes (`kid`/`ct`), `CREDENTIAL_KEKS` registry, current/previous KEK, re-encrypt detection, masking.
- `egress.py` — `assert_safe_url` / `safe_join` SSRF validation with DNS resolution checks and redirect validation; NAT64 well-known prefix `64:ff9b::/96` and IPv4-mapped IPv6 are unwrapped and validated by embedded IPv4 (public allowed; private/loopback/link-local/CGNAT/metadata rejected).
- `exceptions.py` — `ErrorCode`, `ApplicationException`, typed `ProviderError`/`ProviderHTTPError` with 401/403/404/429/5xx mapping and 402→`PROVIDER_ERROR` non-retryable fixed message `provider payment required` (raw body dropped), canonical error handler envelope.
- `rate_limit.py` — Valkey fixed-window limits (auth fail-closed; per-principal 20/60s mutating/high-risk limits fail-closed 503 via `api/rate_limits.py`).
- `internal_auth.py` (under `api/`) and `apps/runtime_app/auth.py` — service JWT/shared token gate, compile-time exact allowlists (env allowlist vars never widen/replace), JWT `sub`/header/body/request-id binding, `X-Request-ID` parity `[A-Za-z0-9._:-]{1,128}` (invalid/missing required → 422; otherwise fresh UUID).

## Rust gateway components (`rust/gateway`)

| Module | Responsibility |
|---|---|
| `main.rs` | Boot validation (`ENVIRONMENT`, `SERVICE_JWT_SECRET`, prod secret gates), startup readiness probe (Valkey + invoke provider-runtime + broker/catalog platform), Axum bind, graceful shutdown with 25s drain budget |
| `config.rs` | Env settings, CORS origin normalization, deadline clamping, legacy spend snapshot URL validation, service token format validation |
| `routes.rs` | Axum router for the authoritative public LLM chat edge, middleware, request pipeline handlers, key auth (`Authorization` / `x-api-key`), IP policy, health endpoints, model list/identity, chat/responses/messages ingress, canonical accounting reserve/finalize/refund/snapshot orchestration, prompt-log append, guardrail pre/post; media routes 422 stubs |
| `translate.rs` | OpenAI Chat, Responses, Anthropic Messages → internal request; 422 validation parity |
| `limits.rs` | Operational rate-limit windows in Valkey (`tollma:apilim:*`), retry-after computation; no money authority |
| `costing.rs` | Pure per-1M pricing math (`rust_decimal`), cache/reasoning token treatment, pricing pin/priced parity |
| `idempotency.rs` | `Idempotency-Key` shape validation, fingerprint binding, Valkey claim/replay/conflict |
| `store.rs` | `Cache` trait; `MemoryCache` (tests) and `ValkeyCache` (production) with fail-open semantics |
| `live.rs` | `HttpPorts`: canonical accounting reserve/finalize/refund/snapshot clients, platform seams (key-context/model-entry/model-list/credential-mint/guardrail-eval/prompt-log-append), key-context local cache (10k cap, 30s TTL) with per-hit Valkey tombstone/invalidation checks (`tollma:keytomb:*`/`tollma:apikey:*`; fails closed if unavailable), service JWT/shared token headers, upstream invoke clients |
| `upstream.rs` | `POST /internal/v1/invoke` client JSON/SSE, `CredentialRef` handling, deadline clamp, single logical invoke (no client retries; runtime owns provider retries/breaker) |
| `guardrails.rs` | Deterministic scans/compiled regexes, policy resolution interface, remote evaluator trait |
| `breaker.rs` | Per-provider circuit breaker fast-fail/record + provider family timeout table (120/120/180/300 s) |
| `sse.rs` | Byte-compatible SSE framing for OpenAI, Anthropic, Responses formats; Rust OpenAI Chat always emits terminal finish chunk with non-null `finish_reason` (provider reason preserved; text-only fallback `stop`, tools `tool_calls`, `tool_use`→`tool_calls`) before usage chunk + `[DONE]`; `sse_formats` vectors updated |
| `service_auth.rs` | HS256 short-lived service identity JWT mint/verify; cached ≤30 s keyed by service identity (`sub`) so one source never presents another identity's JWT |
| `error.rs` | `ErrorCode` taxonomy, wire envelope parity, sanitized provider/error/health messages, `provider_status`/`provider_code` additive fields |
| `request_context.rs` | `X-Request-ID` / `X-Deadline-Ms` normalization and downstream header propagation |
| `providers.rs` | Provider port traits (`KeyContextProvider`, `ModelCatalog`, `CredentialBroker`, `PromptLogSink`, `Accounting`) and wire types incl accounting requests/results |

## Frontend components

Top-level product components (`frontend/src/components/`): `Shell.tsx`, `Sidebar/` (workspace/org switcher, navigation, org 404 fallback), `auth/` (`AuthCard`), `ui/` (glass primitive library, dialogs, toasts `GlassToaster` z-40 stacking), `ai-elements/` (chat primitives), `charts/`, `logging/`, `theme/` (theme studio/accent picker), `trust/` (security/legal UI), `GuardrailPicker.tsx`, `HealthStatusCard.tsx`.

State and data access: `frontend/src/store/` (zustand stores: `auth`, `chat`, `org`, `settings`, `glass`), `frontend/src/lib/query.tsx` (TanStack Query provider), `frontend/src/services/*` (typed API clients per domain; `api.ts` central fetch/auth refresh/error handling with `apiBase()` only targeting platform `:8000`), `frontend/src/hooks/*` (query/mutation hooks per domain plus streaming/online/workspace search hooks), `frontend/src/lib/*` (formatting, errors, password rules, shortcuts, pending conversation, glass utilities).

Full details: [`09-frontend-architecture.md`](09-frontend-architecture.md).

## Cross-cutting contracts

- **Error envelope** — all Python apps and the Rust edge share `success/error.code/message/retryable/timestamp`; 422 validation, 429/503 `Retry-After` where applicable; provider raw status/code preserved additively only. See [`../design/api/error-and-streaming-contracts.md`](../design/api/error-and-streaming-contracts.md).
- **Internal headers** — `X-Request-ID`, `X-Deadline-Ms` (when known), split `X-Service-Name`/`X-Service-Version`, `Authorization: Bearer <INTERNAL_SERVICE_TOKEN>` or short-lived service JWT; route-specific requirements (not every seam requires `X-Request-ID`; accounting/runtime/ledger validate request-id binding where required). Service identity allowlists are exact names.
- **Canonical accounting** — `services/accounting/service.py` is single financial authority; Python chat/media/agents use it in-process; Rust uses `/internal/v1/accounting/*`; Valkey holds operational counters only.
- **Observability** — `services/observability/events.py::emit` writes JSON lines with secret-field scrubbing; `incr_counter` writes Valkey counters; traces/spans store refs only.
- **DB conventions** — UUID PKs, `created_at`/`updated_at`, soft-delete columns on business tables, explicit FKs/relationships/indexes, single Alembic head `p4a_async_runtime` (101 tables).
