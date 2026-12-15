# ToLLma Target Architecture (BUILD-B)

- Status: **TARGET** — desired end-state, not current behavior. Current behavior lives in
  `docs/architecture/TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md` (do not edit that file).
  Every section below is labeled **TARGET** unless it cites current evidence as its baseline.
- Baseline verified against: `docker-compose.yml` (14 services, loopback ports),
  `backend/apps/gateway_app/main.py`, `backend/apps/platform_app/main.py`,
  `backend/apps/runtime_app/main.py`, `backend/src/tollms/services/clients/transport.py`,
  `rust/gateway/src/main.rs` (25s drain), `rust/gateway/src/upstream.rs` (SSE cap),
  `backend/src/tollms/services/outbox/relay.py`,
  `backend/src/tollms/services/prompt_logging/queue.py`,
  `backend/src/tollms/services/kb/ingestion.py`,
  `docs/architecture/API_CONTRACTS.md` (24 schemas),
  `docs/architecture/SERVICE_OWNERSHIP.md` (legacy inventory — distinct from
  `TOLLMA_SERVICE_OWNERSHIP.md`), `docs/architecture/DATA_OWNERSHIP.md`
  (legacy inventory — distinct from `TOLLMA_DATA_OWNERSHIP.md`).
- Rule: **no new services, no new infra, no compose edits, no prod claims.**
  A new service appears below ONLY with a demonstrated gap — none is demonstrated,
  so none appears.

Legend: `[T]` = target (not yet cut over) · `[C]` = current (verified) · `---` = live call ·
`-.->` = CUTOVER-only HTTP (same-process fallback today).

## 1. Hybrid Python/Rust strategy — why (TARGET decision, recorded)

- **Rust at the edge only (S1).** Highest fan-out, stateless-except-Valkey,
  money/security-critical path (auth → reserve → invoke → settle). Tokio + Axum +
  reqwest + redis gives bounded drain, cheap concurrency, no per-request PG.
- **Python everywhere else.** Provider adapters are five tested wire protocols
  (OpenAI/Anthropic/Gemini/Vertex/Bedrock+CUSTOM) — largest port cost, least gain.
  Platform/workspace is CRUD-heavy with no CPU pressure. Sidecars are
  ecosystem-bound (sentence-transformers, PaddleOCR, checkpoint inference).
- **Strangle, never rewrite.** Each extraction independently shippable and
  reversible; rollback is a compose/env change, never a data migration.

## 2. TARGET C4 — service responsibilities

```mermaid
flowchart TB
    subgraph EDGE["S1 edge [T] Rust gateway = prod edge"]
        GWRS["gateway-rs<br/>Axum chat-first edge<br/>Valkey-only, no PG/Qdrant/S3"]
    end
    subgraph LEGACY["S1 legacy [C] gateway-python-legacy = prod edge until cutover"]
        GWPY["gateway-py :8101<br/>health + public + gateway/chat + attachments<br/>owns stale-generation sweep"]
    end
    subgraph RUNTIME["S2 provider-runtime [C code / T wiring]"]
        RUN["provider-runtime :8102<br/>invoke + probe only<br/>Valkey-only lifespan"]
    end
    subgraph PLAT["S3+S4 platform-workspace [C+T] one process"]
        PLW["platform-workspace :8000<br/>owns schedulers + outbox-relay + KB-ingest + purge"]
    end
    subgraph SIDE["Sidecars [C, unchanged]"]
        EMBD["embd :8002 router"]
        TEI["tei :80 exec behind embd"]
        OCR["ocr :8003 extract"]
        LAYA["laya :8001 guardrail eval"]
        QD["Qdrant :6333 vectors"]
    end
    subgraph DATA["Data [C, unchanged]"]
        PG["Postgres :5432 system of record"]
        VAL["Valkey :6379 cache/locks/stream"]
    end
    GWRS -- "[T] POST /internal/v1/invoke<br/>JWT-or-token" --> RUN
    GWRS -- "[T] broker + catalog seams<br/>JWT-or-token" --> PLW
    GWPY -.->"[T CUTOVER] same internal set<br/>same-process fallback today" --> RUN
    GWPY -.->"[T CUTOVER] platform+workspace seams" --> PLW
    RUN -- "[T] credential resolve/redeem<br/>runtime-only N-01" --> PLW
    PLW --> PG
    PLW --> VAL
    GWPY --> PG
    GWRS --> VAL
    RUN --> VAL
    PLW --> EMBD --> TEI
    PLW --> OCR
    PLW --> LAYA
    PLW --> QD
```

### 2.1 S1 Rust gateway (TARGET prod edge)

- **Scope:** chat-first edge. Public `/v1/*` key-auth API + in-app
  `/api/v1/gateway/*`, `/api/v1/chat/*` (stream/reattach/cancel/status/by-client),
  pickers, attachments uplink. Images/video stay `422 not_implemented` until a
  demonstrated need (no scope growth by default).
- **Statelessness:** Valkey-only (`limits` + `idempotency` + spend-fallback keys).
  No PG engine, no Qdrant, no S3. No sqlx/diesel.
- **Auth:** service JWT (HS256, 60s TTL/leeway) **or** `INTERNAL_SERVICE_TOKEN`
  Bearer / `X-Internal-Token`, plus `X-Request-ID` match gate,
  `X-Deadline-Ms`, `X-Service-Name/Version` headers (`transport.py`, `internal_auth.py`).
- **Seams:** broker (`key-context`, `spend-snapshot`, `budget-reserve|settle|refund`,
  `pool-check`, `credential-mint`, `ledger-append api_request_logs`,
  `prompt-log-append`) + catalog (`model-entry`, `model-list`, `pricing-snapshot`,
  `ledger-append request_logs/messages`, `guardrail-eval`, `summarize`).
- **SSE caps:** `MAX_SSE_FRAME_BYTES` 256 KiB (`upstream.rs:436`); terminal
  `usage` drained to end-of-stream; non-stream path collects JSON.
- **Readiness gate [T]:** startup probe gate — serve only after platform +
  provider report healthy (`depends_on` already encodes this in compose for the
  shadow; cutover keeps the gate, never weakens it).
- **Drain [C]:** 25s `SHUTDOWN_DRAIN_TIMEOUT` under 30s `stop_grace_period`
  (`rust/gateway/src/main.rs:45-47`). In-flight SSE cancels on drain expiry;
  settle-after-shutdown is best-effort.

### 2.2 S1 legacy Python gateway (CURRENT prod edge, TARGET rollback)

- **Mounts ONLY:** `health` + `public_gateway` + `gateway/gateway_chat` +
  `attachments` (`backend/apps/gateway_app/main.py:30-35,140-144`). No KB,
  no Qdrant data path (its `depends_on qdrant` is boot-ordering only).
- **Owns:** stale-generation sweep (`QUEUED/RUNNING → FAILED` on restart) +
  non-durable active-state clear + promptlog writer thread. Schedulers are
  explicitly NOT started here.
- **TARGET:** stays the rollback edge through cutover; retires only on Rust
  parity gates (route parity per `API_CONTRACTS.md §1`, incl. `x-api-key`,
  `/v1/me`, `/v1/models`, stream/cancel/reattach, media bytes, video-path choice).

### 2.3 S3+S4 platform-workspace (CURRENT one process, TARGET stays one process)

- **Owns:** all schedulers (jobs ×9 + model-repo 6h sync), outbox-relay thread,
  KB-ingest worker thread, KB purge backends — and **runs** (not owns) the
  promptlog writer queue (`platform_app/main.py:105-127`; `api/lifespan.py`;
  both gateways enqueue via the workspace client per `SERVICE_OWNERSHIP.md:45`).
- **Gateway-OWNED mounts marked for removal post-cutover [T]:**
  `gateway_router`, `chat_router`, `public_gateway_router`
  (`platform_app/main.py:44-45,62,189-190,208`) serve only bootability today;
  delete from this app after edge cutover. No behavior change before then.
- **Split rule:** S3+S4 stay one deployable — no S3/S4 physical split without a
  demonstrated trigger (deploy cadence or team size). No decision taken now.

### 2.4 S2 provider-runtime (TARGET zero-engine)

- **Owns:** `POST /internal/v1/invoke` (unary + SSE) + `/probe`, `GET /health/live|ready`.
  Lifespan is Valkey-only (probe-cache); no schedulers, no generation state
  (`runtime_app/main.py:1-11,41-50`).
- **Credentials [T]:** redeem/resolve `credential_ref` via platform
  (`credential/resolve`, `credential/redeem`, runtime-only N-01 gate). Same-process
  `LocalCredentialProvider` borrow (`db/session.py`, `runtime_app/main.py:1-11`)
  is deleted at CUTOVER — afterwards this service opens **zero DB connections**.
- **Timeouts:** invoke = `min(X-Deadline-Ms, family)` (120/120/180/300s);
  unary internal reads/appends keep the **50s SLO** (`transport.py:38`).

## 3. Background workers (TARGET contracts)

| Worker (owner: platform-workspace, gateway owns sweep only) | TARGET contract |
|---|---|
| Outbox relay | At-least-once `outbox_events → XADD tollma:events` (`MAXLEN ~100k`);
  crash-between-XADD-and-mark replays — **consumers MUST dedupe on
  `(request_id, event_id)`**. No consumer group exists today (`relay.py:17-22`);
  introduce group + XACK + MINID trimming ONLY when a second consumer is
  demonstrated (default: keep current + publish this contract). No NATS/Kafka. |
| Prompt-log queue | Best-effort bounded (`maxsize`, drop-not-block, 1 retry then drop +
  counter). Never blocks the request path; drops are counted, never secret-bearing. |
| KB ingest | Exactly-once-claim: `kb_ingest_jobs queued→running→done\|failed` + dup-claim
  returns existing `done` (`ingestion.py:473-496`); single-active guarded by
  `LOCK_KB_INGEST` Valkey lock. |
| Schedulers | APScheduler jobs + repo sync, single-active-by-Valkey-lock
  (`tollma:lock:*`: repo-sync, scheduler, outbox, KB-ingest). Fail polarity
  preserved exactly on split. |

## 4. Sidecars (CURRENT, unchanged; TARGET = same + pooling fix)

- **embd :8002** — embedding router (ST + TEI backends). **tei :80** — text-embedding
  execution, reachable ONLY via embd (no backend contract learns TEI exists).
- **ocr :8003** — PaddleOCR extraction, capability-gated. **laya :8001** — guardrail
  evaluator, loopback debug affordance, never public.
- **Qdrant :6333** — vectors only; PG owns chunk metadata; unreachable = fail-closed
  per-request, never boot-gating.
- **Auth:** sidecars are unauthenticated **by network isolation** (private `ml` /
  `app-data` nets, no host ports) + `INTERNAL_EMBED_TOKEN` / `INTERNAL_OCR_TOKEN`
  where implemented. Recorded as intentional, not a gap.
- **Pooling fix [T, code-only]:** reuse one pooled `httpx.AsyncClient` per loop
  (50s unary SLO, keep-alive under uvicorn 5s) instead of per-call clients
  (`transport.py:11-61`, PT-01). No new infra.

## 5. DB ownership (TARGET decisions, recorded)

- **Postgres = system of record for all domains.** Owner-XOR: exactly one writer
  per table (matrix in `DATA_OWNERSHIP.md §1`). S1 owns no tables (ledger via
  `ledger-append`); S2 owns no tables (zero-engine after CUTOVER).
- **No RLS decision recorded:** RLS is NOT adopted. Enforcement stays at app-level
  (membership/owner checks + internal-auth gates). Revisit only with a
  demonstrated cross-service bypass.
- **Budget-scope typing fix [T]:** money is Decimal-as-string per-1M on the wire;
  Valkey-internal micro-USD integers only; `null` = unknown/unpriced, never zero.
  `spend_snapshot.spent_usd` is string-only (`API_CONTRACTS.md §2-§4`).
  Owning phase: ROADMAP P0 (contract freeze covers the money-as-string wire).
- **Conversation org-scope decision [T]:** scoped `model-entry` POST carries
  `user_id` + `org_ids`; `org_ids` MUST equal the key's own org (`[key.org_id]`)
  for org keys, empty for personal keys; `org_ids`-without-`user_id` → 422;
  invisible model → 404, never global fallback (`API_CONTRACTS.md §2` caller rule).
  Owning phase: ROADMAP P5 item 8 (org cap + owner-scope parity).
- **Schemas:** one Postgres 17 instance; schema-per-service (`gateway`/`platform`/
  `workspace`) + per-service Alembic chains is the TARGET; no destructive DDL
  before dual-write validation (`DATA_OWNERSHIP.md §4`). Single head stays green.

## 6. Events / queues (TARGET: keep current + consumer contract)

- Keep PG outbox → Valkey Streams (`tollma:events`) as the ONLY event path.
  Introduce a broker (Streams consumer-group, NATS, Kafka) ONLY on an
  evidence-backed gap (a real second consumer or measured loss) — **default:
  keep current**. The at-least-once + `(request_id, event_id)` dedupe contract
  (§3) is the interface a future consumer codes against.

## 7. Service contracts (TARGET: frozen, stable)

- **24 schemas frozen** (`docs/migration/contracts/*.schema.json`,
  `API_CONTRACTS.md §2-§3`): `request_context`, `unified_provider_request`,
  `provider_stream_chunk/response/error`, `key_context`, `spend_snapshot`,
  `probe`, `credential_mint/redeem/resolve`, `model_entry` (+`_post`),
  `pricing_snapshot`, `model_list`, `budget_reservation/settlement/refund`,
  `pool_check`, `guardrail_verdict`, `ledger_append`, `prompt_log_append`,
  `generation_lifecycle`, `usage_record`. Additive-only within v1; breaking =
  new major; ledger rows send no undeclared fields.
- **CUTOVER-only URL activation plan [T]:** set `PROVIDER_RUNTIME_BASE_URL` /
  `PLATFORM_BASE_URL` / `WORKSPACE_BASE_URL` to flip gateway→runtime/platform
  HTTP; unset = same-process fallback. `platform-workspace` deliberately leaves
  PLATFORM/WORKSPACE URLs unset (single uvicorn worker would self-deadlock).
  `check_pools` / `enqueue_promptlog` HTTP-cut stays CUTOVER-only; same-process
  is authoritative today.
- **50s SLO kept** for unary internal calls; bounded 3-attempt retry on safe
  codes only, never after client-visible bytes; idempotency: winner executes,
  fingerprint mismatch → 422, in-flight dup waits 30s → 409, completed dup
  replays with zero provider I/O.

## 8. Security boundaries (TARGET)

- **JWT-or-token everywhere internal:** service JWT (HS256 60s) or
  `INTERNAL_SERVICE_TOKEN`, `X-Service-Name` allow-lists (N-01: mint =
  gateway-only, redeem/resolve = runtime-only), `X-Request-ID` match gates.
- **N-01 gates [T]:** caller allow-lists enforced per route family; unknown
  callers rejected; version header carried.
- **mTLS [T remainder]:** mTLS + `X-Service-Version` enforcement are the
  recorded CUTOVER remainders — land them at cutover, not before.
- **Egress pinning:** TLS terminates outside compose; providers reached via
  pinned per-family HTTPS adapters; KEK-sealed provider credentials.
- **KEK rotation runbook [T]:** rotation procedure + drill lands with cutover
  (no prod KEK rotation without owner authorization before then).

## 9. Deployment topology (TARGET = dev compose as-is)

```mermaid
flowchart LR
    subgraph PUB["Loopback-only 127.0.0.1 [C, unchanged]"]
        F3000["frontend :3000<br/>monolith profile"]
        P8000["platform-workspace :8000<br/>[C] double-claims BACKEND_PORT"]
        G8101["gateway-py :8101 [C prod edge]"]
        R8102["provider-runtime :8102"]
        R8103["gateway-rs :8103 [C shadow / T prod edge]"]
        PG5432["postgres :5432"]
        V6379["valkey :6379"]
    end
    subgraph PRIV["Internal-only, no host port [C, unchanged]"]
        Q["qdrant :6333"]
        E["embd :8002"]
        T["tei :80"]
        O["ocr :8003"]
    end
    G8101 -.-> R8102
    G8101 -.-> P8000
    R8103 -- "[T] same edges, cut over" --> R8102
    R8103 --> P8000
```

- Dev compose as-is: 14 services, `edge` / `app-data` / `ml` nets, loopback
  bindings, health + `depends_on` + profiles (`monolith`, `rust-gateway`).
- **No new infra** (no K8s, no mesh, no broker, no Triton/GPU).
  **No prod claims, no compose edits in this doc.**
