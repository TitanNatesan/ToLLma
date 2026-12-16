# Local Development

## Prerequisites

- Linux host with Docker Engine + Docker Compose v2 (native Linux daemon; do not use a second daemon/context or duplicate stack — fixed container names/ports).
- Free loopback host ports (defaults): `3000` frontend, `8000` platform-workspace, `8001` laya, `5432` postgres, `6379` valkey, `8101` Rust gateway, `8102` provider-runtime. Internal-only services (`qdrant :6333`, `embd :8002`, `tei :80`, `ocr :8003`) publish no host ports. `gateway-python-legacy`/`8103` no longer exists.
- Disk/RAM for PostgreSQL, Qdrant, uploads, and model caches. First boot downloads default embedding weights (~127 MB for bge-small) and OCR bundle (~22 MB); Laya checkpoint downloads on first start (~0.8–1.7 GB) into `laya_model_cache`; gated models need `HF_TOKEN`.
- Node.js 22 / Python 3.12 if running tests outside compose (compose has the backend image). Backend venv may live at `backend/.venv`; frontend dependencies use `frontend/node_modules`.

## First run

```bash
cp .env.example .env
# Edit .env: at minimum SECRET_KEY, JWT_SECRET, POSTGRES_PASSWORD, and
# incoming/outgoing config for your environment. Never commit .env.
docker compose up -d --build
```

Bare `up -d` starts 12 service definitions (11 long-running + one-shot `migrate`; no compose profiles; no monolith `backend`, no Python legacy edge). `migrate` runs one-shot `alembic upgrade heads` (current head `p4a_async_runtime`) after Postgres becomes healthy; `platform-workspace` depends on migrations completing and on `provider-runtime` healthy; `gateway` starts after `platform-workspace`/`provider-runtime`/Valkey healthy. For the Rust gateway to start, `SERVICE_JWT_SECRET` must be set (compose gateway starts by default and refuses boot without it) and `INTERNAL_SERVICE_TOKEN` should be set for internal calls; see [configuration.md](configuration.md).

Verify:

```bash
docker compose ps
curl -fsS http://127.0.0.1:8000/health/live      # platform-workspace liveness (alias of /health)
curl -fsS http://127.0.0.1:8000/health/ready     # platform-workspace
curl -fsS http://127.0.0.1:8101/health/live      # Rust gateway
curl -fsS http://127.0.0.1:8101/health/ready     # requires platform + runtime + valkey
curl -fsS http://127.0.0.1:8102/health/ready     # provider-runtime (always 200; Valkey reachable/bypass)
```

Open `http://localhost:3000`, sign up, and verify your email. Without SMTP configured, verification emails are logged/appended to the dev outbox (pytest captures to memory; local sandbox reroutes to `SMTP_FROM`). Google OAuth requires `GOOGLE_CLIENT_ID`/`GOOGLE_CLIENT_SECRET`; otherwise OAuth routes return config errors. Public API edges: `http://127.0.0.1:8101` is the Rust public LLM chat edge; `http://127.0.0.1:8000/v1/images/*` and `/v1/videos/generations` are the platform public media API edge (own policy pipeline; both share canonical runtime/accounting).

Promote a local platform admin only when needed:

```bash
docker compose exec -T platform-workspace python scripts/promote_admin.py <email> [--revoke]
```

## Frontend development

- Compose `frontend` runs the Next dev server on `:3000` and SSR targets `http://platform-workspace:8000`. Day-to-day development may run host `next dev :3000` from `frontend/` (`npm run dev`); stop/avoid the compose frontend if the port is in use (do not remap ports per `.opencode/rules/docker.md`).
- Browser API base `NEXT_PUBLIC_API_URL` defaults to `http://localhost:8000`; all browser calls (including streaming, attachments, chat pickers, media) use `apiBase()` to platform `:8000`. `NEXT_PUBLIC_GATEWAY_URL` was removed. `frontend/AGENTS.md` contains the Next.js version-specific agent block — do not remove it.

## Backend development

- Compose mounts `./backend:/app` and `./docs:/docs:ro`; code edits do not require rebuilds (uvicorn reloads per backend Dockerfile dev target). Rebuild only after Dockerfile/dependency changes:
  `docker compose build platform-workspace provider-runtime && docker compose up -d --force-recreate platform-workspace provider-runtime`
- Standalone uvicorn from `backend/` (venv at `backend/.venv`):
  - `apps.platform_app.main:app --port 8100 --reload` (use 8100 locally to avoid colliding with compose `platform-workspace:8000`; set `PROVIDER_RUNTIME_BASE_URL=http://localhost:8102` for HTTP runtime calls, or set `PROVIDER_RUNTIME_ALLOW_EMBEDDED=true` only for tests/offline embedded core — missing URL without that opt-in refuses platform boot)
  - `apps.runtime_app.main:app --port 8102 --reload`
  - From repo root: `PYTHONPATH=backend:backend/src backend/.venv/bin/python -m uvicorn apps.platform_app.main:app --port 8000 --reload`
- Rust gateway: `cd rust/gateway && cargo test --locked --offline`, `cargo clippy --all-targets -- -D warnings`, `cargo fmt --check`; run with `cargo run` with env vars (`SERVICE_JWT_SECRET` required).
- Sidecars: each has its own README/tests (`embd/README.md`, `ocr/README.md`, `laya/README.md`).

## Tests and validation

```bash
# Backend full suite (inside compose; isolated test DB/Valkey)
docker compose exec -T -e TOLLMS_TEST_DB=tollms_test -e VALKEY_DB=15 \
  platform-workspace python -m pytest -q

# Example targeted suites
docker compose exec -T platform-workspace python -m pytest -q tests/runtime_contract
docker compose exec -T platform-workspace alembic check   # no pending operations

# Rust gateway
cd rust/gateway && cargo test --locked --offline && cargo clippy --all-targets -- -D warnings && cargo fmt --check

# Frontend
cd frontend && npx tsc --noEmit && npm run lint && npx vitest run
# E2E (live stack + mock/managed setup; serial, retries 0)
npx playwright test
```

Parallel backend test runners must use distinct `TOLLMS_TEST_DB` names and non-zero `VALKEY_DB` indexes (e.g. 14, 15): the suite recreates the named DB and flushes only its own Valkey DB. Never use `VALKEY_DB=0` for tests. See [`../development/testing-strategy.md`](../development/testing-strategy.md) for full test layout and reporting rules.

## Compose lifecycle commands

```bash
export COMPOSE="docker compose -p tollms -f docker-compose.yml"
$COMPOSE ps
$COMPOSE logs --tail=200 <service>
$COMPOSE restart <service>
$COMPOSE up -d --force-recreate <service>
$COMPOSE run --rm migrate                    # explicit migration run
$COMPOSE config -q                           # compose validity
```

Never run `docker compose down -v` casually: it deletes `postgres_data`/`qdrant_data`/model caches. PostgreSQL is the source of truth; Valkey loss only forces re-login (safe to restart). Qdrant has no host port — debug from inside a container or temporarily via port map only during debugging.

## Model caches / offline

`embd_model_cache`, `ocr-model-cache`, `laya_model_cache` persist weights across restarts. Pre-pull for air-gapped setups while online:

```bash
docker compose run --rm ocr python scripts/prepull_models.py
# embd download script per embd/README.md; laya downloads on first start
```

OCR readiness requires `OCR_CAPABILITY_CONFIRMED=true` after verifying extraction (`GET /v1/models` + live extract); dependents never gate boot on OCR, but OCR-routed KB docs fail until confirmed. Sidecar ports are internal; probe from inside another container (e.g. `docker compose exec platform-workspace python -c ...`).

## Common host-level notes

- Port conflicts: find and stop the overlapping container/stack; never remap host ports (fixed compose port contract, `.opencode/rules/docker.md`).
- Container-to-container URLs use service names (`platform-workspace`, `provider-runtime`, `gateway`, `embd`, `ocr`, `laya`, `qdrant`, `postgres`, `valkey`); browser-facing URLs use `localhost` host ports.
- `platform-workspace` Compose env pins `PROVIDER_RUNTIME_BASE_URL=http://provider-runtime:8000` and explicitly forces `PLATFORM_BASE_URL=""`, `WORKSPACE_BASE_URL=""`, `PLATFORM_WORKSPACE_BASE_URL=""` (same-process fallbacks) — setting them to self deadlocks the single uvicorn worker.
