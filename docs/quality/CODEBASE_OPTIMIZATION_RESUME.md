# CODEBASE_OPTIMIZATION_RESUME

Updated: 2026-12-11 (mission close-out). Branch `rust-dev` @ `686603d` +
uncommitted mission tree (~180 files; nothing committed/pushed — no authorization).

## State

- All batches 1–19 VERIFIED except items in §Blocked. Final regression green
  (backend 2,959p/149s/1 env-fail, frontend 724/724, rust 208/208, ruff 0,
  stack healthy). See CODEBASE_OPTIMIZATION_FINAL_REPORT.md.
- Live stack: recreated on edge/app-data/ml, all healthy. Host `:3000` DOWN
  (no host next dev; compose frontend is monolith-profile, stays OFF) —
  start `npm run dev` in frontend/ before any browser QA.
- visual browser QA blocked: paired browser offline (owner: open
  browse-profile browser + enable extension).

## Blocked / deferred (do not re-ask; owner/external)

EX-01/02/06 (no prod), BE-04 HOLD (product decision doc filed), DB-05/06
(DEFERRED_WITH_APPROVAL + SCHEMA_SPLIT_PLAN), IN-01 GitHub runner (owner
config per CI_SETUP_GUIDE.md), RW-17 rehearsal (CUTOVER gate), BE-11 mTLS
and BE-10 retirement (EX-01-gated), DB-04 windowed delta (needs ≥10k txns
traffic; baseline S4 in tracker), storage/kb root-owned perms (owner chown
decision), LIVE-1 provider attach + throwaway purge (owner/admin),
DB-07 UNKNOWNs (embedding_models/provider_catalog partition, budget_holds
cycle, notifications owner conflict).

## Resume commands

```bash
# backend tests (isolated DB, serial — never parallel lanes on shared tollms_test)
TOLLMS_TEST_DB=tollms_test_<lane> POSTGRES_HOST=127.0.0.1 VALKEY_HOST=127.0.0.1 \
  backend/.venv/bin/python -m pytest backend/tests/<files> -q -p no:cacheprovider
# frontend
cd frontend && npx tsc --noEmit && npx vitest run
# rust (in rust/gateway)
cargo test --locked --offline && cargo clippy --all-targets --locked --offline && cargo fmt --check
# ruff (backend/)
.venv/bin/ruff check src/ tests/
# stack
docker compose --profile rust-gateway ps -a
```

Next actionable if resumed: DB-08 Qdrant post-commit (trigger-based), FE-16
remainder (charts/Sidebar leaves), DB-04 delta after traffic accrues,
owner-executed MANUAL_ACCEPTANCE_TEST_PLAN.md (32 + 5 UNAV).
