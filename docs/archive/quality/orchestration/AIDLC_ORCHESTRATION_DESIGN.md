# AIDLC Orchestration Design (adapted — no AIDLC installed)

> Superseded by docs/quality/agents/ORCHESTRATOR_ARCHITECTURE.md (orchestrator-first redesign, 2026-11-29). Retained as a dated design record; `backend.md`/`rust.md`/`s1-gateway` references below describe the pre-rename tree.

Branch: `rust-dev` · Date: 2026-11-26
Constraint: use ONLY the 8 real agents (`backend`, `db`, `debugger`, `explore`, `frontend`, `general`, `reviewer`, `tester`) + builtin `plan`. No invented names. AIDLC engine/stages/sensors do not exist in this repo (see Audit doc §6) — this design ports the `DISCOVER→…→VERIFY` loop onto what exists.

## 1. Role vocabulary for this mission

Mission asks for: architecture auditor, functional analyst, frontend/backend/rust auditors, API/DB/provider/agent/guardrails/security/frontend/integration/performance testers, defect investigator, python/rust implementers, devops, independent reviewer.
These are TASK ROLES (prompt scopes), not agents. Every one maps to a real agent in the Responsibility Matrix doc. Example: "rust auditor" = `general` (read-only prompt) or `reviewer` (diff-scoped); "API tester" = `tester`; "defect investigator" = `debugger`; "independent reviewer" = `reviewer` (never the implementing agent).

## 2. The adapted loop (replaces DISCOVER→…→VERIFY)

```
DISCOVER  →  SPEC/PLAN  →  BUILD  →  TEST  →  REVIEW  →  VERIFY  →  REPORT
(explore/    (plan +       (backend/  (tester,   (reviewer,   (orchestrator  (orchestrator/
 general      general       frontend/  debugger   db for       owns          general
 read-only)   scoped)       /general   repro)     migration    checklist)     writes
                                    for rust)    questions)                  docs/**)
```

| Phase | Real agent(s) | Input | Output | Gate to next |
|---|---|---|---|---|
| DISCOVER | `explore` (+ `general` read-only for cross-cutting) | Module scope | File list + behavior notes (`file:line`) | Scope recorded |
| SPEC/PLAN | `plan` builtin (orchestrator synthesizes) | Discover notes | Execution graph (AGENTS.md Step 2) + impacted layers | Plan stated |
| BUILD | `backend` (`backend/**`), `frontend` (`frontend/**`), `general` prompt-scoped (rust/**, docs/**, root) | Plan + ownership | Diff | Diff exists, no owner violations |
| TEST | `tester` (tests only) | Diff | Pass/fail + `file:line` failures | Green, or → Failure loop |
| REVIEW | `reviewer` (diff-scoped, read-only, no shell) + `db` (migration questions) | Diff | Severity-ordered findings | No Blocker/Major, or → Failure loop |
| VERIFY | Orchestrator (runs `backend.md` invariants: pytest, `alembic check`, OpenAPI dup-check; frontend `tsc`/lint/build) | Test+review outputs | Checklist per `test.md` + `workflow.md` report fields | All green |
| REPORT | Orchestrator (or `general` for `docs/**` writes) | Everything | Module report + memory append | Report filed |

Rules inherited: `backend`/`frontend` never cross paths; `tester` never edits source; `reviewer`/`db`/`debugger` never edit; minimal parallel fan-out (AGENTS.md); skills on-trigger (frontmatter mandates pre-approved — Audit C3).

## 3. Module loop (per quality-module sweep)

For each module M:
1. Orchestrator scopes M (paths + owning agent + test targets) and states autonomy/gates explicitly (Audit C1 — workflow.md defaults to stop-and-wait).
2. `explore`/`general-readonly`: inventory M (arch notes, functional notes, auditor notes in one pass where possible — one agent, three prompt sections).
3. `backend`/`frontend`/`general-scoped`: implement fixes ONLY in owned paths.
4. `tester`: add/update tests in allowed paths, run suites (pytest / vitest / targeted Playwright; full Playwright only at module close — serial, `workers: 1`).
5. `reviewer`: diff review severity-ordered. `db`: migration safety if schema touched.
6. Orchestrator VERIFY: invariants + `test.md` validation (response/state/DB/log/frontend) → module report → memory append (append-only, never amend).
7. Independent-reviewer rule: the `reviewer` call at module close must reference a diff no reviewer-scoped agent has already blessed; re-tasking the same findings to the same reviewer is allowed, swapping in a second reviewer is impossible (only one exists) — independence comes from reviewer-never-implements, not from reviewer rotation.

## 4. Failure loop (bounded, anti-thrash)

Trigger: `tester` FAIL or `reviewer` Blocker/Major or VERIFY invariant red.
1. `tester`/`reviewer` reports `file:line` + evidence (never a fix disguised as a report).
2. Orchestrator routes to `debugger` IFF root cause unknown (reproduce-first: compose logs, postgres MCP, agent-browser for UI). Skip debugger when the fix is obvious from the report.
3. Owner agent (`backend`/`frontend`/`general`-scoped) applies minimal fix in owned paths only.
4. `tester` re-runs the FAILING scope first, then the module scope. `reviewer` re-checks only if the fix changed reviewed surface.
5. Bound: max 3 BUILD→TEST cycles per defect; then escalate (AGENTS.md escalation: unrecoverable/conflict) with evidence bundle. Never let `tester` edit source to force green; never let `reviewer` execute; never parallelize a fix with its own re-test.
6. Flake protocol: Playwright `retries: 0` stays. A suspected flake is re-run once by `tester` with log evidence; two consecutive identical failures = real defect → failure loop.

## 5. Concurrency policy

- Parallelize across INDEPENDENT modules and across `db`+`reviewer`+`tester`-setup where no data dependency exists (AGENTS.md examples).
- Never parallelize: fix vs re-test of same defect; two writers to the same owned path; `reviewer` vs in-flight edits (review a frozen diff); memory appends (orchestrator serializes).
- Rust/Python boundary: `rust/s1-gateway` vs `backend/src/tollms` overlap (gateway parity) is a SEQUENCED pair: audit both, change one, parity-check, then change the other — never simultaneous edits to both sides of a parity contract.

## 6. What AIDLC sensors/gates become here

No sensor engine exists, so each AIDLC gate is a manual orchestrator check: layer-direction (backend.md one-way imports), models-aggregate + `alembic check`, no-`tollms.modules`, OpenAPI dup-check, auth-ownership (404-not-403, per-user uniqueness), test-report completeness (test.md 10-section shape), reviewer severity-zero-blockers. These are listed as the VERIFY checklist in each module report rather than enforced hooks.
