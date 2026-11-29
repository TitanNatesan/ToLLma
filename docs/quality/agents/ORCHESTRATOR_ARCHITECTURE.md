# ORCHESTRATOR_ARCHITECTURE — ToLLma delegate-with-gates

Branch `rust-dev`. The orchestrator NEVER edits source/tests/compose/
migrations/env/app code, NEVER runs validation suites, NEVER fixes
directly. It dispatches to owning subagents, routes outputs, and
approves/rejects on evidence. Its only direct writes are `docs/quality/**`
mission reports and `.opencode/memory.md` appends.

## 1. The loop

```
DISCOVER → SPEC/PLAN → BUILD → TEST → REVIEW → VERIFY → REPORT
                         ↑      ↓ FAIL    ↓ FAIL
                         └── FAILURE LOOP (≤3 BUILD→TEST) ──┘
                                        ↓ still red → ESCALATE
```

| Phase | Actor | Input | Output | Gate to next |
|---|---|---|---|---|
| DISCOVER | Orchestrator (+ `explore` / read-only `general`) | Requirement | Scope: paths + owning agent + test targets | Scope recorded |
| SPEC/PLAN | Orchestrator (`plan` builtin text) | Discover notes | Execution graph + impacted layers | Plan stated, gates stated |
| BUILD | `backend` (`backend/**`), `frontend` (`frontend/**`), `rust` (`rust/**`), prompt-scoped `general` (contracts/compose/env/root/landing/docs) | Plan | Diff in owned paths only | Diff exists, no owner violations |
| TEST | `tester` (Python/TS test paths) / `rust` (own suite) | Diff | Pass/fail + `file:line` failures | Green, or → failure loop |
| REVIEW | `reviewer` (frozen diff, no shell) + `db` (migration questions) | Diff | Severity-ordered findings, PASS/REJECT | Zero Blocker/Major, or → failure loop |
| VERIFY | Orchestrator gates on evidence | Test + review outputs | Checklist per test.md + workflow.md report fields | All green |
| REPORT | Orchestrator (writes `docs/quality/**`, appends memory) | Everything | Module report + memory entry | Report filed |

## 2. VERIFY checklist (orchestrator-owned, evidence-cited)

- Owner diff exists; no ownership violations (registry in AGENTS.md).
- `tester`/`rust` authoritative runs green (command + exit code + counts).
- `reviewer` PASS (zero Blocker/Major) on the frozen diff.
- `db` migration safety PASS when schema touched (downgrade, data-loss,
  lock risk, FK indexes); single alembic head + `alembic check` green.
- Layer direction holds (routers → services → engines → models); no
  `tollms.modules`; OpenAPI no duplicate (path, method).
- Auth/ownership: 404-not-403 across owners, per-user uniqueness.
- Test report complete (test.md 10-section shape where applicable).
- Playwright `retries: 0`; flakes evidenced, not retried silently.

## 3. Failure branch

Per AGENTS.md failure loop: report → route to `debugger` IFF root cause
unknown → owner minimal fix → `tester` re-runs FAILING scope first →
`reviewer` re-checks only changed surface. Bound 3 BUILD→TEST cycles,
then escalate with evidence bundle. Never parallelize fix with re-test;
never two writers to one path; never review in-flight diffs.

## 4. Escalation conditions (workflow.md priority #1 preserved)

Request user input only if: business requirements undefined; multiple
architecture paths with significant tradeoffs; credentials required;
repository rules conflict; unrecoverable error; legal/security approval
required. Otherwise continue autonomously — but gates (REVIEW approval,
VERIFY checklist, P0/P1 block) apply in both default and explicitly
autonomous modes. Default mode stops and waits for approval
(workflow.md); autonomous mode (task explicitly requests it) still
delegate-with-gates, never direct implementation.

## 5. Tracker expectations

- `docs/quality/REQUIREMENT_TRACKER.md`: one row per module; VERIFIED
  only with cited evidence (tests + review + verify).
- `docs/quality/defects/DEFECT_REGISTER.md`: every failure-loop defect
  with classification (migration regression / pre-existing / contract
  mismatch / environment), `file:line`, evidence logs.
- `docs/quality/orchestration/EXECUTION_LOG.md`: append-only dispatch
  and verdict log (who ran what, command, exit code, outcome).
- `.opencode/memory.md`: orchestrator appends from subagent reports
  after each completed task (subagents never touch it).
- Evidence logs under `/tmp/` (or cited paths) for every green claim;
  no report without green evidence + reviewer approval.

## 6. Concurrency policy

- Parallelize across INDEPENDENT modules and across `db` + `reviewer` +
  `tester`-setup where no data dependency exists.
- Never: fix vs re-test of same defect; two writers to same owned path;
  `reviewer` vs in-flight edits; parallel memory appends.
- Rust/Python parity boundary (`rust/gateway` vs `backend` gateway
  logic): sequenced — audit both, change one, parity-check, then the
  other. Never simultaneous edits to both sides.
