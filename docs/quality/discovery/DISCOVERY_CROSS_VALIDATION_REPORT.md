# DISCOVERY CROSS-VALIDATION REPORT (independent, read-only pass)

Branch: `rust-dev`. Method: did NOT copy auditor conclusions; re-derived every
number below with fresh `grep`/`find`/`sed` against source. All file:line
citations were re-observed in this pass. Auditors: backend (6 files) vs
frontend (3 files) under `docs/quality/discovery/`.

## 0. MANDATORY 14-ITEM RECONCILED COUNT TABLE

| # | Item | Backend claimed | Frontend claimed | Independently verified | Verdict |
|---|------|----------------|------------------|------------------------|---------|
| 1 | Python source modules | 236 | — | **440** `.py` files (`find backend/src backend/apps -not -path *__pycache__*`); api=222, core+models+services+db=202, apps=16 incl. roots. Auditor's own component list sums to ~436, so "236" is bad arithmetic, not a scope difference | BACKEND WRONG, corrected to 440 |
| 2 | Python HTTP endpoints | 444 (418+8+14+2+2) | — | **444 exact**: 418 `@router.*` + 2 `@chat_router` + 6 `@mcp_router` (`api/gateway/router.py:32,40`, `api/tools/router.py:128-176`) + 14 `@internal_router` + 2 S2 routers (`runtime_app/routers/invoke.py:47`, `probe.py:37`) + 2 S2 health (`runtime_app/main.py:58,62`). Per-domain recount sums to 418 incl. orgs subdirs (60) | CONFIRMED |
| 3 | Rust routes | 9 | — | **9 exact** (`rust/s1-gateway/src/routes.rs:1197-1206`): 2 health + `openai_chat` + `responses_chat` + `anthropic_chat` + `internal_chat` + 3 × `not_implemented` | CONFIRMED (wording only) |
| 4 | Grand total endpoints | 453 | — | **453** = 444 + 9 | CONFIRMED |
| 5 | DB tables | 100 | — | **100 exact** (`grep -rh __tablename__ models/*.py \| wc -l`) | CONFIRMED |
| 6 | Alembic revisions | 15 | — | **15 exact** (`ls backend/alembic/versions/*.py`) | CONFIRMED |
| 7 | Compose services | 12 | — | **11 services**; 12th grep match is the `ocr-model-cache:` *volume* (`docker-compose.yml:261`), not a service | BACKEND OFF-BY-ONE, corrected to 11 |
| 8 | Gateway provider adapters | 5 | — | 5 files (`services/gateway/adapters/openai.py:772L, anthropic.py:285L, gemini.py:400L, bedrock.py:532L, base.py:352L` + `factory.py`) | CONFIRMED |
| 9 | Documented behaviors | 132 | — | **132 exact** (`grep -c '^-\*\*B' backend-COMPLETE_FEATURE_INVENTORY.md`) | CONFIRMED |
| 10 | Backend test files | 167 (166+1) | — | **188** (`find backend/tests -name 'test*.py'`): 164 top-level + 6 `admin/` + 1 `analytics_api/` + 3 `keys/` + 7 `public_gateway/` + 2 `s1_boundary/` + 4 `s2_contract/` + 1 `s1_outbox/`. Auditor missed all subdirectories | BACKEND WRONG, corrected to 188 |
| 11 | Rust test files / sidecar test files | 5 / 10 | — | **5** (`tests/api.rs, costing_oracle.rs, differential.rs, sse_bytes.rs, sse_formats.rs`) / **10** (embd 4, ocr 2, laya 4: `test_api/engine_unit/mapping/questions.py`) | CONFIRMED |
| 12 | Canonical error codes | ~20 | — | **24** `=` assignments (`core/exceptions.py:22-62`) | TRIVIAL, corrected to 24 |
| 13 | Frontend routes / tsx / services / hooks | — | 45 / 317 / 20 / 27 | **45** `page.tsx` (exact list re-enumerated) / **317** tsx / **20** non-test service modules (36 files − 15 `*.test.ts` − orphan `reliability.test.ts` w/o pair) / **27** `use*.ts` / 11 `loading.tsx` / 9 `error.tsx`. `"use client"` = **338** vs claimed 337 (one-file drift); service exports 472 (`^export (function\|const)`) vs claimed 468 (counting-method delta) | CONFIRMED (two trivial drifts noted) |
| 14 | Modules with zero dedicated tests | ~18 | — | Genuinely untested at *dedicated-file* level (verified §7); but two entries on the auditor's gap list are FLAT WRONG (D4, D5 below), one is overstated (D6) | PARTIALLY WRONG — see §6 |

## 1. BACKEND ENDPOINT SPOT CHECKS (15/15 HIT)

Spread across gateway/providers/conversations/kb/agents/guardrails/internal.
Each verified as (prefix + decorator) in source, not just cited line:

1. `POST /v1/chat/completions` — `api/public_gateway/router.py:218` (`@router.post("/chat/completions")`) HIT
2. `POST /v1/images/generations` — `api/public_gateway/router.py:301` HIT
3. `POST /api/v1/gateway/chat` — `api/gateway/router.py:70` (`@router.post("/chat"...`, prefix `/api/v1/gateway`) HIT
4. `POST /auth/login` — `api/auth/router.py:120` HIT (file has 14 decorators = claimed 14)
5. `POST /api/v1/providers` — `api/providers/router.py:49` HIT (file has 11 = claimed 11)
6. `POST /api/v1/conversations` — `api/conversations/router.py:33` HIT (file has 15 = claimed 15)
7. `GET /api/v1/guardrails` — `api/guardrails/router.py:52` HIT (file has 21 = claimed 21)
8. `POST /api/v1/agents` — `api/agents/router.py:37` HIT (file has 17 = claimed 17)
9. `POST /v1/agents/{id}/invoke` — `api/agent_runs/router.py:62` HIT (file has 10 = claimed 10; note full-path decorator `@router.post("/api/v1/agent-runs/test"...`, `:44`)
10. `POST /api/v1/kb` — `api/kb/router.py:34` HIT (file has 18 = claimed 18)
11. `POST /api/v1/prompts` — `api/prompts/router.py:34` HIT (file has 17 = claimed 17)
12. `POST /api/v1/scores` — `api/scores/router.py:17` HIT (file has 3 = claimed 3)
13. `GET /api/admin/dashboard` — `api/admin/router.py:70` HIT (file has 13 = claimed 13)
14. `POST /api/v1/orgs` — `api/orgs/router.py:32` HIT (root 2 + subdirs 60 = 62 total vs claimed 60 — see D8)
15. `GET /health` — `api/health/router.py:16` HIT (file has 3 = claimed 3)

Per-domain decorator recount independently reproduces the 418 subtotal
(358 root files + 60 orgs subdirs). **Result: 15/15 HIT, 0 MISS.**

## 2. FRONTEND→BACKEND CALL CHECKS (10/10 HIT after prefix resolution)

Naive literal-path grep produces false negatives (backend splits
prefix + path across `APIRouter(prefix=...)` + decorator). Resolved each:

1. `streamChat` → `POST /api/v1/gateway/stream` (`frontend/src/services/api.ts:392`; backend `api/gateway/router.py:80` + prefix `:25`) HIT
2. `cancelGeneration` → `POST .../generations/{id}/cancel` (`api.ts:422`; backend `:113`) HIT
3. `listProviders` → `GET /api/v1/providers` HIT both sides
4. `createConversation` → `POST /api/v1/conversations` HIT both sides
5. `compactConversation` → `POST .../conversations/{id}/compact` (backend `:140`) HIT
6. `listKbs` → `GET /api/v1/kb` HIT both sides
7. `testInvokeAgent` → `POST /api/v1/agent-runs/test` (`agentRuns.ts`; backend `api/agent_runs/router.py:44`, full-path decorator) HIT
8. `listBudgetPools` → `GET /api/v1/budgets/pools` HIT both sides
9. `listTraces` → `GET /api/v1/traces` HIT both sides
10. `getAdminDashboard` → `GET /api/admin/dashboard` (`admin.ts:95`; backend `api/admin/router.py:70`) HIT

Also verified: `GET /api/admin/compliance/*` claimed by frontend `trust.ts:262`
exists on backend (`api/incidents/router.py:82-119`, full-path decorators).
**Result: 10/10 HIT, 0 MISS.**

## 3. FRONTEND-ONLY BEHAVIORS (no backend endpoint behind them — by design, NOT dead code)

Local-only UI with no backend counterpart, all correctly absent from the
backend inventory: `ThemeStudio`/accent picker, `CommandPalette` (Ctrl+K),
`ShortcutsOverlay` (19 shortcuts), `OfflineBanner` (`useOnlineStatus`),
toasts (`lib/notify.ts`), docs pages (`/docs*` static `DocBlock` samples),
`share/[token]` read-only view (HAS backend: `GET /public/{token}`),
`/health` server-reachability card. Media cards/viewer and `BenchmarksDrawer`
DO have backends (attachments/public-gateway-images, benchmarks 3 routes).
**No orphan frontend feature found that should have a backend but doesn't.**

## 4. DEAD-SURFACE CANDIDATES (backend endpoint + no frontend caller + no test → delete?)

Strict triple-condition scan finds **NO endpoint meeting all three**.
Nearest candidates, each failing one condition:

- `POST /internal/v1/*` seams (14): no *frontend* caller **by design**
  (SVC-only, `INTERNAL_SERVICE_TOKEN`); covered via pipeline/outbox tests.
- `api/notifications/*` (4): HAS frontend caller (`orgs.ts` NOTIF) and IS
  exercised (`backend/tests/test_organizations.py:185,303,330`) — no dedicated
  file only. NOT dead.
- `api/search/*` (2): HAS caller + dedicated `test_search.py`. NOT dead.
- `api/scores/*` (3): HAS caller + dedicated test (see D4). NOT dead.
- `services/clients/s2.py|s3.py|s4.py` dormant HTTP fallbacks: no test
  references (`grep services.clients backend/tests → 0 hits`) but they are
  future-cutover code, not reachable surface. Keep + flag, do not delete.
- `rust config/store/breaker/service_auth/providers` direct units: covered
  indirectly via `tests/api.rs`; no direct unit. Test gap, not dead code.

**Recommendation: delete nothing. No removable endpoint confirmed.**

## 5. DISCREPANCY TABLE (auditor A = backend, auditor B = frontend; resolution with proof)

| # | Issue | A says | B says | Independent resolution (file:line proof) |
|---|-------|--------|--------|------------------------------------------|
| D1 | Python module count | 236 | — | **A wrong → 440.** A's own parts (222+11+41+147+3+11+1) sum to ~436. `find` = 440 |
| D2 | Backend test files | 167 | — | **A wrong → 188.** A missed 7 subdirs (`admin/6, keys/3, public_gateway/7, s1_boundary/2, s2_contract/4, analytics_api/1`) |
| D3 | Rust media status | 501 (B111 + §A:31) | — | **A wrong → 422.** `not_implemented` calls `AppError::validation` (`routes.rs:1186-1190`), which maps to **422** (`error.rs:109-110`; unit `error.rs:253` asserts 422). Function *name* says unimplemented; wire status is 422, never 501 |
| D4 | Scores "no tests, no consumer — candidate removal" (B106, §J) | gap + dead | ScoresPanel CRUD exists (feature inv §prompt-logs) | **A wrong on both counts; B right.** Dedicated test `backend/tests/test_observability_scores.py` covers POST/GET/DELETE + scoping + rewrite; frontend calls `/api/v1/scores` (`promptLogs.ts:591,599,610`). **Removal recommendation REJECTED** |
| D5 | Search "no test file" (§3 table, B52) | gap | `searchConversations` caller listed | **A wrong; B right.** `backend/tests/test_search.py` is a dedicated FTS test (rank + snippet + filters) |
| D6 | Notifications gap (§8 list) | gap | caller listed (`orgs.ts` NOTIF) | **A overstated.** No *dedicated* file, but API exercised in `test_organizations.py:185,303,330` + frontend caller. Downgrade to "no dedicated test file" |
| D7 | Compose services | 12 | — | **A off-by-one → 11.** 12th match is volume `ocr-model-cache:` (`docker-compose.yml:261`) |
| D8 | Orgs total | 60 (§M) | — | **A off-by-two → 62.** Root 2 (`orgs/router.py:32,40`) + 11 sub-routers × 60 (`:45-55`, incl. `common/=0`). "10 sub-routers" → actually **11** `include_router` calls |
| D9 | embd routes | 12 (§Q) | — | **A wrong → 14.** `grep -c @router` on `embd/src/embd/api/router.py` = 14; §Q's own list enumerates 7 GET + 6 POST + 1 GET-admin = 14 |
| D10 | Error codes | ~20 | — | Trivial → **24** (`core/exceptions.py:22-62`) |
| D11 | Admin service tests | none (§8) | — | **Nuanced, A imprecise.** No *direct unit* tests for `services/admin/*`, but `backend/tests/admin/` has **6 endpoint-level files** exercising those services. Same pattern as analytics (endpoint-covered, unit-thin) |
| D12 | Frontend counts | — | 337 use-client / 468 exports | Trivial drift → **338** / **472** (method + one-file drift). Routes 45, tsx 317, hooks 27, loading 11, error 9 all EXACT |

## 6. UNCOVERED AREAS (in `src/` but in NEITHER inventory's prose)

Sampled via directory-listing diff; all models covered (every `models/*.py`
basename appears in backend docs). Genuine prose gaps, all minor:

- Backend: `api/orgs/common/` (0 routes — shared guards/helpers dir, correctly
  uncounted but never named); `api/search/groups.py` (extra module beside
  router/schemas/service); `services/embedding_mappings/` (2 files, only
  mentioned as table names); `services/analytics/*` 11 of 12 files named only
  as a group; `backend/tests/{admin,keys,public_gateway,s1_boundary,s2_contract,
  analytics_api}/` subdirs entirely absent from test counts (cause of D2).
- Frontend: `store/` (auth/chatKey/theme stores — referenced indirectly via
  `api.ts:streamChat` key injection, never inventoried as a module);
  `proxy.ts` cookie gate (mentioned in passing only); `ReliabilityCard`,
  `KeyHealthSection`, `migrationProgress` component-level details below
  inventory granularity (acceptable — feature-level coverage holds).
- No full module (router/service/domain) is missing from both inventories.

## 7. UNTESTED-MODULE VERIFICATION (5 sampled from §8 gap list)

Dedicated-file test: does `backend/tests/**/test_<name>*.py` exist AND import
the module under test?

1. `services/reliability/reconcile.py` — NO dedicated file (only indirect via
   e2e/sweep tests). GAP CONFIRMED (unit-level).
2. `services/routing/selector.py` — NO dedicated file (indirect via
   `test_routing_budgets_p2.py`, `test_live_gateway_audit.py`). GAP CONFIRMED.
3. `services/clients/{s2,s3,s4}.py` — ZERO references in all 188 test files.
   GAP CONFIRMED (strongest; dormant cutover paths).
4. `core/crypto.py`, `core/egress.py` — no dedicated files (egress matched 23
   files only via generic "egress" proxy-env strings, not module tests). GAP
   CONFIRMED at unit level; both exercised indirectly via auth/provider tests.
5. `apps/{gateway_app,platform_app,runtime_app/*}` — NO dedicated boot test
   (covered only via monolith import). GAP CONFIRMED.

Counter-claims REJECTED (were listed as gaps but are covered): `search`
(D5), `scores` (D4), notifications API (D6), admin endpoints (D11).

## 8. FOUR NOTABLE FINDINGS — INDEPENDENT VERIFICATION

1. **Scores-no-consumer → REJECTED.** Test + frontend caller + UI panel all
   exist (D4). The "dead-end" label is an auditor error, not a finding.
2. **Port-collision trap (B132) → CONFIRMED.** `backend:` (`docker-compose.yml:25`
   `${BACKEND_PORT}:8000`) vs `platform-py:` (`:110` same port) with cutover
   comment (`:51-54` "stop `backend` before starting `platform-py`"). No test
   pins this. Genuine ops hazard, correctly reported.
3. **Rust media 501 (B111) → STATUS WRONG, substance confirmed.** Media IS
   unported (`routes.rs:1204-1206` → `not_implemented`, comment `:1187-1189`
   "INTENDED DELTA"), but wire status is **422**, not 501 (D3). Fix the spec,
   keep the finding.
4. **Spend degradations (B124/SpendSource) → CONFIRMED.** `SpendSource::{S3Snapshot,
   ValkeyFallback}` (`live.rs:55-116`), 50ms SLO (`live.rs:46`), Py fallback
   `postgres_spend` (`key_policy.py:139`), tolerant `call_sync default:274`.
   Matches both auditors; no discrepancy.

Plus BUG-6 (pre-bytes/post-bytes, `routes.rs:1022-1026`) re-observed verbatim —
correctly reported, no discrepancy.

## 9. GO / NO-GO FOR FREEZING THE FUNCTIONAL SPECIFICATION

**GO — with corrections (no re-audit required).**

- Reconciled totals: **453 endpoints (444 Py + 9 Rust), 100 tables, 132
  behaviors, 45 frontend routes, 188 test files, 440 Python modules,
  11 compose services.** All agree after the resolution table; no hidden scope.
- 15/15 backend + 10/10 frontend spot checks HIT. No orphan UI, no removable
  endpoint. The two auditors agree everywhere except the 12 items above, of
  which 5 are auditor errors in backend's favor (phantom gaps D4/D5, wrong
  status D3, bad counts D1/D2) — i.e. the system is *better* covered than
  reported, never worse.
- Conditions before freeze: (a) apply D1–D12 corrections to the two backend
  inventories (scores-removal recommendation struck, 501→422, counts fixed);
  (b) carry the 5 confirmed unit-level gaps (§7) into the spec as test debt,
  not scope risk; (c) keep port-collision + BUG-6 + SpendSource notes verbatim.
- Nothing found that invalidates either inventory's structure or the freeze.
