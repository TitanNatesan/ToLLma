# Testing Strategy

## Test layers

| Layer | Location | Tooling | Notes |
|---|---|---|---|
| Backend unit/integration/contract | `backend/tests/` | pytest (Python 3.12) | ~273 files; domain suites, `tests/runtime_contract/`, `tests/public_gateway/`, `tests/gateway_seams/`, `tests/s1_verify_*`, `tests/boundary/`, `tests/admin/`, KB/agents/guardrails/keys/orgs/security/data-integrity |
| Contract schemas/fixtures | `docs/migration/contracts/*.schema.json` + `fixtures/*.json` | pytest/jsonschema + runtime contract tests + Rust differential | Draft 2020-12; active tests locate repo root / `/docs` or `/app/docs`; fixtures consumed by Rust `differential.rs` |
| Rust gateway | `rust/gateway/src/**` unit tests + `rust/gateway/tests/*.rs` + `tests/vectors/*.json` | `cargo test --locked --offline`, `cargo clippy --all-targets -- -D warnings`, `cargo fmt --check` | Ingress/policy/idempotency/SSE/guardrails/broker, hold lifecycle, valkey faults, prod config, differential oracle/vectors, costing oracle, SSE byte parity |
| Frontend unit/component | `frontend/src/**/__tests__` and `*.test.ts(x)` | Vitest + jsdom + `tsc --noEmit` + eslint | Services, hooks, lib, components, analytics UTC label, KB embedding picker, sidebar scoping, wizard toast, signup accepted |
| Frontend E2E | `frontend/e2e/*.spec.ts` | Playwright | Serial `workers: 1`, `retries: 0`; live stack + mock LLM; auth, providers, keys, orgs/teams/permissions, KB, agents/tools, guardrails, generation/streaming, analytics, shares, legal/trust, admin |
| Sidecars | `embd/tests/`, `ocr/tests/`, `laya/tests/` (plus `laya/eval`) | pytest | Live inference/weight tests may skip if models unavailable |
| Landing | `landing/` | `tsc --noEmit` via build | Static marketing site only |
| Compose/CI | `.github/workflows/ci.yml` | `docker compose config`; compose-run backend pytest + alembic check | qdrant/embd/ocr/laya not started in CI; tests needing them skip; gate is exit code/zero failures |

## Isolation rules (backend)

- Suite defaults to database `tollms_test` and Valkey DB `15` (`conftest.py` forces `VALKEY_DB=15` when env is 0 so dev state DB 0 is never flushed). Session fixture drops/recreates the named test DB and runs `Base.metadata.create_all`; per-test truncation; cache flush is SCAN+DEL scoped to suite's own Valkey DB.
- Parallel runners MUST set unique `TOLLMS_TEST_DB` and non-zero `VALKEY_DB` (e.g. 14/15); never `VALKEY_DB=0`. Cleanup scoped to own resources; never touch dev DB or shared Kafka/streams/etc.
- `test_shadow_isolation.py` pins isolation proofs: distinct test DBs don't see each other's rows; VALK key prefix; idempotency namespace independence; dev DB/Valkey only read-only probes.
- Serial E2E runs; never run multiple Playwright runners against the same seeded DB; fixture cleanup via API (e.g. deleting created resources).

## Baseline and reporting rules (`.opencode/rules/test.md`)

Before testing capture baseline (endpoints/services/middleware; relevant DB records/counts/status/relationships; cache/queue/storage/external integrations; UI state/visible data; log position). Execute only requested scenario; do not modify unrelated data. Validate response status/schema/values/auth/errors, state changes (expected created/updated/deleted/status transitions), no unrelated changes, DB relationships, logs (expected events, no unexpected errors), frontend action→API→processing→DB→UI refresh→result. On failure: collect logs/before-after state, root cause, report findings; never mark PASS with incomplete validation.

Test report sections: Feature, Components, Baseline State, Test Steps, Response Validation, State Validation, Database Validation, Log Validation, Frontend Validation, Issues Found, Final Result. Owner agents report command + exit code + counts; `tester` owns Python/TS tests, `rust` owns Rust tests; neither edits source to force green. Playwright `retries: 0`; suspected flakes re-run once with evidence; two consecutive identical failures are real defects (bounded failure loop ≤3 cycles, see AGENTS.md).

## Environment-dependent skips / live tests

- CI starts only Postgres/Valkey; tests needing Qdrant/embd/ocr/laya live services, provider keys, weights, Docker, or external network skip with explicit env-gated markers (never fabricated passes).
- Live Qdrant tests skip if unreachable; DNS/egress tests use monkeypatched transport/resolution except explicit prod DNS checks; local mock LLM via `host.docker.internal` non-prod exception.
- Manual QA remediation verified local suites (counts as recorded in archived report): Rust 298 passed; backend 2979 passed/98 skipped; frontend 739 Vitest/routes typecheck+lint; Playwright targeted 83 passed/6 skipped (2 resolved); alembic check clean; 11/11 compose healthy. Counts are evidence, not gates — gate on zero failures.

## Migration and contract testing

- Schema changes require single-head Alembic migration; `alembic check` green; upgrade/downgrade tested on isolated DB; readiness head check behavior.
- Contract changes require JSON schema + fixture updates and validation against live models; Rust differential fixtures must pass; additive-only within v1.
- Internal route auth-gate tests ensure all `/internal/v1/*` routes require token/shared-or-service-JWT + compile-time exact service identity (env allowlist vars do not widen) + route-specific request-id binding; removed-seam tests and OpenAPI duplicate route check stay green. Canonical accounting tests cover reserve/finalize/refund/snapshot idempotency, fail-closed DB behavior, legacy projection/outbox consistency (incl. 180-day retention purge and money-event best-effort rejection); durable worker tests cover row claims/recovery.
- Dual public edge surfaces: Rust public LLM chat tests (`rust/gateway/tests/**`) and platform public media edge tests (`backend/tests/public_gateway/**`) are separate. Changes to API-key policy, guardrails, idempotency, operational limits, prompt-log capture, or error normalization must update both edge test surfaces; cross-edge parity contract-test ownership is a roadmap follow-up. Tests/offline provider execution requires explicit `PROVIDER_RUNTIME_ALLOW_EMBEDDED=true` when `PROVIDER_RUNTIME_BASE_URL` is unset (fail-closed otherwise).

## Commands (concise)

```bash
# Backend (compose or local venv)
python -m pytest -q
docker compose exec -T -e TOLLMS_TEST_DB=tollms_test_final -e VALKEY_DB=15 \
  platform-workspace python -m pytest tests/ -q --tb=line
alembic check

# Rust
cd rust/gateway && cargo test --locked --offline && cargo clippy --all-targets -- -D warnings && cargo fmt --check

# Frontend
cd frontend && npx tsc --noEmit && npm run lint && npx vitest run && npx playwright test

# Compose validation
docker compose config -q
```
