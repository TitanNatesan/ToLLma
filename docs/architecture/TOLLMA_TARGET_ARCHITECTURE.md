# ToLLma Target Architecture

- Date: 2026-12-08 · Branch: `rust-dev` · Lane: migration-reports (`general`)
- Method: direct file reads only. No mutating command was run. **VERIFIED** = read from code/compose in this lane; **UNKNOWN** = not verifiable from files.
- This document records and consolidates decisions already made. It does **not** re-decide them: the decision record is `docs/migration/architecture/ADR/ADR-01.md` … `ADR-15-s4-base-url-rename.md`, plus the audit set in `docs/architecture/audit/`. Code wins over prose on conflict.
- Companion: `docs/architecture/FINAL_CODEBASE_ARCHITECTURE_AUDIT.md` (current state).

## 1. Principles

1. **Strangle, never rewrite.** Each extraction is independently shippable and reversible (`docs/architecture/audit/MIGRATION_ROADMAP.md:3-4,55-58`).
2. **Four logical services, three deployables + sidecars.** S1 edge, S2 provider runtime, S3+S4 platform-workspace (`ADR-14.md:5`).
3. **Language follows the workload.** Rust only at the edge (`ADR-01.md:7`); adapters, platform and workspace stay Python (`ADR-09.md:6`; `docs/architecture/audit/RUST_VS_PYTHON_ASSESSMENT.md:109-121`).
4. **One owner per table; the edge never writes owner tables.** Ledger via synchronous append API, events only for derived views (`ADR-04.md:6`).
5. **Fail polarity is preserved exactly**, never relaxed during a split (`ADR-13.md:6`).
6. **REST+JSON first**; gRPC only on proven need (`ADR-05.md:6`). Deadline/cancel travel as headers (`ADR-06.md:6`).
7. **No new infrastructure without evidence**: Valkey Streams before NATS (`ADR-07.md:6`), no Kubernetes or mesh (`ADR-10.md:7`).
8. **Vector store stays Qdrant**, never pgvector (`docs/architecture/audit/TECH_STACK_RECOMMENDATION.md:54`).

## 2. Target architecture (ASCII)

```
                         ┌────────────────────────────────────────────────┐
  SDK / API-key clients ─┤ S1 gateway (Rust: Axum/Tokio/Tower/reqwest)    │  public /v1
  Next.js frontend ──────┤ today: gateway-python-legacy (FastAPI)         │  /api/v1/gateway, /api/v1/chat
                         └───────┬───────────────────────┬────────────────┘
                                 │                       │
                   POST /internal/v1/invoke      /internal/v1/{key-context, spend-snapshot,
                                 │                 ledger-append, guardrail-eval,
                                 ▼                 model-entry, summarize, ...}
                         ┌───────────────┐       ┌───────────────────────────────────┐
                         │ S2            │       │ S3 + S4                           │
                         │ provider-     │       │ platform-workspace (one           │
                         │ runtime (Py)  │       │ deployable; S3 platform +         │
                         │ adapters,     │       │ S4 workspace/intelligence)        │
                         │ translators,  │       │ APScheduler jobs + model sync     │
                         │ dispatch      │       └───┬───────────┬───────────┬───────┘
                         └──────┬────────┘           │           │           │
                                │                 postgres     valkey      qdrant
                                ▼                (schemas:    (key-prefix  (S4-owned
                         provider APIs            gateway/      ownership)   vectors)
                         (OpenAI-compatible,      platform/
                          Anthropic, Gemini/      workspace
                          Vertex, Bedrock)        target)
                                                     │
                              ┌──────────────────────┼──────────────────────┐
                              ▼                      ▼                      ▼
                         embd :8002             ocr :8003               laya :8001
                              │
                              ▼
                         tei :80 (pinned digest, internal only)
```

Monolith `backend` + compose `frontend` sit outside this diagram as the `monolith` rollback profile only (`docker-compose.yml:21-22,342-343`).

## 3. Request lifecycles

### 3.1 Public `/v1` chat (target)

```
client ──POST /v1/chat/completions──> S1 gateway
  S1: authenticate API key ──> S3 key-context (cached 30s, tombstones fail closed)
  S1: scope pin + capability/allow-list gates ──> key policy (owner→enabled→IP→allow-list→spend→pools→Valkey)
  S1: idempotency claim (winner executes; replay returns stored outcome)   [ADR-04]
  S1: reserve budget (Valkey) ──> 403 when readable and over budget
  S1: deterministic guardrails in-process
  S1 ──POST /internal/v1/invoke──> S2 ──HTTPS──> provider
  S2 ──SSE chunks + terminal usage──> S1
  S1: finalize costing once ──> ledger-append (S3 api_request_logs / S4 request_logs, messages)
  S1: settle or refund ──SSE deltas + done──> client
```
Evidence: pipeline `CURRENT_BACKEND_ARCHITECTURE.md:34`; order `INTER_SERVICE_CONTRACTS.md:13-14`; exactly-once `ADR-04.md:5`.

### 3.2 In-app chat stream (target)

```
browser ──session JWT/cookie──> S1 /api/v1/chat/* (stream · status · reattach · cancel)
  S1: session check (Valkey + S3 user gates) + key gate + reserve
  S1 ──> S4: create generation/message row (QUEUED)          [ADR-12]
  S1: owns SSE session, buffer, subscriber queues, cancel flag + Valkey cancel_requested
  S1 ──invoke──> S2 ──> provider
  S1: finalize exactly once by (request_id, idempotency_key); partial output bills estimated actuals
  S1: settle/refund; reattach = S1 buffer, then S4 row backfill after terminal
```
Evidence: `INTER_SERVICE_CONTRACTS.md:144-151,210-216`; `ADR-12.md:6`; sweeps `backend/apps/gateway_app/main.py:57-58,66-88`.

### 3.3 Provider invoke

```
S1 ──POST /internal/v1/invoke──> S2
    envelope: request_id · deadline_ms · credential_ref · service_identity · idempotency_key
    S2: redeem credential_ref once (S3) → adapter by provider family → provider
    S2 ──ProviderStreamChunk──> S1 (usage null until known; drain to end-of-stream)
S1: finalize once at end-of-stream; timeout = min(remaining deadline, family timeout
    OPENAI/CUSTOM 120s · ANTHROPIC 120s · GEMINI/VERTEX 180s · BEDROCK 300s)
```
Evidence: `backend/apps/runtime_app/main.py:82-83`; `INTER_SERVICE_CONTRACTS.md:37-75`; timeouts `:35`.

### 3.4 Guardrail evaluation

```
S1 pre-stage: deterministic detectors + policy resolution (compiled snapshot, in-process)
  if remote evaluator needed:
    S1 ──POST /internal/v1/guardrail-eval──> S4
      S4: laya :8001 | OpenAI moderation | LLM | JEV
          per-policy evaluator_timeout_ms (default 5000) behind 12s sync bridge
      S4 ──GuardrailVerdict {allow|warn|block, failure_action, policy_id/version}──> S1
  action floor: evaluator block wins; monitor is log-only
  blocking pre + bridge death ⇒ fail closed; otherwise failure_action decides
S1 post-stage: audit only on streams (never withholds delivered bytes)
```
Evidence: `backend/apps/platform_app/main.py:214`; `INTER_SERVICE_CONTRACTS.md:124-132`; `ADR-08.md:5-6`; `CURRENT_BACKEND_ARCHITECTURE.md:57`.

### 3.5 KB ingest

```
upload ──> S4 /api/v1/kb ──> kb_documents ──> kb_ingest_jobs
  worker run_ingest_job:
    raster (pypdfium2, 150 dpi, 50-page cap, 30s/page, 120s total)
      └─> ocr :8003 (page images; PaddleOCR PP-OCRv5, threads=2, MKLDNN off)
    chunk ──> embd :8002 ──> tei :80 (text) or sentence-transformers (fallback)
    ──> Qdrant upsert + PG pg↔qdrant mapping (kb_chunk_embeddings)
    ──> sweeper / purge path
```
Evidence: `MODULE_AND_SERVICE_INVENTORY.md:71`; `INFERENCE_ENGINE_ARCHITECTURE.md:118-126`; worker `backend/src/tollms/api/kb/ingest_worker.py:101`, started by platform-workspace (`backend/src/tollms/api/lifespan.py:75-89`, called from `backend/apps/platform_app/main.py:115`).

### 3.6 Background jobs

```
platform-workspace lifespan ──> start_schedulers()
  ├─ jobs scheduler (APScheduler, 9 jobs):
  │    budget-holds 5m · eval-worker 5m · provider-health 24h · usage-rollup 1h
  │    ops-cleanup · account-deletion · promptlog-cleanup · memory-sweep · retention-purge (daily)
  └─ model-repository scheduler: startup + every 6h (lock-guarded)

target outbox loop: writer tx ──outbox_events──> relay ──XADD──> Valkey Streams ──> analytics/audit
```
Evidence: `backend/apps/platform_app/main.py:106,115`; `backend/src/tollms/api/lifespan.py:57-63,75-89`; `backend/src/tollms/services/jobs/scheduler.py:975-1050`; relay `backend/src/tollms/services/outbox/relay.py:90`. The outbox relay and KB ingest worker already run in platform-workspace; the target loop adds the Valkey Streams consumers.

## 4. Final service inventory

| Service | Technology | Domain ownership | Database ownership | API | Deployment | Status | Why independent (or why not split) |
|---|---|---|---|---|---|---|---|
| `gateway` | Rust: Axum, Tokio, Tower, reqwest, redis, rust_decimal, jsonwebtoken (`TECH_STACK_RECOMMENDATION.md:6-20`) | S1 edge: ingress, auth/key gates, resolution cache reads, reservation, costing, deterministic guardrails, SSE framing, idempotency, breaker (`PROPOSED_MICROSERVICE_ARCHITECTURE.md:10`) | None: no direct PG; ledger via append API (`ADR-04.md:6`) | Public `/v1`, `/api/v1/gateway`, `/api/v1/chat`; consumes `/internal/v1/*` (`rust/gateway/src/lib.rs:1-21`; health `routes.rs:2967-2970`) | Dockerfile `rust/gateway/Dockerfile`; profile-gated shadow compose `gateway-rs` on loopback `:8103` (`docker-compose.yml:123-151`); no cutover (`CUTOVER_CHECKLIST.md:3,31-33`) | **SHADOW** (93 tests green, never served traffic: `FINAL_RELEASE_READINESS_REPORT.md:95`; `CUTOVER_CHECKLIST.md:3`) | Highest fan-out, stateless except Valkey; money/security-critical (`RUST_VS_PYTHON_ASSESSMENT.md:7-18`) |
| `gateway-python-legacy` | Python FastAPI/uvicorn (`docker-compose.yml:80-112`) | Same S1 surface, retained Python implementation (`backend/apps/gateway_app/main.py:1-18`) | Currently writes ledgers in-process (`LEDGER_OWNERSHIP.md:9-13`) | `/v1/*`, `/api/v1/gateway/*`, `/api/v1/chat/*`, health (`gateway_app/main.py:134-137`) | Compose `:8101` | **LIVE** (cutover rollback path) | Coexistence until Rust parity gates pass (`CUTOVER_CHECKLIST.md:22-30`) |
| `provider-runtime` | Python FastAPI, httpx, boto3 (Bedrock), google-auth (Vertex) (`ADR-09.md:5`) | S2: adapters, factory, dispatch, translators, cache plans, validate/discover probes (`PROPOSED_MICROSERVICE_ARCHITECTURE.md:11`) | None (`backend/apps/runtime_app/main.py:6-8`); read-only provider row until broker redeem, then none | `POST /internal/v1/invoke`, `/probe`, `/health/live|ready` (`runtime_app/main.py:67-83`) | Compose `:8102` | **LIVE** | Stateless pure function of (credential, request) → stream; isolates provider I/O (`MODULE_AND_SERVICE_INVENTORY.md:36`) |
| `platform-workspace` | Python FastAPI, SQLAlchemy 2.x, Alembic, Pydantic v2, redis.asyncio, APScheduler, httpx (`TECH_STACK_RECOMMENDATION.md:36`) | S3 platform partition + S4 workspace/intelligence partition (`SERVICE_NAMING_AUDIT.md:13`) | Currently all 100 ORM tables in one schema; target `platform`/`workspace` schemas (`ADR-03.md:6`) | Feature REST + SSE + 7 internal seams + health (`platform_app/main.py:162-214`) | Compose `:8000` | **LIVE** | Not split yet: ADR-02 active seam (§5) |
| `embd` | Python FastAPI + sentence-transformers, routes text to TEI (`INFERENCE_ENGINE_ARCHITECTURE.md:21-29`) | Embedding contract, model identity/lifecycle, normalization/dimension guard | None | `/v1/embeddings`, `/v1/embed`, `/v1/embed-image`, `/v1/admin/*`, `/v1/status`, `/v1/models`, `/health`, `/ready` (`:25`) | Compose internal `:8002` | **LIVE** | Already a service and ecosystem-bound (`RUST_VS_PYTHON_ASSESSMENT.md:107`) |
| `tei` | HF Text Embeddings Inference `cpu-1.10.1`, digest-pinned (`docker-compose.yml:253-262`) | Text-embedding execution behind embd only | None | Internal `:80` | Compose internal, cache mount `:ro` | **LIVE** | Separate runtime kept behind embd, never a new backend contract (`INFERENCE_ENGINE_ARCHITECTURE.md:94-101`) |
| `ocr` | Python FastAPI + PaddleOCR PP-OCRv5 (`INFERENCE_ENGINE_ARCHITECTURE.md:120-126`) | Document/page-image extraction | None | `/v1/extract` internal `:8003` | Compose internal | **LIVE** | Paddle-bound; already a service (`RUST_VS_PYTHON_ASSESSMENT.md:107`) |
| `laya` | Python FastAPI checkpoint inference (`CURRENT_BACKEND_ARCHITECTURE.md:57`) | Guardrail evaluator (typed decision) | None | `POST /evaluate`, `GET /health` | Compose `:8001` (loopback debug) | **LIVE** | Checkpoint-bound; already a service (`RUST_VS_PYTHON_ASSESSMENT.md:107`) |
| `postgres` | PostgreSQL 17 (`docker-compose.yml:2-19`) | Durable system of record (all owners) | One instance; target schema-per-service (`ADR-03.md:6`) | SQL | Compose loopback | **LIVE** | Single instance until noisy-neighbor/compliance evidence (§5) |
| `valkey` | Valkey 8, digest-pinned (`docker-compose.yml:327-340`) | Cache, sessions, rate windows, reservations, idempotency | Key-prefix ownership (`DATABASE_AND_EVENT_OWNERSHIP.md:65`) | Redis protocol | Compose loopback | **LIVE** | Shared cache with prefix ownership; no split evidence |
| `qdrant` | Qdrant v1.12.4 (`docker-compose.yml:185-202`) | Vector index (S4-owned) | Collection data; PG holds the point map (`DATABASE_AND_EVENT_OWNERSHIP.md:66`) | REST `:6333` internal | Compose, no host port | **LIVE** | Independent vector store; never pgvector (`TECH_STACK_RECOMMENDATION.md:54`) |
| `backend` (monolith) | Python FastAPI monolith (`backend/src/tollms/main.py`) | Everything (legacy) | All tables | All routes | Compose `monolith` profile, `:8000` collision | **ROLLBACK-ONLY** | Retire, don't rename (`SERVICE_NAMING_AUDIT.md:15,28`) |
| `frontend` | Next.js (`docker-compose.yml:342-359`) | Client only | None | REST + SSE to backend | Host `next dev :3000`; compose service superseded | **CLIENT** (compose profile monolith) | Consumer, not a backend service (`:59-66`) |

`migrate` is a one-shot compose job (`alembic upgrade heads`), not a service (`docker-compose.yml:70-78`).

## 5. Justifications

**Retained services.** S1 stays because metering cannot leave the request path (fail-closed budgets) and the edge is the only stateless high-fan-out tier (`PROPOSED_MICROSERVICE_ARCHITECTURE.md:16`). S2 stays because adapters are five tested wire protocols whose Rust port is the largest cost for least gain (`RUST_VS_PYTHON_ASSESSMENT.md:20-30`; `ADR-09.md:6`). S3+S4 stay Python because the control plane is CRUD-heavy with no CPU pressure and the workspace seam is active (`RUST_VS_PYTHON_ASSESSMENT.md:43-73`). Sidecars stay because they are already independent and bound to Python-native ecosystems (`:105-107`).

**Not split:**

- **S3+S4 stay one deployable.** The seam is active per request: the generation driver writes `messages` + `request_logs` + prompt-log in one commit, compaction calls the gateway summarizer, and `GenerationSpec` carries 30+ cross-plane scalars (`ADR-02.md:5`). Split only on the ADR-02 trigger (deploy cadence or team size).
- **One Postgres.** No measured noisy-neighbor or compliance evidence; database-per-service would force 2PC/sagas for money and double the backup story (`ADR-03.md:5`; `DATABASE_AND_EVENT_OWNERSHIP.md:38-42`). Schema-per-service gives ownership without that cost.
- **One Valkey, one Qdrant.** Valkey sections already have a key registry; Qdrant is a single S4-owned vector index (`DATABASE_AND_EVENT_OWNERSHIP.md:63-67`).
- **Sidecar set unchanged.** `embd`(+`tei`)/`ocr`/`laya` keep their HTTP contracts; TEI stays behind embd so no backend code learns it exists (`INFERENCE_ENGINE_ARCHITECTURE.md:94-101`).
- **No Kubernetes / no service mesh.** Single team and region; Compose already encodes healthchecks, caps and loopback bindings (`ADR-10.md:5-6`).
- **No NATS / Kafka.** No event has a second consumer today; outbound webhooks are not found (`ADR-07.md:5`; `CURRENT_BACKEND_ARCHITECTURE.md:48`). PG outbox → Valkey Streams first.
- **No Triton.** It is a CUDA-based NGC image for a 33M-parameter model and this host has no GPU (`INFERENCE_ENGINE_ARCHITECTURE.md:147`).

## 6. Ownership summary

Detailed service-to-table ownership is being written in parallel as `docs/quality/architecture/SERVICE_OWNERSHIP.md` (not created here). Existing authoritative records:

- Ledger writers: `docs/quality/architecture/LEDGER_OWNERSHIP.md:7-13`.
- Model registry/catalog joins: `docs/quality/architecture/REGISTRY_OWNERSHIP.md:8-29`.
- Target table owners S1-S4: `docs/architecture/audit/DATABASE_AND_EVENT_OWNERSHIP.md:8-36`.
- Deployable identity: `docs/quality/architecture/SERVICE_NAMING_AUDIT.md:6-15`.

## 7. Migration dependencies

Order is fixed (`MIGRATION_ROADMAP.md:55-58`):

1. Freeze contracts + headers (`:6-12`) → 2. S2 extraction (`:14-21`) → 3. Rust S1 (`:23-31`) → 4. Ledger + outbox (`:33-40`) → 5. S3/S4 physical split only when triggered (`:42-49`) → 6. Hardening (`:51-53`).

Cross-cutting dependencies:

- ADR-11 credential delivery and ADR-12 generation lifecycle are proposed, not implemented (`ADR-11.md:3`; `ADR-12.md:3`).
- Identity renames land in atomic waves 0→3; Wave 4 defaults to SKIP; Wave 5 (frontend `BACKEND_URL` + monolith retirement) rides the traffic cutover and never lands alone (`SERVICE_NAMING_AUDIT.md:117-124`).
- Six cutover gates remain open: failure-injection at cutover topology, rollback rehearsal, readiness-gate definition, checklist execution, load/latency harness, relay/redeem/Rust packaging (`CUTOVER_CHECKLIST.md:22-30`).

## 8. Rollback requirements

| Layer | Rollback | Evidence |
|---|---|---|
| Edge | Keep `gateway-python-legacy` serving; revert cutover default, unset base URLs; Valkey refs drain in ≤60s TTL | `CUTOVER_CHECKLIST.md:25`; `MIGRATION_ROADMAP.md:30` |
| Monolith | Stop platform-workspace (holds :8000), then `docker compose -p tollms --profile monolith up -d backend` | `docker-compose.yml:59-66` |
| Ledger | One-release dual-write flag; `request_id` dedupe; outbox rows drain naturally | `MIGRATION_ROADMAP.md:35-40` |
| Schema | Additive `ALTER SCHEMA` + grants; reverse grants | `DATABASE_AND_EVENT_OWNERSHIP.md:69-71` |
| Data safety | No destructive DDL in any phase; rollback is a Compose/env change, never a data migration | `MIGRATION_ROADMAP.md:72-74` |
| Credentials | No broker default flip, no prod KEK rotation, no live-provider traffic without owner authorization | `CUTOVER_CHECKLIST.md:31-33` |

## 9. Current vs target delta

| Area | Current (VERIFIED) | Target | Gap / evidence |
|---|---|---|---|
| **Rust cutover** | Shadow binary with image + profile-gated compose `gateway-rs` (loopback `:8103`, `docker-compose.yml:123-151`), never served traffic (`CUTOVER_CHECKLIST.md:3`); staged gaps: empty guardrail policies `rust/gateway/src/live.rs:439-442`, org cap `None` `:298-300`, single ledger target `providers.rs:248-263`, media bytes dropped `upstream.rs:75-95`, no model owner scope `live.rs:320-329`, reserve-before-claim `routes.rs:483,799-814`, cache pricing zero `providers.rs:163-198` | Rust S1 serving `/v1` + in-app chat behind all gates | Needs gates 1-6 (`CUTOVER_CHECKLIST.md:22-30`) + parity fixes |
| **Monolith retirement** | `backend` + compose `frontend` on the `monolith` profile (`docker-compose.yml:21-22,342-343`) | Monolith removed after cutover; frontend talks to platform-workspace | Wave 5, cutover-gated (`SERVICE_NAMING_AUDIT.md:124`) |
| **Schema split** | One default schema, 100 ORM tables, single head `db12_index_debt_close` (31 indexes added: 29 FK + 2 `security_audit`; `backend/alembic/versions/db12_index_debt_close.py:1-3,48`) | `gateway`/`platform`/`workspace` schemas, per-service Alembic chains, no cross-schema FKs (`ADR-03.md:6`) | Not executed: no `CREATE SCHEMA`/`schema=` in `backend/alembic/**`, no `search_path` in `backend/src/tollms/db/**` |
| **Worker completion** | Outbox relay + KB ingest worker started by platform-workspace (`lifespan.py:75-89`; `platform_app/main.py:115`); eval worker fails closed `NO_EXECUTOR` (`services/evals/worker.py:122-128`); agent runs synchronous in-request (`CURRENT_BACKEND_ARCHITECTURE.md:56`) | Relay loop deployed; KB ingest driven; live eval executor; durable agent queue + lease + worker | `MIGRATION_ROADMAP.md:44`; `CUTOVER_CHECKLIST.md:29` |
| **Infra hardening** | Dev-grade compose; no prod overlay; backup drills pending; no KEK rotation (`FINAL_RELEASE_READINESS_REPORT.md:102-106`; `CUTOVER_CHECKLIST.md:33`) | Prod overlay, readiness gate, load harness, rollback rehearsal, credential rotation | `CUTOVER_CHECKLIST.md:22-30`; `FINAL_RELEASE_READINESS_REPORT.md:126-132` |

## 10. Known UNKNOWNs

- Live traffic volume and which callers actually hit `:8101` / `:8000` (not observable from files).
- Whether the 101st live DB table is `alembic_version` (`FINAL_RELEASE_READINESS_REPORT.md:78` vs 100 ORM tables).
- Exact provider HTTP-cut activation per request (code says it needs `credential_ref`; broker default is local).
- TEI image `curl` availability for its healthcheck (`INFERENCE_ENGINE_ARCHITECTURE.md:168`).
- Split trigger metric for S3/S4 remains open (`ADR-02.md:6`).
