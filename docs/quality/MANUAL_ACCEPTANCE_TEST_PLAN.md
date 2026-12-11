# Manual Acceptance Test Plan — ToLLms (local, `rust-dev`)

Owner-executed. The owner runs every test below, fills in **Actual / Pass-Fail / Evidence**,
and signs §E. Nothing in this plan is pre-marked passed: automated/browser QA evidence is
cited as *prior evidence* only, never as a substitute for the owner's run.

Source discipline: every test traces to implementation evidence (`file:line` or tracker row).
Workflows with no implementation are not tested — they are listed honestly in §B.4 / §D.3.

Branch: `rust-dev`. Tracker of record:
`docs/quality/AUTONOMOUS_REQUIREMENT_COMPLETION_TRACKER.md` (reconciles
`docs/quality/REQUIREMENT_TRACKER.md` Part 9, `FINAL_PRODUCTION_READINESS_REPORT.md`,
`SECURITY_ACCEPTANCE_REPORT.md`, `FINAL_ARCHITECTURE_VERIFICATION.md`).

---

## A. Environment setup (do this first, in order)

### A.1 Prereqs

- Docker + compose, Node (frontend), Python `.venv` (backend tooling only).
- Repo checkout on branch `rust-dev`, clean `git status` noted before starting.

### A.2 Configure env (placeholders only — never paste real secrets here)

```bash
cp .env.example .env
```

- Reference: `docs/quality/CI_SETUP_GUIDE.md:12,24-25,45-47` (CI uses `cp .env.example .env`; zero `secrets.*` references).
- Port variables (from `.env.example`): `FRONTEND_PORT=3000`, `BACKEND_PORT=8000`,
  `GATEWAY_PORT=8101`, `RUNTIME_PORT=8102`, `RUST_GATEWAY_PORT=8103`, `POSTGRES_PORT=5432`, `VALKEY_PORT=6379`.
- QA-account credentials: **do not copy any secret value into this plan or any chat/log.**
  The dedicated local QA account (EX-05, VERIFIED) is `qa-local-20261210T081824Z@example.com`;
  its password/tokens live only in the gitignored local env file (mode 600) referenced by the
  provisioning lane — e.g. the `.venv/.env`-style gitignored file on the test machine.
  Point at the file path, never at values. If the file is missing, stop and re-provision
  per EX-05 before running any authed test.

### A.3 Start local stack

Default (day-to-day split services; bare `up` skips `monolith`-profile services by design):

```bash
docker compose -p tollms up -d
```

Variants (do not run simultaneously with the default stack on the same ports):

```bash
# Monolith profile (monolith backend + compose frontend; see compose:441,448)
docker compose -p tollms --profile monolith up -d
# Rust-gateway profile check (config only; traffic cutover NOT authorized, EX-01)
docker compose -p tollms --profile rust-gateway config --quiet
docker compose -p tollms config --quiet
```

Reference: `docker-compose.yml:11,27,34,98,135,141,441` (profiles, host-publish, loopback-only 8103);
`FINAL_ACCEPTANCE_REPORT.md:87` (startup command).

### A.4 Start frontend (host dev server — compose frontend is superseded)

```bash
cd frontend && npm run dev
# serves http://localhost:3000 (see frontend/package.json:7)
```

Note: tracker records host `next dev :3000` was twice reaped by the harness (NEW-QA-1
recurrence, tracker lines 139-141/167-169). If `:3000` is down, restart it here first —
that is an environment event, not an app defect.

### A.5 Health checks (all must be green before testing)

```bash
curl -fsS http://localhost:8000/health
curl -fsS http://localhost:8000/health/ready
curl -fsS http://localhost:3000/health
```

Reference: `backend/src/tollms/api/health/router.py:60,65,113`
(`GET /health`, `GET /health/ready`, `GET /health/cache`);
compose healthchecks hit `http://localhost:8000/health/ready`
(`docker-compose.yml:51,119,200`).
Log the HTTP status + body summary of each in ENV-03.

### A.6 Safe test-data reset (read this — then mostly do nothing)

- **Do not** wipe, migrate, reseed, or `DROP` the shared dev database.
- Automated suites isolate themselves (`backend/tests/conftest.py:11-12,26-28`:
  `VALKEY_DB` forced off 0 → `15`; `TOLLMS_TEST_DB` defaults to `tollms_test`).
  Manual testing needs no reset: use the QA account and throwaway entities
  (create → verify → delete/revoke), which is what the tests below do.
- If the QA account state is ever suspect, re-run the EX-05 lifecycle
  (signup→verify→login→refresh→logout→401) rather than touching the DB.
  No destructive DB command is authorized by this plan.

### A.7 Setup checklist (owner fills in)

| ID | Check | Expected | Actual | Pass/Fail | Evidence |
|---|---|---|---|---|---|
| ENV-01 | `cp .env.example .env` + `docker compose -p tollms config --quiet` exit 0 | exit 0, no output | | | |
| ENV-02 | `docker compose -p tollms up -d` then all expected services Up/healthy | postgres/valkey/platform-workspace (+sidecars) healthy | | | `docker compose -p tollms ps` output |
| ENV-03 | §A.5 health curls | 200 on `/health`, `/health/ready`, `:3000/health` | | | status + body summary |
| ENV-04 | QA-account login works (see MAT-01) | login 200, session cookies set | | | Set-Cookie names only, no values |

---

## B. Functional scenarios (implemented workflows only)

Conventions: **Preconditions** assume §A green. **Inputs** are literal except
`<QA_PASSWORD>` (read from the gitignored env file, never written down) and
`<ids>` created during the run. Every test ends with blank **Actual / Pass-Fail /
Evidence** columns for the owner.

### B.1 Authentication + routing gates

| ID | Req | Title + prior evidence |
|---|---|---|
| MAT-01 | EX-05 | Login→refresh→logout→401 lifecycle. *Prior: browser+API QA PASS (tracker EX-05).* |

- Preconditions: ENV-01..04 stack green; QA account exists.
- Steps:
  1. Open `http://localhost:3000/login`. Expect login form renders (unauthenticated public path — `frontend/src/lib/public-paths.ts:20-34`, `frontend/src/proxy.ts:7-19`).
  2. Log in as the QA account. Expect redirect into the app shell; session cookies set (2 httpOnly + presence marker per EX-05; record cookie **names** only).
  3. Refresh the page. Expect still authenticated, identity resynced (FE-01: owner-stamped chat, refresh resync).
  4. Log out. Expect redirect to `/login`.
  5. `curl` an authed API (e.g. `GET http://localhost:8000/api/v1/conversations`) with no cookies. Expect `401`.
- Expected: steps 1–5 exactly as above; no token readable in `localStorage` (FE-02 httpOnly-only).
- Trace: `backend/src/tollms/api/auth/router.py:65,89,120,181,201,218` (signup/verify/login/refresh/logout/me); `frontend/src/app/login/page.tsx`; tracker EX-05, FE-01, FE-02.
- Actual: | Pass/Fail: | Evidence: |

| ID | Req | Title + prior evidence |
|---|---|---|
| MAT-02 | NEW-QA-2 | Anonymous unknown route redirects to login. *Prior: curl 307 PASS, expectation corrected by-design.* |

- Preconditions: logged out (or incognito window).
- Steps:
  1. Visit `http://localhost:3000/this-route-does-not-exist-xyz`.
  2. Observe the response (expect HTTP `307` to `/login` — auth gate runs before route existence is consulted).
- Expected: redirect to `/login`; the 404 boundary is **authed-only by design** and is covered in MAT-03.
- Trace: `frontend/src/proxy.ts:15-18`; `frontend/src/lib/public-paths.ts`; tracker NEW-QA-2.
- Actual: | Pass/Fail: | Evidence: |

| ID | Req | Title + prior evidence |
|---|---|---|
| MAT-03 | NEW-QA-2 | Authed unknown route shows 404 boundary (content verified; visual screenshot BLOCKED). |

- Preconditions: logged in as QA account (MAT-01).
- Steps:
  1. While authenticated, visit `http://localhost:3000/this-route-does-not-exist-xyz`.
  2. Expect the app's 404 boundary (`not-found.tsx` strings). *Prior HTTP+content proof 2026-12-10 recorded exact `not-found.tsx` strings; visual screenshot remains BLOCKED-ENV (no browser extension) — owner confirms visually if able, else confirms strings + status.*
- Expected: 404 boundary content renders inside the app (not a redirect, not a blank page).
- Trace: `frontend/src/app/not-found.tsx`; tracker NEW-QA-2.
- Actual: | Pass/Fail: | Evidence: |

### B.2 Public surfaces (no login)

| ID | Req | Title + prior evidence |
|---|---|---|
| MAT-04 | SEC-11/FE-03 | Trust + security pages render anonymously. *Prior: public-surface QA gated PASS.* |

- Preconditions: logged out.
- Steps:
  1. Visit `/trust/security`, `/trust/disclosure`, `/trust/subprocessors` (each).
  2. Visit `/health`.
- Expected: each renders content with HTTP 200; no redirect to `/login` (all in `PUBLIC_PATHS`).
- Trace: `frontend/src/app/trust/security/page.tsx` (+ siblings); `frontend/src/app/health/page.tsx`; `frontend/src/lib/public-paths.ts:20-34`.
- Actual: | Pass/Fail: | Evidence: |

| ID | Req | Title + prior evidence |
|---|---|---|
| MAT-05 | Platform-legal | Legal documents list + detail render; acceptance requires login. |

- Preconditions: logged out for step 1; logged in for step 3.
- Steps:
  1. Visit `/legal` logged out. Expect document list renders (`GET /api/v1/legal/documents`).
  2. Open one document (`/legal/[slug]`). Expect body renders.
  3. Log in and accept the document (acceptance control if shown). Expect acceptance recorded (`POST /api/v1/legal/documents`, `POST /acceptances`, `GET /acceptances/me`).
- Expected: list + body visible anonymously; acceptance only authed.
- Trace: `backend/src/tollms/api/legal/router.py:15,21,27,37,48,54`; `frontend/src/app/legal/page.tsx`; `frontend/src/app/legal/[slug]/page.tsx`.
- Actual: | Pass/Fail: | Evidence: |

| ID | Req | Title + prior evidence |
|---|---|---|
| MAT-06 | Share-links | Public share link renders without login. |

- Preconditions: logged in as QA account (to create the share); then logged out (to view it).
- Steps:
  1. Create a share for an existing conversation (UI share control or `POST /api/v1/shares`). Record the returned token (token string is single-use-visible output, not a stored secret — do not reuse across sessions).
  2. In an incognito window, open `/share/<token>`. Expect the shared conversation renders (`GET /api/v1/shares/public/{token}`).
- Expected: public view works with no session; no user/credential data beyond the shared content (SEC-11 by design).
- Trace: `backend/src/tollms/api/shares/router.py:17,26,56,65`; `frontend/src/app/share/[token]/page.tsx`.
- Actual: | Pass/Fail: | Evidence: |

### B.3 Core app workflows (authenticated)

| ID | Req | Title + prior evidence |
|---|---|---|
| MAT-07 | Workspace-conv | Conversations list + detail open. *Prior: conv-intel:37 e2e PASS; manage:38 PASS.* |

- Preconditions: logged in.
- Steps:
  1. Open `/` (or `/c/[conversationId]` for a known QA conversation).
  2. Expect conversation list renders; open one; expect messages render.
- Expected: list + detail with no console errors blocking render.
- Trace: `backend/src/tollms/api/conversations/router.py:31`; `frontend/src/app/c/[conversationId]/page.tsx`; tracker WORKSPACE.
- Actual: | Pass/Fail: | Evidence: |

| ID | Req | Title + prior evidence |
|---|---|---|
| MAT-08 | Workspace-prompts | Prompts list + detail + playground render. |

- Preconditions: logged in.
- Steps:
  1. Open `/prompts`. Expect list renders (`/api/v1/prompts`).
  2. Open one prompt (`/prompts/[id]`). Expect detail + `Playground` renders.
- Expected: no missing-component errors; playground interactive elements present.
- Trace: `backend/src/tollms/api/prompts/router.py:31`; `frontend/src/app/prompts/page.tsx`; `frontend/src/app/prompts/[id]/page.tsx`; `frontend/src/app/prompts/components/Playground.tsx`.
- Actual: | Pass/Fail: | Evidence: |

| ID | Req | Title + prior evidence |
|---|---|---|
| MAT-09 | Workspace-evals (fail-closed) | Eval dataset/run UI surfaces honest NO_EXECUTOR behavior (BE-04 HOLD). |

- Preconditions: logged in.
- Steps:
  1. Open `/evals`, open one dataset (`/evals/[id]`).
  2. Start a run via `StartRunDialog` (any `target_type` + `target_id`; leave Model ID empty).
  3. Observe the run outcome. Expect a **visible `NO_EXECUTOR` / `last_error` failure, never a fabricated score** (`worker.py:122-128`).
- Expected: fail-closed and loud. **Do not** expect real model execution — there is none by product HOLD (see §B.4 UNAV-01).
- Trace: `backend/src/tollms/api/evals/router.py:29,115-125`; `frontend/src/app/evals/page.tsx`; `frontend/src/app/evals/[id]/page.tsx:754-783`; `docs/quality/BE-04_PRODUCT_DECISION.md` §§1.1, 4.
- Actual: | Pass/Fail: | Evidence: |

| ID | Req | Title + prior evidence |
|---|---|---|
| MAT-10 | Providers | Providers page + catalog render. |

- Preconditions: logged in. (Note: QA user has 0 providers/models by prior finding — FE-18 LIVE test-1 recorded this; do not expect live-model data.)
- Steps:
  1. Open `/providers`. Expect page + catalog browser render, empty-state (not error-state) when no providers exist.
- Expected: 200 render; no 500; empty state is correct for the QA account.
- Trace: `backend/src/tollms/api/providers/router.py:28`; `frontend/src/app/providers/page.tsx`.
- Actual: | Pass/Fail: | Evidence: |

| ID | Req | Title + prior evidence |
|---|---|---|
| MAT-11 | Keys | API-key create → list → revoke lifecycle. |

- Preconditions: logged in.
- Steps:
  1. Open `/api-keys`. Expect list renders.
  2. Create a throwaway key. Record its prefix only.
  3. Revoke/delete the throwaway key. Expect it disappears from the list.
- Expected: create + revoke round-trip; revoked key no longer listed.
- Trace: `backend/src/tollms/api/keys/router.py:32`; `frontend/src/app/api-keys/page.tsx`.
- Actual: | Pass/Fail: | Evidence: |

| ID | Req | Title + prior evidence |
|---|---|---|
| MAT-12 | Analytics | Analytics dashboard renders KPIs + tables. |

- Preconditions: logged in.
- Steps:
  1. Open `/analytics`. Expect KPI cards + tables render (`/api/v1/analytics`).
- Expected: dashboard renders; zero-data states show as empty, not errors.
- Trace: `backend/src/tollms/api/analytics/router.py:30`; `frontend/src/app/analytics/page.tsx`; `frontend/src/app/analytics/format.ts`.
- Actual: | Pass/Fail: | Evidence: |

| ID | Req | Title + prior evidence |
|---|---|---|
| MAT-13 | Prompt-logs | Prompt-logs page renders. |

- Preconditions: logged in.
- Steps:
  1. Open `/prompt-logs`. Expect list/settings render (`/api/v1/prompt-logs`).
- Expected: page renders; settings controls present.
- Trace: `backend/src/tollms/api/prompt_logging/router.py:25`; `frontend/src/app/prompt-logs/page.tsx`.
- Actual: | Pass/Fail: | Evidence: |

| ID | Req | Title + prior evidence |
|---|---|---|
| MAT-14 | Traces | Traces list + detail render. |

- Preconditions: logged in.
- Steps:
  1. Open `/traces`. Expect list renders.
  2. Open one trace (`/traces/[id]`). Expect detail renders.
- Expected: list + detail, no route errors.
- Trace: `backend/src/tollms/api/traces/router.py:15`; `frontend/src/app/traces/page.tsx`; `frontend/src/app/traces/[id]/page.tsx`.
- Actual: | Pass/Fail: | Evidence: |

| ID | Req | Title + prior evidence |
|---|---|---|
| MAT-15 | Memory/KB | Memory page + knowledge base list/detail render. |

- Preconditions: logged in.
- Steps:
  1. Open `/memory`. Expect page renders (`/api/v1/memory`).
  2. Open `/knowledge`. Expect list renders; open one item (`/knowledge/[id]`).
- Expected: all three routes render without errors.
- Trace: `backend/src/tollms/api/memory/router.py:23`; `backend/src/tollms/api/kb/router.py:31`; `frontend/src/app/memory/page.tsx`; `frontend/src/app/knowledge/page.tsx`; `frontend/src/app/knowledge/[id]/page.tsx`.
- Actual: | Pass/Fail: | Evidence: |

| ID | Req | Title + prior evidence |
|---|---|---|
| MAT-16 | Tools | Tools page (MCP + secrets sections) renders. |

- Preconditions: logged in.
- Steps:
  1. Open `/tools`. Expect MCP-servers + secrets sections render (`/api/v1/tools`, `/api/v1/mcp-servers`).
- Expected: sections present; no secret values displayed.
- Trace: `backend/src/tollms/api/tools/router.py:33-34`; `frontend/src/app/tools/page.tsx`.
- Actual: | Pass/Fail: | Evidence: |

| ID | Req | Title + prior evidence |
|---|---|---|
| MAT-17 | Orgs | Organization detail renders (members/teams/budget/audit sections). |

- Preconditions: logged in as QA account (role `user`).
- Steps:
  1. Open `/organizations/[id]` for the QA account's org.
  2. Expect members/teams/budget/audit sections render per available permissions.
- Expected: page renders; sections the QA role may not see show permission states, not crashes.
- Trace: `backend/src/tollms/api/orgs/router.py:29` (+ `members/teams/budgets/audit` sub-routers); `frontend/src/app/organizations/[id]/page.tsx`; `frontend/src/app/organizations/invites/page.tsx`.
- Actual: | Pass/Fail: | Evidence: |

| ID | Req | Title + prior evidence |
|---|---|---|
| MAT-18 | Guardrails/agents/admin | Guardrails, agents, admin, notifications, settings pages render per role. |

- Preconditions: logged in.
- Steps:
  1. Visit `/guardrails`, `/agents`, `/notifications`, `/settings` (each).
  2. Visit `/admin` and `/analytics` (admin-gated; as QA role `user`, expect the app's permission/empty state, not a crash).
- Expected: permitted pages render; admin-gated pages show access handling, never a stack trace.
- Trace: `backend/src/tollms/api/guardrails/router.py:28`; `backend/src/tollms/api/agents/router.py:31`; `backend/src/tollms/api/admin/router.py:19`; `frontend/src/app/guardrails/page.tsx`; `frontend/src/app/agents/page.tsx`; `frontend/src/app/admin/page.tsx`; `frontend/src/app/notifications/page.tsx`; `frontend/src/app/settings/page.tsx`.
- Actual: | Pass/Fail: | Evidence: |

### B.4 Explicitly UNAVAILABLE (do not test as if working)

| ID | Requirement | Why unavailable | What the owner should confirm instead |
|---|---|---|---|
| UNAV-01 | BE-04 eval executor | HOLD by owner decision: no executor exists; unwired runs fail closed `NO_EXECUTOR` (`docs/quality/BE-04_PRODUCT_DECISION.md` §4; tracker BE-04 BLOCKED_EXTERNAL). | Confirm MAT-09 fail-closed behavior; do not attempt real eval execution. |
| UNAV-02 | EX-01 traffic cutover / RW-17 differential harness | NOT APPLICABLE locally; 6 cutover gates open (`docs/quality/CUTOVER_CHECKLIST.md` Gates 1–6; tracker EX-01 DEFERRED, RW-17 READY_FOR_IMPLEMENTATION). | Confirm `rust-gateway config` parses; do not switch traffic. |
| UNAV-03 | EX-06 production deploy / IN-03 prod images | No prod target exists (tracker EX-06 DEFERRED); prod Dockerfiles still open (IN-03 READY_FOR_IMPLEMENTATION). | Local dev images only. |
| UNAV-04 | Authed visual halves (FE-01 switch-back visuals, FE-11 cancel-click visuals, NEW-QA-2 screenshot) | BLOCKED-ENV: browser skill permission denied + paired browser offline; `:3000` must be owner-started (tracker lines 160-169; FE-11 reviewer note "visual cancel-clicks blocked-ENV"). | Owner may attach screenshots manually; content-level assertions (MAT-03) stand in. |
| UNAV-05 | LIVE provider-backed generation smoke | QA user has 0 providers/models; seeding correctly refused without an owner-attached callable test model (tracker FE-18: "owner-action: attach any callable test model"). | MAT-10 empty-state stands in until owner attaches a test model. |

---

## C. Test-record fields (how to fill in)

Each MAT/NEG row above already carries: unique ID, requirement ID, preconditions,
exact steps, inputs, and expected result. The owner adds three fields per row:

- **Actual:** what observably happened (status codes, rendered content, cookie names — never secret values).
- **Pass/Fail:** `PASS` only if every Expected line held; otherwise `FAIL` with the diverging line named.
- **Evidence:** command + exit code, screenshot path, or log excerpt supporting the verdict.

Traceability rule: a `PASS` must cite the implementation evidence already listed in the
row (router `file:line`, page path, or tracker ID) plus the owner's run artifact.
Prior automated QA (vitest/tsc/cargo/pytest counts in the tracker) is context, not a verdict.

---

## D. Negative + boundary set

### D.1 Negative (must-fail-safely) tests

| ID | Req | Test |
|---|---|---|
| NEG-01 | AUTHZ/401-oracle | Logged out, `curl http://localhost:8000/api/v1/conversations` (no cookies). Expect `401`, and identical `401` shape for a nonexistent top-level API path (no existence oracle). Trace: `auth/router.py:201,218`; tracker AUTHZ. Actual: \| Pass/Fail: \| Evidence: |
| NEG-02 | FE-02 cookie-only | While logged in, open devtools → Application → Local Storage. Expect **no** auth token in `localStorage` (httpOnly-only; FE-02 VERIFIED). Trace: tracker FE-02. Actual: \| Pass/Fail: \| Evidence: |
| NEG-03 | BE-17 CSRF posture | Logged in, `POST` a state-changing API (e.g. create throwaway API key) with `Origin: https://evil.example` via curl. Expect rejection by the Origin/Referer middleware (BE-17 VERIFIED: middleware on monolith+platform+gateway; 37 tests green). Trace: tracker BE-17. Actual: \| Pass/Fail: \| Evidence: |
| NEG-04 | Shares revoke | Create share → regenerate/revoke it (`POST /api/v1/shares/{share_id}/regenerate` or delete) → open old `/share/<token>` incognito. Expect fail-closed (404/gone), never the content. Trace: `shares/router.py:56`; SEC-11. Actual: \| Pass/Fail: \| Evidence: |
| NEG-05 | Double-submit / idempotency | Double-click create (API key or share) twice in quick succession. Expect no duplicate side effect beyond the designed single-flight/adopt semantics (E2E-APP-001 adopt proven server-side for regeneration). Trace: tracker E2E-APP-001; `gateway/router.py:68-129`. Actual: \| Pass/Fail: \| Evidence: |
| NEG-06 | BE-04 dishonest-override | In `StartRunDialog`, enter a Model ID override and start the run. Expect either `422` with an actionable message or silent-drop-free fail-closed outcome — never a score that pretends the override executed (`BE-04_PRODUCT_DECISION.md` §2.2; `page.tsx:819-827` vs `service.py:145-156`). Actual: \| Pass/Fail: \| Evidence: |

### D.2 Boundary / worst-case tests

| ID | Req | Test |
|---|---|---|
| BND-01 | Pagination | Open a long conversation / long list (conversations, traces, prompt-logs). Expect bounded load, no hung request (BE-14 windowed-load still READY_FOR_IMPLEMENTATION — record slowness as FAIL with timings, not as a crash). Trace: tracker BE-14. Actual: \| Pass/Fail: \| Evidence: |
| BND-02 | Empty states | With the QA account's zero-provider/zero-data state, visit `/providers`, `/analytics`, `/api-keys`. Expect deliberate empty states, no 500s, no infinite spinners. Trace: tracker FE-18 (0 providers/models recorded). Actual: \| Pass/Fail: \| Evidence: |
| BND-03 | Long/odd input | Create a prompt/conversation title with 500+ chars + non-Latin/emoji text. Expect stored + rendered without layout breakage or 500. (Mirrors `test-catalog/BOUNDARY_AND_WORST_CASES.md`.) Actual: \| Pass/Fail: \| Evidence: |
| BND-04 | Stale session | Delete session cookies manually (or wait out expiry), then navigate in-app. Expect redirect to `/login` (proxy presence-cookie gate), never a half-rendered authed shell. Trace: `proxy.ts:7-19`; `public-paths.ts`. Actual: \| Pass/Fail: \| Evidence: |

### D.3 Deferred/out-of-scope negatives (recorded, not executed)

- Prod-secret rotation (EX-02): no rotation of dev secrets is performed by this plan; procedure exists in `LOCAL_SECRETS_AUDIT.md` runbook. Confirm no prod keys were touched: PASS by inspection.
- Schema-per-service split enforcement (DB-05/06): DEFERRED_WITH_APPROVAL — follow the approved plan's migration gates only; this plan issues no migration.
- Network isolation/TLS/metrics/prod images (IN-03/08/09/12): READY_FOR_IMPLEMENTATION — not acceptance-tested here.

---

## E. Acceptance summary (owner completes)

### E.1 Counts

| Group | Total | PASS | FAIL | BLOCKED-ENV | UNAVAILABLE (by design) |
|---|---|---|---|---|---|
| ENV setup (ENV-01..04) | 4 | | | | — |
| Functional (MAT-01..18) | 18 | | | | — |
| Negative (NEG-01..06) | 6 | | | | — |
| Boundary (BND-01..04) | 4 | | | | — |
| Unavailable (UNAV-01..05) | 5 | — | — | — | 5 |
| **Total** | **37** | | | | 5 |

### E.2 Coverage gaps (known before the run)

1. Authed visual halves (UNAV-04) — content assertions stand in; owner screenshots optional.
2. LIVE provider-backed generation (UNAV-05) — needs owner-attached callable test model (FE-18 unblock).
3. BE-14 whole-conversation load (BND-01) — implementation still open; slowness is data, not failure of the plan.
4. Cutover/prod/eval-executor (UNAV-01..03) — unavailable by owner decision, not by test failure.

### E.3 Sign-off

- Owner name / date:
- Verdict (CIRCLE ONE): ACCEPT / ACCEPT WITH FOLLOW-UPS (list IDs) / REJECT (list failing IDs)
- Follow-ups / defect references (`file:line` + evidence per item):

---

## F. Secret-safety self-check (for the plan author, already performed)

- `rg -i "password|passwd|secret value|BEGIN.*PRIVATE|sk-|Bearer [A-Za-z0-9]{8}" docs/quality/MANUAL_ACCEPTANCE_TEST_PLAN.md` → no hits (QA email address and cookie/token **names** only; `<QA_PASSWORD>` placeholder; no values).
- No `git` ops, no source/config/compose/env edits performed to write this plan.
