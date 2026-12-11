# Final Codebase Architecture Audit

- Date: 2026-12-08 · Branch: `rust-dev` · Lane: migration-reports (`general`)
- Method: direct file reads only. No mutating command was run. Facts are marked **VERIFIED** (read from code/compose in this lane) or **UNKNOWN** (not verifiable from files).
- Code wins over prose. Where sources disagree, the conflict is listed in §15 and the code claim stands.
- Companion: `docs/architecture/TOLLMA_TARGET_ARCHITECTURE.md` (target state, ADR-pointed).

## 1. Existing architecture

**VERIFIED** — one Python 3.12 FastAPI codebase, layered `api/ → services/ → models/ + db/ + core/`, deployed as four ASGI entrypoints from one backend image:

| Entrypoint | Module | Role |
|---|---|---|
| Monolith | `backend/src/tollms/main.py` | rollback path, compose profile `monolith` (`docker-compose.yml:21-22`) |
| Edge (S1, Python) | `backend/apps/gateway_app/main.py:91-142` | public `/v1` + in-app gateway/chat |
| Provider runtime (S2) | `backend/apps/runtime_app/main.py:49-88` | invoke/probe only |
| Platform+workspace (S3+S4) | `backend/apps/platform_app/main.py:121-219` | every feature router + 7 internal seams + schedulers |

- Layering and the two request planes (public API-key vs internal session-user) are documented from code in `docs/architecture/audit/CURRENT_BACKEND_ARCHITECTURE.md:14-28`.
- The Rust edge `rust/gateway` (Axum/Tokio/Tower, `rust/gateway/Cargo.toml:5-8`) is a **shadow binary** with a production image (`rust/gateway/Dockerfile`) and a profile-gated compose service `gateway-rs` on loopback `:8103` (`docker-compose.yml:123-151`). It has never served traffic and cutover is unauthorized (`docs/quality/CUTOVER_CHECKLIST.md:3,31-33`); `gateway-python-legacy` still serves production.
- Direction is Proposal B: Rust S1, Python S2/S3/S4, sidecars unchanged (`docs/migration/architecture/ADR/ADR-01.md:7`).

## 2. Existing services

**VERIFIED** from `docker-compose.yml` (14 service definitions; default profile runs 11 including the one-shot `migrate`):

| Service | Lines | Host port | Profile |
|---|---|---|---|
| `postgres` (PG17) | `:2-19` | `127.0.0.1:${POSTGRES_PORT}:5432` | default |
| `valkey` (8, digest-pinned) | `:366-379` | `${VALKEY_PORT}:6379` | default |
| `qdrant` (v1.12.4) | `:224-241` | none | default |
| `embd` | `:243-286` | none | default |
| `tei` (digest-pinned) | `:292-315` | none | default |
| `ocr` | `:317-346` | none | default |
| `laya` | `:348-364` | `127.0.0.1:8001` (debug only) | default |
| `migrate` (one-shot) | `:70-78` | none | default |
| `gateway-python-legacy` | `:80-112` | `${GATEWAY_PORT:-8101}` | default |
| `gateway-rs` (Rust shadow) | `:123-151` | `127.0.0.1:${RUST_GATEWAY_PORT:-8103}` | `rust-gateway` |
| `provider-runtime` | `:153-184` | `${RUNTIME_PORT:-8102}` | default |
| `platform-workspace` | `:186-222` | `${BACKEND_PORT:-8000}` | default |
| `backend` (monolith) | `:21-50` | `${BACKEND_PORT}:8000` | `monolith` |
| `frontend` (Next.js) | `:381-400` | `${FRONTEND_PORT}:3000` | `monolith` |

Service inventory (target vocabulary): **S1 edge** = Rust target / Python legacy live; **S2** = `provider-runtime`; **S3+S4** = `platform-workspace` (one deployable until the ADR-02 split trigger); sidecars `embd`(+`tei`)/`ocr`/`laya`; infrastructure `postgres`/`valkey`/`qdrant` (`ADR-02.md:6`, `ADR-14.md:5,14-18`). The Rust gateway exists only as the profile-gated shadow `gateway-rs`; `gateway-python-legacy` remains the serving edge.

## 3. Actual runtime traffic paths

**VERIFIED topology** (traffic volume is **UNKNOWN**; not observable from files):

```
host Next.js :3000 ──> platform-workspace :8000 (session REST + SSE chat)
SDK / API-key client ─> gateway-python-legacy :8101
                          ├─ /v1/*            (public plane)
                          └─ /api/v1/gateway|chat (in-app chat)
                        ├─> provider-runtime :8102   (invoke/probe; see caveat)
                        └─> platform-workspace :8000 (S3/S4 internal seams)
platform-workspace ─> embd :8002 ─> tei :80
                   ─> ocr :8003
                   ─> laya :8001
platform-workspace ─> postgres / valkey / qdrant
gateway-python-legacy ─> postgres / valkey / qdrant
```

- Router mounts: `backend/apps/gateway_app/main.py:134-137` (health, public, gateway, chat); `backend/apps/platform_app/main.py:162-214`; `backend/apps/runtime_app/main.py:82-83`.
- Cross-process URLs are wired for the Python gateway (`docker-compose.yml:93-95`); platform-workspace deliberately leaves its own platform/workspace URLs unset to avoid a self-call deadlock on the single uvicorn worker (`docker-compose.yml:161-166`).
- Provider HTTP cut is conditional: it activates only when a `credential_ref` is present (`backend/src/tollms/services/clients/provider_runtime.py:86-93`). The broker default is still `LocalCredentialProvider` (`CUTOVER_CHECKLIST.md:33`), so same-process adapter execution remains the default path.
- Frontend: compose UI is superseded by host `next dev :3000` (`docker-compose.yml:59-66`).

## 4. Module inventory

**VERIFIED** summary; full per-module table in `docs/architecture/audit/MODULE_AND_SERVICE_INVENTORY.md:6-90`.

- **Ingress** (A): public/gateway routers, translators, model resolution, key policy, limits, reliability, generation driver, caching (`MODULE_AND_SERVICE_INVENTORY.md:6-22`).
- **Provider runtime** (B): factory/dispatch, 5 adapter families, costing, provider health (`:24-36`).
- **Platform** (C): auth, orgs/RBAC, keys, providers mgmt, models registry, admin, compliance, budgets (`:38-51`).
- **Catalog** (D): model-repository sources/sync/lookup/scheduler (`:53-63`).
- **Workspace+intelligence** (E): conversations, attachments/exports/search, KB, embeddings, memory, agents/tools/MCP, prompts/traces/scores/evals, guardrails, prompt logging (`:65-79`).
- **Cross-cutting** (F): config/crypto/deps, cache, email, observability, jobs, sidecars (`:81-90`).
- **Rust edge modules**: `breaker, config, costing, error, guardrails, idempotency, limits, live, providers, request_context, routes, service_auth, sse, store, translate, upstream` (`rust/gateway/src/lib.rs:23-38`).

## 5. Duplicate implementations

**VERIFIED** (intentional or transitional, each with a source):

1. **Gateway-owned routers mounted twice**: `gateway_app` owns them (`backend/apps/gateway_app/main.py:136-137`) while `platform_app` still mounts `gateway_router`, `chat_router`, `public_gateway_router` as "temporary mount for bootability" (`backend/apps/platform_app/main.py:14-15,43-44,61,173-174,192`).
2. **Health router in all four apps** (`gateway_app/main.py:134`, `platform_app/main.py:162`, `runtime_app/main.py:67-80`, monolith).
3. **Three ledger writers** for the same usage outcome (`ADR-04.md:5`; `docs/quality/architecture/LEDGER_OWNERSHIP.md:7-13`).
4. **Two embedding execution paths** inside `embd` (TEI for compatible text, sentence-transformers otherwise) (`docs/architecture/inference/INFERENCE_ENGINE_ARCHITECTURE.md:21-29,70-92`).
5. **Two APScheduler instances** (jobs + model repository) (`backend/src/tollms/api/lifespan.py:57-63`).
6. **Naming aliases**: canonical deployable names vs legacy `S2/S3/S4_BASE_URL` env names kept for one release (`ADR-15-s4-base-url-rename.md:20-33`).
7. **Rust vs Python edge** is a deliberate parallel implementation, validated by differential vectors (`CUTOVER_CHECKLIST.md:9-13`).

## 6. Unused code

**VERIFIED** dead or unwired surfaces:

| Surface | Evidence |
|---|---|
| Eval worker has no executor | default fails closed `NO_EXECUTOR`: `backend/src/tollms/services/evals/worker.py:122-128`; job wired `services/jobs/scheduler.py:939,1049-1050` |
| Rust staged/unwired surfaces (parity gaps, not defects: `CUTOVER_CHECKLIST.md:29`) | guardrail resolution empty `rust/gateway/src/live.rs:439-442`; org cap `None` `live.rs:298-300`; ledger fan-out only `ApiRequestLogs` `providers.rs:248-263`; media bytes dropped (fingerprint only) `upstream.rs:75-95`, `translate.rs:225-226`; model-entry has no owner scope `live.rs:320-329`; reserve-before-claim `routes.rs:483` vs `:799-814`; cache/reasoning pricing zero `providers.rs:163-198` |
| Monolith + compose frontend | rollback-only profiles (`docker-compose.yml:21-22,342-343`) |
| Documented-but-absent features | virtual keys/fallback chains `CURRENT_BACKEND_ARCHITECTURE.md:30`; public embeddings/audio routes despite adapters `:28` |

Outbox relay and KB ingest worker are no longer unwired: platform-workspace starts both (`backend/src/tollms/api/lifespan.py:75-89`, called from `backend/apps/platform_app/main.py:115`).

## 7. Legacy dependencies

**VERIFIED**:

- `gateway-python-legacy` is the serving edge today; the Rust edge is not deployed (`backend/apps/gateway_app/main.py:1`; `CUTOVER_CHECKLIST.md:3`).
- Monolith `backend` + compose `frontend` remain as a rollback profile and share `BACKEND_PORT` with platform-workspace by design (`docker-compose.yml:52-66`).
- Legacy env aliases `S2_BASE_URL`/`S3_BASE_URL`/`S4_BASE_URL` remain supported for one release (`ADR-15-s4-base-url-rename.md:20-33,41-45`).
- Same-process fallbacks remain the default for provider execution and for platform/workspace routers (`provider_runtime.py:86-93`; `docker-compose.yml:161-166`).
- Ecosystem-bound Python stacks: sentence-transformers/PaddleOCR/PaddlePaddle stay (`INFERENCE_ENGINE_ARCHITECTURE.md:21-29`; `docs/architecture/audit/RUST_VS_PYTHON_ASSESSMENT.md:107`).

## 8. Database ownership

**VERIFIED**:

- One Postgres 17 instance shared by every service (`docker-compose.yml:2-19`); ownership is enforced in the service layer, not by RLS (`CURRENT_BACKEND_ARCHITECTURE.md:44`).
- **100 application tables** are declared by the ORM (`__tablename__` across `backend/src/tollms/models/**` = 100). The readiness report records 101 live tables (`docs/quality/FINAL_RELEASE_READINESS_REPORT.md:78`); the 1-table delta is **UNKNOWN** (the report does not itemize it; `alembic_version` is the plausible unverified candidate).
- Alembic: 20 revision files, single head `db12_index_debt_close` (`backend/alembic/versions/db12_index_debt_close.py:48`; asserted `backend/tests/test_migrations_index_batch.py:72-73`). The head adds 31 indexes (29 missing FK indexes + 2 `security_audit` actor indexes) and drops one redundant `key_routing_configs` index (`db12_index_debt_close.py:1-3,41`).
- Schema-per-service is **target only, not executed**: no `CREATE SCHEMA` / `schema=` in `backend/alembic/**` and no `search_path` in `backend/src/tollms/db/**`; the decision is `ADR-03.md:6`.
- Other stores: Qdrant owns vectors (`docs/architecture/audit/DATABASE_AND_EVENT_OWNERSHIP.md:66`); object bytes are local disk `storage/` `kb://` URIs, no S3 (`CURRENT_BACKEND_ARCHITECTURE.md:44`); Valkey is shared with key-prefix ownership (`DATABASE_AND_EVENT_OWNERSHIP.md:65`).

## 9. Internal communication paths

**VERIFIED**:

- Seven `/internal/v1` seams mounted in platform-workspace: keys, budgets, providers, repository, ledger-append, guardrail-eval, summarize (`backend/apps/platform_app/main.py:208-214`).
- Provider runtime: `POST /internal/v1/invoke` + `/probe` (`backend/apps/runtime_app/main.py:82-83`; contracts `docs/migration/architecture/INTER_SERVICE_CONTRACTS.md:37-75`).
- Credential mint/redeem: Rust broker call `POST /internal/v1/credential-mint` (`rust/gateway/src/live.rs:354-376`); redeem path exists (`backend/apps/runtime_app/credentials.py:114-115`) but HTTP redeem is staged same-process-only (`CUTOVER_CHECKLIST.md:29`).
- Transport is versioned REST+JSON (`ADR-05.md:6`), with `X-Request-ID`, `X-Deadline-Ms`, `X-Service-Name/Version` (`ADR-06.md:6`; `INTER_SERVICE_CONTRACTS.md:27-35`).
- Ledger routing: `api_request_logs` → platform/broker; `request_logs` + `messages` → workspace (`LEDGER_OWNERSHIP.md:9-12`).

## 10. Security boundaries

**VERIFIED**:

- Two auth planes: public API key (SHA-256 lookup, 30s context cache, tombstones) vs session JWT/cookie (`CURRENT_BACKEND_ARCHITECTURE.md:26-28`).
- Internal calls gated by `INTERNAL_SERVICE_TOKEN` or a service JWT minted by the Rust edge (`docker-compose.yml:92,165,198`; `backend/src/tollms/api/internal_auth.py:1-16`); Python verifies the JWT fail-closed (unset credentials ⇒ 503, invalid JWT ⇒ 401), and Rust refuses to boot without `SERVICE_JWT_SECRET` (`rust/gateway/src/main.rs:22-29`).
- Tenant isolation is 404-oracle in application code (`CURRENT_BACKEND_ARCHITECTURE.md:44`), not a DB boundary.
- Secrets: Fernet at rest + KEK envelope (`REGISTRY_OWNERSHIP.md:14`; `FINAL_RELEASE_READINESS_REPORT.md:68-69`).
- Network: host ports loopback-pinned; `embd`/`tei`/`ocr` internal-only; Qdrant has no host port (`docker-compose.yml:11,29,87,121,154,191-193,211-212,316,332,352`).
- Guardrail excerpts are redacted and capped (`INTER_SERVICE_CONTRACTS.md:129`). Credential refs are designed to be opaque/single-use (`ADR-11.md:6`; `INTER_SERVICE_CONTRACTS.md:194-208`), with redeem-plaintext concentration recorded as accepted risk m5 (`FINAL_RELEASE_READINESS_REPORT.md:69`).

## 11. Performance bottlenecks

**VERIFIED** constraints (measured numbers belong to the cited reports; no new numbers claimed):

- One uvicorn worker per deployable: compose commands pass no `--workers` (`docker-compose.yml:88,122,155`).
- Fixed caps: 4g/2cpu per backend deployable (`:33-34,89-90,123-124,156-157`), Qdrant 4g/2cpu (`:196-197`), embd/tei/ocr 2g/2cpu (`:219-220,268-269,289-290`).
- OCR inference is serialized through one Paddle instance and an infer lock (`INFERENCE_ENGINE_ARCHITECTURE.md:122`); MKLDNN is a CPU kernel gap, not a tuning choice (`:124`).
- TEI adds a hop behind embd by design (`INFERENCE_ENGINE_ARCHITECTURE.md:94-101`).
- Shared Postgres and a Valkey hard dependency for correctness paths (`ADR-03.md:6`; `CURRENT_BACKEND_ARCHITECTURE.md:66`).
- In-memory generation registry and prompt-log queue are lost on restart; agent runs are synchronous in-request (`CURRENT_BACKEND_ARCHITECTURE.md:56,66`).
- S3+S4 must stay in one process until split, or self-HTTP deadlocks the single worker (`docker-compose.yml:161-166`).

## 12. Deployment limitations

**VERIFIED**:

- Docker Compose only; no Kubernetes or service mesh (`ADR-10.md:7`).
- The Rust gateway is packaged but not deployed: `rust/gateway/Dockerfile` builds the image and `gateway-rs` is a profile-gated compose service on loopback `:8103` (`docker-compose.yml:123-151`); no cutover has run and `gateway-python-legacy` still serves traffic (`CUTOVER_CHECKLIST.md:3,31-33`). The shadow exposes `/health`, `/health/live`, `/health/ready`, `/health/cache` (`rust/gateway/src/routes.rs:2967-2970`); compose wires no healthcheck for it (`docker-compose.yml:148-151`).
- Outbox relay and KB ingest worker run inside platform-workspace (`backend/src/tollms/api/lifespan.py:75-89`, called from `backend/apps/platform_app/main.py:115`); they are lock-guarded, so deployment stays single-active-replica (crash-recovery dedup, not leader election).
- No production compose overlay is shipped (`FINAL_RELEASE_READINESS_REPORT.md:102-106`).
- Schedulers and background consumers are single-active-replica by policy; locks are crash-recovery dedup, not leader election (`backend/src/tollms/api/lifespan.py:57-63,75-89`).
- Production cutover is **NO-GO**, not authorized (`FINAL_RELEASE_READINESS_REPORT.md:108-113,148-156`; `CUTOVER_CHECKLIST.md:22-33`).

## 13. Recommended target architecture

The recommendation is already decided; this audit only summarizes it and does not re-decide it.

- Proposal B: Rust S1 edge, Python S2/S3/S4, sidecars unchanged (`ADR-01.md:7`).
- S3+S4 as one deployable until the split trigger (`ADR-02.md:6`).
- One Postgres, schema-per-service (`ADR-03.md:6`); ledger via append API + outbox (`ADR-04.md:6`); REST+JSON first (`ADR-05.md:6`); header-based deadline/cancel (`ADR-06.md:6`); Valkey Streams before NATS (`ADR-07.md:6`); deterministic guardrails in S1 (`ADR-08.md:6`); S2 stays Python (`ADR-09.md:6`); no Kubernetes (`ADR-10.md:7`).

Full target topology, lifecycle diagrams, service inventory and delta: `docs/architecture/TOLLMA_TARGET_ARCHITECTURE.md`.

## 14. Migration dependencies

**VERIFIED** order (never first: Rust adapters, K8s, NATS, database-per-service, splitting workspace by language):

1. Contracts + seams (`docs/architecture/audit/MIGRATION_ROADMAP.md:6-12`).
2. S2 extraction (`:14-21`).
3. Rust S1 build (`:23-31`).
4. Ledger + outbox (`:33-40`).
5. S3/S4 physical split when triggered (`:42-49`).
6. Hardening (`:51-53`). Order summary `:55-58`.

Additional hard dependencies:

- Credential delivery ADR-11 is proposed, not implemented (`ADR-11.md:3`); generation lifecycle ADR-12 likewise (`ADR-12.md:3`).
- Naming waves must land atomically, Wave 5 rides the cutover (`docs/quality/architecture/SERVICE_NAMING_AUDIT.md:117-124`).
- Six cutover gates remain open: failure injection at cutover topology, rollback rehearsal, readiness-gate definition, checklist execution, load/latency harness, relay/redeem/Rust packaging (`CUTOVER_CHECKLIST.md:22-30`).

## 15. Risks and rollback requirements

| Risk | Evidence | Rollback / requirement |
|---|---|---|
| Rust edge divergence on the money path | staged gaps §6; parity evidence `CUTOVER_CHECKLIST.md:9-20` | Keep Python S1 serving; rollback = revert cutover, no data migration (`MIGRATION_ROADMAP.md:30,72-74`) |
| Double ledger append during cutover | `MIGRATION_ROADMAP.md:35-40` | One-release dual-write flag, `request_id` dedupe |
| Monolith cannot coexist on :8000 | `docker-compose.yml:52-66` | Stop platform-workspace, then `--profile monolith up backend` |
| Eval worker has no executor | §6 | Must be completed before any scale or event-driven claim; eval worker fails visibly, never fabricates results (`worker.py:17-21`) |
| Schema split is unexecuted | §8; `ADR-03.md:6` | Additive `ALTER SCHEMA` + grants only; reverse grants as rollback (`DATABASE_AND_EVENT_OWNERSHIP.md:69-71`) |
| Prod secrets/cutover not authorized | `FINAL_RELEASE_READINESS_REPORT.md:126-132,148-156` | No prod rotation, no broker flip, no Rust deploy until owner authorization |
| 100 vs 101 table count | §8 | **UNKNOWN** until itemized against the live DB |

## Sources read

`docs/migration/architecture/ADR/ADR-01..15` · `docs/architecture/audit/*.md` (8) · `docs/migration/architecture/INTER_SERVICE_CONTRACTS.md` · `docs/quality/architecture/{LEDGER_OWNERSHIP,REGISTRY_OWNERSHIP,SERVICE_NAMING_AUDIT}.md` · `docs/architecture/inference/INFERENCE_ENGINE_ARCHITECTURE.md` · `docker-compose.yml` · `backend/apps/*/main.py` · `rust/gateway/src/lib.rs` (+ cited Rust modules) · `docs/quality/FINAL_RELEASE_READINESS_REPORT.md` · `docs/quality/CUTOVER_CHECKLIST.md`.
