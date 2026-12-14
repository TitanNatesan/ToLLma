# Microservice Development (Python deployables)

Three Python deployables share the `backend/` build context (one image,
three commands). The monolith service `backend` stays until cutover
(after S1-08). **Never run `backend` and `platform-workspace` at the same time** —
both host-map `BACKEND_PORT`.

| Service      | App module               | Host port (default) | Container port |
|--------------|--------------------------|---------------------|----------------|
| `gateway-python-legacy` | `apps.gateway_app.main`  | `GATEWAY_FALLBACK_PORT` 8103 | 8000           |
| `provider-runtime` | `apps.runtime_app.main`  | `RUNTIME_PORT` 8102 | 8000           |
| `platform-workspace`| `apps.platform_app.main` | `BACKEND_PORT` 8000 | 8000           |

All compose commands use the stock file and the existing project/volumes —
never change `-p tollms`, never recreate `tollms-postgres`/`tollms-valkey`:

```bash
export COMPOSE="docker compose -p tollms -f docker-compose.yml"
```

## Start all (live stack; bare `up -d` skips retired monolith)

```bash
$COMPOSE up -d
```

Bare `up -d` starts the live stack (`postgres`, `valkey`, `qdrant`,
`embd`, `ocr`, `laya`, `gateway-python-legacy`, `provider-runtime`,
`platform-workspace`). The retired monolith `backend` and compose
`frontend` carry `profiles: ["monolith"]` (B132: both share port/host
assumptions with the live stack by design — `backend` binds
`BACKEND_PORT=8000`, also held by `platform-workspace`; compose UI is
superseded by host `next dev :3000`), so day-to-day `up -d` skips them.

Monolith opt-in (rollback only — stop `platform-workspace` first, it holds :8000):

```bash
$COMPOSE stop platform-workspace
$COMPOSE --profile monolith up -d backend
```

## Start one service (without touching postgres/valkey)

```bash
$COMPOSE up -d gateway-python-legacy    # or: provider-runtime | platform-workspace
```

## Local run without compose (hot reload, same code)

From `backend/` (venv lives at `backend/.venv`):

```bash
cd backend
.venv/bin/uvicorn apps.gateway_app.main:app --port 8103 --reload
.venv/bin/uvicorn apps.runtime_app.main:app --port 8102 --reload
.venv/bin/uvicorn apps.platform_app.main:app --port 8100 --reload
```

(`8100` locally so the monolith can keep `8000` while you exercise the
platform app; under compose `platform-workspace` takes `BACKEND_PORT` 8000, so
never run local-8100 and compose-`platform-workspace` against the same DB
without thinking about which one owns the port.)

From the repo root instead:

```bash
PYTHONPATH=backend:backend/src backend/.venv/bin/python -m uvicorn apps.gateway_app.main:app --port 8103 --reload
```

## Tests

From `backend/`:

```bash
cd backend
.venv/bin/pytest tests/runtime_contract -q          # one service (runtime wire)
.venv/bin/pytest tests/boundary -q          # one service (boundary)
.venv/bin/pytest tests/ -q -x                  # all tests
.venv/bin/pytest tests/test_infra_e2e.py tests/test_live_e2e_sweep.py -q   # integration / live sweep
```

## Parallel test runs (isolated Postgres + Valkey)

The suite defaults to database `tollms_test` and Valkey DB 15
(`tests/conftest.py` forces `VALKEY_DB=15` when it is `0`, so dev state on
DB 0 is never flushed). Parallel runners isolate by setting **both** vars to
unique values:

```bash
TOLLMS_TEST_DB=tollms_test_a VALKEY_DB=14 .venv/bin/pytest tests/ -q &
TOLLMS_TEST_DB=tollms_test_b VALKEY_DB=13 .venv/bin/pytest tests/ -q &
wait
```

Rules: each runner gets its own `TOLLMS_TEST_DB` name and its own non-zero
`VALKEY_DB` (15, 14, 13, …). Never use `VALKEY_DB=0` for tests. The session
fixture drops/recreates the named database, so names must not collide with
`postgres` or the dev `tollms` database.

## Rebuild (after Dockerfile / dependency changes only)

Bind-mounts (`./backend:/app`) make rebuilds unnecessary for code edits.

```bash
$COMPOSE build gateway-python-legacy provider-runtime platform-workspace
$COMPOSE up -d --force-recreate gateway-python-legacy provider-runtime platform-workspace
```

## Health

```bash
curl -s localhost:8103/health/ready; echo   # gateway-python-legacy
curl -s localhost:8102/health/ready; echo   # provider-runtime
curl -s localhost:8000/health/ready; echo   # platform-workspace (or monolith pre-cutover)
$COMPOSE ps gateway-python-legacy provider-runtime platform-workspace
```

## Logs

```bash
$COMPOSE logs -f gateway-python-legacy    # or: provider-runtime | platform-workspace
$COMPOSE logs --tail=200 provider-runtime
```

## Env wiring

`GATEWAY_PORT` / `RUNTIME_PORT` live in `.env` (see `.env.example` for
defaults); `BACKEND_PORT` is reused by `platform-workspace` so the frontend needs
no URL change at cutover. Inter-service URLs default to compose DNS and can
be overridden in `.env`:

```bash
PROVIDER_RUNTIME_BASE_URL=http://provider-runtime:8000
PLATFORM_BASE_URL=http://platform-workspace:8000
WORKSPACE_BASE_URL=http://platform-workspace:8000
```

### INTERNAL_SERVICE_TOKEN (fail-closed contract)

Runtime internal routes (`/internal/v1/*`) require a shared Bearer token
(`apps/runtime_app/auth.py` reads `INTERNAL_SERVICE_TOKEN`; the same
fail-closed gate runs in all three lifespans — gateway, runtime, and
platform all refuse boot under the rule below and return 503 per-request
when unconfigured). Empty is
local-dev ONLY with no `PROVIDER_RUNTIME/PLATFORM/WORKSPACE_BASE_URL`
set — unconfigured internal routes
return 503 per-request. Any inter-service base URL set, or `ENVIRONMENT=prod*`,
refuses boot without a 32-byte hex token:

```bash
python3 -c "import secrets; print(secrets.token_hex(32))"
# paste the printed value into .env (gitignored, local only — never commit real values):
# INTERNAL_SERVICE_TOKEN=<pasted-64-hex-chars>
```

Generate a fresh value per checkout (`secrets.token_hex(32)` ≥ 32 chars),
share it across the three services via the single `.env` (compose
`env_file` already injects it into all of them), and use the same value as
the `Authorization: Bearer …` header when calling internal routes or
writing contract tests (`tests/runtime_contract/conftest.py` uses
`monkeypatch.setenv` with a fake — no real token needed there).

### Offline / model cache (air-gap pre-pull)

`EMBD_MODEL_CACHE` / `OCR_MODEL_CACHE` (`.env.example`, default `/models`)
persist weights on the compose model-cache volumes — first boot downloads,
restarts reuse without re-downloading. For offline/air-gap: while online,
pre-pull (`docker compose run --rm ocr python scripts/prepull_models.py`,
see the prepull note in `docker-compose.yml`), then boot offline against
the warm volumes.

## Cutover note

Pre-cutover the monolith `backend` owns `BACKEND_PORT=8000` and runs
migrations on boot (`alembic upgrade heads`). None of the three live
uvicorn services runs migrations — keep `backend` starting (or run
`$COMPOSE --profile monolith run --rm backend alembic upgrade heads`; the
`backend` service is profile-gated) until the orchestrator
declares cutover.
