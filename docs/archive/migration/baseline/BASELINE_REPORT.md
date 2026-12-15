# Baseline Report — pre-migration (`rust-dev` `04d1cfd`, 2026-11-25)

## Environment

- Branch `rust-dev` from `org` baseline `54956e3`; `org` untouched.
- Infra: `tollms-postgres` (postgres:17) + `tollms-valkey` (valkey:8) via `docker compose -p tollms`, both healthy, host-mapped 5432/6379. No other services started; no nexus/OneOps containers exist; nothing stopped/restarted/pruned.
- Test invocation from `backend/`: `POSTGRES_HOST=127.0.0.1 VALKEY_HOST=127.0.0.1 .venv/bin/python -m pytest tests -q --tb=short -rf -p no:cacheprovider` + 13 live-gated `--ignore` flags. Suite uses isolated `tollms_test` DB (DROP/CREATE only) + Valkey DB 15; dev DB untouched.

## Results

| Outcome | Count | Notes |
|---|---|---|
| Passed | 2074 | 99.9% |
| Failed | 2 | both env-gated, see below |
| Skipped | 68 | pre-existing markers (`BLOCKED:`/live gates) |
| Errors | 0 | — |

Wall time 707s. Full log: `/tmp/opencode/pytest_baseline_host127.log` (outside repo, ephemeral).

## The 2 failures (both BLOCKED, zero code-logic failures)

1. `test_guardrails_engines.py::test_laya_health_proxy_and_evaluate` — `ConnectError` to laya `:8001`; laya deliberately not started (blast-radius constraint). Expected red.
2. `test_model_canonical_catalog.py::test_alembic_upgrade_head_on_fresh_db` — shells out to bare `python`, absent on host PATH. Never reached migration logic.

## Passing before migration

All 2074 passing tests, including: auth/session hardening, phase-2 + P2.5 regression suites, tenant isolation, key/IP matrix, rate limits, gateway routing/streaming/usage, all adapter families, costing, idempotency/breaker, dual-ledger exactly-once, budgets, guardrails (except laya-live), conversations/tree/compaction, KB/RAG hermetic, agents bounded loop, tools/MCP, memory, prompt logging, evals/traces, analytics consistency, admin RBAC, privacy/DSR, governance/incidents.

## Failing before migration

None from application logic. The 2 reds above are environmental.

## Blocked (missing infrastructure, not failures)

- 13 ignored files: live batteries needing embd/ocr/qdrant/LLM keys/compose DNS (`test_live_*`, `test_rag_local_verify`, `test_ocr_p05_live`, `test_ocr_e2e_live_verify`, `test_infra_e2e`).
- 68 skips: pre-existing self-gating markers.
- Frontend unit (62 vitest files), e2e (68 Playwright specs): not executed in Stage 0 (stubbed-backend suites; live-gated subset needs keys).
- ruff/mypy: not installed, no config — no lint baseline exists.
- `alembic check`: **green** — `No new upgrade operations detected`, head `325e07fea96b`, single head confirmed.

## Rule for migration

Any failure appearing after this point that is not one of the 2 listed env-gated reds is NEW and attributable to the migration. The 2 reds must remain red-for-same-reason or be fixed by providing the missing env (laya up, `python` on PATH) — never by weakening assertions.
