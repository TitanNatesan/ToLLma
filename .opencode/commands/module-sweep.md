---
description: Run the module-by-module test and fix loop for one module
---

# module-sweep

Run the module lifecycle for the assigned module: read spec + source +
`org` reference + existing tests → generate positive/negative/boundary/
worst-case tests → execute → record failures → defect workflow on failure
(compare with `org`, root-cause, fix, regression test, retest) → independent
review → update `docs/quality/REQUIREMENT_TRACKER.md` → mark VERIFIED only
when all applicable criteria pass. Never move on with unresolved P0/P1.
Never weaken tests to make them pass.
