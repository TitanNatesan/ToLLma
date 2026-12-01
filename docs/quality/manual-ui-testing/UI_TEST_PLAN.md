# ToLLma UI Test Plan (manual browser validation)

Mission: prove a real user can operate the entire app through the UI. Browser-first; API/DB only as
supplementary persistence evidence. Fix-and-retest loop per defect (Phase 9); independent review per fix.
Statuses: PASS / FAIL / BLOCKED_EXTERNAL_DEPENDENCY / NOT_APPLICABLE / ACCEPTED_LIMITATION.

## Environment

- Frontend: host `next dev` http://localhost:3000 (Playwright `baseURL`, workers 1, retries 0,
  `tests/auth.setup.ts` → `tests/.auth/state.json`).
- Backend: `platform-workspace` http://localhost:8000 (compose 9/9 healthy at mission start).
- Test account: `tru@g.c` (+ authorized password, never recorded in any artifact).
  Rules: login if exists, never re-register-loop; no DB resets; no user-data deletion; no credential
  exposure in logs/screenshots/reports/commits; env/runtime injection for credential handling.

## Waves (sequential — one authenticated session, no interference)

| Wave | Scope | Entry criteria |
|---|---|---|
| A — Auth + smoke | Register/login (valid/invalid/empty/toggle/logout/persist/refresh/protected routes), then LOAD every route in the inventory, screenshot, record load-time failures | Env green (done) |
| B — Providers/models/keys | Provider wizard per type (up to credential step; BLOCKED where no authorized creds), model register/select/remove, API-key CRUD + rotate + analytics | A green |
| C — Chat/conversations | New chat, send/stream/stop/regen/branch/edit/delete, history persist, sidebar, intelligence panel, markdown/code, usage/cost display | B: at least one executable model or BLOCKED verdict |
| D — Prompt logs/observability | Enable/disable logging, activity → log detail (tokens/latency/cost/metadata), filters/search/pagination, redaction check | C activity or seeded activity |
| E — Guardrails | Policies CRUD, templates, triggers; execution matrix (allow/block/boundary/injection/sensitive/output/failure/disabled/priority); decision history | D/E independent — may run parallel to D with disjoint data |
| F — Remaining modules | Admin, analytics, budgets, agents, prompts, knowledge, memory, tools, traces, evals, orgs/teams, notifications, settings, docs, trust, legal, share, health | A green |
| G — Cross-module (A–H) | New-user→first-response, logging, guardrails, usage/costs vs ledger, failure sim, persistence, authZ, config-change propagation | B–F green |
| H — E2E suite | Full Playwright run after all fixes; manual workflow is primary acceptance | G green |

## Defect handling

Sev P0 (security/data-loss/billing) / P1 (core broken) → fix immediately. Every defect: reproduce in
browser → screenshot/trace/console/network → `UI_DEFECT_TRACKER.md` → root-cause → owner agent fix
(smallest) + regression test → repeat exact workflow → adjacent-module check → reviewer APPROVED →
update statuses. Never fixed-by-code-change-alone.
