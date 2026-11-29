---
description: Run the module-by-module test and fix loop for one module
---

# module-sweep

Run the module lifecycle for the assigned module: orchestrator scopes paths
+ owning agent + test targets → read spec + source + `org` reference +
existing tests → `tester` (Python/TS) or `rust` agent (Rust) generates
positive/negative/boundary/worst-case tests → execute → record failures →
defect workflow on failure (compare with `org`, root-cause, orchestrator
dispatches fix to owning agent, owner fixes in owned paths only, regression
test, retest) → `reviewer` independently reviews the diff → orchestrator
updates `docs/quality/REQUIREMENT_TRACKER.md` → mark VERIFIED only when all
applicable criteria pass. Never move on with unresolved P0/P1.
Never weaken tests to make them pass.
