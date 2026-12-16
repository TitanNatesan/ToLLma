# ToLLma Service Connection Architecture

**Verification date:** 2026-12-16
**Verification method:** source-code and configuration inspection of the current repository (`docker-compose.yml`, `.env.example`, `backend/apps/platform_app`, `backend/apps/runtime_app`, `backend/src/tollms`, `rust/gateway`, `frontend`, `embd/`, `ocr/`, `laya/`, `landing/`). Live external provider/SMTP/OAuth/MCP traffic is not claimed as verified in this pass. Historical `docs/archive/architecture/TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md` is not authority; it describes a retired topology. Where other documents conflict with source/compose, source/compose wins.

---

## 1. Architecture Overview

### 1.1 Current implemented architecture

ToLLma is a single-file Docker Compose development stack (no profiles, no reverse proxy, no TLS/mTLS, no object store) plus a non-compose static marketing landing page. A bare `docker compose up -d` starts **11 long-running services** and runs the **12th service `migrate` as a one-shot** before Python services and the Rust gateway become eligible:

- **Rust edge gateway (`gateway`)** is the authoritative public LLM chat ingress: API-key routes `/v1/chat/completions`, `/v1/responses`, `/v1/messages`, `/v1/models`, `/v1/me`, non-stream `/api/v1/gateway/chat`, and `/health*`. Media routes return `422 not_implemented`. There is no Python public LLM chat gateway. It owns no database driver; it uses `platform-workspace` internal HTTP seams and `provider-runtime` `/internal/v1/invoke` (JSON or SSE), plus Valkey for operational limits/idempotency/health. Canonical `usage_ledger` + durable `budget_holds` accounting is owned by platform; the gateway reserves before invoke and finalizes/refunds with the canonical accounting seam.
- **`platform-workspace`** is one FastAPI process hosting platform and workspace logical partitions, all API feature packages, `/internal/v1/*` seams, session/app chat and in-app streaming/reattach/cancel/status, the **authoritative public media API edge** (`/v1/images/generations`, `/v1/images/edits`, `/v1/videos/generations` with its own API-key authentication/policy/guardrail/idempotency/accounting pipeline), chat attachments/key/model pickers, in-process generation registry, stale-generation sweep, two APScheduler clock schedulers, and **one single durable worker thread** (`services/jobs/worker.py`) running row-claimed passes for agent-runs, eval-runs, kb-ingest, kb-embedding-migrations, and memory-embeddings. It is the only direct PostgreSQL client and the only Qdrant client; it calls `provider-runtime` for all canonical provider execution (chat, embeddings, media, audio, probe) and calls `embd`/`ocr`/`laya` directly for specialized boundaries.
- **`provider-runtime`** is the canonical provider execution boundary: `POST /internal/v1/invoke` for all 10 adapter endpoints (`chat_completions`, `responses`, `messages`, `converse`, `embeddings`, `images/generations`, `images/edits`, `audio/transcriptions`, `audio/speech`, `video/generations`; JSON or SSE) and `POST /internal/v1/probe` for validation/discovery via adapters. It owns no database and no schedulers; it resolves provider material through platform credential HTTP seams (`/credential/redeem`, `/credential/resolve`) and caches probe results in Valkey. Provider retry/circuit breaker is owned by the canonical execution core (runtime in Compose); Python callers use the canonical `provider_runtime` client (HTTP when `PROVIDER_RUNTIME_BASE_URL` is set; embedded canonical execution core only with explicit `PROVIDER_RUNTIME_ALLOW_EMBEDDED=true` opt-in for tests/offline; missing URL without the opt-in fails closed at platform boot and in the client). Residual specialized boundaries remain explicit: `embd` (embeddings), `ocr`, and Laya/JEV/OpenAI-moderation safety evaluators.
- **`frontend`** is a Next.js dev server in Compose (host dev server is an alternative outside Compose). Every browser API call — page data, auth, in-app streaming, attachments upload/content, chat key/model pickers, media — uses `apiBase()` targeting `platform-workspace :8000` (`NEXT_PUBLIC_API_URL`). The frontend never calls the Rust gateway `:8101` for app traffic; the external SDK docs point public chat routes at `:8101/v1` and public media routes at `:8000/v1`.
- **Sidecars on the internal `ml` network:** `embd` (embedding service + TEI routing), `tei` (HF TEI CPU text embeddings reading the shared model cache read-only), `ocr` (local PaddleOCR; optional Qwen-VL-OCR adapter), `laya` (guardrail evaluator model server with real `/ready` 200/503 readiness).
- **Data/storage:** PostgreSQL 17 (system of record, 101 tables, single Alembic head `p4a_async_runtime`), Valkey 8 (sessions/cache/operational limits/idempotency/locks/credential refs/probe cache; **no money authority**), Qdrant v1.12.4 (HTTP REST `:6333`; platform-only KB + memory vector access), local bind-backed filesystem storage (no named volume, no S3). `outbox_events` is a durable same-transaction PostgreSQL audit/idempotency table (no consumer; hard-purged daily by the `retention-purge` job after 180 days; best-effort append rejects money events); the previous Valkey stream relay/`tollma:events` and prompt-log in-memory queue were removed. Eight Docker named volumes back databases/caches/model caches/frontend build caches.

**Dual public API edge (intentional current topology):** ToLLma exposes two public API edge surfaces during the Python-to-Rust gateway cutover:

1. **Public LLM chat edge — Rust `gateway` (`:8101`)** is authoritative for `/v1/chat/completions`, `/v1/responses`, `/v1/messages`, `/v1/models`, `/v1/me`, and non-stream `/api/v1/gateway/chat`. It performs API-key lookup via the platform `key-context` seam, its own policy/operational-limit/idempotency/guardrail orchestration, canonical accounting over HTTP seams, and provider execution via `provider-runtime`. Media routes are `422 not_implemented` stubs by design.
2. **Public media API edge — `platform-workspace` (`:8000`)** is authoritative for `/v1/images/generations`, `/v1/images/edits`, and `/v1/videos/generations`, and also serves platform/public-agent routes (`POST /v1/agents/{id}/invoke`, public share/legal/intake). The media edge authenticates API keys directly against PostgreSQL and runs its own policy, guardrail, idempotency, prompt-log, and canonical-accounting pipeline, calling the same canonical `provider-runtime` execution boundary and the same canonical PostgreSQL `usage_ledger`/`budget_holds` authority.

Both public edges converge on canonical provider execution and canonical PostgreSQL accounting, but their admission/policy/guardrail/idempotency orchestration is implemented separately in Rust and Python. That intentional split carries policy-drift risk and cross-edge contract-test ownership as a tracked architectural limitation/roadmap item (§13.3, §14.1).

**Removed services/environment:** `gateway-python-legacy` service, its host port `8103`, network aliases `gateway-py`/`runtime-py`/`platform-py`, `GATEWAY_FALLBACK_PORT`, `NEXT_PUBLIC_GATEWAY_URL`, `x-observability` Compose anchor, `backend/apps/gateway_app`, outbox relay/`tollma:events`, prompt-log queue thread, and the uncalled seams listed in §8.6/§13 are no longer present.

### 1.2 Summary counts

**Counting convention**

- A **verified active connection row** is one directed source→destination interface record in §8A whose code path is implemented and active under the default Compose configuration (source-verified; external live traffic is noted as not exercised).
- A **distinct active pair** is a unique directed `(source node, destination node)` at actor/service granularity; multiple interfaces/protocols between the same pair count as one pair.
- **Conditional/config-gated rows** (§8B) have real implemented code paths but require non-default configuration, policy/evaluator selection, optional credentials, or cold-cache artifact download. They are drawn dashed in diagrams and counted separately.
- **Probes** (§8C), **startup dependencies** (§8D), **storage/mount attachments** (§8E), and **uncalled/unverified items** (§8F) are separate record classes with their own counts.

| Record class | Records | Notes |
|---|---:|---|
| Compose service definitions | **12** | 11 long-running + 1 one-shot `migrate`; no `profiles:` key on any service |
| In-process worker sets (not containers) | **1** | `platform-workspace`: two schedulers (ops + model-repo sync) + one durable worker thread with 5 row-claimed passes; no separate container |
| Named Docker volumes | **8** | 9 volume mounts (shared `embd_model_cache` mounted by `embd` RW and `tei` RO) |
| Local filesystem storage component | **1** | Bind-backed `STORAGE_DIR`; no named volume, no S3 |
| Non-compose static site | **1** | `landing/` (GitHub Pages export); not a Compose service |
| External integration families | **12** | LLM/media providers, OpenAI Moderation, JEV, Google OAuth, SMTP, models.dev, HF artifacts, PaddleOCR artifacts, optional Qwen-VL-OCR, MCP, external HTTP tools, landing static assets |
| **Verified active network/service connection rows (§8A)** | **40** | 21 distinct directed pairs |
| **Conditional/config-gated connection rows (§8B)** | **13** | 13 distinct conditional pairs (none mixed into active counts) |
| Health/readiness probe rows (§8C) | **11** | Compose healthchecks; `migrate` has none by design |
| Compose `depends_on` startup rows (§8D) | **14** | Ordering/health gates only, not proof of runtime data access |
| Storage/mount records (§8E) | **16** | 9 named-volume mounts + 6 bind mounts + 1 local-storage backing-path record |
| Uncalled / unverified items (§8F) | **17** | 6 implemented-but-uncalled compatibility seams + 11 live-unverified integration items |

### 1.3 Diagram legend and edge conventions

- **Solid arrow:** source-verified active connection under default Compose. Direction is caller/initiator → callee/target.
- **Dashed arrow:** conditional/config-gated implemented path (§8B), including policy-selected evaluators, optional credentials/integrations, and cold-cache model downloads.
- **Cylinder/hexagon:** data store or external service.
- **Edge labels:** `[ID] protocol: short purpose`; IDs map exactly to the matrix tables in §8. Details (paths, headers, auth, source references) live in the matrix and §15.
- **HTTP JSON vs HTTP SSE:** SSE edges are explicitly labelled `HTTP SSE`; ordinary request/response edges are `HTTP JSON`. Platform internal invoke may be JSON or SSE.
- **Ports:** `container :PORT` is the container listen port; `127.0.0.1:HOST→CONTAINER` is a host-loopback-published port. Internal-only services have no host port.
- **Not drawn as active:** implemented endpoints with no production caller are omitted from active diagram edges; uncalled compatibility seams are listed in §8F and §13.
- **No mTLS, no gRPC, no WebSocket:** mTLS is not implemented (shared `INTERNAL_SERVICE_TOKEN` trust boundary plus short-lived service JWTs binding identity); Qdrant is called over HTTP REST `:6333` only (no gRPC `:6334` use); real-time streams are HTTP SSE.

---

## 2. Diagram A — Complete System Architecture

```mermaid
flowchart LR
  classDef client fill:#e8f1ff,stroke:#2b6cb0,color:#1a365d;
  classDef gateway fill:#fff4e5,stroke:#b7791f,color:#5f370e;
  classDef app fill:#e6fffa,stroke:#2c7a7b,color:#234e52;
  classDef worker fill:#f0fff4,stroke:#38a169,stroke-dasharray:4 3,color:#22543d;
  classDef data fill:#f7fafc,stroke:#4a5568,color:#1a202c;
  classDef sidecar fill:#faf5ff,stroke:#6b46c1,color:#44337a;
  classDef external fill:#fff5f5,stroke:#c53030,color:#742a2a;
  classDef migrate fill:#fefcbf,stroke:#b7791f,color:#5f370e;
  classDef legend fill:#ffffff,stroke:#718096,stroke-dasharray:3 3,color:#2d3748;

  subgraph ClientSub["Client and presentation"]
    Browser["Browser UI<br/>session user<br/>HTTP(S) client"]
    ExtAPI["External API / public client<br/>API key or public endpoint caller"]
    subgraph FrontendSub["frontend<br/>Next.js / Node 22<br/>container :3000; host 127.0.0.1:3000"]
      FE["frontend<br/>UI, SSR page, browser bundle<br/>all app calls use apiBase() :8000"]
    end
  end

  subgraph GatewaySub["Gateway tier"]
    GW["gateway<br/>Rust / Axum / Tokio<br/>authoritative public LLM chat edge: /v1 chat/responses/messages/models/me<br/>canonical accounting, auth, limits<br/>container :8000; host 127.0.0.1:8101"]
  end

  subgraph AppSub["Application / platform tier"]
    PW["platform-workspace<br/>Python 3.12 / FastAPI / Uvicorn<br/>platform + workspace APIs, internal seams<br/>authoritative public media API edge: /v1/images/*, /v1/videos/generations<br/>own API-key policy/guardrails/idempotency/accounting pipeline<br/>in-app streaming, attachments<br/>canonical accounting + single DB owner<br/>container :8000; host 127.0.0.1:8000"]
    subgraph PWWorkers["In-process workers inside platform-workspace (threads, NOT containers)"]
      PW1["APScheduler operations<br/>9 per-job-locked maintenance jobs"]
      PW2["model repository sync<br/>startup + every 6h"]
      PW3["single durable worker<br/>agent-runs, eval-runs, kb-ingest,<br/>kb-embedding-migrations, memory-embeddings"]
    end
    Migrate["migrate<br/>Python 3.12 / Alembic<br/>one-shot alembic upgrade heads<br/>no port"]
  end

  subgraph ProviderExecSub["Provider execution tier"]
    RT["provider-runtime<br/>Python 3.12 / FastAPI / Uvicorn<br/>POST /internal/v1/invoke (10 endpoints, JSON or SSE)<br/>POST /internal/v1/probe<br/>credential HTTP broker client, canonical adapters<br/>container :8000; host 127.0.0.1:8102"]
  end

  subgraph AIStripSub["AI / sidecar tier (internal ml network only)"]
    EMBD["embd<br/>embedding hub + TEI routing/fallback<br/>container :8002; no host port"]
    TEI["tei<br/>HF text-embeddings-inference CPU<br/>CPU text embeddings from shared cache<br/>container :80; no host port"]
    OCR["ocr<br/>PaddleOCR document extraction<br/>container :8003; no host port"]
    LAYA["laya<br/>guardrail evaluator model server<br/>/ready 200/503 real readiness<br/>container :8001; host 127.0.0.1:8001"]
  end

  subgraph DataSub["Data / storage tier"]
    PG[("postgres<br/>PostgreSQL 17<br/>container :5432; host 127.0.0.1:5432<br/>101 tables incl usage_ledger + budget_holds")]
    VK[("valkey<br/>Valkey 8 / RESP / --appendonly yes<br/>container :6379; host 127.0.0.1:6379<br/>operational only; no money authority")]
    QD[("qdrant<br/>Qdrant v1.12.4 HTTP REST<br/>container :6333; no host port")]
    LFS[("local filesystem storage<br/>bind ./backend:/app + STORAGE_DIR<br/>no named volume, no S3")]
  end

  subgraph ExternalSub["External services"]
    LLM["LLM/media provider APIs<br/>OpenAI / CUSTOM, Anthropic, Gemini, Vertex, Bedrock"]
    MOD["OpenAI Moderation<br/>api.openai.com"]
    JEV["JEV evaluator<br/>operator base_url"]
    GOAUTH["Google OAuth<br/>accounts / oauth2 / userinfo"]
    SMTP["SMTP mail server<br/>smtplib"]
    MD["models.dev<br/>catalog sync + logo assets"]
    HF["Hugging Face Hub / model artifacts<br/>embd / laya checkpoints"]
    PADDLE["PaddleOCR/PaddleX model artifacts<br/>SDK-managed"]
    QWEN["Qwen-VL-OCR endpoint<br/>optional OpenAI-compatible"]
    MCP["MCP servers<br/>JSON-RPC over HTTP, live unverified"]
    TOOL["External HTTP tool endpoints<br/>operator configured"]
  end

  subgraph LegendSub["Legend"]
    LGActive["Active sample node"]:::legend
    LGCond["Conditional sample node"]:::legend
    LGStore[("Store or filesystem sample")]:::legend
    LGActive -->|"solid arrow = verified active connection"| LGStore
    LGActive -.->|"dashed arrow = conditional/config-gated connection"| LGCond
  end

  %% Client and presentation
  Browser -->|"[N01] HTTP(S): UI pages/assets"| FE
  Browser -->|"[N02] HTTP JSON: auth, app/admin APIs, chat pickers, attachments"| PW
  Browser -->|"[N03] HTTP SSE: /api/v1/gateway/stream + reattach"| PW
  Browser -->|"[N04] HTTP SSE: /api/v1/agent-runs/{id}/events"| PW
  Browser -->|"[N05] HTTP SSE: /api/admin/health/stream EventSource"| PW
  FE -->|"[N06] HTTP GET /health SSR"| PW

  ExtAPI -->|"[N07,N09] HTTP JSON: inference, /v1/me, /v1/models, media 422 stubs"| GW
  ExtAPI -->|"[N08] HTTP SSE: streamed chat/responses/messages"| GW
  ExtAPI -->|"[N10] HTTP JSON: /v1/images/*, /v1/videos/generations"| PW
  ExtAPI -->|"[N11,N12] HTTP JSON: agent invoke, public share/legal/intake"| PW

  %% Data plane
  PW -->|"[N13] SQL/psycopg: all tables, canonical accounting"| PG
  Migrate -->|"[N14] SQL DDL: alembic upgrade heads"| PG
  PW -->|"[N15] RESP: sessions, cache, limits, locks, cred refs"| VK
  GW -->|"[N16] RESP: operational rate limits, idempotency, health"| VK
  RT -->|"[N17] RESP: /probe cache only"| VK
  PW -->|"[N18] HTTP REST JSON: KB + memory collections/points"| QD
  PW -->|"[N19] HTTP JSON Bearer: embeddings/admin/status/models"| EMBD
  PW -->|"[N20] HTTP JSON Bearer: /v1/extract, /v1/models"| OCR
  PW -->|"[N21] POSIX FS: attachments, KB blobs, exports"| LFS

  %% Sidecar and provider calls
  EMBD -->|"[N22] HTTP JSON auto: /v1/embeddings + /health"| TEI
  PW -->|"[N23,N24] HTTP JSON/SSE: canonical invoke (10 endpoints) + probe"| RT
  GW -->|"[N25-N34] HTTP JSON: key/model/credential/guardrail/accounting/prompt-log seams"| PW
  GW -->|"[N35,N36] HTTP JSON/SSE: POST /internal/v1/invoke"| RT
  RT -->|"[N37,N38] HTTP JSON: credential/redeem and credential/resolve"| PW
  RT -->|"[N39] HTTPS JSON/SSE: 10 provider endpoints, media, embeddings"| LLM
  PW -->|"[N40] HTTPS JSON: models.dev catalog sync"| MD

  %% Conditional/config-gated paths (dashed)
  Browser -.->|"[Q01] HTTPS redirect: Google login"| GOAUTH
  Browser -.->|"[Q02] HTTPS GET: models.dev logo fallback"| MD
  PW -.->|"[Q03] HTTPS JSON: OAuth token + userinfo"| GOAUTH
  PW -.->|"[Q04] SMTP: auth/org/account/guardrail emails"| SMTP
  PW -.->|"[Q05] HTTP JSON: Laya /evaluate + /health, policy-gated"| LAYA
  PW -.->|"[Q06] HTTPS JSON: JEV evaluate/health/models, policy-gated"| JEV
  PW -.->|"[Q07] HTTPS JSON: moderation evaluate/validate, policy-gated"| MOD
  PW -.->|"[Q08] HTTP JSON-RPC: MCP discover/invoke, operator-gated"| MCP
  PW -.->|"[Q09] HTTP JSON POST: external HTTP tool invoke, operator-gated"| TOOL
  EMBD -.->|"[Q10] HTTPS: HF Hub model download cold cache/admin"| HF
  LAYA -.->|"[Q11] HTTPS: checkpoint download cold cache"| HF
  OCR -.->|"[Q12] HTTPS: PaddleOCR/PaddleX model artifacts"| PADDLE
  OCR -.->|"[Q13] HTTP JSON: Qwen-VL-OCR chat/completions, config-gated"| QWEN

  class Browser,ExtAPI,FE client;
  class GW gateway;
  class PW,RT app;
  class PW1,PW2,PW3 worker;
  class PG,VK,QD,LFS data;
  class EMBD,TEI,OCR,LAYA sidecar;
  class LLM,MOD,JEV,GOAUTH,SMTP,MD,HF,PADDLE,QWEN,MCP,TOOL external;
  class Migrate migrate;
  class LGActive,LGCond,LGStore legend;
```

**Diagram A notes**

- `platform-workspace` hosts the in-app streaming/cancel/reattach/cancel registry, the public media API edge routes, chat attachments/key/model pickers, and the in-process generation registry; there is no Python public LLM chat gateway and no generation registry in the Rust gateway. Frontend app traffic goes only to platform `:8000`. The external API client connects to two public edges: Rust `gateway` (`N07`/`N08`/`N09`) for public LLM chat and platform `platform-workspace` (`N10`/`N11`/`N12`) for public media, public agent invoke, and public share/legal/intake routes. Both edges share `provider-runtime` and canonical accounting but run separate API-key policy pipelines (see §14.1 item 11).
- All canonical provider execution from both gateway and platform goes to `provider-runtime` (`/internal/v1/invoke` and `/probe`). The runtime executes adapters, owns bounded provider retries/circuit breaker, and calls external provider APIs. Platform-side specialized boundaries (embd, OCR, Laya/JEV/OpenAI moderation) remain direct and explicit.
- `laya`, Google OAuth, SMTP, models.dev logo assets, policy-selected guardrails, model artifact downloads, MCP, and external HTTP tools are dashed because they require configuration/policy/optional credentials/cold cache; they are not active in every default request.
- No direct `gateway` or `provider-runtime` → PostgreSQL/Qdrant/sidecar edges exist; none are drawn. Named-volume and bind-mount attachments are omitted from Diagram A for readability and shown in Diagram C/E and §8E.

---

## 3. Diagram B — Request Lifecycle

### 3.1 Public LLM request through the Rust gateway (`:8101` / container `:8000`)

Actual implemented order in `rust/gateway/src/routes.rs` (`run_chat`, `stream_chat`, `enforce`) and `rust/gateway/src/live.rs`:

1. **Ingress context** (`request_context.rs`): `X-Request-ID` (generated if missing), `X-Deadline-Ms`, optional `Idempotency-Key`, optional `X-Tollma-Session-Key`; response echoes request id.
2. **Authenticate key** (`authenticate_key`): parse `Authorization: Bearer` or `x-api-key` (x-api-key wins). Resolve via `POST {PLATFORM_BASE_URL}/internal/v1/key-context` with `{key_hash: sha256(raw)}` (raw key never sent), or short-circuit from the in-process `MemoryCache` (`tollma:gateway:keyctx:<sha256>`, 30 s TTL, capacity 10,000 — not Valkey). **Every cached-hit path checks Valkey revocation tombstone (`tollma:keytomb:<hash>`) and platform context invalidation/version (`tollma:apikey:<hash>`) before serving; if the Valkey check is unavailable the gateway fails closed 503.** Revocation and policy invalidation therefore take effect immediately on cached hits (non-revoked valid entries remain locally cached for 30 s; policy edits trigger invalidation/version change). Missing/invalid key → 401; key-resolution transport/5xx → 503.
3. **Body parse + translation** (auth-before-validation): parse JSON and translate OpenAI Chat/Responses/Anthropic Messages payloads.
4. **Idempotency claim** (`idempotency::begin`): optional; Valkey `tollma:idem:*`; in-progress 600 s, completed 24 h; replay returns stored outcome with zero provider I/O/accounting; in-flight duplicate waits then replays or returns conflict; fingerprint mismatch → 422.
5. **Gate (`enforce`, ordered):**
   - key policy (owner active/deleted/pending deletion, key enabled/expiry, IP allow/deny rules);
   - owner-scoped `POST /internal/v1/model-entry` (scoped 404 is a deny; unknown model maps to HTTP 404 error code `MODEL_NOT_FOUND`, while generic unmatched routes remain `NOT_FOUND`; other miss/malformed falls back to registered-model pricing with pin `registered-model`);
   - allow-list by canonical provider/model row UUIDs;
   - **canonical accounting reserve** `POST /internal/v1/accounting/reserve` (atomic idempotent caps/pools/durable hold in PostgreSQL; fail-closed 503 on DB/accounting failure; denials map 403/429 taxonomy). Validity is checked against caps/pools using `usage_ledger` actuals + open holds, covering key lifetime/daily/monthly/reset-window limits, org/model/user/key pools;
   - **operational Valkey rate limits** (`limits::check_rate_limits`, never money authority; denial releases the canonical hold);
   - **credential mint** `POST /internal/v1/credential-mint` (single-use `vault:s3-cred:*` ref, 60 s TTL in Valkey; failure releases hold and fails closed 503).
6. **Guardrail pre** (`guardrail_pre` → `POST /internal/v1/guardrail-eval`, stage `pre`, `X-Request-ID` required). Local Rust `policies()` is staged empty, so the HTTP seam is the live policy resolution/evaluation path; a block releases the canonical hold.
7. **Provider-runtime invoke** (`POST {PROVIDER_RUNTIME_BASE_URL}/internal/v1/invoke`):
   - bearer is short-lived HS256 service JWT (`SERVICE_JWT_SECRET`, 60 s TTL, cached ≤30 s keyed by service identity (`sub`); live binary refuses to boot with blank secret), headers `X-Request-ID`, split `X-Service-Name`/`X-Service-Version`, `X-Deadline-Ms`; provider family timeout `OPENAI`/`ANTHROPIC` 120 s, `GEMINI`/`VERTEX` 180 s, `BEDROCK` 300 s, with explicit inbound deadline clamping;
   - the edge makes **one logical invoke attempt** per request (no duplicate HTTP attempts); `provider-runtime` owns bounded provider retries and circuit breaker; the credential ref is minted once and sent once;
   - runtime redeems/resolves credential via platform HTTP, builds adapter, calls external provider API (JSON or SSE), scrubs provider errors via typed `ProviderHTTPError` mapping (401/403→`INVALID_CREDENTIALS`, 404→`MODEL_NOT_FOUND`, 402→`PROVIDER_ERROR` non-retryable fixed sanitized message `provider payment required`, 429→`RATE_LIMITED`, 5xx→`MODEL_UNAVAILABLE`; `provider_status`/`provider_code` preserved, no raw body); forwards sampling params/tools/tool_choice, top-level usage incl cache/reasoning, typed media/media_usage/embeddings fields;
   - **stream:** SSE response, single breaker admission, no retry after bytes. Rust OpenAI Chat SSE always emits a terminal finish chunk with non-null `finish_reason` (preserve provider reason; text-only fallback `stop`, tools `tool_calls`, normalize `tool_use`→`tool_calls`) before the usage chunk and `data: [DONE]`.
8. **Costing** (`finalize_usage` + `calculate`): provider-reported usage or text estimate fallback; priced vs unpriced (`NULL` cost when unpriced).
9. **Canonical finalize** (`POST /internal/v1/accounting/finalize`): one transactional/idempotent call commits `usage_ledger` row + hold terminal transition + same-transaction outbox events + legacy projections (`api_request_logs`/`request_logs`); success is never returned without a committed canonical ledger response. Finalize failure refunds the hold and fails closed 503. Failed/cancelled/provider-error paths call canonical refund/finalize with partially observed usage; zero-usage refund paths release the hold; stream disconnect finalizes observed partial usage or refunds zero usage.
10. **Guardrail post** (`guardrail_post` → `/guardrail-eval`, stage `post`): non-stream may withhold `blocked` result; stream post is audit-only.
11. **Prompt-log append** (`prompt_log_append` → `POST /internal/v1/prompt-log-append`, best-effort fail-open): platform persists synchronously (fail-open append; no in-memory queue).
12. **Idempotency complete** and response (JSON or SSE close frames). `/v1/me` reads the canonical accounting snapshot (`POST /internal/v1/accounting/snapshot` → `usage_ledger` + open holds) via the platform base; legacy spend-snapshot/pool-check endpoints are compatibility shims with no Rust production caller.

### 3.2 Python platform in-app streaming path (default frontend generation path)

1. Browser calls `POST /api/v1/gateway/stream` (or `GET /api/v1/gateway/stream/{generation_id}` to reattach), key/model pickers `GET /api/v1/chat/keys`, `GET /api/v1/chat/models?key_id=...`, attachments `POST/GET /api/v1/chat/attachments*` on **`platform-workspace :8000`** via `frontend/src/services/api.ts` `apiBase()`. Session cookie + CSRF Origin/Referer for writes.
2. Platform route uses session auth (`require_active_user`) and selects the chat key directly from PostgreSQL; validates key policy/model using in-process Postgres/Valkey engines, runs guardrail pre via enforcement, and creates a `GenerationSpec` whose model calls go through the canonical `services.clients.provider_runtime` client.
3. `GenerationManager.start_generation` creates user/assistant message rows and spawns a background asyncio task while returning HTTP SSE; dropping the connection does not stop generation (reattach reads partial content then live deltas).
4. The generation driver builds the unified envelope and calls `provider_runtime_client.chat_stream(...)`; with Compose `PROVIDER_RUNTIME_BASE_URL=http://provider-runtime:8000` this is an HTTP SSE call to `provider-runtime /internal/v1/invoke` with a broker-minted single-use credential ref. The runtime executes the adapter against the external provider SSE endpoint and forwards stream chunks; runtime/adapters own retries/breaker.
5. Partial text flushes to PostgreSQL message rows; terminal finalize writes message/generation rows, guardrail post, prompt-log capture, and canonical accounting finalize/refund through `services.accounting` (transactional ledger + hold + outbox + legacy projections). Stale `QUEUED/RUNNING` generation rows are swept to `FAILED` only by `platform-workspace` at startup/shutdown (single owner).
6. Platform media routes (`/v1/images/generations`, `/v1/images/edits`, `/v1/videos/generations`) follow the same canonical provider client path (`provider_runtime_client.call_endpoint` with unified envelope) — no kernel-local adapter bypass when runtime URL is armed.

### 3.3 Public media API edge (`platform-workspace`)

The public media API edge is authoritative for `POST /v1/images/generations`, `POST /v1/images/edits`, and `POST /v1/videos/generations` on `platform-workspace :8000` (`api/public_gateway/router.py`). It is a public API-key edge, not merely an internal app route, and has its own admission pipeline separate from the Rust LLM chat edge:

1. **API-key authentication** (`api_key_required` / `services/gateway/auth.py`): `Authorization: Bearer` or `x-api-key` (non-blank `x-api-key` wins) resolved directly against PostgreSQL; invalid/revoked key → 401 `UNAUTHENTICATED`. No call to the Rust gateway's `key-context` seam.
2. **Idempotency claim** (optional `Idempotency-Key`): fingerprint-bound claim in Valkey `tollma:idem:*`, same in-progress/completed snapshot semantics as the Rust edge; mismatched fingerprint → 422, in-flight duplicate waits/replays or conflicts.
3. **Model/owner policy** (`_prepare`): owner/org-scoped model resolution direct from PostgreSQL, scope pin (404-oracle), model allow-list and endpoint capability checks, key policy/IP rules and org spend cap.
4. **Guardrail pre** (in-process platform enforcement): blocking verdict → 403 category-only and no provider I/O; warn logged.
5. **Canonical accounting reserve** (PostgreSQL `usage_ledger` + durable `budget_holds`, via `services.accounting.reserve`): money caps and pools enforced fail-closed before provider I/O.
6. **Operational limits** (Valkey rate windows; `include_money=False`): denial releases the canonical hold; no money authority in Valkey.
7. **Canonical provider execution**: `provider_runtime_client.call_endpoint` with unified envelope → `provider-runtime /internal/v1/invoke` (media endpoint); runtime owns retries/breaker and adapter calls.
8. **Terminal accounting/prompt log**: canonical `services.accounting.finalize` (ledger + hold terminal + same-transaction outbox + legacy projections) or refund on failure; synchronous fail-open prompt-log capture; idempotency completion. Response is a base64 media payload (`data[]`, `created`, `model`; video shape adds `id`/`object`/`status`).

Rust gateway `/v1/images/generations`, `/v1/images/edits`, and `/v1/videos/generations` are always `422 not_implemented` stubs (no auth extractor). Both public edges share canonical `provider-runtime` execution and canonical PostgreSQL accounting, but steps 1-8 run in Python on the platform edge versus the Rust pipeline in §3.1. Policy, guardrail, idempotency, and error-shape parity across the two edges is a tracked drift risk (§14.1 item 11); per-edge tests/contract fixtures cover each surface, and cross-edge parity contract-test ownership is a roadmap follow-up (§13.3).

### 3.4 Agent invoke path (`platform-workspace` + durable worker)

- **Session test invoke:** `POST /api/v1/agent-runs/test` (session cookie) or **API-key public invoke:** `POST /v1/agents/{agent_id}/invoke` (platform-origin; Rust gateway has no such route). Both authorize, validate scope/model/budget, persist the run with **Fernet-encrypted input** and queue it (`status=queued`, HTTP **202** truthful). The HTTP request never executes the agent loop.
- **Durable worker pass (`services/jobs/worker.py` → `services/agents/worker.py`):** claims queued runs with `FOR UPDATE SKIP LOCKED`, recovers stale running runs (bounded attempts → requeue/fail), decrypts input, and runs `services/agents/executor.py::run_loop` with production defaults: real model seam via `provider_runtime` client; real tool-call builder wired through the tools registry/MCP/approvals with stored HTTP tool `endpoint`; KB retrieval via `services/kb/rag.py`; guardrail bindings; memory recall hook returning refs with scope/consent checks.
- Agent run statuses persist through queued/running/awaiting_approval/completed/failed/cancelled; approvals expire/resume via per-job scheduler (`approval-expiry`) and worker; cancel marks cancelled; **test-invoke of an approval-gated tool remains honestly 422** (`tool requires human approval: invoke it from an agent run`).
- Public invoke settles/records through canonical accounting (`services.accounting`) with per-run cost tracking; org-root gates apply to org-owned destructive agent/secret/tool/MCP/KB/memory/eval mutations.

### 3.5 Evals path

- `POST /api/v1/evals/datasets/{dataset_id}/runs` creates a queued `eval_runs` row (HTTP 202; `model_id`/`finished_at` persisted by `p4a_async_runtime`).
- The durable worker `eval-runs` pass claims queued rows and executes all 9 documented targets: `model_behavior`, `prompt_version`, `agent_version`, `retrieval_quality`, `retrieval_config`, `embedding_quality`, `ocr_quality`, `guardrail`, `tool_execution` through `services/evals/executor.py` with the documented `input_ref` contract. Unsupported/unresolvable targets produce explicit per-case errors (API-level unsupported target → 422); per-case deterministic failures land terminal `partial`; whole-run infrastructure failure retries then fails.

```mermaid
flowchart TB
  classDef actor fill:#e8f1ff,stroke:#2b6cb0,color:#1a365d;
  classDef rust fill:#fff4e5,stroke:#b7791f,color:#5f370e;
  classDef py fill:#e6fffa,stroke:#2c7a7b,color:#234e52;
  classDef data fill:#f7fafc,stroke:#4a5568,color:#1a202c;
  classDef ext fill:#fff5f5,stroke:#c53030,color:#742a2a;
  classDef cond fill:#faf5ff,stroke:#6b46c1,stroke-dasharray:4 3,color:#44337a;

  subgraph RustEdge["A. Public LLM chat edge — Rust gateway :8101"]
    R0["1. Ingress<br/>X-Request-ID, deadline, Idempotency-Key"]
    R1["2. Key auth<br/>POST /internal/v1/key-context<br/>local 30s cache + Valkey tombstone/invalidation check (fail closed)"]
    R2["3. Translate + parse body"]
    R3{"4. Idempotency-Key present?"}
    R4["5. Gate<br/>key policy → model-entry → allow-list<br/>→ canonical accounting reserve<br/>→ Valkey operational limits<br/>→ credential-mint"]
    R5["6. Guardrail pre<br/>POST /internal/v1/guardrail-eval"]
    R6{"7. stream?"}
    R7["8a. POST /internal/v1/invoke JSON<br/>single logical invoke"]
    R8["8b. POST /internal/v1/invoke SSE<br/>single breaker try"]
    R9["9. Costing from usage"]
    R10["10. Canonical finalize<br/>POST /internal/v1/accounting/finalize<br/>transactional ledger + hold + outbox + projections"]
    R11{"Finalize ok?"}
    R12["11. Guardrail post<br/>stream: audit-only; non-stream may withhold"]
    R13["12. Prompt-log append best effort<br/>POST /internal/v1/prompt-log-append"]
    R14["13. Idempotency complete + JSON/SSE response"]
    R15["Fail/refund path<br/>canonical refund/finalize partial usage<br/>+ failed prompt log"]
  end

  subgraph RuntimePath["Provider runtime execution"]
    RT1["provider-runtime<br/>exact identity allowlist gateway/platform-workspace<br/>resolve/redeem credential via platform HTTP"]
    RT2["platform-workspace credential seam<br/>POST /credential/redeem or /resolve"]
    RT3["External provider API<br/>HTTPS JSON or SSE"]
  end

  subgraph PythonStream["B. In-app platform streaming — default frontend"]
    P1["Browser POST /api/v1/gateway/stream<br/>platform-workspace :8000 via apiBase()"]
    P2["session cookie + CSRF, key selected via key_id<br/>DB key auth direct, in-process policy/limits"]
    P3["Guardrail pre in-process"]
    P4["GenerationManager task + SSE subscriber<br/>per-process generation registry"]
    P5["driver builds unified envelope<br/>provider_runtime_client.chat_stream"]
    P6["flush message rows to Postgres<br/>terminal finalize, guardrail post,<br/>canonical accounting finalize/refund, prompt log"]
    P7["External provider SSE via provider-runtime"]
  end

  subgraph AgentPath["C. Agent invoke — async queue + durable worker"]
    A1["Client POST /api/v1/agent-runs/test or<br/>POST /v1/agents/{id}/invoke → platform :8000"]
    A2["authorize + validate scope/model/budget"]
    A3["persist run queued with encrypted input<br/>return HTTP 202"]
    A4["platform durable worker claims run<br/>FOR UPDATE SKIP LOCKED"]
    A5["executor.run_loop with production defaults<br/>model via provider-runtime; tools registry/MCP;<br/>KB retrieval via rag.py; memory hook; guardrails"]
    A6["persist steps/status; approvals park/expire/resume<br/>canonical accounting per run"]
  end

  subgraph PublicMedia["E. Public media API edge — platform-workspace :8000"]
    M1["Client POST /v1/images/generations|edits,<br/>/v1/videos/generations"]
    M2["API-key auth direct PostgreSQL<br/>+ Idempotency-Key claim (Valkey)"]
    M3["Model/owner scope + capability + key policy<br/>→ guardrail pre (platform enforcement)"]
    M4["Canonical accounting reserve (PostgreSQL)<br/>→ operational Valkey limits"]
    M5["provider_runtime_client.call_endpoint<br/>unified envelope to provider-runtime"]
    M6["Canonical finalize/refund (ledger + hold + outbox + projections)<br/>prompt-log capture; idempotency complete"]
  end

  subgraph WorkersPath["D. Durable worker passes (platform-workspace only)"]
    W1["agent-runs + eval-runs (9 targets)<br/>kb-ingest + kb-embedding-migrations<br/>memory-embeddings"]
  end

  Browser2["Browser / External API client"]:::actor
  DB[("PostgreSQL<br/>usage_ledger + budget_holds")]:::data
  VK[("Valkey<br/>operational only")]:::data
  Ext[("External Provider APIs")]:::ext
  Platform["platform-workspace :8000"]:::py
  Runtime["provider-runtime :8000"]:::py
  RustGW["gateway Rust :8101"]:::rust

  Browser2 --> R0
  R0 --> R1
  R1 --> R2
  R2 --> R3
  R3 -->|"miss"| R4
  R3 -->|"replay/wait"| R14
  R4 --> R5
  R5 --> R6
  R6 -->|"non-stream"| R7
  R6 -->|"stream"| R8
  R7 --> RT1
  R8 --> RT1
  RT1 --> RT2
  RT1 --> RT3
  RT3 --> Ext
  R7 --> R9
  R8 --> R9
  R9 --> R10
  R10 --> R11
  R11 -->|"no"| R15
  R11 -->|"yes"| R12
  R12 --> R13
  R13 --> R14
  R15 --> R14
  R1 -.->|"HTTP seam"| Platform
  R4 -.->|"HTTP seams"| Platform
  R4 -.->|"RESP"| VK
  R5 -.->|"HTTP seam"| Platform
  RT1 -.->|"HTTP JSON credential"| Platform
  Platform --> DB
  R10 -.->|"HTTP JSON"| Platform
  R13 -.->|"HTTP JSON"| Platform

  Browser2 --> P1
  P1 --> P2
  P2 --> P3
  P3 --> P4
  P4 --> P5
  P5 --> Runtime
  Runtime --> P7
  P7 --> Ext
  P4 --> P6
  P6 --> DB
  P6 --> VK

  Browser2 --> M1
  M1 --> M2
  M2 --> M3
  M3 --> M4
  M4 --> M5
  M5 --> Runtime
  M5 --> M6
  M6 --> DB
  M6 --> VK

  Browser2 --> A1
  A1 --> A2
  A2 --> A3
  A3 --> DB
  A3 --> A4
  A4 --> A5
  A5 --> Runtime
  Runtime --> Ext
  A5 --> A6
  A6 --> DB

  W1 --> DB
  W1 --> Runtime
  W1 --> VK

  class R0,R1,R2,R3,R4,R5,R6,R7,R8,R9,R10,R11,R12,R13,R14,R15 rust;
  class P1,P2,P3,P4,P5,P6,P7 py;
  class M1,M2,M3,M4,M5,M6 py;
  class A1,A2,A3,A4,A5,A6 py;
  class W1 py;
```

**Diagram B notes**

- Solid boxes/arrows describe the default Compose paths; dashed edges are internal HTTP seams. IDs for network edges are in §8; this lifecycle view is phase-oriented.
- **Two public API edges:** lane A is the Rust gateway public LLM chat edge (`:8101`); lane E is the platform-workspace public media API edge (`:8000`, `/v1/images/*`, `/v1/videos/generations`). Lane B is the session-cookie in-app streaming plane on the same platform process. Both public API edges converge on provider-runtime execution and canonical PostgreSQL accounting but maintain separate API-key policy/guardrail/idempotency orchestration (policy-drift risk tracked in §14.1 item 11).
- **Single accounting authority:** Rust reserve → provider invoke → finalize/refund against `/internal/v1/accounting/*`. Python chat/media/agents use the same service-side accounting engine. Valkey keeps operational rate limits, idempotency, credential refs, caches and derived/observability counters but is not money authority.
- **Single provider execution boundary:** all Python provider calls (chat, streaming, media, embeddings BYOK, agent model calls, prompts/compaction/evals/LLM judge) use `services.clients.provider_runtime`; when `PROVIDER_RUNTIME_BASE_URL` is set they go over HTTP to `provider-runtime`. The embedded canonical execution core is offline/test only and requires explicit `PROVIDER_RUNTIME_ALLOW_EMBEDDED=true`; unset URL without that opt-in fails closed (platform boot refuses; client raises `ConfigurationError`).
- **No legacy Python edge lane:** the previous `gateway-python-legacy` HTTP-cut caveats (stream 503 when armed, media same-process, unused platform auth branch) are removed. The public media edge is served by `platform-workspace` (`api/public_gateway`), not a separate Python gateway service and not by Rust (Rust media routes are 422 stubs).

---

## 4. Diagram C — Data Ownership and Storage

### 4.1 Ownership summary

| Store | Owner / direct access | Access mechanism | Used by |
|---|---|---|---|
| **PostgreSQL** (101 tables, single Alembic head `p4a_async_runtime`, 23 revisions) | **Only `platform-workspace`** (direct SQL owner of all tables, schedulers, durable worker, canonical accounting, migrations via one-shot `migrate` DDL). **`gateway` (Rust) and `provider-runtime` have NO direct SQL/database driver**; Rust reads key/model/accounting/prompt-log data only via `/internal/v1` HTTP seams, and provider-runtime reads credentials only via `/credential/redeem|resolve` HTTP. | SQLAlchemy sync `QueuePool`/psycopg3 in platform; Alembic in `migrate`; internal seams served by platform. | System of record for identity/tenancy, keys/gateway policy, providers/models/catalog, **canonical accounting (`usage_ledger` + durable `budget_holds`)**, legacy projection/request logs, outbox events, conversations/content, KB/memory, agents/tools/secrets, guardrails/evals, prompt logs/traces, compliance/governance, usage rollups. |
| **Valkey** (Valkey 8, `--appendonly yes`, RESP) | Shared operational cache/session/coordination store; no money authority. `platform-workspace` direct RESP (sessions, caches, sessions, operational limits/idempotency, locks, credential refs, metrics); Rust `gateway` direct RESP (operational rate limits/idempotency/health); `provider-runtime` direct RESP for probe cache only. | Python `redis` client / cache manager; Rust `redis` crate. Persistence AOF; Valkey is rebuildable/operational, PostgreSQL authoritative. Sessions/auth/credential refs fail closed when unavailable; operational rate/idempotency behavior documented per subsystem (§10). | Sessions, caches, login/OAuth state, credential refs, idempotency, operational rate windows, generation active-state pointers, locks, metrics, probe cache. **No `tollma:events` stream/outbox relay.** |
| **Qdrant** (v1.12.4, HTTP REST `:6333` only) | **Only `platform-workspace`** (KB ingest/retrieval, embedding migration/backfill worker, KB purge/drop, **memory embedding worker + vector recall**, memory expiry sweeps). No Qdrant client in `gateway`, `provider-runtime`, or sidecars. | HTTP REST over `httpx` (`QDRANT_URL` default `http://qdrant:6333`); no qdrant-client, no gRPC `:6334`. Platform-only fail-closed per request; not boot-gating. | Vector collections `kb_chunks__<model_key>` and `memory_facts__<model_key>`; payload ids only. KB dual-writes per-model embeddings; memory worker indexes facts and recall uses vector search with lexical fallback for unindexed facts. |
| **Local filesystem storage** | Shared host bind mount `./backend:/app` for `platform-workspace` (and `migrate`/`provider-runtime` bind for code); `STORAGE_DIR` default `storage/uploads` (alias `LOCAL_STORAGE_PATH`). Relative path resolves against container working directory `/app`, i.e. host `backend/`. **Not a named volume; no S3/object store.** | POSIX filesystem via services storage helpers (`services/gateway/attachments.py`, `services/kb/storage.py`, KB purge). | Attachment upload bytes, KB document blobs, export/attachment reads. |
| **Model/cache volumes** | Named Docker volumes: `postgres_data`, `valkey_data`, `qdrant_data`, `embd_model_cache` (RW in embd, RO in tei), `ocr-model-cache`, `laya_model_cache`, `frontend_node_modules`, `frontend_next`. | Docker volume mounts; see §8E/§9. | Persistent DB/cache/vector data, model caches, frontend node_modules/build output. |

### 4.2 Diagram C

```mermaid
flowchart LR
  classDef owner fill:#e6fffa,stroke:#2c7a7b,color:#234e52;
  classDef writer fill:#e8f1ff,stroke:#2b6cb0,color:#1a365d;
  classDef none fill:#fff4e5,stroke:#b7791f,color:#5f370e;
  classDef store fill:#f7fafc,stroke:#4a5568,color:#1a202c;
  classDef vol fill:#fefcbf,stroke:#b7791f,color:#5f370e;
  classDef sidecar fill:#faf5ff,stroke:#6b46c1,color:#44337a;
  classDef note fill:#ffffff,stroke:#718096,stroke-dasharray:3 3,color:#2d3748;

  subgraph PGZone["PostgreSQL 17 :5432 (host 127.0.0.1:5432) — 101 tables, head p4a_async_runtime"]
    PG["postgres service<br/>platform-workspace ONLY direct SQL owner<br/>migrate DDL only; Rust/runtime no SQL<br/>canonical usage_ledger + budget_holds"]:::store
    VPG[("postgres_data<br/>/var/lib/postgresql/data")]:::vol
    PGNote["Domain ownership:<br/>identity/tenancy, keys/policy, canonical accounting<br/>+ durable holds/outbox_events, providers/models/catalog,<br/>conversations/content, KB/memory, agents/tools/secrets,<br/>guardrails/evals, prompt/request logs, traces,<br/>compliance/governance"]:::vol
  end

  subgraph ValkeyZone["Valkey 8 :6379 (host 127.0.0.1:6379) — RESP / AOF / operational only"]
    VK["valkey service<br/>RESP / --appendonly yes<br/>NOT money authority; no outbox stream"]:::store
    VVK[("valkey_data<br/>/data")]:::vol
    VKNote["Keyspaces: tollma:session/sessions, oauth_state, verify_email,<br/>ratelimit/login_attempts, provider/model/repository caches,<br/>conversation caches, keytomb, credref, apilim operational<br/>rate/idempotency, lock, metrics, probe cache"]:::vol
  end

  subgraph QZone["Qdrant v1.12.4 :6333 (internal app-data only) — HTTP REST"]
    QD["qdrant service<br/>platform-workspace ONLY client"]:::store
    VQD[("qdrant_data<br/>/qdrant/storage")]:::vol
    QNote["Collections: kb_chunks__MODEL_KEY (live KB, per-model dual-write),<br/>memory_facts__MODEL_KEY (worker indexing + vector recall)<br/>payload: org_id,user_id,kb_id,doc_id,chunk_id,embedding_model_id<br/>(memory payload ids only, no text/secrets)"]:::vol
  end

  subgraph FSZone["Local filesystem — bind ./backend:/app (no named volume)"]
    FS[("STORAGE_DIR default storage/uploads<br/>alias LOCAL_STORAGE_PATH<br/>host backend/storage (attachments + KB blobs)")]:::store
  end

  subgraph ModelCacheZone["Model cache named volumes"]
    VEMB[("embd_model_cache")]:::vol
    VOCR[("ocr-model-cache")]:::vol
    VLAYA[("laya_model_cache")]:::vol
  end

  PW["platform-workspace<br/>FastAPI :8000<br/>only DB owner, only Qdrant client,<br/>schedulers + single durable worker"]:::owner
  MIG["migrate (one-shot)<br/>Alembic DDL only<br/>alembic upgrade heads"]:::writer
  GW["gateway (Rust) :8101<br/>NO direct SQL, NO Qdrant/sidecar client<br/>HTTP /internal/v1 seams + Valkey only"]:::none
  RT["provider-runtime :8102<br/>NO direct SQL, NO Qdrant client<br/>credential HTTP seam + Valkey probe cache"]:::none
  EMBD["embd :8002"]:::sidecar
  TEI["tei :80"]:::sidecar
  OCR["ocr :8003"]:::sidecar
  LAYA["laya :8001"]:::sidecar
  SEAMNOTE["HTTP seams land inside platform-workspace:<br/>key-context, model-entry/list, credential-mint/redeem/resolve,<br/>guardrail-eval, accounting reserve/finalize/refund/snapshot,<br/>prompt-log-append, legacy budget/spend shims (uncalled)<br/>no-caller seams omitted from active graph"]:::note

  PW -->|"[N13] SQL: ALL tables, read/write, canonical accounting, migrations readiness check"| PG
  MIG -->|"[N14] SQL DDL: alembic upgrade heads"| PG
  PG ---|"[V01] RW volume"| VPG

  PW -->|"[N15] RESP: sessions, cache, operational limits, locks, cred refs, content cache"| VK
  GW -->|"[N16] RESP: operational limits/idempotency/health"| VK
  RT -->|"[N17] RESP: probe cache TTL 300s"| VK
  VK ---|"[V02] RW volume"| VVK

  PW -->|"[N18] HTTP REST JSON: ensure/upsert/search/delete/drop/list"| QD
  QD ---|"[V03] RW volume"| VQD
  PW -->|"[N19] HTTP JSON Bearer: embd data/admin endpoints"| EMBD
  PW -->|"[N20] HTTP JSON Bearer: OCR extract/models"| OCR
  EMBD ---|"[V04] RW /models"| VEMB
  TEI ---|"[V05] RO /data"| VEMB
  OCR ---|"[V06] RW /models"| VOCR
  LAYA ---|"[V07] RW /app/.cache"| VLAYA

  PW -->|"[N21, V14] POSIX FS read/write + bind ./backend:/app"| FS

  GW -->|"HTTP seams only, no SQL [N25-N34]"| PW
  RT -->|"HTTP credential seams only, no SQL [N37-N38]"| PW

  class PG,VK,QD,FS store;
  class PGNote,VKNote,QNote,VPG,VVK,VQD,VEMB,VOCR,VLAYA vol;
  class SEAMNOTE note;
```

**Diagram C notes**

- **Direct vs API-mediated:** only `platform-workspace` and one-shot `migrate` hold SQL connections for PostgreSQL; Rust `gateway` and `provider-runtime` have no SQL driver or DDL. Rust reaches platform-owned data exclusively through `/internal/v1/*` HTTP and Valkey; provider-runtime reaches credentials only through `/credential/redeem|resolve` HTTP.
- **Qdrant access** is strictly `platform-workspace`. Both KB and memory have live vector pipelines: KB ingest dual-writes per-model embeddings and a worker backfills embedding migrations; the memory worker embeds `memory_fact_embeddings` and recall uses Qdrant vector search with lexical fallback for unindexed facts. Payloads carry ids only.
- **Outbox:** `outbox_events` is the durable same-transaction audit/idempotency table (money events `usage.recorded`, `hold.settled`, `hold.refunded`; `ledger.persisted`), staged by canonical accounting finalize/refund and other writes. The Valkey Stream relay/`tollma:events` is removed; there is no stream consumer. Daily `retention-purge` hard-purges rows older than `OUTBOX_RETENTION_DAYS` (180 days); `append_best_effort` rejects money events with `ValueError` (money events must use owning-transaction `append_event`).
- **No object store:** no S3/MinIO/GCS/object-store client configured; `vault:s3-cred:` is a credential-reference prefix, not object storage.
- **Legacy ledgers:** `api_request_logs` and `request_logs` remain as compatibility projections written in the canonical accounting finalize transaction; `messages` usage columns remain chat-message metadata. Analytics/admin/org rollups read `usage_ledger`.

---

## 5. Diagram D — Internal Communication and Infrastructure

### 5.1 Internal seams and authentication model

- **Shared internal auth dependency** (`backend/src/tollms/api/internal_auth.py`): accepts either a valid short-lived HS256 service JWT (`SERVICE_JWT_SECRET`, claims `{sub, exp}`, 60 s TTL, 60 s leeway, distinct from session `JWT_SECRET`) **or** shared `INTERNAL_SERVICE_TOKEN`, via `Authorization: Bearer` or `X-Internal-Token` (constant-time compare). Unset credentials fail closed 503; invalid presented JWT → 401 (never falls back to shared token). No mTLS is implemented; residual limitation: shared-token holder can present any allowlisted identity, while service JWTs bind identity to signed `sub`.
- **Exact service identity allowlists** (`authorize_service`): compile-time constants; environment variables (`INTERNAL_ALLOWED_SERVICES`, `PROVIDER_RUNTIME_ALLOWED_IDENTITIES`) never widen or replace them. Route groups require exact service names (prefix strings like `gateway-evil` never match). `gateway` is the only allowed caller for key-context, credential-mint, model-entry, model-list, guardrail-eval, accounting reserve/finalize/refund/snapshot, legacy budget/accounting shims, pool-check, ledger-append, prompt-log-append. `provider-runtime` is the only allowed caller for credential redeem/resolve. Runtime `/internal/v1/invoke` and `/internal/v1/probe` allow exact names `gateway` and `platform-workspace` (`RUNTIME_INVOKE_ALLOWED`/`RUNTIME_PROBE_ALLOWED`), with header `X-Service-Name`/`X-Service-Version` required and body `service_identity` agreeing.
- **JWT/header/body/request-id binding:** when a service JWT is used, `sub` must match the claimed `X-Service-Name`/version; body `service_identity` (where present) must match headers; `X-Request-ID` is validated/normalized with exact charset parity (`1..128` ASCII `[A-Za-z0-9._:-]`) and required on routes that demand it (Python fails closed 422 on invalid/missing where required, otherwise generates fresh UUID; Rust ingress replaces missing/invalid/overlong values with a fresh UUID-v4 hex id; outbound transport normalizes invalid ids to a fresh UUID); body `request_id` must agree with `X-Request-ID` on accounting, ledger, and runtime invoke routes.
- **Rust gateway live binary** requires non-blank `SERVICE_JWT_SECRET` at boot; internal calls send service JWT + `X-Request-ID`, split `X-Service-Name`/`X-Service-Version`, and `X-Deadline-Ms` when known. Rust service-JWT cache is keyed by service identity (`sub`) with ≤30 s reuse. Provider-runtime credential HTTP calls send `X-Service-Name: provider-runtime`, version, and internal auth; runtime invoke/probe also validate request-id binding per above.
- **Runtime `/probe`** requires authenticated gateway/platform identity and propagates request id; probe results cached in Valkey (success/failure, TTL 300 s) with no secrets. Provider validation/discovery/health use runtime probe.
- **No mTLS, no gRPC, no WebSocket**; internal transport is HTTP JSON/SSE over Compose networks, plus PostgreSQL SQL, Valkey RESP, and Qdrant HTTP REST.

### 5.2 Networks and DNS

- Networks: `edge` (host-facing entrypoints and clients), `app-data` (PostgreSQL, Valkey, Qdrant + app clients), `ml` (embd, tei, ocr, laya + allowed app clients).
- `edge`: `frontend`, `gateway`, `provider-runtime`, `platform-workspace`.
- `app-data`: `postgres`, `migrate`, `gateway`, `provider-runtime`, `platform-workspace`, `qdrant`, `valkey`.
- `ml`: `platform-workspace`, `embd`, `tei`, `ocr`, `laya`. **`provider-runtime` is NOT on `ml`** and declares no sidecar/Qdrant/Postgres dependencies (depends only on Valkey healthy).
- Service DNS names are the Compose service names; no network aliases remain (`gateway-py`, `runtime-py`, `platform-py` removed). Rust gateway pins `PLATFORM_BASE_URL=http://platform-workspace:8000`, `WORKSPACE_BASE_URL=http://platform-workspace:8000`, `PROVIDER_RUNTIME_BASE_URL=http://provider-runtime:8000`, `SPEND_SNAPSHOT_URL=http://platform-workspace:8000/internal/v1/spend-snapshot` (legacy setting retained; spend reads use canonical `/internal/v1/accounting/snapshot`), `VALKEY_HOST=valkey`, `VALKEY_PORT=6379`.
- **`platform-workspace` explicitly sets** `PROVIDER_RUNTIME_BASE_URL=http://provider-runtime:8000` for canonical provider execution and **forces `PLATFORM_BASE_URL=""`, `WORKSPACE_BASE_URL=""`, `PLATFORM_WORKSPACE_BASE_URL=""`** in its Compose `environment:` block to defeat shared `.env` values and prevent self-HTTP deadlock of the single uvicorn worker; platform internal clients use same-process fallbacks while provider calls go cross-process. **Boot/offline contract:** `platform-workspace` boot refuses when `PROVIDER_RUNTIME_BASE_URL` is unset unless explicit `PROVIDER_RUNTIME_ALLOW_EMBEDDED=true` is set (offline/tests only); `provider_runtime` client itself also fails closed (`ConfigurationError`) without URL or opt-in. `provider-runtime` defaults `PLATFORM_BASE_URL=http://platform-workspace:8000`. Python sidecar clients use service DNS defaults (`embd:8002`, `ocr:8003`, `laya:8001`, `qdrant:6333`, `tei:80`).
- **Proxy trust:** Python platform `gateway_client_ip` treats loopback/private direct peers as trusted by default plus `TRUSTED_PROXIES`; Rust gateway honors forwarding headers (`X-Forwarded-For` leftmost, else `X-Real-IP`) only when the direct peer is explicitly listed in `TRUSTED_PROXIES` (IP/CIDR, read live) — unset means no peer trusted, including loopback/private Compose bridge peers; spoofed headers are ignored and direct peer IP is used. Missing peer never elects forwarding headers on either path. This divergence is a documented limitation (§14.1 item 12).

### 5.3 Internal HTTP edges and no-caller caveat

```mermaid
flowchart LR
  classDef svc fill:#e6fffa,stroke:#2c7a7b,color:#234e52;
  classDef gw fill:#fff4e5,stroke:#b7791f,color:#5f370e;
  classDef data fill:#f7fafc,stroke:#4a5568,color:#1a202c;
  classDef probe fill:#f0fff4,stroke:#38a169,color:#22543d;
  classDef note fill:#ffffff,stroke:#718096,stroke-dasharray:3 3,color:#2d3748;
  classDef cond fill:#faf5ff,stroke:#6b46c1,stroke-dasharray:4 3,color:#44337a;
  classDef migrate fill:#fefcbf,stroke:#b7791f,color:#5f370e;

  subgraph EdgeNet["Network edge (service DNS names; no aliases)"]
    GW["gateway Rust :8000 container / host 127.0.0.1:8101"]:::gw
    RT["provider-runtime :8000 container / host 127.0.0.1:8102"]:::gw
    PW["platform-workspace :8000 container / host 127.0.0.1:8000"]:::svc
  end

  subgraph AppDataNet["Network app-data"]
    PG[("postgres :5432<br/>host 127.0.0.1:5432")]:::data
    VK[("valkey :6379<br/>host 127.0.0.1:6379")]:::data
    QD[("qdrant :6333<br/>internal only")]:::data
  end

  subgraph MlNet["Network ml"]
    EMBD["embd :8002<br/>internal only"]:::svc
    TEI["tei :80<br/>internal only"]:::svc
    OCR["ocr :8003<br/>internal only"]:::svc
    LAYA["laya :8001<br/>internal + host 127.0.0.1:8001"]:::svc
  end

  subgraph AuthLegend["Auth/header conventions (no mTLS)"]
    A1["Rust -> platform: HS256 service JWT/shared token, Bearer,<br/>X-Request-ID, split X-Service-Name/Version, X-Deadline-Ms"]
    A2["provider-runtime -> platform credential seams: shared token,<br/>X-Service-Name provider-runtime, X-Service-Version, exact allowlist"]
    A3["Python internal transport: service JWT or shared token,<br/>X-Request-ID/deadline/service headers on HTTP calls"]
  end

  GW -->|"[N25] POST /internal/v1/key-context JSON auth: key_hash sha256; gateway-only"| PW
  GW -->|"[N26] POST /internal/v1/model-entry JSON; X-Request-ID; gateway-only"| PW
  GW -->|"[N27] POST /internal/v1/model-list JSON; X-Request-ID; gateway-only"| PW
  GW -->|"[N28] POST /internal/v1/credential-mint JSON; gateway-only"| PW
  GW -->|"[N29] POST /internal/v1/guardrail-eval JSON; X-Request-ID; gateway-only"| PW
  GW -->|"[N30] POST /internal/v1/accounting/reserve JSON; X-Request-ID match"| PW
  GW -->|"[N31] POST /internal/v1/accounting/finalize JSON; X-Request-ID match"| PW
  GW -->|"[N32] POST /internal/v1/accounting/refund JSON; X-Request-ID match"| PW
  GW -->|"[N33] POST /internal/v1/accounting/snapshot JSON; X-Request-ID"| PW
  GW -->|"[N34] POST /internal/v1/prompt-log-append JSON best-effort"| PW
  GW -->|"[N35] POST /internal/v1/invoke JSON non-stream; gateway permit"| RT
  GW -->|"[N36] POST /internal/v1/invoke SSE stream; gateway permit"| RT
  GW -->|"[N16] RESP Valkey operational limits/idempotency"| VK
  RT -->|"[N37] POST /internal/v1/credential/redeem JSON; provider-runtime only"| PW
  RT -->|"[N38] POST /internal/v1/credential/resolve JSON; provider-runtime only (provider:<uuid> refs)"| PW
  RT -->|"[N17] RESP Valkey probe cache"| VK
  PW -->|"[N15] RESP Valkey sessions/cache/locks/cred refs"| VK
  PW -->|"[N13] SQL PostgreSQL all tables"| PG
  PW -->|"[N18] HTTP REST qdrant :6333"| QD
  PW -->|"[N19] HTTP JSON Bearer embd :8002"| EMBD
  PW -->|"[N20] HTTP JSON Bearer ocr :8003"| OCR
  PW -->|"[N23] POST /internal/v1/invoke JSON/SSE canonical provider execution"| RT
  PW -->|"[N24] POST /internal/v1/probe JSON validation/discovery/health"| RT
  EMBD -->|"[N22] HTTP JSON auto to tei :80"| TEI

  %% Conditional policy/config-gated internal/external paths
  PW -.->|"[Q05] optional Laya evaluator HTTP; policy-gated"| LAYA
  PW -.->|"[Q06] optional JEV evaluator HTTPS; policy-gated"| JEV["JEV evaluator"]:::cond
  PW -.->|"[Q07] optional OpenAI Moderation HTTPS; policy-gated"| MOD["OpenAI Moderation"]:::cond
  PW -.->|"[Q08] MCP JSON-RPC; operator-gated, live unverified"| MCP["MCP server"]:::cond
  PW -.->|"[Q09] external HTTP tool; operator-gated, live unverified"| TOOL["HTTP tool"]:::cond
  PW -.->|"[Q03] Google OAuth token/userinfo; config-gated"| GOAUTH["Google OAuth"]:::cond
  PW -.->|"[Q04] SMTP mail; config-gated"| SMTP["SMTP"]:::cond

  %% Probes
  PROBE["Compose healthcheck engine (inside each container / local loopback)"]:::probe
  PROBE -->|"[P01] wget 127.0.0.1:3000 /"| FE["frontend :3000"]:::svc
  PROBE -->|"[P02] GET /health/ready :8000"| PW
  PROBE -->|"[P03] curl GET /health/ready :8000"| GW
  PROBE -->|"[P04] GET /health/ready :8000"| RT
  PROBE -->|"[P05] pg_isready :5432"| PG
  PROBE -->|"[P06] valkey-cli ping :6379"| VK
  PROBE -->|"[P07] GET /readyz via /dev/tcp :6333"| QD
  PROBE -->|"[P08] GET /ready :8002"| EMBD
  PROBE -->|"[P09] GET /health :80"| TEI
  PROBE -->|"[P10] GET /ready :8003"| OCR
  PROBE -->|"[P11] GET /ready :8001 (200 ready / 503 unloaded)"| LAYA

  %% Startup dependencies (order/health gates, not runtime data access; S rows)
  MIG["migrate one-shot"]:::migrate -->|"[N14] SQL DDL: alembic upgrade heads"| PG
  MIG -.->|"[S01] depends_on postgres healthy"| PG
  RT -.->|"[S05] depends_on valkey healthy"| VK
  PW -.->|"[S06] postgres healthy"| PG
  PW -.->|"[S07] valkey healthy"| VK
  PW -.->|"[S08] qdrant started"| QD
  PW -.->|"[S09] embd started"| EMBD
  PW -.->|"[S10] ocr started"| OCR
  PW -.->|"[S11] laya started"| LAYA
  PW -.->|"[S12] migrate completed"| MIG
  PW -.->|"[S13] provider-runtime healthy"| RT
  GW -.->|"[S02] valkey healthy"| VK
  GW -.->|"[S03] platform-workspace healthy"| PW
  GW -.->|"[S04] provider-runtime healthy"| RT
  FE -.->|"[S14] platform-workspace healthy"| PW

  NOTE["Implemented but uncalled legacy compatibility seams (section 8F):<br/>GET /internal/v1/spend-snapshot, POST /budget-reserve, /budget-settle,<br/>/budget-refund, /pool-check, POST /ledger-append.<br/>Removed (not implemented): /provider-entry, GET /pricing-snapshot,<br/>POST /summarize, GET key-context, GET model-entry, messages ledger target."]:::note
  class A1,A2,A3,NOTE note;
```

**Diagram D notes**

- Only active and conditional internal edges are drawn; removed/uncalled compatibility seams are not drawn as active. The `NOTE` box lists §8F items and removed seams.
- Background workers have no separate DNS name or container/network identity: the two schedulers and single durable worker run inside `platform-workspace` and use the owning service's edges.
- Probes: P02 Python `/health/ready` checks PostgreSQL `SELECT 1` + expected Alembic heads. P04 provider-runtime `/health/ready` always returns 200 with Valkey reachable/bypass. P03 Rust `/health/ready` pings Valkey when cache enabled and HTTP-GETs invoke (provider-runtime) + broker/catalog (platform) base URLs with 2 s timeout (any HTTP status counts reachable); startup uses the same gate. P11 Laya `/ready` returns 200 when checkpoint loaded+warmup succeeded and 503 while unloaded/failed (real readiness; Compose healthcheck now reflects model state).
- `depends_on` edges are orchestration gates, not data-plane connections. `gateway` depends on Valkey/platform/provider-runtime (no Postgres dependency). `provider-runtime` depends only on Valkey (no ml sidecar/Qdrant/Postgres dependencies). `frontend` depends on platform-workspace healthy.

---

## 6. Diagram E — Deployment Topology

```mermaid
flowchart TB
  classDef svc fill:#e6fffa,stroke:#2c7a7b,color:#234e52;
  classDef gw fill:#fff4e5,stroke:#b7791f,color:#5f370e;
  classDef data fill:#f7fafc,stroke:#4a5568,color:#1a202c;
  classDef sidecar fill:#faf5ff,stroke:#6b46c1,color:#44337a;
  classDef vol fill:#fefcbf,stroke:#b7791f,color:#5f370e;
  classDef note fill:#ffffff,stroke:#718096,stroke-dasharray:3 3,color:#2d3748;
  classDef migrate fill:#fefcbf,stroke:#b7791f,color:#5f370e;
  classDef host fill:#fff5f5,stroke:#c53030,color:#742a2a;

  subgraph HostPublished["Host loopback published ports (all 127.0.0.1)"]
    H1["host :3000 → frontend :3000"]:::host
    H2["host :8000 → platform-workspace :8000"]:::host
    H3["host :8101 → gateway :8000"]:::host
    H4["host :8102 → provider-runtime :8000"]:::host
    H5["host :8001 → laya :8001 (debug)"]:::host
    H6["host :5432 → postgres :5432"]:::host
    H7["host :6379 → valkey :6379"]:::host
  end

  subgraph ComposeServices["Compose services (12 definitions: 11 long-running + migrate; no profiles)"]
    FE["frontend<br/>Next.js dev target / node:22-alpine<br/>container :3000; host 127.0.0.1:3000<br/>networks: edge only<br/>health: wget 127.0.0.1:3000/"]:::svc
    PW["platform-workspace<br/>backend dev target / FastAPI uvicorn<br/>container :8000; host 127.0.0.1:8000<br/>networks: edge + app-data + ml<br/>health: GET /health/ready (PG + alembic head)"]:::svc
    GW["gateway<br/>Rust production Dockerfile, non-root uid 10001<br/>container :8000; host 127.0.0.1:8101<br/>networks: edge + app-data only (no ml)<br/>health: curl /health/ready"]:::gw
    RT["provider-runtime<br/>backend dev target / FastAPI uvicorn<br/>container :8000; host 127.0.0.1:8102<br/>networks: edge + app-data only (no ml)<br/>health: GET /health/ready (always 200)"]:::gw
    MIG["migrate<br/>backend dev target; alembic upgrade heads<br/>one-shot restart: no; no port; no healthcheck<br/>networks: app-data<br/>bind ./backend:/app, ./docs:ro"]:::migrate
    PG["postgres<br/>postgres:17 digest pinned<br/>container :5432; host 127.0.0.1:5432<br/>networks: app-data<br/>health: pg_isready"]:::data
    VK["valkey<br/>valkey/valkey:8 digest pinned, --appendonly yes<br/>container :6379; host 127.0.0.1:6379<br/>networks: app-data<br/>health: valkey-cli ping"]:::data
    QD["qdrant<br/>qdrant/qdrant:v1.12.4 digest pinned<br/>container :6333; no host port<br/>networks: app-data<br/>health: bash /dev/tcp GET /readyz"]:::data
    EMB["embd<br/>Python 3.12 FastAPI + sentence-transformers<br/>container :8002; no host port<br/>networks: ml only<br/>health: GET /ready"]:::sidecar
    TEI["tei<br/>HF TEI cpu-1.10.1 digest pinned<br/>container :80; no host port<br/>networks: ml only; reads cache :ro<br/>health: GET /health"]:::sidecar
    OCR["ocr<br/>Python 3.12 FastAPI + PaddleOCR 3.7.0<br/>container :8003; no host port<br/>networks: ml only<br/>health: GET /ready"]:::sidecar
    LAYA["laya<br/>Python 3.12 FastAPI + torch CPU + laya 0.4.22<br/>container :8001; host 127.0.0.1:8001 (debug)<br/>networks: ml only<br/>health: GET /ready (200 ready / 503 unloaded)"]:::sidecar
  end

  subgraph Volumes["8 named Docker volumes"]
    VPG[("postgres_data")]:::vol
    VVK[("valkey_data")]:::vol
    VQD[("qdrant_data")]:::vol
    VEMB[("embd_model_cache")]:::vol
    VOCR[("ocr-model-cache")]:::vol
    VLAYA[("laya_model_cache")]:::vol
    VNM[("frontend_node_modules")]:::vol
    VNEXT[("frontend_next")]:::vol
  end

  subgraph BindMounts["Bind mounts / local storage (not named volumes)"]
    B1["./backend:/app → migrate, provider-runtime, platform-workspace"]:::vol
    B2["./docs:/docs:ro → migrate, platform-workspace"]:::vol
    B3["./frontend:/app → frontend"]:::vol
    B4["STORAGE_DIR default storage/uploads under /app → host backend/storage; platform only; no named volume"]:::vol
  end

  Landing["landing/ static Next.js export for GitHub Pages<br/>NOT in Compose; no Dockerfile, no API/backend calls"]:::note
  Networks["Networks + membership:<br/>edge = frontend, gateway, provider-runtime, platform-workspace<br/>app-data = postgres, migrate, gateway, provider-runtime, platform-workspace, qdrant, valkey<br/>ml = platform-workspace, embd, tei, ocr, laya"]:::note
  ProfileNote["No compose profiles; no network aliases; no reverse proxy/TLS; no x-observability anchor; logs JSON-file 10m x 3"]:::note

  %% Startup depends_on (orchestration edges, S rows)
  MIG -.->|"[S01] depends_on service_healthy"| PG
  GW -.->|"[S02] valkey healthy"| VK
  GW -.->|"[S03] platform-workspace healthy"| PW
  GW -.->|"[S04] provider-runtime healthy"| RT
  RT -.->|"[S05] valkey healthy"| VK
  PW -.->|"[S06] postgres healthy"| PG
  PW -.->|"[S07] valkey healthy"| VK
  PW -.->|"[S08] qdrant started"| QD
  PW -.->|"[S09] embd started"| EMB
  PW -.->|"[S10] ocr started"| OCR
  PW -.->|"[S11] laya started"| LAYA
  PW -.->|"[S12] migrate completed_successfully"| MIG
  PW -.->|"[S13] provider-runtime healthy"| RT
  FE -.->|"[S14] platform-workspace healthy"| PW

  %% Volume/bind attachments (V rows)
  PG ---|"[V01] RW"| VPG
  VK ---|"[V02] RW"| VVK
  QD ---|"[V03] RW"| VQD
  EMB ---|"[V04] RW /models"| VEMB
  TEI ---|"[V05] RO /data"| VEMB
  OCR ---|"[V06] RW /models"| VOCR
  LAYA ---|"[V07] RW /app/.cache"| VLAYA
  FE ---|"[V08] /app/node_modules"| VNM
  FE ---|"[V09] /app/.next"| VNEXT
  MIG ---|"[V10] ./backend:/app"| B1
  MIG ---|"[V11] ./docs:ro"| B2
  RT ---|"[V12] ./backend:/app"| B1
  PW ---|"[V13] ./backend:/app"| B1
  PW ---|"[V14] ./docs:ro"| B2
  FE ---|"[V15] ./frontend:/app"| B3
  PW ---|"[V16] STORAGE_DIR local FS (no named volume)"| B4
```

**Diagram E notes**

- All 12 Compose services are shown with container/host-loopback ports, network membership, and healthcheck; `migrate` is the one-shot definition. Published host ports are always `127.0.0.1`; there is no reverse proxy/TLS layer.
- Host port defaults: `POSTGRES_PORT`, `VALKEY_PORT`, `FRONTEND_PORT` have no `:-default` fallback in Compose (Compose requires env values; `.env.example` supplies them); `GATEWAY_PORT` defaults 8101, `RUNTIME_PORT` defaults 8102, `BACKEND_PORT` defaults 8000. `GATEWAY_FALLBACK_PORT` / `8103` no longer exist.
- `migrate` is one-shot (`restart: "no"`, `alembic upgrade heads`), has no port/healthcheck, and gates platform-workspace via `service_completed_successfully`; `gateway` depends on platform health (schema readiness transitively) rather than direct Postgres/migrate.
- `tei` and `laya` declare no `depends_on`; `tei` may crash-loop on a fresh volume until `embd` downloads the shared snapshot. `provider-runtime` depends only on Valkey; `platform-workspace` depends on postgres/valkey, qdrant/embd/ocr/laya `service_started` (ordering only), migrate completed, and provider-runtime healthy.
- No OTel collector/Prometheus/Grafana/backups are in the repository; `x-observability` was removed.

---

## 7. Service Inventory and Technology Stack

| Service / component | Responsibility | Language / framework / runtime | Container port; host loopback port | Protocol(s) | Data ownership | Dependencies (runtime) | Exposure / network | Source references |
|---|---|---|---|---|---|---|---|---|
| `gateway` | Rust public LLM edge: `/v1/chat/completions`, `/v1/responses`, `/v1/messages`, `/v1/models`, `/v1/me`, `/api/v1/gateway/chat`, health; media 422; auth/policy/limits/canonical accounting orchestration | Rust / Axum / Tokio / reqwest rustls / redis / jsonwebtoken; non-root uid 10001 | container `8000`; host `127.0.0.1:8101` (`GATEWAY_PORT:-8101`) | HTTP JSON/SSE; RESP Valkey; internal HTTP JSON | No DB/SQL, no Qdrant, no sidecars; local 30 s key cache with per-hit Valkey tombstone/invalidation check (fail closed); canonical accounting via platform seams; prompt log via seam | `platform-workspace`, `provider-runtime`, `valkey` | `edge`, `app-data` only; host loopback | `rust/gateway/src/{main,routes,live,config,upstream,limits,idempotency,guardrail,service_auth,request_context,store,breaker,costing,sse,translate,providers,error}.rs`; `rust/gateway/Dockerfile` |
| `platform-workspace` | Platform + workspace APIs, canonical accounting owner, session/app chat + in-app streaming/reattach/cancel/status, public media, attachments, pickers, `/internal/v1/*` seams, schedulers, single durable worker | Python 3.12; FastAPI; Uvicorn; SQLAlchemy 2.x; psycopg 3; redis-py; httpx | container `8000`; host `127.0.0.1:8000` (`BACKEND_PORT:-8000`) | HTTP JSON/SSE; multipart; SQL; RESP; HTTP to sidecars/Qdrant/provider-runtime | Direct owner of PostgreSQL (101 tables), Qdrant, local attachments/KB blobs; operational Valkey; canonical `usage_ledger`/`budget_holds` | Postgres, Valkey, Qdrant, embd, ocr, laya (service_started), migrate completed, provider-runtime healthy | `edge`, `app-data`, `ml`; host loopback | `backend/apps/platform_app/main.py`; `backend/src/tollms/api/**`; `services/**` |
| `provider-runtime` | Canonical provider execution: `invoke` (10 endpoints, JSON/SSE) and `probe`; credential redeem/resolve; provider retries/breaker; Valkey probe cache | Python 3.12; FastAPI; Uvicorn; httpx; shared canonical adapters/execution | container `8000`; host `127.0.0.1:8102` (`RUNTIME_PORT:-8102`) | HTTP JSON/SSE; RESP; HTTPS providers | No DB/tables; no persistent writes; Valkey probe cache only; credentials in memory only | Platform credential HTTP seams, Valkey, external providers | `edge`, `app-data` only; host loopback | `backend/apps/runtime_app/{main,auth,credentials,schemas,wiring}.py`, `routers/{invoke,probe}.py`; `backend/src/tollms/services/adapters/` |
| `frontend` | Next.js App Router UI; SSR health page; all browser calls via `apiBase()` to platform `:8000` | Next.js 16.5.1 / React 19 / TypeScript / Node 22 dev server | container `3000`; host `127.0.0.1:3000` (`FRONTEND_PORT`) | HTTP UI/SSR; browser fetch/XHR/SSE to platform | None | `platform-workspace` healthy | `edge` only; host loopback | `frontend/src/**`, `frontend/services` modules, `frontend/Dockerfile` |
| `embd` | Embedding service + model hub + TEI routing/fallback | Python FastAPI + sentence-transformers | container `8002`; no host port | HTTP JSON Bearer; HTTP to TEI | Model cache volume only; stateless callers cache | TEI optional soft dependency; HF cold-cache download | `ml` only | `embd/src/embd/**`, `embd/Dockerfile` |
| `tei` | CPU text embeddings for BERT-compatible models | HF TEI cpu-1.10.1 (digest pinned) | container `80`; no host port | HTTP JSON | Reads shared model cache RO | None (recovers when embd cache populated) | `ml` only | `docker-compose.yml`, `embd/src/embd/engine/tei.py` |
| `ocr` | Local document OCR extraction; optional Qwen-VL-OCR adapter | Python FastAPI + PaddleOCR 3.7.0 | container `8003`; no host port | HTTP JSON Bearer | Model cache volume | Cold-cache artifacts; optional external Qwen | `ml` only | `ocr/src/ocr/**`, `ocr/Dockerfile` |
| `laya` | Guardrail evaluator model server | Python FastAPI + torch CPU + laya 0.4.22 | container `8001`; host `127.0.0.1:8001` (debug) | HTTP JSON | Checkpoint cache volume | HF cold-cache download | `ml` only + loopback debug | `laya/{app,config,engine,mapping}.py`, `laya/Dockerfile` |
| `postgres` | System of record, canonical accounting | PostgreSQL 17 (digest pinned) | container `5432`; host `127.0.0.1:5432` (`POSTGRES_PORT`, no default in compose) | PostgreSQL wire | 101 tables; volume `postgres_data` | — | `app-data` only | `docker-compose.yml` |
| `valkey` | Sessions/cache/operational limits/idempotency/locks/credential refs/probe cache | Valkey 8 (digest pinned), `--appendonly yes` | container `6379`; host `127.0.0.1:6379` (`VALKEY_PORT`, no default) | RESP | Non-authoritative operational store; volume `valkey_data` | — | `app-data` only | `docker-compose.yml` |
| `qdrant` | KB + memory vector collections | Qdrant v1.12.4 (digest pinned) | container `6333`; no host port | HTTP REST | Platform-only vector store; volume `qdrant_data` | — | `app-data` only | `docker-compose.yml`, `services/kb/qdrant_store.py` |
| `migrate` | One-shot Alembic migration runner | Python 3.12 / Alembic | no port | SQL DDL to Postgres | Schema DDL only | postgres healthy | `app-data` only | `docker-compose.yml`, `backend/alembic/` |
| `landing` | Static marketing site (outside Compose) | Next.js static export | none | Static assets | None | None | GitHub Pages | `landing/` |

---

## 8. Service Communication Matrix

### 8.1 Verified active connections (§8A)

**40 rows; 21 distinct directed pairs.** All rows are source-verified active under default Compose configuration unless noted; "active" does not mean live external provider traffic was exercised in this verification pass.

| ID | Source → destination | Direction | Protocol / mechanism | Port / path | Auth / headers | Sync / async / streaming | Purpose | Source references |
|---|---|---|---|---|---|---|---|---|
| N01 | Browser → `frontend` | client → service | HTTP(S) | container `:3000`; host `127.0.0.1:3000` `/` | none (UI session handled by platform API) | sync HTML/RSC/JS | Render UI pages/assets | `frontend/src/app/**`; `frontend/Dockerfile`; compose `frontend` |
| N02 | Browser → `platform-workspace` | client → service | HTTP JSON + multipart + binary GET | host `127.0.0.1:8000`; `/auth/*`, `/api/v1/*`, `/api/admin/*`, `/api/v1/chat/keys`, `/api/v1/chat/models`, `/api/v1/chat/attachments*` | `httpOnly` session cookies (`credentials: include`), CSRF Origin/Referer on writes; Bearer where supported | sync request/response; upload progress | Main app, auth, admin, keys, messages, agents, KB, settings, chat pickers, attachments | `frontend/src/services/api.ts` (`apiBase`); `apps/platform_app/main.py`; `api/middleware.py` |
| N03 | Browser → `platform-workspace` | client → service | HTTP SSE via `fetch` ReadableStream | `POST /api/v1/gateway/stream`, `GET /api/v1/gateway/stream/{generation_id}`, cancel/status routes | session cookie; CSRF on POST | streaming SSE | In-app generation stream + reattach/cancel/status; generation registry is per-process in platform | `frontend/src/services/api.ts`; `api/gateway/router.py`; `services/generation/` |
| N04 | Browser → `platform-workspace` | client → service | HTTP SSE via `fetch` ReadableStream | `GET /api/v1/agent-runs/{run_id}/events` | session cookie | streaming SSE (~30 × 0.2s server poll bound) | Agent run event stream (steps/approvals/terminal) | `frontend/src/services/agentRuns.ts`; `api/agent_runs/router.py` |
| N05 | Browser → `platform-workspace` | client → service | HTTP SSE via `EventSource(withCredentials)` | `GET /api/admin/health/stream` | platform-admin session cookie | streaming SSE (~2 s frames; reconnect with backoff) | Live platform health samples | `frontend/src/hooks/useAdminHealthStream.ts`; `api/admin/router.py` |
| N06 | `frontend` SSR → `platform-workspace` | service → service | HTTP JSON GET | `GET http://platform-workspace:8000/health` | none | sync SSR fetch | Server-rendered health page liveness | `frontend/src/app/health/page.tsx`; `frontend/src/services/api.ts`; compose frontend env |
| N07 | External API client → `gateway` (Rust) | client → service | HTTP JSON non-stream | host `127.0.0.1:8101`; `POST /v1/chat/completions`, `/v1/responses`, `/v1/messages`, `/api/v1/gateway/chat`, `GET /v1/models`, `/v1/me` | `Authorization: Bearer` or `x-api-key` (x-api-key wins), key contexts via platform seam | sync JSON | Authoritative public LLM chat edge: LLM inference (non-stream, OpenAI/Anthropic/Responses shapes) and identity/models | `rust/gateway/src/routes.rs`; `rust/gateway/src/main.rs` |
| N08 | External API client → `gateway` (Rust) | client → service | HTTP SSE | `POST /v1/chat/completions`, `/v1/responses`, `/v1/messages` with `stream:true` | API key as N07 | streaming SSE (`data:` frames; no retry after bytes) | Streamed LLM responses | `rust/gateway/src/routes.rs` (`stream_chat`); `rust/gateway/src/sse.rs` |
| N09 | External API client → `gateway` (Rust) | client → service | HTTP JSON | `POST /v1/images/generations`, `/v1/images/edits`, `/v1/videos/generations` | **no auth extractor**; always 422 `not_implemented` | sync stub | Intentional media stubs on Rust edge | `rust/gateway/src/routes.rs` (`not_implemented` route table) |
| N10 | External API client → `platform-workspace` | client → service | HTTP JSON | host `127.0.0.1:8000`; `POST /v1/images/generations`, `/v1/images/edits`, `/v1/videos/generations` | API key (`Authorization`/`x-api-key`) via Postgres; own platform media policy/guardrail/idempotency pipeline | sync JSON (can be long-running) | Authoritative public media API edge: media generation/edit/video (platform host; shared provider-runtime execution + canonical accounting) | `api/public_gateway/router.py`; `_shared.py`; `apps/platform_app/main.py` |
| N11 | External API client → `platform-workspace` | client → service | HTTP JSON | host `127.0.0.1:8000`; `POST /v1/agents/{agent_id}/invoke` | API key (`api_key_required`) + owner/org/grant checks | sync queueing request returns 202 `queued`; worker executes async | Platform-origin agent invoke (not on Rust edge) | `api/agent_runs/router.py::public_invoke`; `api/agent_runs/service.py` |
| N12 | External/public client → `platform-workspace` | client → service | HTTP JSON | `GET /api/v1/shares/public/{token}`, `GET /api/v1/legal/documents*`, `POST /api/v1/incidents/reports/{vulnerability,complaint,legal-contact}`, `GET /api/v1/subprocessors` | none for public read/intake; incident intake IP rate-limited | sync | Public share read, legal docs, compliance intake/trust feed | `api/shares/router.py`; `api/legal/router.py`; `api/incidents/router.py` |
| N13 | `platform-workspace` → `postgres` | app → data | PostgreSQL wire / SQL via SQLAlchemy sync QueuePool/psycopg | internal DNS `postgres:5432`; container `:5432` | `POSTGRES_USER`/`POSTGRES_PASSWORD` env; app-data network | sync (threadpool/driver) | All 101 tables read/write; canonical accounting; readiness `SELECT 1` + `alembic_version` | compose postgres/platform; `tollms/db/session.py`; `api/health/router.py::readiness`; `models/**` |
| N14 | `migrate` → `postgres` | one-shot job → data | PostgreSQL / Alembic DDL | `postgres:5432`; command `alembic upgrade heads` | DB env from `.env` via `env_file` | sync one-shot then exit | Apply 23 migrations to single head `p4a_async_runtime` | `docker-compose.yml` (`migrate`); `backend/alembic/` |
| N15 | `platform-workspace` → `valkey` | app → data | RESP via redis-py | `valkey:6379` | `VALKEY_*` env; app-data network | async/sync cache clients | Sessions, email verify/oauth state, auth attempts, provider/model/repository/conversation/analytics/search/share caches, keytomb, credential refs `tollma:credref:*`, operational `tollma:apilim:*` limits/idempotency, locks, metrics, probe cache via runtime only | `services/cache/`; `services/ledger/seams.py`; `services/cache/keys.py` |
| N16 | `gateway` (Rust) → `valkey` | edge → data | RESP via `redis` crate | `valkey:6379` (`VALKEY_HOST=valkey`, `VALKEY_PORT=6379`) | `VALKEY_*` env; app-data network | async | Operational rate-limit windows (`tollma:apilim:*`), idempotency `tollma:idem:*` (in-progress 600s/completed 24h), **cached key-context tombstone/invalidation checks (`tollma:keytomb:*`/`tollma:apikey:*`, fail closed if store unavailable)**, health ping, readiness gate when cache enabled; **no money authority/spend fallback** | `rust/gateway/src/live.rs`; `limits.rs`; `idempotency.rs`; `store.rs`; `config.rs` |
| N17 | `provider-runtime` → `valkey` | app → data | RESP via cache manager | `valkey:6379` | `VALKEY_*` env | async/tolerant | Cache `/internal/v1/probe` results under `tollma:s2:probe:<sha256>` (TTL 300 s); failures/success both cached; no secrets | `apps/runtime_app/main.py` lifespan; `routers/probe.py`; `wiring.py::probe_cache_key` |
| N18 | `platform-workspace` → `qdrant` | app → data | HTTP REST JSON via `httpx` (no qdrant-client) | `qdrant:6333` (`QDRANT_URL` default `http://qdrant:6333`) | none on internal app-data network | async/sync HTTP | KB collections/points/search/delete/drop/list + memory fact collections/points (worker indexing, vector recall, expiry drops) | `services/kb/qdrant_store.py`; `services/kb/indexing.py`; `services/embeddings/worker.py`; `services/memory_runtime.py`; `api/kb/purge.py` |
| N19 | `platform-workspace` → `embd` | app → sidecar | HTTP JSON via `httpx` with Bearer | `embd:8002` (`EMBEDDING_BASE_URL` default `http://embd:8002`) | `Authorization: Bearer INTERNAL_EMBED_TOKEN`; timeout 300 s | sync/async HTTP | KB ingest/query embeddings, memory embedding worker, embedding model probe/admin (`/v1/embeddings`, `/v1/embed-image`, `/v1/status`, `/v1/models`, `/v1/admin/{download,downloads,switch,benchmark}`) | `services/embeddings/client.py`; `services/embeddings/executor.py`; `api/kb/*`; `api/embedding_models/service.py`; `api/embedding_service/service.py` |
| N20 | `platform-workspace` → `ocr` | app → sidecar | HTTP JSON via `httpx` with Bearer | `ocr:8003` (`OCR_BASE_URL` default `http://ocr:8003`) | `Authorization: Bearer INTERNAL_OCR_TOKEN`; timeout 120 s | async HTTP | KB ingest extraction: `POST /v1/extract`; `/v1/models`, health/ready wrappers in client | `services/ocr/client.py`; `services/kb/ingest_worker.py`; `services/kb/ingestion.py` |
| N21 | `platform-workspace` → local filesystem storage | app → storage | POSIX filesystem read/write (shared bind mount) | `./backend:/app`; `STORAGE_DIR` default `storage/uploads` (alias `LOCAL_STORAGE_PATH`), relative to `/app` → host `backend/storage` | OS file permissions (container user); no encryption-at-rest in app | sync/async threadpool file I/O | Attachment bytes (upload/read/delete), KB document blobs (`kb://...` under `STORAGE_DIR/kb/`), export/temporary files | `services/gateway/attachments.py`; `services/kb/storage.py`; `api/kb/purge.py`; `core/config.py` |
| N22 | `embd` → `tei` | sidecar → sidecar | HTTP JSON | `http://tei:80` (`EMBD_TEI_URL` default); `GET /health`, `POST /v1/embeddings` | none on internal ml network | async HTTP 30 s timeout | Text embeddings for TEI-compatible models when `EMBD_TEXT_BACKEND=auto` (default) and healthy; ST fallback on failure; identity checked against pinned model/revision | `embd/src/embd/engine/tei.py`; `runtime.py`; `manager.py`; `config.py` |
| N23 | `platform-workspace` → `provider-runtime` | app → app | HTTP JSON + HTTP SSE | `http://provider-runtime:8000/internal/v1/invoke` (compose `PROVIDER_RUNTIME_BASE_URL=http://provider-runtime:8000`) | service JWT/shared token; `X-Request-ID`, service headers, `X-Deadline-Ms`; full unified envelope with broker `credential_ref` | sync JSON non-stream; async SSE chat stream; media/audio/embeddings unary | Canonical provider execution for in-app chat/stream, public media, compaction, prompts, agents, evals, LLM judge, external BYOK embeddings | `services/clients/provider_runtime.py`; `apps/runtime_app/routers/invoke.py`; compose platform env |
| N24 | `platform-workspace` → `provider-runtime` | app → app | HTTP JSON | `http://provider-runtime:8000/internal/v1/probe` | service auth + exact identity `platform-workspace`; `X-Request-ID` propagated | async JSON (60 s deadline) | Provider credential validation/discovery/health via runtime probe adapters | `services/clients/provider_runtime.py::probe`; `services/provider_health.py`; `api/providers/service.py`; `apps/runtime_app/routers/probe.py` |
| N25 | `gateway` → `platform-workspace` | edge → app | HTTP JSON POST | `/internal/v1/key-context` (`PLATFORM_BASE_URL=http://platform-workspace:8000`) | service JWT/shared token + exact `gateway` identity; `X-Request-ID`, split `X-Service-Name/Version`, `X-Deadline-Ms`; local keyctx cache 30s with per-hit Valkey tombstone/invalidation check | sync HTTP (async client) | Resolve `{key_hash}` → KeyContext or 200 null; raw key never sent | `rust/gateway/src/live.rs::key_context`; `api/keys/internal.py` |
| N26 | `gateway` → `platform-workspace` | edge → app | HTTP JSON POST | `/internal/v1/model-entry` | internal service auth; requires `X-Request-ID`; owner scope `user_id`/`org_ids` | sync | Owner-scoped catalog/pricing entry; scoped 404 deny; other failures fallback registered-model pricing | `rust/gateway/src/live.rs::model_entry`; `api/repository/internal.py::post_model_entry` |
| N27 | `gateway` → `platform-workspace` | edge → app | HTTP JSON POST | `/internal/v1/model-list` | internal auth; requires `X-Request-ID` | sync | Owner-scoped active model list for `/v1/models` and `/v1/me` | `rust/gateway/src/live.rs::list_models`; `api/repository/internal.py::post_model_list` |
| N28 | `gateway` → `platform-workspace` | edge → app | HTTP JSON POST | `/internal/v1/credential-mint` | internal auth + exact `gateway` identity; JSON `{provider_id,request_id,purpose:"invoke"}` | sync | Mint single-use `vault:s3-cred:*` ref, 60 s TTL; failure 503 | `rust/gateway/src/live.rs::mint_credential_ref`; `api/keys/internal.py::mint_credential` |
| N29 | `gateway` → `platform-workspace` | edge → app | HTTP JSON POST | `/internal/v1/guardrail-eval` (stage pre/post) | internal auth + gateway identity; requires `X-Request-ID` | sync | Policy resolution + evaluation; returns action/verdicts; triggers/notifications platform-side | `rust/gateway/src/live.rs::evaluate`; `routes.rs::{guardrail_pre,guardrail_post}`; `api/evals/internal.py` |
| N30 | `gateway` → `platform-workspace` | edge → app | HTTP JSON POST | `/internal/v1/accounting/reserve` | internal auth + gateway identity; `X-Request-ID` must match body `request_id` | sync | Atomic idempotent reserve: cap/pool checks against `usage_ledger` + open holds; inserts durable `budget_holds`; fail-closed 503 | `rust/gateway/src/live.rs::reserve`; `routes.rs::enforce`; `api/accounting/router.py`; `services/accounting/service.py` |
| N31 | `gateway` → `platform-workspace` | edge → app | HTTP JSON POST | `/internal/v1/accounting/finalize` | same auth/request-id binding | sync | Transactional/idempotent finalize: `usage_ledger` + hold terminal + same-tx outbox + legacy projections; success not returned without committed ledger | `rust/gateway/src/live.rs::finalize`; `routes.rs` non-stream/stream terminal; `services/accounting/service.py::finalize` |
| N32 | `gateway` → `platform-workspace` | edge → app | HTTP JSON POST | `/internal/v1/accounting/refund` | same auth/request-id binding | sync | Zero-usage refund/finalize failed-or-cancelled hold with ledger/projection semantics | `rust/gateway/src/live.rs::refund`; `routes.rs` failure/disconnect paths; `services/accounting/service.py::refund` |
| N33 | `gateway` → `platform-workspace` | edge → app | HTTP JSON POST | `/internal/v1/accounting/snapshot` | internal auth + gateway identity; `X-Request-ID` validated | sync | Authoritative spend snapshot (`usage_ledger` + open holds) for `/v1/me` and spend checks | `rust/gateway/src/live.rs::snapshot`; `routes.rs::key_identity`; `services/accounting/service.py::snapshot` |
| N34 | `gateway` → `platform-workspace` | edge → app | HTTP JSON POST | `/internal/v1/prompt-log-append` | internal auth + gateway identity; body carries `request_id` | sync best-effort (fail-open) | Capture prompt-log payload; policy-disabled returns `stored=false` 200; dedupe `(request_id,generation_id)` | `rust/gateway/src/live.rs::prompt_log_append`; `api/request_logs/internal.py::post_prompt_log_append`; `services/prompt_logging/capture.py` |
| N35 | `gateway` → `provider-runtime` | edge → runtime | HTTP JSON POST | `/internal/v1/invoke` (`PROVIDER_RUNTIME_BASE_URL=http://provider-runtime:8000`) | service JWT/shared token; `X-Request-ID`, split service headers, `X-Deadline-Ms`; body `credential_ref`, `service_identity=gateway/...`; identity exact `gateway` | sync JSON; single logical invoke (runtime owns provider retries/breaker) | Non-stream provider execution (chat endpoints; typed `ProviderResponse`) | `rust/gateway/src/upstream.rs`; `routes.rs::run_chat`; `apps/runtime_app/routers/invoke.py` |
| N36 | `gateway` → `provider-runtime` | edge → runtime | HTTP SSE POST | `/internal/v1/invoke` with `stream:true` | same as N35 | streaming SSE `data:` events; single breaker admission; no retry after bytes | Streamed provider execution (`StreamChunk` relay) | `rust/gateway/src/upstream.rs::invoke_stream`; `routes.rs::stream_chat`; `apps/runtime_app/routers/invoke.py::_stream` |
| N37 | `provider-runtime` → `platform-workspace` | runtime → app | HTTP JSON POST | `/internal/v1/credential/redeem` (`PLATFORM_BASE_URL` default `http://platform-workspace:8000`) | `Bearer INTERNAL_SERVICE_TOKEN` or service JWT; exact `provider-runtime` identity; routing allowlist provider-runtime-only; request-id handling per seam | sync HTTP 5 s timeout | Atomic GETDEL single-use credential ref (+request binding) for `vault:s3-cred:*`; returns provider material in memory | `apps/runtime_app/credentials.py::BrokerCredentialProvider`; `api/keys/internal.py::redeem_credential` |
| N38 | `provider-runtime` → `platform-workspace` | runtime → app | HTTP JSON POST | `/internal/v1/credential/resolve` | same headers/allowed identity as N37 | sync HTTP 5 s timeout | Resolve `provider:<uuid>` ref by platform-side provider row read/decrypt; path selected for non-vault refs | `apps/runtime_app/credentials.py::LocalCredentialProvider`; `api/keys/internal.py::resolve_credential` |
| N39 | `provider-runtime` → LLM/media providers | runtime → external | HTTPS JSON or provider SSE via canonical adapters | 10 endpoints: `chat_completions`, `responses`, `messages`, `converse`, `embeddings`, `images/generations`, `images/edits`, `audio/transcriptions`, `audio/speech`, `video/generations`; provider endpoints per §11 | provider material resolved per request; API keys/service account/SigV4; secrets memory-only; typed `ProviderHTTPError` mapping; scrubs errors | sync JSON non-stream; streaming SSE; media may long-poll | Canonical provider execution for gateway and platform callers (chat, embeddings, media, audio, video, probe) | `apps/runtime_app/routers/invoke.py`; `services/adapters/execution.py`; `services/adapters/{openai,anthropic,gemini,bedrock,factory,dispatch}.py` |
| N40 | `platform-workspace` → `models.dev` | app → external | HTTPS JSON GET | `https://models.dev/api.json?type=all`, `https://models.dev/models.json?type=all`, `https://models.dev/catalog.json?type=all` (consistency check only) | none; 60 s timeout, 2 attempts; triggered startup + every 6h + manual `POST /api/v1/model-repository/sync` | async HTTP/threadpool; failure preserves last-known-good | Provider/model catalog sync → `provider_catalog`, `canonical_model`, `model_repository`, sync run rows; failure recorded | `services/model_repository/sources.py`; `sync.py::run_sync`; `scheduler.py`; `api/repository/router.py` |

> **Pair-count normalization:** the 40 rows map to 21 distinct active directed pairs: Browser→frontend; Browser→platform-workspace (N02–N05); frontend→platform-workspace; External API client→gateway (N07–N09); External API client→platform-workspace (N10–N12); platform→postgres; migrate→postgres; platform→valkey; gateway→valkey; provider-runtime→valkey; platform→qdrant; platform→embd; platform→ocr; platform→filesystem; embd→tei; platform→provider-runtime (N23–N24); gateway→platform (N25–N34); gateway→provider-runtime (N35–N36); provider-runtime→platform (N37–N38); provider-runtime→external providers; platform→models.dev. Different destinations from a repeated source remain separate pairs.

### 8.2 Conditional/config-gated connections (§8B) — dashed in diagrams

**13 rows; 13 distinct conditional directed pairs.** None are active under default Compose unless the condition is met; live external behavior was not exercised in this pass.

| ID | Source → destination | Direction | Protocol / mechanism | Port / path | Auth / headers | Sync / async / streaming | Purpose / condition | Source references |
|---|---|---|---|---|---|---|---|---|
| Q01 | Browser → Google OAuth | client → external | HTTPS redirect (browser navigation) | `https://accounts.google.com/o/oauth2/v2/auth` (PKCE S256 redirect built by platform `/auth/google/login`) | OAuth client config; state/nonce/PKCE stored in Valkey `tollma:oauth_state:*` 10 min | sync redirect | Google login start; **config-gated** (`GOOGLE_*` credentials configured) | `frontend/src/services/api.ts::googleLoginUrl`; `api/auth/service.py::google_login_url` |
| Q02 | Browser → `models.dev` logo assets | client → external | HTTPS GET image | `https://models.dev/logos/<slug>.svg` when not locally vendored | none | browser asset fetch | Provider logo fallback in UI; **optional/fallback** | `frontend/src/components/ui/ProviderLogo.tsx`; `frontend/src/services/catalog.ts`; `services/model_repository/sources.py` |
| Q03 | `platform-workspace` → Google OAuth | app → external | HTTPS JSON POST/GET | `POST https://oauth2.googleapis.com/token` (code + PKCE verifier); `GET https://www.googleapis.com/oauth2/v3/userinfo` (Bearer access token) | OAuth client id/secret; state consumed single-use; UA/IP checked | async HTTP 10 s timeouts | Google code exchange + profile fetch; **config-gated**; endpoint returns 503-style config error when unset | `api/auth/service.py` |
| Q04 | `platform-workspace` → SMTP server | app → external | SMTP via `smtplib.SMTP(host, port, timeout=10)`; optional STARTTLS + login | `smtp_host:smtp_port` (default port 587, TLS true) | optional username/password; local env sandbox recipient in `local`; absent SMTP logs + in-memory outbox | synchronous inside request/job handlers (latency risk) | Verification, password reset, email-change notice, account deletion request/reminders, org invitations/requests, guardrail trigger/recovery emails; **config-gated** `SMTP_HOST` | `services/email/service.py::route_email`; `services/guardrails/notify.py`; `api/auth`/org/scheduler callers |
| Q05 | `platform-workspace` → `laya` | app → sidecar | HTTP JSON | `http://laya:8001/evaluate`, `GET /health` | no auth on internal ml network (host debug port loopback); semaphore 20, timeout precedence per-evaluator > policy > `LAYA_TIMEOUT_MS` default 5000 ms, health cache 30 s | async HTTP | Guardrail evaluator `laya` + guardrail health proxy/cache; **policy/config-gated** | `services/guardrails/laya.py`; `services/guardrails/evaluation.py`; `core/config.py` laya settings |
| Q06 | `platform-workspace` → JEV evaluator | app → external | HTTPS/HTTP JSON POST/GET | `POST {base_url}/evaluate`; validate `GET {base_url}/health`, fallback `/models`; numeric/DNS SSRF validation blocks local/private/localhost and unwraps NAT64 (`64:ff9b::/96`) / IPv4-mapped IPv6 to validate embedded IPv4 | `Authorization: Bearer <api_key>`; base_url validated before key attached | async HTTP (timeout bounded 1–30 s) | Guardrail evaluator `jev`; **policy/config-gated** | `services/guardrails/jev.py`; `services/guardrails/evaluation.py` |
| Q07 | `platform-workspace` → OpenAI Moderation | app → external | HTTPS JSON GET/POST | `GET https://api.openai.com/v1/models` (validate); `POST https://api.openai.com/v1/moderations` model `omni-moderation-latest` | `Authorization: Bearer <evaluator api_key>` stored encrypted per evaluator config | async HTTP 10 s default (timeout bounded) | Guardrail evaluator `openai_moderation`; **policy/config-gated**; failure follows policy `failure_action` | `services/guardrails/openai_moderation.py`; `services/guardrails/evaluation.py` |
| Q08 | `platform-workspace` → MCP server | app → external | JSON-RPC 2.0 HTTP POST | operator-configured MCP `base_url`; `Accept: application/json, text/event-stream`; `Content-Type: application/json`; follow_redirects false, SSRF allowlist + pinned DNS; loopback/private targets rejected; NAT64 (`64:ff9b::/96`) and IPv4-mapped IPv6 unwrapped/validated by embedded IPv4 | optional Bearer secret resolved from tools secret store; `HttpxMcpTransport` (transports `sse`/`streamable-http`) | sync threadpool (30 s default timeout) | MCP discovery/tool invocation via platform `POST /api/v1/mcp-servers/{server_id}/discover` and agent tool calls (`registry.invoke`); **operator-gated; live blocked/unverified** (`LIVE_BLOCKED=True`; external live verification requires public HTTPS server + creds) | `services/tools/mcp.py`; `api/tools/router.py`; `services/tools/registry.py` |
| Q09 | `platform-workspace` → external HTTP tool endpoint | app → external | HTTP/HTTPS JSON POST | operator-configured tool endpoint URL (stored `tools.endpoint` or test-invoke endpoint) via `POST /api/v1/tools/{tool_id}/test-invoke` or agent tool builder → `registry.invoke`; manual redirect containment (re-validate every hop), SSRF allowlist + pinned DNS; NAT64 (`64:ff9b::/96`) and IPv4-mapped IPv6 unwrapped/validated by embedded IPv4 | per-tool credentials resolved in memory; JSON or text response; timeout from tool row; approval-required tools refuse direct test-invoke 422 (`invoke it from an agent run`) | sync threadpool (default 30 s) | External HTTP tool test/invocation (tool approval/audit/guardrail hooks); **operator-gated; live unverified** | `services/tools/registry.py`; `services/tools/security.py`; `api/tools/router.py` |
| Q10 | `embd` → HF Hub / model artifacts | sidecar → external | HTTPS via `huggingface_hub.snapshot_download` | Hub repo id `EMBD_MODEL_ID` default `BAAI/bge-small-en-v1.5`, revision pinned `5c38ec7c405ec4b44b94cc5a9bb96e735b38267a`; optional `HF_TOKEN`; SDK-managed exact URLs | HF token only when configured/gated model; cache marker; disk preflight | async threadpool download | First-run cold cache / admin download/switch into `embd_model_cache`; **conditional cold-cache/admin** | `embd/src/embd/engine/downloader.py`; `adapters.py`; `config.py` |
| Q11 | `laya` → HF Hub / model artifacts | sidecar → external | HTTPS via `laya` package/Hugging Face hub cache | checkpoint `typed-decisions` (model version `laya-td-1.0.0`), `HF_HUB_CACHE=/app/.cache`; exact remote URL not explicit in repo | package-managed cache; no app secret config | startup cold-cache download | Load guardrail checkpoint on first start into `laya_model_cache`; **conditional cold-cache** | `laya/Dockerfile`; `laya/config.py`; `laya/README.md`; `laya/MODEL_VERSION` |
| Q12 | `ocr` → PaddleOCR/PaddleX model artifacts | sidecar → external | HTTPS SDK-managed download | PaddleOCR PP-OCRv5 mobile det+rec; cache `/models`; exact remote URL not present in repo | none; warmup must succeed | startup/warmup threadpool | Cold-cache model download into `ocr-model-cache`; **conditional cold-cache** | `ocr/src/ocr/engine/adapters.py`; `ocr/scripts/prepull_models.py`; `ocr/Dockerfile` |
| Q13 | `ocr` → optional Qwen-VL-OCR endpoint | sidecar → external/optional | HTTP/HTTPS JSON POST/GET | `{OCR_BASE_URL}/chat/completions`, `{OCR_BASE_URL}/models` (fallback base liveness); default base_url only used when adapter selected | `Authorization: Bearer OCR_API_KEY` when configured; `OCR_MODEL`; 120 s timeout, one bounded retry | async HTTP | Optional third-party OCR adapter; **config-gated** `OCR_ADAPTER_KIND=qwen-vl-ocr`; not Compose default; live unverified | `ocr/src/ocr/engine/adapters.py::QwenVLOCRExtractor`; `ocr/src/ocr/engine/defaults.py`; `ocr/src/ocr/api/service.py` |

### 8.3 Health/readiness probes (§8C)

**11 Compose healthcheck rows.** Probes execute inside each container / Docker healthcheck context; `migrate` has no healthcheck and is gated by exit status (`service_completed_successfully`).

| ID | Probe → target | Protocol / path | Credentials / mechanism | Behavior / nuance | Source |
|---|---|---|---|---|---|
| P01 | Compose healthcheck → `frontend` | HTTP GET `http://127.0.0.1:3000/` via `wget` | none | Informational; start_period 60 s; no dependents | `docker-compose.yml` frontend healthcheck |
| P02 | Compose healthcheck → `platform-workspace` | HTTP GET `http://localhost:8000/health/ready` via Python urllib | none | 200 requires `SELECT 1` + `alembic_version` equals expected head(s); 503 degraded on PG/migration mismatch; does not check Valkey/embd/qdrant | `docker-compose.yml`; `api/health/router.py::readiness` |
| P03 | Compose healthcheck → `gateway` (Rust) | HTTP GET `curl -fsS http://127.0.0.1:8000/health/ready` | none | 503 unless Valkey reachable (when `CACHE_ENABLED` true) + HTTP GET invoke (provider-runtime) and broker/catalog (platform) base URLs reachable (2 s timeout; any HTTP status counts); startup uses same required downstream gate | `rust/gateway/src/routes.rs::health_ready`; `main.rs`; `docker-compose.yml` |
| P04 | Compose healthcheck → `provider-runtime` | HTTP GET `http://localhost:8000/health/ready` | none | Always HTTP 200: returns `valkey: reachable|bypass`; never 503 on Valkey outage | `apps/runtime_app/main.py::ready`; `docker-compose.yml` |
| P05 | Compose healthcheck → `postgres` | `pg_isready -U ${POSTGRES_USER} -d ${POSTGRES_DB}` | DB env | Standard Postgres readiness | `docker-compose.yml` postgres healthcheck |
| P06 | Compose healthcheck → `valkey` | `valkey-cli ping` | none (internal CLI) | RESP PONG | `docker-compose.yml` valkey healthcheck |
| P07 | Compose healthcheck → `qdrant` | raw HTTP GET `/readyz` over bash `/dev/tcp/127.0.0.1/6333` | none | Requires 200 OK; no curl/wget in image; dependents order on `service_started`, not this probe | `docker-compose.yml` qdrant healthcheck |
| P08 | Compose healthcheck → `embd` | HTTP GET `http://localhost:8002/ready` via Python urllib | none | 503 until model loaded/validated; probe does not run inference; dependents order on `service_started` | `docker-compose.yml`; `embd/src/embd/api/router.py::ready` |
| P09 | Compose healthcheck → `tei` | HTTP GET `http://localhost:80/health` via curl | none | TEI liveness; fresh-volume crash loop until shared cache exists | `docker-compose.yml` tei healthcheck |
| P10 | Compose healthcheck → `ocr` | HTTP GET `http://localhost:8003/ready` via Python urllib | none | 503 until warmup succeeds AND `OCR_CAPABILITY_CONFIRMED=true`; dependents order on `service_started` | `docker-compose.yml`; `ocr/src/ocr/api/router.py::ready` |
| P11 | Compose healthcheck → `laya` | HTTP GET `http://localhost:8001/ready` via Python urllib | none | Real readiness: 200 only after checkpoint loaded + warmup success; 503 while unloaded/failed (same body shape; `/health` also 503 when unloaded) | `docker-compose.yml`; `laya/app.py::{health,ready}` |

### 8.4 Startup/orchestration dependencies (§8D)

**14 Compose `depends_on` rows.** These are startup/health ordering edges, not network data-plane connections.

| ID | Dependent → dependency | Condition | Note | Source |
|---|---|---|---|---|
| S01 | `migrate` → `postgres` | `service_healthy` | Run `alembic upgrade heads` then exit 0 | `docker-compose.yml` `migrate.depends_on` |
| S02 | `gateway` → `valkey` | `service_healthy` | Runtime RESP operational limits/idempotency (N16) | `docker-compose.yml` |
| S03 | `gateway` → `platform-workspace` | `service_healthy` | Internal seams/broker/catalog dependency | `docker-compose.yml` |
| S04 | `gateway` → `provider-runtime` | `service_healthy` | Invoke dependency | `docker-compose.yml` |
| S05 | `provider-runtime` → `valkey` | `service_healthy` | Runtime RESP probe cache (N17); no DB/sidecar deps | `docker-compose.yml` |
| S06 | `platform-workspace` → `postgres` | `service_healthy` | Runtime SQL direct (N13) | `docker-compose.yml` |
| S07 | `platform-workspace` → `valkey` | `service_healthy` | Runtime RESP (N15) | `docker-compose.yml` |
| S08 | `platform-workspace` → `qdrant` | `service_started` | Runtime Qdrant client (N18); designed graceful per-request fail-closed, not boot-gated | `docker-compose.yml` |
| S09 | `platform-workspace` → `embd` | `service_started` | Runtime embd client (N19) | `docker-compose.yml` |
| S10 | `platform-workspace` → `ocr` | `service_started` | Runtime ocr client (N20) | `docker-compose.yml` |
| S11 | `platform-workspace` → `laya` | `service_started` | Ordering only; guardrail calls policy-gated (Q05) | `docker-compose.yml` |
| S12 | `platform-workspace` → `migrate` | `service_completed_successfully` | Schema gate | `docker-compose.yml` |
| S13 | `platform-workspace` → `provider-runtime` | `service_healthy` | Canonical provider execution dependency (N23/N24) | `docker-compose.yml` |
| S14 | `frontend` → `platform-workspace` | `service_healthy` | SSR/UI backend dependency | `docker-compose.yml` |

### 8.5 Storage/mount attachment rows (§8E)

**16 records: 9 named-volume mounts across 8 named volumes + 6 bind mounts + 1 local-storage backing record.** Not counted as network connections.

| ID | Owner / target → storage | Mount / mechanism | Mode | Purpose / note | Source |
|---|---|---|---|---|---|
| V01 | `postgres` → volume `postgres_data` | `postgres_data:/var/lib/postgresql/data` | RW | Durable PG data | `docker-compose.yml` volumes |
| V02 | `valkey` → volume `valkey_data` | `valkey_data:/data` | RW | AOF (`--appendonly yes`) persistence | `docker-compose.yml` |
| V03 | `qdrant` → volume `qdrant_data` | `qdrant_data:/qdrant/storage` | RW | Vector index storage | `docker-compose.yml` |
| V04 | `embd` → volume `embd_model_cache` | `embd_model_cache:/models` | RW | HF model hub cache / downloads | `docker-compose.yml` |
| V05 | `tei` → volume `embd_model_cache` | `embd_model_cache:/data:ro` | RO | Reads pinned snapshot offline; shared with embd | `docker-compose.yml` |
| V06 | `ocr` → volume `ocr-model-cache` | `ocr-model-cache:/models` | RW | PaddleOCR/PaddleX model cache | `docker-compose.yml` |
| V07 | `laya` → volume `laya_model_cache` | `laya_model_cache:/app/.cache` | RW | HF cache/checkpoint persistence | `docker-compose.yml` |
| V08 | `frontend` → volume `frontend_node_modules` | `frontend_node_modules:/app/node_modules` | RW | Dev dependencies cache | `docker-compose.yml` |
| V09 | `frontend` → volume `frontend_next` | `frontend_next:/app/.next` | RW | Next/Turbopack build output | `docker-compose.yml` |
| V10 | `migrate` → compose project directory | bind `./backend:/app` | RW | Backend code/alembic; no data-store mount | `docker-compose.yml` |
| V11 | `migrate` → compose project directory | bind `./docs:/docs:ro` | RO | Docs read-only bind | `docker-compose.yml` |
| V12 | `provider-runtime` → compose project directory | bind `./backend:/app` | RW | Backend code | `docker-compose.yml` |
| V13 | `platform-workspace` → compose project directory | bind `./backend:/app` | RW | Backend code + `STORAGE_DIR` backing host `backend/storage` | `docker-compose.yml` |
| V14 | `platform-workspace` → compose project directory | bind `./docs:/docs:ro` | RO | Docs read-only bind | `docker-compose.yml` |
| V15 | `frontend` → compose project directory | bind `./frontend:/app` | RW | Host dev source bind | `docker-compose.yml` |
| V16 | Shared local storage path (no named volume) | `STORAGE_DIR` default `storage/uploads` (alias `LOCAL_STORAGE_PATH`) relative to container `/app` → host `backend/storage` | RW host directory | Attachments + KB blobs; **no named volume; production image without mount ephemeral** | `core/config.py`; `services/gateway/attachments.py::storage_root`; `services/kb/storage.py`; `docker-compose.yml` |

### 8.6 Implemented-but-uncalled and unverified-live items (§8F)

**17 capability-level items: 6 uncalled/no-production-caller compatibility seams + 11 live-unverified integrations.** None of the uncalled seams are drawn as active edges. Live-unverified integration paths that have implemented conditional code remain dashed in diagrams; live verification is explicitly not claimed.

#### Implemented endpoints/client branches with no verified production caller (6)

| ID | Item | Destination / behavior | Status / evidence | Source references |
|---|---|---|---|---|
| U01 | `GET /internal/v1/spend-snapshot` | Legacy compatibility shim delegating to canonical `accounting.snapshot`; Rust gateway uses `/internal/v1/accounting/snapshot`; `SPEND_SNAPSHOT_URL` remains a validated legacy setting | Implemented endpoint, **no production caller verified** (tests/contracts only) | `api/budgets/internal.py::read_spend_snapshot`; `rust/gateway/src/live.rs` |
| U02 | `POST /internal/v1/budget-reserve` | Legacy compatibility shim over canonical `accounting.reserve` with adopt-by-request-id semantics | Implemented endpoint, **no production caller verified** | `api/budgets/internal.py::reserve_budget` |
| U03 | `POST /internal/v1/budget-settle` | Legacy compatibility shim over canonical `accounting.finalize` | Implemented endpoint, **no production caller verified** | `api/budgets/internal.py::settle_budget` |
| U04 | `POST /internal/v1/budget-refund` | Legacy compatibility shim over canonical `accounting.refund` | Implemented endpoint, **no production caller verified** | `api/budgets/internal.py::refund_budget` |
| U05 | `POST /internal/v1/pool-check` | Legacy compatibility shim over budget pool verdict; Python session paths use in-process engines/canonical accounting | Implemented endpoint, **no production caller verified** | `api/budgets/internal.py::check_pool` |
| U06 | `POST /internal/v1/ledger-append` | Legacy ledger-append seam (targets `api_request_logs`/`request_logs`); canonical accounting finalize writes ledger + projections transactionally; Rust/Python production use accounting | Implemented endpoint, **no production caller verified** | `api/request_logs/internal.py::post_ledger_append`; `services/ledger/seams.py` |

#### Live-unverified integration items (11)

| ID | Item | Behavior / condition | Status / evidence | Source references |
|---|---|---|---|---|
| U07 | LLM/media provider APIs (all 10 endpoints via runtime) | Live external provider traffic requires operator credentials; docs/unit/contract coverage do not prove live provider accounts | Source-verified; **live not exercised in this pass** | `services/adapters/**`; `apps/runtime_app/routers/invoke.py` |
| U08 | MCP server live transport | `HttpxMcpTransport` supports public HTTPS MCP via JSON-RPC with SSRF/DNS pin; `LIVE_BLOCKED=True`; local verification requires public HTTPS server + credentials (loopback/private blocked by SSRF) | Source-verified; **live blocked/unverified** | `services/tools/mcp.py`; `api/tools/router.py`; `services/tools/registry.py` |
| U09 | External HTTP tool live endpoint | Operator-configured public HTTP(S) tool; test-invoke approval-gated 422; agent runs invoke via registry; live requires external server | Source-verified; **live unverified** | `services/tools/registry.py`; `services/tools/security.py`; `api/tools/router.py` |
| U10 | Google OAuth live | Requires operator Google client credentials; config-gated 503 when unset | Source-verified; **live not exercised** | `api/auth/service.py` |
| U11 | SMTP delivery live | Requires operator SMTP settings; absent = sandbox/outbox log | Source-verified; **live not exercised** | `services/email/service.py`; `services/guardrails/notify.py` |
| U12 | models.dev catalog live network | Outbound HTTPS to models.dev; failure preserves last-known-good | Source-verified; **live not exercised** | `services/model_repository/sources.py`; `sync.py` |
| U13 | Hugging Face model downloads (embd/laya) | Cold-cache checkpoint download; exact remote URLs SDK/package-managed; `HF_TOKEN` for gated models | Source-verified; **live not exercised** | `embd/src/embd/engine/downloader.py`; `laya/Dockerfile` |
| U14 | PaddleOCR/PaddleX model artifact download | Cold-cache warmup download; exact URLs SDK-managed/unverified | Source-verified; **live not exercised** | `ocr/src/ocr/engine/adapters.py`; `ocr/scripts/prepull_models.py` |
| U15 | Optional Qwen-VL-OCR endpoint | `OCR_ADAPTER_KIND=qwen-vl-ocr`; third-party endpoint/credentials | Source-verified; **live unverified** | `ocr/src/ocr/engine/adapters.py::QwenVLOCRExtractor` |
| U16 | JEV evaluator live | Operator base_url + API key; global-host allowlist rejects local/private/reserved | Source-verified; **live not exercised** | `services/guardrails/jev.py` |
| U17 | OpenAI Moderation live | Requires evaluator API key; remote endpoint validation/evaluation | Source-verified; **live not exercised** | `services/guardrails/openai_moderation.py` |

---

## 9. API Surfaces, Seams, and Route Ownership

### 9.1 Ports and route ownership summary (dual public edges)

ToLLma has **two authoritative public API edges**; route ownership is split intentionally (policy-drift risk documented in §14.1 item 11):

- **Public LLM chat edge — Rust gateway host `:8101` (container `:8000`):** `/health`, `/health/live`, `/health/ready`, `/health/cache`, `/v1/chat/completions`, `/v1/responses`, `/v1/messages`, `/v1/models`, `/v1/me`, `/api/v1/gateway/chat` (API-key non-stream), and `/v1/images/generations`, `/v1/images/edits`, `/v1/videos/generations` (422 `not_implemented`). No agent invoke route, no in-app streaming/attachments/pickers, no invitation/legal routes. There is no Python public LLM chat gateway.
- **Public media API edge + platform/workspace app surface — `platform-workspace` host `:8000` (container `:8000`):** all platform/workspace APIs, `/auth/*`, `/api/admin/*`, `/api/v1/*`, authoritative public media API `/v1/images/*` & `/v1/videos/generations` (own API-key auth/policy/guardrail/idempotency/accounting pipeline), public agent invoke `/v1/agents/{agent_id}/invoke`, public share/legal/incidents/subprocessors, in-app gateway/chat/stream/pickers/attachments, health endpoints (`/health`, `/health/live` alias, `/health/ready`, `/health/cache`), and `/internal/v1/*` seams. It does **not** serve `/v1/chat/completions`, `/v1/responses`, `/v1/messages` (gateway only; 404 on platform).
- **`provider-runtime` host `:8102` (container `:8000`):** `/health/live`, `/health/ready`, `/internal/v1/invoke`, `/internal/v1/probe`.
- **Frontend docs pages:** `frontend/src/app/docs/**` point SDK/chat examples at `http://localhost:8101/v1` and public media examples at `http://localhost:8000/v1` (matching implemented route ownership).

### 9.2 Public LLM chat API-key routes (Rust gateway `:8101`)

| Route | Behavior |
|---|---|
| `POST /v1/chat/completions` | OpenAI Chat JSON non-stream or SSE `stream:true`; endpoint `chat_completions` |
| `POST /v1/responses` | OpenAI Responses JSON or SSE; endpoint `responses` |
| `POST /v1/messages` | Anthropic Messages JSON or SSE; endpoint `messages` |
| `GET /v1/models` | Owner-scoped active models via `POST /internal/v1/model-list` |
| `GET /v1/me` | Key identity + budget/spend snapshot via canonical accounting snapshot |
| `POST /api/v1/gateway/chat` | API-key non-stream chat without in-app attachment/client_key shape |
| `POST /v1/images/generations`, `/v1/images/edits`, `/v1/videos/generations` | Always 422 `not_implemented` (no auth extractor); authoritative media API is platform `:8000` |
| `GET /health`, `/health/live`, `/health/ready`, `/health/cache` | Health/readiness/cache status |

### 9.3 Public media API edge routes (`platform-workspace :8000`)

`POST /v1/images/generations`, `POST /v1/images/edits`, `POST /v1/videos/generations` — API-key authentication against PostgreSQL, model/owner scope + key policy, guardrail pre, idempotency via Valkey, canonical accounting reserve/finalize/refund, canonical provider-runtime invoke, prompt-log capture. Response shapes: images (`data` base64 list / `created` / `model`), video (`id`/`object`/`status`/`created`/`model`/`data`). This is the authoritative public media edge, not a Rust route and not a Python LLM chat gateway.

### 9.4 Platform + workspace API feature packages (43)

| # | Package | Prefix / path shape | Purpose |
|---:|---|---|---|
| 1 | `accounting` | internal `/internal/v1/accounting/*` | Canonical accounting reserve/finalize/refund/snapshot |
| 2 | `admin` | `/api/admin` | Platform admin analytics/operations; includes `GET /api/admin/health/stream` SSE live health (platform-admin only) |
| 3 | `agent_runs` | `/api/v1/agent-runs/*`; `/v1/agents/{agent_id}/invoke` | Session test-invoke (202 queued), inspector/approvals/SSE events; API-key public invoke (platform-origin) |
| 4 | `agents` (+ `secrets`) | `/api/v1/agents`, `/api/v1/secrets` | Agent CRUD/versions/bindings; secrets management |
| 5 | `analytics` | `/api/v1/analytics` | Platform analytics aggregation APIs (usage_ledger-backed) |
| 6 | `analytics_api` | `/api/analytics` | Thin analytics window parsing/delegation |
| 7 | `attachments` | `/api/v1/chat/attachments` | Chat attachment upload/content/delete on platform |
| 8 | `auth` | `/auth` | Signup/login/refresh/verify/reset/Google OAuth endpoints |
| 9 | `benchmarks` | `/api/v1/benchmarks` | Benchmark run endpoints |
| 10 | `budgets` | `/api/v1/budgets` (+ legacy internal budget seams) | Budget pool CRUD/policy; legacy compatibility shims |
| 11 | `catalog` | `/api/v1/catalog` | Provider catalog endpoints |
| 12 | `conversations` | `/api/v1/conversations` | Conversations/messages/compaction/active generation/shares integration (`internal.py` has no mounted POST summarize route) |
| 13 | `embedding_models` | `/api/v1/embedding-models` | Embedding model registry + probe/visibility |
| 14 | `embedding_service` | `/api/v1/embedding-service` | Platform-admin embd service management (download/switch/benchmark/status) |
| 15 | `evals` | `/api/v1/evals` (+ `/internal/v1/guardrail-eval`) | Eval datasets/runs/results (durable worker, 9 targets); guardrail evaluation seam |
| 16 | `exports` | `/api/v1/exports` | Conversation exports (MD/JSON/PDF) and analytics exports (CSV/XLSX/JSON) |
| 17 | `gateway` | `/api/v1/gateway`, `/api/v1/chat` | In-app chat/stream/cancel/status/reattach/key-picker routes owned by platform |
| 18 | `governance` | `/api/v1/governance` | Governance/compliance endpoints |
| 19 | `guardrails` | `/api/v1/guardrails` | Guardrail policies/evaluators/triggers management |
| 20 | `health` | `/health`, `/health/live` (alias), `/health/ready`, `/health/cache` | Shared health endpoints (no auth); `/health/live` alias available alongside `/health` |
| 21 | `incidents` | `/api/v1/incidents/reports/*`, `/api/v1/subprocessors`, `/api/admin/compliance/*` | Public compliance intake/trust feed; platform-admin compliance operations |
| 22 | `kb` | `/api/v1/kb` | Knowledge bases/documents/jobs/reindex/embedding-migration/retrieve-test |
| 23 | `keys` | `/api/v1/keys` (+ `/internal/v1` key/credential seams) | API key CRUD/policies/IP/model permissions; key-context + credential mint/redeem/resolve seams |
| 24 | `legal` | `/api/v1/legal` | Public legal document reads; platform-admin writes; authed acceptances |
| 25 | `memory` | `/api/v1/memory` | Memory facts CRUD/correction/recall-preview/delete (vector recall + lexical fallback; sensitive gates) |
| 26 | `messages` | `/api/v1/messages` | Message intelligence: history/edit/regenerate/generations/branches |
| 27 | `models` | `/api/v1/models` | Registered model endpoints |
| 28 | `notifications` | `/api/v1/notifications` | Owner-scoped in-app notifications |
| 29 | `orgs` | `/api/v1/orgs` (11 composed subrouters: overview/members/permissions/teams/invitations/requests/audit/keys/providers/budgets/analytics) | Organization management, membership, RBAC, org providers/keys/budgets/analytics |
| 30 | `privacy` | `/api/v1/privacy` | Privacy/DSR/consent endpoints |
| 31 | `prompt_logging` | `/api/v1/prompt-logs` | Prompt-log settings/targets/overrides/log reads (synchronous fail-open capture) |
| 32 | `prompts` | `/api/v1/prompts` | Prompt templates/versions/render/test/compare (via canonical provider client) |
| 33 | `providers` | `/api/v1/providers` | Provider CRUD, validation/discovery/health via runtime probe, credentials (encrypted) |
| 34 | `public_gateway` | `/v1` (media routes only) | Authoritative public media API edge on platform: media generation/edit/video with own API-key policy/guardrail/idempotency/accounting pipeline |
| 35 | `repository` | `/api/v1/model-repository` (+ internal `/model-entry`, `/model-list`) | Model catalog/repository lookup, sync, map, stats; manual sync trigger |
| 36 | `request_logs` | `/api/v1/request-logs` (+ `/internal/v1/ledger-append` legacy, `/prompt-log-append`) | Request-log observability/aggregates (usage_ledger-backed); legacy ledger compatibility seam + prompt-log append |
| 37 | `scores` | `/api/v1/scores` | Score endpoints |
| 38 | `search` | `/api/v1/search` | Global conversation search endpoints |
| 39 | `security` | `/api/v1/security` | Security/compliance endpoints |
| 40 | `settings` | `/api/v1/settings` | User/workspace settings/preferences |
| 41 | `shares` | `/api/v1/shares` | Conversation shares (owner CRUD + public read) |
| 42 | `tools` | `/api/v1/tools`, `/api/v1/mcp-servers` | Tool CRUD/test-invoke/approvals; MCP server CRUD/discover |
| 43 | `traces` | `/api/v1/traces` | Read-only trace inspector endpoints |

Platform app mounts 51 `include_router` calls (43 feature packages incl composed org/tool routers + internal seam routers). Removed platform mounts: `gateway_app`, `providers/internal.py` (`provider-entry`), `pricing-snapshot`/`model-entry GET`/`summarize` service functions.

### 9.5 `/internal/v1/*` seams (platform-workspace) — exact methods/auth

All require `require_internal_auth` (service JWT or shared token; unconfigured → 503; invalid → 401). Route-group caller allowlists are exact service names (`gateway` or `provider-runtime` as noted). Header requirements are route-specific; not every seam requires `X-Request-ID`.

| Method / path | Caller allowlist / additional headers | Caller status | Purpose | Source |
|---|---|---|---|---|
| `POST /internal/v1/accounting/reserve` | exact `gateway`; optional `X-Request-ID` validated, must match body `request_id` | **active Rust N30** | Atomic idempotent reserve: caps/pools against ledger+holds, durable hold insert; fail-closed | `api/accounting/router.py`; `services/accounting/service.py` |
| `POST /internal/v1/accounting/finalize` | exact `gateway`; request-id binding | **active Rust N31** | Transactional finalize ledger+hold+outbox+projections | `api/accounting/router.py` |
| `POST /internal/v1/accounting/refund` | exact `gateway`; request-id binding | **active Rust N32** | Zero-usage refund / failed-cancel finalize | `api/accounting/router.py` |
| `POST /internal/v1/accounting/snapshot` | exact `gateway`; optional `X-Request-ID` validated | **active Rust N33** | Ledger actuals + open holds snapshot | `api/accounting/router.py` |
| `POST /internal/v1/key-context` | exact `gateway`; no route X-Request-ID requirement | **active Rust N25** | KeyContext by sha256 hash; 200 null on miss | `api/keys/internal.py` |
| `POST /internal/v1/credential-mint` | exact `gateway` | **active Rust N28** | Mint single-use `vault:s3-cred:*` ref 60 s | `api/keys/internal.py` |
| `POST /internal/v1/credential/redeem` | exact `provider-runtime` | **active N37** | Atomic GETDEL consume + request binding; returns material | `api/keys/internal.py` |
| `POST /internal/v1/credential/resolve` | exact `provider-runtime` | **active path by ref type N38** | Resolve `provider:<uuid>` material server-side | `api/keys/internal.py` |
| `POST /internal/v1/model-entry` | exact `gateway`; requires `X-Request-ID` | **active Rust N26** | Owner-scoped entry + pricing | `api/repository/internal.py` |
| `POST /internal/v1/model-list` | exact `gateway`; requires `X-Request-ID` | **active Rust N27** | Owner-scoped active catalog list | `api/repository/internal.py` |
| `POST /internal/v1/guardrail-eval` | exact `gateway`; requires `X-Request-ID` | **active Rust N29** | Pre/post policy resolution + evaluation + triggers/notifications | `api/evals/internal.py` |
| `POST /internal/v1/prompt-log-append` | exact `gateway`; body `request_id` | **active Rust N34** | Synchronous fail-open prompt-log capture; policy-disabled stored=false 200 | `api/request_logs/internal.py`; `services/prompt_logging/capture.py` |
| `GET /internal/v1/spend-snapshot` | exact `gateway`; optional `X-Request-ID` validated | **implemented compatibility shim; no caller U01** | Canonical snapshot in legacy wire shape | `api/budgets/internal.py` |
| `POST /internal/v1/budget-reserve` | exact `gateway`; request-id binding | **implemented compatibility shim; no caller U02** | Canonical reserve in legacy shape | `api/budgets/internal.py` |
| `POST /internal/v1/budget-settle` | exact `gateway`; request-id binding | **implemented compatibility shim; no caller U03** | Canonical finalize in legacy shape | `api/budgets/internal.py` |
| `POST /internal/v1/budget-refund` | exact `gateway`; request-id binding | **implemented compatibility shim; no caller U04** | Canonical refund in legacy shape | `api/budgets/internal.py` |
| `POST /internal/v1/pool-check` | exact `gateway` | **implemented compatibility shim; no caller U05** | Budget pool breach verdict | `api/budgets/internal.py` |
| `POST /internal/v1/ledger-append` | exact `gateway`; `X-Request-ID` matches envelope; targets `api_request_logs`/`request_logs` | **implemented compatibility seam; no production caller U06** | Legacy ledger projection append | `api/request_logs/internal.py` |
| Removed | — | — | `GET /internal/v1/key-context`, `GET /internal/v1/model-entry`, `GET /internal/v1/pricing-snapshot`, `GET /internal/v1/provider-entry`, `POST /internal/v1/summarize`, `messages` ledger target | source inspection |

### 9.6 `provider-runtime` routes

| Method / path | Auth / behavior | Source |
|---|---|---|
| `GET /health/live` | open; `{status,service,version}` | `apps/runtime_app/main.py` |
| `GET /health/ready` | open; always HTTP 200; reports Valkey reachable/bypass | `apps/runtime_app/main.py` |
| `POST /internal/v1/invoke` | internal auth + exact identity allowlist `gateway`/`platform-workspace` with header/body/JWT/request-id binding; all 10 endpoints (`chat_completions`, `responses`, `messages`, `converse`, `embeddings`, `images/generations`, `images/edits`, `audio/transcriptions`, `audio/speech`, `video/generations`); `stream:true` only chat endpoints; requires `credential_ref`; sampling/tools/tool_choice forwarded unary+stream; typed usage incl cache/reasoning; typed `media`/`media_usage`/`embeddings`; JSON non-stream or SSE stream; runtime owns bounded provider retry/breaker; typed `ProviderHTTPError` mapping 401/403→INVALID_CREDENTIALS, 404→MODEL_NOT_FOUND, 402→PROVIDER_ERROR non-retryable fixed message `provider payment required`, 429→RATE_LIMITED, 5xx→MODEL_UNAVAILABLE; no raw body; no retry after bytes | `apps/runtime_app/routers/invoke.py`; `services/adapters/execution.py`; `core/exceptions.py` |
| `POST /internal/v1/probe` | internal auth + exact identity allowlist `gateway`/`platform-workspace`; exactly one of inline `credentials`/`credential_ref`; validates/discovers via adapters (`run_probe`); sanitizes validation message; Valkey probe cache TTL 300 s; propagates/validates request id | `apps/runtime_app/routers/probe.py`; `services/adapters/execution.py` |

### 9.7 Sidecar routes

| Service | Method / path | Auth | Purpose | Source |
|---|---|---|---|---|
| `embd` | `GET /health` (alias `/v1/health`), `GET /ready` (alias `/v1/ready`) | open; `/ready` probes no inference; 503 until loaded/validated | liveness/readiness | `embd/src/embd/api/router.py`; `app.py` |
| `embd` | `GET /v1/status`, `GET /v1/models` | Bearer `INTERNAL_EMBED_TOKEN` | runtime status / verified catalog | same |
| `embd` | `POST /v1/embeddings`, `POST /v1/embed` (legacy deprecation headers), `POST /v1/embed-image` (422 unless multimodal) | Bearer token | text/image embeddings | same |
| `embd` | `POST /v1/admin/download`, `GET /v1/admin/downloads`, `POST /v1/admin/switch`, `POST /v1/admin/benchmark` | Bearer token | admin model lifecycle | same |
| `tei` | `POST /v1/embeddings`, `GET /health` | none on ml | OpenAI-compatible embeddings + liveness | `embd/src/embd/engine/tei.py`; compose |
| `ocr` | `GET /health` (alias `/v1/health`) | open | liveness | `ocr/src/ocr/api/router.py` |
| `ocr` | `GET /ready` (alias `/v1/ready`) | open verdict (authed gets model/detail) | 503 until warmup + `OCR_CAPABILITY_CONFIRMED=true` | same |
| `ocr` | `POST /v1/extract`, `GET /v1/models` | Bearer `INTERNAL_OCR_TOKEN` | batch extraction / model inventory | `ocr/src/ocr/api/router.py`; `service.py` |
| `laya` | `GET /health` | none on ml | liveness/info; 503 when model unloaded | `laya/app.py` |
| `laya` | `GET /ready` | none | 200 when checkpoint loaded + warmup succeeded; 503 while unloaded/failed (real readiness) | `laya/app.py` |
| `laya` | `POST /evaluate` | none on ml | `{text,categories[]}` → verdict/confidence/categories/reason; 413 oversize; 503 not ready/inference failure | `laya/app.py` |

### 9.8 Frontend/SSE endpoints

- **Frontend UI:** all browser calls use `apiBase()` (`frontend/src/services/api.ts`: `BACKEND_URL ?? NEXT_PUBLIC_API_URL ?? http://localhost:8000`) targeting platform-workspace `:8000`. `frontend/src/services/api.ts` has no `gatewayBase()`; attachment upload/content (`/api/v1/chat/attachments`), chat key/model pickers (`/api/v1/chat/keys`, `/api/v1/chat/models`), in-app streaming all use `apiBase()`. A unit test pins that setting legacy `NEXT_PUBLIC_GATEWAY_URL`/`:8103` is ignored.
- **SSE endpoints consumed by browser:**
  - `POST /api/v1/gateway/stream`, `GET /api/v1/gateway/stream/{generation_id}` — `fetch` ReadableStream parser, session cookie/CSRF.
  - `GET /api/v1/agent-runs/{run_id}/events` — `fetch` ReadableStream SSE parser; server bounded polling (~6 s).
  - `GET /api/admin/health/stream` — `EventSource(withCredentials=true)`; platform-admin only; ~2 s frames.
- **Streaming API on Rust (`gateway` :8101):** external API clients only (`POST /v1/chat/completions|responses|messages` with `stream:true`, SSE). The frontend has no configured connection to `:8101`; public SDK docs (`frontend/src/app/docs/**`) direct external clients to `:8101/v1` for chat and `:8000/v1` for media.

---

## 10. Database and Infrastructure Ownership

### 10.1 PostgreSQL

- **Engine/image:** `postgres:17` (digest pinned); container `:5432`; host loopback `127.0.0.1:${POSTGRES_PORT}` (requires env); volume `postgres_data` at `/var/lib/postgresql/data`; `pg_isready` healthcheck.
- **Schema size:** **101 SQLAlchemy tables** across **41 entity model modules + `__init__.py`** (42 `.py` files) under `backend/src/tollms/models/`; **23 Alembic revisions**, single head **`p4a_async_runtime`**. Latest additions: `acct_p3_canonical_ledger` (creates `usage_ledger`, backfills legacy ledgers non-destructively in keyset batches, extends `budget_holds`) → `p4a_async_runtime` (adds `agent_runs.input_cipher/attempts/heartbeat_at/last_error` + status/heartbeat index, `tools.endpoint`, `eval_runs.model_id/finished_at` + FK/index, `kb_ingest_jobs.next_attempt_at`).
- **Migration execution:** `migrate` one-shot runs `alembic upgrade heads` after `postgres` healthy; no healthcheck; exit status gates platform-workspace ordering (`service_completed_successfully`). Platform `/health/ready` checks `SELECT 1` and `alembic_version` expected head(s); provider-runtime readiness does not check DB.
- **Domain ownership (tables):** identity/tenancy (`users`, `organizations`, `memberships`, `invitations`, `teams`, `team_memberships`, permission sets, `password_reset_tokens`, `privacy`/consent records, `dsr_*`, `legal_*`); API keys/gateway policy (`api_keys`, `api_key_policies`, `api_key_ip_rules`, `api_key_model_permissions`, `key_routing_configs`, `routing_decisions`, `provider_policies`); **canonical accounting** (`usage_ledger`, `budget_holds`, `budget_pools`, `budget_events`), `outbox_events`, `usage_daily_aggregates`; legacy projections/request logs (`api_request_logs`, `request_logs`, message usage columns); providers/models/catalog (`providers`, `models`, `provider_catalog`, `canonical_model`, `model_repository`, `model_repository_sources`, `model_repository_sync_runs`, `embedding_models`); conversations/content (`conversations`, `messages`, `message_versions`, `generation_runs`, `conversation_search_index`, `conversation_shares`, `attachments`); KB/memory (`knowledge_bases`, `kb_documents`, `kb_chunks`, `kb_ingest_jobs`, `memory_facts`, and embedding mapping/migration tables `kb_chunk_embeddings`, `kb_embedding_migrations`, `memory_fact_embeddings` in `models/embedding_mappings.py`); agents/tools/secrets (`agents`, `agent_versions`, `agent_runs`, `agent_steps`, bindings/grants/approvals, `tools`, `tool_credentials`, `tool_invocations`, `mcp_servers`, `secrets`, `secret_versions`, `secret_access_events`); guardrails/evals (`guardrail_policies`, `guardrail_rules`, `guardrail_assignments`, `guardrail_evaluator_configs`, `guardrail_triggers`, `eval_datasets`, `eval_items`, `eval_runs`); prompts/logs/traces (`prompts` templates/versions/associations, `prompt_logs`, prompt-logging settings/targets/overrides, `scores`, `traces`, `spans`, `benchmark_runs`, `export_events`); governance/compliance (`audit_logs`, `security_audit`, `abuse_reports`, `complaints`, `incidents`, `vulnerability_reports`, `subprocessors`, `purge_audit_log`, `notifications`, `retention_policies`). Exact list discoverable from `__tablename__` in `backend/src/tollms/models/*.py` (101 verified).
- **Ownership/direct access:**
  - `platform-workspace`: sole direct SQL owner, all 101-table surface, **canonical accounting** (`services/accounting/service.py` + `/internal/v1/accounting/*`), background write owner (schedulers + single durable worker), internal seam server, `usage_ledger`/`budget_holds` authority.
  - `migrate`: DDL only using Alembic; no runtime service.
  - `gateway` (Rust): **no SQL client/connection**; reads via platform `/internal/v1` HTTP seams + local key cache.
  - `provider-runtime`: **no SQLAlchemy engine/session/DB connection**; imports SQLAlchemy `Provider` ORM class only for transient adapter shim construction; credentials only through platform `/credential/redeem|resolve` HTTP.
- **Canonical accounting behavior** (`services/accounting/`): `reserve` is transactional and idempotent by `request_id` + deterministic fingerprint; locks/caps check key lifetime/daily/monthly/reset-window limits, org/model/user/key budget pools, against `usage_ledger` actuals + open holds (holes included), fail-closed on DB failure; inserts durable `budget_holds`. `finalize` is transactional/idempotent: locks hold, validates request_id/fingerprint/status, writes one `usage_ledger` row (unknown pricing → cost NULL), transitions hold terminal, stages same-transaction outbox events, writes legacy projections (`api_request_logs`/`request_logs`); success/failed/cancel/partial semantics; zero-usage refund is finalize-equivalent. `refund` releases a hold with a zero-usage ledger/projection outcome. `snapshot` returns ledger actuals + open holds. Reads/analytics/admin/org rollups/usage aggregates use `usage_ledger`. Valkey no longer holds money authority; legacy budget/hold endpoints are compatibility shims.
- **Background worker and schedulers (`platform-workspace`):**
  - **Single durable worker** (`services/jobs/worker.py`, poll 1 s): startup recovery then sequential row-claimed passes (`FOR UPDATE SKIP LOCKED`) — `agent-runs` (claim queued, execute real tool/retrieval/memory hooks, reclaim stale), `eval-runs` (claim/reclaim, execute all 9 targets), `kb-ingest` (claim, extract/chunk/embed/index, startup recovery), `kb-embedding-migrations` (backfill chunks into target model collection), `memory-embeddings` (embed fact mappings, Qdrant upsert, bounded retries/cleanup). No per-pass Valkey lock required (row claims); single active replica policy.
  - **APScheduler operations** (`services/jobs/scheduler.py`): 9 clock-maintenance jobs with **per-job locks** `tollma:lock:scheduler:<job-id>`: `budget-holds` 5m (expire stale holds), `approval-expiry` 5m (expire pending approvals), `provider-health` 24h (validate active providers via runtime probe), `usage-rollup` 1h (rebuild UTC daily aggregates from `usage_ledger`), `ops-cleanup` 1d, `account-deletion` 1d (reminders/purge/legal-hold gate), `promptlog-cleanup` 1d, `memory-sweep` 1d, `retention-purge` 1d (terminal holds/events, durable `outbox_events` older than 180 days, terminal KB jobs). The eval-worker job was removed (worker pass owns evals).
  - **Model repository scheduler** (`services/model_repository/scheduler.py`): startup + every 6h under `tollma:lock:model_repo_sync`, manual trigger `POST /api/v1/model-repository/sync` (concurrent → 422); models.dev fetch/merge preserves last-known-good.
  - **KB purge/retention**: tombstone-first sweep with Qdrant read-back confirmation.
  - **Prompt logging**: capture is synchronous fail-open append inside the request/ledger path (`services/prompt_logging/capture.py`); the in-memory queue/thread was removed. Policy resolution precedence unchanged; bodies encrypted before persistence.

### 10.2 Valkey

- **Engine:** `valkey/valkey:8` digest pinned, `--appendonly yes`, container `:6379`, host `127.0.0.1:${VALKEY_PORT}` (requires env), volume `valkey_data:/data`, health `valkey-cli ping`. No separate Redis service; Python/Rust use RESP-compatible clients.
- **Authority boundary:** Valkey is operational/cache/session/coordination only. It holds **no money authority** (no authoritative spend/reservation ledger), no `tollma:events` stream/outbox relay, and provider-runtime uses it only for `/probe` cache. PostgreSQL `usage_ledger` + `budget_holds` are financial authority.
- **Key patterns and ownership/writers-readers/TTL:**

| Key pattern | Writer(s) | Reader(s) | TTL / persistence | Purpose / failure polarity |
|---|---|---|---|---|
| `tollma:session:{sid}`, `tollma:sessions:{user_id}` | platform auth/session code | platform session validation | session TTL (config); sessions/auth fail closed on outage | HTTP session store; `tollma_session=1` readable marker cookie; revocation sets |
| `tollma:verify_email:{hash}`, `tollma:oauth_state:{state}` | platform auth | platform auth | verify TTL / OAuth state 10 min single-use | Email verification + Google OAuth PKCE state |
| `tollma:ratelimit:{scope}:{id}`, `tollma:login_attempts:{sha256(email|ip)}` | platform auth/rate limiter + `core/rate_limit` | platform | fixed windows | Auth abuse protection fail-closed; per-principal mutating/high-risk limits 20/60s fail-closed 503 on Valkey outage |
| `tollma:provider:*`, `tollma:provider_models:*`, `tollma:provider_validation:*`, `tollma:provider_revalidation:*`, `tollma:model:*`, `tollma:repository:*`, `tollma:conversation:*`, `tollma:analytics:*`, `tollma:search:*`, `tollma:share:*`, `tollma:export:*`, `tollma:generation:*` | platform cache manager | platform | TTL registry `services/cache/constants.py` | Performance caches rebuildable from PostgreSQL; cache outage fails open/degraded; auth/session fail closed |
| `tollma:keytomb:{key_hash}` | platform key deletion/rotation | platform key auth + internal key-context + **Rust gateway cached-hit check** | tombstone TTL = context TTL 30s + 60s = 90 s | Revoked key hash marker checked before cache; Rust cached-hit check fails closed if Valkey unavailable (revocation immediate) |
| `tollma:apikey:{key_hash}` | platform key/policy/IP/model/owner invalidation | platform key-context + **Rust gateway cached-hit check** | short invalidation/version marker (DEL/version change) | Platform context invalidation/version checked per Rust cached hit; mismatch forces refresh; check fails closed if Valkey unavailable |
| `tollma:credref:{ref}` | platform credential mint (Rust seam or Python local seam) | provider-runtime redeem (or platform consume) | 60 s single-use (`CREDENTIAL_REF_TTL_SECONDS`); **fail closed** | Opaque `vault:s3-cred:*` ref → provider_id/request binding; not S3 storage |
| `tollma:apilim:{key_id}:...` (`rpm/rph/rpd/tpm/tpd`, `model:{provider}:{model}:...`, `overbudget`) | Rust gateway (`limits.rs`) and Python gateway operational limits | Rust/Python gateway pipelines | window TTLs; operational only | Rate windows/operational flags; unreadable rate windows/counters fail open per operating policy; money caps/pools are enforced in PostgreSQL accounting reserve |
| `tollma:idem:{key_id}:{idempotency_key}` | Rust gateway (public chat) and Python public gateway media idempotency | Rust/Python gateway clients | in-progress 600 s, completed 24 h; fail-open on outage | Idempotent claim/stored outcome; in-app chat uses DB `client_key` adoption instead of runtime idempotency |
| `tollma:lock:*` (`scheduler:<job-id>` per operations job, `model_repo_sync` 600s, `provider_refresh` 120s) | platform schedulers/model sync | platform schedulers | TTLs as configured; crash-recovery dedup, not leader election | Prevent duplicate clock jobs/model sync; durable worker uses row claims (`FOR UPDATE SKIP LOCKED`) instead of per-pass locks |
| `tollma:metrics:*` | platform observability best-effort | admin/health | counters 90d TTL | Metrics only; fail-open |
| `guardrail:notify:{policy}:{bucket}`, `guardrail:email:{policy}`, `guardrail:failing:{policy}` | shared guardrail notify code | shared guardrail notify | repeat window 3600s; email cap min(300s, repeat); failing 24h | Dedupe guardrail trigger/recovery notifications + email rate limit |
| `tollma:gateway:keyctx:{sha256}` | Rust gateway **in-process MemoryCache only** (not Valkey) | Rust gateway | 30 s TTL, cap 10,000 | Local key-context cache; every cached-hit decision checks Valkey tombstone + platform invalidation (`tollma:keytomb:*`/`tollma:apikey:*`) first and fails closed 503 if unavailable; revocation/invalidation immediate, non-revoked valid hits served locally |
| `tollma:s2:probe:{sha256}` | provider-runtime `/probe` cache | provider-runtime `/probe` | 300 s (success/failure both cached; secrets never cached) | Probe result cache |

- **Failure polarity summary:** sessions/auth fail closed; credential refs fail closed; per-principal high-risk/mutation/upload limits fail closed 503 on Valkey outage; gateway readiness requires Valkey when cache enabled; Python `/health/ready` does not check Valkey (`/health/cache` reports degraded 200); provider-runtime `/health/ready` always 200 reachable/bypass; accounting/money enforcement fails closed on PostgreSQL/accounting outage.

### 10.3 Qdrant

- **Image:** `qdrant/qdrant:v1.12.4` digest pinned; container `:6333`, no host port; `app-data`; volume `qdrant_data:/qdrant/storage`; healthcheck raw HTTP `/readyz`.
- **Access mechanism:** only `platform-workspace`, via `httpx` HTTP REST `http://qdrant:6333` (`QDRANT_URL` override). No `qdrant-client`, no gRPC `:6334` application use.
- **Collections/naming:** `collection_name_for(model_key, kind) = <kind>__<model_key>` with prefixes `kb_chunks` and `memory_facts` (`services/embedding_mappings/mapping.py`). Live KB collections `kb_chunks__<model_key>` (ingest dual-writes per-model embeddings; migration worker backfills); live memory collections `memory_facts__<model_key>` (memory embedding worker indexes active facts; vector recall with lexical fallback for unindexed facts; expiry/deletion drops points).
- **Payload schema (ADR-17; no text/secrets):** KB payload `{org_id, user_id, kb_id, doc_id, chunk_id, embedding_model_id}`; memory payload uses ids + tenant/model fields only (no plaintext fact content/secrets). Upsert validates payload keys.
- **Search filter:** mandatory tenant predicates + PG-authorized `chunk_id` allow-list + `embedding_model_id` pin; cross-space dimension/pin mismatch fails closed (422), never coerces. Platform retrieves PG-authorized chunk IDs first; stale/missing PG rows drop/fail closed at read time.
- **API calls performed:** `PUT /collections/<name>` ensure collection; `PUT /collections/<collection>/points` upsert; `POST /collections/<collection>/points/search`; `POST /collections/<collection>/points/delete`; `GET /collections/<collection>/points/{id}` readback for purge sweeper; `DELETE /collections/<name>` drop retired collection; `GET /collections` list in purge. `qdrant_status()` helper has no production caller found; not counted as active operation.
- **Only platform access:** no Qdrant client in gateway, provider-runtime, embd, tei, ocr, or laya; platform worker/API callers only. Qdrant failures fail closed per request and are not boot-gating (`service_started`, platform `/health/ready` does not check Qdrant).
- **Analytics source filtering:** public-gateway analytics/key analytics select the exact canonical `usage_ledger.source` set `("public", "public_media", "public_chat")`.
- **KB/RAG wiring:** `services/kb/rag.py` is wired into agent runs (`retrieve_and_assemble_for_agent` via worker/executor retrieval plan). KB embedding migration API + background worker backfill per-model collections; `embedding_provider`/`ocr_provider` are internal-only validated values; external BYOK embeddings execute via canonical runtime `embeddings` endpoint (`services/embeddings/executor.py`). Memory embedding worker + recall hook are wired into agent runs.

### 10.4 Local filesystem, volumes, and absence of object storage

- **Attachments/KB blobs:** local filesystem only (`services/gateway/attachments.py::storage_root`, `services/kb/storage.py`), default `STORAGE_DIR=storage/uploads` (alias `LOCAL_STORAGE_PATH`), relative to container `WORKDIR /app`; Compose bind `./backend:/app` means host `backend/storage` persists across restarts in dev for platform-workspace. **Not a named volume**; a production backend image without a mounted storage path would be ephemeral.
- **No S3/object storage:** no S3/MinIO/GCS/object-store client configured; `vault:s3-cred:` is only an opaque credential-ref prefix. No Sentry or OTel collector/export backend in repo; logs are JSON-file with 10 MB × 3 rotation.
- **Model cache volumes:** `embd_model_cache` (embd RW `/models`, tei RO `/data`), `ocr-model-cache` (ocr `/models`), `laya_model_cache` (laya `/app/.cache`); DB/cache/vector volumes `postgres_data`, `valkey_data`, `qdrant_data`; frontend `frontend_node_modules`, `frontend_next`.
- **No broker/job framework:** no Celery/ARQ/RQ/Kafka/RabbitMQ/NATS; background work is in-process threads + APScheduler + one row-claimed worker, with durable PostgreSQL `outbox_events` table (no relay/stream consumer).

---

## 11. External Integration Inventory

| Integration | Exact endpoint(s) / protocol | Caller(s) | Auth / mechanism | Purpose / gating | Verification status | Source references |
|---|---|---|---|---|---|---|
| **OpenAI / CUSTOM LLM & media providers** | Base `https://api.openai.com/v1` (OpenAI); `CUSTOM` uses credential `base_url` override; endpoints `/models`, `/chat/completions`, `/responses`, `/embeddings`, `/images/generations`, `/images/edits`, `/audio/transcriptions`, `/audio/speech`, `/videos` (create + poll `/videos/{id}` + `/videos/{id}/content`); OpenAI adapter may `GET` a provider-returned image `url` via SSRF validation + manual redirect containment (max 3 hops, each revalidated, no auth leak across hosts) | `provider-runtime` (canonical invoke + probe for gateway and platform callers) | API key `Authorization: Bearer`; CUSTOM base_url from credentials; HTTPS JSON/multipart/SSE | Chat/responses/messages/converse/embeddings/images/edits/audio/video; sampling/tools/tool_choice forwarded; typed errors incl 402→`PROVIDER_ERROR` non-retryable fixed message; image URL redirect validation; NAT64/IPv4-mapped IPv6 unwrapped and validated by embedded IPv4 | Source-verified; live external not exercised (U07) | `services/adapters/openai.py`; `factory.py`; `dispatch.py`; `execution.py`; `core/egress.py` |
| **Anthropic** | `POST https://api.anthropic.com/v1/messages`, `GET https://api.anthropic.com/v1/models` | `provider-runtime` | API key headers; HTTPS JSON/SSE | Anthropic Messages chat/discovery; no media | Source-verified; live not exercised | `services/adapters/anthropic.py` |
| **Google Gemini** | `GET https://generativelanguage.googleapis.com/v1beta/models?key=...` (validate/discover); chat stream `POST https://generativelanguage.googleapis.com/v1beta/models/{model_id}:streamGenerateContent?alt=sse&key=...`; non-stream same model endpoint with `generateContent` | `provider-runtime` | API key query param; HTTPS JSON/SSE | Chat stream/unary (tools forwarded via canonical tuning where supported), validation/discovery | Source-verified; live not exercised | `services/adapters/gemini.py` |
| **Vertex AI** | `GET https://{location}-aiplatform.googleapis.com/v1/projects/{project}/locations/{location}/publishers/google/models`; chat stream `POST https://{location}-aiplatform.googleapis.com/v1/projects/{project}/locations/{location}/publishers/google/models/{model_id}:streamGenerateContent?alt=sse` | `provider-runtime` | Service-account `credentials_json` → google-auth access token scope `https://www.googleapis.com/auth/cloud-platform`; HTTPS JSON/SSE | Chat stream/unary, validation/discovery | Source-verified; live not exercised | `services/adapters/gemini.py` (`VertexAdapter`) |
| **AWS Bedrock** | boto3 clients `bedrock` (mgmt) and `bedrock-runtime` at region service endpoints; `list_foundation_models`, `list_inference_profiles`; `converse`/`converse_stream` | `provider-runtime` | AWS access key/secret key/region credentials; SigV4 via boto3 | Converse chat + discovery/validation | Source-verified; live not exercised | `services/adapters/bedrock.py`; region default `us-east-1` in code |
| **OpenAI Moderation** | `GET https://api.openai.com/v1/models` (validate); `POST https://api.openai.com/v1/moderations` model `omni-moderation-latest`; input clipped 32768 chars | `platform-workspace` guardrail evaluation | `Authorization: Bearer <evaluator api_key>` stored encrypted per evaluator config; HTTPS JSON | Guardrail evaluator `openai_moderation`; config/policy-gated; failure_action applies | Source-verified; live not exercised (U17) | `services/guardrails/openai_moderation.py`; `evaluation.py` |
| **JEV evaluator** | `POST {base_url}/evaluate`; validate `GET {base_url}/health` (404 → `/models`); Bearer api_key | `platform-workspace` guardrail evaluation | Numeric/DNS SSRF validation blocking localhost/private/reserved and unwrapping NAT64 (`64:ff9b::/96`)/IPv4-mapped IPv6 to validate embedded IPv4 before attaching bearer; HTTPS/HTTP JSON | Guardrail evaluator `jev`; policy/config-gated | Source-verified; live not exercised (U16) | `services/guardrails/jev.py`; `evaluation.py`; `core/egress.py` |
| **Google OAuth** | Browser redirect `https://accounts.google.com/o/oauth2/v2/auth` (authorization code + PKCE S256, openid email profile, state/nonce); server `POST https://oauth2.googleapis.com/token`, `GET https://www.googleapis.com/oauth2/v3/userinfo` | Browser + platform-workspace auth | OAuth client id/secret; state stored in Valkey 10 min single-use with UA/IP/PKCE; access token Bearer for userinfo | Login/signup account linking; optional/config-gated; 503-style config error when unset | Source-verified; live not exercised (U10) | `api/auth/service.py`; `frontend/src/services/api.ts::googleLoginUrl` |
| **SMTP email** | `smtplib.SMTP(host, port, timeout=10)`; optional STARTTLS (`smtp_use_tls`, default true) and login if username; default port 587; sender `smtp_from` default `ToLLma <no-reply@tollma.ai>` | `platform-workspace` (auth/org/account/guardrail emails) | SMTP username/password env if set; local environment sandboxes recipient to parsed `smtp_from`; absent `smtp_host` logs + in-memory outbox | Verification, password reset, email-change notice, account deletion request/reminders, org invitations/requests, guardrail trigger/recovery; config-gated; synchronous send inside handlers/jobs is latency risk | Source-verified; live not exercised (U11) | `services/email/service.py`; `services/guardrails/notify.py`; `core/config.py` |
| **models.dev** | Catalog sync `https://models.dev/api.json?type=all`, `https://models.dev/models.json?type=all`, `https://models.dev/catalog.json?type=all` (60 s timeout, 2 attempts; catalog.json consistency only); browser logo fallback `https://models.dev/logos/<slug>.svg` | platform-workspace (startup + every 6h + manual sync); browser provider logo fallback | None; HTTPS JSON/GET; failure preserves last-known-good catalog/sync errors recorded | Model/provider/repository catalog sync; optional browser logo asset fallback | Source-verified; live not exercised (U12) | `services/model_repository/sources.py`; `sync.py`; `scheduler.py`; `api/repository/router.py`; `frontend/src/components/ui/ProviderLogo.tsx` |
| **Hugging Face Hub / model artifacts (embd, laya)** | embd: `huggingface_hub.snapshot_download(repo_id=model_id, revision=revision, ...)` for default `BAAI/bge-small-en-v1.5@5c38ec7c405ec4b44b94cc5a9bb96e735b38267a` (and allowed catalog models); optional `HF_TOKEN`. laya: HF hub cache `/app/.cache`, package-managed checkpoint `typed-decisions` (laya 0.4.22); exact remote URL not explicit in repo. | embd (first run / admin download/switch); laya (first startup) | Optional HF_TOKEN for embd gated models; model cache volumes; HTTPS SDK | Cold-cache artifact download; cache marker prevents re-download; disk preflight; conditional/offline reuse | Source-verified; exact URLs SDK/package-managed, live not exercised (U13) | `embd/src/embd/engine/downloader.py`; `adapters.py`; `catalog.py`; `laya/Dockerfile`; `laya/README.md`; `laya/config.py` |
| **PaddleOCR / PaddleX model artifacts (ocr)** | PaddleOCR PP-OCRv5 mobile det+rec; models downloaded lazily from cache `/models` on first warmup; exact remote download URL not present in repo (SDK-managed) | ocr service warmup / `scripts/prepull_models.py` | PaddleOCR SDK; no app credentials in repo | Local OCR model cache; conditional cold cache; capability gate `OCR_CAPABILITY_CONFIRMED` | Source-verified code; exact URLs unverified (U14) | `ocr/src/ocr/engine/adapters.py`; `ocr/scripts/prepull_models.py`; `ocr/Dockerfile` |
| **Optional Qwen-VL-OCR** | Operator-configured `{OCR_BASE_URL}/chat/completions` (OpenAI-compatible vision chat) + `{OCR_BASE_URL}/models` health fallback | ocr service only | `OCR_API_KEY` Bearer if set; `OCR_MODEL`; explicit `OCR_ADAPTER_KIND=qwen-vl-ocr`; capability confirmed flag | Optional remote OCR adapter; not Compose default; live unverified (U15) | Source-verified; live not exercised | `ocr/src/ocr/engine/adapters.py::QwenVLOCRExtractor`; `ocr/src/ocr/engine/defaults.py`; `ocr/src/ocr/api/service.py` |
| **MCP servers** | Operator-configured MCP server `base_url`; JSON-RPC 2.0 POST with `Accept: application/json, text/event-stream`, `Content-Type: application/json`; optional `Authorization: Bearer <secret>`; SSRF allowlist + pinned DNS, no redirects; transports `sse`/`streamable-http` | platform-workspace tools/MCP service and agent tool builder: `POST /api/v1/mcp-servers/{server_id}/discover`, tool invocation via `registry.invoke`; agent runs can invoke bound MCP tools | optional server secret resolved from encrypted secret store; tool approvals/guardrails/audit | Agent tool abstraction; **LIVE_BLOCKED=True** no live MCP server verified; loopback/private targets SSRF-blocked, external live verification requires public HTTPS server + creds | Source-verified; live blocked/unverified (U08) | `services/tools/mcp.py`; `api/tools/router.py`; `services/tools/registry.py` |
| **External HTTP tools** | Operator-configured HTTP endpoint URL (`tools.endpoint`) or test-invoke endpoint; `POST` JSON payload/headers/timeout; manual redirect containment max 3 hops with re-validation; SSRF allowlist + pinned DNS; JSON/text response | platform-workspace `POST /api/v1/tools/{tool_id}/test-invoke` (approval-required tools 422) and agent runs via `build_executor_tool_call` → `registry.invoke` | Tool credentials resolved in memory; approval/audit/guardrail hooks | External HTTP tool invocation; operator/config-gated; live unverified | Source-verified; live unverified (U09) | `services/tools/registry.py`; `services/tools/security.py`; `api/tools/router.py` |
| **Landing static site (outside compose)** | Static Next.js export `landing/out` to GitHub Pages; runtime CSS `@import url("https://fonts.googleapis.com/css2?family=Jersey+10&display=swap")`; `next/font/google` build-time (`Inter`, `Newsreader`); vendored models.dev logos in `landing/src/data/models-dev.json`; outbound links `models.dev`, GitHub `TitanNatesan/tollma` | Browser visiting GitHub Pages (not Compose) | None; no backend/API/auth | Static marketing site; not deployed by Compose; no backend calls | Source-verified static; outside Compose | `landing/next.config.mjs`; `landing/README.md`; `landing/src/app/globals.css`; `landing/src/app/layout.tsx`; `landing/src/lib/site.ts`; `.github/workflows/deploy-pages.yml` |

**Explicitly absent integrations:** no S3/object storage, no SMS/payment provider, no Sentry, no analytics/telemetry collector, no OTel collector/Prometheus/Grafana, no webhook integration for guardrails (in-app notifications + email only), no Kafka/NATS/Celery/ARQ/RQ.

---

## 12. Optional / Profile-Gated Components

**Compose profiles:** none. No service defines `profiles:`; `docker compose up -d` starts all 12 service definitions (11 long-running + one-shot `migrate`). There is no reverse proxy/TLS profile, no observability profile, no shadow/retired monolith/legacy edge service, and no object-store service.

**Config-gated paths (real code paths; off/optional depending on environment/config/policy/request):**

1. **Provider execution base URL** (`PROVIDER_RUNTIME_BASE_URL`): Compose pins `http://provider-runtime:8000` for `platform-workspace` and `gateway`. Python callers use HTTP to runtime when set (production Compose); the embedded canonical execution core runs only when the URL is unset **and** explicit `PROVIDER_RUNTIME_ALLOW_EMBEDDED=true` is set (tests/offline only). Missing both fails closed at `platform-workspace` boot (`ensure_provider_runtime_configured`) and in the canonical client. Minting a broker credential ref is required for HTTP provider I/O; fail-closed if armed without a ref.
2. **Provider validation/discovery/health** uses runtime `/internal/v1/probe` in Compose; inline credentials are used in memory and dropped; results cached 300 s in Valkey with no secrets.
3. **`PLATFORM_BASE_URL`/`WORKSPACE_BASE_URL`** on Python deployables are explicitly empty in `platform-workspace` Compose env to keep same-process engine shortcuts for the single worker; `provider-runtime` defaults platform base to `http://platform-workspace:8000`; `gateway` pins both to platform.
4. **`SPEND_SNAPSHOT_URL`** (Rust gateway): legacy config setting retained and validated; compose still sets `http://platform-workspace:8000/internal/v1/spend-snapshot`, but spend reads now use canonical `/internal/v1/accounting/snapshot`. The legacy `/internal/v1/spend-snapshot` endpoint is an uncalled compatibility shim (U01).
5. **`CACHE_ENABLED`** (Rust gateway, default true): when disabled, operational rate/idempotency bypass semantics apply and readiness treats cache as satisfied; accounting reserve/finalize remains fail-closed.
6. **`EMBD_TEXT_BACKEND`** (`auto` default / `tei` / `st`): `auto` routes BERT-compatible text models to TEI when healthy (TEI URL default `http://tei:80`) and falls back to ST; `tei` refuses non-TEI-compatible models/identity mismatch; `st` forces local sentence-transformers. TEI reads the same `embd_model_cache` snapshot `:ro`; model/revision must match.
7. **OCR capability/adapter gating:** `OCR_CAPABILITY_CONFIRMED=true` is required for `/ready` 200; default `.env.example` ships false (dependents order on `service_started`, KB ingest jobs needing OCR fail individually); `OCR_ADAPTER_KIND=qwen-vl-ocr` selects optional external adapter; `OCR_MODEL_CACHE=/models`.
8. **Guardrail evaluator selection/notifications:** policy configs select deterministic/laya/openai_moderation/jev/llm evaluators; `failure_action` controls failures; LLM judge output is parsed strictly — missing/non-JSON/malformed/invalid verdict/confidence raises `GuardrailEvaluationError` so policy `failure_action` (allow fallback vs fail-closed block) and `failure_kind` decide instead of fabricating allow; timeout precedence per-evaluator > policy > Laya `LAYA_TIMEOUT_MS`/default; `skip_guardrails` recursion guard for LLM judge; notification dedupe/email rate limits; platform guardrails can send in-app Notification rows + SMTP emails; no webhook. Agent bindings apply.
9. **Google OAuth / SMTP:** optional credentials (`GOOGLE_*`, `SMTP_*`); auth routes return 503/config error when Google config unset; absent SMTP logs + in-memory outbox, local env sandbox recipient.
10. **MCP / external HTTP tools:** operator/CRUD configured; MCP `LIVE_BLOCKED=True` and SSRF rejects loopback/private; agent runs can invoke bound tools through the real tool builder (approval-gated tools park; direct test-invoke of approval-required tool is 422).
11. **Host dev server vs Compose frontend:** `frontend` Compose service runs Next.js dev target; host `next dev :3000` is an alternative day-to-day UI path, not another Compose service. `frontend/Dockerfile` prod standalone target exists but Compose pins `target: dev`; backend `prod` target exists but Compose pins backend dev target.
12. **Landing outside Compose:** `landing/` has no Dockerfile and no API/backend calls; deployed separately to GitHub Pages.
13. **Rust/Core boot gates:** `SERVICE_JWT_SECRET` must be non-blank in Rust binary every mode; `ENVIRONMENT=prod*` refuses placeholder secrets/internal token; Python `ensure_internal_service_token` / prod secret checks; `ensure_provider_runtime_configured` refuses platform boot when `PROVIDER_RUNTIME_BASE_URL` is unset without `PROVIDER_RUNTIME_ALLOW_EMBEDDED=true`; internal allowlists are compile-time constants (env allowlist vars never widen/replace); `INTERNAL_SERVICE_TOKEN` unset → internal seam HTTP calls fail closed 503; invalid service JWT 401; no mTLS.
14. **Production hardening not present:** no reverse proxy/TLS/mTLS, no production overlay/Compose profiles, no backups, no external KMS/secret manager, no OTel/Prometheus/Grafana, no S3/object storage, no Celery/etc. Docker prod targets (backend/frontend) are inert until explicitly built/selected.
15. **Other optional config:** `LAYA_URL`/`LAYA_TIMEOUT_MS`; `EMBD_MODEL_ID`/`EMBD_MODEL_REVISION`/`HF_TOKEN`/allowed models; `OCR_*`; `TRUSTED_PROXIES`; `BACKEND_CORS_ORIGINS`; `EMBEDDING_BASE_URL`; `MAX_UPLOAD_MB`; `STORAGE_DIR`/`LOCAL_STORAGE_PATH`; models.dev sync schedule/failures preserve last-known-good; `EMAIL`/SMTP env names only (no values documented here).

---

## 13. Planned vs Implemented

### 13.1 Implemented and wired live

- Rust `gateway` is the authoritative public LLM chat edge: key-context, model-entry/list, credential-mint, guardrail eval, canonical accounting reserve/finalize/refund/snapshot, prompt-log append, provider-runtime invoke (JSON + SSE), operational Valkey limits/idempotency, health probes, sanitized errors/health/request-id. Media routes are 422 stubs by design; there is no Python public LLM chat gateway.
- `provider-runtime` canonical invoke for all 10 endpoints (JSON/SSE) with credential redeem/resolve HTTP, typed `ProviderHTTPError` mapping, sampling/tools/tool_choice forwarding, top-level usage fields, typed media/media_usage/embeddings fields; runtime owns bounded provider retry/circuit breaker; `/probe` requires authenticated gateway/platform identity and propagates request id; provider validation/discovery/health go through runtime probe.
- `platform-workspace` platform/workspace APIs, all 43 feature packages, `/internal/v1/*` seams, **authoritative public media API edge** (`api/public_gateway`: `/v1/images/generations`, `/v1/images/edits`, `/v1/videos/generations` with its own API-key auth/policy/guardrail/idempotency/accounting pipeline sharing provider-runtime execution + canonical accounting), canonical PostgreSQL accounting (`usage_ledger` + durable `budget_holds`), session/app chat + in-app streaming/reattach/cancel/status, attachments/pickers, single durable worker (agent-runs, eval-runs, kb-ingest, kb-embedding-migrations, memory-embeddings), 9 per-job-locked APScheduler maintenance jobs, model repository sync, KB dual-write/indexing + migration backfill + RAG wired into agents, memory Qdrant vectors/recall/lexical fallback/reembed+rollback routes, evals real executor for all 9 targets, agent async 202 queue/reclaim/real tool+KB+memory+guardrail bindings/approvals expiry-resume, synchronous fail-open prompt-log capture, durable outbox table (no relay/stream).
- Local FS attachment/KB storage, embd/TEI routing, local PaddleOCR, Laya `/ready` 503 real readiness, models.dev sync, provider adapters (OpenAI/CUSTOM, Anthropic, Gemini, Vertex, Bedrock), guardrail evaluators (deterministic, Laya, OpenAI Moderation, JEV, LLM), Google OAuth/SMTP (config-gated), tools/MCP service endpoints (operator-gated; MCP live blocked), org-root gates + org audit events, exact internal service identity allowlists + JWT/header/body/request-id binding, per-principal 20/60s fail-closed rate limits, JEV numeric/DNS SSRF + provider image URL redirect validation, credential masking/URL secret redaction, memory sensitive gates/direct+team grants/viewer read-only/agent_id validation.

### 13.2 Unwired / incomplete / removed (confirmed)

| Area | Finding | Evidence |
|---|---|---|
| Removed Python legacy service | `gateway-python-legacy`/`gateway_app`, host `8103`, aliases, `GATEWAY_FALLBACK_PORT`, `NEXT_PUBLIC_GATEWAY_URL` deleted; current topology is the intentional dual public edge: Rust `gateway` (authoritative public LLM chat ingress) + `platform-workspace` (authoritative public media API edge + in-app/attachments/streaming). There is no Python public LLM chat gateway. | `docker-compose.yml`; `.env.example`; `backend/apps/`; `api/public_gateway/router.py`; `rust/gateway/src/routes.rs`; `frontend/src/services/api.ts` + test |
| Removed uncalled seams | `/provider-entry`, `GET /pricing-snapshot`, `POST /summarize`, `GET key-context`, `GET model-entry`, `messages` ledger target removed | internal router inspection; tests (`test_phase1_architecture.py`, contract tests) |
| Removed background machinery | outbox relay/`tollma:events` stream, prompt-log queue/thread, eval-worker scheduler job deleted; durable `outbox_events` audit/idempotency table remains with daily 180-day `retention-purge` cleanup (no consumer; `append_best_effort` rejects money events), synchronous prompt-log capture remains | `backend/tests/*` assertions (`services.outbox.relay`, `services.prompt_logging.queue` absent); `services/outbox/append.py`; `services/jobs/worker.py`; `scheduler.py` |
| Legacy compatibility shims | `spend-snapshot`, `budget-reserve`, `budget-settle`, `budget-refund`, `pool-check`, `ledger-append` remain implemented but have no verified production caller (U01-U06) | `api/budgets/internal.py`; `api/request_logs/internal.py` |
| MCP/external tool live verification | MCP `LIVE_BLOCKED=True`; SSRF blocks loopback/private; external live requires public HTTPS server + creds. External HTTP tools live unverified. | U08/U09; `services/tools/mcp.py`; `security.py` |
| Production-only external flows | Real provider traffic, Google OAuth, SMTP, models.dev live network, paid provider media may be externally blocked/unverified in local reports | U07, U10-U17 |
| Residual security limitations | No mTLS (shared `INTERNAL_SERVICE_TOKEN` trust boundary; service JWTs bind identity); DNS rebinding TOCTOU outside tools/MCP; no OTel/backups/TLS/S3/production overlay; JEV SSRF and provider image URL redirect validation are implemented but general provider dial DNS pinning remains an accepted residual | `docs/security/security-limitations.md`; `core/egress.py`; `services/adapters/openai.py`; `services/guardrails/jev.py` |
| Scaling/locality limits | Single-active-replica/worker policy; in-process generation/streaming registry and prompt-log synchronous path locality; FastAPI process memory holds active streams | `services/jobs/worker.py`; `services/generation/`; lifecycle notes |
| Migration operational notes | `acct_p3_canonical_ledger` backfills legacy ledgers in keyset batches non-destructively, guarded downgrade; final migration review verdict **APPROVE_WITH_NOTES** with remaining notes: `budget_holds` ACCESS EXCLUSIVE held during its DDL/update/indexes in the single transaction (maintenance window), `request_logs` backfill keyset scan lacks a supporting index (scalability on large tables), narrow downgrade-guard edge where a `projection='none'` canonical row shares a request_id with a projected legacy row, and `request_logs.message_id` lookup has no supporting index (downgrade-guard scalability note); current head remains `p4a_async_runtime` | `backend/alembic/versions/acct_p3_canonical_ledger.py`; `backend/alembic/versions/p4a_async_runtime.py`; `docs/operations/database-migrations.md` |
| Product deferred items | billing/subscriptions/invoicing, per-message share links, background export queue, MaxMind GeoIP enrichment (hook exists), multi-replica scheduler leader election, GPU inference config, schema-per-service split (plan-only), Rust media implementation | roadmap/design docs |

### 13.3 Planned/not implemented (do not document as complete)

- Production cutover authorization, production images/TLS/reverse-proxy/external secret store/backups/OTel/alerting (see [`../operations/deployment-readiness.md`](../operations/deployment-readiness.md)).
- mTLS or per-service certificates on internal seams (shared token trust boundary remains; exact allowlists + service JWT are implemented mitigations).
- General provider-dial DNS pinning beyond validation/SSRF checks (tools/MCP pin per request; provider image URL fetching validates + revalidates redirect hops).
- Rust media endpoints (remain 422 by design) and agent invoke on Rust (platform-origin only).
- **Dual-edge policy/contract consolidation:** public LLM chat (Rust `gateway`) and public media API (`platform-workspace` `api/public_gateway`) are separate admission/policy/guardrail/idempotency pipelines sharing only provider-runtime execution and canonical PostgreSQL accounting. A unified cross-edge policy engine or a single public edge for both capabilities is not implemented; **cross-edge parity contract-test ownership** (shared policy/guardrail/error/idempotency contract suite spanning Rust chat and Python media edges) is a roadmap follow-up. Per-surface tests and contract fixtures exist today, but they do not eliminate cross-language drift risk.
- External MCP live connectivity in local/CI due SSRF loopback/private blocking.

---

## 14. Limitations, Risks, and Operational Notes

### 14.1 Architectural limitations

1. **No mTLS:** internal auth relies on shared `INTERNAL_SERVICE_TOKEN` or HS256 service JWT (`SERVICE_JWT_SECRET`). Exact service-name allowlists and JWT `sub`/header/body binding reduce cross-service abuse but a shared-token holder can still present an allowlisted identity; service JWTs bind identity cryptographically.
2. **DNS rebinding TOCTOU (providers):** provider `base_url` validation rejects private/loopback/metadata at create/update/probe (including unwrapping NAT64 well-known prefix `64:ff9b::/96` and IPv4-mapped IPv6 to validate embedded IPv4: public allowed, private/loopback/link-local/CGNAT/metadata rejected) and image URL redirects are validated, but general provider adapter dials resolve via OS without per-request DNS pinning (tools/MCP pin DNS per request). Accepted residual; add provider-dial pinning if measured risk.
3. **Single-active replica/worker:** schedulers use per-job locks; durable worker claims rows with `FOR UPDATE SKIP LOCKED`; platform self-HTTP base URLs are explicitly empty to avoid single-worker deadlock. Deploy one active replica per owner; no leader election/multi-replica stream fan-out.
4. **In-process generation/streaming locality:** generation manager/buffers/subscribers are in-process in `platform-workspace`; reattach only works on the process that started the generation; startup sweep marks stale `QUEUED/RUNNING` rows `FAILED`.
5. **Synchronous prompt logging:** capture appends synchronously fail-open (encrypts before persist); no queue/worker thread. Capture failure never breaks the request but can drop logs; retention metadata persists after body expiry.
6. **Legacy compatibility seams:** `spend-snapshot`, `budget-*`, `pool-check`, `ledger-append` remain served (gateway-only identity) but have no production caller; keep them covered by contract tests or remove in a future cleanup.
7. **Migration operational notes (final review verdict APPROVE_WITH_NOTES):** `acct_p3_canonical_ledger` runs a batched backfill of `api_request_logs`/`request_logs` into `usage_ledger` and alters `budget_holds`; the migration runs in a single transaction. `budget_holds` acquires ACCESS EXCLUSIVE for its DDL/attribution UPDATE/index creation and holds it until commit — plan a maintenance window on large tables (usage_ledger indexes are built before budget_holds DDL to limit overlap, but locks still commit at end). The `request_logs` backfill keyset scan `(created_at, id)` has no supporting index, so large-table backfill scalability should be monitored/scheduled. Backfill is non-destructive and legacy tables remain compatibility projections; downgrade is destructive/lossy and guarded (refuses when unprojected/unarchived canonical ledger rows exist or new hold lifecycle columns contain data legacy columns cannot recover). Remaining narrow downgrade-guard edge: a canonical row with `projection='none'` that shares a `request_id` with a projected legacy row can be treated as projected; `request_logs.message_id` lookup used by the guard has no supporting index (scalability note). `p4a_async_runtime` is additive-only with straightforward downgrade and remains current head.
8. **Provider runtime credentials:** provider-runtime resolves material over internal HTTP with shared token/JWT; no DB driver; credentials held in memory only for adapter calls; redeem/resolve routes are allowlisted exact `provider-runtime`.
9. **No production overlay/backups/TLS/OTel/S3:** dev-grade compose only; all host ports loopback; logs JSON-file 10×3.
10. **External live verification:** provider media, OAuth, SMTP, models.dev, HF/Paddle downloads, JEV/moderation, MCP live require credentials/public network; MCP live blocked by SSRF for loopback/private.
11. **Dual public edge policy-drift risk:** the public LLM chat edge (Rust `gateway`, `:8101`) and the public media API edge (`platform-workspace`, `:8000`, `api/public_gateway`) are both authoritative public API-key surfaces with **separately implemented** API-key admission, IP/model policy, guardrail pre/post hooks, idempotency, operational-limit handling, prompt-log capture, error normalization, and accounting orchestration. They converge on canonical `provider-runtime` execution (including retries/breaker ownership) and canonical PostgreSQL `usage_ledger`/`budget_holds` accounting, which limits money divergence, but policy/guardrail/error/idempotency behavior can drift between languages and release cadence. Per-edge tests (`rust/gateway/tests/**`, backend `tests/public_gateway/**`, gateway seam/contract tests) cover each surface; there is no shared cross-edge policy module and **explicit cross-edge parity contract-test ownership is a follow-up** (§13.3). Keep this limitation in mind when adding API-key policy/guardrail/idempotency behavior: update both edges and their tests together.
12. **Proxy-trust divergence:** Python platform `gateway_client_ip` trusts loopback/private direct peers by default plus `TRUSTED_PROXIES`; Rust `gateway` honors forwarding headers (`X-Forwarded-For` leftmost, else `X-Real-IP`) only when the direct peer is explicitly listed in `TRUSTED_PROXIES` (unset = no peer trusted, including loopback/private Compose bridge peers). Deployments behind a reverse proxy must configure `TRUSTED_PROXIES` for the Rust edge explicitly; Python's private-default trust remains broader. Both paths ignore forwarding headers when peer is missing/unparseable and never trust XFF blindly.

### 14.2 Failure polarity summary

| Dependency | Failure impact | Recovery / behavior |
|---|---|---|
| PostgreSQL / accounting | Rust reserve/finalize/refund/snapshot fail closed 503 (no unlogged success); Python API/auth fail; readiness 503 | Restore/restart; migration mismatch requires migrate + app restart |
| Valkey | Sessions/auth fail closed; high-risk/mutation/upload per-principal limits fail closed 503; operational rate windows/idempotency fail open; gateway readiness 503 when cache enabled; provider-runtime ready 200 bypass | Restart valkey (AOF); re-login; counters self-heal |
| Qdrant | KB/memory vector operations fail closed; lexical fallback only when no indexed mappings for authorized memory facts | Restore/restart; PG remains authoritative |
| embd/TEI | Embedding requests fail closed 503; KB ingest/memory jobs fail/retry individually; TEI outage under `auto` falls back to ST sticky until restart | Readiness recovers; retry jobs |
| OCR | OCR-routed KB documents fail individually; native-text formats ingest without OCR | Set `OCR_CAPABILITY_CONFIRMED=true` after verification; retry |
| Laya/JEV/OpenAI moderation/LLM judge | Guardrail evaluator/LLM-judge failure (incl. unparseable/invalid judge output raising `GuardrailEvaluationError`) follows policy `failure_action` with `failure_kind` recorded; bridge timeout fail-closed only for blocking pre policy with block | Policy configuration/retry |
| provider-runtime/provider API | Gateway/provider calls 503/classified provider error; circuit breaker opens; no success without accounting finalize | Half-open probe after cooldown; provider health job |
| Worker crash | Row claims recover at startup (`recover_on_startup`): stale agent runs requeued/failed, stalled eval runs reclaimed/exhausted, KB jobs recovered; memory embeddings retry bounded | Automatic on restart/next pass |
| Generation cancel/restart | Cancel sets flag + partial usage estimated; stale rows swept to FAILED by platform startup/shutdown | New request |
| Models.dev sync failure | Last-known-good preserved; failure recorded | Next 6h/manual sync |
| Outbox relay | Removed; `outbox_events` durable audit/idempotency rows staged same transaction; daily `retention-purge` hard-purges rows >180 days; no stream consumer | No relay failure mode; retention purge fail-open/idempotent |
| Public edge isolation | Rust `gateway` outage affects public LLM chat edge only; platform `:8000` public media edge remains served (and vice versa), but both depend on platform seams/canonical accounting and provider-runtime for successful provider I/O | Restart the failed edge; shared platform/runtime outage affects both |

---

## 15. Source-Code and Configuration References

All paths below exist in the repository (checked during validation). Unqualified paths beginning `api/`, `services/`, `core/`, `models/`, `db/` refer to `backend/src/tollms/`; `apps/` refers to `backend/apps/`; bare Rust filenames refer to `rust/gateway/src/`; `frontend/...`, `embd/...`, `ocr/...`, `laya/...`, `landing/...` are repository-root relative; `docker-compose.yml` and `.env.example` are at repository root.

### 15.1 Compose, environment, and deployment

- `docker-compose.yml` — 12 service definitions (11 long-running + one-shot `migrate`), 3 networks (`edge`, `app-data`, `ml`), 8 named volumes, 7 host-published loopback ports (frontend 3000, platform 8000, gateway 8101, provider-runtime 8102, laya 8001, postgres 5432, valkey 6379), 11 healthchecks, no network aliases, no `x-observability` anchor.
- `.env.example` — host port defaults (`FRONTEND_PORT=3000`, `BACKEND_PORT=8000`, `GATEWAY_PORT=8101`, `RUNTIME_PORT=8102`, `POSTGRES_PORT=5432`, `VALKEY_PORT=6379`), `STORAGE_DIR=storage/uploads`, `EMBD_TEI_URL`, `EMBD_TEXT_BACKEND`, `PROVIDER_RUNTIME_BASE_URL`/`PLATFORM_BASE_URL`/`WORKSPACE_BASE_URL` comments; no `GATEWAY_FALLBACK_PORT`/`NEXT_PUBLIC_GATEWAY_URL`/`8103`.
- `backend/Dockerfile`, `rust/gateway/Dockerfile`, `frontend/Dockerfile`, `embd/Dockerfile`, `ocr/Dockerfile`, `laya/Dockerfile`.
- `backend/alembic/` + `backend/alembic/versions/*.py` (23 revisions, head `p4a_async_runtime`); `backend/src/tollms/core/config.py`.

### 15.2 Rust gateway (`rust/gateway/src/`)

- `main.rs` — boot validation (`SERVICE_JWT_SECRET`, environment/secret checks), startup readiness probes (Valkey + invoke/broker/catalog), graceful drain, bind.
- `routes.rs` — `ProviderPorts`, health handlers, `authenticate_key`, `require_key`, `enforce` (key policy → model-entry → allow-list → canonical accounting reserve → operational Valkey limits → credential-mint), `run_chat`, `stream_chat`, guardrail pre/post, canonical accounting finalize/refund/disconnect guard, `prompt_log_append`, `key_identity` (`/v1/me` via accounting snapshot), `list_models`, `not_implemented`, route table, reservation/claim guards.
- `live.rs` — `HttpPorts`, `HttpPortsConfig`, keyctx local `MemoryCache` with per-hit Valkey checks (`tollma:keytomb:*` revocation + `tollma:apikey:*` platform context invalidation/version; store unavailable fails closed), `key_context`, `model_entry`, `list_models`, `mint_credential_ref`, accounting reserve/finalize/refund/snapshot (`/internal/v1/accounting/*`), `prompt_log_append`, `PolicySource::policies` staged empty, `evaluate` guardrail seam, invoke clients. Legacy `SPEND_SNAPSHOT_URL` validated but spend reads use canonical snapshot; legacy `ledger_append`/`BudgetHolds` legacy methods not on active route path.
- `upstream.rs` — `InvokeRequest` wire, `CredentialRef` redaction, `ReqwestUpstream` JSON/SSE, no client retries (runtime owns provider retries/breaker), timeout/headers.
- `config.rs` — env settings (`BIND_ADDR`, `VALKEY*`, `CACHE_ENABLED`, `PROVIDER_RUNTIME_BASE_URL`, `PLATFORM_BASE_URL`, `WORKSPACE_BASE_URL`, `DEFAULT_DEADLINE_MS`, `INTERNAL_TIMEOUT_MS` 50 s default, `EVALUATOR_TIMEOUT_MS` 5000, `INTERNAL_SERVICE_TOKEN`, CORS, service identity), validations, legacy spend-snapshot URL validation, `REQUIRED_PROD_VARS`.
- `service_auth.rs` — HS256 mint/verify (60 s TTL, cache ≤30 s keyed by service identity (`sub`) so one source presents distinct identities without cross-identity reuse, shared-token fallback only for library/tests/blank-secret; live binary requires secret at boot).
- `sse.rs` — OpenAI Chat terminal finish chunk always emitted with non-null `finish_reason` before usage chunk + `[DONE]` (provider reason preserved; text-only fallback `stop`, tools `tool_calls`, `tool_use` normalized to `tool_calls`); Anthropic/Responses framing; `sse_formats` vectors updated.
- `limits.rs` — operational rate-limit key builders and check windows (`tollma:apilim:*` no money authority).
- `idempotency.rs` — in-progress/completed TTLs, claim/fingerprint/replay/wait/complete/fail, `tollma:idem:*`.
- `request_context.rs`, `breaker.rs` (provider timeout families + circuit breaker fast-fail/record), `guardrails.rs`, `sse.rs`, `translate.rs`, `providers.rs` (port traits/wire types incl canonical accounting), `costing.rs`, `store.rs`, `error.rs` (sanitized error/health/request-id handling, provider_status/code).
- `rust/gateway/tests/` — integration suites and vectors.

### 15.3 Backend entrypoints and Python clients

- `backend/apps/platform_app/main.py` — app creation, middleware, 51 `include_router` mounts, lifespan: configure core ports, cache connect, stale-generation sweep (startup/shutdown owner), start schedulers, register KB purge backends, start single durable worker (`start_platform_worker`), shutdown; no prompt-log queue/outbox relay.
- `backend/apps/runtime_app/` — `main.py` (health live/ready, Valkey-only lifespan, invoke/probe routers, `SERVICE_NAME=provider-runtime`), `auth.py` (exact `gateway`/`platform-workspace` allowlist, header+body+JWT binding), `credentials.py` (router by ref prefix: broker redeem vs local resolve HTTP; no DB), `schemas.py` (UnifiedProviderRequest/Stream/Response/Probe, additive provider_type/model_metadata/prompt_cache, typed media/media_usage/embeddings), `wiring.py` (canonical execution wiring, probe cache key, `default_probe_fn`), `routers/invoke.py` (all 10 endpoints, JSON/SSE, runtime retries/breaker), `routers/probe.py` (gateway/platform allowlist, request id propagation, sanitized results, Valkey cache TTL 300 s).
- `backend/src/tollms/api/lifespan.py` — `configure_core_ports`, `start_schedulers`, `start_platform_worker`, `stop_platform_worker`, `log_seam_visibility`, `register_kb_purge_backends`, `shutdown_generations`.
- `backend/src/tollms/services/clients/transport.py` — base URL env precedence, `service_headers` (X-Request-ID, split service name/version, deadline, idempotency, session key, token), pooled clients, `run_blocking`, `internal_post` 50 s timeout.
- `backend/src/tollms/services/clients/provider_runtime.py` — canonical client: `invoke_envelope`, `chat`, `chat_stream`, `call_endpoint`, `probe`, `mint_invoke_ref`; HTTP when `PROVIDER_RUNTIME_BASE_URL` set; embedded canonical execution core only when URL unset AND explicit `PROVIDER_RUNTIME_ALLOW_EMBEDDED=true` (tests/offline); unset both raises `ConfigurationError`; fails closed if armed without a unified envelope/credential_ref.
- `backend/src/tollms/api/public_gateway/{router.py,_shared.py,accounting.py,idempotency.py,schemas.py}` — authoritative public media API edge (`/v1/images/generations`, `/v1/images/edits`, `/v1/videos/generations`): direct PostgreSQL API-key auth, model/owner scope + capability checks, in-process guardrail pre, optional Valkey idempotency claim, canonical accounting reserve/finalize/refund, canonical provider-runtime invoke, synchronous fail-open prompt-log capture.
- `backend/src/tollms/services/clients/platform.py` — legacy `append_api_log`/`check_pools` compat (no production Rust callers); `workspace.py` — `find_model_entry`/`append_request_log`/`guardrail_pre/post` HTTP-capable helpers; platform composes same-process fallbacks with empty base URLs.
- `backend/src/tollms/services/generation/{driver,finalize,runs,__init__}.py` — unified envelope streaming via canonical provider_runtime client; flush cadence; terminal finalize/pricing/canonical accounting/guardrail/promptlog hooks; stale sweep.
- `backend/src/tollms/api/accounting/{router,schemas}.py`; `backend/src/tollms/services/accounting/{service,money,projections,types}.py` — canonical reserve/finalize/refund/snapshot/expire, money math, legacy projection writer.
- `backend/src/tollms/services/jobs/{worker,scheduler}.py` — durable worker passes (`agent-runs`, `eval-runs`, `kb-ingest`, `kb-embedding-migrations`, `memory-embeddings`); 9-job APScheduler with per-job locks incl `approval-expiry` (no eval-worker job).
- `backend/src/tollms/services/agents/{worker,runtime,executor,attribution,membership,retrieval}.py` — async queue/claim/retrieve, default model/tool/memory builders, persisted loop, approvals, retrieval.
- `backend/src/tollms/services/evals/{executor,worker,runner,store,metrics,analysis}.py` — 9 target executors with input_ref contract, queued worker, partial terminal, unsupported target 422 at API.
- `backend/src/tollms/services/kb/{ingest_worker,migration_worker,runtime,rag,indexing,retrieval,qdrant_store,sweeper,storage}.py`; `backend/src/tollms/services/embeddings/{executor,worker,client}.py` — dual-write, migration backfill, RAG wiring, memory embedding worker, external BYOK embeddings via runtime.
- `backend/src/tollms/services/memory_runtime.py`; `backend/src/tollms/api/memory/{router,service}.py` — Qdrant vector recall + lexical fallback, memory hooks, sensitive/consent/scope/agent_id/grant gates, reembed+rollback routes.
- `backend/src/tollms/services/prompt_logging/{capture,resolution,retention}.py` — synchronous fail-open capture, parsing precedence; no queue.
- `backend/src/tollms/api/internal_auth.py` — service JWT/shared token auth, compile-time exact allowlists (env allowlist vars never widen/replace), header/body/JWT/request-id binding; `normalize_request_id` parity `[A-Za-z0-9._:-]{1,128}` (422 when required, fresh UUID otherwise); `services/clients/transport.py` outbound normalizer replaces invalid request ids with fresh UUID.
- Internal seam routers: `api/accounting/router.py`, `api/keys/internal.py` (POST key-context, credential-mint/redeem/resolve), `api/budgets/internal.py` (legacy spend/budget/pool shims), `api/repository/internal.py` (POST model-entry, model-list), `api/request_logs/internal.py` (legacy ledger-append + prompt-log-append), `api/evals/internal.py` (guardrail-eval). `api/providers/internal.py` deleted; `api/conversations/internal.py` has no summarize route.
- `backend/src/tollms/services/guardrails/{evaluation,enforcement,laya,jev,openai_moderation,llm,deterministic,notify}.py` — timeout precedence per-evaluator > policy > Laya setting/default; JEV numeric/DNS SSRF; bindings; notifications.
- `backend/src/tollms/services/orgs/{guards,audit,membership}.py`; org-root mutation gates and org audit events across agents/tools/secrets/KB/memory/evals.
- `backend/src/tollms/api/rate_limits.py`, `core/rate_limit.py` — per-principal fixed-window 20/60s fail-closed 503 limits on mutating/high-risk routes.
- `backend/src/tollms/api/providers/service.py` — credential masking + URL-like secret redaction; probe via runtime.
- `backend/src/tollms/services/adapters/{openai,anthropic,gemini,bedrock,factory,dispatch,execution,base,unified,translators,caching}.py` — 10 endpoints, typed errors incl 402→`PROVIDER_ERROR` non-retryable fixed message, forward sampling/tools/tool_choice, top-level usage fields, SSRF image URL redirect validation; `core/egress.py` unwraps NAT64/IPv4-mapped IPv6 for embedded IPv4 validation.

### 15.4 Frontend, sidecars, landing

- `frontend/src/services/api.ts` — `apiBase()` only (`BACKEND_URL ?? NEXT_PUBLIC_API_URL ?? http://localhost:8000`); attachments/pickers/streaming all via `apiBase()`; no `gatewayBase`/8103; `api.test.ts` pins legacy env ignored.
- `frontend/src/services/agentRuns.ts`; `frontend/src/hooks/useAdminHealthStream.ts`; `frontend/src/app/health/page.tsx`; `frontend/src/components/ui/ProviderLogo.tsx`; `frontend/src/services/catalog.ts`; `frontend/src/app/docs/**` (chat examples `:8101`, media examples `:8000`); `frontend/Dockerfile`, `frontend/next.config.mjs`.
- `embd/src/embd/api/{app,router}.py`, `embd/src/embd/engine/{config,manager,runtime,tei,downloader,adapters,catalog}.py`, `embd/Dockerfile`.
- `ocr/src/ocr/api/{app,router,service}.py`, `ocr/src/ocr/engine/{defaults,adapters,service,types}.py`, `ocr/scripts/prepull_models.py`, `ocr/Dockerfile`.
- `laya/app.py`, `laya/config.py`, `laya/engine.py`, `laya/MODEL_VERSION`, `laya/README.md`, `laya/Dockerfile`.
- `landing/next.config.mjs` (`output: "export"`), `landing/README.md`, `landing/src/app/{globals.css,layout.tsx}`, `landing/src/lib/site.ts`, `.github/workflows/deploy-pages.yml`.

### 15.5 Documentation cross-checks

- `docs/design/api/internal-api-contracts.md` — aligned with current seams (compile-time exact allowlists, route-specific request-id requirements, canonical accounting, removed seams marked).
- `docs/design/background-processing/README.md` — aligned with single durable worker, per-job scheduler locks, synchronous prompt-log capture, durable outbox audit/idempotency table with 180-day retention purge (no relay/stream/consumer).
- `docs/design/usage-and-billing/README.md` — aligned with canonical PostgreSQL accounting authority and Valkey operational-only boundary.
- `docs/migration/architecture/INTER_SERVICE_CONTRACTS.md` and `docs/migration/contracts/README.md` — historical design record with current status notes; JSON schemas/fixtures remain test-pinned assets (see §16.2 for contract fixture notes).

---

## 16. Validation and Independent Review Record

### 16.1 Document validation performed

- **Source/config reference audit:** compose topology, networks, ports, mounts, healthchecks and dependency ordering verified against `docker-compose.yml`; env surface checked against `.env.example`; routes/seams verified against source modules; counts computed from tables/IDs in this document.
- **Mermaid validation:** `cd /home/ond/Projects/ToLLms/frontend && node /tmp/opencode/validate_mermaid.mjs /home/ond/Projects/ToLLms/docs/architecture/TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md` — 5 blocks (A complete system, B request lifecycle incl. both public edges, C data ownership/storage, D internal communication/infrastructure, E deployment topology). Result recorded below.
- **Link and whitespace checks:** local markdown links checked; `git diff --check` checked; no commits/pushes/resets/history rewrites performed.
- **No invented validation claims:** live external provider/SMTP/OAuth/MCP traffic was not exercised; test counts are not asserted here. Local stack rebuild/test evidence is owned by the implementation/verification phases and reports.

**Validation command results (2026-12-16):**

- Dual-edge review sync (M1): the two public API edges are now stated explicitly (Rust = authoritative public LLM chat ingress; platform-workspace = authoritative public media API edge with own policy pipeline); policy-drift risk and cross-edge contract-test ownership recorded in §13.3/§14.1 item 11. Reviewer-related post-pass behavior sync is recorded in §16.4.

- Mermaid validator: `mermaid_blocks=5 ok=5 failed=0` (see final validation output in task report).
- `git diff --check -- docs/architecture/TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md` exit 0.
- Matrix counts checked programmatically against table IDs: active N01–N40 (40 rows, 21 pairs); conditional Q01–Q13 (13 rows/pairs); probes P01–P11 (11); startup S01–S14 (14); storage V01–V16 (16); §8F U01–U17 (6 uncalled + 11 live-unverified).

### 16.2 Contract fixture/schema notes (not edited)

- JSON schemas/fixtures under `docs/migration/contracts/` are active test-pinned assets consumed by backend contract tests and Rust differential tests; this documentation pass did not edit JSON/fixtures. They may still describe deprecated endpoints (`provider_entry.schema.json`, `summarize.schema.json`, `pricing_snapshot.schema.json`, `ledger_append.schema.json` `messages` target) or legacy `spend_snapshot`/budget shapes; the JSON contract/fixture cleanup requires a coordinated test update and is reported for follow-up.
- `docs/design/api/internal-api-contracts.md` and `docs/migration/architecture/INTER_SERVICE_CONTRACTS.md` mark the removed seams and canonical accounting changes; the JSON schemas remain the contract-test source of truth until updated.

### 16.3 Residual limitations

- No live external provider/SMTP/OAuth/moderation/JEV/MCP traffic was exercised in this pass; exact SDK/package-managed model artifact URLs are unverified.
- MCP live transport is blocked/unverified (`LIVE_BLOCKED=True`; loopback/private SSRF-blocked).
- Production cutover is not authorized; no mTLS/backups/OTel/TLS/S3 exist.
- Dual public edge policy-drift risk and proxy-trust divergence remain documented limitations (§14.1 items 11-12).

### 16.4 Reviewer-fix sync notes (2026-12-16)

- **Dual public edge (M1):** Rust `gateway` documented as authoritative public LLM chat ingress; `platform-workspace` documented as authoritative public media API edge with its own API-key/policy/guardrail/idempotency/accounting pipeline; policy-drift risk and cross-edge contract-test ownership recorded in §13.3/§14.1.
- **Internal allowlists:** `INTERNAL_ALLOWED_SERVICES`/`PROVIDER_RUNTIME_ALLOWED_IDENTITIES` no longer widen/replace route allowlists; allowlists are compile-time constants (env vars ignored).
- **Guardrail LLM judge:** invalid/unparseable/malformed judge output raises `GuardrailEvaluationError` so policy `failure_action` (allow fallback vs fail-closed block) and `failure_kind` decide; no fabricated allow verdict.
- **Outbox:** durable audit/idempotency table only (no consumer/stream); daily `retention-purge` hard-purges rows older than 180 days (`OUTBOX_RETENTION_DAYS`); `append_best_effort` rejects money events with `ValueError` (money events must use owning-transaction `append_event`).
- **Provider-runtime offline opt-in:** platform boot (`ensure_provider_runtime_configured`) and canonical client fail closed when `PROVIDER_RUNTIME_BASE_URL` is unset; embedded execution requires explicit `PROVIDER_RUNTIME_ALLOW_EMBEDDED=true` (tests/offline only).
- **Rust proxy trust:** forwarding headers honored only from direct peers explicitly listed in `TRUSTED_PROXIES` (no implicit loopback/private trust; unset = none); Python platform retains loopback/private default + `TRUSTED_PROXIES` (documented divergence).
- **Rust service JWT cache:** cached ≤30 s keyed by service identity (`sub`), no cross-identity reuse.
- **Request-id charset parity:** 1..128 ASCII `[A-Za-z0-9._:-]` on Python/Rust ingress and internal seams; invalid/missing where required → 422 Python, Rust replaces invalid/missing with fresh UUID-v4 hex id; outbound transport normalizes invalid ids to fresh UUID.
