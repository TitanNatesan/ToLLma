# 03 — Container and Service Architecture

## Compose topology

`docker-compose.yml` is the single compose file (**12 service definitions: 11 long-running + one-shot `migrate`**). No service uses compose `profiles`; a bare `docker compose up -d` starts the full dev topology including the Rust edge and the compose frontend. The historical monolith `backend` service and the Python legacy edge `gateway-python-legacy` (and its entrypoint `backend/apps/gateway_app/`) are deleted. Every published host port is loopback-bound (`127.0.0.1`). There are no network aliases (`gateway-py`, `runtime-py`, `platform-py` removed) and no `x-observability` anchor.

| Service | Image / build | Host port → container | Role | Networks | Depends on | Healthcheck |
|---|---|---|---|---|---|---|
| `postgres` | `postgres:17` (digest pinned) | `127.0.0.1:${POSTGRES_PORT}→5432` | System of record (101 tables, canonical accounting) | `app-data` | — | `pg_isready` |
| `valkey` | `valkey/valkey:8` (digest pinned) | `127.0.0.1:${VALKEY_PORT}→6379` | Sessions, cache, operational limits/idempotency, locks, credential refs, probe cache | `app-data` | — | `valkey-cli ping` |
| `qdrant` | `qdrant/qdrant:v1.12.4` (digest pinned) | none (internal `qdrant:6333`) | Per-model KB + memory vector collections | `app-data` | — | `GET /readyz` via bash `/dev/tcp` |
| `migrate` | `backend` build target `dev` | none | One-shot `alembic upgrade heads` (head `p4a_async_runtime`) | `app-data` | postgres healthy | exit 0 (`service_completed_successfully`) |
| `platform-workspace` | `backend` build target `dev` | `127.0.0.1:${BACKEND_PORT:-8000}→8000` | Platform + workspace API, canonical accounting, authoritative public media API edge (`/v1/images/*`, `/v1/videos/generations` with own policy pipeline), in-app streaming, attachments, internal seams, schedulers + single durable worker; health `/health`, `/health/live` alias, `/health/ready`, `/health/cache` | `edge`, `app-data`, `ml` | postgres, valkey, qdrant, embd, ocr, laya, migrate, provider-runtime | `GET /health/ready` |
| `provider-runtime` | `backend` build target `dev` | `127.0.0.1:${RUNTIME_PORT:-8102}→8000` | Canonical provider execution (10 endpoints invoke + probe), credential routing | `edge`, `app-data` | valkey | `GET /health/ready` |
| `gateway` | `rust/gateway` Dockerfile (multi-stage) | `127.0.0.1:${GATEWAY_PORT:-8101}→8000` | Rust authoritative public LLM chat edge (`/v1/*` chat/responses/messages/models/me, health, non-stream `/api/v1/gateway/chat`; media 422 stubs) | `edge`, `app-data` | valkey, platform-workspace, provider-runtime | `GET /health/ready` via curl |
| `embd` | `./embd` Dockerfile | none (internal `embd:8002`) | Embedding inference service, model hub, TEI router/fallback | `ml` | — | `GET /ready` |
| `tei` | `ghcr.io/huggingface/text-embeddings-inference:cpu-1.10.1` (digest pinned) | none (internal `tei:80`) | Fast CPU text embeddings behind embd (BERT-compatible models) | `ml` | — | `GET /health` |
| `ocr` | `./ocr` Dockerfile | none (internal `ocr:8003`) | Local PaddleOCR PP-OCRv5 mobile extraction | `ml` | — | `GET /ready` |
| `laya` | `./laya` Dockerfile | `127.0.0.1:8001→8001` (debug affordance) | Guardrail evaluator model server | `ml` | — | `GET /ready` (200 ready / 503 unloaded) |
| `frontend` | `./frontend` build target `dev` | `127.0.0.1:${FRONTEND_PORT}→3000` | Next.js UI dev server | `edge` | platform-workspace healthy | `wget 127.0.0.1:3000/` start_period 60s |

Networks (IN-08 isolation): `edge` (host-facing entrypoints + clients), `app-data` (PostgreSQL, Valkey, Qdrant and their app clients), `ml` (embd, tei, ocr, laya and their app clients). `provider-runtime` is on `edge`+`app-data` only (not `ml`).

```mermaid
flowchart LR
    FE["frontend :3000"] --> PW["platform-workspace :8000"]
    GW["gateway :8101 (Rust)"] --> PW
    GW --> RT["provider-runtime :8102"]
    GW --> VK[("valkey")]
    PW --> RT
    PW --> PG[("postgres")]
    PW --> VK
    PW --> QD[("qdrant")]
    PW --> EMB["embd :8002"]
    PW --> OCR["ocr :8003"]
    PW -.-> LAYA["laya :8001"]
    EMB --> TEI["tei :80"]
    EMB -.-> HF["Hugging Face Hub (first download)"]
    RT --> PW
    RT --> LLM["Provider APIs"]
    RT --> VK
```

## Deployable ownership

| Deployable | Language/runtime | Owns persistence | Starts background work | Key modules |
|---|---|---|---|---|
| `gateway` | Rust / axum 0.8.9 + tokio | None (HTTP seams only; no DB dependency) | None (tokio tasks only; graceful 25s drain under 30s stop grace) | `rust/gateway/src/{main,routes,live,limits,costing,store,breaker,idempotency,guardrails,sse,translate,providers,request_context,service_auth,upstream,error,config}.rs` |
| `provider-runtime` | Python 3.12 / FastAPI | None (credential resolution via platform HTTP seams; probe cache in Valkey only) | None | `backend/apps/runtime_app/{main,auth,credentials,schemas,wiring}.py`, `routers/{invoke,probe}.py`, `services/adapters/` |
| `platform-workspace` | Python 3.12 / FastAPI (single uvicorn worker) | Sole PostgreSQL owner for all 101 tables (incl. canonical `usage_ledger`/`budget_holds`), only Qdrant client, local attachments/KB blobs | Two schedulers (operations 9 per-job-locked jobs, model-repository sync), single durable worker (agent-runs, eval-runs, kb-ingest, kb-embedding-migrations, memory-embeddings), KB purge backends, stale-generation sweep | `backend/apps/platform_app/main.py`, `api/lifespan.py`, `api/**`, `services/**` |
| `embd` / `tei` | Python FastAPI + sentence-transformers 6.2.0 / upstream TEI | Model cache volume `embd_model_cache` | Model load at boot (TEI reads same snapshot `:ro`) | `embd/src/embd/{api,engine,core}/` |
| `ocr` | Python FastAPI + PaddleOCR 3.7.0 | Model cache volume `ocr-model-cache` | Warmup extraction at boot | `ocr/src/ocr/{api,engine,core}/` |
| `laya` | Python FastAPI + torch CPU | Model cache volume `laya_model_cache` | Checkpoint load/warmup; `/ready` 503 until ready | `laya/{app,config,engine,mapping}.py` |
| `migrate` | Python/Alembic | Schema DDL only | Exits | `backend/alembic/` |
| `frontend` | Next.js 16.5.1 / React 19 | None | None | `frontend/src/` |
| `landing` | Next.js 16.3.5 static export | None | None | `landing/` (GitHub Pages, not compose) |

## Service naming and ownership notes

- Canonical service names: `gateway`, `provider-runtime`, `platform-workspace`, `embd` (logical name "embedding"), `ocr`, `laya`, `tei`, `qdrant`, `postgres`, `valkey`, `migrate`, `frontend`. Retired names/aliases (`gateway-python-legacy`, `gateway-py`, `runtime-py`, `platform-py`, `s1-gateway`, `gateway-rs`, `S2/S3/S4_BASE_URL`, host `8103`, `GATEWAY_FALLBACK_PORT`, `NEXT_PUBLIC_GATEWAY_URL`) are removed; see `docs/development/RUST_CUTOVER.md`.
- `platform-workspace` explicitly forces `PLATFORM_BASE_URL=""`, `WORKSPACE_BASE_URL=""`, `PLATFORM_WORKSPACE_BASE_URL=""` in Compose `environment:` (defeating shared `.env`) so its platform/workspace clients use same-process fallbacks; `PROVIDER_RUNTIME_BASE_URL` is pinned `http://provider-runtime:8000` for canonical cross-process provider execution (outside Compose, boot refuses without that URL unless explicit `PROVIDER_RUNTIME_ALLOW_EMBEDDED=true`, tests/offline only; the canonical client fails closed too). Internal service-identity allowlists are compile-time constants; `INTERNAL_ALLOWED_SERVICES`/`PROVIDER_RUNTIME_ALLOWED_IDENTITIES` env vars never widen or replace them.
- `gateway` pins `PLATFORM_BASE_URL`, `WORKSPACE_BASE_URL`, `PROVIDER_RUNTIME_BASE_URL`, legacy `SPEND_SNAPSHOT_URL` (retained/validated; spend uses canonical `/internal/v1/accounting/snapshot`), and Valkey coordinates explicitly in compose.
- `provider-runtime` requires `PLATFORM_BASE_URL` (compose defaults to `http://platform-workspace:8000`) for credential resolve/redeem; it depends only on Valkey healthy and has no ml/DB/Qdrant clients.
- All Python deployables share one backend image and bind-mount `./backend:/app` in dev. Rebuild only after dependency/Dockerfile changes.

## Public edge route ownership (dual-edge split)

The current topology has two authoritative public API edges, intentionally split during gateway cutover:

- **Public LLM chat edge — Rust `gateway` (`:8101`):** authoritative for `/v1/chat/completions`, `/v1/responses`, `/v1/messages`, `/v1/models`, `/v1/me`, `/health*`, and non-stream `/api/v1/gateway/chat`. Media routes (`/v1/images/generations`, `/v1/images/edits`, `/v1/videos/generations`) return 422 `not_implemented` on Rust by design. There is no Python public LLM chat gateway.
- **Public media API edge — `platform-workspace` (`:8000`):** authoritative for `/v1/images/generations`, `/v1/images/edits`, `/v1/videos/generations` (`api/public_gateway/router.py`), with its own API-key authentication (direct PostgreSQL), policy/IP/model checks, guardrail pre, Valkey idempotency, canonical accounting reserve/finalize, and canonical provider-runtime invoke. It also serves `POST /v1/agents/{agent_id}/invoke` (platform-origin-only, `api/agent_runs/router.py`, queued 202; the Rust edge has no such route and none is planned), public share/legal/intake routes, and in-app streaming endpoints (`/api/v1/gateway/stream*`, generation cancel/status/by-client), chat attachments, and chat key/model pickers.

Both public edges share canonical `provider-runtime` execution and canonical PostgreSQL accounting (`usage_ledger` + `budget_holds`), but run separate policy/guardrail/idempotency pipelines. **Policy-drift risk and cross-edge contract-test ownership** are documented architectural limitations/roadmap follow-ups (`TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md` §13.3/§14.1, `../reference/roadmap.md`). Frontend app traffic uses `apiBase()` only (`:8000`); external SDK docs point chat at `:8101/v1` and media at `:8000/v1`.

## Image and resource posture

Compose declares memory/CPU backstops per service (e.g. postgres 2g/2c, valkey 512m/1c, qdrant 4g/2c, embd/tei/ocr 2g/2c, laya 4g/2c, gateway 2g/2c, platform-workspace/provider-runtime 4g/2c, frontend 2g/2c, migrate 2g/1c). These are guardrails rather than measured production sizing; aggregate host sizing is unspecified. Images are dev-grade (backend dev dependency group + `--reload` in Dockerfile CMD when used directly; frontend dev server; embd/ocr run as root; Rust gateway is multi-stage non-root). See [`../operations/docker-and-services.md`](../operations/docker-and-services.md) and [`../operations/deployment-readiness.md`](../operations/deployment-readiness.md).

## Mermaid source note

The illustrative diagram above reflects network reachability; authoritative port and environment behavior is defined in `docker-compose.yml` and `.env.example`. See [`diagrams/README.md`](diagrams/README.md) and [`TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md`](TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md) for the full diagram catalog.
