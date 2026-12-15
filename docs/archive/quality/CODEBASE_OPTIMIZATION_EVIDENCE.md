# CODEBASE_OPTIMIZATION_EVIDENCE

Canonical evidence ledger: `AUTONOMOUS_REQUIREMENT_COMPLETION_EVIDENCE.md`
(per-requirement pointers). This file indexes the batch 6–19 phase evidence
with the exact commands behind the final-report claims. All runs serial;
DB-backed runs isolated via `TOLLMS_TEST_DB` (shared-DB races root-caused).

## Final regression (close-out)

| Gate | Command (essence) | Result |
|---|---|---|
| Backend full | `TOLLMS_TEST_DB=tollms_test_finalreg … pytest backend/tests -q` (10 chunks serial) | 2,957 passed / 149 skipped / 3 failed → 2 cwd fixes retest PASS from root; sole remaining failure laya-DNS environmental |
| Frontend | `npx tsc --noEmit`; `npx vitest run` | tsc 0; 724/724 (94 files) |
| Rust | `cargo test --locked --offline`; `cargo clippy --all-targets --locked --offline`; `cargo fmt --check` | 208/208; 0 warnings; clean |
| Ruff | `backend/.venv/bin/ruff check src/ tests/` | All checks passed |
| Stack | `docker compose config -q`; ps; health probes | config 0; all healthy; migration db12 live |

## Phase highlights (commands quoted in lane reports / tracker rows)

- FE-08: tester baseline 9/10 (empty-silence FAIL :231) → fix → authoritative
  retest 10/10 exit 0 + tsc 0; reviewer re-check APPROVED (`/tmp/opencode/fe08fix.diff`).
- BE-08: rg 0 importers both dotted paths; post-delete 148+15 green; OpenAPI 336.
- BE-12: seams 14 baseline → 20 tester gates → 21 with zero-deadline case.
- DB-07/DB-08 slices: every slice baseline==post gate counts (serial isolated),
  reviewer APPROVED ×8 batches; post-commit slice tester 28/28 incl.
  rollback-after-collect (`test_purge_coverage.py:528`) + executor-failure (:577).
- Ruff: src 245→0 (F821 17→0 TYPE_CHECKING fixes; F401 191→0 with 103
  re-exports preserved + 5 attribute-consumer restores after reviewer B1);
  tests 218→0 tester (zero weakening; F631 vacuous assert strengthened).
- Activation: compose recreate wave, all healthy; network membership verified
  via docker inspect (data stores app-data-only, ml services ml-only).
- Prod builds: backend prod 775MB exit 0; frontend prod 373MB exit 0 (pins consumed).
- IF-05: laya 503 case `1 passed` in backend/.venv; live /health+/ready 200.
- IF-04: `PYTHONPATH=ocr/src backend/.venv/bin/python -m pytest ocr/tests/test_sufficiency_parity.py` → 12 passed (dual-import executed).
- FE-16: batches 1–5 = 110 new DOM tests; each batch tsc 0 + serial vitest green.

Frozen diffs retained during mission under /tmp/opencode/ (batch7/8/9/10/11/12/13/13fix/14/15/16/17/18, fe08fix, be08) — ephemeral, not in repo.
