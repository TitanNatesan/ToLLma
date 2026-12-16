# Service Ports and Network Map

All published host ports bind to `127.0.0.1` (loopback). Container ports are fixed; host ports are configurable via `.env` (`.env.example` defaults shown). Compose has **12 service definitions: 11 long-running + one-shot `migrate`**. See `docker-compose.yml` and [`../operations/docker-and-services.md`](../operations/docker-and-services.md) for full details.

| Service | Host port (default) | Container port | Internal DNS | Networks | Purpose |
|---|---|---|---|---|---|
| `frontend` | `FRONTEND_PORT` = 3000 (no compose fallback) | 3000 | `frontend:3000` | edge | Next.js UI (all browser calls use `apiBase()` to platform `:8000`) |
| `platform-workspace` | `BACKEND_PORT` = 8000 | 8000 | `platform-workspace:8000` | edge, app-data, ml | Platform + workspace API, canonical accounting, **authoritative public media API edge** (`/v1/images/*`, `/v1/videos/generations`), in-app streaming/attachments, internal seams, schedulers + single durable worker; health `/health`, `/health/live` alias, `/health/ready`, `/health/cache` |
| `gateway` (Rust) | `GATEWAY_PORT` = 8101 | 8000 | `gateway:8000` | edge, app-data | **Authoritative public LLM chat edge** `/v1/*` (chat/responses/messages/models/me; media 422 stubs; `/api/v1/gateway/chat`) |
| `provider-runtime` | `RUNTIME_PORT` = 8102 | 8000 | `provider-runtime:8000` | edge, app-data | Canonical provider invoke (10 endpoints) + probe; no ml network |
| `laya` | 8001 | 8001 | `laya:8001` | ml | Guardrail evaluator (loopback debug port); `/ready` 200/503 real readiness |
| `postgres` | `POSTGRES_PORT` = 5432 (no compose fallback) | 5432 | `postgres:5432` | app-data | PostgreSQL 17 (101 tables, head `p4a_async_runtime`) |
| `valkey` | `VALKEY_PORT` = 6379 (no compose fallback) | 6379 | `valkey:6379` | app-data | Valkey 8 (operational/session/cache only; no money authority) |
| `qdrant` | none | 6333 | `qdrant:6333` | app-data | Vector search (KB + memory collections) |
| `embd` | none | 8002 | `embd:8002` | ml | Embedding service |
| `tei` | none | 80 | `tei:80` | ml | TEI text embeddings behind embd |
| `ocr` | none | 8003 | `ocr:8003` | ml | PaddleOCR extraction |
| `migrate` | none | — | — | app-data | One-shot Alembic upgrade heads |

Host ports for `platform-workspace`/`provider-runtime`/`gateway` all map container port 8000 to distinct loopback host ports (8000/8102/8101). There is no `gateway-python-legacy` service, port `8103`, `GATEWAY_FALLBACK_PORT`, or network aliases (`gateway-py`/`runtime-py`/`platform-py` removed). Two public API edges are intentional: Rust `gateway` (`:8101`) authoritative public LLM chat, and `platform-workspace` (`:8000`) authoritative public media API with its own policy pipeline (shared canonical runtime/accounting; drift risk tracked). Frontend SSR `BACKEND_URL` defaults to `http://platform-workspace:8000`; browser URL uses host-mapped `http://localhost:8000` for all app calls including in-app streaming, attachments, pickers and public media. External SDK docs use `http://localhost:8101/v1` for chat and `http://localhost:8000/v1` for media.

Internal service base URLs use compose DNS: platform pins `PROVIDER_RUNTIME_BASE_URL=http://provider-runtime:8000` and forces `PLATFORM_BASE_URL=""`, `WORKSPACE_BASE_URL=""`, `PLATFORM_WORKSPACE_BASE_URL=""`; `provider-runtime` defaults `PLATFORM_BASE_URL=http://platform-workspace:8000`; `gateway` pins platform/workspace/runtime URLs and legacy `SPEND_SNAPSHOT_URL` (spend reads use canonical `/internal/v1/accounting/snapshot`).

Networks: `edge` = frontend, gateway, provider-runtime, platform-workspace; `app-data` = postgres, migrate, gateway, provider-runtime, platform-workspace, qdrant, valkey; `ml` = platform-workspace, embd, tei, ocr, laya.
