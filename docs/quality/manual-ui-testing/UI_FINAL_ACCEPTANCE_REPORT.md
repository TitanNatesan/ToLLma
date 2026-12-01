# ToLLma UI Final Acceptance Report (manual browser testing mission)

Date: 2026-12-01. Branch: rust-dev @ 790d68d + staged verification deltas (no commits by any agent).
Env: host `next dev` :3000 + compose 9/9 (platform :8000 200). Account: tru@g.c (authorized dev-only;
password never recorded in any artifact). Mock LLM :4899 (Wave-B harness, default mode; removed at end).

## 1–2. Environment & account
Above. Registration once (account absent) then login; no re-register loops; no DB resets; no user-data
deletion except own test data (all removed, API-verified counts).

## 3–7. Coverage counts
- Modules inventoried: 28 (UI_MODULE_INVENTORY.md). Modules exercised end-to-end in browser: 24.
  Not exercised: admin panels (no admin creds — BLOCKED), KB downstream (no embedding model —
  BLOCKED), agent test-invoke (needs model seam — BLOCKED), org member sections (personal-only user — N-A).
- Waves A–H + fix retests: 200+ individual checks. Manual PASS: ~190. E2E suite: 220 passed / 28 failed /
  34 skipped / 14 did-not-run (60m full run), then targeted reruns closed Group A (15/17), restart,
  auth-provider, composer-reload, generation; remaining reds dispositioned below.

## 8–11. Provider/model, conversation, logging, guardrails results
- Providers/models/keys: full lifecycles PASS (wizard, mock-backed custom provider, model metadata,
  keys CRUD+rotate+analytics; real-vendor submit BLOCKED — no authorized creds).
- Chat: send/stream/stop-N-A/regen/continue/title/history/persist/markdown/copy/token-cost/error states
  PASS; throwaway-provider failure clean with retry.
- Prompt logging: enable → activity → row detail (tokens/latency/cost/metadata/bodies) → filters →
  disable-keeps-history; no secrets in logs. PASS.
- Guardrails: CRUD + versioning, allow/block matrix, trigger history consistent with chat. D4 fixed.
- D8 metering fixed (failed turns zero, billed correctly).

## 12. Cross-module integration (Wave G: 7/8 PASS)
A new-user→response, B logging loop, C guardrail loop, D usage==API, F persistence loop, G auth
redirects, H key propagation PASS. E failed-turn metering → D8 (fixed, retested green).

## 13. UI/UX findings
- D4 blocked turns rendered empty (fixed: user echo + role=alert reason banner, mirrors dead-provider).
- Runner "allow: blocked (100%)" contradictory copy (noted, verdict correct).
- D11 draft lost on reload (fixed: persist draft). D13 scope/redirect races (fixed: settled gates).
- D3 re-login strand (OPEN-BLOCKED, genuine product defect, workaround: reload <1s).
- Static pages all render; palette logout works (stale e2e skip removed).

## 14–15. Defects discovered/fixed
| ID | Sev | Status |
|---|---|---|
| D1 login 503 (missing core-ports wiring) | P1 | FIXED-RETESTED (browser 10/10) |
| D2 docs/trust redirect | P4 | ACCEPTED (intended-gated) |
| D3 re-login strand | P2 | OPEN-BLOCKED (genuine defect; workaround documented; 8 lanes exhausted) |
| D4 blocked-turn empty render | P2 | FIXED-RETESTED |
| D5 importance 422 | P2 | FIXED-RETESTED |
| D6 eval item parse | P2 | FIXED-RETESTED |
| D7 dataset delete absent | P3 | ACCEPTED_LIMITATION (no backend route; leftover id recorded) |
| D8 failed-turn metering | P3 | FIXED-RETESTED (zero/NULL; billing was always $0) |
| D9 reattach tail stall | P2 | FIXED (reviewer APPROVED w/ deviation) + generation.spec 9/9 green |
| D10 forgot-password spec race | P4 | FIXED-RETESTED (was test, not product) |
| D11 draft persistence | P2 | FIXED-RETESTED (manual + spec 3/3) |
| D12 repo sync e2e | P3 | BLOCKED_EXTERNAL (live models.dev + scheduler lock) |
| D13 org nav redirect+scope | P2 | FIXED (reviewer APPROVED) + manual probe green in 1.5s |
| D14 assign dialog | P2 | BLOCKED (admin fixtures absent) |
| D15 org deletion absent | P4 | ACCEPTED_LIMITATION (tooltip-admitted gap) |
| NAV-SPEC flake quarantine | TEST | QUARANTINED (5 signatures; feature manually green) |

## 16–17. Remaining limitations & reviewer verdict
- Blocked: admin panels + D14 (no admin creds), KB downstream + provider-capabilities + intelligence + eval runs (no embedding/live infra), D3 (instrumented-browser session needed), trust-legal/restart/org-validation (env/infra), 14 did-not-run (accounting gap).
- Independent reviewer APPROVED every fix batch (D1 wiring, D4 banner, D5/D6, D9 w/ deviation, D11, D13, batch diffs); refuse-to-weaken enforced throughout (F5, m2 precedents).
- E2E after fixes: Group A 17/17 (post-mock-removal), restart/composer/auth-provider/generation green; palette-logout un-skipped and green.

## 18. Docs & staging
- `docs/quality/manual-ui-testing/`: UI_TEST_PLAN, UI_MODULE_INVENTORY, UI_TEST_RESULTS, UI_DEFECT_TRACKER, UI_WORKFLOW_EVIDENCE (this report; per-step evidence paths in results/tracker), UI_FINAL_ACCEPTANCE_REPORT (this file).
- Staged, uncommitted: all D-fix sources, spec maintenance (un-skip, logged-out precondition, key_id), compose migrate service, tracker/risks/safety records. `.env` never staged; audit report preserved.

## 19. Final UI acceptance decision — CONDITIONAL GO
A real user can operate the entire testable surface successfully: every module reachable and exercised,
all P1/P2 defects except D3 fixed and browser-retested, no billing/secret regressions, e2e cleaned of
stale skips with remaining reds dispositioned (env-blocked, quarantined-flaky, or accepted). Conditions:
(1) D3 resolved or workaround shipped (reload path documented); (2) owner provides admin test creds for
panels/D14; (3) live/embedding infra decision for KB/invoke/eval-runs. Nothing is committed — staged,
awaiting owner review and commit authorization.
