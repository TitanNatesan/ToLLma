# AUTONOMOUS MISSION — RESUME CHECKPOINT

Updated: 2026-12-10. Branch: `rust-dev` @ `f15414f`. Tree: 204 uncommitted
files (mission work; no commit/push authorized). Stack: compose healthy
(postgres/valkey/qdrant/embd/tei/ocr/laya/platform/provider-runtime/legacy
edge/shadow gateway-rs); host frontend `:3000` DOWN (reaped — restart with
`npm run dev` in frontend/ before any browser QA).

## Completed and verified (see EVIDENCE.md for pointers)

BE-05, BE-17 (R1–R4), BE-18, FE-01 (automated), FE-02, FE-18 (scoped),
RW-10/13/14/18, IF-05 fix, IN-04/05/06/07, DC-01/02/03/05/07, PT-01/02/03,
NEW-QA-2 (by-design), contract drift (9/9).

## In progress / pending verification

- RW-15r: Dockerfile + compose done; needs image rebuild + recreate.
- RW-16: prod env config (needs EX-06 context for prod topology; config-only
  validation implementable).
- RW-17: differential/rollback harness (needs EX-01/04 decision for rehearsal scope).
- RW-12r: CORS/headers/access-log on Rust edge — QUEUED batch 3.
- BE-09: runtime direct table read — QUEUED batch 3.
- FE-11: duplicate modal/table — QUEUED batch 3.
- IF-01/IF-02: embd drift guard + ready gate — QUEUED batch 3.
- Regression sweep (tester) — QUEUED batch 3.
- Laya 503 case: placed, BLOCKED-ENV (needs pytest-capable env).

## External blockers (do not re-ask; one register)

EX-01 cutover, EX-02 rotation/KEK, EX-03 sign-offs, EX-04 broker flip,
EX-05 authed QA credential (blocks all authed browser QA + LIVE e2e),
EX-06 prod target; BE-04 product semantics; DB-05/06 deferred with plan.

## Precise next actions (in order)

1. Dispatch batch 3 (BE-09, FE-11, IF-01/IF-02, RW-12r, regression).
2. Review evidence → fix loops (max 3) → VERIFIED updates.
3. Batch 4: BE-06/07/08 (tester-retarget-then-delete sequence), BE-13/14/16,
   IN-03/08/09, FE-08/09/13, IF-03/04 (backend side), DC-04/06.
4. Activation batch (needs owner window, not authorization to plan):
   rebuild gateway-rs, recreate laya, postgres/qdrant digest recreate.
5. Close out: FINAL_REPORT.md + final EVIDENCE pass.

## Tooling notes for the next session

- QA browser lanes: use the `browser` 44-tool catalog via `execute` +
  `browser` skill. The `browse` namespace is retired — do not reference it.
- `:3000` must be started (`npm run dev` in frontend/) before browser QA;
  check `curl :3000/` first. Root-owned `frontend/test-results/` requires
  Playwright `--output=/tmp/opencode/<lane>` override.
- `docker compose exec -T backend` is unusable (no backend service);
  backend pytest runs via `backend/.venv` with localhost HOST overrides.
- Subagents here have no file-write tool for some paths: use verbatim scribe
  lanes (single-file, exact patch) as precedent. No service restarts except
  explicitly planned activation recreates.
