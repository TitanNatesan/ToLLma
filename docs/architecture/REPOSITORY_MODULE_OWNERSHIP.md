# Repository Module Ownership (index)

Status: canonical ownership index, 2026-12-11 (branch `rust-dev` @ `686603d`).
This file indexes — it does not replace — the two inventories it points to:
service/responsibility detail in
[`SERVICE_OWNERSHIP.md`](SERVICE_OWNERSHIP.md) and table/writer detail in
[`DATA_OWNERSHIP.md`](DATA_OWNERSHIP.md). Schema-split sequencing lives in
[`SCHEMA_SPLIT_PLAN.md`](SCHEMA_SPLIT_PLAN.md) (execution deferred there, §8).
Every row below carries in-tree `file:line` evidence; where a cited source is
stale against the tree, the actual line is quoted and the conflict flagged.

Stale-source note: `SERVICE_OWNERSHIP.md:18` says the Rust gateway is "not in
compose yet". That is stale — `docker-compose.yml:153` defines `gateway-rs`
(profile `rust-gateway`, :154) and `docs/quality/UNIFIED_STATUS_INDEX.md:31`
records the same conflict (C-3). The compose/tree lines below win.

## 1. Ownership table

| Service / module | Responsibility | Entry point (`file:line`) | Public interface | DB ownership (per DATA_OWNERSHIP) | Status |
|---|---|---|---|---|---|
| `platform-workspace` (S3+S4 co-hosted) | Platform + workspace routers, schedulers, outbox relay, KB ingest (`backend/apps/platform_app/main.py:7-10,110-117`) | `backend/apps/platform_app/main.py:131` (`create_app`), `:229` (`app = create_app()`); compose `docker-compose.yml:228`, command `:236` | HTTP API on :8000 (compose `:235`); internal seams mounted at `main.py:73-79` imports / router includes `:218-224` | S3 tables + S4 tables per `DATA_OWNERSHIP.md:31-56`; identity roots `users`/`organizations` in platform partition (`DATA_OWNERSHIP.md:35,112-113`) | active |
| Monolith rollback (`backend` + compose `frontend`) | Whole pre-split app as rollback target; retire-don't-rename (`docs/migration/architecture/ADR/ADR-14.md:14-18`) | `backend/src/tollms/main.py:98` (`create_app`), `:190` (`app = create_app()`); compose `docker-compose.yml:41` | HTTP API :8000 (compose `:50`) | All tables (single `public` schema today; `SCHEMA_SPLIT_PLAN.md:19-26`) | profile-gated (`monolith`, `docker-compose.yml:42`); retirement gated — see §2 |
| S1 `gateway-python-legacy` (`gateway_app`) | Python edge: public provider API + in-app chat; explicitly "Rust gateway not yet serving" (`backend/apps/gateway_app/main.py:1-9`) | `backend/apps/gateway_app/main.py:96` (`create_gateway_app`), `:147` (`app = create_gateway_app()`); compose `docker-compose.yml:108`, command `:116` | `GET /health*`, `/v1/*`, `/api/v1/gateway/*`, `/api/v1/chat/*`, attachments (`main.py:5-9`); routers included `:138-142` | Target: none (Valkey only); today writes ledgers/messages — `DATA_OWNERSHIP.md:23` | active |
| S2 `provider-runtime` (`runtime_app`) | Provider execution only: invoke + probe; "owns no tables" (`backend/apps/runtime_app/main.py:5-10`), Valkey-only lifespan (`:41-48`) | `backend/apps/runtime_app/main.py:51` (`create_app`), `:90` (`app = create_app()`); compose `docker-compose.yml:190`, command `:198` | `POST /internal/v1/invoke` (`backend/apps/runtime_app/routers/invoke.py:47`), `POST /internal/v1/probe` (`backend/apps/runtime_app/routers/probe.py:37`), health (`main.py:69-82`) | None — `DATA_OWNERSHIP.md:29`; one `providers` row read via `LocalCredentialProvider` today | active |
| S3 platform partition (logical, inside `platform-workspace`) | Authn/z, orgs, API keys, budgets, providers/models registry, privacy/legal, ops (`DATA_OWNERSHIP.md:35-40`) | Same `platform_app` entry above; mounts tagged `# platform-OWNED` (`backend/apps/platform_app/main.py:12-18`, e.g. `:35,:50,:57`) | Platform routers + internal seams (`key-context`, `budget-*`, `provider-entry`; `DATA_OWNERSHIP.md:36-38`) | `DATA_OWNERSHIP.md:35-40` (identity/tenancy, keys, budgets, registry, privacy, ops) | active (logical split; ADR-02 trigger open — `SCHEMA_SPLIT_PLAN.md:177-179`) |
| S4 workspace partition (logical, inside `platform-workspace`) | Conversations/generation, ledger `request_logs`, prompt logging, KB/memory, guardrails, evals, agents/tools, model repository (`DATA_OWNERSHIP.md:46-56`) | Same `platform_app` entry above; mounts tagged `# workspace-OWNED` (`backend/apps/platform_app/main.py:14-15`, e.g. `:39-40,:51`) | Workspace routers + internal seams (`ledger-append`, `guardrail-eval`; `DATA_OWNERSHIP.md:47,51`) | `DATA_OWNERSHIP.md:46-56` | active (logical split; gateway-OWNED mounts in this app are temporary bootability mounts, `main.py:16,44-45,62` — mount ≠ ownership) |
| S1 Rust gateway, shadow (`gateway-rs`) | Rust edge gateway; shadow only — "does NOT receive production traffic" (`docker-compose.yml:144-145`) | `rust/gateway/src/main.rs:22` (`main`), `:67` (`routes::app(state)`), `:70` (`axum::serve`); compose `docker-compose.yml:153` | HTTP on container :8000, host loopback 8103 (compose `:161`); routes in `rust/gateway/src/routes.rs` (`main.rs:12-17` wiring) | None direct; Valkey cache port wired at `main.rs:43,54`; ledger via platform seam (target, `DATA_OWNERSHIP.md:23`) | shadow / profile-gated (`rust-gateway`, `docker-compose.yml:154`); bare `up -d` never starts it (`:144-152`) |
| `laya` sidecar | Content-safety guardrail evaluation (`laya/app.py:1-17`) | `laya/app.py:59` (`app = FastAPI(...)`); compose `docker-compose.yml:416` | `GET /health`, `GET /ready`, `POST /evaluate` (`laya/app.py:9-17`) | No PG tables; model cache only (`DATA_OWNERSHIP.md:65`) | active |
| `embd` sidecar + `tei` | Embedding compute. `embd` owns single-active-model lifecycle (`embd/src/embd/api/app.py:7-10`); `tei` is the HF text-embeddings-inference backend image (`docker-compose.yml:348`) reached by embd at `http://tei:80` (`:359-366` comment/command) | `embd/src/embd/api/app.py:25` (`create_embd_app`), `:64` (`app = create_embd_app()`); compose `docker-compose.yml:288` (embd), `:347` (tei) | embd `/v1` data/admin routes behind `INTERNAL_EMBED_TOKEN`; `/health`+`/ready` open (`embd/src/embd/api/app.py:9-10`); TEI `:80/health` (compose healthcheck `docker-compose.yml:371-372`) | No PG tables; model caches (`DATA_OWNERSHIP.md:65`); vectors land in Qdrant via workspace | active |
| `ocr` sidecar | OCR extraction (`ocr/src/ocr/api/app.py:1-11`) | `ocr/src/ocr/api/app.py:35` (`create_ocr_app`), `:48` (`app = create_ocr_app()`); compose `docker-compose.yml:378` | Standalone :8003 (`ocr/src/ocr/api/app.py:5`); `INTERNAL_OCR_TOKEN` Bearer (`:7`); own router included `:44` | No PG tables; model cache (`DATA_OWNERSHIP.md:65`) | active |
| `postgres` | Single Postgres 17 instance for all relational tables (compose `docker-compose.yml:15-16`); target: one instance, schemas `gateway`/`platform`/`workspace` (`docs/migration/architecture/ADR/ADR-03.md:6`, via `DATA_OWNERSHIP.md:8-10`) | Compose service only (`docker-compose.yml:15`); models in `backend/src/tollms/models/*.py` (`DATA_OWNERSHIP.md:4`) | SQL port 5432, loopback-published (compose `:25`) | All tables; today one `public` schema, one role (`SCHEMA_SPLIT_PLAN.md:19-26`) | active |
| `valkey` | Rate windows, spend counters, idempotency, key-context cache, generation buffers (`DATA_OWNERSHIP.md:63`) | Compose service only (`docker-compose.yml:449-450`, image `:450`) | Redis-compatible :6379, loopback (compose `:454`) | No PG tables; ephemeral/TTL state (`DATA_OWNERSHIP.md:63`) | active |
| `qdrant` | Vectors only, per embedding model (`kb_chunks__<model_key>`) (`DATA_OWNERSHIP.md:64`) | Compose service only (`docker-compose.yml:268-269`) | HTTP :6333 (compose service `:268`); transport `services/kb/qdrant_store.py:79` (via `DATA_OWNERSHIP.md:50`) | Vectors only; payload carries ids only, no text/secrets (`DATA_OWNERSHIP.md:64`) | active |

Also in compose but not a service owner: `migrate` (`docker-compose.yml:91-97`,
`alembic upgrade heads`) gates every deployable's boot.

## 2. Monolith retirement gate

Monolith retirement is **not scheduled solo**: ADR-14 Wave 5 (frontend
`BACKEND_URL` + monolith retirement) "rides the traffic cutover, never solo"
(`docs/migration/architecture/ADR/ADR-14.md:31-33`), and each wave needs an
explicit orchestrator `GO WAVE <N>` (`ADR-14.md:33`). EX-01 (production
environment / traffic cutover) is deferred — `docs/quality/UNIFIED_STATUS_INDEX.md:45`
("EX-01/02/04/06 deferred") and
`docs/quality/CODEBASE_OPTIMIZATION_COMPLETION_TRACKER.md:38` ("EX-01/02/06
(no prod env)"). Until that gate clears, `backend` stays profile-gated
rollback (`docker-compose.yml:41-42`) and `gateway-python-legacy` stays the
production Python edge (`backend/apps/gateway_app/main.py:1`).

## 3. UNKNOWNs (recorded, not decided here)

- **`embedding_models` / `provider_catalog` partition**: registry semantics
  say platform, platform-app mounts say workspace — both evidenced, ADRs do
  not resolve it (`DATA_OWNERSHIP.md:173-176`; `SCHEMA_SPLIT_PLAN.md:208-209`;
  `SERVICE_OWNERSHIP.md:165`).
- **`budget_holds` cycle**: `budget_holds.run_id` → `agent_runs.id` is the
  only platform↔workspace cycle (`SCHEMA_SPLIT_PLAN.md:61-66,86-88`); which
  side changes first is a schema-split execution decision, not made here.
- **`notifications` owner conflict**: rows are listed under the S3 identity
  partition yet also written by S4 guardrails (`DATA_OWNERSHIP.md:35,94-95`);
  `SERVICE_OWNERSHIP.md:53` keeps rows with the emitting domain and the read
  API in workspace. No single-owner ruling exists in-tree; do not re-decide
  here (see also `docs/quality/AUTONOMOUS_REQUIREMENT_COMPLETION_TRACKER.md`
  DB-07 row: "notifications owner conflict on record, do not re-decide").

## 4. Pointers (detail lives there, not duplicated here)

- Responsibility matrix + duplicate register D-01…D-12:
  [`SERVICE_OWNERSHIP.md`](SERVICE_OWNERSHIP.md)
- Table-level ownership + cross-domain writers: [`DATA_OWNERSHIP.md`](DATA_OWNERSHIP.md)
- Schema split execution/deferral: [`SCHEMA_SPLIT_PLAN.md`](SCHEMA_SPLIT_PLAN.md)
- Cross-tracker status/conflicts: `docs/quality/UNIFIED_STATUS_INDEX.md`
- Deployment topology decision: `docs/migration/architecture/ADR/ADR-14.md`
