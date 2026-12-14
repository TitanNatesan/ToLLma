# ToLLma Service Connection Architecture

> Single-file connection map: which service talks to which, over what protocol, on which
> port/network, and who owns what data. Container names, ports, and routes below were
> re-verified against the repo (see §15 source references). Anything not verifiable is
> listed in §14, never drawn as fact.

## 1. Overview

- `docker-compose.yml` is the **single compose file** (14 services). No multi-file overlay.
- **Production traffic**: browser → `frontend` (or host `next dev :3000`) →
  `platform-workspace` (`:8000`) or `gateway-python-legacy` (`:8101`). `gateway-rs`
  (`:8103`) is **shadow only** (`rust-gateway` profile), never production traffic.
- **Split direction**: HTTP cutover is staged behind `PROVIDER_RUNTIME_BASE_URL` /
  `PLATFORM_BASE_URL` / `WORKSPACE_BASE_URL` (`transport.py`); unset = same-process.
  `platform-workspace` deliberately leaves PLATFORM/WORKSPACE URLs **unset** (self-call
  would deadlock its single uvicorn worker).
- **Data rule**: Postgres = system of record (direct PG only from monolith,
  platform-workspace, gateway-python-legacy; **never** runtime-app
  (same-process SessionLocal borrow until CUTOVER — `db/session.py:1-9`,
  `runtime_app/main.py:1-11`) or gateway-rs).
  Valkey = cache/sessions/locks/streams (all app tiers + Rust). Qdrant = vectors only
  (httpx REST, PG owns metadata). No S3 (only Bedrock boto3 LLM). Local disk =
  `storage/uploads` + KB blobs.
- **Internal auth**: service JWT (HS256, 60s TTL/leeway) **or** `INTERNAL_SERVICE_TOKEN`
  Bearer / `X-Internal-Token`; N-01 `X-Service-Name` allow-lists per route family;
  `X-Request-ID` match gate on internal POST routes.

## 2. Diagram A — Complete system

Legend: solid = live, dotted = absent/borrowed, tags = opt-in/shadow/profile-gated.

```mermaid
flowchart LR
    subgraph Client["Client tier"]
        BROWSER["Browser<br/>Next.js UI<br/>host :3000"]
        EXTCLIENT["External API client<br/>BYOK key<br/>any host"]
    end
    subgraph Gateway["Gateway edge"]
        GWPY["gateway-python-legacy<br/>Python FastAPI edge<br/>cont 8000 / host 8101"]
        GWRS["gateway-rs SHADOW<br/>Rust Axum edge<br/>cont 8000 / host 8103"]
    end
    subgraph AppPlat["Application + Platform"]
        MONO["backend MONOLITH opt-in<br/>Python FastAPI all-routers<br/>cont 8000 / host 8000"]
        PLAT["platform-workspace<br/>Python FastAPI platform+workspace<br/>cont 8000 / host 8000"]
        RUN["provider-runtime<br/>Python FastAPI invoke+probe<br/>cont 8000 / host 8102"]
    end
    subgraph AI["AI sidecars internal-only"]
        EMBD["embd ST+TEI router<br/>Python FastAPI<br/>cont 8002 no host port"]
        TEI["tei HF TEI cpu<br/>Rust service<br/>cont 80 no host port"]
        OCR["ocr PaddleOCR<br/>Python FastAPI<br/>cont 8003 no host port"]
        LAYA["laya guardrail LOOPBACK<br/>Python model server<br/>cont 8001 host 127.0.0.1:8001"]
    end
    subgraph Data["Data + storage"]
        PG["postgres PG17<br/>system of record<br/>cont 5432 host 5432"]
        VAL["valkey Valkey 8<br/>cache sessions locks stream<br/>cont 6379 host 6379"]
        QD["qdrant v1.12.4<br/>vector index<br/>cont 6333 no host port"]
        DISK["local disk<br/>storage/uploads + KB blobs<br/>volumes"]
    end
    subgraph External["External providers"]
        LLM["OpenAI Anthropic Gemini Vertex Bedrock CUSTOM<br/>HTTPS adapters"]
        MOD["OpenAI Moderation<br/>HTTPS guardrail kind"]
        OAUTH["Google OAuth<br/>HTTPS login"]
        SMTP["SMTP<br/>TCP email"]
        MDOTDEV["models.dev<br/>HTTPS catalog sync"]
        MCP["MCP tool servers<br/>SSE or streamable-http"]
    end

    BROWSER -->|"HTTP fetch SSE credentials:include tollma_session=1<br/>apiBase BACKEND_URL or NEXT_PUBLIC_API_URL (TLS terminates outside compose)"| MONO
    BROWSER -->|"HTTP fetch SSE credentials:include tollma_session=1<br/>same"| PLAT
    BROWSER -->|"HTTP fetch chat+attachments<br/>same auth"| GWPY
    EXTCLIENT -->|"HTTPS Bearer key or x-api-key<br/>POST /v1/* stream:true SSE"| GWPY
    EXTCLIENT -->|"HTTPS Bearer key SHADOW<br/>same shapes"| GWRS
    GWRS -->|"HTTP POST /internal/v1/invoke JWT-or-token<br/>x-request-id x-deadline-ms"| RUN
    GWRS -->|"HTTP GET key-context pool-check<br/>POST budget-reserve settle refund credential-mint<br/>ledger-append api_request_logs"| PLAT
    GWRS -->|"HTTP POST model-entry model-list guardrail-eval<br/>ledger-append request_logs prompt-log-append"| PLAT
    GWPY -->|"HTTP POST /internal/v1/invoke CUTOVER<br/>same-process fallback when unset"| RUN
    GWPY -->|"HTTP platform+workspace seams CUTOVER<br/>same-process fallback when unset"| PLAT
    RUN -->|"HTTP POST /internal/v1/credential/resolve redeem<br/>JWT-or-token"| PLAT
    RUN -->|"HTTPS provider APIs<br/>per-adapter timeouts"| LLM
    PLAT -->|"HTTPS provider APIs monolith paths"| LLM
    PLAT -->|"HTTPS moderation"| MOD
    PLAT -->|"HTTPS OAuth"| OAUTH
    PLAT -->|"TCP SMTP"| SMTP
    PLAT -->|"HTTPS 6h sync"| MDOTDEV
    PLAT -->|"SSE or streamable-http tool calls"| MCP
    PLAT -->|"HTTP POST /v1/embeddings"| EMBD
    PLAT -->|"HTTP POST /v1/extract"| OCR
    PLAT -->|"HTTP POST /evaluate"| LAYA
    EMBD -->|"HTTP embeddings backend"| TEI
    MONO -->|"TCP SQL psycopg QueuePool"| PG
    PLAT -->|"TCP SQL psycopg QueuePool"| PG
    GWPY -->|"TCP SQL psycopg QueuePool"| PG
    MONO -->|"RESP redis.asyncio tollma: keys"| VAL
    PLAT -->|"RESP redis.asyncio tollma: keys"| VAL
    GWPY -->|"RESP redis.asyncio"| VAL
    RUN -->|"RESP probe-cache only"| VAL
    GWRS -->|"RESP rust redis limits idem only"| VAL
    PLAT -->|"HTTP REST httpx per-model collections"| QD
    MONO -->|"HTTP REST httpx"| QD
    PLAT -->|"local FS STORAGE_DIR"| DISK
    MONO -->|"local FS STORAGE_DIR"| DISK
```

## 3. Diagram B — Request lifecycle (chat generation)

```mermaid
flowchart TB
    U["1 Browser POST /api/v1/gateway/stream<br/>fetch credentials:include + key_id"]
    F["2 Frontend proxy gate<br/>tollma_session=1 else redirect /login"]
    A["3 Auth session cookie verify<br/>require_active_user + CSRF Origin check"]
    K["4 OPTIONAL profile-gated Org+budget pre-check<br/>budgets router owner scope"]
    R["5 Routing catalog model-entry<br/>owner-scoped row UUIDs allow-list"]
    GPRE["6 Guardrail PRE eval<br/>laya or openai_moderation or jev"]
    RSV["7 Budget RESERVE hold<br/>budget-reserve 201"]
    INV["8 Runtime INVOKE provider<br/>POST /internal/v1/invoke credential_ref unary-or-SSE"]
    LLM2["9 LLM streams tokens<br/>OpenAI Anthropic Gemini Vertex Bedrock CUSTOM"]
    STR["10a STREAM path SSE data frames<br/>GET /api/v1/gateway/stream/{id} reattach snapshot+live"]
    NON["10b NON-STREAM path JSON collect<br/>POST /api/v1/gateway/chat internal"]
    ACC["11 Accounting finalize usage<br/>estimate max-1 len/4 when missing"]
    LED["12 Ledger append + prompt-log enqueue<br/>POST ledger-append prompt-log-append"]
    SET["13 Budget SETTLE or REFUND<br/>settle on success refund on fail"]
    RESP["14 Response done frame<br/>usage cost finish_reason"]

    U --> F --> A --> K --> R --> GPRE --> RSV --> INV --> LLM2
    LLM2 --> STR --> ACC
    LLM2 --> NON --> ACC
    ACC --> LED --> SET --> RESP
```

Notes:

- Step 4 is **optional / profile-gated**: org/budget enforcement applies where the
  router mounts it, not on every edge (e.g. identity routes skip the model/limit
  pipeline).
- Step 10a vs 10b is exclusive: `stream:true` SSE (`fetch getReader`, `data:` JSON
  frames, `done` wins over `content`/`delta`) vs collected JSON. `GET
  /api/admin/health/stream` (SSE ~2s frames) and `GET /api/v1/agent-runs/{id}/events`
  (SSE) are separate admin/agent streams, not the chat path.
- No WebSocket anywhere (fetch/XHR/EventSource only).

## 4. Diagram C — Data ownership

Legend: solid = live, dotted = absent/borrowed, tags = opt-in/shadow/profile-gated.

```mermaid
flowchart LR
    subgraph PGOWN["Postgres PG17 system of record"]
        PGD["20 migrations consolidated schema<br/>auth orgs keys budgets providers<br/>models repo conversations generations<br/>kb prompt_logs request_logs<br/>outbox_events tools mcp agents evals"]
    end
    subgraph VALKEY["Valkey keyspaces tollma: prefix"]
        VK1["providers models conversations<br/>sessions user_sessions oauth_state"]
        VK2["ratelimit login_attempts<br/>locks scheduler outbox kb_ingest"]
        VK3["streams tollma:events outbox relay<br/>generation active-state non-durable"]
        VK4["Rust limits idem keys<br/>spend fallback counters"]
    end
    subgraph QDRANT["Qdrant collections"]
        QC["per-model collections kind=kb_chunks<br/>httpx REST ensure upsert search delete"]
    end
    subgraph LOCAL["Local disk"]
        LD["STORAGE_DIR storage/uploads<br/>session attachments + KB blobs"]
    end

    MONO2["backend monolith"] -->|"direct SQL SessionLocal<br/>QueuePool sync psycopg"| PGD
    PLAT2["platform-workspace"] -->|"direct SQL SessionLocal<br/>owns schedulers outbox KB-ingest"| PGD
    GWPY2["gateway-python-legacy"] -->|"direct SQL sweep stale generations<br/>promptlog daemon"| PGD
    RUN2["provider-runtime"] -.->|"NO PG engine Valkey-only<br/>same-process borrow until CUTOVER"| PGD
    GWRS2["gateway-rs"] -.->|"NO PG no Qdrant no S3<br/>Rust redis client only"| PGD
    PLAT2 -->|"RESP cache.py keys.py"| VK1
    PLAT2 -->|"RESP locks + streams"| VK2
    PLAT2 -->|"XADD tollma:events BEST-EFFORT"| VK3
    GWRS2 -->|"RESP limits idem spend-fallback"| VK4
    RUN2 -->|"RESP probe-cache best-effort bypass"| VK1
    PLAT2 -->|"API-MEDIATED httpx REST<br/>PG owns metadata"| QC
    PLAT2 -->|"direct FS"| LD
```

Rules:

- **Direct PG**: monolith, platform-workspace, gateway-python-legacy only.
- **Never PG**: provider-runtime (Valkey-only by design; same-process
  SessionLocal borrow until CUTOVER — `db/session.py:1-9`,
  `runtime_app/main.py:1-11`), gateway-rs (no sqlx/diesel).
- **Never Qdrant/S3 from Rust**: Rust touches Valkey only; Qdrant REST lives in
  Python `kb/qdrant_store.py`; S3 does not exist (Bedrock via boto3 LLM only).
- **API-mediated**: catalog/ledger/guardrail/credential reads cross the split only
  via `/internal/v1/*` HTTP (or same-process fallback pre-cutover), never shared DB.

## 5. Diagram D — Internal communication

```mermaid
flowchart LR
    subgraph HTTP["Internal HTTP cont port 8000 all Python deployables"]
        I1["POST /internal/v1/invoke<br/>gateway to runtime<br/>unary JSON + SSE stream"]
        I2["GET key-context spend-snapshot<br/>POST budget-reserve settle refund pool-check<br/>broker partition"]
        I3["POST credential-mint redeem resolve<br/>N-01 gateway-only vs runtime-only"]
        I4["POST model-entry model-list<br/>ledger-append guardrail-eval prompt-log-append<br/>catalog partition"]
    end
    subgraph NETS["Compose networks"]
        EDGE["edge host-facing<br/>frontend backend gw-py gw-rs runtime platform"]
        APPDATA["app-data postgres valkey qdrant<br/>+ app clients"]
        ML["ml embd tei ocr laya<br/>+ app clients"]
    end
    subgraph JOBS["Background jobs platform-workspace ONLY"]
        J1["promptlog-queue daemon<br/>bounded Queue + worker thread"]
        J2["outbox-relay thread<br/>PG outbox_events to XADD tollma:events"]
        J3["KB-ingest worker thread<br/>queued to done|failed LOCK_KB_INGEST"]
        J4["schedulers model-repo-sync 6h + operations 9 jobs<br/>locks tollma:lock:*"]
        J5["generation sweep GATEWAY-OWNED<br/>QUEUED/RUNNING to FAILED on restart"]
    end
    subgraph AUTHZ["Internal authN/Z"]
        T1["service JWT HS256 60s TTL+leeway<br/>or INTERNAL_SERVICE_TOKEN Bearer"]
        T2["N-01 X-Service-Name allow-lists<br/>credential-mint gateway* s1-* only"]
        T3["X-Request-ID envelope match<br/>request_id header required"]
        T4["X-Deadline-Ms + X-Service-Version<br/>timeout + version headers"]
    end

    %% I1-I4 (internal HTTP), J1-J5 (background jobs), T1-T4 (authZ) are
    %% independent groups — see prose below. No cross-group invocation edges.
```

Details:

- **Independent groups (no chain edges)**: `platform_app` lifespan starts
  schedulers + pipelines + promptlog concurrently
  (`backend/apps/platform_app/main.py:105-127`); the generation sweep is
  gateway-lifespan-owned (`backend/apps/gateway_app/main.py:58-68`), not
  invoke-driven; the internal-auth gate is orthogonal to broker/catalog routing.
- **Container vs host ports**: the four API deployables (backend, gateway-py,
  runtime, platform) + gateway-rs listen on container `8000` (embd `8002`,
  ocr `8003`, tei `80`, laya `8001`, qdrant `6333`);
  host mapping differs (`8000` monolith/platform, `8101` gateway-py, `8102` runtime,
  `8103` gateway-rs). Internal DNS uses service names (`http://platform-workspace:8000`,
  `http://provider-runtime:8000`), never host ports.
- **Sync vs async jobs**: request path is async FastAPI; outbox-relay, KB-ingest, and
  promptlog-queue are background **threads** (bounded joins on shutdown); schedulers
  are APScheduler jobs; Rust gateway is tokio with startup probe gate + 25s drain
  (under compose 30s `stop_grace_period`).
- **Shared deps**: `redis.asyncio` client, httpx `AsyncClient` pool (50s internal
  SLO), SQLAlchemy sync `SessionLocal` via `asyncio.to_thread`, Bearer/token auth
  helpers, `X-Request-ID`/`X-Deadline-Ms` header builders.

## 6. Diagram E — Deployment topology

```mermaid
flowchart TB
    subgraph PUB["Published loopback-only 127.0.0.1"]
        P3000["frontend :3000<br/>profile monolith"]
        MONO8000["backend MONOLITH opt-in :8000<br/>double-claims BACKEND_PORT profile-gated"]
        PLAT8000["platform-workspace :8000<br/>double-claims BACKEND_PORT profile-gated"]
        P8101["gateway-python-legacy :8101"]
        P8102["provider-runtime :8102"]
        P8103["gateway-rs :8103 SHADOW<br/>profile rust-gateway"]
        P5432["postgres :5432"]
        P6379["valkey :6379"]
        P8001["laya :8001 loopback debug"]
    end
    subgraph INT["Internal-only no host port"]
        Q6333["qdrant :6333 app-data"]
        E8002["embd :8002 ml"]
        T80["tei :80 ml"]
        O8003["ocr :8003 ml"]
    end
    subgraph VOLS["Volumes"]
        V1["postgres_data valkey_data qdrant_data"]
        V2["embd_model_cache ocr-model-cache laya_model_cache"]
        V3["frontend_node_modules frontend_next"]
    end
    subgraph GATES["Health + depends_on + profiles"]
        H1["healthchecks every service<br/>ready gates platform+provider healthy"]
        H2["depends_on gateway-rs to postgres valkey migrate platform provider"]
        H3["profiles monolith backend+frontend rust-gateway gateway-rs"]
    end

    P3000 --> MONO8000
    P8101 --> P8102
    P8101 --> PLAT8000
    P8103 --> P8102
    P8103 --> PLAT8000
    PLAT8000 --> Q6333
    PLAT8000 --> E8002
    PLAT8000 --> O8003
    PLAT8000 --> P8001
    E8002 --> T80
    MONO8000 --> P5432
    MONO8000 --> P6379
    PLAT8000 --> P5432
    PLAT8000 --> P6379
```

## 7. Service inventory

| Component | Responsibility | Lang / framework | Runtime port | Protocol | Data touched | Depends on | Exposure |
|---|---|---|---|---|---|---|---|
| postgres (`tollms-postgres`) | System of record, 20 migrations | Postgres 17 image | cont `5432` / host `127.0.0.1:5432` | TCP SQL psycopg | all PG tables | none | loopback host port |
| backend (`tollms-backend`, **profile `monolith`**) | All-routers opt-in monolith | Python FastAPI uvicorn | cont `8000` / host `127.0.0.1:8000` | HTTPS browser + SQL + RESP + REST | PG direct, Valkey, Qdrant, disk | postgres, valkey healthy; qdrant/embd/ocr started | loopback host port |
| migrate (`tollms-migrate` one-shot) | `alembic upgrade heads`, then exit | Python alembic | none | SQL | PG schema | postgres healthy | no ports, no healthcheck |
| gateway-python-legacy (`tollms-gateway-python-legacy`) | Public provider API + in-app chat edge | Python FastAPI uvicorn | cont `8000` / host `127.0.0.1:8101` | HTTPS edge, HTTP `/internal/v1` cutover | PG direct (sweep), Valkey, Qdrant | postgres, valkey healthy; qdrant/embd/ocr started; migrate done | loopback host port |
| gateway-rs (`tollms-gateway-rs` SHADOW, **profile `rust-gateway`**) | Shadow Axum edge, no prod traffic | Rust Axum tokio | cont `8000` / host `127.0.0.1:8103` | HTTPS edge, HTTP internal, RESP | Valkey only | postgres, valkey healthy; migrate done; platform + provider healthy | loopback host port |
| provider-runtime (`tollms-provider-runtime`) | Versioned invoke + probe execution | Python FastAPI uvicorn | cont `8000` / host `127.0.0.1:8102` | HTTP `/internal/v1/invoke`, HTTPS out | Valkey probe-cache only | postgres, valkey healthy; qdrant/embd/ocr started; migrate done | loopback host port |
| platform-workspace (`tollms-platform-workspace`) | Platform + workspace routers, schedulers, outbox, KB-ingest | Python FastAPI uvicorn | cont `8000` / host `127.0.0.1:8000` | HTTPS app, HTTP internal seams | PG direct, Valkey, Qdrant, disk | postgres, valkey healthy; qdrant/embd/ocr started; migrate done | loopback host port |
| qdrant (`tollms-qdrant`) | Vector index | Qdrant v1.12.4 image | cont `6333`, no host port | HTTP REST `http://qdrant:6333` | vectors only | none | internal `app-data` only |
| embd (`tollms-embd`) | Embedding router (ST + TEI backends) | Python FastAPI | cont `8002`, no host port | HTTP `POST /v1/embeddings` Bearer `INTERNAL_EMBED_TOKEN` | model cache vol | none declared | internal `ml` only |
| tei (`tollms-tei`) | HF text-embeddings CPU sidecar | TEI 1.10.1 image | cont `80`, no host port | HTTP `http://tei:80` | read-only model cache | none (self-heals on cache) | internal `ml` only |
| ocr (`tollms-ocr`) | PaddleOCR extraction | Python FastAPI | cont `8003`, no host port | HTTP `POST /v1/extract` Bearer `INTERNAL_OCR_TOKEN` | model cache vol | none | internal `ml` only |
| laya (`tollms-laya`, loopback debug) | Guardrail evaluator | Python model server | cont `8001` / host `127.0.0.1:8001` | HTTP `POST /evaluate` | checkpoint cache | none | loopback host port (debug affordance) |
| valkey (`tollms-valkey`) | Cache, sessions, locks, streams | Valkey 8 image appendonly | cont `6379` / host `127.0.0.1:6379` | RESP | `tollma:*` keys + `tollma:events` | none | loopback host port |
| frontend (`tollms-frontend`, **profile `monolith`**) | Next.js UI (compose copy; day-to-day is host `next dev`) | Next.js Node 22 | cont `3000` / host `127.0.0.1:3000` | HTTP to `BACKEND_URL http://backend:8000` (TLS terminates outside compose) | none direct | backend healthy | loopback host port |

## 8. Communication matrix

| From → To | Protocol + endpoint | Purpose | Auth | Sync/async |
|---|---|---|---|---|
| Browser → frontend/backend | HTTPS fetch `credentials:include`, `apiBase()` | UI + API reads/writes | `tollma_session=1` presence + httpOnly session | sync request |
| Browser → gateway chat stream | `POST /api/v1/gateway/stream`, `GET /api/v1/gateway/stream/{id}`, fetch `getReader()` SSE `data:` frames | chat generation + reattach | session cookie + CSRF Origin | async stream |
| Browser → admin health stream | `GET /api/admin/health/stream` SSE `text/event-stream` (~2s frames) | health frames | session cookie | async SSE |
| Browser → agent-runs events | `GET /api/v1/agent-runs/{id}/events` fetch reader | run event stream | session cookie (+ optional Bearer) | async SSE |
| External → gateway-py / gateway-rs | `POST /v1/chat/completions` (`stream:true`), `/v1/responses`, `/v1/messages`, `GET /v1/me`, `GET /v1/models` | provider API | Bearer key or `x-api-key` (x-api-key wins) | sync / SSE |
| gateway-rs → provider-runtime | `POST {invoke}/internal/v1/invoke` unary + SSE (reqwest) | LLM execution | service JWT or `INTERNAL_SERVICE_TOKEN`, `x-request-id`, `x-deadline-ms`, `X-Service-Name/Version` | sync / stream |
| gateway-rs → platform broker | `GET /internal/v1/key-context`, `POST /internal/v1/pool-check`, `POST /internal/v1/budget-reserve|settle|refund`, `POST /internal/v1/ledger-append` (`api_request_logs`), `POST /internal/v1/prompt-log-append`, `POST /internal/v1/credential-mint` | auth/spend/pools/ledger/credential | same internal auth | sync |
| gateway-rs → platform catalog | `POST /internal/v1/model-entry`, `POST /internal/v1/model-list`, `POST /internal/v1/ledger-append` (`request_logs`), `POST /internal/v1/guardrail-eval` | catalog/ledger/guardrail | same internal auth | sync |
| gateway-py → runtime / platform | same `/internal/v1/*` via `clients/transport.py` httpx (50s SLO) | cutover execution | `INTERNAL_SERVICE_TOKEN` + `X-Request-ID` | sync / SSE |
| provider-runtime → platform | `POST /internal/v1/credential/resolve`, `POST /internal/v1/credential/redeem` (broker refs) | credential material | `require_internal_auth` + N-01 runtime-only gate | sync |
| platform → embd / ocr / laya | `POST /v1/embeddings`, `POST /v1/extract`, `POST /evaluate` (httpx) | embeddings / OCR / guardrail | `INTERNAL_EMBED_TOKEN` / `INTERNAL_OCR_TOKEN` / none | sync |
| embd → tei | HTTP `http://tei:80` (text BERT path; ST fallback) | embeddings compute | none (private `ml` net) | sync |
| platform → Qdrant | REST `http://qdrant:6333` ensure/upsert/search/delete | vector index | none (private `app-data` net) | sync |
| outbox-relay → Valkey | `XADD tollma:events` + trim `OUTBOX_STREAM_MAXLEN` | at-least-once event fan-out | none (private net) | background thread |
| platform → external LLM | per-adapter HTTPS (OpenAI/Anthropic/Gemini/Vertex/Bedrock/CUSTOM) | token generation | per-provider KEK-sealed credentials | sync / stream |
| platform → models.dev / Google / SMTP / MCP | HTTPS catalog sync, OAuth login, TCP SMTP, SSE/streamable-http tools | catalog/auth/mail/tools | OAuth secrets / SMTP creds / tool creds | sync |

## 9. Port + endpoint inventory

- **Host-published (all `127.0.0.1` loopback)**: `3000` frontend · `8000`
  backend/platform (double-claimed by design, profile-gated) · `8101` gateway-py ·
  `8102` runtime · `8103` gateway-rs shadow · `5432` postgres · `6379` valkey ·
  `8001` laya (debug affordance).
- **Internal-only**: qdrant `6333`, embd `8002`, tei `80`, ocr `8003` (no host ports).
- **Container listen**: the four API deployables (backend, gateway-py, runtime,
  platform) + gateway-rs listen on container `8000`; frontend listens `3000`;
  embd `8002` (`embd/Dockerfile:26-29`), ocr `8003`, tei `80`
  (`docker-compose.yml:377`), laya `8001`, qdrant `6333`.
- **Public edge routes (gateway)**: `GET /health*`, `/v1/*` key-auth API,
  `/api/v1/gateway/*` + `/api/v1/chat/*` in-app chat, `/api/v1/chat/attachments`
  uploads; Rust additionally `GET /v1/me`, `GET /v1/models`,
  `POST /api/v1/gateway/chat`, `422` on images routes (chat-first cutover scope).
- **Internal routes (`/internal/v1/*`)**: `invoke`, `key-context`, `spend-snapshot`,
  `budget-reserve|settle|refund`, `pool-check`, `credential-mint|redeem|resolve`,
  `model-entry`, `model-list`, `ledger-append` (both partitions),
  `prompt-log-append`, `guardrail-eval`, `summarize` (conversations internal).

## 10. DB / infra ownership

- **Postgres**: QueuePool sync engine (`db/session.py`), `pool_pre_ping`,
  env-sized pool; 20 alembic migrations; outbox `outbox_events` table +
  `kb_ingest_jobs` + ledger/prompt-log/budget/keys/providers/models tables.
- **Valkey**: `redis.asyncio` manager (`cache/client.py`); `tollma:` registry
  (`cache/keys.py`): provider/model/repository/conversation/usage/generation/session/
  sessions/oauth/ratelimit/login_attempts/analytics/search/share/keytomb/gateway/
  budget/virtual_key/org/metrics + `lock:*` (repo sync, scheduler, outbox relay,
  KB ingest) + `tollma:events` stream; Rust uses its own redis client for
  limits/idempotency/spend-fallback only.
- **Qdrant**: `HttpQdrantStore` httpx REST (no `qdrant-client` dep); per-model
  collections (`kind=kb_chunks`); PG owns chunk metadata; unreachable = fail-closed
  per-request, never boot-gating.
- **Local storage**: `STORAGE_DIR` (`storage/uploads`) for attachments; KB blobs on
  local FS with purge backends registered at platform startup.

## 11. External integrations

| External | Direction | Used by | Notes |
|---|---|---|---|
| OpenAI / Anthropic / Gemini / Vertex AI / Bedrock Converse / CUSTOM | outbound HTTPS | runtime + platform adapters (`gateway/factory.py`) | per-family endpoint mapping; CUSTOM = OpenAI-compatible |
| OpenAI Moderation | outbound HTTPS | guardrail `openai_moderation` kind | non-LLM evaluator alongside laya/jev |
| Google OAuth | inbound redirect + outbound token | `/auth/google/*` (503 when unset) | optional; `google_client_id/secret/redirect_uri` |
| SMTP | outbound TCP | email service (`services/email`) | unset = log + outbox capture, never fails signup |
| models.dev catalog | outbound HTTPS sync | model-repository scheduler (startup + 6h) | upsert-only, never deletes; `tollma:lock:model_repo_sync` |
| MCP tool servers | outbound SSE / streamable-http | tools service (`models/tools.py`) | uniform `Tool` abstraction; agents never touch MCP directly |

## 12. Optional / profile-gated

- `backend` + `frontend` compose services: **profile `monolith`** (rollback/opt-in;
  bare `up` skips both; day-to-day UI is host `next dev :3000`).
- `gateway-rs`: **profile `rust-gateway`** (shadow; explicit opt-in; never prod traffic).
- `laya` host port `:8001`: loopback debugging affordance, never public exposure.
- Google OAuth, SMTP, GeoIP: optional (503/log/degraded when unset).
- `SPEND_SNAPSHOT_URL`: unset = Valkey-lifetime-counter fallback (fail-closed).
- TEI: auto/ST-fallback (`EMBD_TEXT_BACKEND=auto`); OCR capability-gated
  (`OCR_CAPABILITY_CONFIRMED`); Qdrant/embd/ocr outage = per-request 503/degraded,
  never boot-blocking.

## 13. Planned vs implemented

- **Implemented**: all 14 compose services; Python same-process seams + HTTP-cut
  transport; Rust shadow full authenticate→reserve→invoke→settle→ledger pipeline
  with startup readiness gate + 25s drain; outbox relay; KB-ingest worker;
  promptlog queue; dual schedulers; N-01 caller gates; `X-Request-ID` match gates.
- **Planned (not cut over)**: production traffic on gateway-rs; deletion of
  same-process fallbacks (`provider_runtime.py`, `platform.py`, `workspace.py`
  CUTOVER notes); `check_pools` / `enqueue_promptlog` HTTP-cut (CUTOVER-only, still
  same-process authoritative); mTLS + `X-Service-Version` enforcement (remainders);
  Rust guardrail local resolution (`policies()` returns `vec![]`, remote eval live).

## 14. Unverified / gaps

- Exact public-gateway route prefixes (`/v1/*` vs `/api/v1/gateway/*` mount paths)
  confirmed at router include level only; per-method verb lists not exhaustively
  audited here.
- Frontend `health` page data source (`/share`, `/health`, trust pages are public)
  vs backend `/health/*` mapping not traced end-to-end.
- Bedrock credential path (boto3 vs stored provider credentials) not traced to a
  single call site; recorded as LLM-external only.
- Qdrant collection-name sanitization scheme cited from indexing call
  (`ensure_collection(model, kind)`) without quoting the sanitizer — naming rule
  unverified.
- Valkey `tollma:events` consumers (who reads besides relay writing) not enumerated.
- Gateway-python-legacy has **no Qdrant data path**: `depends_on qdrant`
  (`docker-compose.yml:131`) is boot ordering only; the gateway app mounts
  health + public_gateway + gateway/gateway_chat + attachments only
  (`backend/apps/gateway_app/main.py:1-21`) with no KB/Qdrant surface.

## 15. Source references (file:line per edge)

- Compose services/ports/networks/volumes/health/depends_on/profiles:
  `docker-compose.yml:15-40` (postgres), `:42-73` (backend monolith), `:93-109`
  (migrate), `:111-146` (gateway-py), `:157-192` (gateway-rs shadow),
  `:194-231` (provider-runtime), `:233-272` (platform-workspace), `:274-300`
  (qdrant), `:302-355` (embd), `:361-390` (tei), `:392-428` (ocr), `:430-461`
  (laya), `:463-483` (valkey), `:485-523` (frontend), `:525-541`
  (volumes/networks).
- Entrypoints: `backend/apps/gateway_app/main.py:1-21` (gateway lifespan owns
  sweep, no schedulers), `:58-68` (lifespan) · `backend/apps/runtime_app/main.py:1-11`
  (Valkey-only, no schedulers/DB engine), `:42-50` (lifespan) ·
  `backend/apps/platform_app/main.py:1-19` (owns schedulers+outbox+KB-ingest),
  `:105-127` (lifespan) · `rust/gateway/src/main.rs:144-249` (bind, gates, 25s
  drain) · `backend/src/tollms/main.py:79-94` (monolith lifespan).
- Rust internal HTTP: `rust/gateway/src/upstream.rs:421-550` (`POST
  /internal/v1/invoke`, JWT-or-token, x-request-id/deadline/service headers,
  unary+SSE) · `rust/gateway/src/providers.rs:301-471` (key-context, pool-check,
  model-entry/list, credential-mint, ledger, prompt-log, budget, spend-snapshot).
- Rust routes: `rust/gateway/src/routes.rs:3486-3505` (`app()` route table),
  `:233-323` (health/cache/ready), `:8-10` (chat shapes).
- Rust config: `rust/gateway/src/config.rs:10-27` (bind/identity/base URLs/token),
  `:295-303` (defaults `0.0.0.0:8000`, provider-runtime/platform-workspace DNS).
- Python cutover: `backend/src/tollms/services/clients/transport.py:7-70`
  (httpx pool, base-URL map), `:100-162` (headers + `internal_post` 50s SLO) ·
  `provider_runtime.py:11-25` (INVOKE_PATH), `:130-251` (invoke SSE/media seams) ·
  `platform.py:17-18` (key-context/ledger paths) · `workspace.py:16-18`
  (model-entry/ledger/guardrail paths) · `apps/runtime_app/credentials.py:79-185`
  (resolve/redeem).
- Internal auth: `backend/src/tollms/api/internal_auth.py:1-17` (JWT-or-token
  contract), `:95-106` (`require_internal_auth`) · `keys/internal.py:295-328`
  (N-01 mint/runtime allow-lists) · `budgets/internal.py:115-285`
  (spend-snapshot/reserve/settle/refund/pool-check) · `request_logs|conversations|
  evals|repository/internal.py` (`X-Request-ID` match gates).
- Frontend: `frontend/src/services/api.ts:54-69` (`apiBase()` BACKEND_URL→
  NEXT_PUBLIC_API_URL→localhost:8000), `:106-157` (credentials:include), `:376-491`
  (gateway stream POST/reattach/cancel), `:584-618` (SSE `getReader()` frames) ·
  `frontend/src/services/agentRuns.ts:150-205` (run SSE) · `frontend/src/proxy.ts:1-20`
  (presence-cookie gate) · `frontend/src/lib/public-paths.ts:22-44`
  (PUBLIC_PATHS + `tollma_session=1`) · `frontend/src/app/admin/*` health stream
  `GET /api/admin/health/stream` (`api/admin/router.py:183-196`).
- Data: `backend/src/tollms/db/session.py:1-28` (QueuePool psycopg, runtime opens no
  engine) · `services/cache/keys.py:1-183` (`tollma:` registry + locks) ·
  `services/outbox/relay.py:1-49` (`tollma:events` XADD, platform-owned thread) ·
  `api/lifespan.py:57-99` (schedulers + background pipelines ownership) ·
  `services/kb/qdrant_store.py:8-50` (httpx REST `http://qdrant:6333`) ·
  `services/embeddings/client.py:6-122` (`POST /v1/embeddings`,
  `INTERNAL_EMBED_TOKEN`) · `services/ocr/client.py:36-84` (`POST /v1/extract`,
  `INTERNAL_OCR_TOKEN`) · `services/guardrails/laya.py:1-67` (`POST
  {LAYA_URL}/evaluate`) · `core/config.py:137-150` (split-service URLs),
  `:188-246` (valkey/storage/embedding/ocr settings).
- External: `services/gateway/factory.py:29-46` (6 provider families) ·
  `models/guardrail.py:49-50` (`openai_moderation`) · `api/auth/router.py:132-138`
  (Google login) · `services/email/service.py:3-19` (SMTP-absent capture) ·
  `services/model_repository/sync.py:91-473` (models.dev sync) ·
  `models/tools.py:1-120` (MCP tool abstraction).
- Env/port truth: `.env.example:28-60` (host ports), `:73-101` (cutover URLs +
  fail-closed token), `:126-132` (postgres), `docker-compose.yml:1-13` (port map
  header).
