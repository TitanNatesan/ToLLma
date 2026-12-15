# 04 — Target Architecture (Stage B, approved-target)

Status: **APPROVED-TARGET** — the end-state the orchestrator approved for
cutover. Not current behavior (see `01_CURRENT_IMPLEMENTATION_INVENTORY.md`),
not a proposal. Migration-only scaffolding is labeled as such and retired
per §6.2. Source-verified 2026-12-13 against: `docker-compose.yml` (profiles,
ports, DNS, `depends_on`), `backend/apps/{gateway,runtime,platform}_app/main.py`
(entrypoints + mounts), `backend/src/tollms/api/lifespan.py` (lifespan
ownership), audit `02_DUPLICATION_AND_REDUNDANCY_AUDIT.md` (C-01…C-26, R-1…R-7),
register `03_PYTHON_EXCEPTION_REGISTER.md` (§§2–5), `TOLLMA_TARGET_ARCHITECTURE.md`
(existing TARGET draft — this doc is its Stage-B ratification, not a fork),
`docs/architecture/audit/ARCHITECTURE_DECISIONS.md` (ADR-01…ADR-10) and
`SERVICE_NAMING_AUDIT.md` (rename waves).

State legend used throughout: **CURRENT** (live today) · **APPROVED-TARGET**
(this doc) · **PROPOSED** (needs owner decision, not approved) ·
**MIGRATION-ONLY** (cutover scaffolding, retired per R-1…R-7) · **FINAL**
(post-retirement steady state, identical to APPROVED-TARGET minus
MIGRATION-ONLY rows).

## §6.0 Decision: Option B (hybrid polyglot)

**Selected: Option B — Rust S1 edge + Python S2 provider-runtime + Python
S3+S4 one process (platform-workspace) + unchanged sidecars
(embd/tei/ocr/laya) + unchanged data plane (postgres/valkey/qdrant).**
Per `audit/ARCHITECTURE_DECISIONS.md` ADR-01 (A = Rust-first incl. adapters;
B = Rust edge + Python runtime/platform; C = Python-only split).

### §6.0.1 Reconciliation: mission Rust-first directive vs evidence

The mission directs Rust-first. The evidence (`03` §§2–5 + `02` S-03) bounds
*where* Rust earns its place, and Option B is exactly that bound:

- Rust-first **holds at the S1 edge**: hot path, highest fan-out,
  money/security-critical (auth → reserve → invoke → settle), no ML-ecosystem
  touch. `routes.rs::app()` + `costing.rs`/`limits.rs`/`sse.rs`/`breaker.rs`/
  `idempotency.rs` are `RUST_DIRECT` (most already `done`, `03` §2).
- Rust-first **does not extend to adapters**: five tested wire protocols
  (OpenAI/Anthropic/Gemini/Vertex/Bedrock+CUSTOM) are the largest port cost
  for least gain (ADR-01, ADR-09; `03` §2 rows: OpenAI-M, Bedrock-M,
  Vertex-INVESTIGATE). Moving them verbatim to S2 Python preserves behavior;
  a Rust port happens only on measured p99 attribution or sustained
  parity tax (ADR-09 gates).
- Rust-first **does not extend to sidecars**: embd Qwen3-VL joint space
  (`transformers` 5.x + `qwen-vl-utils`, no Rust weight runtime), ocr
  PP-OCRv5 kernels (Paddle-only), laya typed-decision checkpoint (torch-only)
  are `PYTHON_EXCEPTION` with named replacement conditions (`03` §5).
  Re-implementing any of them forks a model, not a module.
- Rust-first **does not extend to the credential vault**: secret material
  (Fernet KEKs, `core/crypto.py:1`) lives in ONE Python broker host;
  Rust is the caller (`credential_ref` only, never raw secrets —
  `upstream.rs:498-507` fail-closed 422). A second secret surface is
  rejected (§6.4, Option C).

So: **Rust-first at the edge (S1), Python where the ecosystem or the ledger
requires it (S2/S3/S4/sidecars).** No blanket exemption was granted
(`03` §1): every module earned its row independently.

### §6.0.2 Rejected options (evidence, not preference)

| Option | What it is | Rejected because |
|---|---|---|
| A — full Rust monolith (Rust-first incl. adapters + platform) | Port adapters, ledger, schedulers, sidecar inference to Rust now | (1) **Single-active lock contract**: schedulers/relay/ingest are single-owner-by-Valkey-lock (`02` L7-01…L7-03, §4.5); a monolith port moves the locks without removing the single-active constraint — no gain, full regression surface. (2) **S-03 fragmentation**: credentials are already fragmented across 5 owners (`02` S-03 FRAGMENTED-critical); a big-bang port copies the fragmentation instead of consolidating via C-03/C-04. (3) **Adapter cost-vs-gain**: 5 wire protocols + Vertex GCP-auth spike + Bedrock SigV4 re-implementation = largest cost, zero edge gain (ADR-01/ADR-09, `03` §2). |
| C — Python-only split (no Rust edge) | Split monolith into Python services, skip gateway (Rust edge) | (1) **Violates C-03/C-04/C-06**: without the Rust edge calling the broker seam (C-03), the KEK authority (C-04), and the runtime factory (C-06) as sole paths, the three S-02 same-process fallbacks and borrowed `SessionLocal` reads (`db/session.py:7`) become permanent instead of cutover-deleted. (2) **Second secret surface**: every Python edge replica that touches provider material instead of `credential_ref` widens the vault (rejected by `03` §2 broker row). (3) **Edge fan-out unsolved** (ADR-01): Python edge keeps per-request PG + in-process generation registry (`GenerationManager`, `03` §2 XL) on the hottest path. |

## §6.1 Architecture principles (normative)

1. **One writer per table (Owner-XOR).** S1 owns no tables; S2 owns no
   tables post-cutover. Ledger writes go through the seam
   (`request_logs/internal.py`); money has one committer per request
   (MONEY-002, `models/outbox.py:28`). — from C-15, DB-01.
2. **Secrets never cross seams.** Only `credential_ref` travels
   (60 s Valkey pointer, `GETDEL` consume + bind check); material is
   decrypted server-side in the broker host and never logged. — from
   C-03/C-04/C-21, N-01 gates.
3. **Single-active workers.** Schedulers, outbox relay, KB ingest each have
   exactly one owner guarded by `tollma:lock:*`; a second live scheduler
   contends, never double-runs. Gateway owns only the stale-generation
   sweep; runtime owns no workers. — from L7-01…L7-08, C-25.
4. **Strangle, never rewrite.** Each extraction is independently shippable
   and reversible; rollback is a compose/env change, never a data
   migration. No destructive DDL before dual-write validation. — from
   ADR-03, C-26/R-1.
5. **Behavioral parity over shared code across languages.** Python and Rust
   emitters converge on bytes (differential harness), never on shared
   modules. — from C-23, VS-02.
6. **Fail-closed money, fail-safe degradation.** Budgets/idempotency/ledger
   fail closed; rate limits fail open (current behavior); catalog-stale uses
   last-known pricing pin with `NULL` version; guardrail-evaluator outage
   follows per-policy `failure_action`, never bypass. — from `PROPOSED_…`
   §5 failure boundaries.
7. **No new service without a demonstrated gap.** None is demonstrated;
   none appears (§6.3 lists every deployable; §6.5 records the closed gate).

## §6.2 Consolidation rulings (§4.3 C-01…C-26 carried, not re-decided)

All 26 decisions from `02` §4.3 stand. Placement-relevant rulings restated
with their cutover effect:

- **C-01/C-02 (edge):** pre-cutover authority = Python
  `api/public_gateway/router.py:217` via `gateway_app` (:8103 fallback, CURRENT);
  post-cutover authority = Rust `routes.rs::app()` (:8101 live prod edge);
  Python B1 + platform temp mounts retire per R-4/R-5. Per-route ownership
  (Rust-edge `/v1/*` vs platform-origin-only `/v1/agents/{id}/invoke`):
  `API_CONTRACTS.md` §1 "Edge route ownership".
- **C-03/C-04/C-05/C-06 (credentials + invoke):** broker seam
  `api/providers/internal.py:1`, KEK `core/crypto.py:1`, transport
  `POST /internal/v1/invoke|probe`, factory `default_adapter_factory`.
  Cutover deletes runtime borrowed `SessionLocal` read (`db/session.py:7`,
  R-2) and all same-process fallbacks → runtime zero DB connections.
- **C-07/C-08/C-15/C-16 (keys/budgets/ledger/usage):** seams own resolve,
  hold/settle/refund, append; Valkey usage mirrors are read caches with TTL.
- **C-09/C-10 (guardrails/evals):** guardrails own policy; evals own runs;
  `evals/internal.py` is THE cross-read seam; S4 evaluators never removed.
- **C-11 (models):** `repository/internal.py` is the one match path;
  models/catalog are projections.
- **C-12/C-13/C-14/C-17/C-18/C-19 (rollups/cases/approvals/keys):**
  shared rollup service under both analytics prefixes (no prefix deleted
  without consumer migration, R-6); incidents own case lifecycle;
  one approval primitive; keys router owns key material.
- **C-20/C-21/C-22 (KB/secrets/registry):** KB ingest single owner;
  secrets router is the KEK-vault facade; tools registry ratified as-is.
- **C-23/C-24/C-25/C-26 (SSE/health/workers/monolith):** per-deployable
  emitters + ready contracts; relay with writer; monolith deleted only
  after R-1 preconditions (platform serves 100% B3 for 2 releases +
  rollback drill FROM platform + frontend re-pointed).

Removal order: R-2 (fallbacks) → R-5 (temp mounts) → R-3 (shim) →
R-4 (Python B1) → R-1 (monolith) → R-6/R-7 (prefix/store projections).
NEVER-REMOVE list (`02` §4.4) is unchanged.

## §6.3 Target topology (APPROVED-TARGET)

| Deployable | CURRENT | APPROVED-TARGET (= FINAL minus retirements) |
|---|---|---|
| gateway (Rust S1 edge) | `gateway` / `tollms-gateway`, no profile, loopback `:8101`, LIVE prod edge | **prod edge** (`:8101` live; readiness gate: serve only when platform + runtime healthy) |
| gateway-python-legacy (S1 legacy) | fallback edge `:8103` | **rollback edge** through cutover; retired per R-4 |
| provider-runtime (S2) | `:8102`, invoke+probe, borrowed provider-row read | **zero-DB engine**: invoke+probe only, Valkey probe-cache, credential resolve/redeem via platform (N-01 runtime-only) |
| platform-workspace (S3+S4) | `:8000`, one process, owns schedulers + relay + ingest + purge | **unchanged placement**; gateway-OWNED temp mounts removed (R-5) |
| backend monolith | deleted (R-1 COMPLETE: `src/tollms/main.py` deleted, compose service removed, no profile) | **deleted** (was MIGRATION-ONLY rollback; removal verified) |
| embd / tei / ocr / laya / qdrant / postgres / valkey | as inventoried (`01` §3.1) | **unchanged** |
| frontend / landing / migrate | as inventoried | **unchanged** (frontend pair re-pointed per R-1 at cutover) |

No new deployable. No new infra (no K8s/mesh/broker/GPU).

### C4 context (mermaid-validated)

```mermaid
flowchart TB
    EXT[External API clients] --> GW[ gateway Rust S1 prod edge ]
    BRW[Browser / frontend] --> GW
    BRW --> PW[platform-workspace S3+S4]
    GW --> RT[provider-runtime S2 invoke+probe]
    GW --> PW
    PW --> PG[(postgres system of record)]
    PW --> VK[(valkey cache/locks/streams)]
    PW --> QD[(qdrant vectors)]
    GW --> VK
    RT --> VK
    PW --> EMBD[embd :8002] --> TEI[tei :80]
    PW --> OCR[ocr :8003]
    PW --> LAYA[laya :8001]
    RT --> LLM[LLM provider APIs]
```

### C4 container (APPROVED-TARGET request path)

```mermaid
flowchart LR
    subgraph EDGE[Edge - untrusted]
        GW[gateway Rust S1]
        GPL[legacy Python edge - rollback only]
    end
    subgraph EXEC[Semi-trusted - Valkey only]
        RT[provider-runtime S2]
    end
    subgraph CORE[Trusted - PG direct]
        PW[platform-workspace S3+S4]
    end
    GW -->|POST /internal/v1/invoke + credential_ref| RT
    GW -->|broker + catalog + ledger seams| PW
    GPL -.->|same seams - cutover only| RT
    GPL -.->|same seams| PW
    RT -->|credential resolve-redeem N-01 runtime-only| PW
    PW --> PG[(postgres)]
    PW --> VK[(valkey)]
    GW --> VK
    RT --> VK
```

### C4 component (S1 edge internals)

```mermaid
flowchart TB
    ING[Axum ingress - X-Request-ID - deadline - idempotency] --> AUTH[key-context + tombstone + policy]
    AUTH --> LIM[limits - reserve budget Valkey]
    LIM --> CAT[model-entry - pricing snapshot]
    CAT --> GRD[deterministic guardrails in-process]
    GRD --> UP[upstream invoke S2 - credential_ref only]
    UP --> SSE[SSE formatter - OpenAI-Anthropic-Responses]
    SSE --> COST[costing math + ledger-append + settle-refund]
```

### Deployment (dev compose as-is, no compose edits in this doc)

```mermaid
flowchart LR
    subgraph PUB[Loopback-only - CURRENT ports kept]
        P8000[platform-workspace :8000 sole holder]
        G8101[live edge :8101 gateway Rust prod]
        R8102[provider-runtime :8102]
        R8103[fallback :8103 gateway-python-legacy]
        PG5432[postgres :5432]
        V6379[valkey :6379]
    end
    subgraph PRIV[Internal-only - no host port]
        Q[qdrant :6333]
        E[embd :8002]
        T[tei :80]
        O[ocr :8003]
    end
    G8101 --> R8102
    G8101 --> P8000
```

Networks (verified `docker-compose.yml`): `edge` (host-facing entrypoints),
`app-data` (postgres/valkey/qdrant + clients), `ml` (embd/tei/ocr/laya +
clients). Every service joins only the networks it needs.

### Sequence (non-stream chat, APPROVED-TARGET)

```mermaid
sequenceDiagram
    participant C as Client
    participant S1 as gateway Rust
    participant P as platform-workspace
    participant R as provider-runtime
    C->>S1: POST /v1/chat/completions + key
    S1->>P: GET key-context
    P-->>S1: KeyContext 30s TTL
    S1->>P: POST budget-reserve
    P-->>S1: 201 hold
    S1->>P: POST credential-mint
    P-->>S1: cred-ref 60s
    S1->>R: POST /internal/v1/invoke + ref
    R->>P: POST credential/redeem
    P-->>R: material server-side decrypt
    R-->>S1: JSON completion
    S1->>P: POST ledger-append + prompt-log
    S1->>P: POST budget-settle/refund
    S1-->>C: JSON + done
```

### Data-flow (money path)

```mermaid
flowchart LR
    S1[gw edge] --> RES[Valkey reservation]
    R2[runtime] --> USE[terminal usage]
    USE --> CALC[costing math S1]
    CALC --> LED[ledger-append seams]
    LED --> PG[(postgres ledgers + outbox)]
    PG --> RELAY[relay worker platform]
    RELAY --> STREAM[Valkey Streams tollma:events]
    STREAM --> ROLL[daily aggregates]
```

## §2.4 Standard naming (canonical) + migration-only names

Canonical deployable names (this doc is the authority from approval forward;
`SERVICE_NAMING_AUDIT.md` waves execute it, ADR-14 conflict resolved in favor
of this set at Wave 0):

| Canonical | Compose service / container | Meaning |
|---|---|---|
| `gateway` | `gateway` / `tollms-gateway` | Rust S1 edge (rename COMPLETE; DNS `gateway`; compose service `gateway`, no profile) |
| `gateway-python-legacy` | `gateway-python-legacy` / `tollms-gateway-python-legacy` (alias `gateway-py`) | Retained Python S1; MIGRATION-ONLY from cutover, retired per R-4 |
| `provider-runtime` | `provider-runtime` / `tollms-provider-runtime` (alias `runtime-py`) | S2 engine |
| `platform-workspace` | `platform-workspace` / `tollms-platform-workspace` (S3 platform + S4 workspace partitions, logical split, co-hosted) | S3+S4 one process |
| `embedding` | `embd` | Embedding router (PRESERVE container name `embd`; never rename — C7 hard exclusion) |
| `ocr` | `ocr` | OCR extraction (PRESERVE) |
| `laya` | `laya` | Guardrail evaluator (PRESERVE) |
| `tei` | `tei` | Text-embedding execution behind `embd` (PRESERVE; no backend contract learns it exists) |
| `storage-qdrant` | `qdrant` | Vectors only (PRESERVE) |
| `storage-postgres` | `postgres` | System of record (PRESERVE) |
| `storage-valkey` | `valkey` | Cache/locks/streams (PRESERVE) |
| `worker` | — (not a deployable) | Role label: schedulers + relay + ingest threads inside `platform-workspace` (+ sweep inside gateway). No worker service exists by design (§6.5). |
| `frontend` / `landing` / `migrate` | as-is | Unchanged; `backend` monolith name PRESERVED until retirement (never renamed, R-1) |

Migration-only names (retired, never used for new references): `s1-gateway`
(crate/identity/logs), `s1/s2/s3/s4` bare DNS (Rust `config.rs` defaults),
`gateway-py`, `runtime-py`, `platform-py`, `s2-provider-runtime` (health
bodies), `s1-` identity prefix (compat dual-accept, one release).

Rename plan (waves from the naming audit; orchestrator `GO WAVE N` gate each):

- Wave 0 docs: amend ADR-14 to this canonical set; record var policy (KEEP
  `S2/S3/S4_BASE_URL` names, change values; KEEP `apps/*_app` module dirs,
  `services/clients/s*` module names — churn with zero runtime benefit).
- Wave 1 compose+env+runbook: service renames + DNS values
  (`http://provider-runtime:8000`, `http://platform-workspace:8000` ×2 —
  both `S3`+`S4` vars kept with equal values to preserve the logical split)
  + compose network aliases keeping old DNS for one release. Host ports
  unchanged (:8000/:8101/:8102/:8103). Rollback: revert + old DNS resolves.
- Wave 2 Python identity strings + contract fixtures/schemas (callee
  dual-accept FIRST, then flip defaults, then remove legacy).
- Wave 3 Rust crate+identity (`s1-gateway` → `gateway`, headers, tests,
  differential oracle green).
- Wave 4 env versioning: default SKIP unless operators request.
- Wave 5 cutover-gated: `BACKEND_URL` → `platform-workspace`, monolith
  removal, frontend rebuild (build-time `NEXT_PUBLIC_*` is the long pole).

DNS/env/consumer impact notes: compose DNS is the wire address — renames move
compose service + env defaults + docs + scripts + Rust defaults + fixtures in
one atomic wave (never piecemeal); `INTERNAL_SERVICE_TOKEN`,
`SERVICE_JWT_SECRET`, health path names, `/v1/*`, `/api/v1/*`,
`/internal/v1/*` contract paths, sidecar/container names, DB tables/revisions,
Qdrant collections, historical reports are MUST-NOT-RENAME (audit §3).

## §6.4 Option comparison summary

| Criterion | A full Rust monolith | **B hybrid (selected)** | C Python-only split |
|---|---|---|---|
| Edge fan-out + p99 | best on paper, unproven with adapters inline | proven where it matters (stateless edge, Valkey-only) | unsolved (PG + generation registry on hot path) |
| Regression risk | highest (adapters + ledger + locks + models in one port) | lowest (each extraction shippable + reversible) | medium (split without edge payoff) |
| Secrets posture | one new vault implementation to audit | one broker host, `credential_ref` only (C-03/C-04 hold) | second secret surface (rejected) |
| Money correctness | re-proven end-to-end | preserved (one committer, MONEY-002; C-08/C-15 hold) | split without seam discipline (C-03/C-04/C-06 violated) |
| Team/toolchain cost | permanent ecosystem tax (every Paddle/torch/laya change re-diverges) | two toolchains only on the request path (ADR-01 consequence) | one toolchain, edge problem kept |
| Evidence fit | contradicts `03` §§2/5 (XL + 3 exceptions + Vertex spike) | matches every `03` row + all C-decisions | contradicts C-03/C-04/C-06 |

## §6.5 Closed gates (no new services)

Proposed-but-rejected for lack of demonstrated gap (default: keep current +
published contract): second event broker (NATS/Kafka — only on a real second
consumer or measured loss); K8s/mesh (only on autoscaling/multi-region need);
gRPC for S1→S3/S4 (only if SLO/codegen needs exceed REST+JSON); database-per-
service / RLS (only on measured noisy-neighbor or demonstrated bypass);
separate worker deployable (workers stay in-process by L7 single-owner rule);
Triton/GPU inference (only on measured sidecar bottleneck). The at-least-once
+ `(request_id, event_id)` consumer-dedupe contract is the interface a future
consumer codes against.

## Validation performed (read-only + target-only fence)

1. `docker-compose.yml` profiles/ports/DNS/`depends_on` read (R-1 cutover):
   no profiles (monolith deleted, `gateway` has no profile); `gateway`
   loopback `:8101` live prod edge + `gateway-python-legacy` loopback `:8103`
   fallback, both `depends_on` platform + runtime healthy; `:8000/:8101/:8102/:8103` + internal-only
   `:6333/:8002/:80/:8003` + `edge/app-data/ml` networks confirmed.
2. Entrypoints read: `gateway_app/main.py:1-21` (edge-only mounts + sweep,
   no schedulers), `runtime_app/main.py:1-11` (Valkey-only lifespan, zero-DB
   target), `platform_app/main.py:1-19` (ownership tags incl. gateway-OWNED
   temp mounts + SEAM routers).
3. Lifespan ownership cross-checked against `TOLLMA_SERVICE_OWNERSHIP.md`
   §2 matrix (sweep: gateway only; relay+ingest+schedulers: platform only).
4. `python3 -c` fence sanity + `git diff --check` on this file (below).
