# TOLLMA Comprehensive Codebase Audit

**SHA:** `f4e7debee829c045b2883a06e4acc6bc186c6057` (branch `rust-dev`, tree clean at audit start)
**Date:** 2026-11-29 · **Mode:** strictly read-only (no edits, no commits, no staging, no container/DB mutations)
**Coverage:** 10 audit cells (architecture, Python, Rust, frontend, DB, infra/ports/startup, env vars, duplicates/legacy,
naming/comments, security+reliability+performance+testing) + orchestrator verification greps.
**Graphify:** index refreshed 2026-11-29 (30,704 nodes) but not reachable from cell environments — all dependency
claims below are grep/import-verified, never graph-inferred (see §26).

Severity scale: CRITICAL (immediate security/integrity/availability risk) · HIGH (serious architectural/functional/
security issue) · MEDIUM (maintainability/consistency/performance) · LOW (minor cleanup) · INFORMATIONAL (no defect).
Classes: CONFIRMED_DEFECT · ARCHITECTURE_WEAKNESS · DUPLICATE_IMPLEMENTATION · NAMING_INCONSISTENCY ·
CONFIGURATION_ERROR · INFRASTRUCTURE_RISK · SECURITY_RISK · PERFORMANCE_RISK · MAINTAINABILITY_ISSUE ·
POTENTIAL_IMPROVEMENT · ACCEPTABLE_DESIGN. A CONFIRMED finding was read in code; POTENTIAL states what would confirm it.

---

## 1. Executive Summary

ToLLma is a working polyglot service stack (FastAPI monolith + three split Python deployables, Axum shadow edge,
Next.js UI, 4 sidecars) with a verified 100-table schema, single-head migrations, and broad test coverage — but the
audit finds **one live security exposure, one live cross-service ownership violation, one true live-live duplication,
systematic duplicated business logic, an env layer that cannot be trusted as documented, and a readiness gate that
reports healthy against an empty database**. Nothing observed is unrecoverable; the riskiest items are all gated by
the traffic cutover not having happened yet.

Headline counts (unique finding IDs, verified by grep over ID-tagged bullets): **0 CRITICAL · 15 HIGH · 52 MEDIUM ·
42 LOW · 7 INFORMATIONAL** (116 findings; §20 rolls up the defect-class subset). 1 TRUE_DUPLICATION + 6 intra-Python
consolidation targets (+1 behavioral fail-open/fail-closed polarity duplicate).
4 naming issues (all doc-only). 7 port/startup findings + 3 informational notes (B132 + stale compose URL + 0.0.0.0 bindings + no auto-migrate + blind readiness).
22 env findings (5 HIGH: dead storage var, nowhere JWT secret, OCR double-default, committed e2e credentials, unvalidated internal token). Live dev DB is currently **empty (0 tables)** — the wipe/recovery cycle ran again after the
last verified state, so live-schema comparison was impossible and code-level parity is reported instead.

---

## 2. Audit Scope and Git Baseline

- Baseline `f4e7deb`, clean tree; `org` untouched/read-only. Stack Up (9 live services) at audit start; live dev DB
  found EMPTY during the DB cell (`pg_tables` = 0, no `alembic_version`; `alembic check` → FAILED "not up to date").
  Implication: all schema-vs-metadata claims below are code-level (ORM 100 tables vs migration 61+39=100, names match);
  live behavior on a migrated DB is inferred from code + prior verified runs, not re-observed here.
- Prior audits used as context, re-verified at HEAD, never assumed: naming waves, L-series, acceptance report,
  SERVICE_NAMING_AUDIT, ADR-14. Re-verification held (10/10 naming checks PASS).
- Out of scope for execution (not for observation): secrets values (names only), live provider calls, destructive ops.

## 3. Actual Current Architecture

Single image (`./backend` → `tollms/*` + `apps/*`, `PYTHONPATH=/app:/app/src`) runs four personalities selected by
`uvicorn` command: monolith `tollms.main:app` (profile-gated, retired), `apps.platform_app` (:8000, S3+S4 + temp S1
mounts + 7 internal seam routers), `apps.gateway_app` (:8101, S1 edge), `apps.runtime_app` (:8102, S2 invoke/probe,
owns no tables). Rust `gateway` (Axum 0.8.9, 18 modules, ~8.7k lines) is a shadow edge: full pipeline, zero traffic,
not in compose. Sidecars: embd :8002, ocr :8003 (both internal-only), laya 127.0.0.1:8001, qdrant unexposed,
postgres :5432, valkey :6379, frontend via host `next dev :3000` (compose copy profile-gated with the monolith).
Python gateway is the live edge; Rust mirrors it behind versioned contracts with explicit parity comments.

## 4. Complete Service Inventory

| Service | Port | Purpose | Stack |
|---|---|---|---|
| platform-workspace | 8000 | S3+S4 owner (all product routers + 7 internal seams + all schedulers) | Python 3.12/FastAPI/SQLAlchemy 2/Alembic/APScheduler/httpx |
| gateway-python-legacy | 8101 | S1 edge (`/v1/*`, `/api/v1/gateway,chat/*`) | same image, `apps.gateway_app` |
| provider-runtime | 8102 | S2 invoke/probe, tableless | same image, `apps.runtime_app` |
| backend (monolith) | 8000, profile-gated OFF | retired full app; rollback vehicle; default `CMD` runs migrations | same image, `tollms.main` |
| frontend (compose) | 3000, profile-gated OFF | superseded by host `next dev` | Next.js 16 App Router |
| postgres/valkey/qdrant | 5432/6379/6333-internal | system of record / cache-sessions-locks-streams / vectors | PG17 / Valkey 8 AOF / Qdrant v1.12.4 |
| embd/ocr/laya | 8002/8003/8001-loopback internal | embeddings / OCR / guardrail decisions | FastAPI services, HF/Paddle models |

## 5. Service Ownership and Communication

- **A-01 S2 reads S3/S4's `providers` table live (HIGH, SECURITY_RISK + ARCHITECTURE_WEAKNESS, CONFIRMED).**
  `backend/apps/runtime_app/credentials.py:83-111` (`LocalCredentialProvider.resolve`: `db.get(Provider…)` + decrypt)
  and broker path `:240-248`. Violates "S2 owns no tables" (its own docstring). Read-only + purpose-audited, but
  credential material fate is tied to direct row reads instead of broker redeem. Fix: cut `LocalCredentialProvider`
  at broker CUTOVER + add test asserting no `Provider` session once `S3_BASE_URL` is set. Complexity: medium.
  Validate: S2 contract suite green with broker-only path.
- **A-02 S1 edge dual-served today (MEDIUM, ARCHITECTURE_WEAKNESS, CONFIRMED).** `platform_app/main.py:45-46,63,243-244,262`
  S1-OWNED temp mounts vs `gateway_app` routers; both containers live. Two lifespans serve identical auth/chat surface;
  confusion over which edge traffic hits. Fix: record the S1 traffic owner + removal date for the temp mounts
  (Wave-5 deferred item). Validate: traffic audit + mount removal commit.
- **A-03 Sweep runs in 3 lifespans against shared `messages` (MEDIUM, CONFIRMED code / MEDIUM impact).**
  `services/generation.py:1065-1096` invoked from `main.py:71-72`, `platform_app:95-96`, `gateway_app:46,55-64` (+shutdown
  paths). Restarting one deployable fails in-flight generations owned by another. Idempotent per-row, split-brain in
  effect. Fix: scope sweeps by owner/lease or run in exactly one deployable. Validate: restart-during-traffic test.
- **A-04 Schedulers duplicated but single-running (LOW, LEGACY_COMPATIBILITY, CONFIRMED).** `main.py:74-76` vs
  `platform_app:98-100` (jobs+repo+promptlog+kb). No double-run in prod (one process per deployable; monolith gated).
  Fix: startup assertion refusing monolith+platform against the same DB. Validate: boot test.
- **A-05 Seam topology env-gated with silent same-process fallback (LOW, CONFIRMED).** `transport.py:27-30`,
  `provider_runtime.py:86-88`, `platform.py:30-32`, `workspace.py:30-33`. Unset/wrong URL silently changes consistency
  boundaries. Fix: log effective seam mode (HTTP vs same-process) at startup; no behavior change. Validate: boot log.
- **A-06 Rust shadow edge staged gaps (INFORMATIONAL).** `live.rs:437-443` guardrail `policies()=vec![]` (pre-guardrail
  never fires in prod while post-guardrail is computed+discarded — asymmetric if cutover precedes wiring);
  `live.rs:48-58` spend fallback over-deny; `/health/ready` always 200 vs Python PG-gated (intentional, dashboard
  semantics differ); `SERVICE_JWT_SECRET` required. Fix: cutover checklist items (guardrail wiring, spend URL,
  readiness semantics). Validate: pre-cutover non-empty-policies test (expected-fail until wired).
- **A-07 Ledger split across owners (LOW, CONFIRMED wiring).** `api_request_logs` = S3 vs `request_logs` (+prompt_logs/
  scores/spans) = S4; `live.rs:406-410` routes by target. Fix: contract-test the target→owner routing on both edges;
  keep `api_log_row` key shape (renames land as NULL downstream). Validate: routing tests green.

## 6. Duplicate and Legacy Implementation Analysis

- **DUP-01 Monolith `main.py` vs `platform_app/main.py` — TRUE_DUPLICATION (MEDIUM).** Verbatim minus mount comments;
  both live (8 test files import `tollms.main.app`; compose default CMD is the monolith). Authoritative: `platform_app`.
  Retire only at cutover: flip Dockerfile CMD, repoint 8 test imports, delete `main.py`, prove boot-parity first.
  Deleting early = outage of the default CMD path. (Rollback vehicle until then.)
- **DUP-02 Python↔Rust fail-closed/fail-open polarity delta (MEDIUM, INTENTIONAL_PARALLEL_IMPLEMENTATION with teeth).**
  Rust 503+refund on ledger failure / broker-missing / unreadable-spend vs Python fail-open (idempotency on Valkey
  outage, best-effort usage). Deliberate hardening, but runbooks assuming "Valkey down = degrade" break silently at
  cutover. Fix now: cross-edge polarity test per path (the single most valuable next test). Risk if rushed: MEDIUM.
- **DUP-03 Token estimation ×4 (MEDIUM, DUPLICATE_IMPLEMENTATION, CONFIRMED).**
  `api/gateway/service.py:101-102`, `api/public_gateway/service.py:289-290`, `services/generation.py:288-289`
  (byte-identical `max(1, len(text)//4)`), `services/kb/chunking.py:36`. One heuristic, four drift sites (plus Rust's
  bytes-vs-chars variant RS-01). Fix: single `estimate_tokens` owner (services-level), all call sites delegate.
- **DUP-04 Org-membership helpers ×7 (MEDIUM, DUPLICATE_IMPLEMENTATION, CONFIRMED).** `_member_org_ids` in
  agents/prompts/kb/embedding_models, `_active_org_ids` in providers/guardrails×2 — same query, `list` vs `set`,
  no shared owner (`orgs/common/guards._member_org` exists but is consumed via private import, so it can't serve as
  contract). Fix: one public membership API; ban private cross-domain imports. Validate: permission-matrix suite.
- **DUP-05 Pricing/costing ×3 lanes (HIGH, DUPLICATE_IMPLEMENTATION, CONFIRMED).** `conversations/service.py:39-44`
  `calc_cost` (raw arithmetic) vs `gateway/costing.py:82` engine vs `cost_estimator.py` (493 lines, media tables);
  authoritative number per path is indeterminable from code. Fix: engine owns terminal math; estimator owns
  pre-flight tables and delegates; delete `calc_cost`. Validate: costing parity + invoice reconciliation tests.
- **DUP-06 Analytics ×3 (MEDIUM, DUPLICATE_IMPLEMENTATION, CONFIRMED).** `analytics/*` vs `analytics_api/*` vs
  `keys/analytics.py`; 2 range contracts, 2 preset vocabularies, 3 digest schemes + legacy-alias table papering the
  seam. Fix: one range contract + one preset vocabulary; consolidate digest. Validate: analytics golden tests.
- **DUP-07 Gateway pair shared parts (MEDIUM, DUPLICATE_IMPLEMENTATION, CONFIRMED).** `api/gateway` (2,558 LOC) vs
  `api/public_gateway` (2,154 LOC) duplicate costing, guardrail-text, usage reconcile, SSE streaming behind a "never
  creates conversations" docstring. Fix: extract shared costing/guardrail/streaming helpers; keep thin surfaces.
  Validate: chat + public e2e suites.
- **DUP-08 Model registries ×3 + providers/keys splits (MEDIUM, DUPLICATE_IMPLEMENTATION, CONFIRMED structure).**
  `models` vs `model_repository` vs `provider_catalog` vs `canonical_model` vs `embedding_models` (14 `supports_*`
  bools vs `capabilities` JSONB vs `raw_source_payload`; nullable-string join key, not FK); providers/keys
  three-file splits with delegating wrappers. Fix: designate canonical per question (catalog for capabilities,
  repository for provenance), FK the join key, collapse sidecars. Validate: model-resolution trace per path.
- Shared/kept (not dupes): `cost_estimator` vs engine (estimate-before vs settle-after, delegates — SHARED);
  limits/budgets/key_policy layers (domain vs enforcement vs fallback); auth layers per trust boundary; seam clients
  1:1 to contract sections; `services/gateway` adapters+factory+dispatch moved verbatim into runtime wiring at
  cutover (declared future move, never a fork). Compat shims (`core/deps`, `core/security`, GlassToaster alias)
  all have live importers — keep. `models/internal.py` GET /model-entry: DEFINED, ZERO importers/mounts —
  dead seam, superseded by `repository/internal.py` model-entry (LOW cleanup).
- Never-consolidate-across-languages: translators/costing/idempotency/breaker/cache/SSE Rust ports are
  parity-required; consolidate only third copies *within* Python (none found).

## 7. Repository Structure and Module Analysis

- **PY-01 Two service layers + lateral `api→api` imports (HIGH, ARCHITECTURE_WEAKNESS, CONFIRMED).** `api/*/service.py`
  imports siblings laterally: gateway→conversations+attachments+models+providers (`gateway/service.py:26,43-44,55-56`),
  tools→agents+orgs-guards+agent_runs (incl. **private** names, `tools/service.py:200,265,335,358`),
  `conversations/router.py:93` deferred-imports gateway (documented bidirectional cycle — CONFIRMED by construction),
  plus messages/kb/prompts/privacy/incidents/guardrails/agent_runs/embedding_models laterals (file:line in §5 of
  cell report). Fix: `api→services` only; move shared rules into `services/*` engines (the `memory_expiry` pattern).
  Validate: import-graph test banning `api→api` (except via services), cycle-free `python -c` import probe.
- **PY-02 God modules (HIGH aggregate, CONFIRMED by LOC+symbol count).** gateway 2,558 (~70 defs), public_gateway
  2,154, kb 1,181, generation 1,110, guardrails 1,063, conversations 910 + compaction 941, agents/executor 902,
  analytics 883, agents 859, auth 834, keys 759, providers 758, scheduler 604, sync 581, eval worker 570, limits 670.
  Fix: split top-4 first along the seams the files already contain (chat orchestration vs billing vs streaming).
- **PY-03 Nonstandard module layout (MEDIUM, CONFIRMED).** 19 files outside `router/service/schemas`: 7× `internal.py`
  (seam transports — legitimate, keep), `keys/{routing,analytics}`, `prompt_logging/{records(588 LOC),settings}`,
  `conversations/compaction.py` (941), `kb/purge.py`, `search/groups.py`, `providers/organization_service.py`,
  `orgs/common/*`. Plus orgs-11-subdomains vs flat-keys/providers two decompositions, and `/api/v1/analytics` vs
  `/api/analytics` route prefix drift. Fix: document-or-align per file; unify prefix at next versioned API change.
- **PY-04 Upward dependency `core→services` (MEDIUM, CONFIRMED).** `core/sessions.py:18-20` imports cache+observability;
  auth foundation cannot load without Valkey client code. Fix: invert (engines depend on core primitives).
  Note: `api→models` direct ORM imports (~30 files) contradict the written rule but match the built architecture
  (`api/*/service.py` IS the service layer) — fix the rule text, not the code.
- **PY-05 Testability seams (MEDIUM, CONFIRMED).** Module-global patch surfaces (`find_for_model`, `set_summarizer`),
  per-call-site sync/async bridges (`_run_isolated`, `call_sync`), `services/jobs` 10-job scheduler + `sync.py`
  581-line merge as single units. Fix: constructor injection for new code; split scheduler by domain when touched.
- **PY-06 `main.py` entrypoint overload (MEDIUM, CONFIRMED).** Lifespan×5 subsystems + shutdown sweep + JWT decode +
  2 inline middlewares in 257 LOC. Fix: extract `core/middleware.py` + `core/lifespan.py`.
- Positive control: `services/` never imports `tollms.api` (grep-clean); `memory_expiry` engine pattern is the model.

## 8. Naming and Comment Quality Audit

- 10/10 prior renames VERIFIED holding at HEAD (services, crate, clients trio, L-series, dual-accept, guards).
- **NM-01 DETAILED_FUNCTIONAL_REQUIREMENTS paths stale (LOW, CONFIRMED).** `docs/quality/specifications/DETAILED_FUNCTIONAL_REQUIREMENTS.md:11,179-1337` (23 lines): `rust/s1-gateway/…` paths, nonexistent `src/ctx.rs` (:1008/1011/1029/1296), `platform-py` (:1314). Live freeze-candidate spec; evidence paths must resolve. Fix: mechanical sed to `rust/gateway/…`, `request_context.rs`, `platform-workspace`.
- **NM-02 Traceability matrix convention stale (LOW, CONFIRMED).** `REQUIREMENT_TRACEABILITY_MATRIX.md:6`: "relative to `rust/s1-gateway/tests/`" (dir gone). Fix: `rust/gateway/tests/`.
- **NM-03 Test-catalog convention + stale service (LOW, CONFIRMED).** `MASTER_TEST_CASE_CATALOG.md:6,349`: convention path + `platform-py` sharing `${BACKEND_PORT}` (service is now `platform-workspace`). Fix: same mechanical sed.
- **NM-04 Boundary-case evidence unverifiable (LOW, CONFIRMED).** `BOUNDARY_AND_WORST_CASES.md:57,90`: `` `rust/live.rs:46` `` + `` `ctx.rs:104` `` (wrong dir and filename; real: `rust/gateway/src/live.rs`, `rust/gateway/src/request_context.rs`) and stale `platform-py`. Fix: correct paths (verify line numbers post-fix).
- New-code naming: zero `s1_client`-style / `mod s2` / bare-generic leftovers; `new_*` hits are English, not staging.
- Legitimate, KEEP: `S1–S4`/STAGE1-SEAM seam vocabulary + ownership comments, stage enums, `s1_*/s2_contract` suite dirs,
  `S1-04` req IDs, DSR "stage 1", `ZWN_*`-style bounded terms, `v1`/`e2e`/vendor names, `useIntelligenceMutations`
  (kept-by-decision), `setLeftSidebar`, annotate-only history, intentional compat strings (DNS aliases, `s1-` accept,
  legacy health keys/bytes log line — each with a removal order).

## 9. Docker Infrastructure Audit

- Full per-service table verified (image/command/volumes/healthcheck/restart/limits/profiles for all 11 + shadow Rust).
- **INF-01 Collision persists across profiles (MEDIUM, INFRASTRUCTURE_RISK, CONFIRMED).** `backend` vs
  `platform-workspace` both map host 8000 (compose:27 vs 129); `--profile monolith up` alongside platform fails.
  Documented (B132 + banner). Fix options: keep + runbook (current) or `MONOLITH_PORT` override. No action required now.
- **INF-02 Compose `BACKEND_URL=http://backend:8000` stale (MEDIUM, CONFIGURATION_ERROR, CONFIRMED).** compose:272
  (+`.env:24`) names the retired monolith DNS; a compose-UI boot would target it, not `platform-workspace:8000`.
  Fix: retarget to `http://platform-workspace:8000`. Risk: only affects compose-UI path (host dev uses NEXT_PUBLIC).
- **INF-03 0.0.0.0 Postgres/Valkey (LOW, CONFIRMED).** compose:11,253 live `0.0.0.0:5432/6379`. Fix: `127.0.0.1:` prefix
  like laya:243, or document. (Gateway 8101/8102/8000 intentionally public.)
- **INF-04 Stage-1 services don't gate on embd/ocr (LOW, CONFIRMED).** Only monolith did (compose:33-38 vs 80-82/109-111).
  First embeddings/OCR calls race sidecar warmup (fail-closed 503s, client-retried). Fix: add `embd/ocr: started` deps
  or document intentional decoupling.
- **INF-05 Qdrant healthcheck NONE (LOW, CONFIRMED).** compose:169-170 documents why (no curl/python in image). Keep
  unexposed; max available is `service_started`.
- **INF-06 Laya ephemeral cache + liveness-only probe (INFORMATIONAL).** No volume (model redownloads per recreate);
  `/health` green before model ready (backend LAYA_TIMEOUT_MS=5000 tolerates). Fix if startup cost matters.
- **INF-07 Auth posture asymmetric-but-coherent (INFORMATIONAL).** embd/ocr bearer-gated; S3 mint fail-closed 503;
  runtime invoke/probe best-effort dev-open; laya+qdrant unauthenticated-but-unexposed. No finding.
- **INF-08 Rust not in compose (INFORMATIONAL).** Cutover needs new service + ports + env; no action now.

## 10. Port and Networking Audit

| Host | Container | Bound | Services | Status |
|---|---|---|---|---|
| 5432 | postgres:5432 | 0.0.0.0 | postgres | live |
| 6379 | valkey:6379 | 0.0.0.0 | valkey | live |
| 8000 | platform-workspace:8000 | 0.0.0.0 | platform-workspace | live (monolith collides if started) |
| 8101/8102 | gateway-legacy/runtime :8000 | 0.0.0.0 | both | live |
| 127.0.0.1:8001 | laya:8001 | loopback | laya | live, correct |
| — | qdrant:6333, embd:8002, ocr:8003 | compose-DNS only | internal | live, correct |
| 3000 | frontend:3000 | 0.0.0.0 | frontend (profile-gated OFF) | not running by design |

No duplicate host bindings in the bare-up set; app-config ports match compose (verified). Frontend compose image would
bake `NEXT_PUBLIC_API_URL` at build time from run-time env — latent prod-build staleness (see ENV-20).

## 11. Service Startup and Dependency Ordering

- Graph: postgres/valkey(healthy) ← {backend, gateway-legacy, provider-runtime, platform-workspace}; qdrant/embd/ocr
  `started`-only deps from monolith; roots (qdrant/embd/ocr/laya/valkey) have no deps; no cycles; frontend→backend
  (same profile, skipped together — OK).
- **START-01 No migration gate anywhere (MEDIUM, INFRASTRUCTURE_RISK, CONFIRMED).** Lifespans open sessions and sweep
  immediately; only the monolith image CMD runs `alembic upgrade heads`; all three Stage-1 commands are bare uvicorn.
  Fresh boot = `UndefinedTable` tracebacks (handled since 79965ef guards, but catalog sync still waits +6h and the
  DB stays empty until manual migrate). Fix: runbook step (current) and/or startup schema check with clear FATAL.
- **START-02 Readiness is liveness, not readiness (MEDIUM, CONFIRMED).** `/health/ready` = `SELECT 1` (never 503s on
  missing tables — empty DB reports healthy); runtime ready reports Valkey only; laya probes `/health` not readiness;
  Rust always-200 by design (no DB). Impact: orchestrator sees green on a dead-backend. Fix: readiness asserts
  `alembic_version == head` (+ seed catalog non-empty for platform).
- Startup/shutdown drains correctly (promptlog stop, schedulers shutdown, sweep RUNNING→FAILED); 10s stop budget is
  tight but workable; `wait=False` can drop in-flight jobs (accepted, documented).

## 12. Complete Environment Variable Inventory

Legend: source `example|env|compose|docker|code|test|ci`; exposure `server-only|browser|internal`; validation
`pydantic|fail-closed|none`. Secret values never inspected. Full variable table (condensed — one line per variable;
grouped; see cell report for per-var consumer file:line):

**Runtime/project:** PROJECT_NAME, PROJECT_DESCRIPTION, ENVIRONMENT, DEBUG (default `true` — nothing enforces false
in prod, nothing meaningful reads it), API_V1_PREFIX, LOG_LEVEL (free string).
**Frontend/URL:** FRONTEND_HOST (defined, zero consumers), FRONTEND_PORT (compose-only), NEXT_PUBLIC_APP_NAME/_DESCRIPTION
(defined, zero consumers — and browser-inlined if ever read), NEXT_PUBLIC_API_URL (build-time inlined; rebuild needed
to change), BACKEND_URL (server-side; precedence BACKEND_URL ?? NEXT_PUBLIC undocumented outside code comment),
FRONTEND_URL (emails/redirects), BACKEND_HOST (write-only — uvicorn hardcodes 0.0.0.0), BACKEND_PORT (host-map only;
does NOT change container :8000), GATEWAY_PORT/RUNTIME_PORT (absent from `.env`; compose `:-` defaults apply),
S2/S3/S4_BASE_URL (names kept per ADR-14; compose DNS defaults; py-unset = fallback vs rust-unset = DNS default —
divergent "unset" semantics; platform-workspace deliberately unsets S3/S4), INTERNAL_SERVICE_TOKEN (empty default,
per-request 503, never a startup gate).
**Secrets:** SECRET_KEY + JWT_SECRET (required, present-checked, over-broadcast via env_file to 6 containers),
GOOGLE_* (fail-closed 503 documented), SMTP_* (unset = dev outbox), SERVICE_JWT_SECRET (rust-fatal, defined NOWHERE),
AUTH_RATE_LIMIT_*/LOGIN_* (example-only, code defaults save it), TRUSTED_PROXIES (commented example, hand-added).
Settings-only knobs with no env name at all: ACCESS_TOKEN_MINUTES, REFRESH/S_ESSION lifetimes, SESSION_MAX_PER_USER,
VERIFICATION_RESEND cooldown, PASSWORD_RESET_*, SMTP_USE_TLS, MAX_UPLOAD_MB (11 vars, used-never-documented).
**Data:** POSTGRES_* (required, correct; over-broad env_file), VALKEY_HOST/PORT/PASSWORD/DB (localhost defaults vs
compose DNS — works only because .env is mounted; VALKEY_URL rust-only undocumented), CACHE_ENABLED (py bool vs rust
`!= "0"` case-insensitive — `"False"`/`"no"` disagree across services), QDRANT_URL, BIND_ADDR/SERVICE_IDENTITY/
DEFAULT_DEADLINE_MS/EVALUATOR_TIMEOUT_MS/SPEND_SNAPSHOT_URL (rust-only, undocumented, silent `unwrap_or` fallbacks).
STORAGE: LOCAL_STORAGE_PATH (dead — real knob STORAGE_DIR in neither file), TOLLMS_KB_STORE (raw getenv, unvalidated),
GEOIP_DB_PATH (checked at use). KB/PDF tunables (KB_MAX_*, PDF_RASTER_*, raw `int()` → crash → 500, no startup
validation; clamping only on raster). Laya: 9 own LAYA_* knobs UNWIRED (no env_file/environment on the service —
always compiled defaults; silent-fallback parsers hide typos) + HF_HUB_CACHE/OFFLINE baked. Embd: 13-var passthrough,
strict fail-closed config (best-validated surface); EMBD_URL legacy fallback + EMBD_MODEL_DTYPE commented-but-live
(dtype-knob precedence unclear); HF_TOKEN correctly absent. OCR: OCR_BASE_URL/OCR_URL duplicate with disagreeing
defaults (backend `http://ocr:8003` vs ocr own `http://localhost:8003`); OCR_MODEL read twice with divergent defaults
(`pp-ocrv5-mobile` vs `qwen-vl-ocr`); OCR_ENABLE_MKLDNN/CPU_THREADS undocumented; capability gate correctly fail-closed.
Build-only Dockerfile ENVs correct. Test-only: PYTEST_CURRENT_TEST, TOLLMS_TEST_DB, VALKEY_DB=15 forced override,
TOLLMS_LIVE_* gates, provider keys for live probes, LIVE_EMAIL/LIVE_PASSWORD/LIVE_OPENAI_KEY/LIVE_IMAGE +
BRANCH_FLOW_*/SHARE_FLOW_* live-e2e vars.
**Service matrix:** `env_file:[.env]` injects all ~53 `.env` names into every listed container (over-broad: PG/JWT/SMTP/
INTERNAL secrets reach embd/ocr/frontend/postgres which never read them); laya gets nothing; rust gets nothing
(not composed); frontend compose gets BACKEND_URL pointing at the retired monolith.

- **ENV-01 LOCAL_STORAGE_PATH dead / STORAGE_DIR undocumented (HIGH, CONFIGURATION_ERROR, CONFIRMED).** Documented var
  silently ignored (`extra="ignore"`); real knob invisible. Fix: document STORAGE_DIR, remove or alias the dead name.
- **ENV-02 SERVICE_JWT_SECRET defined nowhere (HIGH, CONFIRMED).** Rust refuses to start without it; no repo path to
  provide it. Fix: add to `.env.example` + compose wiring at cutover (not before — unused secret today).
- **ENV-03 OCR_MODEL double-read divergent defaults (HIGH, CONFIRMED).** `defaults.py:18` vs `:19`. Fix: single reader.
- **ENV-04 Committed e2e credential defaults (HIGH, CONFIRMED presence; validity unverified — do NOT probe).**
  Real-looking email + password + absolute `/home/ond/...` path in `frontend/e2e/live-*.spec.ts`, `api-keys-*.spec.ts`.
  Fix: purge to placeholders + rotate the credential (assume compromised), add gitleaks rule for password-shaped defaults.
- **ENV-05 INTERNAL_SERVICE_TOKEN empty-by-default (HIGH, CONFIRMED).** Per-request 503 cascade instead of boot gate
  (asymmetric with SERVICE_JWT_SECRET's bail). Fix: fail-closed startup check when set-empty in prod profile.
- **ENV-06 Laya 9 knobs unwired (MEDIUM, CONFIRMED).** No env_file/environment; compiled defaults always; silent parsers.
  Fix: wire env_file + explicit environment, strict parsing.
- **ENV-07 Legacy URL pairs duplicated (MEDIUM, CONFIRMED).** EMBD_URL/OCR_URL fallbacks correct-in-code, docs-only;
  OCR cross-wire default disagreement. Fix: document precedence + align ocr default to compose DNS.
- **ENV-08 `.env` is not the source of truth (MEDIUM, CONFIRMED).** 26 example-only names missing; compose `:-` masks it.
  Fix: sync `.env` or bless `example`+compose as canonical and say so.
- **ENV-09/10 Undocumented knobs (MEDIUM, CONFIRMED).** 11 Settings + 7 rust-only names reachable only by reading code.
  Fix: document in `.env.example` (commented where optional).
- **ENV-11 BACKEND_PORT/HOST misleading (MEDIUM, CONFIRMED).** Fix: comment the host-map-only semantics; drop BACKEND_HOST.
- **ENV-12 Dead FRONTEND_HOST + NEXT_PUBLIC_APP_* (MEDIUM, CONFIRMED zero consumers).** Fix: delete; audit NEXT_PUBLIC_ additions (browser-inline).
- **ENV-13 KB/PDF raw-int tunables (MEDIUM, CONFIRMED).** Fix: move into Settings with startup validation.
- **ENV-14 Commented-but-live (LOW).** TRUSTED_PROXIES, EMBD_MODEL_DTYPE. Fix: uncomment-with-default or mark retired.
- **ENV-15 CACHE_ENABLED parser split (LOW, CONFIRMED).** Fix: one documented truth table.
- **ENV-16 Stage-name leakage (LOW, INFORMATIONAL as observation).** S2/S3/S4 + legacy `s1-gateway` log line (removal scheduled).
- **ENV-17 DEBUG default true (LOW).** Fix: default false + document.
- **ENV-18 Unvalidated enums/silent fallbacks (LOW).** JWT_ALGORITHM free string; rust deadline/evaluator `unwrap_or`.
  Fix: Literal types / range checks.
- **ENV-19 env_file over-broad (LOW).** Fix: scope explicit `environment:` like the stage-1 services.
- **ENV-20 NEXT_PUBLIC build staleness (LOW).** Fix: build-arg wiring or doc note for compose frontend.
- **ENV-21 HF offline/volume (LOW).** Fix: cache volume + doc note (Dockerfile self-documents).

## 13. Database and Data Ownership Audit

- Baseline: single head `1cc5e1d21232`, linear 15-file chain; ORM 100 tables == migration 61+39=100 by name (code-level;
  live DB empty at audit time — 0 tables, no `alembic_version` — so live comparison impossible; see DB-01).
- **DB-01 Empty live DB + blind readiness (HIGH, INFRASTRUCTURE_RISK, CONFIRMED).** pg/valkey/platform/gateway all Up
  (healthy) with 0 tables; `/health/ready` is `SELECT 1` liveness. First real query fails, not boot (lifespan guards
  added 2026-11-29 now skip cleanly instead of tracebacks). Fix: readiness asserts `alembic_version == head`
  (+ catalog non-empty for platform); keep manual migrate as the runbook step.
- **DB-02 Missing index `agent_runs(agent_id)` (MEDIUM, PERFORMANCE_RISK, CONFIRMED).** `agents.py:244` indexes skip the
  FK; `agents/service.py:641` filters exactly on it (+status), ordered by created_at. Fix: `(agent_id, created_at)` or
  `(agent_id, status, created_at)`. Validate: EXPLAIN on populated DB.
- **DB-03 `budget_holds.run_id` bare UUID, no FK/index (MEDIUM, CONFIRMED).** Noted since P4 (`budgets.py:88`,
  `routing_rel13:12,105`); P4 landed, FK never added. Orphan holds on agent_run delete. Fix: FK + index (+ backfill
  orphan check). Validate: constraint violation test.
- **DB-04 Migration data-loss surface (HIGH, CONFIRMED).** Silent upgrade DELETEs (`kb_phase4:131-134`,
  `memory_p6b_widen_checks:48`, `325e07fea96b:54`); downgrade drops incl. **16 secrets tables** (`agents_p5`,
  irreversible — no re-upload path unlike KB docs), 6 memory, 7 prompts, 5 routing incl. durable `budget_holds`,
  4 kb_phase4, outbox `1cc5e1d21232:54-58` (unstaged events lost — money safe via ledger-source, informational events
  not), BYOK columns (`embd_owner_scope:57-71`), capability flags (`c986:108-110` — user overrides discarded),
  worker retry state (`262c5b5bc23a:33-34` — resets to 0 → duplicate-execution risk). Fix: count-and-log + backup step
  before destructive migrations; never drop secrets without export path. Validate: dry-run row counts.
- **DB-05 Multi-commit money boundaries (MEDIUM, CONFIRMED).** holds/settle/refund/purge each commit alone
  (`budgets/holds.py:64,130,161,191,220`); outbox never-commits-alone by design but `append_best_effort` commits after
  the engine (`outbox/append.py:77-90`); relay `xadd→commit` crash duplicates informational events (money types saved
  by partial UQ). Generation COMPLETED can commit without its prompt_log (separate commits). Fix: single-txn settle
  where feasible; document the informational-duplicate window. Validate: crash-injection test.
- **DB-06 Downgrade gaps (MEDIUM, CONFIRMED).** `c41d7e2a9b03` SUMMARY enum `pass` (PG can't drop labels — chain stops
  being reversible, documented); `memory_p6b` restores CHECKs with no data path for new values (fails loud, no resolve
  steps — unlike `325`/`07`). Fix: resolve steps in migration docstrings.
- **DB-07 No CONCURRENTLY + heavy single-txn DDL (MEDIUM, POTENTIAL for prod).** Zero hits repo-wide; `38aa765cebc8`
  rewrites `messages` (window UPDATE + backfills + NOT NULL + FKs + UQ + 4 indexes) in one txn; `c986` jsonb full scans;
  `325` backfill + UQ rebuild. Fine on empty dev; blocks hot tables in prod. Fix: CONCURRENTLY + batched backfills
  for future heavy migrations. Validate: lock-time measurement on staging-size data.
- **DB-08 Exports N+1 (MEDIUM, PERFORMANCE_RISK, CONFIRMED).** `exports/service.py:77-80` per-conversation
  `list_messages` (get + select each) × up to 200. Fix: single messages query for the conversation set.
  (Analytics `c.messages` N+1 REFUTED — aggregated SQL DTOs, verified. `asyncio.gather` unbounded fan-out REFUTED —
  zero hits in kb/gateway.)
- **DB-09 Soft-delete inconsistency (MEDIUM, CONFIRMED list).** ~40/100 tables without mixin/tombstone across three
  patterns (none / status-state-machines / two-phase purge marks); purge/retention/sweepers must handle each
  separately — missed pattern = retained PII or dangling Qdrant points (embeddings live in Qdrant, DB row is a pointer).
  Fix: per-table retention matrix doc; sweep coverage test per pattern.
- **DB-10 Duplicate/redundant structures (MEDIUM, CONFIRMED existence; canonical TBD).** 5 registries
  (models/model_repository/provider_catalog/canonical_model/embedding_models — nullable-string join key, not FK);
  4 log pipelines (request_logs/api_request_logs/prompt_logs/scores + spans/traces); search index (denormalized
  provider/model names drift on rename) vs kb+Qdrant; messages/versions/runs triplets. Fix: designate canonical per
  question (ties to DUP-08); FK the join key. Validate: runtime resolution trace per path.
- **DB-11 Missing/wrong FKs (MEDIUM, CONFIRMED).** `conversation_search_index.provider_id/model_id` bare UUIDs, no FK,
  no relationship (orphans + stale denormalized names); `BudgetHold.run_id` (+ bare `api_key` relationship, no
  back-populates); `PromptVersion.agent_version_id` FK without index (low traffic today — watch);
  `AgentApproval.step_id` no dedicated index (executor filters by it — watch on approval-heavy loads); default-lazy
  collections without `selectinload` at definition (5 call sites opt in; any new loop reintroduces N+1 — no violating
  loop found today).
- Hygiene (LOW): prefix-redundant indexes (`ix_*_user` shadowed by `(user_id, created_at)`); `uq_users_google_id`
  unconditional vs live-only peers; hand-rolled `security_audit` delete cols; autogenerated FK names in
  `embd_owner_scope` (docstring admits it).

## 14. Backend Architecture Findings

Consolidated: PY-01 lateral imports + documented gateway↔conversations cycle (HIGH); PY-02 god modules (HIGH);
PY-03 convention violations — 19 non-trio files, orgs-vs-flat split, prefix drift (MEDIUM); PY-04 `core→services`
upward dep + rule-text mismatch (MEDIUM — fix the rule text to match the built architecture); PY-05 testability seams
(MEDIUM); PY-06 `main.py` overload (MEDIUM); DUP-03..08 consolidation targets (HIGH for costing/authz truth,
MEDIUM for the rest); plus `main.py` JWT decode + inline middlewares (fold into PY-06).

## 15. Rust Architecture Findings

- **RS-01 Bytes-vs-chars estimate (LOW, CONFIRMED).** `routes.rs:232-234` uses byte `len()` where the Python oracle uses code points; docstring claims parity. Fix: `chars().count()`.
- **RS-02 `is_expired` string compare (LOW, CONFIRMED latent).** `providers.rs:118-128` assumes single timestamp representation. Fix: parse-compare datetimes (or document the single-format precondition).
- **RS-03 Health-probe fan-out, cold-start latency (MEDIUM, CONFIRMED).** `routes.rs:154-177`: fresh client per probe, three sequential 2s probes, 6s worst case exactly when probes matter. Fix: share one client, `tokio::join!` the probes.
- **RS-04 SSE unbounded buffer + no concurrency limit (MEDIUM, CONFIRMED).** `upstream.rs:449-468` grows `String` without cap + O(n²) rechunk; no `ConcurrencyLimit`/semaphore anywhere in `src/`. Fix: frame-size cap + per-route concurrency bound.
- **RS-05 `live.rs` in binary, integration-untestable (LOW, CONFIRMED).** Cutover-critical `HttpPorts` only reachable via `cargo test --bin`. Fix: move `live` into the lib (feature-gated if desired).
- **RS-06 `Ports` supertrait bundle (LOW, CONFIRMED).** `routes.rs:47-73` fuses 7 traits; every handler needs all seven. Fix: per-handler generic bounds.
- **RS-07 `OnceLock` literal-regex inits on request path (INFORMATIONAL, CONFIRMED negligible).** `idempotency.rs:27`, `guardrails.rs:39`; literals unit-tested. Optional: same `filter_map` treatment as neighboring scanners.
- **RS-08 Dead `since` param (LOW, CONFIRMED).** Computed at `routes.rs:378-383`, ignored by both port impls. Fix: use it (snapshot scope) or delete.
- **RS-09 One-line aliases / single-impl traits (LOW, CONFIRMED).** `idempotency::canonical`, `costing::pricing_pin` pair, `RemoteEval`, `DefaultEntry`, uncalled `replay_response`. Fix: inline or delete with test updates.
- **RS-10 `Prepared.history_text` fill-site + ledger-target dup (LOW, CONFIRMED).** Caller-filled field (`routes.rs:224,795`) any future caller silently misses; routing rule duplicated in `live.rs:406-410` vs five call sites. Fix: fill inside `enforce`; `LedgerTarget` enum next to the port.
- **RS-11 Silent downgrade fallbacks (LOW, CONFIRMED).** `upstream.rs:377` empty-body → generic classification with no trace; `live.rs:337-338` malformed catalog → fallback without `warn!`. Fix: one `tracing::warn!` each.
- Staged gaps documented, not defects: `policies()=vec![]`, org-budget `None`, remote-eval stub (tracker-gated). No unsafe/`unwrap` panics on request paths (verified).

## 16. Frontend Architecture Findings

- **FE-01 Dual chart stacks (HIGH, CONFIRMED).** `app/admin/components/` (recharts) vs `components/charts/` (hand-rolled SVG), mixed in single files with two tooltip/legend/a11y behaviors. Fix: consolidate on one stack.
- **FE-02 Triplicated KPI/section shells (HIGH, CONFIRMED).** `KpiCard` ×2 (~90% identical), `SectionCard` ×4 (one composes shared `SectionHeader`, one's bespoke). Fix: one wrapped component each.
- **FE-03 Refresh-retry copied into 5 services + canonical (HIGH, CONFIRMED).** Any semantics change must land 6×. Fix: single `withRefresh(path, init)` helper in `api.ts`.
- **FE-04 Money/date formatters split (MEDIUM, CONFIRMED).** Canonical `lib/format.ts` vs `lib/utils.ts` money set + `StatusPill` local date fns (local-time vs UTC `"—"` on the same screen). Fix: migrate StatusPill onto `lib/format` (keep `fmtUntil` if unique).
- **FE-05 Services import zustand stores (MEDIUM, CONFIRMED layering violation).** `services/api.ts:51-52` pulls `useAuthStore`/`useChatKeyStore`; chat-key mutation inside fetch helpers forces store setup for tests/reuse. Fix: pass `keyId` at call sites.
- **FE-06 Fragmented state (MEDIUM, CONFIRMED).** Two conversation-list queries with opposite policies (`useChat.ts:17` vs `:26` with `staleTime:0` + refetch-on-focus), separate invalidation paths; UI chrome persisted in `chat` store. Fix: single query policy + split persisted UI chrome from domain state.
- **FE-07 Dead CostCard/UsageCard (LOW, CONFIRMED zero importers).** Importers = barrel only. Fix: wire in or delete + drop barrel exports.
- **FE-08 No error/loading boundaries on 14 data routes (MEDIUM, CONFIRMED).** `analytics/`, `api-keys/`, `providers/`, `settings/`, `organizations/`, `notifications/`, `prompt-logs/`, `guardrails/`, `legal/`, `trust/`, `share/`, `verify/`, `health/`, `docs/` lack both (heaviest pages handle states inline, but a render throw has no boundary). Fix: add at minimum `error.tsx` on data routes.
- **FE-09 `"use client"` on pure/doc files (LOW, CONFIRMED).** `thinkBlocks.ts`, `reasoning.ts`, five static docs pages. Fix: server components or isolate interactive nav.
- **FE-10 ai-elements vs app duplicates (LOW, CONFIRMED).** message/reasoning/citation/tool/source primitives re-implemented per surface instead of composing ai-elements. Fix: one layer per primitive.
- **FE-11 Range/select duplication (LOW, CONFIRMED).** `RangePicker` vs api-keys `RangeSelector` (two vocabularies + custom-date impls); `SelectField` vs `ui/Select`; badge visual duplication. Fix: unify on shared picker/select/base.
- **FE-12 Silent `.catch(()=>{})` on user mutations (MEDIUM, CONFIRMED).** `ChatWorkspace.tsx` rename/title/active-generation/cancel/key-recovery paths swallow failures (title silently keeps stale value); infrastructure `api.ts` swallows stay. Fix: route user mutations through `toastApiError`.
- **FE-13 Toast inconsistency (LOW, CONFIRMED).** `toastApiError`/`notify` vs raw `toast.error` with hand strings (+ one raw-object toast). Fix: all API failures through `toastApiError`/`parseApiError`.
- **FE-14 Missing labels (LOW, CONFIRMED).** `SearchModal.tsx:61`, `SidebarConversations.tsx:46` placeholder-only inputs; `ResponseMarkdown.tsx:701` unlabeled disabled inputs. Fix: explicit `aria-label`s.

## 17. Security Findings

- **SEC-01 Internal seams exposed unauthenticated on public :8000 (HIGH, SECURITY_RISK, CONFIRMED).** All 7
  `internal_router`s mounted in `platform_app/main.py:278-284` (public port); `GET /internal/v1/key-context`
  (`keys/internal.py:127-150`) has no mint check (file defers auth: "same-process callers only"). Monolith and gateway
  apps do NOT mount them (verified). Mitigations: 404-oracle, no secret material, UUID key IDs. Fix: require mint
  token on all internal routes (fail-closed like `:269-276`) or serve them from an internal-only app/port. Validate:
  negative-auth test per internal route (401 without token, 200 with). Complexity: low. Risk of fix: callers are
  same-process today — gate must not break in-process calls (check Authorization passthrough).
- **SEC-02 `models/internal.py` dead seam (LOW).** Zero importers/mounts; superseded by `repository/internal.py`
  model-entry. Fix: delete file (verify no lazy/dynamic import first — grep clean incl. `__import__`).
- **SEC-03 Auth-ladder gaps need per-endpoint sign-off (MEDIUM).** 7 routers on `get_current_user`: auth/* (intentional,
  verified reachable-while-unverified paths), catalog reads (open to any authed user — confirm catalog is meant public
  to members), legal `my_acceptances/reaccept_required` (own-record reads — likely fine), settings mixed
  (some endpoints `require_active_user`, some not — confirm), repository reads (confirm). Fix: annotate each as
  public-by-design or upgrade. Validate: endpoint×ladder matrix test.
- **SEC-04 No KEK rotation (MEDIUM).** Fernet `InvalidToken` bricks all creds on SECRET_KEY change (no versioning,
  no dual-decrypt). Fix: key-version column + dual-decrypt window + rotation runbook. Validate: rotate-in-staging test.
- **SEC-05 CORS local-widening (LOW).** `allow_credentials` + `*` methods/headers safe only under exact-origin list;
  a prod deploy left at `environment=local` widens trust. Fix: fail-closed on unknown environment.
- **SEC-06 Transcription error-log reflection (LOW).** `r.text[:200]` may echo attacker-influenced content into logs.
  Fix: hash/length instead of content.
- **SEC-07 Provider flood guard is spend-bounded, not rate-bounded (LOW).** Gateway `/v1/*` needs valid key; abuse
  bounded by budget/quota, no per-key RPM. Share-link paths intentionally unthrottled (unguessable token). Fix if
  abuse observed: per-key RPM on edge authed routes.
- **SEC-08 Zip/XXE bomb caps (MEDIUM, POTENTIAL).** docx/xlsx/pptx via zipfile+ET; decompression-ratio guard and
  post-inflate caps not verified in this sweep. Confirm by reading extractors for size caps post-inflate; add caps.
- **SEC-09 Org catalog list membership leak (MEDIUM, POTENTIAL).** `list_providers` returns org providers to any ACTIVE
  member (`providers/service.py:108-134`) while mutations need `Providers.*`. Confirm whether reads should require
  `Providers.Read`; if yes, gate + negative test.
- **SEC-10 Retention purge byte-deletion (LOW, POTENTIAL).** Verify purge deletes DB rows + storage bytes + Qdrant
  points (not just marks); verify security-audit 400d-hot rule has an enforcing job.
- **SEC-11 Share-link unthrottled views (LOW, ACCEPTABLE_DESIGN).** Intentional; unguessable 24B token.
- **SEC-12 Documented accepted risks (INFORMATIONAL).** DNS-rebinding TOCTOU (provider path lacks DNS pin),
  Valkey-down fail-open idempotency, breaker per-process state, scheduler `wait=False` drops.

## 18. Reliability, Error Handling and Performance Findings

- **REL-01 SSE stream socket has no client timeout (MEDIUM, CONFIRMED).** `provider_runtime.py:195` `timeout=None`;
  `deadline_ms` rides the envelope but nothing applies it. Hung provider = hung connection. Fix: apply deadline as
  client timeout. Validate: hung-upstream abort test.
- **REL-02 Branch-copy two-commit window (MEDIUM, POTENTIAL).** `messages/service.py:364-500` flush→commit, index,
  second commit. Crash between = branch without search index. Confirm via code re-read + add compensating reindex.
- **REL-03 Health always-200 Rust readiness split (LOW).** Dashboard semantics differ from Python PG-gate by design
  (no DB). Fix: document; ensure cutover runbook doesn't treat them interchangeably.
- **REL-04 Shutdown sweep 10s budget (LOW).** Tight vs `stop_grace_period` default; workable. Fix: raise grace or
  shorten sweep window explicitly.
- **REL-05 Lifespan guards hold (positive — §25).** 79965ef + regression test verified present.
- **PERF-01 Exports N+1 (MEDIUM, CONFIRMED).** `exports/service.py:77-80` × up to 200 conversations. Fix: single
  messages query for the set. Validate: query-count test.
- **PERF-02 Hot paths uncached + decrypt-per-row (MEDIUM, CONFIRMED).** `effective_permissions` 3 queries, explicitly
  uncached, called per `_require_perm`; `masked_credentials` Fernet-decrypts per row. Fix: short-TTL cache with
  invalidation on grant change; decrypt once per request. Validate: per-request query-count test.
- **PERF-03 Missing `agent_runs.agent_id` index (MEDIUM, CONFIRMED §DB-02).** Same fix/validation.
- **PERF-04 Serialization waste (LOW, POTENTIAL).** `invoke_envelope` deep-copies incl. `data_b64` media per call.
  Confirm with payload-size profile on image-heavy chat; then avoid copies on the internal path.
- **PERF-05 Refuted suspicions (recorded, not findings).** Analytics `most_active` operates on aggregated SQL DTOs
  (no lazy load — verified `analytics/service.py:660-684`); `asyncio.gather` unbounded fan-out: zero hits in kb/gateway.
- **PERF-06 Pinned-DNS global lock (INFORMATIONAL).** Documented tradeoff; flag before raising tool concurrency.

## 19. Testing and Quality Assurance Gaps

- **T-01 Live-only suites skip without infra (MEDIUM).** OCR/embeddings/Qdrant/RAG-local live tests green-by-skip in CI;
  provider/OCR/vector branches unverified per run. Fix: nightly live-gated job where creds exist; else mark coverage gap.
- **T-02 Stage-2 HTTP paths unreached (MEDIUM).** `S2_BASE_URL` unset → same-process fallback always; contract-shape
  tests exist but SSE transport + `internal_post` failure polarities have no live coverage. Fix: staging topology with
  base URLs set (dual-run contract suite).
- **T-03 Flaky-prone patterns (LOW).** Timing sleeps, ordering assumptions, live-inference assertions; no quarantine
  policy found. Fix: `retries: 0` already for Playwright (good); add pytest quarantine markers + rerun policy doc.
- **T-04 Cutover contract tests missing (MEDIUM).** Ledger-failure polarity per path, cross-edge replay-shape,
  non-empty-policies gate, dual-accept removal. Fix: write before traffic moves (single most valuable: polarity).
- **T-05 Sweep/lifespan regression coverage exists (positive).** `test_lifespan_schema_guard.py` verified present.

## 20. Confirmed Defects (defect-class rollup; MEDIUM and above)

| ID | Defect | Severity |
|---|---|---|
| Internal seams unauthenticated on public port (SEC-01) | unauthenticated KeyContext/ledger/spend reads on :8000 | HIGH |
| Committed e2e credential-shaped defaults (ENV-04) | secret-shaped data in git history | HIGH |
| `OCR_MODEL` double-read divergent defaults (ENV-03) | same-name/different-default config | HIGH |
| Dead `LOCAL_STORAGE_PATH` documented, real knob invisible (ENV-01) | silent misconfiguration | HIGH |
| `SERVICE_JWT_SECRET` defined nowhere (ENV-02) | Rust edge unbootable from repo env | HIGH |
| `INTERNAL_SERVICE_TOKEN` unvalidated (ENV-05) | prod misconfig → cascading 503s, never boot error | HIGH |
| Empty-DB boot blindness (DB-01) | healthy-green on 0 tables; first query fails | HIGH |
| Migration data-loss surface (DB-04) | silent DELETEs; secrets-table drops irreversible | HIGH |
| S2 providers-table reads (A-01) | cross-service ownership violation, live | HIGH |
| Pricing/authz duplicated truth (DUP-05, DUP-04-part) | indeterminable authority for money + membership | HIGH |
| `budget_holds.run_id` orphanable (DB-03) | no FK/index; orphan holds | MEDIUM |
| Multi-commit money boundaries (DB-05) | completed-without-log windows; info duplicates | MEDIUM |
| CSC prefix/route drift (PY-03 part) | undiscoverable API surface drift | MEDIUM |
| God-module merge/test surface (PY-02) | review/test granularity | MEDIUM |
| Exports N+1, hot-path decrypts, missing agent index (PERF-01/02/03) | latency at scale | MEDIUM |
| SSE no-timeout + unbounded buffer (REL-01, RS-04) | hung connections; memory growth | MEDIUM |
| Health-probe fan-out at cold start (RS-03) | readiness timeout risk | MEDIUM |
| Branch-copy two-commit (REL-02 POTENTIAL) | branch without index | MEDIUM |
| Zip/XXE caps unverified (SEC-08 POTENTIAL) | archive bomb surface | MEDIUM |
| Org catalog list scoping (SEC-09 POTENTIAL) | membership info leak | MEDIUM |
| Zip/XXE, catalog scoping, branch-copy: confirm-or-close within one pass (evidence steps in findings). | | MEDIUM |

## 21. Recommended Architecture and Structure

- **Services:** keep 4-identity split (canonical names landed); retire S1 temp mounts + monolith at cutover atomically;
  serve internal seams from an internal-only app/port (fixes SEC-01 structurally); add readiness migration-gate.
- **Backend:** collapse `api→api` laterals into `services/*` engines; split gateway pair around shared costing/guardrail/
  streaming core; single pricing + membership owners; invert `core→services`; extract `main.py` middleware/lifespan.
- **Rust:** move `live.rs` into lib (testable cutover path); per-handler trait bounds; `join!` health probes + shared
  client; bounded SSE buffer + concurrency cap; `chars().count()` + parse-compare datetime; dual-publish nothing new.
- **Frontend:** one chart stack, one KPI/section set, one `withRefresh`, one `format.ts` (+ StatusPill migration),
  services stop importing stores, split persisted UI chrome from domain store, single conversation-list query policy,
  error/loading boundaries on data routes, one layer per ai-element primitive.
- **Env:** `.env.example` as the documented source of truth (sync `.env`, document the 11+7 undocumented, wire laya,
  single URL pair per backend, align OCR defaults, purge dead vars, validate at startup, scope `env_file`).
- **DB:** FK+index the orphans, single-txn settle where feasible, count-and-log destructive migrations, FK the
  registry join key, readiness asserts head, per-table retention matrix.

## 22. Prioritized Roadmap

**P0 — do first (security/config integrity, small):** SEC-01 gate internal routes (low); ENV-04 purge+rotate e2e creds
(small); ENV-03 single OCR_MODEL reader (small); ENV-01 document STORAGE_DIR/remove dead var (trivial); ENV-02 wire
SERVICE_JWT_SECRET docs (trivial, cutover-gated use); ENV-05 startup validation for INTERNAL_SERVICE_TOKEN (small);
DB-01 readiness migration-gate (small). Evidence: negative-auth tests, grep-zero, boot-against-empty-DB green.
**P1 — architectural correctness (medium):** DUP-05 costing owner + DUP-04 membership owner (medium); PY-01 lateral-import
ban + first moves (medium); A-01 broker-cutover test + S2 read removal plan (medium); DB-03 FK (small, needs orphan audit);
DB-05 single-txn settle (medium); A-02/A-03 owner-scoped sweeps + temp-mount removal date (small); RS-03/RS-04 bounds
(small); REL-01 deadline-as-timeout (small); FE-01/02/03 consolidation (medium-large); FE-12 toast routing (small).
**P2 — structural/maintainability (large or deferred):** PY-02 god-module splits; PY-03 layout alignment; DUP-06/07/08
consolidation; FE-05/06 state work; DB-09 retention matrix; DB-07 CONCURRENTLY policy for future heavies; NM-01..04 doc sed.
**P3 — optional:** INF-06 volume/probe; ENV-14..21 hygiene; FE-09..14 polish; RS-08..12 micro-simplifications; N1/N5/N7/N8
doc rules; `useIntelligenceMutations` naming revisit.

## 23. Risks and Dependencies

- Cutover is the risk bottleneck: temp mounts, monolith, dual-accept, fail-open/fail-closed polarity, guardrail wiring,
  spend URL, readiness semantics must flip atomically with dual-run contract proof (T-04 tests first).
- Env fixes depend on nothing; most are doc-only. DB FK/index fixes need orphan audits + lock measurement on populated data.
- Backend splits depend on the lateral-import ban landing first (else refactors re-entangle).
- Frontend consolidations are independent of backend work; can parallelize.
- Live DB is EMPTY at audit close (wiped post-recovery): first action in any implementation mission is `alembic upgrade
  heads` + restart + catalog re-sync verification — do not benchmark or load-test against 0 tables.

## 24. Areas That Are Already Correct and Should Not Be Changed

Ports/DNS topology (post-B132 gating); frozen contract vocabulary (S2/S3/S4 keys, `service_identity`, `base_url` keys);
`services/*` never importing `tollms.api`; 404-oracle discipline; Fernet + JWT separation; redaction posture;
SSRF egress engine; rate-limit fail-closed design; idempotency/breaker/outbox disciplines; `services/cache` shape;
batched read paths (`message_reads`, `_read_members_batch`, `selectinload` API-key paths); annotated history policy;
`Ports`-style seam clients 1:1 to contracts; `py_money_str` parity marking; `useChatKeys`, `c/` route, `chatKeyStore`
placement; `setLeftSidebar`; `sileo` vendor import; `metadata_` exception; `useIntelligenceMutations` retention;
`Grids→CardGrid/StatGrid`, `Sileo→GlassToaster` outcomes; `apiBase()` single source; testid convention; Shell/AppShell
documented split; `test_lifespan_schema_guard.py` coverage; `cargo` 87/87 + clippy + fmt gates; single alembic head.

## 25. Audit Limitations and Unverified Assumptions

- **Live DB empty at close** (0 tables, no `alembic_version`; `alembic check` FAILED for that reason): all schema-vs-live
  claims are code-level; query plans (EXPLAIN), lock behavior, and sequential-scan counts need a populated DB.
  Subagents ran read-only; no migrations executed (correct per mission).
- **Graphify unreachable from cell environments** (no tool path; `graphify-out/` gitignored and absent there): all
  dependency claims are grep/import-verified. Implication for the new AGENTS.md mandate — protocol item 8 assumes
  subagent Graphify access that did not exist in this mission's environments; fix MCP availability before enforcing.
- POTENTIAL-tagged findings list their exact confirm step; INFERRED items are labeled.
- Paid/live provider paths, OCR/embd weight-dependent behavior, and browser rendering beyond code reads unverified.
- No performance numbers were measured; perf findings are shape-based (query counts, unbounded structures).

---

*End of report. No application source, config, test, doc, or migration file was modified. No commits, no staging,
no pushes. Single new file: this report.*
