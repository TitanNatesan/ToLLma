# Service Naming Audit — Part 4 (AUDIT ONLY, no renames performed)

Branch: `rust-dev` · Date: 2026-11-26 · Scope: READ-ONLY inventory.
No renames, edits to tracked files, commits, pushes, or containers were performed to produce this doc.

## 0. Canonical target names (per mission brief)

| Canonical | Meaning | Current aliases it replaces |
|---|---|---|
| `gateway` | Rust edge (Axum) | `s1-gateway` (crate, identity, headers, defaults, logs) |
| `gateway-python-legacy` | Retained Python S1 (`apps.gateway_app`) | `gateway-py`, `tollms-gateway-py` |
| `provider-runtime` | S2 Python (`apps.runtime_app`) | `runtime-py`, `tollms-runtime-py`, `s2-provider-runtime`, `s2` (code/env/defaults) |
| `platform-workspace` | S3+S4 one Python image (`apps.platform_app`); S3=platform partition, S4=workspace partition (logical split, co-hosted) | `platform-py`, `tollms-platform-py`, `s3`/`s4` (code/env/defaults), `platform-workspace-py` (ADR-14 aspirational — already canonical-shaped) |
| `embd` / `ocr` / `laya` | Sidecars — PRESERVE, never rename | — (already canonical) |
| `backend` / `tollms-backend` | Monolith image/service — PRESERVE until cutover removes it | — (do not rename; retire, don't rename) |

Conflict note: ADR-14 (`docs/migration/architecture/ADR/ADR-14.md:5`) already specifies
`gateway-py → gateway-rs`, `runtime-py`, `platform-workspace-py`. That diverges from this mission's
canonical set (`gateway`, `gateway-python-legacy`, `provider-runtime`, `platform-workspace`).
Wave 0 must resolve ADR-14 vs this doc before any rename lands.

## 1. Complete inventory (file:line · current → canonical · blast radius · compat · risk)

### 1A. docker-compose.yml

| # | file:line | current | canonical | blast radius (consumers) | backward-compat requirement | risk |
|---|---|---|---|---|---|---|
| C1 | `docker-compose.yml:20` | service `backend` + `:22` `tollms-backend`; `:25` `${BACKEND_PORT}:8000`; `:246` `BACKEND_URL: http://backend:8000` | PRESERVE (`backend` = monolith until cutover) | frontend SSR (`BACKEND_URL`), `depends_on: backend` (`frontend:249`), all docs/scripts using `backend` | Keep DNS `backend` until cutover; `platform-workspace` reuses `BACKEND_PORT` so frontend needs no change | HIGH if renamed (do not rename — retire at cutover) |
| C2 | `docker-compose.yml:55,57` | service `gateway-py` / `tollms-gateway-py`; `:60` `${GATEWAY_PORT:-8101}`; `:61` `apps.gateway_app.main` | `gateway-python-legacy` / `tollms-gateway-python-legacy` | docs (`MICROSERVICE_DEVELOPMENT.md`), `S2/S3/S4_BASE_URL` defaults pointing at sibling DNS names, operators typing `compose up gateway-py` | Compose DNS name is the wire address (`http://gateway-py:8000` never published, but `S*` defaults reference `runtime-py`/`platform-py` — see C3/C4); rename = simultaneous env-default + docs + script change | MED |
| C3 | `docker-compose.yml:80,82,85` | service `runtime-py` / `tollms-runtime-py`; `${RUNTIME_PORT:-8102}`; `apps.runtime_app.main` | `provider-runtime` / `tollms-provider-runtime` | `S2_BASE_URL` defaults (`:66,:91,:116` → `http://runtime-py:8000`), docs, health URLs `:8102` | Same as C2; host port 8102 stays | MED |
| C4 | `docker-compose.yml:105,107,110-111` | service `platform-py` / `tollms-platform-py`; reuses `${BACKEND_PORT:-8000}`; `apps.platform_app.main` | `platform-workspace` / `tollms-platform-workspace` | `S3/S4_BASE_URL` defaults (`:67-68,:92-93,:117-118` → `http://platform-py:8000`), frontend cutover (no URL change depends on port reuse, not name), docs | Port reuse is the compat mechanism; service DNS rename requires env-default sync | MED |
| C5 | `docker-compose.yml:60,66-68,85,91-93,115-118` | `S2_BASE_URL` default `http://runtime-py:8000`; `S3/S4_BASE_URL` default `http://platform-py:8000` (×3 blocks, 9 lines) | values → `http://provider-runtime:8000`, `http://platform-workspace:8000` (keep `S2/S3/S4_BASE_URL` **var names OR version them — Wave 1 decision**) | `apps/*` credential paths, `services/clients/*`, Rust `Settings` (falls back to `http://s2:8000` etc. when unset — divergent default, see R2) | Old DNS names must keep resolving (compose network aliases) until all three blocks + Rust defaults + docs change atomically | MED |
| C6 | `docker-compose.yml:65,90,115` | `INTERNAL_SERVICE_TOKEN` (×3) | PRESERVE name (shared secret, not service identity) | `runtime_app/auth.py`, `keys/internal.py:269`, Rust `config.rs:66`, all internal callers | Never rename a secret env var without dual-read window; out of scope for identity rename | LOW (do not touch) |
| C7 | `docker-compose.yml:4,132,149,188,214,228,242` | `tollms-postgres/qdrant/embd/ocr/laya/valkey/frontend`, services `postgres/qdrant/embd/ocr/laya/valkey/frontend` | PRESERVE all | entire stack | — | NONE (must not appear in any wave) |

### 1B. backend/Dockerfile + rust builds

| # | file:line | current | canonical | blast radius | compat | risk |
|---|---|---|---|---|---|---|
| D1 | `backend/Dockerfile:32-36` | comments `gateway-py: uvicorn apps.gateway_app.main…`, `runtime-py: …`, `platform-py: …` | `gateway-python-legacy` / `provider-runtime` / `platform-workspace` + same `apps.*` module paths (module paths do NOT rename) | docs parity only (comments) | None — comments | LOW |
| D2 | `rust/s1-gateway/Cargo.toml:6` | crate `s1-gateway` (+ `Cargo.lock` package name; `rust/s1-gateway/target/` build dir) | `gateway` | `rust/s1-gateway/src/live.rs:25,60,86,133,201,291,350,453-462,470-481` (`use s1_gateway::…`), `src/main.rs:9` (`use s1_gateway::`), all test imports, `cargo run --locked -p s1-gateway` invocations in docs (`FINAL_MIGRATION_REPORT.md:40`), CI if added | `cargo pkgid`, lockfile, doc commands, deep-link URLs to `rust/s1-gateway/**` | MED (mechanical but wide: dir + crate + imports + docs + lockfile regenerate) |
| D3 | `rust/s1-gateway/src/config.rs:56` | `SERVICE_IDENTITY` default `s1-gateway/{version}`; `:61-63` `S2_BASE_URL→http://s2:8000`, `S3→http://s3:8000`, `S4→http://s4:8000` | `gateway/{version}`; defaults → `http://provider-runtime:8000`, `http://platform-workspace:8000` ×2 (S3+S4 same value, distinct vars — preserves logical split) | S2/S3/S4 identity allowlists (`test_invoke_rejects_non_s1_identity`), contract fixtures, `X-Service-Name` assertions | Dual-accept window on callee side (`gateway` + `s1-gateway`) before flipping default; env-var rename needs dual-read | HIGH for env vars, MED for identity default |
| D4 | `rust/s1-gateway/src/main.rs:56`, `src/s2.rs:356-357`, `src/ctx.rs:49-56` | log line `"s1-gateway listening"`, `x-service-name` send value `s1-gateway`, `from_headers` identity | `gateway` | log dashboards/alerts matching the string, S2 header allowlist, differential tests | Logs: additive alias, never break parsers silently | LOW (log) / MED (header value — needs callee dual-accept) |

### 1C. backend/apps/* (deployable identity)

| # | file:line | current | canonical | blast radius | compat | risk |
|---|---|---|---|---|---|---|
| A1 | `backend/apps/runtime_app/main.py:29` | `SERVICE_NAME = "s2-provider-runtime"`; `:60,69,75` served in `/health/live|ready` + startup log | `provider-runtime` | S2 contract tests asserting body, operators scraping health, `X-Service-*` ecosystem (Python side sends `s1-gateway`, see A4) | Health body consumers must tolerate value change; recommend dual-publish (`service` + `service_legacy`) for one release OR atomic wave with test updates | LOW-MED |
| A2 | `backend/apps/runtime_app/main.py:31,48` | `SERVICE_VERSION = "0.1.0"`; title `"ToLLma Provider Runtime (S2)"` | version PRESERVE; title → `ToLLma Provider Runtime` (drop `(S2)`) or keep — cosmetic | OpenAPI title snapshots | None | LOW |
| A3 | `backend/apps/gateway_app/main.py:1,89` | docstring `S1 Gateway deployable`, title `f"{project} gateway"` | docstring/title → `gateway-python-legacy` mention; runtime title string is user-visible | docs/OpenAPI snapshots | None (display strings) | LOW |
| A4 | `backend/apps/runtime_app/auth.py:3,23`, `credentials.py:137,140` | reads `INTERNAL_SERVICE_TOKEN`, `S3_BASE_URL` | var names PRESERVE (Wave 1 may alias `S3_BASE_URL`→platform-workspace value; name change deferred) | all Stage-2 HTTP branches (currently unreachable — no base URL set in Stage 1) | Stage-1 fallback never reads them, so rename window is safe until cutover | LOW now / MED at cutover |
| A5 | `backend/apps/{gateway,runtime,platform}_app/` directory + `apps.*.main:app` module paths, compose `command:` (`docker-compose.yml:61,86,111`) | `gateway_app`, `runtime_app`, `platform_app` | DO NOT RENAME module dirs in identity waves (code churn, zero runtime benefit); compose `command:` strings change only if dirs change | every import (`apps.runtime_app.*` in `tests/runtime_contract/*`, routers), Dockerfile comments | Keep — rename cost >> value | HIGH (explicitly deferred; not in any wave) |

### 1D. Rust crate/logs/metrics labels (src inventory)

| # | file:line | current | canonical | blast radius | compat | risk |
|---|---|---|---|---|---|---|
| R1 | `src/ctx.rs:7,129,138,146,150,156`, `src/s2.rs:318,350,357,536,554,564-565`, `src/service_auth.rs:44,46`, `src/live.rs:481,691-692`, `src/config.rs:103`, `tests/api.rs:26,752`, `tests/differential.rs:38,255` | literal `s1-gateway/0.1.0`, `s1-gateway`, `starts_with("s1-")` | `gateway/0.1.0`, `gateway`, `starts_with("gateway")` or exact-match | S2 `service_identity` allowlist (`runtime_app` routers + `test_invoke_rejects_non_s1_identity`), contract fixtures (`docs/migration/contracts/fixtures/*.json`), JSON Schemas (`unified_provider_request.schema.json:238`, `request_context.schema.json:19`) | Fixtures + schemas + both implementations must move atomically; wire value is contractual | MED-HIGH |
| R2 | `src/config.rs:61-63` defaults `http://s2:8000`, `http://s3:8000`, `http://s4:8000` (bare `s2/s3/s4` DNS — NOTE: differs from compose `runtime-py`/`platform-py` DNS) | `http://provider-runtime:8000`, `http://platform-workspace:8000` ×2 | anyone running Rust without env set (dev shadow) | Compose never relies on these defaults (it injects `S*` vars); changing defaults is safe IFF compose values move in same wave | LOW-MED |
| R3 | `src/main.rs:56` tracing `service = %settings.service_identity`, `"s1-gateway listening"`; `src/live.rs:20`, `src/main.rs:5-7`, `src/s2.rs:307` comments naming `S2/S3/S4`, `INTERNAL_SERVICE_TOKEN` | log string → `gateway listening`; comments follow canonical | log-based alerts; comments none | Keep old log string greppable for one release (emit both) | LOW |
| R4 | Metrics/prometheus: NONE FOUND — no prometheus client, no `service` label emission in `rust/s1-gateway/src/*` (only `tracing` fields + `X-Service-Name/Version` headers). No action. | — | — | — | NONE |

### 1E. Env vars (canonical surface)

| # | var | defined | current default → canonical default | consumers | compat | risk |
|---|---|---|---|---|---|---|
| E1 | `GATEWAY_PORT` | `.env.example:35` only (absent from `.env`) | keep name; 8101 stays (host port of `gateway-python-legacy`) | `docker-compose.yml:60`, docs `:10,:92` | Host-port change breaks operator muscle memory + docs; do not change port | LOW (keep) |
| E2 | `RUNTIME_PORT` | `.env.example:36` only | keep name; 8102 stays | `docker-compose.yml:85`, docs | same | LOW (keep) |
| E3 | `S2_BASE_URL` | compose `:66,:91,:116` (+ `MICROSERVICE_DEVELOPMENT.md:113`, `clients/base.py:26-29`, `clients/s2.py:88,193`) | value `http://runtime-py:8000` → `http://provider-runtime:8000`; **name**: keep `S2_BASE_URL` through cutover, alias later (Wave 4, optional) | `services/clients/s2.py`, Rust `Settings.s2_base_url` | Dual-DNS (compose network alias `runtime-py` → new service) covers stragglers | MED |
| E4 | `S3_BASE_URL` / `S4_BASE_URL` | compose `:67-68,:92-93,:117-118` (+ docs `:114-115`, `clients/s3.py:30,42,134`, `clients/s4.py:30,41,77,136,150`, `credentials.py:137`) | values → `http://platform-workspace:8000` (BOTH vars kept — logical S3≠S4 even when co-hosted, per brief) | S3 owner (key-context, spend, ledger `api_request_logs`), S4 owner (model-entry, ledger `request_logs`, guardrail-eval) | Keeping both var names with equal values IS the compat story for the future physical split | MED |
| E5 | `INTERNAL_SERVICE_TOKEN` | compose `:65,:90,:115`, `.env` absent (dev empty), `MICROSERVICE_DEVELOPMENT.md:118-126`, `runtime_app/auth.py:23`, `keys/internal.py:269`, Rust `config.rs:66` | PRESERVE | all internal callers | Secret rotation procedure, not a rename | DO NOT RENAME |
| E6 | `SERVICE_JWT_SECRET` (`rust/s1-gateway/src/main.rs:25-29`), `SPEND_SNAPSHOT_URL` (`live.rs`), `SERVICE_IDENTITY` (`config.rs:56`) | Rust-only | `SERVICE_IDENTITY` default → `gateway/{version}`; other two PRESERVE | startup gate, spend path | `SERVICE_IDENTITY` custom-set deployments override default — only default-flip matters | MED (identity), LOW (others keep) |
| E7 | `BACKEND_URL=http://backend:8000` (compose `:246`, `.env:24`, `.env.example:24`), `BACKEND_PORT` (`.env:31`, `.env.example:31`, compose `:25,:110`), `NEXT_PUBLIC_API_URL` | frontend SSR + browser | PRESERVE until cutover; post-cutover `BACKEND_URL` → `http://platform-workspace:8000` (Wave 5, needs frontend redeploy + SSR env sync) | 8 frontend service modules (`api.ts:59`, `apiKeys.ts:47`, `admin.ts:36`, `budgets.ts:29`, `trust.ts:40`, `guardrails.ts:229`, `complianceApi.ts:25`, `useAdminHealthStream.ts:39`) + tests referencing `BACKEND_URL` | Browser clients cache `NEXT_PUBLIC_API_URL` at build time — needs rebuild, not just env push | HIGH (deferred to cutover wave) |

### 1F. services/clients/* URLs

| # | file:line | current | canonical | blast radius | compat | risk |
|---|---|---|---|---|---|---|
| F1 | `services/clients/base.py:20-21,42-43` | `SERVICE_NAME = "s1-gateway"`, `SERVICE_VERSION = "0.1.0"` → `X-Service-Name/Version` | `gateway` / keep version | every Stage-2 HTTP call (`s2.py:138-141,196-200`, `s3.py:42,170`, `s4.py:41,120,168`), Rust S2 callee allowlist | Callee must dual-accept during migration | MED |
| F2 | `services/clients/s2.py:37,81` | default `service_identity="s1-gateway"` envelope field | `gateway` (or `gateway/{version}` — must match `unified_provider_request.schema.json:238` + fixtures) | S2 invoke allowlist, fixtures `unified_provider_request.{valid,edge}.json` | Schema + fixtures + both impls atomic | MED |
| F3 | `services/clients/{s2,s3,s4}.py` module names + `base_url("s2"/"s3"/"s4")` keys (`s2.py:88,193`; `s3.py:30,42,134,170`; `s4.py:30,41,77,136,150,168`) + `__init__.py:22,24` | `s2/s3/s4` short keys | DO NOT RENAME in identity waves — internal code shorthand, not operator-visible; renaming modules churns every call site for zero runtime effect | all gateway/service call sites | Keep; revisit only if `S*` env vars are versioned (Wave 4) | HIGH churn / LOW value → DEFERRED, not in any wave |
| F4 | `services/clients/s3.py:17-18`, `s4.py:16-18` | `KEY_CONTEXT_PATH`, `LEDGER_APPEND_PATH`, `MODEL_ENTRY_PATH`, `GUARDRAIL_EVAL_PATH` (`/internal/v1/*`) | PRESERVE (contract paths, not service identity) | platform_app internal routers, Rust `live.rs` callers | Path rename = contract break; never bundled with identity rename | MUST NOT RENAME |

### 1G. Health-check names

| # | file:line | current | canonical | blast radius | compat | risk |
|---|---|---|---|---|---|---|
| H1 | compose `:42,:74,:99,:124` (python `GET /health/ready` + PG SELECT 1), `:180` embd `/ready`, `:206` ocr `/ready`, `:220` laya `/health`, `:234` valkey ping; `health/router.py:16-69` (`/health`, `/health/ready`, `/health/cache`) | path names PRESERVE (not identity) | monitoring, compose `depends_on`/`healthcheck`, docs `:92-94` curl lines | Path change breaks probes; identity rename must NOT touch paths | MUST NOT RENAME paths |
| H2 | `runtime_app/main.py:58-71` `/health/live` + `/health/ready` bodies `{"service": "s2-provider-runtime"}`; `health_ready` reports `valkey` | body value → `provider-runtime` (H1 paths unchanged) | `test_invoke_contract.py:182-185` (`test_health_endpoints_need_no_auth_or_db`), docs | Body value change breaks exact-match assertions — update tests atomically (Wave 2) | LOW |
| H3 | Rust `routes.rs:1198-1199` `/health/live`, `/health/ready` (comment `:5`, `:177`) | paths PRESERVE; body identity → `gateway` | shadow-readiness tooling | same as H1 | LOW (body) / MUST NOT (path) |

### 1H. Docs

| # | file:line | current | canonical | blast radius | compat | risk |
|---|---|---|---|---|---|---|
| D-doc1 | `docs/development/MICROSERVICE_DEVELOPMENT.md:5,10-12,24,30,56,85-86,92-95,101-102,107-115,118-126` | `gateway-py/runtime-py/platform-py`, `GATEWAY_PORT/RUNTIME_PORT`, `S*` URLs, service list | full find-replace per wave (table + commands + curl + env blocks) | operators following runbook | Stale doc = failed cutover; docs ship IN the wave, never after | LOW |
| D-doc2 | `docs/migration/{FINAL_MIGRATION_REPORT.md:7,40, stage-1/PYTHON_MICROSERVICE_COMPLETION_REPORT.md:12, final/ORG_VS_RUST_DEV_COMPARISON.md:37,50,55, stage-2/RUST_MIGRATION_REPORT.md:4,22, REQUIREMENT_TRACKER.md:41,49, architecture/INTER_SERVICE_CONTRACTS.md:31, contracts/*.schema.json, contracts/fixtures/*.json}` | `gateway-py`, `rust/s1-gateway`, `s1-gateway/0.1.0`, `S1/S2/S3/S4` role labels | historical reports: ANNOTATE, don't rewrite (append "renamed to X in Part 4 Wave N"); contracts + fixtures + live schemas: RENAME atomically with code (Wave 3) | parity proofs, cross-language tests | Rewriting history destroys audit trail — annotate only | LOW (annotate) / MED (contracts) |
| D-doc3 | `docs/migration/architecture/ADR/ADR-14.md:5` | `gateway-py → gateway-rs`, `runtime-py`, `platform-workspace-py` | SUPERSEDE or AMEND to canonical set before any wave | all waves depend on this decision | ADR amendment is the Wave 0 gate | — (decision, not rename) |
| D-doc4 | `docs/quality/{baseline/DEEP_TESTING_BASELINE.md:18,53, orchestration/*, architecture/audit/*.md}` | `s1-gateway`, `gateway-py/runtime-py/platform-py`, `S1/S2/S3/S4` | Wave-scoped updates (baseline counts + responsibility matrix paths) | quality gates referencing paths | LOW |

### 1I. Tests (paths, fixtures, service identities)

| # | file:line | current | canonical | blast radius | compat | risk |
|---|---|---|---|---|---|---|
| T1 | `backend/tests/runtime_contract/{conftest.py:33,58,139, test_invoke_contract.py:175-177, test_credential_broker.py:56,150, test_no_tables.py:11}` | `TEST_TOKEN`, `"service_identity": "s1-gateway/0.1.0"`, `apps.runtime_app.*` imports, `auth_headers` | identity literals → `gateway/0.1.0`; imports PRESERVE (module dirs don't rename) | S2 gate (contract suite) | Fixture value must match callee allowlist at deploy time — update in same wave as A1/R1 | LOW-MED |
| T2 | `rust/s1-gateway/tests/{api.rs:26,752, differential.rs:38,255}` + vectors `tests/vectors/*.json` | `s1-gateway/0.1.0`, `starts_with("s1-")` | `gateway/0.1.0`, updated prefix assertion | Rust suite (85 tests per baseline) + differential vs Python oracle | Both suites green required pre/post wave | LOW |
| T3 | `backend/tests/test_*.py` gateway-word matches (e.g. `test_reliability_p2b.py`, `test_reasoning.py`, `test_gateway.py`) | `api.gateway.*`, `services.gateway.*`, `public_gateway` module paths, `gateway_supported` catalog flags | PRESERVE — domain vocabulary (`gateway_supported`, gateway adapters), not deployable identity | — | Renaming domain modules is out of scope; would churn 100+ files | MUST NOT RENAME |
| T4 | `frontend/src/services/*.test.ts` (`api.test.ts`, `apiKeys.test.ts`, `budgets.test.ts`, `reliability.test.ts`, `embeddingService.test.ts`) | `BACKEND_URL` / `NEXT_PUBLIC_API_URL` handling | PRESERVE until Wave 5 | SSR resolution | — | DEFERRED |

### 1J. CI workflows

| # | file | current | canonical | blast radius | compat | risk |
|---|---|---|---|---|---|---|
| W-CI | `.github/workflows/{deploy-pages.yml, trust-security.yml}` | NEITHER references compose services, `s1-gateway`, `gateway-py`, `cargo`, or `pytest` (verified 2026-11-26) | no rename needed; ADD canonical names only when CI gains backend/rust jobs | — | New jobs must use canonical names from birth | NONE (no-op) |

## 2. Rename waves (each lands atomically: compose + env + docs + tests together)

- **Wave 0 — Decision (docs-only, zero runtime risk).** Amend ADR-14 (or superseding ADR) to the canonical set; record `S2/S3/S4_BASE_URL` var-name policy (recommendation: KEEP var names, change values — avoids dual-read complexity); record module-dir policy (KEEP `apps/*_app`, `services/clients/s*`, `rust/s1-gateway` dir until Wave 3). Gate: orchestrator approves ADR diff.
- **Wave 1 — Compose + env values + runbook (no code).** C2/C3/C4 service renames + C5 DNS-value updates + E1-E4 `.env.example` + `MICROSERVICE_DEVELOPMENT.md` + `scripts/dev.sh` if it names services + compose network aliases keeping old DNS (`runtime-py`, `platform-py`) for one release. Tests: none (no code change). Rollback: `git revert` + old DNS still resolves.
- **Wave 2 — Python identity strings.** A1/A2/A3 display + health bodies, F1/F2 `SERVICE_NAME`/`service_identity` defaults, T1 contract fixtures, D-doc2 contract fixtures/schemas. Requires callee dual-accept deployed FIRST (accept `s1-gateway` + `gateway`), then flip defaults, then remove legacy accept. H2 bodies updated + assertions synced in same commit.
- **Wave 3 — Rust crate + identity.** D2 crate/dir rename (`s1-gateway` → `gateway`: `Cargo.toml:6`, dir, `use s1_gateway` → `use gateway`, lockfile regen) + D3/D4/R1/R2/R3 identity + headers + T2/Rust tests + D-doc2 contracts + `FINAL_MIGRATION_REPORT` command lines. Heaviest wave; needs both suites green + differential oracle green before merge.
- **Wave 4 (OPTIONAL, deferrable) — Env var versioning.** Only if operators demand it: introduce `PROVIDER_RUNTIME_BASE_URL` / `PLATFORM_WORKSPACE_BASE_URL` (+ split `PLATFORM_BASE_URL`/`WORKSPACE_BASE_URL` for the physical S3/S4 split) with dual-read, then deprecate `S2/S3/S4_BASE_URL`. Recommendation: SKIP — keep `S*` names; they encode the stable logical S3≠S4 split the brief requires.
- **Wave 5 (CUTOVER-GATED, not part of identity work) — Frontend + monolith retirement.** E7 `BACKEND_URL` → `platform-workspace`, C1 `backend` removal, D-doc1 cutover lines. Lands WITH traffic cutover (S1-08), never alone.

## 3. MUST NOT RENAME (hard exclusions)

1. DB tables/columns (`DATABASE_AND_EVENT_OWNERSHIP.md` ownership matrix — S1 never owns S3/S4 tables) and Alembic revisions (`backend/alembic/versions/*`).
2. Public API routes (`/v1/*`, `/api/v1/*`, `/api/v1/gateway/*`, `/api/v1/chat/*`) and `/internal/v1/*` contract paths (F4, `runtime_app/routers/*`, `api/*/internal.py`).
3. Health path names (`/health`, `/health/live`, `/health/ready`, `/health/cache`) — only body `service` values change (H1).
4. `INTERNAL_SERVICE_TOKEN`, `SERVICE_JWT_SECRET`, `SPEND_SNAPSHOT_URL` secret/config names (E5/E6).
5. Sidecars `embd/ocr/laya` + `postgres/valkey/qdrant/frontend` service/container names (C7).
6. Domain vocabulary mistaken for identity: `services/gateway/*`, `api/gateway/*`, `api/public_gateway/*`, `gateway_supported`/`gateway_family`, `apps.*_app` module dirs, `services/clients/s*` module names (T3, A5, F3).
7. Historical migration reports — annotate, don't rewrite (D-doc2).
8. Qdrant collections, object-store `kb://` URIs, storage paths, trace/event names (`usage.recorded`, `key.lifecycle`, …).
9. CI workflows need no change (W-CI no-op).

## 4. Go / No-Go per wave + orchestrator approval gate

| Wave | Go iff | No-Go (block) | Rollback |
|---|---|---|---|
| 0 Decision | ADR amendment merged; canonical set + var policy + module policy recorded | ADR-14 conflict unresolved | n/a (docs) |
| 1 Compose/env/runbook | `compose config` parses; `MICROSERVICE_DEVELOPMENT.md` commands re-executed from doc; old DNS aliases resolve | any of compose+env+docs not in the same commit | revert commit; aliases keep old names working |
| 2 Python identity | S2 contract suite + affected `test_*` green; callee dual-accept verified (`evil/9.9` still 422, `s1-gateway` + `gateway` both 200) | contract fixtures/schemas drift from code | revert; health-body dual-publish covers scrapers |
| 3 Rust crate | `cargo test --locked`, clippy, fmt clean; differential oracle green; `cargo pkgid` = `gateway` | any of 85-test suite red or parity diff | revert; Python S1 still serving (shadow-first) |
| 4 Env versioning | operators explicitly request it; dual-read proven in staging | no request → SKIP (default outcome) | revert; `S*` vars remain authoritative |
| 5 Cutover | S1-08 cutover checklist green; frontend rebuilt with new `BACKEND_URL` | attempted outside cutover | cutover runbook rollback (restart `backend`) |

**Orchestrator approval gate (required before ANY wave lands):** (a) this audit accepted as the rename inventory (any missing `file:line` must be appended first); (b) Wave 0 ADR merged; (c) per-wave Go criteria above evidenced in the wave PR (compose parse output, both test suites, parity diff); (d) explicit orchestrator `GO WAVE <N>` reply. Waves land in order 0→1→2→3; 4 defaults to SKIP; 5 rides the cutover, never solo. No silent renames between waves.

## 5. Residual risks

- Compose-vs-Rust default DNS divergence (`runtime-py`/`platform-py` vs bare `s2/s3/s4` in `config.rs:61-63`) means dev-shadow Rust without env set talks to nonexistent hosts TODAY — Wave 1+3 should converge defaults, not just rename them.
- `.env` (dev local) lacks `GATEWAY_PORT/RUNTIME_PORT/S*` entirely while `.env.example` has them — first `compose up` of new services inherits code defaults; Wave 1 must sync both files.
- `X-Service-Name` allowlist semantics live in three places (Python `runtime_app` routers, Rust `s2.rs:350`, `test_invoke_rejects_non_s1_identity`) — Wave 2 must change all three or introduce a shared allowlist constant.
- Frontend `BACKEND_URL` build-time caching (E7) is the long pole for Wave 5, not a naming problem — plan the rebuild, not the string.
