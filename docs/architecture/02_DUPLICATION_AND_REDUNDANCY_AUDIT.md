# §4.1–§4.4 Duplication & Redundancy Audit (Phase 2)

Source-verified against the repo on 2026-12-13. Baseline: `docs/architecture/01_CURRENT_IMPLEMENTATION_INVENTORY.md`
(Stage A, source-verified same day). Every register row below was checked against
**both** cited implementations (Python `file:line` + Rust `file:line` + consumer)
before writing. Rows that could not be resolved to two live implementations are
marked **INVESTIGATE**, never guessed.

**Resolution update 2026-12-14 (post-R-1 ground truth).** Rows whose duplication
was removed by a landed change carry an inline **RESOLVED (2026-12-14)** marker;
every other row keeps its 2026-12-13 verdict. Landed since the audit: R-1
monolith deleted (`src/tollms/main.py` + compose `backend` service gone,
platform-workspace sole `:8000`); R-3 PY-02 shim deleted; adapter copies
consolidated into `backend/src/tollms/services/adapters/` (runtime and the
Python fallback edge import the same package); R-6 duplicate analytics
computation removed behind both prefixes (shared `services/analytics`
engines, A-02 prefixes kept); provider-runtime has zero PG connections
(HTTP-only broker seam, `db/session.py:7`). Local verification standing at
that date: backend 2945/0 ×3, Rust 291/0, frontend 724/0; no prod environment
exists, so no prod claim is made.

Type legend: **MIGRATION_DEBT** (intentional parity pair pending cutover) ·
**DUPLICATE** (same behavior, two live owners) · **OVERLAPPING** (partial scope
overlap) · **REDUNDANT** (one side adds no behavior) · **FRAGMENTED** (one
capability split across owners) · **CONFLICTING** (same contract, diverging
semantics) · **OBSOLETE** (dead/superseded, safe to delete after precondition) ·
**UNUSED** (no writers/callers) · **VALID_SEPARATION** (explicitly NOT
duplication — do not consolidate) · **RESOLVED** (duplication removed by a
landed change; row kept for history) · **INVESTIGATE** (ambiguous, needs probe).

## Level 1 — Service splits (S-01…S-03)

| ID | Capability | Implementations | Type | Verdict |
|----|-----------|-----------------|------|---------|
| S-01 | Public edge (OpenAI/Anthropic/Responses shapes) | Python `backend/src/tollms/api/public_gateway/router.py:217` (`chat_completions`), `_shared.py:3` + `accounting.py:3` + `idempotency.py:3` (PY-02 split-6 shards) served by `backend/apps/gateway_app/main.py:create_gateway_app()` (fallback `:8000→8103`) AND mounted on platform-workspace (§3.2 #9 P(temp)+G) ↔ Rust `rust/gateway/src/routes.rs::app()` (`routes.rs:3491-3504`) + `sse.rs:432-475` (`StreamFormatter`, 3 formats), live edge `:8000→8101` | MIGRATION_DEBT | Keep both through burn-in; then retire Python B1 per R-4. Rust images/video → 422 by design (chat-first scope). |
| S-02 | Provider execution (invoke + probe) | (a) `backend/apps/runtime_app/routers/` (`POST /internal/v1/invoke`, `POST /internal/v1/probe`) — versioned internal service, Bearer `INTERNAL_SERVICE_TOKEN`, zero PG (HTTP-only broker seam, `db/session.py:7`) ↔ (b) same-process execution fallback in the Python fallback edge (`services/clients/provider_runtime.py:1-14`, used only while `PROVIDER_RUNTIME_BASE_URL` is unset; once armed, calls go HTTP and a missing broker ref fails closed, never silently local) ↔ (c) Rust `upstream.rs:3` (`UnifiedProviderRequest` + `credential_ref`, never raw secrets; `require_credential_ref` at `upstream.rs:498-507` fail-closed 422) calling runtime over HTTP | MIGRATION_DEBT (fallbacks) | Keep (a) as authority. Provider-row DB borrow is **RESOLVED 2026-12-14** (runtime zero PG, REQ-P0-01 evidence-backed). Delete (b) same-process execution fallback at cutover (R-2). (c) is consumer, not owner. |
| S-03 | Credential handling (encrypt/store/broker/validate) | `backend/src/tollms/core/crypto.py:1` (Fernet + versioned KEKs, `credentials_kek_id` on `models/provider.py:79-83`) ↔ `backend/src/tollms/api/providers/organization_service.py:60-80` (encrypt on write) + `api/providers/router.py:130-132` (encryption validation) + `api/providers/internal.py:1` (broker seam, same-process) ↔ tool credentials `models/tools.py:143-158` (`tool_credentials`, `secret_id` FK) ↔ guardrail evaluator credentials `models/guardrail.py:176` (`credentials_encrypted`) ↔ embedding-model credential pointer `models/embedding_models.py:110-116` ↔ Rust `upstream.rs:53` (`credential_ref: Option<CredentialRef>`, `credential_ref_debug_never_logs_the_ref` at `upstream.rs:897`) | FRAGMENTED — **critical** | No single credential owner. Consolidate per §4.3 decisions C-03/C-04 (provider-runtime broker + secrets-vault KEK as authorities; router-level encrypt/validate become thin callers). Never consolidate by copying raw secrets across seams — `credential_ref` only. |

## Level 2 — Module splits (M-01…M-04)

| ID | Capability | Implementations | Type | Verdict |
|----|-----------|-----------------|------|---------|
| M-01 | PY-02 shim (`public_gateway.service` re-export layer) | ~~`backend/src/tollms/api/public_gateway/service.py:80-202` (thin `_impl` re-exports from `_shared`)~~ **deleted 2026-12-14**; `_shared.py:1327-1348` (real emitters) + `accounting.py` + `idempotency.py` are the package surface now | RESOLVED (2026-12-14) | `service.py` deleted with the B1 consolidation; no `service.*` imports remain (`provider_runtime.py:6` / `gateway/auth.py:5` mentions are stale docstring prose only). |
| M-02 | Public-gateway logic (auth/key-policy/accounting/idempotency/SSE) | `backend/src/tollms/api/public_gateway/` (router + `_shared` + `accounting` + `idempotency` + schemas) ↔ `backend/src/tollms/services/gateway/{auth.py:5,key_policy.py:3}.py` (key-policy enforcement used BY public_gateway) ↔ Rust `routes.rs` + `sse.rs:436-475` + `limits.rs` (KeyContext/ModelPermission checks, e.g. `limits.rs:876`) | FRAGMENTED | Python side: `services/gateway/*` are shared helpers, not a second owner (VALID sub-structure — do not merge into router). Rust side is parity pair (S-01). Action: document the helper-vs-owner boundary; no code move. |
| M-03 | Guardrail evaluation (policies/rules/triggers + evaluator configs + remote eval) | `backend/src/tollms/api/guardrails/` (`/api/v1/guardrails` policies/rules/triggers/assignments, §3.2 #25) ↔ `backend/src/tollms/api/evals/internal.py` (guardrail-evaluator-config seam — configs live under evals, not guardrails) ↔ `models/guardrail.py:160-182` (`guardrail_evaluator_configs` + provider FK `models/provider.py:95`) ↔ Rust `RemoteEvaluator` → `POST` evals seam (§3.3 B4) | OVERLAPPING | Evaluator-config ownership is split guardrails↔evals. Consolidate per §4.3 C-09: guardrails own policy/rule/trigger/assignment; evals own datasets/runs; evaluator-config row stays in `guardrail.py` but is served via ONE seam (keep `evals/internal.py`, remove any second read path). S4 evaluators are never-remove (see §4.4). |
| M-04 | Prompt-cache / prompt-log capture path | `backend/src/tollms/services/prompt_logging/capture.py:145-252` (build/emit/worker-thread `promptlog-sync:226`,  `gateway.promptlog` counters `:187-188`) + `promptlog_queue.start/stop` (`platform_app/main.py:121`, `gateway_app/main.py:64`) ↔ `models/` prompt-log rows (`prompt_logging_settings`, `prompt_logging_key_overrides/targets`, `prompt_logs`) ↔ conversation usage-totals cache `tollma:conversation:usage:*` (§3.4) mirroring DB aggregates | INVESTIGATE | Unresolved whether prompt-log capture duplicates conversation-usage aggregation or feeds it. Probe required: trace one chat turn through `capture.py` → `prompt_logs` row → usage cache → analytics rollup before classifying. Do NOT consolidate blind. |

## Level 3 — Logic rows (L-01…L-20)

| ID | Capability | Python (file:line) | Rust (file:line) | Consumer | Type |
|----|-----------|-------------------|------------------|----------|------|
| L-01 | Chat-completions edge | `api/public_gateway/router.py:217` | `routes.rs::app()` + `sse.rs:960` (`responses_payload`) | external API clients | MIGRATION_DEBT (S-01 child) |
| L-02 | Responses API shape | `api/public_gateway/router.py` (`POST /v1/responses`, §3.3 B1) | `routes.rs` (`POST /v1/responses`) + `sse.rs:445` (`Responses` format) | external API clients | MIGRATION_DEBT |
| L-03 | Messages API shape | `api/public_gateway/router.py` (`POST /v1/messages`, §3.3 B1) | `routes.rs` (`POST /v1/messages`) | external API clients | MIGRATION_DEBT |
| L-04 | Models/me read paths | `api/public_gateway/router.py` (`GET /v1/me`, `GET /v1/models`) | `routes.rs` (same paths, §3.3 B1) | external API clients, Rust model-list consumption | MIGRATION_DEBT |
| L-05 | Images/video generations | `api/public_gateway/router.py` (implemented) + `api/gateway/media_service.py:8` | `routes.rs` → 422 `not_implemented` (§3.3 B1) | external API clients | VALID_SEPARATION (Rust chat-first scope ruling; Python remains sole owner) |
| L-06 | Streaming session (start/reattach/cancel) | `api/gateway/stream_service.py:146` + `chat_service.py:280` (invoke-via-`credential_ref` TODOs) | none (Rust: `POST /api/v1/gateway/chat` non-stream JSON only, §3.2 #10) | frontend chat | VALID_SEPARATION (Python-only B2 by design) |
| L-07 | SSE formatting (per-shape emitters) | `api/public_gateway/_shared.py:1327-1348` + `api/gateway/stream_service.py` | `sse.rs:436-475` folded `StreamFormatter` | gateways | OVERLAPPING (converge on differential harness, not on shared code — languages differ) |
| L-08 | Key auth + tombstones | `services/gateway/auth.py:5` + `services/gateway/key_policy.py:3` + `tollma:keytomb:*` (§3.4) | `providers::{KeyContext, ModelPermission}` (`limits.rs:12`), Valkey `store::Cache` key ctx | gateways | MIGRATION_DEBT (parity pair) |
| L-09 | Budget hold/settle/refund | `api/budgets/` + `budgets/internal.py` seam (B4) | hold lifecycle (`hold_lifecycle` tests) via HTTP seam | gateways | MIGRATION_DEBT (Python owns ledger; Rust calls seam) |
| L-10 | Ledger append | `services/outbox/append.py:1` (same-txn, caller commits; MONEY-002 in `models/outbox.py:28`) + `api/request_logs/internal.py` seam | `LedgerSink` → HTTP seam (§3.2 #45) | gateways | MIGRATION_DEBT (parity pair) |
| L-11 | Provider adapters (openai/anthropic/gemini/bedrock) | single Python package `services/adapters/` ×4 families (D8, §3.4), imported by runtime + fallback edge | `upstream.rs` unified request + adapter dispatch | provider-runtime invoke | RESOLVED (Python copies) 2026-12-14 — one adapter package, one `factory.build_adapter`; Rust remains the behavioral parity implementation by design (C-23 rule) |
| L-12 | Probe/validate (connection templates) | `api/providers/router.py:78-82` (validate-without-persist) | `POST /internal/v1/probe` consumer | providers wizard, gateways | VALID_SEPARATION (wizard UX vs runtime probe — different layers) |
| L-13 | Health (liveness/ready/cache) | `api/health/router.py:113` (`GET /health/cache`) + `/health`, `/health/ready` | `routes.rs:3495` (`GET /health/cache`) + `/health/live` (§3.3 B2) + runtime inline impl (Valkey `bypass`, never 503) | compose healthchecks, CI | VALID_SEPARATION (ready semantics differ by design — 4 impls are parity, not drift, §3.2 #43) |
| L-14 | Idempotency claim-first | `api/public_gateway/idempotency.py` (PY-02 shard) | Rust idempotency claim-first (parity batch) | gateways | MIGRATION_DEBT |
| L-15 | Cache pricing / model catalog reads | `services/cache/keys.py` (provider/model/repository keyspaces) + `api/catalog/` + `api/repository/internal.py` (model match seam) | `store::Cache` + catalog/ledger/spend HTTP seams | gateways | MIGRATION_DEBT |
| L-16 | Analytics rollups | `api/analytics/` (7 endpoints) ↔ `api/analytics_api/` (`/api/analytics` platform/api-keys) — D2 double namespace | none (Rust has no analytics) | analytics UI, api-keys UI | OVERLAPPING (Python↔Python; see A-02) |
| L-17 | Abuse/incident/compliance intake | `api/governance/` abuse-reports ↔ `api/incidents/` compliance cases ↔ `api/security/` vuln-reports ↔ `api/legal/` legal-requests (D3 family, §3.4) | none | trust/legal UI | OVERLAPPING (Python↔Python; see A-03) |
| L-18 | Approvals (agent/tool/run triple chain) | agents-service + tools-service + runs-service approvals (D5, §3.2 #29) | none | agents/tools UI | OVERLAPPING (Python↔Python; see A-04) |
| L-19 | Search (FTS mirror) | `conversation_search_index` table ↔ `messages` (§3.4 D6) + `tollma:search:*` cache | none | chat search | OVERLAPPING (table mirror is intentional FTS index; cache mirrors DB — keep both, document) |
| L-20 | Embedding serve (ST vs TEI) | `embd` (ST 6.2.0, `:8002`) ↔ `tei` (`:80`, same `bge-small` snapshot `:ro`) | n/a (upstream TEI image) | all Python deployables (`EMBEDDING_BASE_URL`) | VALID_SEPARATION (perf pair, not duplication — §3.1 #10/#11) |

## Level 4 — API rows (A-01…A-05)

| ID | Capability | Implementations | Type | Verdict |
|----|-----------|-----------------|------|---------|
| A-01 | Triple model truth | `api/models/` (user rows) ↔ `api/catalog/` (provider catalog) ↔ `api/repository/` (synced index) + `provider_catalog` table ↔ repository canonical (D1/D12, §3.4) | FRAGMENTED | Consolidate per §4.3 C-11: repository canonical = match authority; catalog = display/discovery; models = user rows. Three read models, ONE match path (`repository/internal.py`). |
| A-02 | Double analytics namespace | `api/analytics/` (`/api/v1/analytics` 7 endpoints) ↔ `api/analytics_api/` (`/api/analytics` platform/api-keys) | DUPLICATE (namespace) | Keep both paths (frontend + `analytics-settings.spec.ts` depend on each); single shared rollup service underneath. Never delete a prefix without migrating consumers. **RESOLVED (computation) 2026-12-14:** both prefixes delegate to shared `services/analytics` engines (`analytics_api/service.py:66-76`); analytics 36/36 + reviewer APPROVE; prefixes intentionally retained (R-6 option A). |
| A-03 | Compliance intake sprawl | `api/governance/` (abuse-reports, provider-policies) ↔ `api/incidents/` (cases, subprocessors, `/api/admin/compliance/*`) ↔ `api/security/` (vuln-reports) ↔ `api/legal/` (documents/acceptances/requests) | FRAGMENTED | Consolidate per §4.3 C-13: incidents = case authority; governance/security/legal keep domain endpoints but route case lifecycle through incidents. |
| A-04 | Triple approval chain | agents-service approvals ↔ tools-service invocation approvals ↔ runs-service approvals (D5) | OVERLAPPING | Consolidate per §4.3 C-14: one approval primitive; three bind points (agent/tool/run) remain as callers, not owners. |
| A-05 | Embedding metadata vs live proxy | `api/embedding_models/` (metadata rows) ↔ `api/embedding_service/` (live embd/TEI proxy, `EmbeddingServiceSection` UI) | OVERLAPPING | Keep both (D7): metadata ≠ proxy. Single collection-naming authority (`qdrant_store.py:36`, `PAYLOAD_KEYS` at `:32`). |

## Level 5 — Data-access rows (D-01…D-04)

| ID | Capability | Implementations | Type | Verdict |
|----|-----------|-----------------|------|---------|
| D-01 | Provider-row reads from the edge | gateway-python-legacy fallback reads keys/providers/budgets/models (§3.1 #7); provider-runtime holds **no** PG connection (HTTP-only broker seam, `db/session.py:7`) ↔ gateway (Rust live edge) zero-DB (HTTP seams only) | MIGRATION_DEBT | Cutover target: gateway is already the target shape; the runtime borrow is already gone (RESOLVED 2026-12-14) — no borrowed provider-row read remains. |
| D-02 | Usage aggregates triple-write | `usage_daily_aggregates` table ↔ Valkey `usage_totals` ↔ analytics rollups (D9, §3.4) | OVERLAPPING | Consolidate per §4.3 C-16: DB table = authority; Valkey = read cache; rollups derive, never write. |
| D-03 | Conversation usage mirror | `tollma:conversation:usage:*` cache ↔ DB aggregates (§3.2 #12 hint) | OVERLAPPING | Same rule as D-02: cache mirrors, DB owns. See M-04 INVESTIGATE for the prompt-log feed question. |
| D-04 | Org key-management dual paths | `api/orgs/` submodules (teams/members/keys/budgets) ↔ `api/keys/` router + `internal.py` seam (D10, §3.2 #2/#3) | OVERLAPPING | Consolidate per §4.3 C-17: keys router = key authority; orgs submodules = membership/ownership scope only. |

## Level 6 — DB ownership rows (DB-01…DB-08)

Per-service write map (§3.4): platform-workspace writes all tables (monolith
deleted, R-1); gateway-python-legacy writes
generations/request_logs/outbox; provider-runtime writes none; gateway writes
none; sidecars/landing write none.

| ID | Table group | Writers today | Type | Verdict |
|----|------------|---------------|------|---------|
| DB-01 | Ledger/money (`request_logs`, `budget_holds`, `budget_events`, `budget_pools`, `outbox_events`) | platform-workspace (owner) + gateway-python-legacy (generations/request_logs/outbox append) | OVERLAPPING (bounded) | Keep: single owner-commit per request (MONEY-002, `models/outbox.py:28`); gateway appends same-txn via `append.py:1`, caller commits. No second committer. |
| DB-02 | Keys/auth (`api_keys`, policies, IP rules, model perms, tombstones) | platform-workspace (owner) + gateway-python-legacy (reads; tombstone checks) | VALID_SEPARATION | Reads ≠ writes. Tombstone cache `tollma:keytomb:*` is invalidation, not a second truth. |
| DB-03 | Provider rows + credentials | platform-workspace (owner); provider-runtime holds no PG connection (`db/session.py:7`, HTTP-only broker seam) | VALID_SEPARATION | **RESOLVED (2026-12-14):** borrowed read deleted; the broker seam is the sole provider-row path. |
| DB-04 | Generations/request logs | gateway-python-legacy (writer) + platform-workspace (reader/rollups) | VALID_SEPARATION | Writer/reader split by design; ledger seam mediates Rust. |
| DB-05 | KB (`knowledge_bases`, docs, chunks, embeddings, ingest jobs) | platform-workspace KB ingest (canonical owner, `api/kb/ingest_worker.py:322-368` under `LOCK_KB_INGEST`) | VALID_SEPARATION | Single owner. Lock-stall accepted residual (see §4.5). |
| DB-06 | Agent/tool/run + approvals/secrets | platform-workspace only | VALID_SEPARATION | Single owner. Secrets via KEK vault (`sec04_credential_kek` migration). |
| DB-07 | Repository/catalog/models triple | platform-workspace only (three read models, §A-01) | FRAGMENTED (read-model, not write) | One match path; three projections. No write conflict. |
| DB-08 | Outbox relay ownership | outbox relay thread (platform-workspace + gateway-python-legacy promptlog queue only; NO schedulers in gateway, §3.1 #7) | VALID_SEPARATION | Relay lives with the writer. Shutdown-budget accepted residual (see §4.5). |

## Valid separations (VS-01…VS-08) — explicitly NOT duplication

| ID | Pair | Reason it stays split |
|----|------|----------------------|
| VS-01 | embd ST path ↔ TEI sidecar (L-20) | Perf pair: same weights, different engines; fallback by design. |
| VS-02 | Python per-shape SSE emitters ↔ Rust folded `StreamFormatter` (L-07 impl detail) | Language-idiomatic; parity is behavioral (differential harness), not shared code. |
| VS-03 | Images/video Python-only ↔ Rust 422 (L-05) | Chat-first scope ruling (`routes.rs` docs); not a gap to "fix" by duplication. |
| VS-04 | B2 streaming Python-only (L-06) | No Rust scope; session-stream stays on Python edge. |
| VS-05 | Health ×4 impls (L-13) | Ready semantics differ by design (runtime Valkey `bypass`); equivalent coverage, different paths. |
| VS-06 | Wizard validate-without-persist ↔ runtime probe (L-12) | UX layer vs execution layer; different callers, different contracts. |
| VS-07 | `services/gateway/*` helpers ↔ `api/public_gateway/` owner (M-02) | Helper-vs-owner: shared service used BY the router, not a second owner. |
| VS-08 | ~~Monolith ↔ platform-workspace mount-for-mount (§3.1 #4/#6)~~ | **RETIRED (2026-12-14, R-1):** monolith deployable deleted; platform-workspace is the sole `:8000` holder. No profile-gated rollback pair remains. |

## Level 7 — Background workers (L7-01…L7-08, all authoritative/pinned)

Single-owner threads; no schedulers in gateway-python-legacy or provider-runtime
(verified §3.1 #7/#8). All workers below are **authoritative and pinned** to the
listed deployable — do not move or duplicate.

| ID | Worker | Owner | Notes |
|----|--------|-------|-------|
| L7-01 | Schedulers (APScheduler) | platform-workspace only (monolith deleted, R-1) | Gateway has NO schedulers by design. |
| L7-02 | Outbox relay | platform-workspace (canonical) | Same-txn append (`append.py:1`); shutdown-budget residual (§4.5). |
| L7-03 | KB ingest worker | platform-workspace (`api/kb/ingest_worker.py:322-368`, `LOCK_KB_INGEST`) | Lock-stall residual (§4.5). |
| L7-04 | Stale-generation sweep (`QUEUED/RUNNING→FAILED`) | gateway-python-legacy | Only worker gateway owns; promptlog queue co-located, no schedulers. |
| L7-05 | Promptlog queue consumer | platform-workspace + gateway-python-legacy (each drains own queue) | `promptlog_queue.start/stop` (`platform_app/main.py:121`, `gateway_app/main.py:64`); capture at `capture.py:145-252`. |
| L7-06 | Prompt-log sync thread (`promptlog-sync`) | owning deployable (`capture.py:226`, daemon) | Timeout-guarded (`capture.py:230`); session-close warnings `:224,:252` are observability, not leaks. |
| L7-07 | laya checkpoint load | laya sidecar (120 s start period) | Minutes-long warm; dependents must not gate on it. |
| L7-08 | OCR warmup extraction | ocr sidecar (`OCR_CAPABILITY_CONFIRMED` gate) | Ships `false` in `.env.example`; KB ingest degrades gracefully (job→failed). |

## Level 8 — Config (L8-01…L8-03, valid separation)

| ID | Pair | Verdict |
|----|------|---------|
| L8-01 | `.env.example` (361 lines, placeholder secrets) ↔ per-service env (`BIND_ADDR`, `GATEWAY_PORT`, `RUNTIME_PORT`, `GATEWAY_FALLBACK_PORT`, `INTERNAL_SERVICE_TOKEN`, `SECRET_KEY`, pool tunables) | VALID_SEPARATION: example documents, env provides. CI uses placeholders (no secrets, `contents:read`). |
| L8-02 | `BIND_ADDR=0.0.0.0:8000` in-container (all Python deployables + `rust/gateway/Dockerfile:24`) ↔ host-publish ports (`:8000` platform, `:8101` gateway live, `:8102` runtime, `:8103` fallback) | VALID_SEPARATION: container socket vs host mapping; no conflict (see L10). |
| L8-03 | Capability flags (`OCR_CAPABILITY_CONFIRMED=false`, `EMBD_TEXT_BACKEND=auto`, Valkey `bypass` in runtime ready) | VALID_SEPARATION: degrade-gracefully switches, not duplication. Flip OCR flag only after extraction verified in env. |

## Level 9 — Dependencies (L9-01…L9-04, valid separation)

| ID | Pair | Verdict |
|----|------|---------|
| L9-01 | Next 16.5.1 (frontend) ↔ Next 16.3.5 (landing) | VALID_SEPARATION: patch skew, no behavior impact; align when convenient. React 19.2.8 shared. |
| L9-02 | sentence-transformers 6.2.0 (embd) ↔ TEI 1.10.1 image (tei) | VALID_SEPARATION: two engines, one snapshot; fallback pair (L-20/VS-01). |
| L9-03 | torch unbounded (`laya>=2.4`, `transformers>=4.48.0`) ↔ `==`-pinned embd/ocr stacks | VALID_SEPARATION with debt note: laya's loose bounds are upstream-model-server convention; pin at next laya image rebuild. Unpinned base images (`python:3.12-slim` for embd/ocr) noted in §3.5 — pin to digest when touching those Dockerfiles. |
| L9-04 | `uv.lock` (198 pkgs, unscanned by CI) ↔ digest-pinned compose images | VALID_SEPARATION with debt note: lockfile ≠ image pinning; add lock-audit CI job (hint from §3.5, no behavior change). |

## Level 10 — Deploy topology (`:8000` single holder; shadow retired)

- **`:8000` has a single holder (R-1 COMPLETE, 2026-12-14).** The monolith
  (`backend/Dockerfile` target `dev`, compose profile `monolith`, paired with
  compose `frontend`) is deleted: `backend/src/tollms/main.py` and the compose
  `backend` service no longer exist, so there is no double-claim and no
  profile-gated rollback. `platform-workspace`
  (`backend/apps/platform_app/main.py`, `:8000` host `${BACKEND_PORT}`) is the
  sole container `:8000` owner; the compose `frontend` pair now points at it
  (`BACKEND_URL=http://platform-workspace:8000`). Bare `up` runs the split
  deployables only. The historical `rust-gateway` profile is retired — there is
  no shadow opt-in. (Verified: no `backend` service in `docker-compose.yml`;
  only `tollms-platform-workspace` publishes `:8000`.)
- **Gateway edges (live + fallback, no profiles).** Compose service `gateway`
  (Rust, live on `127.0.0.1:${GATEWAY_PORT:-8101}:8000`) and
  `gateway-python-legacy` (fallback on
  `127.0.0.1:${GATEWAY_FALLBACK_PORT:-8103}:8000`) are both loopback-only so
  neither takes public traffic, and neither collides with `:8102`/`:8000`.
  Both start on a bare `up -d`. Fail-closed on missing `SERVICE_JWT_SECRET`
  (Rust edge). Historical shadow names (`gateway-rs` service, Rust-prefixed
  port var, `rust-gateway` profile) are retired.
- **Port map (verified `docker-compose.yml` + README:78):** `:3000` frontend/UI
  · `:8000` platform-workspace · `:8101` gateway (Rust live) · `:8102`
  provider-runtime · `:8103` gateway-python-legacy fallback · `:8001`
  laya (loopback debug) · `:5432` postgres · `:6379` valkey · internal-only
  `:6333` qdrant, `:8002` embd, `:80` tei, `:8003` ocr. Networks: `edge`
  (host-facing) · `app-data` (postgres/valkey/qdrant clients) · `ml`
  (embd/tei/ocr/laya clients); every service joins only needed networks.
- **Frontend pair rule:** compose `frontend` points at `backend:8000` (profile
  pair); host `next dev` points at `platform-workspace:8000`. Mixed-profile
  runs must point at `platform-workspace:8000`.

## Level 11 — Test map (ownership: tester Python/TS, rust agent Rust)

- **Backend pytest** `backend/tests/` (~207 files): `admin`, `analytics_api`,
  `boundary`, `gateway_seams/*`, `keys`, `public_gateway/*`, `runtime_contract/*`,
  `s1_outbox`, `s1_verify_*` (platform scopes, authz, money). Owner: tester.
- **Frontend vitest** (94 `*.test.*`) + Playwright `frontend/e2e/*.spec.ts`
  (serial `workers:1 retries:0`; covers `analytics-settings` for the
  zero-`frontend/src`-hit `analytics_api`). Owner: tester. Flake protocol:
  re-run once with log evidence; two identical failures = real defect.
- **Rust** `rust/gateway/tests/*.rs` ×8 (`api`, `sse_*`, `costing_oracle`,
  `differential`, `hold_lifecycle`, `valkey_faults`, `prod_config`) + clippy +
  fmt. Owner: rust agent. `tester` never touches `rust/**`.
- **Sidecars** `embd/tests/`, `ocr/tests/`, `laya/tests/`; **landing**
  `tsc --noEmit` only. **CI** `ci.yml` (compose-config, rust-gateway,
  frontend, backend-tests), `trust-security.yml` (gitleaks, semgrep, osv,
  trivy, license-check), `deploy-pages.yml` (landing → Pages).

## Level 12 — Docs list (this audit's inputs; read-only, unchanged)

1. `docs/architecture/01_CURRENT_IMPLEMENTATION_INVENTORY.md` (Stage A baseline).
2. `docs/architecture/FINAL_CODEBASE_ARCHITECTURE_AUDIT.md`.
3. `docs/architecture/TOLLMA_TARGET_ARCHITECTURE.md` + `TOLLMA_ARCHITECTURE_ROADMAP.md`.
4. `docs/architecture/SERVICE_OWNERSHIP.md` + `TOLLMA_SERVICE_OWNERSHIP.md` +
   `REPOSITORY_MODULE_OWNERSHIP.md`.
5. `docs/architecture/DATA_OWNERSHIP.md` + `TOLLMA_DATA_OWNERSHIP.md`.
6. `docs/architecture/API_CONTRACTS.md`.
7. `docs/quality/architecture/{LEDGER_OWNERSHIP,REGISTRY_OWNERSHIP,SERVICE_NAMING_AUDIT}.md`.
8. `docs/quality/RUST_GATEWAY_MIGRATION_{AUDIT,EVIDENCE,FINAL_REPORT}.md` +
   `DIFFERENTIAL_ROLLBACK_HARNESS.md` + `SHADOW_TEST_ISOLATION.md`.
9. `docs/quality/CUTOVER_CHECKLIST.md` + `ROLLBACK_RUNBOOK.md`.
10. `docker-compose.yml`, `.env.example` (361 lines), `rust/gateway/src/routes.rs`,
    `backend/apps/*/main.py`, `backend/src/tollms/services/cache/keys.py`.

## §4.3 Consolidation decisions (26)

Each decision names the capability, the authoritative implementation with
`file:line`, the reason, and what the other copies are (caller/shim/parity/
read-model — never a second owner).

| # | Capability | Authoritative implementation | Reason | What the others are |
|---|-----------|----------------------------|--------|---------------------|
| C-01 | Public chat edge (post-cutover) | Rust `rust/gateway/src/routes.rs::app()` (B1, differential-tested) | Single edge removes the P/G/R triple-serve; Rust already fail-closed + seam-mediated | Python `api/public_gateway/*` → retired after parity gate; temp mounts on platform-workspace → removed |
| C-02 | Public chat edge (fallback) | Python `backend/src/tollms/api/public_gateway/router.py:217` via `apps/gateway_app/main.py` (`:8103` fallback) | Rust `:8101` is the live local edge; Python stays the rollback edge until R-4 | Rust = live local edge (`:8101`, no profile); platform mounts = B2 single-registry mechanism (kept, not scaffolding) |
| C-03 | Provider credential broker | `backend/src/tollms/api/providers/internal.py:1` seam (backed by runtime) | One broker read path; kills 3-place debt (S-02) | Runtime borrowed `SessionLocal` read (`db/session.py:7`) → **deleted 2026-12-14** (zero PG); execution fallback stays until R-2 |
| C-04 | Credential encryption (KEK) | `backend/src/tollms/core/crypto.py:1` + `credentials_kek_id` (`models/provider.py:79-83`) | Single crypto authority; tool/guardrail/embedding pointers stay pointers | Router-level encrypt/validate (`organization_service.py:60-80`, `router.py:130-132`) → thin callers of crypto, not owners |
| C-05 | Provider invoke/probe transport | `backend/apps/runtime_app/routers/` (`POST /internal/v1/invoke`, `/probe`) | Versioned internal contract; Bearer `INTERNAL_SERVICE_TOKEN` | Python adapters → callers of invoke; one shared factory behind the seam |
| C-06 | Adapter selection | `backend/src/tollms/services/adapters/factory.py::build_adapter` (D8) | One factory, N adapters | **RESOLVED (2026-12-14):** per-gateway copies gone — runtime + fallback edge import the same package; Rust `upstream.rs` remains the behavioral parity implementation (C-23 rule) |
| C-07 | Key resolution + material | `backend/src/tollms/api/keys/internal.py` seam (B4) | Gateways resolve, never store | `services/gateway/auth.py:5` + `key_policy.py:3` → enforcement callers; `tollma:keytomb:*` → invalidation signal |
| C-08 | Budget hold/settle/refund | `backend/src/tollms/api/budgets/internal.py` seam (B4) | Money has one committer (MONEY-002) | Rust hold lifecycle → seam caller; gateway-side 409 handling (`tree_service.py:209`, `stream_service.py:419`) stays as fail-closed UX, not a second ledger |
| C-09 | Guardrail policy/rule/trigger/assignment | `backend/src/tollms/api/guardrails/` (`/api/v1/guardrails`) | Domain owner (S4 evaluators never-remove, §4.4) | `evals/internal.py` guardrail seam → THE read seam (kept); evaluator-config row (`models/guardrail.py:160`) stays where it is, served once |
| C-10 | Eval datasets/runs | `backend/src/tollms/api/evals/` (`/api/v1/evals`) | Counterpart of C-09: evals own runs, guardrails own policy | No move; document the seam as the only cross-read |
| C-11 | Model match (canonical) | `backend/src/tollms/api/repository/internal.py` (B4 model match) | One match path for the A-01 triple | `api/models/` (user rows) + `api/catalog/` (display) → projections; `provider_catalog` table → display seed only |
| C-12 | Analytics rollup computation | Single shared rollup service `services/analytics/` | Kills double-compute behind A-02 | **RESOLVED (2026-12-14):** both prefixes (`/api/v1/analytics`, `/api/analytics`) → thin routes over the shared engines; no prefix deleted (consumer rule) |
| C-13 | Compliance case lifecycle | `backend/src/tollms/api/incidents/` (cases + `/api/admin/compliance/*`) | One case machine for the A-03 sprawl | governance/security/legal keep INTAKE endpoints; lifecycle transitions route through incidents |
| C-14 | Approval primitive | One approval service (agents-service implementation as base) | Kills triple-approval divergence (A-04/D5) | Tool/run bind points → callers with (approver, scope); no per-domain state machine |
| C-15 | Ledger append | `backend/src/tollms/services/outbox/append.py:1` + `api/request_logs/internal.py` seam | Same-txn, caller-commits; `MONEY_TYPES` (`models/outbox.py:28`) | Rust `LedgerSink` → seam caller; `append_best_effort` post-commit branches stay (api_request_logs, holds) |
| C-16 | Usage aggregates | `usage_daily_aggregates` table (DB authority) | DB owns, cache mirrors (D-02/D-03) | Valkey `usage_totals` + `tollma:conversation:usage:*` → read caches with TTL; rollups derive, never write |
| C-17 | Key management | `backend/src/tollms/api/keys/` router (`/api/v1/keys`) | One key authority (D-04) | `api/orgs/` key submodules → membership/ownership scope only; no key-state writes outside keys router |
| C-18 | Provider-policy reads | `backend/src/tollms/api/providers/` policies (D4) | Provider domain owns its policies | `api/governance/` provider-policies → projection over providers policies, not a second store |
| C-19 | Org membership/teams/invites | `backend/src/tollms/api/orgs/` | Org domain owner | keys router never writes membership; orgs never writes key material |
| C-20 | KB ingest + retrieval | `backend/src/tollms/api/kb/` + `ingest_worker.py:322-368` | Single ingest owner (DB-05) | embd/ocr/laya → stateless servants; Qdrant payload allowlist (`qdrant_store.py:32`) unchanged |
| C-21 | Secrets versions/access-events | `backend/src/tollms/api/agents/secrets_router.py` (`/api/v1/secrets`) | Single KEK-vault facade | Tool credential rows (`models/tools.py:143`) → pointers (`secret_id`), never cleartext stores |
| C-22 | MCP/tool registry | `backend/src/tollms/services/tools/{registry,mcp,approvals,security}.py` (shared by both routers, §3.2 #32) | Already shared — ratify, don't split | `tools.router` + `tools.mcp_router` → two routes, one registry |
| C-23 | SSE emission per deployable | Python `_shared.py:1327-1348` (Python edge) + `sse.rs:436-475` (Rust edge) | Language-idiomatic emitters; behavioral parity via differential harness | No shared-code merge across languages; converge on bytes, not on modules |
| C-24 | Health semantics | Per-deployable ready checks (platform strict, runtime Valkey-`bypass`, Rust `/health/live`, ocr capability-gated) | Ready MEANS something different per deployable (L-13/VS-05) | No unification; document the four contracts side by side |
| C-25 | Outbox relay placement | Relay thread with the writer (platform-workspace canonical) | Relay co-located with committer; gateway keeps promptlog-only queue | No relay in gateway-python-legacy beyond its own queue; no relay in runtime |
| C-26 | Monolith removal | **DONE (2026-12-14, R-1):** `backend/src/tollms/main.py` + compose `backend` service deleted | Mount-for-mount twin of platform-workspace (VS-08); retired | `migrate` job stays (schema DDL); compose `monolith` profile gone; compose `frontend` re-pointed to `platform-workspace:8000` |

## §4.4 Removal candidates (top 7) + never-remove list

Preconditions are gates: no removal without the listed green evidence.

| # | Candidate | Precondition (all must hold) |
|---|-----------|------------------------------|
| R-1 | Monolith `backend/` deployable + compose `monolith` profile — **RESOLVED (2026-12-14)** | Deleted: `src/tollms/main.py` + compose `backend` service/profile removed; platform-workspace is sole `:8000`; `frontend` pair re-pointed; evidence: backend 2945/0 ×3, burn-in probes green, soak started 2026-12-14T03:45Z |
| R-2 | Same-process provider fallbacks (platform + gateway) | Zero `SessionLocal`-borrowed provider reads (cleared 2026-12-14, `db/session.py:7`); all invoke/probe traffic via `POST /internal/v1/*` with contract tests green |
| R-3 | PY-02 `public_gateway.service` shim — **RESOLVED (2026-12-14)** | `backend/src/tollms/api/public_gateway/service.py` deleted; zero `service.*` imports remain (docstring mentions only); import-boundary job green (reviewer APPROVE) |
| R-4 | Python B1 public edge (`api/public_gateway/*` + gateway `:8103` fallback serve) | Differential parity gate green (`differential.rs` byte-compat incl. SSE 3 formats); Rust live edge burn-in with zero P1 divergences; rollback runbook points at gateway-python-legacy `:8103`, not at the deleted monolith (R-1) |
| R-5 | Temp gateway-OWNED mounts on platform-workspace (§3.1 #6) — **CARVED OUT (2026-12-14): REFUTED, mounts retained** | Precondition refuted: the platform mounts are the B2 single-registry mechanism (C-02), not temp gateway scaffolding. Chat/generation streaming runs on platform-workspace `:8000` (in-process generation registry); stateless B2/media on gateway-python-legacy `:8103` (fallback); Rust `:8101` is the live edge. No frontend pin to `:8101`, and no prod environment exists to exercise "sole owner for 1 release" |
| R-6 | Second analytics prefix (ONE of the two, after C-12 shared service) — **RESOLVED (2026-12-14, option A)** | No prefix deleted: shared `services/analytics` engines are the single computation path for both prefixes (A-02 consumer rule); analytics 36/36 + reviewer APPROVE |
| R-7 | Governance provider-policies store (projection over providers policies, C-18) | Providers policies serve 100% of reads; governance endpoints return identical payloads from the projection for 1 release; audit log shows no direct writes to the old store |

**NEVER-REMOVE list** (load-bearing; proposals to delete must be rejected):

1. `chat_service` persistence (`api/gateway/chat_service.py` — session chat state; B2 Python-only, L-06/VS-04).
2. `models/` PG tables (100 tables across 41 files — system of record; projections/cache never replace).
3. Guardrails S4 evaluators (policy/rule/trigger/assignment + evaluator configs; C-09 authority).
4. Broker server half (provider-runtime `POST /internal/v1/invoke|probe` — C-05 transport authority).
5. `internal_auth` server half (Bearer `INTERNAL_SERVICE_TOKEN` enforcement on ALL B4 seams — removing it opens every seam).

## §4.5 Accepted residuals (keep, document, do not fix in this cycle)

1. **Ingest lock-stall** (`api/kb/ingest_worker.py:235`): `LOCK_KB_INGEST`
   (1800 s TTL) is not refreshed mid-job — a crashed worker stalls the next
   ingest up to TTL expiry. Accepted: long-job refresh is a follow-up; the
   comment documents the ceiling and the graceful-degrade path (job→failed).
2. **Outbox shutdown budget** (relay thread, L7-02/DB-08): a deploy that kills
   the relay mid-flush can leave appended-but-unrelayed events until the next
   boot relay pass. Accepted: at-least-once relay + idempotent consumers cover
   it; bounded by the deploy grace period, not by code added here.
3. **Spend-URL m4 note**: money-facing URL shapes (`/api/v1/budgets/*`,
   ledger-backed spend views) stay on their current paths even where naming is
   inconsistent — renames would break external budget integrations. Revisit
   only with a versioned-path migration (alias window per R-6 rule).

## Validation performed (read-only + fence sanity)

1. `grep public_gateway main.py` (2026-12-13) → `_shared.py:3`
   split note; `service.py:80-202` shim re-exports; `accounting.py`/`idempotency.py`
   `_shared as _sh` consumers — M-01/S-01 grounded. **Superseded 2026-12-14:
   shim deleted; `_shared`/`accounting`/`idempotency` are the package surface.**
2. `grep credential providers/*` → `organization_service.py:60-80` encrypt,
   `router.py:130-132` validation, `internal.py:1` broker seam; `models/tools.py:143`,
   `models/guardrail.py:176`, `models/embedding_models.py:110-116` pointers;
   Rust `upstream.rs:53,498-507,897` `credential_ref` — S-03 grounded.
3. `grep BIND_ADDR|8101|8102|8103|GATEWAY_FALLBACK_PORT compose/.env/README` →
   `:8000/:8101/:8102/:8103` map (platform / gateway live / runtime /
   gateway-python-legacy fallback), no compose profile gate on either gateway
   edge — L10 grounded. **B132 double-claim superseded 2026-12-14: monolith
   deleted; platform-workspace is the sole `:8000` holder.**
4. `grep promptlog/LOCK_KB_INGEST/outbox chat+ingest+capture` (2026-12-13) →
   `capture.py:145-252`, `main.py:88-91` (then-monolith; now
   `platform_app/main.py:121` / `gateway_app/main.py:64`),
   `ingest_worker.py:235,322-368`,
   `tree_service.py:96`, `stream_service.py:146`, `chat_service.py:280` broker
   TODOs — M-04/L7/§4.5 grounded.
5. `python3 -c` fence sanity + `git diff --check` on the new file (below).
6. **2026-12-14 truth pass:** `git ls-tree -r HEAD` shows no `tollms/main.py`
   and no `services/gateway/adapters/**`; `docker-compose.yml` has no `backend`
   service or `profiles:` key; `docker ps` shows `platform-workspace` alone on
   `:8000`, gateway `:8101`, fallback `:8103`; `grep SessionLocal backend/apps/runtime_app`
   → 0; `analytics_api/service.py:66-76` imports shared `services/analytics`
   engines. `git diff --check` clean on this file (no staging, no commits).
