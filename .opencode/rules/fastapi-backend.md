# FastAPI Backend Rules (`backend/src/tollms`)

Three layers. Dependencies flow one way:

```text
api/*/router.py
    ↓
api/*/service.py          (feature/application service: CRUD, orchestration, validation)
    ↓
services/*                (reusable backend engines: adapters, sync, lookup, costing)
    ↓
models/* + db/*           (ORM entities, session, Base)
```

`core/` (config, passwords, sessions, dependencies, exceptions) is importable from any layer.

---

## `api/` — feature packages

One package per API feature — 42 feature packages at HEAD
(`conversations`, `providers`, `models`, `repository`, `gateway`,
`health`, `auth`, `orgs`, `keys`, …). Each feature package holds
`router.py` + `service.py` + `schemas.py`, with documented exemptions:
`admin` ships router+schemas with no service, `notifications` ships
router+service, `orgs` splits into domain subpackages under a thin parent
router, `health` is router-only. A `service.py` inside `api/` is a
feature/application service — it owns that feature's CRUD, orchestration,
and validation, and composes engines from `services/`.

Large domains split into subpackages: `api/orgs/{overview,members,teams,
permissions,providers,keys,budgets,requests,invitations,analytics,audit}/`
(each with `router.py` + `service.py` + `schemas.py` only where justified —
no empty placeholders), `api/orgs/common/` (`guards.py`, `audit.py`,
`audit_registry.py` — genuinely shared guards/audit used by 3+ domains),
`api/keys/analytics.py`, `core/{passwords,sessions,dependencies}.py`.
`core/security.py` and `core/deps.py` are thin compat facades that
re-export moved names for existing importers (`deps.py` is deprecated and
re-exports only `get_db`); new code imports from the owning submodule
directly. The old `api/orgs/service.py` facade is deleted (L3) — import
from `api.orgs.common.guards` / `api.orgs.common.audit` instead.

Rules:

- `router.py`: FastAPI endpoints only. No business logic, no direct
  `services.*` engine imports, never touches the database.
  Top-level routers compose domain routers (`router.include_router(...)`)
  and keep the package prefix/tags; `main.py` stays one bare
  `include_router` line per package. Root `""` paths stay on the parent
  router (nested empty-path includes raise at startup).
- `service.py`: business logic + database access. May import other
  `api.*` feature services and anything under `services/`.
  Must not contain route definitions or low-level adapter implementations.
  Keep lazy (function-level) imports wherever a top-level import would
  cycle — orgs↔providers/models laziness is load-bearing on both sides.
- `schemas.py`: request/response models + DTOs. May import enums from
  `models/` (e.g. `ProviderType`), never ORM classes. Domain schemas import
  directly from `auth`/`keys`/`providers.schemas` — never sibling domain
  submodules.
- No ORM model class may be defined inside `api/`.
- No new top-level feature package without a router + service + schemas trio
  (no `utils.py` until two callers need it).
- No `common/` dumping ground: shared code lives in `common/` only with
  3+ real domain callers; single-domain helpers colocate with their domain.
- No wildcard imports; no router imports from services (one-way: routers →
  services → engines); `common/` and engines never import routers or
  `tollms.main`.
- Moves are verbatim first, behavior second: preserve paths, methods,
  status codes, error bodies (404-oracle), per-endpoint Depends, and
  response models. Verify with OpenAPI diff (paths/methods/params equal)
  plus focused tests before deleting originals.

## `services/` — reusable backend engines

ONLY engine/infrastructure code consumable by multiple APIs, keyed by
**engine**, never by feature. `services/providers/`,
`services/models/`, `services/conversations/` are forbidden — that logic
belongs in `api/*/service.py`.

Engine directories as of HEAD: `admin`, `agents`, `analytics`, `api_keys`,
`budgets`, `cache` (client, manager, keys, constants, decorators, locks,
serializers, metrics), `clients` (`base` + staged `s2`/`s3`/`s4` internal
clients), `email`, `embedding_mappings`, `embeddings`, `evals`, `gateway`
(adapters, factory, costing), `guardrails`, `jobs` (scheduler), `kb`,
`model_repository` (sync, lookup, mapping, sources, canonical, scheduler),
`observability`, `ocr`, `outbox` (append, relay), `prompt_logging`,
`reliability` (breaker, idempotency, reconcile), `routing` (selector),
`secrets`, `tools`, `tracing` — plus focused single-module engines
(`generation`, `cost_estimator`, `provider_health`, `request_logs`,
`search`, `attachments`, `memory_expiry`).

Rules:

- Must never import from `api/` or `tollms.main` (no layer inversion).
  Engine-to-engine imports inside `services/` are fine.
- No scaffolding: no `storage/`, `workers/`, `notifications/`, `shared/`
  until real code needs a home.
- Precedent — the repository is two engines + one feature service:
  `services/model_repository/sync.py` (fetch/merge/store engine),
  `services/model_repository/lookup.py` (match/suggest/stats queries),
  `api/repository/service.py` (thin feature service re-exporting engine
  functions so routers only touch `api/`).
- Bounded retries go through `services/reliability/breaker.py`
  (`run_with_retry` over the retryable-error predicate; the breaker
  fail-closes with a retryable 502). No other retry helper.

## `models/` — ORM entities

40 entity modules + `__init__.py` at HEAD (one module per table group:
`conversation`, `message`, `provider`, `registered_model`,
`model_repository`, …). No ORM classes anywhere else.

- `models/__init__.py` imports every entity module (aggregate import).
  `alembic/env.py` imports only `tollms.models` — never add per-module
  imports there again.
- Every DB object created by a migration must be declared in metadata,
  including partial indexes
  (e.g. `Index(..., postgresql_where=text(...))`), so that
  `alembic check` stays green.

## Auth / ownership

`core/passwords.py` owns passwords (argon2) and token cookies;
`core/sessions.py` owns Valkey sessions (`session:{sid}`, absolute-lifetime
TTL); `core/dependencies.py` owns the auth ladder:

- `require_active_user` — the default (46 of 53 router modules at HEAD).
- `get_current_user` — directly on session/auth paths only (auth, settings,
  catalog, repository, legal, privacy, analytics_api): Bearer or httpOnly
  cookie + live session check (absolute + idle bounds).
- `platform_admin_required` / `require_verified_user` — admin, governance,
  security, incidents, legal, embedding_service gates; sensitive ops add
  `require_fresh_confirmation`.

Rules:

- Every router except `health` and `auth` requires authentication.
- User-owned tables (`providers`, `conversations`, `messages`) carry
  nullable `user_id`; every service function takes `user_id` and filters
  by it (None = unscoped, tests/service use only). Cross-owner access
  returns 404, never 403 (no existence oracle).
- Provider names are unique per scope among live rows — two partial UQs:
  `(user_id, name)` where `org_id IS NULL` (personal),
  `(org_id, name)` where `org_id IS NOT NULL` (org). API keys carry three
  partial UQs: org-name-live, one primary per personal user, one default
  per personal user.

## App composition — lifespan, schedulers, `apps/`

- The monolith `lifespan` (`main.py`) owns the full runtime: Valkey
  connect, stale-generation restart sweep (`RUNNING` → `FAILED` — tasks are
  gone after a restart), clearing the non-durable active-state cache, then
  `model_repository` + `jobs` schedulers and the prompt-log queue start
  (plus kb purge backend registration). Shutdown reverses it.
- `backend/apps/` holds the staged deployables: `gateway_app` serves ONLY
  the S1 gateway surface (its lifespan owns the S1 runtime — Valkey, the
  restart sweep, active-state clear, prompt-log writer — and deliberately
  does NOT start the repository/jobs schedulers, which belong to the
  platform deployable); `runtime_app` is the S2 provider-runtime
  (Valkey-only lifespan; owns no tables); `platform_app` is the S4 target.
- S1→S4 staging rule (`docs/migration/architecture/INTER_SERVICE_CONTRACTS.md`):
  call sites in `api/*` invoke provider execution ONLY through
  `services/clients/{s2,s3,s4}.py`. All `*_BASE_URL` are unset in Stage 1,
  which selects the same-process fallback in every client. Adapter
  construction (credentials + `build_adapter`) stays in the api layer until
  the S3 credential broker mints `credential_ref` (ADR-11, CUTOVER).

## Cross-cutting behavior

- SSE: streaming endpoints (`agent_runs`, `gateway`, `admin` routers,
  `public_gateway` service+router) use `StreamingResponse` with
  `text/event-stream`.
- Error envelope (`core/exceptions.py`): `ErrorCode` + `ApplicationException`
  + `register_handlers`. Wire contract never leaks stack traces:
  `{"success": false, "error": {"code", "message", "retryable", "timestamp"}}`.
- Valkey (`services/cache/`): client, manager, keys, locks, serializers,
  metrics. Sessions, idempotency claims, probe caching, and observability
  counters ride on it; enforcement stays fail-closed where it already is.
- Outbox (`services/outbox/`): `append` is same-transaction and never
  commits — the caller owns the commit. Money events
  (`usage.recorded` / `hold.settled` / `hold.refunded`) are idempotent on
  `(request_id, type)`; `relay` publishes after commit.
- Sessions have two bounds: absolute + idle TTL
  (`session_absolute_expired` / `session_idle_expired`;
  `session_bounds_error` is the single check for `get_current_user` +
  refresh).
- Observability (`services/observability/events.py`, `spans.py`,
  `services/tracing/`): `emit` writes one JSON line per event on the
  dedicated logger (ids/codes/reasons only — never secrets or content) and
  never raises; metrics are fail-open.
- HTTP egress norm: per-call `async with httpx.AsyncClient(timeout=…)`
  (guardrail evaluators, `services/clients/*`). `qdrant-client` is NOT
  installed — `HttpQdrantStore` speaks the Qdrant REST API over httpx, and
  live-qdrant tests stay SKIPped when unreachable.
- `ruff` 0.17.7 was adopted 2026-12-11 as a dev-only lint dependency
  in `backend/pyproject.toml` (`[tool.ruff]` target py312, line-length
  88, lint select E4/E7/E9/F) — check-only, no formatter gate
  (`ruff format` not adopted); follow surrounding file style.
  `tenacity` is not a dependency (absent from `backend/uv.lock`).

## Testing layout

`backend/tests/`: `s1_*` verification suites + `s2_contract` for the staged
cutover, per-domain `test_*.py`, `conftest.py` + `fixtures/`.

## Model Catalog Source Policy

Models.dev is the sole external source of model catalog metadata. Do not
introduce LiteLLM, OpenRouter, or another external model catalog source for
model discovery, pricing, capabilities, or synchronization. New model metadata
requirements must first be evaluated against the official Models.dev schema
(`https://models.dev/api.json`). Keep catalog metadata separate from provider
credentials, provider-specific model registration, runtime adapters, and
authorization. Missing upstream fields must not be fabricated.

Grandfathered: LiteLLM/OpenRouter adapters + repository sync shipped 2026-09-13 predate this policy and remain until an orchestrator-approved removal. New catalog sources must go through models.dev evaluation first.

## Invariants (CI-verifiable)

- No `tollms.modules` package and no `tollms.modules.*` imports anywhere.
- `docker compose exec backend pytest -q` passes (2490 test fns at HEAD; do not gate on exact count — gate on zero failures).
- `docker compose exec backend alembic check` reports no operations (single head).
- Every API module independently maintainable: no giant service files,
  no giant routers, no circular imports.
- `python -c "from tollms.main import app; app.openapi()"` succeeds with no
  duplicate (path, method) registrations after any router move.

## Service decomposition

When a service module begins accumulating unrelated responsibilities or
becomes difficult to navigate, refactor it into multiple focused service
modules in the same directory. Use meaningful names that describe each
responsibility. Prefer cohesive modules over a single growing file. Do not
split files arbitrarily by line count alone, and avoid creating overly
fragmented modules. Keep public interfaces and dependency direction clear,
avoid circular imports, and preserve a thin router layer.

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
