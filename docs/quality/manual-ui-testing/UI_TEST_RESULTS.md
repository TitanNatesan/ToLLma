# ToLLma UI Test Results — Wave A (auth + route smoke)

Date: 2026-11-30. Env: platform :8000 200, UI :3000 live, compose 9/9. Account: `tru@g.c`
(authorized dev-only; password never recorded).

## Auth matrix: 10/10 PASS

| Case | Result | Note |
|---|---|---|
| A1 valid login | PASS | Account absent → single authorized registration via `helpers.ts` signup+verify pattern, then UI login lands `/` composer |
| A2 invalid email | PASS | Stays `/login` + `login-error` |
| A3 invalid password | PASS | Stays + error |
| A4 empty submit | PASS | Native `required` validation |
| A5 password toggle | PASS | `password→text` |
| A6 logout | PASS | → `/login`, `/auth/me` 401 (prior false-positive corrected in-report) |
| A7 login-after-logout | PASS | Lands `/` composer |
| A8 refresh persistence | PASS | Stays authed |
| A9 nav consistency | PASS | Providers + chat render, no redirect |
| A10 protected logged-out | PASS | `/providers` → `/login` |

## Route smoke

- Logged-out: all session routes → `login-redirect` ✓; `/login`, `/auth/forgot-password`,
  `/legal`, `/health`, `/share/dead-token` render ✓; `/docs`, `/trust`, `/trust/security` →
  `/login` (D2 — intended per Shell allowlist; inventory corrected).
- Logged-in: 19/19 session routes render, incl. `/admin` correctly showing ForbiddenState
  for the non-admin test user.

## Defects from Wave A

- D1 (BLOCKER, fixed): `POST /auth/login` → 503 CACHE_ERROR. Root cause: split apps never called
  `configure_core_ports()` (only retired monolith did) → limiter dependency raised before handler.
  Fix: wiring in `platform_app` + `gateway_app` lifespan/create_app (reviewer APPROVED); restart;
  re-probe 422-not-503; browser re-run green. No recurrence.
- D2 (disposition): public-route redirect — intended (Shell `BARE_PATHS` authoritative); docs/trust-hub
  session-gated; legal/disclosure/subprocessors public. No code change.

## Wave B (providers/models/keys): CLEAN BILL

- Provider wizard: list + 6 platform cards (OPENAI, ANTHROPIC_MESSAGES, GEMINI, BEDROCK_CONVERSE,
  CUSTOM + SEARCH) render; per-type cred steps verified to pre-submit; real-vendor submit
  BLOCKED_EXTERNAL_DEPENDENCY (no authorized prod creds — by design, never faked).
- Custom provider vs local mock (`mock-server.ts` port on :4899, wizard → host.docker.internal:4899):
  validation success + 2 models discovered; subset registration (mock-disc-a); detail + reload
  persistence; refresh re-discovers unregistered mock-disc-b; pricing/capabilities shown;
  duplicate-prevention (no re-register control); composer lists mock-disc-a; toggle round-trips.
  Removal N-A (provider+model intentionally retained for downstream chat waves).
- API keys (own test key only, raw 60-char secret never logged): create+raw-once, copy, raw-once,
  list/search/persist, detail+analytics+budget, disable/enable + IP-rules view, rotate, delete
  (test data cleaned up). All PASS.

## Wave C (chat/conversations over mock): 1 NEW DEFECT, rest PASS

- Send/stream against mock contract: chunked paint, 14 tok (=8+6) header, usage + $ cost in
  intelligence panel. Regenerate ("Response 2 of 2"), continue w/ titled history, reload +
  logout/login persistence, empty/long/multiline validation, markdown strong+code, copy (26 chars),
  2-convo sidebar select both ways, own-convo cleanup verified via API (count=0 ×3).
- Error path (throwaway provider, dead host): clean "Generation failed: provider error 404" +
  details + Retry, single user msg, no dups; retry re-fails cleanly; throwaway deleted.
- `127.0.0.1:9` refused at create (422 SSRF guard) — positive security finding, not circumvented.
- Stop-generation N-A (mock streams instantly; stop-button exists per code).
- Intel panel present; empty Reasoning correct (mock sends no reasoning_content).

## Wave D (prompt logging/observability): CLEAN BILL

- Original state OFF (banner). Enable: confirm dialog → PUT 200 → banner gone after reload.
- 2 mock prompts → rows appear w/ request ID, provider/model, timestamps, status, tokens
  (14/8/6), latency 362ms, cost (unpriced $0 correct), metadata, TRACE + Copy + View-all-in-trace.
- Bodies null with captures off (by config); Input/Output render with captures on, matching text.
- Scores UI (add score), filters/search/pagination + empty state, OFF→no new rows + history kept,
  failed-filter honest-empty, no raw secrets anywhere (masked/label-only). Restored OFF; convos 0.

## Wave E (guardrails): 1 NEW DEFECT, rest PASS

- Inventory: Policies/Triggers/Templates tabs; 10 detection categories; evaluators
  (deterministic/laya/openai-moderation/jev/llm); monitor/warn/block; key-scoped UI lives in key
  context (absent here by design). CRUD: create/edit (VERSION 2 proves versioning)/toggle/delete PASS.
- Execution: harmless allowed; injection-class blocked 100% (runner + chat); boundary allowed;
  disabled→allowed; literal-block + multi-priority N-A (no such controls — not invented).
- Observability: trigger entry (policy/version/reason/confidence/latency/input excerpt) consistent
  with chat block; allowed evals correctly produce no entries.
- Runner label "allow: blocked (100%)" is contradictory copy (noted, verdict correct).

## Wave F1 (knowledge/memory/tools/traces/evals/budgets/analytics/prompts/agents)

- PASS: memory CRUD+search+recall+reload (with D5 workaround), tools registry/MCP + entry lifecycle,
  budgets pool lifecycle, analytics KPIs/tables/heatmap/export/range, prompts lifecycle + mock
  playground (in 8/out 6/$0), agents offered surface (versions/validation/bindings/inspector).
- BLOCKED_EXTERNAL_DEPENDENCY: KB create (no embedding model registered — `unknown
  embedding_model_id`, no platform default); agent test-invoke (model_call seam required).
- N-A: traces detail (no trace data from mock chats); eval run completion (async scorer absent);
  KB downstream (blocked); agent invoke (blocked).
- Leftover: 1 eval dataset undeletable (no UI control, API 405) — filed for triage.

## Wave F2 (orgs/admin/settings/notifications/static/palette): CLEAN BILL

- Orgs: personal-only user (0 memberships), invites empty render; [id]/accept/reject/leave N-A with reason.
- Admin: 13/13 sections ForbiddenState (permission handling proven); panels BLOCKED (no admin creds).
- Settings: 10 sections render; auto-scroll toggle persists + reverted; danger-zone view-only; embeddings
  section absent (under check — conditional vs missing).
- Notifications: list + empty state; mark-read correctly disabled with nothing unread; filters N-A.
- Static: /docs(+subpages), /trust(+security), /legal, /health render logged-in; dead-share error state;
  legal registry empty (env); command palette search+navigate works; palette-logout PRESENT and working
  (prior e2e skip is stale — flagged for un-skip in Wave H).

## Wave G (cross-module A–H): 7/8 PASS, 1 finding pending ruling

- A fresh-login→chat, B logging loop (10→14→14, OFF clean), C guardrail loop (block→trigger→
  delete→allowed), D UI 14 tok == API 8+6, F persistence loop, G auth redirects, H key lifecycle +
  server-resolved keys (N-A with evidence) — all PASS, own data cleaned (convos 0, pools [], OFF).
- E-usage FINDING (pending backend ruling): failed provider turn meters {4,1,5} @ $0 cost.
  Error handling itself clean; throwaway deleted.

## Wave H (full e2e): 220 passed / 28 failed / 34 skipped / 14 did-not-run (60 min)

- Full `npx playwright test` exit 1. palette-logout un-skipped (stale skip removed) → PASS standalone.
- 34 skips all legitimate (live creds/keys/admin/seeded fixtures/live media).
- 17 failures (Group A) caused by the mission's OWN Wave-B mock squatting :4899 in default-only
  mode (specs' startMockLLM hit EADDRINUSE and silently shared it — slow/think/cite modes absent).
  Test-env hygiene issue, not product: fix = kill squatter, re-run (in flight).
- 6 failures (Group B) env/seed-gated pre-existing: empty legal registry, mint_verify infra,
  admin creds, embedding registry, docker-restart path.
- 5 failures (Group C) need triage: analytics flake (passed on rerun), auth-provider forgot-password
  route/testid, composer-reload draft restore (stubbed backend), intelligence repo sync, navigation
  palette race (works manually — race candidate).
- 14 "did not run": unaccounted (no describe.skip found); recorded as limitation.
- D3-candidates: none (no 200-then-silence signature anywhere).

## Provider inventory anomaly (resolved, harmless)

- Mid-mission the mock provider appeared absent (API `[]`); direct DB read showed the live row all
  along, then a second read showed the ORIGINAL Wave-B row soft-deleted and an equivalent
  re-registration live. All rows owner-scoped to tru@g.c; e2e users own only their own rows —
  no cross-user leak, no mass wipe. Original deleter unidentified (all lane cleanups were ordered
  ID-scoped; likely an over-broad cleanup selector somewhere). Current state GOOD: exactly one live
  mock provider + model; all throwaways correctly soft-deleted. Lesson enforced: ID-scoped deletes
  only, verified by API truth.
- D8 retest take 1 ran against pre-fix container code (STILL-OPEN reading invalid for the fix);
  services restarted to pick up finalize.py; retest queued.

## Rerun resolutions

- restart.spec: GREEN 2/2 after key provisioning (`key_id` from KeyCreated envelope; TEST-GAP — gateway key mandate postdates the spec). Includes real `docker compose restart` + persistence verified.
- D10 auth-provider: green 7/7 after logged-out precondition fix. D11: browser + spec green.
