# Inference Test Results

- **Date:** 2026-12-08
- **Mission:** ToLLma inference-engine migration
- **Lane:** migration-reports (`general`)
- **Scope:** test and review evidence for the embedding (TEI) and OCR (thread tuning) migration
- **Method:** file reads only. **No shell commands were executed in this lane.** Counts and statuses are the mission's recorded lane results; nothing was re-run here.

## Section checklist

- [x] Test matrix per suite with counts
- [x] Per-suite statuses
- [x] Reviewer loop (round 1 → fixes → round 2)
- [x] Evidence quality and limitations
- [x] Status summary

## 1. Test matrix

| # | Suite | Scope / path | Counts | Lane | Status |
|---|---|---|---|---|---|
| 1 | Backend embd contract suites | `backend/tests` (embd contract) | **56 passed / 16 skipped** | build | **IMPLEMENTED_AND_TESTED** |
| 2 | Backend embd contract suites | 8 files | **134 passed / 16 skipped** | tester | **IMPLEMENTED_AND_TESTED** |
| 3 | Backend failover suites | failover matrix (e.g. `backend/tests/s1_verify_sidecars/test_failover_matrix.py`) | **32 passed** | tester | **IMPLEMENTED_AND_TESTED** |
| 4 | embd hermetic TEI tests | `embd/tests/test_tei_routing.py` (9 new) + 34 existing | **43 passed** | tester | **IMPLEMENTED_AND_TESTED** |
| 5 | Live spot-check | active bge-small embedding | **384 dims, unit norm, 41 ms** | tester | **VERIFIED** |
| 6 | OCR recreate | `ocr` with `OCR_CPU_THREADS=2` | **healthy** (readiness gate passed) | tester | **VERIFIED** |
| 7 | Independent review, round 1 | frozen diff | **CHANGES_REQUIRED**: 2 Majors + 6 Minors (as recorded) | reviewer | findings raised |
| 8 | Independent review, round 2 | frozen diff after fixes | **APPROVED**: 9/9 findings resolved, no regressions (as recorded) | reviewer | **VERIFIED** |

## 2. What each suite covers

- **Rows 1-2 (backend embd contract):** the backend's contract against the `embd` HTTP surface and client behavior, run twice in different lanes (build and tester). Both runs agree on the 16 skips.
- **Row 3 (failover):** sidecar failover polarity/matrix behavior.
- **Row 4 (embd hermetic):** the new TEI routing contracts in `embd/tests/test_tei_routing.py` cover routing, `kind` no-op, prefix application, empty-string skip, dimension mismatch, sticky fallback, 4xx keeps TEI enabled, 429 mapping, and the explicit-`tei` non-compatible warning (`embd/tests/test_tei_routing.py:1-5`, `embd/tests/test_tei_routing.py:69-227`).
- **Row 5:** a live inference check through the running service.
- **Row 6:** the OCR container was recreated with the new thread setting and reached healthy readiness.
- **Rows 7-8:** an independent reviewer inspected the frozen diff; all findings were fixed and the re-review approved with no regressions.

## 3. Reviewer loop

1. **Round 1:** `CHANGES_REQUIRED` with 2 Majors and 6 Minors (as recorded).
2. **Fix:** all findings addressed by the owning agents.
3. **Round 2:** `APPROVED`, 9/9 findings verified resolved, no regressions (as recorded).

No Blocker or Major finding remains open.

## 4. Evidence quality and limitations

- **16 skipped backend tests** in both runs; the per-test skip reasons are not itemized in the mission record. **ACCEPTED_LIMITATION.**
- **embd tests ran via ephemeral pytest inside the container** because the shipped embd image contains no pytest. **ACCEPTED_LIMITATION** (documented, not a failure).
- Counts come from the recorded lane outputs; this documentation lane cannot re-execute them (no shell) and did not.
- The reviewer's verdict is the authoritative approval; the orchestrator gates on it.

## 5. Status summary

| Claim | Status |
|---|---|
| TEI routing + backend contracts + failover pass | **IMPLEMENTED_AND_TESTED** |
| Live 384d unit-norm inference; OCR healthy at threads=2 | **VERIFIED** |
| Reviewer verdict after fixes | **APPROVED** (VERIFIED) |
| Skipped-test reasons and ephemeral pytest | **ACCEPTED_LIMITATION** |

Status legend: `VERIFIED` = checked as fact; `IMPLEMENTED_AND_TESTED` = code exists and its tests pass; `PERFORMANCE_IMPROVED` / `NO_MEANINGFUL_IMPROVEMENT` = measured outcome; `BLOCKED_<reason>` = not achievable in this environment, reason named; `ACCEPTED_LIMITATION` = known and accepted.
