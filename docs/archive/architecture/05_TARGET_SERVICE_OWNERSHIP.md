# 05 — Target Service Ownership (Stage B, approved-target)

Status: **APPROVED-TARGET** companion to `04_TARGET_ARCHITECTURE.md`.
Per-deployable ownership: canonical name, responsibility, modules,
public + internal APIs, DB + cache ownership, jobs, dependencies, language,
deployment, scaling, security. Source-verified 2026-12-13 against the same
baseline as `04` (compose, apps entrypoints, `api/lifespan.py`,
`services/cache/keys.py`, audits C-01…C-26 / R-1…R-7, register `03`).

State legend: **CURRENT** · **APPROVED-TARGET** · **PROPOSED** (owner decision
required) · **MIGRATION-ONLY** (retired per R-1…R-7) · **FINAL** (= target
minus migration-only rows). No new service appears below — none demonstrated.

## §5.1 Ownership table (one row per deployable)

| Deployable (canonical) | Responsibility | Modules (code) | Public APIs | Internal APIs | DB ownership | Cache ownership | Jobs | Deps | Lang | Deployment | Scaling | Security |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `gateway` (Rust S1 edge) | Chat-first prod edge: authenticate→resolve→policy→reserve→invoke→costing→ledger→settle/refund; SSE framing; idempotency | `rust/gateway/src/{routes,translate,costing,limits,sse,breaker,idempotency,request_context,providers,store,guardrails}.rs` | `GET /health{,/live,/ready,/cache}`, `POST /v1/chat/completions` (+SSE), `/v1/responses`, `/v1/messages`, `GET /v1/me`, `GET /v1/models`, `POST /api/v1/gateway/chat` (non-stream JSON); images/video → 422 by design | Calls: `POST /internal/v1/invoke|probe` (runtime), broker/catalog/ledger/spend seams (platform). Serves none. | **none** (HTTP seams only; PG `depends_on` is health-gate, not engine — no sqlx/diesel) | Valkey via `store::Cache` (idempotency, limits, key ctx, spend-fallback) | none (tokio only) | platform-workspace + provider-runtime healthy; valkey required | Rust axum 0.8.9 / tokio | compose `gateway` (no profile), loopback `:8101` live, 2g/2cpu, 25 s drain < 30 s grace | horizontal first (stateless) | untrusted edge; service JWT (HS256 60 s) OR `INTERNAL_SERVICE_TOKEN`; N-01 `X-Service-Name`; `X-Request-ID` match; fail-closed on `SERVICE_JWT_SECRET` |
| `gateway-python-legacy` (S1 legacy) | CURRENT fallback edge `:8103` (key-auth provider API + in-app chat + session-upload mount); APPROVED-TARGET: rollback edge, then retired (R-4) | `backend/apps/gateway_app/main.py`, `api/public_gateway/*`, `api/gateway/*`, `api/attachments/*` (mount), `services/gateway/*` (helpers), `services/generation/*` (registry) | `GET /health*`, `/v1/*`, `/api/v1/gateway/*`, `/api/v1/chat/*`, `/api/v1/chat/attachments` | Calls same seams as gateway (CUTOVER set); same-process fallback today | sweep rows only (`QUEUED/RUNNING→FAILED`); generations/request_logs/outbox append (caller commits) | generation active-state (sweep clears; never swept by others) + key tombstone checks + provider/model caches | stale-generation sweep + promptlog writer thread; NO schedulers | postgres, valkey, qdrant (boot-ordering only), embd, ocr, migrate | Python FastAPI | compose default, `:8103` fallback, 4g/2cpu | keep (no scale-out before retirement) | untrusted edge; key auth + tombstones; seam Bearer |
| `provider-runtime` (S2 inference engine) | Versioned provider execution: invoke (unary + SSE) + probe; credential redeem host | `backend/apps/runtime_app/{main,routers/credentials,wiring}.py`, `routers/invoke|probe`, `services/gateway/adapters/*`, `factory.py`, `dispatch.py`, `translators.py` | none public | Serves: `POST /internal/v1/invoke`, `POST /internal/v1/probe`, `GET /health/live`, `GET /health/ready` (Valkey `bypass`, never 503). Calls: `POST credential/resolve|redeem` (platform, N-01 runtime-only) | **none post-cutover** (APPROVED-TARGET: zero DB connections). CURRENT: borrowed platform-owned provider-row read (`db/session.py:7`) — MIGRATION-ONLY, deleted per R-2 | probe-result caching only | none | valkey (best-effort); platform-workspace (broker) | Python FastAPI | compose default, `:8102`, 4g/2cpu | scale by provider family if needed | semi-trusted; redeemer only (never mints); server-side decrypt; Bearer `INTERNAL_SERVICE_TOKEN` |
| `platform` (S3 partition, co-hosted) | Tenancy, identity, policy, money, catalog-display, compliance intake | `api/{auth,orgs,keys,providers,models,budgets,settings,privacy,legal,governance,incidents,security,admin,analytics,analytics_api}/**`, `services/{orgs,api_keys,budgets,secrets}/**` | `/auth`, `/api/v1/{orgs,keys,providers,models,budgets,settings,privacy,legal,governance,incidents,security}`, `/api/admin`, `/api/v1/analytics`, `/api/analytics` | Serves: `keys/internal.py`, `budgets/internal.py` (holds/settle/refund), `providers/internal.py` (broker), `internal_auth` gate | owner: keys/policies/IP rules, providers, budgets/pools/holds/events, orgs/membership, ledger `api_request_logs`, outbox | `tollma:{provider,model,repository,keytomb,org:settings,usage,ratelimit,analytics}` + `LOCK_{REPO_SYNC,SCHEDULER,OUTBOX_RELAY}` | schedulers (APScheduler: model-repo 6 h sync + ops jobs) + outbox relay (canonical) | postgres, valkey, migrate | Python FastAPI (in `platform-workspace` process) | compose default `:8000` (shared process), 4g/2cpu, 60 s grace | scale as unit with workspace | trusted; mint authority (key-context, budget, ledger, credential-mint, model-entry) |
| `workspace` (S4 partition, co-hosted) | Content + intelligence: chat state, KB/RAG, agents/tools/MCP, prompts, evals, traces, exports/search/shares | `api/{conversations,messages,attachments,prompt_logging,scores,traces,analytics?no—platform,evals,kb,agents,agent_runs,secrets,tools,memory,prompts,exports,search,shares,benchmarks,embedding_models,embedding_service,catalog,repository,request_logs}/**`, `services/kb/**`, `services/prompts/**` | `/api/v1/{conversations,messages,kb,agents,agent_runs,secrets,tools,mcp-servers,memory,prompts,evals,scores,traces,exports,search,shares,benchmarks,embedding-models,embedding-service,catalog,repository,request-logs,prompt-logs}` | Serves: `repository/internal.py` (model match — the ONE match path, C-11), `request_logs/internal.py` (ledger-append), `evals/internal.py` (guardrail seam), `conversations/internal.py` (compaction/summarize) | owner: all workspace tables (conversations/messages/versions, KB docs/chunks/jobs, agents/runs/steps, tools/invocations, prompts/logs, traces/spans, repository/catalog rows, request_logs) | `tollma:{conversation(+messages,usage),generation(+by-conv),share,search,gateway}` | KB ingest worker (`LOCK_KB_INGEST`) + purge backends; promptlog writer queue (runs, not owns — both gateways enqueue via workspace client) | postgres, valkey, qdrant, embd, ocr, laya, migrate | Python FastAPI (same process as platform) | same container `:8000` | — (see sibling decision) | trusted; guardrail `failure_action` decides on evaluator outage; secrets via KEK-vault facade |
| `workspace-sibling` split | **PROPOSED, not approved**: physical S3/S4 split | — | — | — | — | — | — | — | — | — | — | **Owner decision point W-1**: split only on demonstrated trigger (deploy cadence or team size, ADR-02). Until then S3+S4 stay one deployable; both `S3_BASE_URL` + `S4_BASE_URL` kept with equal values (`http://platform-workspace:8000`) to preserve the logical split. |
| `worker` scope (role, not a service) | Background execution placement | `api/lifespan.py:57-89`, `services/outbox/relay.py`, `api/kb/ingest_worker.py:322-368`, `services/generation/*` (sweep), `services/prompt_logging/queue.py` | — | — | — | `LOCK_*` single-active guards | platform-workspace: schedulers + relay + ingest + purge + promptlog queue. gateway(-py, then Rust? NO — Rust holds no generation state): sweep only. runtime: none. | — | Python (+ tokio none) | in-process threads | — (no worker deployable by design) | relay at-least-once + consumer dedupe `(request_id, event_id)`; promptlog best-effort bounded (drop-not-block + counter) |
| `embedding` (`embd`) | Self-hosted embeddings router (ST + TEI backends) | `embd/src/engine/{runtime,manager,adapters,catalog,config,tei}.py`, `embd/src/api/**` | `POST /embed`, `GET /health`, `GET /ready` (503 until model loaded) | called by platform-workspace (`EMBEDDING_BASE_URL=http://embd:8002`) | none (stateless; callers cache) | none | model load at boot | TEI (optional, `EMBD_TEXT_BACKEND=auto`), HF hub first download | Python FastAPI + ST 6.2.0 | compose internal-only `:8002`, `embd_model_cache` vol, 2g/2cpu, net `ml` | keep | internal-only net; `INTERNAL_EMBED_TOKEN` env-only; `MAX_BATCH=128` |
| `tei` | Text-embedding execution behind `embd` | upstream TEI image `cpu-1.10.1` | TEI inference API `:80` | called ONLY by `embd` (`EMBD_TEI_URL=http://tei:80`); no backend contract learns TEI exists | none | none | — | `embd_model_cache:/data:ro` snapshot | Rust (upstream image) | compose internal-only `:80`, 2g/2cpu | keep | network isolation; serves same `bge-small` snapshot `:ro` |
| `ocr` | Local OCR extraction | `ocr/src/engine/{adapters,service}.py`, `ocr/src/api/**` | `POST /ocr` (MAX_PAGES=50, idempotent on `(idempotency_key, content_hash)`), `GET /health`, `GET /ready` | called by platform-workspace KB ingest (degrades gracefully: job→failed) | none (idempotency LRU is process-local) | none | warmup extraction at boot | `ocr-model-cache` vol | Python FastAPI + PaddleOCR 3.7.0 | compose internal-only `:8003`, 2g/2cpu | keep | internal-only; `INTERNAL_OCR_TOKEN`; 10 MiB/6000 px/allowlist validated pre-model; `OCR_CAPABILITY_CONFIRMED` gate (ships `false` — dependents never gate on it) |
| `laya` | Guardrail evaluator (model judge) | `laya/{app,config,engine,mapping}.py` | `POST /evaluate {text, categories[]}` → `{verdict, confidence, matched, reason, latency_ms, model_version}`; 413 over 64 k chars; 503 when not ready (never `allow` on failure) | called by platform-workspace guardrail path (`LAYA_URL`, 30 s health TTL, sem 20) | none | backend caches `/health` 30 s | checkpoint load (minutes; 120 s start period) | `laya_model_cache` vol | Python FastAPI + `laya==0.4.22`, torch CPU | compose `:8001` loopback debug affordance, 4g/2cpu, net `ml` | keep | loopback/internal; `LAYA_TIMEOUT_MS` (default 5000 ≥ P95); unknown categories unevaluated-never-matched |
| `storage-postgres` | System of record (~100 tables, 41 model files, 20-migration linear chain head `db12_index_debt_close`) | `backend/src/tollms/models/*.py`, `backend/alembic/versions/*` | PG wire `:5432` | — | all domains (Owner-XOR per table; single `QueuePool` engine; `get_db` never commits — callers own commit; outbox append same-txn) | — | vacuum/checkpoint | — | Postgres 17 | compose `postgres`, 2g/2cpu, vol `postgres_data` | keep | app-level enforcement (no RLS — revisit only on demonstrated bypass); KEK rotation runbook lands at cutover |
| `storage-valkey` | Cache, auth sessions, locks, rate-limit, Streams | `services/cache/keys.py` (`tollma:*`), `services/outbox/relay.py` (XADD `tollma:events`) | RESP `:6379` appendonly | — | — | sessions/verify/oauth, provider/model/repository caches, conversation/generation state, key tombstones, usage mirrors (TTL), `LOCK_*` ×4 | AOF persist | — | Valkey 8 | compose `valkey`, 512 m/1cpu | keep | sha256 abuse counters (no PII); tombstones are invalidation, not truth |
| `storage-qdrant` | Vectors only | `services/kb/qdrant_store.py` (collections `<kind>__<model_key>`, `PAYLOAD_KEYS=(org_id,user_id,kb_id,doc_id,chunk_id,embedding_model_id)` — no text, no secrets) | REST `:6333` internal-only | — | chunk metadata in PG; vectors here | — | — | — | Qdrant v1.12.4 | compose internal-only, 4g/2cpu | keep | tenant check `check_payload()` org/user scoping; unreachable = fail-closed per-request, never boot-gating |
| `frontend` | Operator UI (dev server day-to-day; compose image is fallback) | `frontend/src/**` (Next 16.5.1 + React 19 + zustand) | — (client; SSR via `BACKEND_URL`, browser via `NEXT_PUBLIC_API_URL`) | — | — (via BFF/API) | — | — | compose `platform-workspace` healthy (no profile; R-1 cutover) / host dev → `platform-workspace:8000` | TypeScript | compose default `:3000` (no profile) OR host `next dev :3000` | — | session cookie; `BACKEND_URL=http://platform-workspace:8000` |
| `landing` | Static marketing export (no backend calls) | `landing/**` (Next 16.3.5) | none | `sync:providers` dev-only script | none | none | — | none | TypeScript | GitHub Pages (`deploy-pages.yml`), NOT compose | — | — |
| `migrate` | One-shot schema migration | `alembic upgrade heads` (same backend image) | — | gated by `service_completed_successfully` (gateway-python-legacy + provider-runtime + platform-workspace + gateway) | schema DDL only | — | exits | postgres | Python/alembic | compose `restart: no`, 2g/1cpu | — | — |

## §5.2 C4 + sequence diagrams

### C4 service ownership (APPROVED-TARGET)

```mermaid
flowchart LR
    subgraph Edge["Edge - untrusted"]
        GWPY["gateway-python-legacy<br/>sweep + promptlog - rollback only"]
        GWRS["gateway Rust<br/>Valkey only - prod edge"]
    end
    subgraph Exec["Execution - semi-trusted"]
        RUN["provider-runtime<br/>cache only - zero DB at cutover"]
    end
    subgraph Core["Core - trusted"]
        PLAT["platform-workspace<br/>schedulers relay ingest promptlog"]
        MONO["monolith - DELETED<br/>R-1 COMPLETE"]
    end
    subgraph Data["Data"]
        PG["Postgres"]
        VAL["Valkey"]
        QD["Qdrant"]
    end
    GWPY -->|mediate invoke-broker-catalog| PLAT
    GWRS -->|mediate invoke-broker-catalog| PLAT
    GWPY -.->|CUTOVER invoke else same-process| RUN
    GWRS -->|POST invoke| RUN
    RUN -->|redeem-resolve N-01| PLAT
    MONO -.->|deleted R-1 COMPLETE, no traffic| PG
    PLAT -->|direct| PG
    GWPY -->|sweep rows only| PG
    RUN -.->|borrowed until CUTOVER| PG
    GWRS -.->|never| PG
    PLAT --> VAL
    PLAT --> QD
    GWPY --> VAL
    RUN --> VAL
    GWRS --> VAL
```

### Sequence — non-stream chat (B1 public, APPROVED-TARGET)

```mermaid
sequenceDiagram
    participant B as Browser
    participant G as gateway Rust
    participant P as platform-workspace
    participant R as provider-runtime
    B->>G: POST /v1/chat/completions stream:false + key
    G->>P: GET key-context hash-on-wire
    P-->>G: KeyContext 30s TTL
    G->>P: POST budget-reserve
    P-->>G: 201 hold
    G->>P: POST credential-mint
    P-->>G: cred-ref 60s
    G->>R: POST /internal/v1/invoke + ref
    R->>P: POST credential/redeem
    P->>P: GETDEL atomic consume + bind check
    P->>P: read providers row + decrypt server-side
    P-->>R: material never logged
    R-->>G: JSON completion
    G->>P: POST ledger-append + prompt-log
    G->>P: POST budget-settle/refund
    G-->>B: JSON + done
```

### Sequence — streaming chat (B1 public SSE, APPROVED-TARGET)

```mermaid
sequenceDiagram
    participant B as Browser
    participant G as gateway Rust
    participant R as provider-runtime
    participant P as platform-workspace
    B->>G: POST /v1/chat/completions stream:true + key
    G->>P: key-context + reserve + mint
    P-->>G: ctx + hold + cred-ref
    G->>R: POST invoke SSE
    R-->>G: SSE data frames
    G-->>B: SSE stream (data frames + [DONE])
    G->>P: ledger-append + settle/refund
```

B1 only — B2 session-stream (start/reattach/cancel) stays Python-only (02 L-06/VS-04).

### Trust boundary

```mermaid
flowchart TB
    subgraph UNTRUSTED["Untrusted"]
        B["browser - external client"]
        GPY["gateway-python-legacy rollback"]
        GRS["gateway Rust prod edge"]
    end
    subgraph SEMI["Semi-trusted - Valkey only"]
        RUN["provider-runtime"]
    end
    subgraph TRUSTED["Trusted - PG direct"]
        PLAT["platform-workspace"]
    end
    B -->|session cookie - BYOK key| GPY
    B -->|Bearer key| GRS
    GPY -->|JWT-or-token + X-Service-Name + X-Request-ID| PLAT
    GRS -->|same + deadline-version| PLAT
    GPY -->|invoke + cred-ref| RUN
    GRS -->|invoke + cred-ref| RUN
    RUN -->|redeem-resolve N-01| PLAT
    PLAT -->|HTTPS adapters| LLM["LLM providers"]
```

Boundary rules: edge never reads owner tables except the gateway sweep;
runtime never mints; platform never trusts edge without `require_internal_auth`
+ N-01 + `X-Request-ID` match; secrets never cross in logs (purpose-only audit).

## §5.3 INVESTIGATE / Partial rows + owner decision points

| ID | Item | State | What is known | What is unknown (spike/probe) | Owner + decision |
|---|---|---|---|---|---|
| I-1 | Vertex adapter (`adapters/gemini.py:264`, `google-auth>=2.0`) | INVESTIGATE | REST mapping is `RUST_DIRECT`-shaped; blocked on GCP credential flow parity (token refresh, ADC, region endpoints) + live probe access | Rust `reqwest` + `jsonwebtoken` flow vs `google-auth` refresh semantics; measured parity on live GCP | backend (Python reference) + rust (spike branch); register `03` §7 row updates only on measured evidence. **No default port.** |
| I-2 | Prompt-cache / prompt-log capture path (M-04: `services/prompt_logging/capture.py:145-252` ↔ `tollma:conversation:usage:*` ↔ analytics rollups) | INVESTIGATE | Both sides live; unresolved whether capture duplicates or feeds usage aggregation | Trace one chat turn capture → `prompt_logs` row → usage cache → analytics rollup before classifying | platform-workspace owner runs the probe; do NOT consolidate blind (`02` M-04). |
| I-3 | Gateway-rs PG absence | Partial (by design, not a gap) | Rust holds no PG engine; all persistence via HTTP seams; `depends_on postgres healthy` is a boot gate only | — | Ratified. Do not add sqlx/diesel to S1 (C-01/C-24). |
| I-4 | Provider-runtime borrowed provider-row read (`db/session.py:7`, `LocalCredentialProvider`) | Partial (MIGRATION-ONLY) | Same-process borrow for the platform-owned provider read; BE-09 moved the read platform-side | Zero borrowed reads for 1 release (R-2 precondition) | provider-runtime + platform owners; cutover deletes the borrow → zero DB connections. |
| I-5 | OCR capability gate (`OCR_CAPABILITY_CONFIRMED=false` ships in `.env.example`) | Partial | Paddle stack live; KB ingest degrades gracefully (job→failed) | Extraction verified in target env | Sidecar owner flips flag only after in-env extraction proof; dependents never gate on it. |
| I-6 | `embedding_models` partition (platform registry semantics vs workspace mount) | INVESTIGATE | Both evidenced; ADRs do not resolve (`SERVICE_OWNERSHIP.md` §5 UNKNOWN) | Single partition decision | **Owner decision point W-2**: platform owns registry semantics; workspace owns the mount — record the seam as the read path (mirrors C-09/C-10 pattern) or escalate to ADR. |

No other INVESTIGATE rows. Everything else in §5.1 is decided.

## Validation performed (read-only + target-only fence)

1. Compose placement re-verified (R-1 cutover): default `up` runs gateway
   (Rust `:8101` live) + gateway-python-legacy (`:8103` fallback) +
   provider-runtime + platform-workspace (sole `:8000` holder) + data + sidecars;
   no profiles (monolith deleted; `gateway` has no profile).
2. Lifespan matrix re-checked: sweep = gateway only
   (`gateway_app/main.py:62,72` vs `platform_app/main.py:110-111` NEVER);
   schedulers + relay + ingest = platform only (`lifespan.py:57-89`);
   runtime Valkey-only (`runtime_app/main.py:42-50`); gateway tokio-only.
3. `python3 -c` fence sanity + `git diff --check` on this file (below).
