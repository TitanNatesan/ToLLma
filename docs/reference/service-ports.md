# Service Ports and Network Map

All published host ports bind to `127.0.0.1` (loopback). Container ports are fixed; host ports are configurable via `.env` (`.env.example` defaults shown). See `docker-compose.yml` and [`../operations/docker-and-services.md`](../operations/docker-and-services.md) for full details.

| Service | Host port (default) | Container port | Internal DNS | Networks | Purpose |
|---|---|---|---|---|---|
| `frontend` | `FRONTEND_PORT` = 3000 | 3000 | `frontend:3000` | edge | Next.js UI |
| `platform-workspace` | `BACKEND_PORT` = 8000 | 8000 | `platform-workspace:8000` | edge, app-data, ml | Platform + workspace API, internal seams, background owners |
| `gateway` (Rust) | `GATEWAY_PORT` = 8101 | 8000 | `gateway:8000` | edge, app-data | Live edge `/v1/*` (chat-first) |
| `provider-runtime` | `RUNTIME_PORT` = 8102 | 8000 | `provider-runtime:8000` | edge, app-data, ml | Internal provider invoke/probe |
| `gateway-python-legacy` | `GATEWAY_FALLBACK_PORT` = 8103 | 8000 | `gateway-python-legacy:8000` (alias `gateway-py`) | edge, app-data, ml | Python fallback/full edge + in-app streaming |
| `laya` | 8001 | 8001 | `laya:8001` | ml | Guardrail evaluator (loopback debug port) |
| `postgres` | `POSTGRES_PORT` = 5432 | 5432 | `postgres:5432` | app-data | PostgreSQL 17 |
| `valkey` | `VALKEY_PORT` = 6379 | 6379 | `valkey:6379` | app-data | Valkey 8 |
| `qdrant` | none | 6333 | `qdrant:6333` | app-data | Vector search |
| `embd` | none | 8002 | `embd:8002` | ml | Embedding service |
| `tei` | none | 80 | `tei:80` | ml | TEI text embeddings behind embd |
| `ocr` | none | 8003 | `ocr:8003` | ml | PaddleOCR extraction |
| `migrate` | none | — | — | app-data | One-shot Alembic upgrade |

Host ports for `platform-workspace`/`provider-runtime`/`gateway-python-legacy`/`gateway` all map container port 8000 to distinct loopback host ports (8000/8102/8103/8101). `gateway-python-legacy` and `provider-runtime` also have aliases `gateway-py`/`runtime-py`; `platform-workspace` alias `platform-py`. Frontend SSR `BACKEND_URL` defaults to `http://platform-workspace:8000`; browser URL uses host-mapped `http://localhost:8000` (platform) / `http://localhost:8103` (stateless gateway helper default).

`SPEND_SNAPSHOT_URL` compose pin: `http://platform-workspace:8000/internal/v1/spend-snapshot`. Internal service base URLs use compose DNS (`http://provider-runtime:8000`, `http://platform-workspace:8000` for both `PLATFORM_BASE_URL` and `WORKSPACE_BASE_URL`).

Networks: `edge` = host-facing entrypoints; `app-data` = postgres/valkey/qdrant + app clients; `ml` = embd/tei/ocr/laya + app clients.
