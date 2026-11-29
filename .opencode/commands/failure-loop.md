---
description: Run the defect failure loop with org comparison
---

# failure-loop

For the assigned defect: reproduce → compare `rust-dev` vs `org`
(read-only) → classify root cause (migration regression / pre-existing /
contract mismatch / environment) → orchestrator dispatches the fix to the
owning agent (`backend` for `backend/**`, `frontend` for `frontend/**`,
`rust` for `rust/**`, prompt-scoped `general` for contracts/compose/env —
orchestrator never fixes directly) → owning agent applies the minimal fix
in owned paths only → `tester` adds the regression test (Python/TS) or
`rust` agent extends its suite (Rust) and re-runs module + dependent
integration suites → `reviewer` independently reviews the diff → orchestrator
records in `docs/quality/defects/` → VERIFY.
If the defect is pre-existing in `org`, implement the correct behavior,
do not copy the bug. Bound at 3 BUILD→TEST cycles, then escalate.
Never weaken tests to make them pass.
