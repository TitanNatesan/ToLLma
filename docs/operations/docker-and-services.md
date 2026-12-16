# Docker and Services

## Topology and ports

`docker-compose.yml` is the only compose file (**12 service definitions: 11 long-running + one-shot `migrate`**, no profiles, loopback-only published ports, no network aliases). Actual service names: `postgres`, `valkey`, `qdrant`, `migrate`, `platform-workspace`, `provider-runtime`, `gateway`, `embd`, `tei`, `ocr`, `laya`, `frontend`. The legacy monolith `backend` and the Python legacy edge `gateway-python-legacy` (`:8103`) are deleted.

| Host port (default) | Service | Container port | Notes |
|---|---|---|---|
| 3000 | `frontend` | 3000 | Compose Next dev server; day-to-day UI may use host `next dev :3000`; healthcheck `wget 127.0.0.1:3000/` |
| 8000 | `platform-workspace` | 8000 | Sole holder of `BACKEND_PORT`; platform + workspace API, canonical accounting, **authoritative public media API edge** (`/v1/images/*`, `/v1/videos/generations` with own policy pipeline), in-app streaming/attachments/pickers, internal seams, schedulers + single durable worker |
| 8001 | `laya` | 8001 | Loopback debugging affordance; internal DNS `laya:8001`; `/ready` 200/503 real readiness |
| 5432 | `postgres` | 5432 | Loopback-only dev DB exposure (101 tables, head `p4a_async_runtime`) |
| 6379 | `valkey` | 6379 | Loopback-only operational cache/session store (no money authority) |
| 8101 | `gateway` | 8000 | Rust **authoritative public LLM chat edge** (`GATEWAY_PORT`): chat/responses/messages/models/me, API-key non-stream `/api/v1/gateway/chat`, health; media 422 stubs |
| 8102 | `provider-runtime` | 8000 | Canonical provider execution (`RUNTIME_PORT`): 10-endpoint invoke + probe |
| — | `qdrant` | 6333 | Internal-only `qdrant:6333` |
| — | `embd` | 8002 | Internal-only `embd:8002` |
| — | `tei` | 80 | Internal-only `tei:80` (behind embd) |
| — | `ocr` | 8003 | Internal-only `ocr:8003` |
| — | `migrate` | — | One-shot, no ports/healthcheck |

`POSTGRES_PORT`, `VALKEY_PORT`, `FRONTEND_PORT` have no `:-default` fallback in Compose (must be supplied by env/.env); `BACKEND_PORT` defaults 8000, `GATEWAY_PORT` 8101, `RUNTIME_PORT` 8102. No `GATEWAY_FALLBACK_PORT`/`8103`. Two public API edges are intentional: Rust `gateway` (`:8101`) authoritative public LLM chat, and `platform-workspace` (`:8000`) authoritative public media API sharing canonical provider-runtime execution + PostgreSQL accounting but not its policy pipeline (drift risk tracked in `../architecture/TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md` §14.1).

## Networks

- `edge`: host-facing entrypoints and clients (`frontend`, `platform-workspace`, `provider-runtime`, `gateway`).
- `app-data`: data stores and app clients (`postgres`, `valkey`, `qdrant` + `migrate`, `gateway`, `provider-runtime`, `platform-workspace`).
- `ml`: inference sidecars and clients (`embd`, `tei`, `ocr`, `laya`, `platform-workspace`). **`provider-runtime` is NOT on `ml`.**

Each service joins only required networks; DNS/service names are used container-to-container (`platform-workspace:8000`, `provider-runtime:8000`, `gateway:8000`, `embd:8002`, `ocr:8003`, `laya:8001`, `qdrant:6333`, `postgres:5432`, `valkey:6379`). Compatibility aliases `gateway-py`, `runtime-py`, `platform-py` were removed.

## Volumes

8 named volumes: `postgres_data`, `valkey_data`, `qdrant_data`, `embd_model_cache` (embd RW `/models`, tei RO `/data`), `ocr-model-cache`, `laya_model_cache`, `frontend_node_modules`, `frontend_next`. `storage/uploads` and KB blobs use local bind-backed storage via `./backend:/app` in dev (`STORAGE_DIR`, default `storage/uploads` under `/app` → host `backend/storage`); back up alongside PostgreSQL. Qdrant and Postgres are state; Valkey is operational/self-healing; model caches are rebuildable.

## Healthchecks and startup ordering

- `postgres`: `pg_isready`; `valkey`: `valkey-cli ping`; `qdrant`: bash `/dev/tcp` probe `GET /readyz`; `embd`: `GET /ready` (loaded flag; no probe inference); `tei`: `GET /health`; `ocr`: `GET /ready` (503 until warmup + `OCR_CAPABILITY_CONFIRMED=true`); `laya`: `GET /ready` (200 loaded+warmed / 503 unloaded, start_period 120s); `migrate`: one-shot exit; `platform-workspace`/`provider-runtime`: `GET /health/ready` (platform checks DB + migration head and exposes `/health`, `/health/live` alias, `/health/cache`; runtime always 200 reporting Valkey reachable/bypass); `gateway`: `curl /health/ready` (Valkey when cache enabled + invoke/broker/catalog probes); `frontend`: `wget 127.0.0.1:3000/` with 60 s start period.
- Ordering (14 `depends_on` edges): `migrate` waits Postgres healthy then exits 0. `provider-runtime` waits only Valkey healthy. `platform-workspace` waits Postgres/Valkey healthy, qdrant/embd/ocr/laya `service_started`, `migrate` completed, and `provider-runtime` healthy. `gateway` waits Valkey healthy, `platform-workspace` healthy, and `provider-runtime` healthy (no direct Postgres/migrate dependency). `frontend` waits `platform-workspace` healthy.
- Dependents deliberately use `service_started` for embd/ocr/qdrant/laya so cold downloads/gates don't wedge the stack; per-request calls fail closed until sidecar ready.
- Python `/health/ready` checks expected migration heads; after deploying new migrations run migrate and restart Python services (expected-head set cached per process). Rust `/health/ready` requires Valkey (if cache enabled) and invoke/broker/catalog reachability.

## Image and resource posture (dev-grade)

- Backend Python image: single-stage `python:3.12-slim`, installs dev dependency group, Dockerfile CMD runs migrations/uvicorn `--reload`; compose overrides commands per app (`uvicorn apps.*.main:app --host 0.0.0.0 --port 8000`) for platform/provider-runtime/migrate.
- Frontend: `node:22-alpine`, dev server (`npm run dev`); `output: "standalone"` in next config but compose uses `target: dev`.
- `embd`/`ocr`: single-stage, run as root; `laya` non-root; Rust gateway multi-stage release build non-root uid 10001, digest pinning of base image is a follow-up noted in Dockerfile.
- Databases/sidecar images pinned by digest; compose memory/CPU backstops: postgres 2g/2c, valkey 512m/1c, qdrant 4g/2c, embd/tei/ocr 2g/2c, laya 4g/2c, platform-workspace/provider-runtime 4g/2c, gateway 2g/2c, frontend 2g/2c, migrate 2g/1c. Logging `json-file` 10m × 3 per service.
- No `x-observability` anchor; no production images, reverse proxy/TLS, external secrets, or observability collector ship in repo; see [deployment-readiness.md](deployment-readiness.md).

## Compose command basics

```bash
export COMPOSE="docker compose -p tollms -f docker-compose.yml"
$COMPOSE config -q            # validate
$COMPOSE ps
$COMPOSE up -d --build
$COMPOSE run --rm migrate
$COMPOSE logs --since 15m
$COMPOSE restart platform-workspace
$COMPOSE up -d --force-recreate platform-workspace
```

Use the stock compose file/project name `tollms`; do not start a second stack or remap host ports (`.opencode/rules/docker.md`). Rebuilds are only needed for Dockerfile/dependency changes (bind mount for backend code; frontend has source bind mount + volume-backed node_modules/.next).
