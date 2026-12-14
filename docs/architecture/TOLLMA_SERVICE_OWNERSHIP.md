# ToLLma Service Ownership

> Companion to `TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md` (connection map — read it first).
> This file owns: who does what, who starts what, who touches what data, trust roles.
> Verified against `backend/apps/*/main.py`, `backend/src/tollms/main.py`,
> `backend/src/tollms/api/lifespan.py`, `backend/src/tollms/db/session.py`,
> `rust/gateway/src/store.rs`. Connection doc is read-only — never edited here.

Legend: `direct` = SQL via `SessionLocal`; `mediated` = `/internal/v1/*` HTTP or
same-process fallback; `borrowed` = temporary same-process until CUTOVER.

## 1. Deployable vs process

| Deployable | Entry | Lang | Process |
|---|---|---|---|
| `backend` (profile `monolith`, opt-in) | `backend/src/tollms/main.py:79-94` | Python | all-routers monolith |
| `platform-workspace` | `backend/apps/platform_app/main.py:1-19,105-127` | Python | platform+workspace co-host |
| `gateway-python-legacy` | `backend/apps/gateway_app/main.py:1-21` | Python | public edge + in-app chat |
| `provider-runtime` | `backend/apps/runtime_app/main.py:1-11` | Python | invoke + probe only |
| `gateway-rs` (profile `rust-gateway`, SHADOW) | `rust/gateway/src/main.rs:144-249` | Rust | shadow edge, no prod traffic |

## 2. Lifespan owned / never-starts matrix

| Lifespan item | monolith | platform-workspace | gateway-py | runtime | gateway-rs |
|---|---|---|---|---|---|
| Stale-generation sweep | YES (`main.py:83`) | NEVER (`platform_app/main.py:110-111`, A-03) | YES (`gateway_app/main.py:62,72`) | NEVER | NEVER (no PG) |
| Schedulers (model-repo 6h + ops 9 jobs) | YES (`main.py:85`) | YES (`lifespan.py:57-64`) | NEVER (`gateway_app/main.py:19-20`) | NEVER | NEVER |
| Outbox relay thread | NO (monolith profile does not start pipelines) | YES (`lifespan.py:75-89`) | NEVER | NEVER | NEVER |
| KB-ingest worker thread | NO | YES (same) | NEVER | NEVER | NEVER |
| Promptlog queue | YES (`main.py:88`) | YES (`platform_app/main.py:121`) | YES (`gateway_app/main.py:64`) | NEVER | NEVER |
| Cache connect | YES | YES | YES | YES (probe-cache only) | Rust redis client only |
| Shutdown drain | `shutdown_generations` + sweep | stop drivers, no sweep | stop drivers + sweep | cache disconnect | 25s drain (`main.rs`) |

Single-owner rule (`api/lifespan.py:8-15,75-84`): only gateway owns the sweep;
only platform owns relay + ingest. Second live scheduler contends on the same
`lock:*` keys, never double-runs (crash-recovery dedup, not leader election).

## 3. Responsibility + API + data + trust

| Service | Responsibility | API surface owned | Background owned | Data touched | Trust role |
|---|---|---|---|---|---|
| monolith (opt-in) | rollback/all-routers host | all routers (superset) | sweep + schedulers + promptlog | PG direct, Valkey, Qdrant REST, disk | full trust (owns users + keys) |
| platform-workspace | tenancy, keys, budgets, providers, catalog, KB, agents, outbox | platform-OWNED + workspace-OWNED + internal seams (§2) | schedulers + relay + ingest + promptlog | PG direct, Valkey, Qdrant, disk | mint authority: key-context, budget, ledger, credential-mint, model-entry |
| gateway-py | public API + in-app chat edge | `GET /health*`, `/v1/*`, `/api/v1/gateway/*`, `/api/v1/chat/*`, attachments | sweep + promptlog only | PG direct (sweep rows only) + Valkey; Qdrant: none (boot-ordering only) | untrusted edge: authenticates keys, calls platform seams |
| provider-runtime | LLM execution | `/internal/v1/invoke`, `/probe`, `/health/*` | none | Valkey probe-cache only; PG borrowed (`session.py:1-9` + `runtime_app/main.py:6-9`) until CUTOVER, then zero DB | redeemer only: credential resolve/redeem (N-01 runtime-only) |
| gateway-rs SHADOW | shadow edge parity | same edge shapes + `GET /v1/me`, `/v1/models`, `422` image routes | none (tokio only) | Valkey only (`store.rs`-verified); NO PG / Qdrant / S3 | untrusted edge: JWT-or-token + N-01 `X-Service-Name` |

N-01 caller gates (`api/keys/internal.py:303-330`): credential-mint =
gateway callers only; redeem/resolve = provider-runtime callers only; else 403.
Internal auth (`api/internal_auth.py:1-17`): service JWT HS256 60s TTL/leeway
OR `INTERNAL_SERVICE_TOKEN` Bearer / `X-Internal-Token`; unset = 503 fail-closed.

## 4. Service ownership diagram

```mermaid
flowchart LR
    subgraph Edge["Edge (untrusted)"]
        GWPY["gateway-py<br/>sweep + promptlog"]
        GWRS["gateway-rs SHADOW<br/>Valkey only"]
    end
    subgraph Exec["Execution"]
        RUN["provider-runtime<br/>cache only"]
    end
    subgraph Core["Core (trusted)"]
        PLAT["platform-workspace<br/>schedulers relay ingest promptlog"]
        MONO["monolith opt-in<br/>sweep schedulers promptlog"]
    end
    subgraph Data["Data"]
        PG["Postgres"]
        VAL["Valkey"]
        QD["Qdrant"]
    end
    GWPY -->|"mediate invoke/broker/catalog"| PLAT
    GWRS -->|"mediate invoke/broker/catalog"| PLAT
    GWPY -->|"CUTOVER invoke else same-process"| RUN
    GWRS -->|"POST invoke"| RUN
    RUN -->|"redeem/resolve"| PLAT
    MONO -->|"direct"| PG
    PLAT -->|"direct"| PG
    GWPY -->|"sweep rows only"| PG
    RUN -.->|"borrowed until CUTOVER"| PG
    GWRS -.->|"never"| PG
    MONO --> VAL & QD
    PLAT --> VAL & QD
    GWPY --> VAL
    RUN --> VAL
    GWRS --> VAL
```

## 5. Request sequences

### 5a. Non-stream chat

```mermaid
sequenceDiagram
    participant B as Browser
    participant G as gateway-py
    participant P as platform
    participant R as runtime
    B->>G: POST /api/v1/gateway/chat + key
    G->>P: GET key-context (hash-on-wire)
    P-->>G: KeyContext 30s TTL
    G->>P: POST budget-reserve
    P-->>G: 201 hold
    G->>P: POST credential-mint
    P-->>G: cred-ref 60s
    G->>R: POST /internal/v1/invoke + ref
    R->>P: POST credential/redeem
    P-->>R: material (server-side decrypt)
    R-->>G: JSON completion
    G->>P: POST ledger-append + prompt-log
    G->>P: POST budget-settle/refund
    G-->>B: JSON + done
```

### 5b. Streaming chat

```mermaid
sequenceDiagram
    participant B as Browser
    participant G as gateway-py
    participant R as runtime
    participant P as platform
    B->>G: POST /api/v1/gateway/stream stream:true
    G->>P: key-context + reserve + mint
    P-->>G: ctx + hold + cred-ref
    G->>R: POST invoke SSE
    R-->>G: SSE data frames
    G-->>B: SSE reattachable stream
    G->>P: ledger-append + settle/refund
```

### 5c. Redeem path (detail)

```mermaid
sequenceDiagram
    participant G as gateway
    participant P as platform
    participant R as runtime
    G->>P: POST /credential-mint gateway-only N-01
    P-->>G: vault:s3-cred:xxx 60s Valkey
    G->>R: invoke + credential_ref
    R->>P: POST /credential/redeem runtime-only N-01
    P->>P: GETDEL atomic consume + request bind check
    P->>P: read providers row + decrypt server-side
    P-->>R: material (never logged)
```

## 6. Trust-boundary diagram

```mermaid
flowchart TB
    subgraph UNTRUSTED["Untrusted"]
        B["browser / external client"]
        GPY["gateway-py edge"]
        GRS["gateway-rs shadow"]
    end
    subgraph SEMI["Semi-trusted (Valkey only)"]
        RUN["provider-runtime"]
    end
    subgraph TRUSTED["Trusted (PG direct)"]
        PLAT["platform-workspace"]
        MONO["monolith opt-in"]
    end
    B -->|"session cookie / BYOK key"| GPY
    B -->|"Bearer key"| GRS
    GPY -->|"JWT-or-token + X-Service-Name + X-Request-ID"| PLAT
    GRS -->|"same + deadline/version"| PLAT
    GPY -->|"invoke + cred-ref"| RUN
    GRS -->|"invoke + cred-ref"| RUN
    RUN -->|"redeem/resolve N-01"| PLAT
    PLAT -->|"HTTPS adapters"| LLM["LLM providers"]
```

Boundary rules: edge never reads PG owner tables except the gateway sweep;
runtime never mints; platform never trusts edge without `require_internal_auth`
+ N-01 + `X-Request-ID` match; secrets never cross in logs (purpose-only audit).
