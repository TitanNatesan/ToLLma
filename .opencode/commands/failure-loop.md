---
description: Run the defect failure loop with org comparison
---

# failure-loop

For the assigned defect: reproduce → compare `rust-dev` vs `org`
(read-only) → classify root cause (migration regression / pre-existing /
contract mismatch / environment) → fix in the owning layer → add
regression test → re-run module + dependent integration suites →
independent review → record in `docs/quality/defects/` → VERIFY.
If the defect is pre-existing in `org`, implement the correct behavior,
do not copy the bug. Bound at 3 BUILD→TEST cycles, then escalate.
