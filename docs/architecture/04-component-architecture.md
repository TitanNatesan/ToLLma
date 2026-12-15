# 04 — Component Architecture

This document maps the code-level components of ToLLma and their responsibilities. Detailed low-level designs for each domain are under `docs/design/`.

## Backend: layered Python architecture

```text
backend/apps/*_app/main.py        ASGI entrypoints: platform_app, gateway_app, runtime_app
        │
backend/src/tollms/api/<feature>/
  router.py                       FastAPI endpoints, dependencies, response models
  service.py                      feature/application logic (CRUD, orchestration, validation)
  schemas.py                      Pydantic request/response DTOs
        │
backend/src/tollms/services/<engine>/   reusable engines (no imports from api/ or tollms.main)
        │
backend/src/tollms/models/*.py          SQLAlchemy ORM entities (100 tables)
backend/src/tollms/db/session.py        engine + request-scoped SessionLocal
backend/src/tollms/core/*               config, password/JWT, sessions, dependencies, exceptions,
                                        crypto (KEK), egress (SSRF), rate-limit
```

**Dependency rule:** `api/*` → `services/*` → `models/*` + `db/*`; `core/*` is importable from every layer; engines never import `api/*` or app mains; the removed `tollms.modules` package must not reappear. Routers never touch the database directly; services own transactions and commits (`get_db()` yields a session without committing).

### App entrypoints

| App module | Compose service | Mounted routers | Lifespan responsibilities |
|---|---|---|---|
| `backend/apps/platform_app/main.py` | `platform-workspace` | All platform and workspace routers + all `/internal/v1/*` platform/workspace seams + legacy gateway-owned temp mounts (`public_gateway`, `gateway`, `attachments` for bootability) | Configure core ports, connect Valkey, clear non-durable generation cache (no stale-generation sweep), start schedulers, start outbox relay + KB ingest pipelines, register KB purge backends, start prompt-log queue |
| `backend/apps/gateway_app/main.py` | `gateway-python-legacy` | `health`, `public_gateway` (`/v1`), `gateway` (`/api/v1/gateway`, `/api/v1/chat`), `attachments` (`/api/v1/chat/attachments`) | Connect Valkey, sweep stale `QUEUED/RUNNING` generations to `FAILED`, clear active-state cache, start prompt-log queue; shutdown stops drivers, persists partial output as `FAILED`, sweeps. No schedulers. |
| `backend/apps/runtime_app/main.py` | `provider-runtime` | `/health/live`, `/health/ready`, `/internal/v1/invoke`, `/internal/v1/probe` | Connect Valkey (probe cache only), inject `CredentialProvider` (`CredentialProviderRouter` by default), adapter factory, probe function. No DB engine, no workers. |

All three call fail-closed boot gates (`ensure_prod_secrets`, `ensure_internal_service_token`, `ensure_prod_debug_off`) and install shared middleware (`register_handlers`, `add_csrf_protection`, `add_security_headers`, `add_access_log`). Gateway has a distinct `Permissions-Policy`/HSTS spelling and skips admin-read event emission.

### API feature packages (42)

`admin`, `agent_runs`, `agents`, `analytics`, `analytics_api`, `attachments`, `auth`, `benchmarks`, `budgets`, `catalog`, `conversations`, `embedding_models`, `embedding_service`, `evals`, `exports`, `gateway`, `governance`, `guardrails`, `health`, `incidents`, `kb`, `keys`, `legal`, `memory`, `messages`, `models`, `notifications`, `orgs` (subpackages `overview`, `members`, `teams`, `permissions`, `providers`, `keys`, `budgets`, `requests`, `invitations`, `analytics`, `audit`), `privacy`, `prompt_logging`, `prompts`, `providers`, `public_gateway`, `repository`, `request_logs`, `scores`, `search`, `security`, `settings`, `shares`, `tools`, `traces`.

Internal seam routers live beside their owner: `api/keys/internal.py`, `api/budgets/internal.py`, `api/providers/internal.py`, `api/repository/internal.py`, `api/request_logs/internal.py`, `api/evals/internal.py`, `api/conversations/internal.py`.

### Service engines

| Engine | Modules | Responsibility |
|---|---|---|
| `services/adapters/` | `base.py`, `openai.py`, `anthropic.py`, `gemini.py`, `bedrock.py`, `caching.py`, `dispatch.py`, `factory.py`, `translators.py`, `unified.py` | Provider-family wire adapters, endpoint dispatch, request/response translators, unified request shape, prompt-cache support metadata |
| `services/gateway/` | `costing.py`, `limits.py`, `key_policy.py`, `auth.py`, `model_resolution.py`, `api_logs.py`, `attachments.py` | Pricing math, per-key limits/reservations, key policy gate, model resolution, public API ledger rows, attachment engine |
| `services/api_keys/` | `keys.py` | API key generation/hash, auth parsing, compiled `KeyContext`, tombstone/invalidation |
| `services/auth/` | `sessions.py` | Session record helpers (core/sessions owns Valkey lifecycle) |
| `services/orgs/` | `guards.py`, `audit.py`, `lookup.py`, `membership.py`, `teams.py` | Organization permission checks, audit helpers, membership/team resolution |
| `services/budgets/` | `holds.py`, `pools.py` | Durable holds lifecycle, budget pool caps/spend math |
| `services/reliability/` | `breaker.py`, `idempotency.py`, `reconcile.py` | Circuit breaker/half-open, bounded retries, provider timeouts, idempotency claims, reconciliation |
| `services/routing/` | `selector.py` | Deterministic allow-list → capability → strategy → override model selector |
| `services/generation/` | `__init__.py`, `driver.py`, `finalize.py`, `runs.py` | In-process generation manager, streaming drivers, terminal persistence, stale sweep |
| `services/kb/` | `ingestion.py`, `chunking.py`, `indexing.py`, `retrieval.py`, `qdrant_store.py`, `rag.py`, `sweeper.py`, `raster.py`, `eval.py` | KB validation/extraction/chunking/embedding/indexing, retrieval protocol, Qdrant transport, purge sweeper, PDF rasterization |
| `services/embeddings/`, `embedding_mappings/` | client + mapping | Internal embd HTTP client and per-model collection naming |
| `services/ocr/` | `client.py`, `routing.py` | OCR service client and native-vs-OCR routing |
| `services/guardrails/` | `deterministic.py`, `evaluation.py`, `resolution.py`, `enforcement.py`, `laya.py`, `llm.py`, `openai_moderation.py`, `jev.py`, `notify.py` | Deterministic scans, evaluator orchestration, policy resolution, pre/post enforcement, remote evaluators, notifications |
| `services/agents/` | `executor.py`, `attribution.py`, `membership.py`, `retrieval.py` | Bounded agent loop, persisted run/step state, approvals, retrieval pins, ownership attribution |
| `services/tools/` | `registry.py`, `mcp.py`, `approvals.py`, `security.py` | Tool registry and invocation, MCP discovery/calls, approval decisions, egress guard/DNS pinning/guardrails |
| `services/prompts/` | `execution.py` | Template rendering/execution helpers |
| `services/model_repository/` | `sources.py`, `sync.py`, `canonical.py`, `mapping.py`, `lookup.py`, `reading.py`, `scheduler.py` | Models.dev fetch/merge/store, lookup/suggest, source schema handling, periodic sync |
| `services/evals/` | `runner.py`, `worker.py`, `store.py`, `metrics.py`, `analysis.py`, `fixtures.py`, `embedding_eval.py`, `ocr_eval.py` | Eval datasets/runs/results, metrics and comparisons |
| `services/jobs/` | `scheduler.py` | APScheduler operations jobs |
| `services/outbox/` | `append.py`, `relay.py` | Same-transaction outbox append and PostgreSQL→Valkey Stream relay |
| `services/prompt_logging/` | `resolution.py`, `capture.py`, `queue.py`, `retention.py` | Capture policy precedence, encrypted row capture, bounded queue, body-expiry retention |
| `services/observability/`, `services/tracing/` | `events.py`, `spans.py`, `recorder.py`, `inspector.py` | Structured JSON events, Valkey counters, ref-only span recorder |
| `services/admin/` | `dashboard.py`, `usage.py`, `costs.py`, `tokens.py`, `cache.py`, `media.py`, `errors.py`, `models.py`, `providers.py`, `users.py`, `health.py`, `live_health.py`, `rollup.py`, `activity.py`, `api_keys.py`, `rollback.py` | Aggregate-only platform admin analytics and health, daily rollup |
| `services/analytics/`, `services/exporters.py`, `services/search.py`, `services/memory_expiry.py`, `services/provider_health.py`, `services/request_logs.py`, `services/secrets/`, `services/email/`, `services/cache/`, `services/ledger/` | — | User/key analytics, CSV/XLSX/JSON exports, full-text search, memory expiry, provider health sweep, internal request-log ledger, secrets resolution, email routing, Valkey cache/locks, ledger seams |

### Core infrastructure (`backend/src/tollms/core/`)

- `config.py` — pydantic-settings surface with required secrets (`SECRET_KEY`, `JWT_SECRET`, `POSTGRES_*`), optional integrations, boot gates (`ensure_prod_secrets`, `ensure_internal_service_token`, `ensure_prod_debug_off`), CORS origin normalizer, JWT and session settings.
- `passwords.py` / `sessions.py` / `dependencies.py` — argon2 passwords, JWT cookies/tokens, Valkey session store (`session:{sid}` + per-user set), auth dependencies (`get_current_user`, `require_verified_user`, `require_active_user`, `platform_admin_required`, `require_fresh_confirmation`).
- `crypto.py` — Fernet encryption with versioned KEK envelopes (`kid`/`ct`), `CREDENTIAL_KEKS` registry, current/previous KEK, re-encrypt detection, masking.
- `egress.py` — `assert_safe_url` / `safe_join` SSRF validation with DNS resolution checks and pinned redirect validation.
- `exceptions.py` — `ErrorCode`, `ApplicationException`, retryability classification, canonical error handler registration (envelope: `{"success": false, "error": {"code", "message", "retryable", "timestamp"}}`).
- `internal_auth.py` (under `api/`) and `apps/runtime_app/auth.py` — shared `INTERNAL_SERVICE_TOKEN` gate, `X-Request-ID` requirement, service identity validation.

## Rust gateway components (`rust/gateway`)

| Module | Responsibility |
|---|---|
| `main.rs` | Boot validation (`ENVIRONMENT`, `SERVICE_JWT_SECRET`, prod secret gates), startup readiness probe (Valkey + invoke/broker/catalog), Axum bind, two-phase graceful shutdown with 25s drain budget |
| `config.rs` | Env settings, CORS origin normalization, deadline clamping, spend snapshot URL validation, service token format validation |
| `routes.rs` | Axum router, middleware, request pipeline handlers, key auth (`Authorization` / `x-api-key`), IP policy, health endpoints (`/health`, `/health/live`, `/health/ready`, `/health/cache`), model list/identity, chat/responses/messages ingress |
| `translate.rs` | OpenAI Chat, Responses, Anthropic Messages → internal request; 422 validation parity |
| `limits.rs` | Reservation protocol: fixed-window rate limits, micro-USD spend counters, per-request reservation keys, overbudget flag |
| `costing.rs` | Pure per-1M pricing math (`rust_decimal`), unreasoned/cached token treatment, pricing pin/priced parity |
| `idempotency.rs` | `Idempotency-Key` shape validation, fingerprint binding, Valkey claim/replay/conflict |
| `store.rs` | `Cache` trait; `MemoryCache` (tests) and `ValkeyCache` (production) with fail-open semantics |
| `live.rs` | `HttpPorts`: platform-workspace broker/catalog/spend/ledger/guardrail-eval HTTP clients, key-context cache (sha256 bearer key, 10k cap, 30s TTL), `SpendSource` (`BrokerSnapshot`, `ValkeyFallback`, `Misconfigured`), service JWT/shared token headers |
| `upstream.rs` | `POST /internal/v1/invoke` client (`ReqwestUpstream`), `CredentialRef` handling, SSE stream parsing |
| `guardrails.rs` | Deterministic scans/compiled regexes, policy resolution interface, remote evaluator trait |
| `breaker.rs` | Per-provider circuit breaker + retry policy; no retry after stream bytes |
| `sse.rs` | Byte-compatible SSE framing for OpenAI, Anthropic, Responses formats |
| `service_auth.rs` | HS256 short-lived service identity JWT mint/verify |
| `error.rs` | `ErrorCode` taxonomy and wire envelope parity |
| `request_context.rs` | `X-Request-ID` / `X-Deadline-Ms` middleware and downstream header propagation |
| `providers.rs` | Provider port traits (`KeyContextProvider`, `SpendProvider`, `ModelCatalog`, `CredentialBroker`, `LedgerSink`, `PoolChecker`, `PromptLogSink`) |

## Frontend components

Top-level product components (`frontend/src/components/`): `Shell.tsx`, `Sidebar/` (workspace/org switcher, navigation, org 404 fallback), `auth/` (`AuthCard`), `ui/` (glass primitive library, dialogs, toasts `GlassToaster` z-40 stacking), `ai-elements/` (chat primitives), `charts/`, `logging/`, `theme/` (theme studio/accent picker), `trust/` (security/legal UI), `GuardrailPicker.tsx`, `HealthStatusCard.tsx`.

State and data access: `frontend/src/store/` (zustand stores: `auth`, `chat`, `org`, `settings`, `glass`), `frontend/src/lib/query.tsx` (TanStack Query provider), `frontend/src/services/*` (typed API clients per domain; `api.ts` central fetch/auth refresh/error handling), `frontend/src/hooks/*` (query/mutation hooks per domain plus streaming/online/workspace search hooks), `frontend/src/lib/*` (formatting, errors, password rules, shortcuts, pending conversation, glass utilities).

Full details: [`09-frontend-architecture.md`](09-frontend-architecture.md).

## Cross-cutting contracts

- **Error envelope** — all Python apps and the Rust edge share `success/error.code/message/retryable/timestamp`; 422 validation, 429/503 `Retry-After` where applicable. See [`../design/api/error-and-streaming-contracts.md`](../design/api/error-and-streaming-contracts.md).
- **Internal headers** — `X-Request-ID`, `X-Deadline-Ms`, `X-Service-Name`/`X-Service-Version`, `Authorization: Bearer <INTERNAL_SERVICE_TOKEN>` (or short-lived service JWT from Rust). All internal calls carry them.
- **Observability** — `services/observability/events.py::emit` writes JSON lines with secret-field scrubbing; `incr_counter` writes Valkey counters; traces/spans store refs only.
- **DB conventions** — UUID PKs, `created_at`/`updated_at`, soft-delete columns on business tables, explicit FKs/relationships/indexes, single Alembic head.
