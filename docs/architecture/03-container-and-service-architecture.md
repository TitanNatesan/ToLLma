# 03 — Container and Service Architecture

## Compose topology

`docker-compose.yml` is the single compose file (13 services). No service uses compose `profiles`; a bare `docker compose up -d` starts the full dev topology including both edges and the compose frontend. The historical monolith `backend` service and its in-repo entrypoint module (`backend/src/tollms/`) are deleted (R-1). Every published host port is loopback-bound (`127.0.0.1`).

| Service | Image / build | Host port → container | Role | Networks | Depends on | Healthcheck |
|---|---|---|---|---|---|---|
| `postgres` | `postgres:17` (digest pinned) | `127.0.0.1:${POSTGRES_PORT:-5432}→5432` | System of record (100 tables) | `app-data` | — | `pg_isready` |
| `valkey` | `valkey/valkey:8` (digest pinned) | `127.0.0.1:${VALKEY_PORT:-6379}→6379` | Sessions, cache, limits, locks, idempotency, outbox stream fan-out | `app-data` | — | `valkey-cli ping` |
| `qdrant` | `qdrant/qdrant:v1.12.4` (digest pinned) | none (internal `qdrant:6333`) | Per-model vector collections | `app-data` | — | `GET /readyz` via bash `/dev/tcp` |
| `migrate` | `backend` build target `dev` | none | One-shot `alembic upgrade heads` | `app-data` | postgres healthy | exit 0 (`service_completed_successfully`) |
| `platform-workspace` | `backend` build target `dev` | `127.0.0.1:${BACKEND_PORT:-8000}→8000` | Platform + workspace API, schedulers, outbox relay, KB ingest/purge, prompt-log writer | `edge`, `app-data`, `ml` | postgres, valkey, qdrant, embd, ocr, migrate | `GET /health/ready` |
| `provider-runtime` | `backend` build target `dev` | `127.0.0.1:${RUNTIME_PORT:-8102}→8000` | Internal provider execution (invoke + probe), credential routing | `edge`, `app-data`, `ml` | postgres, valkey, qdrant, embd, ocr, migrate | `GET /health/ready` |
| `gateway-python-legacy` | `backend` build target `dev` | `127.0.0.1:${GATEWAY_FALLBACK_PORT:-8103}→8000` | Python fallback edge: `/v1/*` (incl. media), `/api/v1/gateway/*`, `/api/v1/chat/*`, attachments; stale-generation sweep | `edge`, `app-data`, `ml` | postgres, valkey, qdrant, embd, ocr, migrate | `GET /health/ready` |
| `gateway` | `rust/gateway` Dockerfile (multi-stage) | `127.0.0.1:${GATEWAY_PORT:-8101}→8000` | Rust live edge (`/v1/*`, health, non-stream `/api/v1/gateway/chat`) | `edge`, `app-data` | postgres, valkey, migrate, platform-workspace healthy, provider-runtime healthy | `GET /health/ready` via curl |
| `embd` | `./embd` Dockerfile | none (internal `embd:8002`) | Embedding inference service, model hub, TEI router/fallback | `ml` | — | `GET /ready` |
| `tei` | `ghcr.io/huggingface/text-embeddings-inference:cpu-1.10.1` (digest pinned) | none (internal `tei:80`) | Fast CPU text embeddings behind embd (BERT-compatible models) | `ml` | — | `GET /health` |
| `ocr` | `./ocr` Dockerfile | none (internal `ocr:8003`) | Local PaddleOCR PP-OCRv5 mobile extraction | `ml` | — | `GET /ready` |
| `laya` | `./laya` Dockerfile | `127.0.0.1:8001→8001` (debug affordance) | Guardrail evaluator model server | `ml` | — | `GET /ready` |
| `frontend` | `./frontend` build target `dev` | `127.0.0.1:${FRONTEND_PORT:-3000}→3000` | Next.js UI dev server | `edge` | platform-workspace healthy | `wget /` start_period 60s |

Networks (IN-08 isolation): `edge` (host-facing entrypoints + clients that call edge services), `app-data` (PostgreSQL, Valkey, Qdrant and their app clients), `ml` (embd, tei, ocr, laya and their app clients). Services attach only to the networks they need.

```mermaid
flowchart LR
    FE["frontend :3000"] --> PW["platform-workspace :8000"]
    FE --> GW["gateway :8101 (Rust)"]
    FE --> GWP["gateway-python-legacy :8103"]
    GW --> PW
    GW --> RT["provider-runtime :8102"]
    GW --> VK[("valkey")]
    GWP --> PW
    GWP --> RT
    GWP --> PG[("postgres")]
    GWP --> VK
    GWP --> QD[("qdrant")]
    RT --> PW
    RT --> VK
    PW --> PG
    PW --> VK
    PW --> QD
    PW --> EMB["embd :8002"]
    PW --> OCR["ocr :8003"]
    PW --> LAYA["laya :8001"]
    EMB --> TEI["tei :80"]
    EMB -.-> HF["Hugging Face Hub (first download)"]
    RT --> LLM["Provider APIs"]
```

## Deployable ownership

| Deployable | Language/runtime | Owns persistence | Starts background work | Key modules |
|---|---|---|---|---|
| `gateway` | Rust / axum 0.8.9 + tokio | None (HTTP seams only; health-gated on Postgres) | None (tokio tasks only; graceful 25s drain under 30s stop grace) | `rust/gateway/src/{main,routes,live,limits,costing,store,breaker,idempotency,guardrails,sse,translate,providers,request_context,service_auth,upstream,error,config}.rs` |
| `gateway-python-legacy` | Python 3.12 / FastAPI | Reads/writes generation/message/request-log/outbox rows for its edge traffic | Stale-generation sweep (startup + shutdown); prompt-log queue thread; no schedulers | `backend/apps/gateway_app/main.py`, `api/public_gateway/`, `api/gateway/`, `api/attachments/`, `services/generation/` |
| `provider-runtime` | Python 3.12 / FastAPI | None (credential resolution via platform HTTP broker; probe cache in Valkey only) | None | `backend/apps/runtime_app/{main,credentials,wiring}.py`, `routers/{invoke,probe}.py`, `services/adapters/` |
| `platform-workspace` | Python 3.12 / FastAPI (single uvicorn worker) | Sole PostgreSQL writer for all tables | Model-repository scheduler, operations scheduler (9 jobs), outbox relay, KB ingest worker + sweeper, prompt-log queue, KB purge backends | `backend/apps/platform_app/main.py`, `api/lifespan.py`, `api/**`, `services/**` |
| `embd` / `tei` | Python FastAPI + sentence-transformers 6.2.0 / upstream TEI | Model cache volume `embd_model_cache` | Model load at boot (TEI reads same snapshot `:ro`) | `embd/src/embd/{api,engine,core}/` |
| `ocr` | Python FastAPI + PaddleOCR 3.7.0 | Model cache volume `ocr-model-cache` | Warmup extraction at boot | `ocr/src/ocr/{api,engine,core}/` |
| `laya` | Python FastAPI + torch CPU | Model cache volume `laya_model_cache` | Checkpoint load/warmup | `laya/{app,config,engine,mapping}.py` |
| `migrate` | Python/Alembic | Schema DDL only | Exits | `backend/alembic/` |
| `frontend` | Next.js 16.5.1 / React 19 | None | None | `frontend/src/` |
| `landing` | Next.js 16.3.5 static export | None | None | `landing/` (GitHub Pages, not compose) |

## Service naming and ownership notes

- Canonical service names: `gateway`, `gateway-python-legacy`, `provider-runtime`, `platform-workspace`, `embd` (logical name "embedding"), `ocr`, `laya`, `tei`, `qdrant`, `postgres`, `valkey`, `migrate`, `frontend`. Historical names (`s1-gateway`, `gateway-rs`, `runtime-py`, `S2/S3/S4_BASE_URL`) are retired; see archived ADR records and `docs/development/RUST_CUTOVER.md`.
- `platform-workspace` intentionally has `PLATFORM_BASE_URL`/`WORKSPACE_BASE_URL` unset so its clients use same-process fallbacks; a self-HTTP call would deadlock the single uvicorn worker.
- `gateway` pins `PLATFORM_BASE_URL`, `WORKSPACE_BASE_URL`, `PROVIDER_RUNTIME_BASE_URL`, `SPEND_SNAPSHOT_URL`, and Valkey coordinates explicitly in compose. `SPEND_SNAPSHOT_URL` points to `http://platform-workspace:8000/internal/v1/spend-snapshot`.
- `provider-runtime` requires `PLATFORM_BASE_URL` (compose defaults to `http://platform-workspace:8000`) for credential resolve/redeem.
- `gateway-python-legacy` and `provider-runtime` retain compose network aliases `gateway-py` / `runtime-py`; `platform-workspace` aliases `platform-py` (kept during naming migration).
- All Python deployables share one backend image and bind-mount `./backend:/app` in dev. Rebuild only after dependency/Dockerfile changes.

## Edge route ownership

The Rust edge `gateway` (`:8101`) is authoritative for `/v1/chat/completions`, `/v1/responses`, `/v1/messages`, `/v1/models`, `/v1/me`, `/health*`, and non-stream `/api/v1/gateway/chat`. Media routes (`/v1/images/generations`, `/v1/images/edits`, `/v1/videos/generations`) are 422 `not_implemented` on Rust by design while Python handlers remain mounted on `gateway-python-legacy`. `POST /v1/agents/{agent_id}/invoke` is platform-origin-only (`platform-workspace:8000`, `api/agent_runs/router.py`); the Rust edge has no such route and none is planned. In-app streaming endpoints (`/api/v1/gateway/stream*`, generation cancel/status/by-client) and chat attachments remain Python-only.

## Image and resource posture

Compose declares memory/CPU backstops per service (e.g. postgres 2g/2c, valkey 512m/1c, qdrant 4g/2c, embd/tei/ocr 2g/2c, laya 4g/2c, gateway 2g/2c, platform-workspace/provider-runtime 4g/2c, frontend 2g/2c). These are guardrails rather than measured production sizing; aggregate host sizing is unspecified. Images are dev-grade (backend dev dependency group + `--reload` in Dockerfile CMD when used directly; frontend dev server; embd/ocr run as root; Rust gateway is multi-stage non-root). See [`../operations/docker-and-services.md`](../operations/docker-and-services.md) and [`../operations/deployment-readiness.md`](../operations/deployment-readiness.md).

## Mermaid source note

The illustrative diagram above reflects network reachability; authoritative port and environment behavior is defined in `docker-compose.yml` and `.env.example`. See [`diagrams/README.md`](diagrams/README.md) for the full diagram catalog.
