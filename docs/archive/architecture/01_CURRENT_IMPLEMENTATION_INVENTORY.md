# §3.1–§3.5 Current Implementation Inventory (Stage A)

Source-verified against the repo on 2026-12-13. Every row was checked against
live files (compose, Dockerfiles, `apps/*/main.py` mounts, `api/*/router.py`
prefixes, `rust/gateway/src/routes.rs::app()`, `models/*.py` `__tablename__`
grep, alembic chain, `services/cache/keys.py`, `qdrant_store.py`, manifests,
`.github/workflows/*`). Status legend: **Implemented** (live, exercised),
**Partial** (exists, gaps), **Profile-gated** (compose profile, off by default),
**Planned** (code stub, no writers/callers), **Unverified** (claimed, not probed here).

## §3.1 Service table (14 compose services + landing static export)

`migrate` is a one-shot job, not a daemon — the "13" in the task brief counts
daemons; it is listed here for completeness.

| # | Name | Location | Language / Framework | Responsibility | Entry point | APIs | Dependencies | DB access | Cache access | Background work | Consumers | Deployment | Status | Tests | Duplication-hint | Recommendation-hint |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | postgres | compose `postgres`, image `postgres:17@sha256:97fb…` | — (datastore) | System of record (all ~100 tables) | :5432, net `app-data` | PG wire | none | — (is the DB) | — | vacuum/checkpoint | all Python deployables, gateway (health only) | compose, vol `postgres_data`, 2g/2cpu | Implemented | Unverified (infra) | — | none |
| 2 | valkey | compose `valkey`, image `valkey:8@sha256:3fbd…` | — (datastore) | Cache, auth sessions, locks, rate-limit | :6379 appendonly, net `app-data` | RESP | none | — | — (is the cache) | AOF persist | all Python deployables, gateway | compose, vol `valkey_data`, 512m/1cpu | Implemented | Unverified (infra) | — | none |
| 3 | qdrant | compose `qdrant`, image `qdrant:v1.12.4@sha256:241e…` | — (datastore) | KB vector search, per-model collections | :6333 internal-only (no host port), net `app-data` | REST `:6333/collections/*` | none | — | — | — | platform-workspace | compose, vol `qdrant_data`, 4g/2cpu | Implemented | Unverified (infra) | — | none |
| 4 | backend (monolith) | `backend/`, image build `backend/Dockerfile` target `dev` | Python ≥3.12 / FastAPI+uvicorn | Legacy all-in-one app (`tollms.main`); superseded by split deployables — **DELETED per R-1 COMPLETE** (`src/tollms/main.py` deleted, compose service removed; sole `:8000` holder is platform-workspace; recover via git history if ever needed) | `src/tollms/main.py` (deleted), `:8000` host `${BACKEND_PORT}` (released) | ALL routers (§3.3 B1–B3) (retired) | postgres, valkey, qdrant, embd, ocr | wrote all tables (retired) | full keyspace §3.4 (retired) | schedulers + outbox relay + KB ingest (legacy owner, retired) | — (no compose service; former `frontend` pair re-pointed at platform-workspace) | **deleted (R-1 COMPLETE, no profile)** | Retired | backend `tests/` ~207 files (pytest) | Duplicated platform-workspace mount-for-mount (retired) | Deleted; no rollback path in compose |
| 5 | migrate | compose `migrate`, same `backend` image | Python / alembic | One-shot `alembic upgrade heads` on fresh volumes | `command: [alembic, upgrade heads]` | — | postgres | schema DDL only | — | — (exits) | gated by `service_completed_successfully` (gateway-python-legacy + provider-runtime + platform-workspace + gateway) | compose `restart: "no"`, 2g/1cpu | Implemented | Unverified | — | none |
| 6 | platform-workspace | `backend/apps/platform_app/main.py` | Python / FastAPI+uvicorn | Platform routers (auth, orgs, keys, budgets, providers, models, governance, incidents, legal, privacy, security, settings, admin, analytics×2) + workspace routers (agents, runs, secrets, tools/MCP, memory, prompts, KB, conversations, messages, attachments, guardrails, evals, benchmarks, catalog, repository, request-logs, scores, search, shares, notifications, traces, exports + gateway-OWNED temp mounts) + `/internal/v1/*` seams | `apps.platform_app.main:create_app()`, `:8000` host `${BACKEND_PORT}` (sole holder, R-1 COMPLETE) | §3.3 B1 (public read paths), B3 (workspace, all), B4 (seams) | postgres, valkey, qdrant, embd, ocr, migrate | read+write all tables exc. runtime-owned none (owns ledger/outbox/KB/agent tables) | full keyspace exc. gateway active-state sweep (does NOT sweep) | schedulers + outbox relay + KB ingest (canonical owner) + promptlog queue | frontend (host dev), gateway-python-legacy, provider-runtime (same-process fallbacks pre-cutover) | compose (default profile), 4g/2cpu | Implemented | backend `tests/` (platform scopes: `s1_verify_platform*`, authz, money) | Overlapped monolith 1:1 by design (R-1 COMPLETE: monolith deleted) | Split workspace out per roadmap; remove gateway-OWNED temp mounts |
| 7 | gateway-python-legacy | `backend/apps/gateway_app/main.py` | Python / FastAPI+uvicorn | Fallback edge: key-auth provider API + in-app chat + session-upload mount | `apps.gateway_app.main:create_gateway_app()`, `:8000→8103` host `${GATEWAY_FALLBACK_PORT}` | `GET /health*`, `/v1/*` (public_gateway), `/api/v1/gateway/*` + `/api/v1/chat/*` (gateway), `/api/v1/chat/attachments` | postgres, valkey, qdrant, embd, ocr, migrate | reads (keys, providers, models, budgets, generations); writes generations, request_logs, outbox | generation active-state + key tombstones + provider/model caches | stale-generation sweep (`QUEUED/RUNNING→FAILED`) + promptlog queue only (NO schedulers) | external API clients, frontend chat | compose (default, no profile), 4g/2cpu | Implemented | `tests/public_gateway/*`, `gateway_seams/*` | B1 surface duplicated in Rust (live) | Keep as fallback through burn-in; retire per R-4 |
| 8 | provider-runtime | `backend/apps/runtime_app/{main,routers/credentials,wiring}.py` | Python / FastAPI+uvicorn | Versioned internal provider execution (invoke + probe), Bearer `INTERNAL_SERVICE_TOKEN` | `apps.runtime_app.main:create_app()`, `:8000→8102` host `${RUNTIME_PORT}` | `POST /internal/v1/invoke`, `POST /internal/v1/probe`, `GET /health/live`, `GET /health/ready` (Valkey reports `bypass`, never 503) | valkey (best-effort) | none post-cutover (today: borrows `SessionLocal` for platform-owned provider-row read only) | probe-result caching only | none (no schedulers, no engine, no generation state) | gateway-python-legacy, gateway, platform-workspace (same-process fallbacks) | compose (default), 4g/2cpu | Implemented | `tests/runtime_contract/*` | Credential-broker logic mirrored in Rust `providers.rs` (parity pair, not live duplication) | Delete same-process fallbacks at cutover → zero DB connections |
| 9 | gateway (Rust live edge) | `rust/gateway/src/{main,routes,lib}.rs` | Rust / axum 0.8.9 + tokio full | Live edge: authenticate→resolve→policy→reserve→runtime-invoke→costing→ledger→settle/refund | `routes::app()` (`main.rs` binds `BIND_ADDR`), `:8000→8101` host `${GATEWAY_PORT:-8101}` | `GET /health{,/live,/ready,/cache}`, `POST /v1/chat/completions` (+`stream:true` SSE), `POST /v1/responses`, `POST /v1/messages`, `POST /api/v1/gateway/chat`, `GET /v1/me`, `GET /v1/models`, images/video→422 | postgres (health), valkey (required), migrate, platform-workspace + provider-runtime (healthy) | none (all persistence via HTTP seams: broker/catalog/ledger/spend) | Valkey via `store::Cache` (idempotency, limits, key ctx) | none | external API clients + fallback comparison traffic (loopback-only port) | compose default (no profile; bare `up -d` starts it), 2g/2cpu | Implemented (chat-first; images/video 422 by design; fail-closed on `SERVICE_JWT_SECRET`) | `rust/gateway/tests/*.rs` ×8 (api, sse_*, costing_oracle, differential, hold_lifecycle, valkey_faults, prod_config) | B1+B4 intentionally mirrored vs Python (parity harness: `differential.rs`) | Keep as live edge; retire Python B1 per R-4 after burn-in |
| 10 | embd | `embd/src/` | Python / FastAPI+uvicorn + sentence-transformers 6.2.0 (+TEI sidecar) | Self-hosted embeddings; model-agnostic hub (`/models` vol) | `:8002` internal-only (no host port), net `ml` | `POST /embed`, `GET /health`, `GET /ready` (503 until model loaded) | TEI (optional, `EMBD_TEXT_BACKEND=auto`), HF hub (first download) | none | none (stateless; callers cache) | model load at boot | all Python deployables (`EMBEDDING_BASE_URL=http://embd:8002`) | compose, vol `embd_model_cache`, 2g/2cpu | Implemented | `embd/tests/` | TEI serves same `bge-small` snapshot (fallback pair, not duplication) | none |
| 11 | tei | image `ghcr.io/huggingface/text-embeddings-inference:cpu-1.10.1@sha256:6575…` | Rust (upstream TEI) / — | Fast CPU embeddings for BERT-compatible models only | `:80` internal-only (`EMBD_TEI_URL=http://tei:80`), net `ml` | TEI inference API | `embd_model_cache:/data:ro` snapshot | none | none | — | embd only | compose (crash-loops until embd populates cache — expected), 2g/2cpu | Implemented | Unverified (upstream image; covered via embd fallback tests) | Same weights as embd ST path (perf pair) | none |
| 12 | ocr | `ocr/src/` | Python / FastAPI + PaddleOCR 3.7.0 (PP-OCRv5 det+rec, CPU, 2 threads) | Local OCR for KB ingest pages (~6–11 s/page, RSS ~630 MB) | `:8003` internal-only (no host port), net `ml` | `POST /ocr`, `GET /health`, `GET /ready` (503 until `OCR_CAPABILITY_CONFIRMED=true`) | named vol `ocr-model-cache` | none | none | warmup extraction at boot | platform-workspace KB ingest (degrades gracefully: job→failed) | compose, vol `ocr-model-cache`, 2g/2cpu | Partial (capability-gated: ships `OCR_CAPABILITY_CONFIRMED=false` in `.env.example`; dependents never gate on it) | `ocr/tests/` | — | Flip capability flag once extraction verified in env |
| 13 | laya | `laya/{app,config,engine,mapping}.py` | Python / FastAPI + `laya==0.4.22`, torch CPU | Model server (checkpoint cache `/app/.cache`, no env_file by design — image defaults) | `:8001` loopback host port (debug affordance), net `ml` | `GET /health`, `GET /ready` (model_loaded), inference paths (see `laya/app.py`) | vol `laya_model_cache` | none | none | checkpoint load (minutes; 120 s start period) | Python deployables via `LAYA_URL` | compose, vol `laya_model_cache`, 4g/2cpu | Implemented | `laya/tests/` | — | none |
| 14 | frontend (compose) | `frontend/` | TypeScript / Next 16.5.1 + React 19.2.8 + zustand | Pinned-image dev server (compose UI; day-to-day is host `next dev :3000`) | `:3000` host `${FRONTEND_PORT}`, `BACKEND_URL=http://platform-workspace:8000` (R-1 cutover) | — (client; SSR via `BACKEND_URL`, browser via `NEXT_PUBLIC_API_URL`) | `platform-workspace` healthy (no profile) | — (via BFF/API) | — | — | developers (fallback UI) | compose default (no profile), 2g/2cpu | Implemented | vitest (94 `*.test.*`) + Playwright e2e (`frontend/e2e/*.spec.ts`, `workers:1 retries:0`) | Duplicates host dev server by design | R-1 COMPLETE: compose pair re-pointed at `platform-workspace:8000` |
| 15 | landing | `landing/` | TypeScript / Next 16.3.5 + React 19.2.8 + animejs/gsap | Static marketing export for GitHub Pages (no backend calls) | `next build` static `out/` | none | none | none | none | `sync:providers` script (dev-only model list sync) | public web | GitHub Pages (`deploy-pages.yml`), NOT compose | Implemented | `tsc --noEmit` (lint script) | Next/React skew vs frontend (16.3.5 vs 16.5.1 — patch skew, not duplication) | Align Next versions when convenient; no behavior impact |

Network map (verified `docker-compose.yml` `networks:`): `edge` = host-facing
entrypoints (frontend, gateways, platform-workspace, provider-runtime);
`app-data` = postgres/valkey/qdrant + app clients; `ml` = embd/tei/ocr/laya +
app clients. Every service joins only the networks it needs.

```mermaid
flowchart LR
  FE[frontend/host next dev] --> PW[platform-workspace :8000]
  FE --> GW[gateway :8101 live]
  FE --> GWPY[gateway-python-legacy :8103 fallback]
  GW --> RT[provider-runtime :8102]
  GW --> PW
  GWPY --> RT
  GWPY --> PW
  PW --> PG[(postgres)] & VK[(valkey)] & QD[(qdrant)]
  GWPY --> PG & VK & QD
  PW --> EMBD[embd :8002] & OCR[ocr :8003]
  EMBD --> TEI[tei :80]
  PW --> LAYA[laya :8001]
```

## §3.2 Feature ownership matrix

Owner = router file under `backend/src/tollms/api/<area>/router.py` (prefix in
brackets). Frontend presence checked under `frontend/src/app/**`.

| # | Feature | Owner (prefix) | Mounts (P=platform-workspace, G=gateway-py, R=rust) | Frontend UI | Status | Duplication / overlap |
|---|---|---|---|---|---|---|
| 1 | auth (session cookies, OAuth, verify, reset, API-key sessions) | `auth` (`/auth`) | P | login, signup, verify, invite | Implemented | — |
| 2 | orgs + subdomains/teams/members/invites | `orgs` (`/api/v1/orgs` + submodules teams/members/overview/permissions/providers/keys/budgets) | P | organizations | Implemented | orgs/keys + keys/router overlap on key mgmt (hint) |
| 3 | api keys (issue/rotate/revoke, policies, IP rules, model perms) | `keys` (`/api/v1/keys`) + `internal.py` seam | P | api-keys | Implemented | see #2; tombstone cache `tollma:keytomb:*` |
| 4 | budgets/pools/holds/events | `budgets` (`/api/v1/budgets`) + `internal.py` seam | P | (via api-keys/providers) | Implemented | — |
| 5 | providers personal+org (CRUD, policies, connection templates) | `providers` (`/api/v1/providers`) + `internal.py` + `organization_service.py` | P | providers (+wizard) | Implemented | provider-policy reads duplicated: governance `provider-policies` vs providers policies (hint) |
| 6 | models (user model rows) | `models` (`/api/v1/models`) | P | providers drawers | Implemented | **Triple truth**: `models` (user rows) vs `catalog` (provider catalog) vs `repository` (synced index) — see §3.4 pair D1 |
| 7 | catalog | `catalog` (`/api/v1/catalog`) | P | providers | Implemented | see D1 |
| 8 | model repository (sync runs, canonical, lookup, map) | `repository` (`/api/v1/model-repository`) + `internal.py` | P | Partial (15 fe refs; sync admin) | Implemented | see D1; 15 fe refs found — NOT unexposed |
| 9 | public gateway (B1: key-auth OpenAI/Anthropic/Responses shapes, images/video) | `public_gateway` (`/v1`) | P(temp)+G+R | — (external API) | Implemented (Python), Partial (Rust: images/video→422) | B1 mirrored P/G/R by cutover design |
| 10 | in-app chat + streaming + health | `gateway` (`/api/v1/gateway`) + `chat_router` (`/api/v1/chat`) | P(temp)+G+R(`POST /api/v1/gateway/chat` non-stream JSON only) | chat (`c/`, components/chat) | Implemented | Rust lacks stream endpoints (only-Python, §3.3) |
| 11 | attachments (session-upload at edge) | `attachments` (`/api/v1/chat/attachments`) | P+G | chat composer | Implemented | — |
| 12 | conversations (+compaction internal) | `conversations` (`/api/v1/conversations`) + `internal.py` | P | chat | Implemented | usage-totals cache `tollma:conversation:usage:*` mirrors DB aggregates (hint) |
| 13 | messages + versions | `messages` (`/api/v1/messages`) | P | chat | Implemented | — |
| 14 | prompt-logs + records + settings | `prompt_logging` (`/api/v1/prompt-logs`) | P | prompt-logs | Implemented | — |
| 15 | scores | `scores` (`/api/v1/scores`) | P | Partial (5 fe refs) | Implemented | NOT unexposed (5 refs) |
| 16 | traces + spans | `traces` (`/api/v1/traces`) | P | traces | Implemented | — |
| 17 | analytics (user-facing) | `analytics` (`/api/v1/analytics`: range/summary/timeseries/breakdown/models/heatmap/performance) | P | analytics | Implemented | **Double namespace**: `analytics` vs `analytics_api` (`/api/analytics`: platform/api-keys) — pair D2 |
| 18 | analytics_api (platform + api-keys) | `analytics_api` (`/api/analytics`) | P | analytics-settings spec | Implemented | see D2 |
| 19 | admin | `admin` (`/api/admin`) | P | admin | Implemented | — |
| 20 | governance (provider-policies, abuse-reports) | `governance` (`/api/v1/governance`) | P | trust | Implemented | **Overlap**: governance abuse-reports/incidents vs `incidents` compliance cases — pair D3; provider-policies vs providers policies — pair D4 |
| 21 | incidents + legal-requests + subprocessors + vulnerability/complaint/legal-contact reports | `incidents` (absolute paths `/api/v1/incidents/*`, `/api/v1/subprocessors`, `/api/admin/compliance/*`) | P | trust/legal | Implemented | see D3 |
| 22 | legal (documents, acceptances, requests) | `legal` (`/api/v1/legal`) | P | legal | Implemented | legal-requests appear in BOTH legal router and incidents compliance cases (hint) |
| 23 | privacy (consent, DSR, retention) | `privacy` (`/api/v1/privacy`) | P | trust/verify | Implemented | — |
| 24 | security (audit, vulnerability reports) | `security` (`/api/v1/security`) | P | trust | Implemented | vuln-reports here vs incidents vulnerability-reports endpoint (hint, D3-family) |
| 25 | guardrails (policies, rules, triggers, assignments) | `guardrails` (`/api/v1/guardrails`) | P | guardrails | Implemented | guardrail-evaluator-configs live under `evals/internal.py` seam, not guardrails (hint) |
| 26 | evals (datasets, items, runs, attempts) | `evals` (`/api/v1/evals`) + `internal.py` (guardrail seam) | P | evals | Implemented | see #25 |
| 27 | KB (kbs, documents, jobs, ingest worker, retrieval probe, purge, migrations) | `kb` (`/api/v1/kb`) | P | knowledge | Implemented | — |
| 28 | agents + versions + steps + grants + tool-bindings + kb-bindings + guardrail-bindings | `agents` (`/api/v1/agents`) | P | agents | Implemented | — |
| 29 | agent_runs (+approvals: triple-approval chain) | `agent_runs` (no prefix — absolute paths in file, tag `agent-runs`) | P | agents | Implemented | approvals span agents-service + tools-service + runs-service (triple-approval, pair D5) |
| 30 | secrets + versions + access-events (credential KEK) | `agents.secrets_router` (`/api/v1/secrets`) | P | (via agents) | Implemented | — |
| 31 | tools + credentials + invocations | `tools.router` (`/api/v1/tools`) | P | tools | Implemented | tool-invocation approvals vs agent approvals (D5 family) |
| 32 | MCP servers | `tools.mcp_router` (`/api/v1/mcp-servers`) | P | tools | Implemented | registry logic in `services/tools/{registry,mcp,approvals,security}.py` shared by both routers (shared-service, not duplication) |
| 33 | memory (facts + embeddings) | `memory` (`/api/v1/memory`) | P | memory | Implemented | — |
| 34 | prompts (templates + versions + associations) + exec | `prompts` (`/api/v1/prompts`) | P | prompts | Implemented | — |
| 35 | exports (+events) | `exports` (`/api/v1/exports`) | P | (download headers exposed via CORS `Content-Disposition`) | Implemented | — |
| 36 | search (+groups) | `search` (`/api/v1/search`) | P | (chat search; `tollma:search:*` cache) | Implemented | conversation_search_index table mirrors messages (FTS pair D6) |
| 37 | notifications | `notifications` (`/api/v1/notifications`) | P | notifications (11 fe refs) | Implemented | NOT unexposed |
| 38 | shares (+lookup cache `tollma:share:*`) | `shares` (`/api/v1/shares`) | P | share | Implemented | NOT unexposed (9 refs) |
| 39 | benchmarks + runs | `benchmarks` (`/api/v1/benchmarks`) | P | Partial (`BenchmarksDrawer`, `ChatHeader` refs — 6 fe refs) | Implemented | NOT unexposed (drawer exists) |
| 40 | embedding-models | `embedding_models` (`/api/v1/embedding-models`) | P | settings→embeddings section | Implemented | embedding-models (metadata rows) vs embedding-service (live sidecar proxy) — pair D7 |
| 41 | embedding-service (live proxy to embd/TEI) | `embedding_service` (`/api/v1/embedding-service`) | P | settings→`EmbeddingServiceSection` | Implemented | see D7 |
| 42 | settings (org settings + key overrides/targets) | `settings` (`/api/v1/settings`) | P | settings | Implemented | `tollma:org:settings:*` cache mirrors DB (hint) |
| 43 | health (liveness/ready/cache) | `health` (no prefix: `/health`, `/health/ready`, `/health/cache`) | P+G (+R own impl, +runtime own impl) | health | Implemented | 4 implementations (Python shared router ×3 mounts + Rust native + runtime inline) — parity pair, not drift (ready semantics differ by design: runtime reports Valkey `bypass`) |
| 44 | runtime invoke/probe (internal) | `apps.runtime_app.routers.{invoke,probe}` (`/internal/v1/invoke`, `/internal/v1/probe`) | runtime only | — (internal) | Implemented | adapter factory `default_adapter_factory` vs gateway adapters ×4 (openai/anthropic/gemini/bedrock) — pair D8 |
| 45 | request-logs / ledger (usage + spend) | `request_logs` (`/api/v1/request-logs`) + `internal.py` ledger seam | P | (via analytics/api-keys) | Implemented | ledger-append path: Python `api_logs.py` vs Rust `LedgerSink` (parity pair) |

No feature in the brief's list is UI-unexposed: every "suspect"
(benchmarks 6 refs, scores 5, shares 9, notifications 11, repository 15) has
frontend references verified by grep. `analytics_api` has 0 `frontend/src`
hits but is covered by the `analytics-settings` Playwright spec — keep.

## §3.3 API inventory + parity

### B1 — Public edge, mirrored Python↔Rust (parity target)

| Python (`public_gateway`, prefix `/v1`) | Rust (`routes::app()`) | Parity |
|---|---|---|
| `POST /v1/chat/completions` (+SSE `stream:true`, `data: [DONE]`) | `POST /v1/chat/completions` (+SSE 3 formats) | Implemented both; byte-compat harness `differential.rs` |
| `POST /v1/responses` | `POST /v1/responses` | Implemented both |
| `POST /v1/messages` | `POST /v1/messages` | Implemented both |
| `GET /v1/me`, `GET /v1/models` | `GET /v1/me`, `GET /v1/models` | Implemented both |
| `POST /v1/images/generations`, `/v1/images/edits`, `POST /v1/videos/generations` | same paths → 422 `not_implemented` | Partial (Rust: chat-first scope ruling in `routes.rs` docs) |

### B2 — Streaming + health: asymmetric by design

Only-in-Python (no Rust equivalent): `POST /api/v1/gateway/chat`,
`POST /api/v1/gateway/stream` (SSE start), `GET /api/v1/gateway/stream/{id}`
(reattach), `GET /api/v1/gateway/generations/*` (cancel/by-client/get),
`POST /api/v1/chat/*` session chat shape. Only-in-Rust: `GET /health/live`
(Python has `/health` liveness instead — same role, different path),
`GET /health/cache` exists in BOTH (Python `health/router.py:113`, Rust
`routes.rs:3495`). Rust folded-SSE: `StreamFormatter`/`StreamFormat::{Openai,
Anthropic, Responses}` (`sse.rs:436-475`) vs Python per-shape emitters
(`public_gateway/_shared.py:1327-1348`, gateway `stream_service.py`).

### B3 — Workspace surface: only-in-Python (no Rust port planned)

All §3.2 #12–#42 except B1/B2: conversations, messages, attachments,
prompt-logs, scores, traces, analytics×2, admin, governance, incidents, legal,
privacy, security, settings, guardrails, evals, KB, agents, runs, secrets,
tools, MCP, memory, prompts, exports, search, shares, notifications,
benchmarks, models, catalog, repository, request-logs, embedding-models,
embedding-service, keys, budgets, orgs, providers. Mounted on
platform-workspace (+monolith legacy).

### B4 — Internal seams (`/internal/v1/*`, `INTERNAL_SERVICE_TOKEN` Bearer)

| Seam | Producer | Consumer | Status |
|---|---|---|---|
| `POST /internal/v1/invoke` | provider-runtime | gateways (py+Rust), platform fallback | Implemented |
| `POST /internal/v1/probe` | provider-runtime | gateways, platform validate | Implemented |
| `keys/internal.py` (key resolve + material) | platform-workspace | gateways, runtime (BE-09 read) | Implemented |
| `budgets/internal.py` (holds settle/refund) | platform-workspace | gateways | Implemented |
| `providers/internal.py` (credential broker) | platform-workspace | runtime, gateways | Implemented |
| `repository/internal.py` (model match) | platform-workspace | gateways | Implemented |
| `request_logs/internal.py` (ledger-append) | platform-workspace | gateways, Rust `LedgerSink` | Implemented |
| `evals/internal.py` (guardrail eval) | platform-workspace | gateways, Rust `RemoteEvaluator` | Implemented |
| `conversations/internal.py` (compaction/summarize) | platform-workspace | gateway chat | Implemented |

### B5 — Parity summary

B1 chat/responses/messages/me/models: dual-implemented, differential-tested.
B1 images/video: Python-only behavior, Rust 422. B2 streaming: Python-only.
Health: equivalent coverage, paths differ (`/health` vs `/health/live`).
B3: Python-only, no Rust scope. B4: contract-tested
(`tests/runtime_contract/*`, `tests/gateway_seams/*`, `s1_verify_*`).

### 6 unused-suspect endpoints (checked, verdict: keep — all reachable)

1. `GET /api/analytics/*` (`analytics_api`) — 0 `frontend/src` hits but
   exercised by `analytics-settings.spec.ts` → Implemented.
2. `GET /api/v1/benchmarks/*` — `BenchmarksDrawer.tsx` + `ChatHeader.tsx` → Implemented.
3. `GET /api/v1/scores/*` — 5 fe refs → Implemented.
4. `GET /api/v1/shares/*` — 9 fe refs → Implemented.
5. `GET /api/v1/notifications/*` — 11 fe refs → Implemented.
6. `GET /api/v1/model-repository/sync|map` — admin sync path, 15 fe refs → Implemented.

## §3.4 Data inventory

- **Tables**: **100** `__tablename__` values across **41** model files
  (`backend/src/tollms/models/*.py`), full list (alpha):
  `abuse_reports agent_approvals agent_grants agent_guardrail_bindings
  agent_kb_bindings agent_runs agent_steps agent_tool_bindings agent_versions
  api_key_ip_rules api_key_model_permissions api_key_policies api_keys
  api_request_logs attachments audit_logs benchmark_runs budget_events
  budget_holds budget_pools canonical_model complaints consent_records
  conversations conversation_search_index conversation_shares dsr_events
  dsr_requests embedding_models eval_datasets eval_items eval_runs export_events
  generation_runs guardrail_assignments guardrail_evaluator_configs
  guardrail_policies guardrail_rules guardrail_triggers incidents invitations
  kb_chunk_embeddings kb_chunks kb_documents kb_embedding_migrations
  kb_ingest_jobs key_routing_configs knowledge_bases legal_acceptances
  legal_documents legal_requests mcp_servers membership_permission_sets
  memberships memory_fact_embeddings memory_facts messages message_versions
  model_repository model_repository_sources model_repository_sync_runs models
  notifications organizations outbox_events password_reset_tokens
  permission_set_permissions permission_sets prompt_associations
  prompt_logging_key_overrides prompt_logging_key_targets prompt_logging_settings
  prompt_logs prompt_templates prompt_versions provider_catalog provider_policies
  providers purge_audit_log request_logs retention_policies routing_decisions
  scores secret_access_events secrets secret_versions security_audit spans
  subprocessors team_memberships team_permission_sets teams tool_credentials
  tool_invocations tools traces usage_daily_aggregates users vulnerability_reports`.
- **Migrations**: **20**-file linear chain, base `229b12f96076` (initial
  consolidated) → … → `38aa765cebc8` → `c41d7e2a9b03` → `c986cb801cce` →
  `routing_rel13` → `prompts_embd15` → `kb_phase4` → `agents_p5` → `memory_p6` →
  `memory_p6b_widen_checks` → `embd_owner_scope` → `262c5b5bc23a` →
  `07b886a5c52f` → `325e07fea96b` → `1cc5e1d21232` (S1-06 outbox) →
  `sec04_credential_kek` → `db03_budget_hold_run_fk` → `db05_budget_hold_request_id`
  → `db02_db11_missing_fk_indexes` → head **`db12_index_debt_close`**.
  Single head (linear, verified via `down_revision` walk).
- **Session/engine**: single `QueuePool` engine (`db/session.py:24-30`,
  sizing via `DB_POOL_SIZE/MAX_OVERFLOW/TIMEOUT/RECYCLE`); `get_db()`
  (`core/dependencies.py:29`) yields request sessions, **no commit inside**
  (callers own commit); `run_db_sync()` (`db/session.py:31`) offloads sync
  calls via `asyncio.to_thread` (no asyncpg installed). Background threads
  (outbox relay, KB ingest) open their own `SessionLocal`.
- **Auth sessions**: Valkey-only (`tollma:session:*` + per-user SET
  `tollma:sessions:*`); no DB session table. Abuse counters Valkey-only
  (`tollma:ratelimit:*`, `tollma:login_attempts:*` — sha256 digest, no PII).
- **Per-service write map**: platform-workspace + monolith write all tables;
  gateway-python-legacy writes generations/request_logs/outbox (+reads keys,
  providers, budgets); provider-runtime writes **none** (post-cutover; today
  only the platform-owned provider-row read borrows `SessionLocal`);
  gateway writes **none** (HTTP seams only); sidecars/landing write none.
- **Valkey keyspaces** (`services/cache/keys.py`, prefix `tollma:`):
  provider(+`_models`,`_validation`,`_revalidation`), model, repository
  (model/match/search), conversation(+messages, usage), generation(+by-conv),
  session/sessions/verify_email/oauth_state, ratelimit/login_attempts,
  analytics, search, share, keytomb, gateway(response, reserved no writers),
  usage/virtual_key/org-settings (reserved), metrics, **locks**:
  `LOCK_REPO_SYNC`, `LOCK_SCHEDULER`, `LOCK_OUTBOX_RELAY`, `LOCK_KB_INGEST`
  (+`provider_refresh_lock`). No Valkey Streams usage found (relay/ingest are
  in-process threads, not `XADD` consumers).
- **Qdrant**: per-model collections `<kind>__<model_key>` (`qdrant_store.py:36`,
  via `embedding_mappings.mapping.collection_name_for`); payload allowlist
  **exactly** `PAYLOAD_KEYS = (org_id, user_id, kb_id, doc_id, chunk_id,
  embedding_model_id)` (`qdrant_store.py:32`) — no text, no secrets; tenant
  check `check_payload()` enforces org/user scoping.
- **Filesystem/object**: attachments + KB originals under `STORAGE_DIR` /
  `LOCAL_STORAGE_PATH` (local FS, served only through owned endpoints;
  `config.py:194-198`); embd weights `/models` (`embd_model_cache`);
  TEI reads same vol `:ro`; OCR `/models` (`ocr-model-cache`); laya
  `/app/.cache`; purge backends (`kb/purge.py`) + `purge_audit_log` table.
- **Txn boundaries**: outbox append is same-transaction, **never commits —
  caller owns the commit** (`services/outbox/append.py:1`); `append_best_effort`
  commits only for post-commit branches (api_request_logs, holds).
  Money authority types `MONEY_TYPES = (usage.recorded, hold.settled,
  hold.refunded)` (`models/outbox.py:28`); one owner commit per request
  (MONEY-002 rule cited in `outbox.py:7`).
- **12 duplicate-truth pairs** (hint column only, no deletion proposed):
  D1 models×catalog×repository (triple); D2 `analytics`×`analytics_api`;
  D3 governance abuse-reports × incidents compliance cases (+security vuln
  reports, legal-requests in both legal+incidents); D4 provider-policies
  (governance) × providers policies; D5 approvals (agents×tools×runs);
  D6 `conversation_search_index` × messages FTS; D7 embedding-models ×
  embedding-service; D8 runtime adapter factory × gateway adapters;
  D9 `usage_daily_aggregates` × Valkey `usage_totals` × analytics rollups;
  D10 org key mgmt (orgs/keys) × keys router; D11 health impls ×4 (parity, not
  drift); D12 `provider_catalog` table × repository canonical models.

## §3.5 Dependency inventory

- **Rust** (`rust/gateway/Cargo.toml`, all `=`-pinned): tokio 1.54.1(full),
  axum 0.8.9, tower 0.5.3(full), reqwest 0.12.28 (json/stream/rustls, no
  default), serde 1.0.229, serde_json 1.0.157, rust_decimal 1.43.0, redis
  0.27.6, jsonwebtoken 9.3.1, anyhow 1.0.105, tracing 0.1.44,
  tracing-subscriber 0.3.23, uuid 1.29.3, regex 1.13.2, sha2 0.10.9, chrono
  0.4.45, futures 0.3.34, async-stream 0.3.6, async-trait 0.1.92.
- **Backend** (`backend/pyproject.toml`, lower-bounds + `uv.lock` 198 pkgs):
  fastapi≥0.115, uvicorn≥0.30, sqlalchemy≥2.0, alembic≥1.13, pydantic≥2.0,
  pydantic-settings≥2.0, psycopg[binary]≥3.1, cryptography≥42, pyjwt≥2.8,
  email-validator≥2.0, argon2-cffi≥23.0, httpx≥0.27, apscheduler≥3.10,
  redis≥5.0, boto3≥1.34, google-auth≥2.0, pypdf≥6.21.4<7, pypdfium2≥4.0,
  python-multipart≥0.0.18, fpdf2≥2.8, openpyxl≥3.1, pillow≥10.0, psutil≥6.0;
  dev: pytest≥8.0, fakeredis≥2.0, ruff≥0.17.7. **Suspect**: `uv.lock`
  un-scanned by CI (no lock-audit job — hint).
- **Frontend** (`frontend/package.json`): next **16.5.1**, react 19.2.8,
  zustand ^5.0.15, mermaid ^12.4.1, tailwind 4.x. **Suspect**: mermaid
  (^12.4.1) — verify a live import exists before keeping (hint).
- **Landing** (`landing/package.json`): next **16.3.5**, react 19.2.8,
  animejs ^4.5.0, gsap ^3.15.0, tailwind 4.3.3, TS 5.9.3. **Skew**: Next
  16.3.5 vs frontend 16.5.1 (minor skew, no behavior impact).
- **ML sidecars** (`==` pins, unpinned bases): embd (fastapi==0.162.2,
  uvicorn==0.54.0, numpy==2.5.4, st==6.2.0, transformers==5.22.2,
  qwen-vl-utils==0.0.14, hf-hub==2.4.0) base `python:3.12-slim` **unpinned**;
  ocr (paddleocr==3.7.0, paddlepaddle==3.3.1, paddlex==3.7.2, numpy==2.3.5)
  base unpinned; laya (`laya==0.4.22`, torch **unbounded** `>=2.4`,
  transformers `>=4.48.0`) base digest-pinned. Pinned bases: backend + laya
  (`python:3.12-slim@sha256:5b5f…`), frontend (`node:22-alpine@sha256:2dcb…`),
  postgres/valkey/qdrant/tei (digest). Compose digests used; Dockerfiles
  backend/frontend/rust use tag pins (rust: "digest pinning is a follow-up"
  comment in Dockerfile).
- **7 native blockers** (wheels / platform-sensitive): torch (laya, CPU index
  in Dockerfile), paddlepaddle+paddleocr+paddlex (ocr), pypdfium2 (backend),
  sentence-transformers+transformers (embd, large weights), psycopg[binary]
  (backend, binary ok). All Linux-x86_64 green; ARM/macOS needs re-validation.
- **Test map**: backend ~207 `tests/*.py` files (pytest, dirs: admin,
  analytics_api, boundary, gateway_seams, keys, public_gateway,
  runtime_contract, s1_outbox, s1_verify_*); frontend 94 `*.test.*` (vitest) +
  `frontend/e2e/*.spec.ts` (Playwright, serial `workers:1 retries:0`);
  rust 8 integration files (`rust/gateway/tests/*.rs`); embd/ocr/laya each
  carry `tests/`; landing `tsc --noEmit` only.
- **CI** (`.github/workflows/`): `ci.yml` jobs compose-config, `gateway`
  (Rust edge test/clippy/fmt; compose has no profiles — bare `up -d` starts
  both gateway edges),
  frontend, backend-tests (contents:read, no secrets, `.env.example`
  placeholders); `trust-security.yml` jobs gitleaks, semgrep, osv, trivy,
  license-check; `deploy-pages.yml` (landing → Pages).
- **Env surface** (names only, `.env.example` 361 lines — secrets redacted):
  PROJECT_*, ENVIRONMENT, DEBUG, FRONTEND_*, NEXT_PUBLIC_*, BACKEND_*,
  GATEWAY_PORT, RUNTIME_PORT, GATEWAY_FALLBACK_PORT, INTERNAL_SERVICE_TOKEN,
  SECRET_KEY, POSTGRES_*, BACKEND_CORS_ORIGINS, STORAGE_DIR, MAX_UPLOAD_MB,
  VALKEY_*, CACHE_ENABLED, LAYA_*, LOG_LEVEL, JWT_*, ACCESS/REFRESH/
  VERIFICATION_* tokens, GOOGLE_*, SMTP_*, AUTH_RATE_LIMIT_*, LOGIN_*,
  SESSION_*, PASSWORD_RESET_*, QDRANT_URL, EMBEDDING_* (+ OCR_*, EMBD_*,
  HF_TOKEN, PROVIDER_RUNTIME_*/PLATFORM_*/WORKSPACE_* URLs, DB pool tunables).

## Validation performed (read-only + fence sanity)

1. `grep -c APIRouter(prefix` + per-file prefix dump — all 40 prefixes listed.
2. `grep -h __tablename__ models/*.py | wc -l` → **100**; `ls models/*.py` → **41** files.
3. `down_revision` walk over `alembic/versions/*.py` → single linear chain,
   base `229b12f96076`, head `db12_index_debt_close`, **20** files.
4. `routes::app()` route list (`routes.rs:3491-3504`) vs Python prefixes — B1/B2 table.
5. `keys.py` full read — all keyspaces + 4 locks catalogued.
6. `qdrant_store.py:32-40` — `PAYLOAD_KEYS` + collection naming verified.
7. `frontend/src` grep for 6 suspects — all have refs (benchmarks 6, scores 5,
   shares 9, notifications 11, repository 15, analytics_api 0 + e2e spec).
8. `python3 -c` fence sanity + `git diff --check` on the new file (below).
