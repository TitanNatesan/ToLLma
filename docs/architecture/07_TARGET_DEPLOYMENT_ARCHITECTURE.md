# 07 — Target Deployment Architecture (Stage B, APPROVED-TARGET)

Status: **APPROVED-TARGET** — desired end-state. Current behavior: `docker-compose.yml`
(verified 2026-12-13, 14 compose services + landing static export),
`01_CURRENT_IMPLEMENTATION_INVENTORY.md` §3.1/§3.5, `02_DUPLICATION_AND_REDUNDANCY_AUDIT.md`
Level 10 (port map, B132, SHADOW gating). Every section is **APPROVED-TARGET** unless marked
**[C]** (current, verified) or **[M]** (migration-only, deleted at cutover).

Rule: **no new infra, no prod claims, no compose edits now — plan only.**

## 1. Canonical services + loopback ports (TARGET)

All host ports loopback-bound `127.0.0.1` (dev-grade; production cutover NOT AUTHORIZED).
Container ports are fixed `:8000` for every Python deployable + gateway
(**[C+T]** R-1 cutover: the `:8000` double-claim is gone — monolith deleted,
platform-workspace is the sole host holder, no profile gate).

| Service | Image / build | Host port (TARGET) | Container | Profile | Role |
|---|---|---|---|---|---|
| platform-workspace | `backend/Dockerfile` target `dev`, `apps.platform_app.main` | `127.0.0.1:${BACKEND_PORT:-8000}` **[C]** → canonical `:8000` **[T]** | `:8000` | default **[C+T]** | schedulers + outbox-relay + KB-ingest + platform/workspace routers |
| gateway (live prod edge) | `rust/gateway` | `127.0.0.1:${GATEWAY_PORT:-8101}` **[C+T live]** | `:8000` | default, no profile **[C+T]** | prod edge: authenticate→reserve→invoke→settle; Valkey-only, no PG |
| provider-runtime | `backend/Dockerfile` target `dev`, `apps.runtime_app.main` | `127.0.0.1:${RUNTIME_PORT:-8102}` **[C+T]** | `:8000` | default **[C+T]** | `POST /internal/v1/invoke` + `/probe`; zero DB connections **[T]** |
| postgres | `postgres:17@sha256:97fb…` | `127.0.0.1:${POSTGRES_PORT}:5432` **[C+T]** | `:5432` | — | system of record |
| valkey | `valkey:8@sha256:3fbd…` | `127.0.0.1:${VALKEY_PORT}:6379` **[C+T]** | `:6379` | — | cache / locks / stream |
| frontend (compose) | `frontend/Dockerfile` target `dev` | `127.0.0.1:${FRONTEND_PORT}:3000` **[C+T]** | `:3000` | default, no profile **[C+T]** (R-1 cutover: re-pointed at platform-workspace) | fallback UI (day-to-day is host `next dev :3000`) |
| laya | `laya/` build | `127.0.0.1:8001:8001` **[C+T]** | `:8001` | — | guardrail eval; host port is loopback debug affordance only |
| migrate | `backend/Dockerfile` target `dev`, `alembic upgrade heads` | none (one-shot, `restart: "no"`) **[C+T]** | — | — | schema gate; gateway-python-legacy + provider-runtime + platform-workspace + gateway depend on it |
| qdrant | `qdrant:v1.12.4@sha256:241e…` | none **[C+T]** | `:6333` | — | vectors only |
| embd | `embd/` build | none **[C+T]** | `:8002` | — | embedding router |
| tei | `ghcr.io/huggingface/text-embeddings-inference:cpu-1.10.1@sha256:6575…` | none **[C+T]** | `:80` | — | exec behind embd only |
| ocr | `ocr/` build | none **[C+T]** | `:8003` | — | extraction, capability-gated |
| backend (monolith) — DELETED (R-1 COMPLETE) | `backend/Dockerfile` target `dev`, `tollms.main` (deleted) | `127.0.0.1:${BACKEND_PORT}:8000` (released) | `:8000` | no profile — service removed **[C+T deleted]** | deleted; sole `:8000` holder is platform-workspace (§6 R-1 gate green) |
| gateway-python-legacy (fallback) | `backend/Dockerfile` target `dev`, `apps.gateway_app.main` | `127.0.0.1:${GATEWAY_FALLBACK_PORT:-8103}:8000` **[C+T]** | `:8000` | default **[C+T]** | fallback edge through burn-in; then retired (R-4 gate) |
| landing | static export, GitHub Pages | none (not compose) **[C+T]** | — | — | no backend calls |

Port-change summary (R-1 cutover COMPLETE): `:8101` is the live Rust prod edge;
`:8103` is the gateway-python-legacy fallback; `:8102` is provider-runtime;
`:8000` stays platform-workspace (sole holder). Frontend compose pair re-points from
`http://backend:8000` to `http://platform-workspace:8000` (done).

## 2. Networks (TARGET = current, ratified)

**[C+T]** three nets, every service joins only what it needs (verified `docker-compose.yml`):

- `edge` — host-facing entrypoints: frontend, gateways, platform-workspace,
  provider-runtime (+ aliases `gateway-py`, `runtime-py`, `platform-py`).
- `app-data` — postgres / valkey / qdrant + their app clients. Data stores are
  never on `edge`.
- `ml` — embd / tei / ocr / laya + their app clients. Sidecars internal-only
  (no host ports except laya loopback debug).

```mermaid
flowchart LR
    subgraph EDGE["edge"]
        FE["frontend :3000 (T: re-pointed pair)"]
        GW["gateway :8101 (live prod edge)"]
        PW["platform-workspace :8000 (sole holder)"]
        RT["provider-runtime :8102"]
        GF["gateway-python-legacy :8103 (fallback)"]
    end
    subgraph DATA["app-data"]
        PG[("postgres :5432")]
        VK[("valkey :6379")]
        QD["qdrant :6333"]
    end
    subgraph ML["ml"]
        E["embd :8002"] --> T["tei :80"]
        O["ocr :8003"]
        L["laya :8001"]
    end
    GW --> RT & PW
    GF --> RT & PW
    RT --> PW
    PW --> PG & VK & QD
    PW --> E & O & L
```

## 3. Volumes (TARGET = current, ratified)

**[C+T]** named volumes, no changes: `postgres_data` (`/var/lib/postgresql/data`),
`valkey_data` (`/data`, appendonly), `qdrant_data` (`/qdrant/storage`),
`embd_model_cache` (`/models`, TEI mounts `:ro`), `ocr-model-cache` (`/models`),
`laya_model_cache` (`/app/.cache`), `frontend_node_modules`, `frontend_next`.
Backend bind-mounts (`./backend:/app`) and `./docs:/docs:ro` stay dev-only.

## 4. Healthchecks (TARGET = current, ratified)

**[C+T]** per-deployable contracts (NOT unified — ready means different things):

| Service | Probe | Gate role |
|---|---|---|
| postgres | `pg_isready` (3s/3s/5/2s) | `service_healthy` for all app services + migrate |
| valkey | `valkey-cli ping` (5s/3s/5/2s) | `service_healthy` for all app services |
| platform-workspace / gateway-py / runtime | `GET /health/ready` via urllib (10s/3s/5/2s) | mutual `service_healthy` gates |
| gateway **[T]** | `curl -fsS /health/ready` (30s/5s/3/20s) | healthy before taking edge traffic; startup probe gate **[T]** |
| qdrant | `GET /readyz` via bash `/dev/tcp` (10s/3s/5/10s) | steady-state signal only; dependents use `service_started` (boot readiness ≠ liveness) |
| embd / ocr | `GET /ready` (10s/3s/5/10s) | `service_started` only — `/ready` is 503 through model download / until `OCR_CAPABILITY_CONFIRMED=true`; dependents fail closed per-request |
| laya | `GET /ready` (10s/3s/5/120s) | informational; long start period covers checkpoint load |
| frontend | `wget --spider /` (10s/3s/5/60s) | informational; no dependents |

## 5. depends_on incl. migrate gate (TARGET)

**[C+T]** `migrate` (`alembic upgrade heads`, `restart: "no"`, postgres-healthy dep)
gates every schema-touching service via `service_completed_successfully`:
gateway-python-legacy, provider-runtime, platform-workspace, gateway.
**[C+T]** `gateway` keeps the same gate plus `platform-workspace` +
`provider-runtime` healthy (startup probe gate: serve only after both healthy —
cutover keeps the gate, never weakens it).

**[C+T]** python deployables additionally order `service_started` on qdrant/embd/ocr
(boot-order only, never readiness — IF-02). Gateway does NOT join `ml`
(no sidecar access by design). Frontend (no profile) depends on platform-workspace only.

## 6. Profiles retired (R-1 COMPLETE, no profiles remain)

| Profile | **[C]** (pre-cutover) | **[T]** (current) |
|---|---|---|
| (default) | platform-workspace + gateway-python-legacy + provider-runtime + gateway + datastores + sidecars | platform-workspace (sole `:8000`) + **gateway** (`:8101` live) + gateway-python-legacy (`:8103` fallback) + provider-runtime + datastores + sidecars |
| `monolith` | `backend` + `frontend` (opt-in rollback pair) | **deleted (R-1 COMPLETE**: monolith `main.py` deleted, compose service removed, frontend re-pointed at platform-workspace) |
| `rust-gateway` | `gateway-rs` shadow (loopback-only `:8103`, fail-closed on missing `SERVICE_JWT_SECRET`, CI `config` check) | **deleted** — `gateway` runs in default profile as prod edge (`:8101` live, no profile) |

**[C+T]** cutover sequence (R-1 COMPLETE, rename COMPLETE): ① parity gate green
(`differential.rs` byte-compat incl. SSE 3 formats) → ② rename `gateway-rs`→`gateway`
(§7 checklist COMPLETE) → ③ renamed service in default profile (`:8101` live) → ④ retire
gateway-python-legacy to `:8103` fallback (R-4: 1 release shadow with zero P1 divergences) → ⑤ delete
`monolith` profile + monolith deployable (R-1 COMPLETE) → ⑥ remove temp gateway-OWNED mounts
from platform-workspace (R-5).

## 7. Rename `gateway-rs` → `gateway` — DNS / env / consumer impact checklist (COMPLETE)

Rename is **COMPLETE** (compose service `gateway`, container `tollms-gateway`, no profile, `:8101` live). Checklist — all held at landing:

- [x] `docker-compose.yml`: service key `gateway-rs` → `gateway`; `container_name`
      `tollms-gateway-rs` → `tollms-gateway`; profile `rust-gateway` removed (default, no profile).
- [x] DNS: in-network callers use `http://gateway:8000` (verify no hardcoded `gateway-rs` host in `.env`, `transport.py`,
      CI, or frontend config; canonical seams are `PLATFORM_BASE_URL` /
      `WORKSPACE_BASE_URL` / `PROVIDER_RUNTIME_BASE_URL`, unchanged).
- [x] Env: `RUST_GATEWAY_PORT` retired (dead config removed); `GATEWAY_PORT=8101` live, `GATEWAY_FALLBACK_PORT=8103` fallback;
      `SERVICE_JWT_SECRET` still required at boot (fail-closed preserved);
      `INTERNAL_SERVICE_TOKEN`, `VALKEY_*`, upstream URLs unchanged.
- [x] Consumers: external API clients on `:8101`; frontend chat
      wiring re-pinned (stream / reattach / cancel exercised); `analytics-settings` + e2e specs pass.
- [x] CI: `gateway` job (test/clippy/fmt, no profile gate);
      `trust-security` jobs unchanged.
- [x] Observability: dashboards / log queries referencing `tollms-gateway-rs`
      or `:8103 shadow` relabeled; json-file `10m x3` sink unchanged.
- [x] Rollback: rename revert = compose/env change only (never a data migration);
      rollback edge is platform-workspace-era gateway-python-legacy image (`:8103` fallback), NOT a rebuild.

## 8. Single-active-replica policy (TARGET decision, recorded)

- **One replica per stateful writer, enforced by Valkey locks, not by orchestrator:**
  `LOCK_SCHEDULER`, `LOCK_OUTBOX_RELAY`, `LOCK_KB_INGEST`, `LOCK_REPO_SYNC`
  (single-active guards). No horizontal replicas of platform-workspace,
  gateway-python-legacy, or provider-runtime in compose — unanimous singletons.
- Outbox-relay co-located with the writer; crash-between-XADD-and-mark replays —
  consumers dedupe on `(request_id, event_id)`.
- No consumer group / XACK / MINID trimming until a second consumer is demonstrated.
- No Swarm/K8s replicas, no broker, no mesh: rejected (no demonstrated need).

## 9. No new infra · no prod claims · no compose edits now (binding constraints)

- **No new infra:** no K8s, no mesh, no broker (NATS/Kafka), no Triton/GPU, no S3,
  no new sidecars. Pooling fix is code-only (pooled `httpx.AsyncClient`, 50s unary SLO).
- **No prod claims:** compose is dev-grade; production cutover NOT AUTHORIZED in this doc.
- **No compose edits now:** this doc is plan-only. All **[T]**/**[M]** items above land
  as future diffs behind their gates (parity, R-1–R-7, checklists).

## 10. Current vs target vs migration-only (summary)

```mermaid
flowchart TB
    subgraph C["CURRENT [C]"]
        C1["edge :8101 gateway Rust = prod edge live"]
        C2["platform :8000 sole holder + runtime :8102"]
        C3["fallback :8103 gateway-python-legacy"]
        C4["monolith deleted + frontend :3000 re-pointed (R-1 COMPLETE)"]
    end
    subgraph M["MIGRATION-ONLY [M]"]
        M1["differential parity harness"]
        M2["same-process fallbacks (delete at cutover)"]
        M3["temp gateway mounts on platform-workspace"]
        M4["B132 double-claim + SHADOW gating (retired)"]
    end
    subgraph T["TARGET [T]"]
        T1["edge :8101 gateway = prod edge"]
        T2["platform :8000 sole + runtime :8102 (zero-DB)"]
        T3["monolith + shadow profiles deleted (R-1 COMPLETE)"]
        T4["frontend pair re-pointed at platform-workspace:8000 (R-1 COMPLETE)"]
    end
    C1 & C3 --> M1 --> T1
    C4 --> M4 --> T3
    M2 --> T2
    M3 --> T2
```

## Validation performed (read-only + fence sanity)

1. `docker-compose.yml` full read — 13 compose services (monolith deleted) + landing,
   ports (`:8101` live gateway, `:8103` fallback, `:8102` runtime, `:8000` sole platform),
   nets, volumes, healthchecks, `depends_on` + `migrate: service_completed_successfully`,
   no profiles, loopback bindings verified.
2. Port map cross-checked against `01` §3.1 (R-1 cutover: no B132 double-claim, no SHADOW gating).
3. `01` §3.3 B1–B4 + `02` §4.3 C-01/C-02/C-05/C-25 — edge/runtime/relay placement claims grounded.
4. `python3 -c` fence sanity + `git diff --check` on this file (below).
