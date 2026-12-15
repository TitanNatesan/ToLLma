# Docker and Services

## Topology and ports

`docker-compose.yml` is the only compose file (13 services, no profiles, loopback-only published ports). Actual service names: `postgres`, `valkey`, `qdrant`, `migrate`, `platform-workspace`, `provider-runtime`, `gateway-python-legacy`, `gateway`, `embd`, `tei`, `ocr`, `laya`, `frontend`. The legacy monolith `backend` service/source is deleted.

| Host port (default) | Service | Container port | Notes |
|---|---|---|---|
| 3000 | `frontend` | 3000 | Compose Next dev server; day-to-day UI may use host `next dev :3000` |
| 8000 | `platform-workspace` | 8000 | Sole holder of `BACKEND_PORT`; platform + workspace API and internal seams |
| 8001 | `laya` | 8001 | Loopback debugging affordance; internal DNS `laya:8001` |
| 5432 | `postgres` | 5432 | Loopback-only dev DB exposure |
| 6379 | `valkey` | 6379 | Loopback-only cache/session store |
| 8101 | `gateway` | 8000 | Rust live edge (`GATEWAY_PORT`) |
| 8102 | `provider-runtime` | 8000 | Provider execution (`RUNTIME_PORT`) |
| 8103 | `gateway-python-legacy` | 8000 | Python fallback edge (`GATEWAY_FALLBACK_PORT`) |
| — | `qdrant` | 6333 | Internal-only `qdrant:6333` |
| — | `embd` | 8002 | Internal-only `embd:8002` |
| — | `tei` | 80 | Internal-only `tei:80` (behind embd) |
| — | `ocr` | 8003 | Internal-only `ocr:8003` |
| — | `migrate` | — | One-shot, no ports |

## Networks

- `edge`: host-facing entrypoints and their clients (`frontend`, `platform-workspace`, `provider-runtime`, `gateway`, `gateway-python-legacy`).
- `app-data`: data stores and app clients (postgres, valkey, qdrant + Python deployables/gateway).
- `ml`: inference sidecars and clients (embd, tei, ocr, laya + Python deployables).

Each service joins only required networks; DNS/service names are used container-to-container (`platform-workspace:8000`, `provider-runtime:8000`, `embd:8002`, `ocr:8003`, `laya:8001`, `qdrant:6333`, `postgres:5432`, `valkey:6379`). Existing aliases `gateway-py`, `runtime-py`, `platform-py` retained from naming migration.

## Volumes

`postgres_data`, `valkey_data`, `qdrant_data`, `embd_model_cache`, `ocr-model-cache`, `laya_model_cache`, plus `frontend_node_modules` and `frontend_next` (compose frontend dev volumes). `storage/uploads` and KB blobs are bind-mounted via `./backend:/app` in dev (host path under `backend/storage/uploads` or repo `storage/` per config); back them up with PostgreSQL for data durability. Qdrant and Postgres are state; model caches are rebuildable.

## Healthchecks and startup ordering

- `postgres`: `pg_isready`; `valkey`: `valkey-cli ping`; `qdrant`: bash `/dev/tcp` probe `GET /readyz`; `embd`: `GET /ready` (loaded flag; no probe inference); `tei`: `GET /health`; `ocr`: `GET /ready` (503 until warmup + `OCR_CAPABILITY_CONFIRMED=true`); `laya`: `GET /ready` (model_loaded; long start_period 120s); `migrate`: one-shot exit; Python apps: `GET /health/ready` (DB + migration head); `gateway`: `curl /health/ready`; `frontend`: `wget /` with 60s start period.
- Ordering: Postgres/Valkey healthy → `migrate` runs and must exit 0; Python services depend on Postgres, Valkey, qdrant/embd/ocr `service_started`, and `migrate` completed successfully (provider-runtime also migrate). `gateway` waits for Postgres healthy, Valkey healthy, migrate completed, `platform-workspace` healthy, `provider-runtime` healthy. `frontend` waits for platform-workspace healthy.
- Dependents deliberately use `service_started` for embd/ocr/qdrant so cold model downloads/gates don't wedge the stack; per-request calls fail closed until ready.
- Python `/health/ready` checks expected migration heads; after deploying new migrations, run migrate and restart Python services (expected-head set cached per process). Rust `/health/ready` requires Valkey (if cache enabled) and invoke/broker/catalog reachability.

## Image and resource posture (dev-grade)

- Backend Python image: single-stage `python:3.12-slim`, installs dev dependency group, Dockerfile CMD runs migrations/uvicorn `--reload`; compose overrides commands per app (`uvicorn apps.*.main:app --host 0.0.0.0 --port 8000`) for split services.
- Frontend: `node:22-alpine`, dev server (`npm run dev`); `output: "standalone"` in next config but compose uses `target: dev`.
- `embd`/`ocr`: single-stage, run as root; `laya` non-root; Rust gateway multi-stage release build non-root uid 10001, digest pinning of base image is a follow-up noted in Dockerfile.
- Databases/sidecar images pinned by digest; compose memory/CPU backstops: postgres 2g/2c, valkey 512m/1c, qdrant 4g/2c, embd/tei/ocr 2g/2c, laya 4g/2c, platform-workspace/provider-runtime/gateway-python-legacy 4g/2c, gateway 2g/2c, frontend 2g/2c, migrate 2g/1c. Logging `json-file` 10m × 3 per service.
- No production images, reverse proxy/TLS, external secrets, or observability collector ship in repo; see [deployment-readiness.md](deployment-readiness.md).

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
