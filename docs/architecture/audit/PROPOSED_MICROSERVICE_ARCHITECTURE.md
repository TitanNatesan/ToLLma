# Proposed Microservice Architecture

> Recommended: **Proposal B (Hybrid)** — 4 independently deployable services + 3 existing sidecars.
> Proposals A/B/C are compared in §9. Diagrams in §8.

## 1. Service boundaries (recommended)

| # | Service | Language / framework | Owns (from Document 2) | Does NOT own |
|---|---|---|---|---|
| S1 | **Gateway** (edge + metering) | Rust — Axum + Tokio + Tower + `reqwest` | Public `/v1` + internal `/api/v1/gateway` ingress, auth/key gates, `UnifiedRequest`, model resolution cache reads, limits/reservations, costing math, deterministic guardrail enforcement (in-process), SSE framing, idempotency, breaker | Adapter wire protocols, ledger writes, provider credentials at rest |
| S2 | **Provider Runtime** | Python — FastAPI + `httpx` (+`boto3`, `google-auth` for Bedrock/Vertex) | Adapters, factory, dispatch, translators, `usage_extras`, validate/discover probes | Routing policy, budgets, ledger schema |
| S3 | **Platform** (control plane) | Python — FastAPI (current code, moved) | Auth, orgs/RBAC, keys, providers mgmt, models registry, budgets/pools/holds, settings/privacy/legal/governance/incidents, admin reads | Request-path decisions |
| S4 | **Workspace+Intelligence** | Python — FastAPI (current code, moved) + APScheduler | Conversations/messages/tree/compaction, attachments/shares/search/exports, KB/RAG, embeddings mgmt, memory, agents/tools/MCP/secrets, prompts/traces/scores/evals/benchmarks, prompt logging, model-repository sync+lookup | Inline gateway calls become HTTP (ledger append, summarizer) |
| — | embd / ocr / laya | Python (unchanged) | Embeddings, OCR, Laya verdicts | — |

Why four and not more: usage metering cannot leave the request path (fail-closed budgets); provider execution is the only stateless pure function worth isolating; control plane and workspace split on ownership lines (platform owns identity/policy, workspace owns content) but stay coarse to avoid distributed transactions across the ledger.

## 2. What moves vs what stays (per service)

- **New (Rust)**: S1 ingress, gates, reservation protocol, costing math (ported from `costing.py` semantics), deterministic guardrail evaluation (ported from `deterministic.py` + `resolution.py`), SSE framing. Canonical contracts (Document 6) defined first.
- **Moved verbatim (Python)**: S2 = `services/gateway/adapters/*`, `factory.py`, `dispatch.py`, `translators.py`, `caching.py` (prompt-cache plans), `provider_health.py` probes; S3 = `api/auth`, `api/orgs/*`, `api/keys/*`, `api/providers/*` (mgmt), `api/models/*`, `api/budgets/*`, compliance packages, `services/budgets/*`, `services/secrets/*` (or shared lib); S4 = everything in Document 2 §E + `services/model_repository/*` + `api/repository/*`.
- **Split**: `key_policy.py` + `limits.py` → reservation *protocol* in S1, spend *sources* (PG SUMs, pools) stay in S3/S4 behind read APIs; `generation.py` → S1 owns SSE session state, S4 owns `Message` persistence via ledger-append API; jobs fan out to owners (§7).

## 3. Internal APIs (stable, versioned)

- `S1→S2`: `POST /internal/v1/invoke` (streaming, `UnifiedProviderRequest` → provider SSE events) + `POST /internal/v1/probe` (validate/discover).
- `S1→S3`: `GET /internal/v1/key-context` (bulk, cached), `GET /internal/v1/spend` (fallback sums), `POST /internal/v1/ledger-append` (usage outcome; S3 persists to both ledgers + outbox).
- `S1→S4`: `GET /internal/v1/model-entry` (repo pricing/caps), `POST /internal/v1/ledger-append` (internal plane), `POST /internal/v1/guardrail-eval` (non-deterministic evaluators), `POST /internal/v1/summarize` (compaction).
- `S4→S1`: none (workspace never calls the edge; agents call S1's public `/v1` like any client — preserves the "agents never bypass gateway" invariant).
- `S3↔S4`: `GET /internal/v1/membership` (authz checks), audit-event fire-and-forget.
- Sidecars unchanged: S2→embd? No — embeddings stay S4-internal. S1→laya? No — S1 calls S4's guardrail-eval which fans out (keeps evaluator registry in one place).

## 4. Communication architecture

| Source | Destination | Protocol | Data | Sync/Async | Reason |
|---|---|---|---|---|---|
| Client/SDK → S1 | S1 | REST + SSE (`text/event-stream`) | `UnifiedRequest` / provider events | Sync (streaming) | Public contract, unchanged wire behavior |
| Frontend → S1/S3/S4 | respective | REST + SSE | session APIs | Sync | Browser-facing, unchanged |
| S1 → S2 | S2 | HTTP streaming (chunked SSE, internal) | `UnifiedProviderRequest` → `StreamChunk` events | Sync (streaming) | Request-scoped, backpressure via TCP; deadline = provider timeout; cancel = connection close |
| S1 → S3/S4 | S3/S4 | gRPC (unary) or REST+JSON | key-context, spend, ledger-append, guardrail-eval | Sync (unary, ≤50ms SLO) | Low-latency policy reads on hot path; breaker + fail-closed/open per call kind (Document 8) |
| S3/S4 → analytics | outbox → relay | PG outbox → async relay → Valkey Streams (or NATS later) | `usage.recorded`, `key.created`, `audit.event` | Async | Analytics/read-models without distributed transactions |
| Schedulers | owners | In-process APScheduler per service | job triggers | Async | No broker until a second consumer exists |
| S1/S4 → laya/embd/ocr | sidecars | REST (existing contracts) | text → verdicts/vectors/extraction | Sync | Unchanged contracts |

gRPC vs REST for S1→S3/S4: recommend **REST+JSON first** (team knows it, contracts already Pydantic-shaped; codegen in Document 6 via `proto` only if polyglot strictness demands it). Deadline/cancel propagation: `X-Request-ID` + `X-Deadline-Ms` headers end-to-end (Document 8, ADR-06).

## 5. Failure boundaries

S2 down → S1 fails closed 502 (`breaker.allow()` pre-check; in-flight streams get interrupt envelope; no partial billing — reservations refunded). S3 down → public plane serves from cached `KeyContext` (30s) with spend-gate fail-closed; internal plane fails closed (session check needs Valkey+PG). PG down → everything fails closed except cached reads. Valkey down → rate limits fail open (current behavior), budgets/idempotency fail closed. Catalog (in S4) down → S1 uses last-known pricing pin, marks `pricing_version=NULL` (matches current unpriced-NULL semantics). Guardrail evaluator down → `failure_action` per policy (block fails closed, warn/audit fail open) — never silently bypass.

## 6. Deployment topology (local-first, open-source-safe)

`docker-compose.yml` gains `gateway` (Rust image) + keeps `backend` (now S2+S3+S4 as one Python image initially — §7 explains the strangler), `postgres`, `valkey`, `qdrant`, `embd`, `ocr`, `laya`. No Kubernetes required: Compose + per-service healthchecks (`/health/ready` each) + resource limits. S1 scales horizontally first (stateless); S2 scales by provider family if needed; S3/S4 scale as units. Tracing: `X-Request-ID` today → OpenTelemetry later (spans exist in `traces/spans` tables; propagate headers first).

## 7. Strangler note (why the roadmap starts with 2 deployables, not 4)

S3+S4 begin life as **one Python deployable** (the current monolith minus the hot path) with in-code module boundaries and separate routers; the S3/S4 split becomes physical only when team size or deploy cadence demands it. This avoids paying the distributed-transaction price (ledger, idempotency, outbox) before the Gateway extraction has proven the contract tooling.

## 8. Diagrams

### 8.1 Overall architecture

```mermaid
flowchart TB
    UI[Next.js frontend] --> S1[Rust Gateway S1]
    SDK[External SDKs / agents] --> S1
    S1 --> S2[Provider Runtime S2\nPython]
    S1 --> S3[Platform S3\nPython]
    S1 --> S4[Workspace+Intel S4\nPython]
    S2 --> PROV[Provider APIs]
    S4 --> EMBD[embd :8002]
    S4 --> OCR[ocr :8003]
    S1 --> LAYA[laya :8001 via S4 eval]
    S1 --> PG[(PostgreSQL)]
    S3 --> PG
    S4 --> PG
    S1 --> VK[(Valkey)]
    S2 --> VK
    S4 --> QDRANT[(Qdrant vectors)]
```

### 8.2 Service dependency graph

```mermaid
flowchart LR
    S1 --> S2
    S1 --> S3
    S1 --> S4
    S4 --> S1
    S3 --> PG
    S4 --> PG
    S1 --> VK
    S4 --> EMBD
    S4 --> OCR
    S4 --> LAYA
    S2 --> PROV
```

Note: S4→S1 is client-role only (agents use public `/v1`), never privileged.

### 8.3 Synchronous communication

```mermaid
sequenceDiagram
    participant C as Client
    participant S1 as Gateway Rust
    participant S3 as Platform
    participant S2 as Runtime Py
    participant S4 as Workspace Py
    C->>S1: POST /v1/chat/completions
    S1->>S3: key-context (cached 30s)
    S1->>S4: model-entry (repo pricing)
    S1->>S2: invoke (stream)
    S2-->>S1: SSE chunks + usage
    S1->>S3: ledger-append
    S1-->>C: SSE deltas + done
```

### 8.4 Asynchronous event flow

```mermaid
flowchart LR
    S3 --> OUT[PG outbox]
    S4 --> OUT
    OUT --> RELAY[relay worker]
    RELAY --> STREAM[Valkey Streams]
    STREAM --> ANAL[analytics rollup]
    STREAM --> AUDIT[audit/notify]
```

### 8.5 Public LLM request lifecycle

```mermaid
sequenceDiagram
    participant K as API key client
    participant S1 as Gateway
    participant S2 as Runtime
    participant P as Provider
    K->>S1: POST /v1/chat/completions + Idempotency-Key
    S1->>S1: begin idempotency (Valkey NX)
    S1->>S1: key-context, scope pin, capability gates
    S1->>S1: reserve budget (Valkey)
    S1->>S2: invoke
    S2->>P: provider HTTPS
    P-->>S2: SSE
    S2-->>S1: chunks + terminal usage
    S1->>S1: finalize costing
    S1->>S1: ledger-append + settle + idem-complete
    S1-->>K: SSE stream
```

### 8.6 Streaming request lifecycle (cancel + reattach)

```mermaid
sequenceDiagram
    participant C as Client
    participant S1 as Gateway
    participant S2 as Runtime
    C->>S1: POST /stream
    S1->>S2: invoke (deadline)
    S2-->>S1: deltas...
    C-->>S1: disconnect
    Note over S1: cancel flag, keep draining bounded window
    S1->>S1: refund reservation, log partial
    C->>S1: GET /stream/{id} (reattach)
    S1-->>C: buffered + live deltas
```

### 8.7 Agent orchestration flow

```mermaid
flowchart TB
    RUN[agent run worker S4] --> GATE[public /v1 via S1]
    GATE --> RT[Runtime S2]
    RUN --> TOOLS[tool/MCP invocations]
    RUN --> LEDGER[(agent_runs/steps + budget_holds)]
    RUN --> RET[retrieval: PG authz + Qdrant + embd]
```

Agents are clients of S1 (never bypass), workers are durable (queue + lease + `recover_run`).

### 8.8 Usage and billing flow

```mermaid
flowchart LR
    S1 --> RES[Valkey reservation]
    S2 --> USE[terminal usage]
    S1 --> CALC[costing math]
    CALC --> LED[ledger-append: request_logs/api_request_logs]
    LED --> OUT[PG outbox]
    OUT --> ROLL[daily aggregates]
```

### 8.9 Model repository synchronization

```mermaid
flowchart LR
    MD[models.dev api.json] --> SYNC[sync job S4]
    SYNC --> REPO[(model_repository)]
    SYNC --> CAT[(provider_catalog)]
    SYNC --> INV[Valkey invalidate]
    REG[registered models] --> MAP[mapping engine]
    REPO --> MAP
    MAP --> S1
```

Fail-closed: fetch failure or empty merge changes nothing but bookkeeping.

### 8.10 Failure and recovery flows

```mermaid
flowchart TB
    S2X[S2 down] --> B502[S1 502 + interrupt envelope + refund]
    S3X[S3 down] --> CTX[serve cached KeyContext 30s; spend-gate closed]
    PGX[PG down] --> CLOSED[all planes fail closed]
    VKX[Valkey down] --> SPLIT[limits open / budgets+idem closed]
    CATX[catalog stale] --> PIN[last-known pricing pin, NULL version]
    OOM[restart] --> REC[RUNNING→FAILED sweep + recover_run + idem replay]
```

## 9. Three proposals compared

### Proposal A — Rust-first modular backend

Port S1+S2 both to Rust; Python remains only for S3/S4 content services and sidecars. Advantages: single hot-path language, lowest memory, strongest type safety on wire protocols. Disadvantages: re-implements 5 tested SSE protocols + translators + Bedrock/Vertex auth; largest migration cost and regression risk; AI-ecosystem velocity (new provider features, thinking blocks, media endpoints) now pays Rust implementation tax forever. Migration: hardest.

### Proposal B — Hybrid polyglot (RECOMMENDED)

Rust for S1 (ingress/metering/deterministic policy), Python for S2/S3/S4, sidecars unchanged. Advantages: Rust where concurrency+safety matter most, Python where ecosystem+tests matter most; smallest behavior-change surface (adapters untouched); strangler-friendly. Disadvantages: two languages on the request path, cross-language contract tooling required. Migration: moderate, incremental, reversible per phase.

### Proposal C — Minimal decomposition (Python-only services)

Extract S1-equivalent as a second Python service (edge) + keep runtime co-located, or split only workers/schedulers out. Advantages: one language, fastest to execute, no contract codegen. Disadvantages: keeps the GIL-era asyncio edge for 1000s of concurrent SSE streams; no compile-time enforcement of money paths; the hardest scaling problem (edge fan-out) gets no new tooling. Migration: easiest, but solves the least.

| Dimension | A Rust-first | B Hybrid (recommended) | C Minimal |
|---|---|---|---|
| Runtime risk | Medium (untested wire ports) | Low (adapters untouched) | Lowest |
| Migration cost | Highest | Moderate | Lowest |
| Edge scalability | Best | Best | Unchanged |
| AI-ecosystem velocity | Worst | Preserved | Preserved |
| Operational complexity | Medium (Rust ops + contracts) | Medium (contracts) | Lowest |
| Reversibility | Poor | Good (phase gates) | Full |
