# Python Microservice Completion Report — Stage 1 Gate

Date: 2026-11-26. Branch `rust-dev`. Gate ruling: **PASS** (all reds explained, zero logic regressions).

## What was built

Three Python deployables from the monolith, same-process seams, no behavior changes, one new table:
- `apps/gateway_app` (19 paths) — ingress, policy, costing, streaming, PersistPort; `services/clients/*` contract-shaped HTTP clients with same-process fallback.
- `apps/runtime_app` (`/internal/v1/invoke`, `/probe`, health) — verbatim adapter composition; ADR-11 broker (mint + single-use redeem) after human approval.
- `apps/platform_app` (347 paths incl. 11 internal) — S3+S4 logical split, schedulers moved verbatim, ownership ratchet tests.
- Ledger outbox (`outbox_events`, migration `1cc5e1d21232`, single head, `alembic check` green) + settle/refund once-semantics + Valkey Streams relay.
- Compose: `gateway-py` (8101), `runtime-py` (8102), `platform-py` (8000); `MICROSERVICE_DEVELOPMENT.md`.

## Test evidence

- Full regression (settled tree, 2202 collected): **2129 passed / 5 failed / 68 skipped / 0 errors**. Baseline was 2074/2/68/0; delta is +58 new tests, all passing; old-tree collection identical.
- The 5 failures: 2 pre-existing env reds (laya down, `python` binary absent — same as baseline); 1 stale head-pin (updated to `1cc5e1d21232`, now passing — test-only, migration-intended); 2 midnight-boundary flakes in `test_org_member_analytics` (proven order-independent, fail only 00:00–02:00 UTC, service+test untouched by S1).
- Inter-service over real HTTP: invoke/probe/key-context/spend/budget cycle/mint→redeem/ledger-dedupe all green; fixtures 10/10; failure injection (S2-down→502 zero-write, Valkey-down safe, duplicates deduped, cancel exactly-once) green.
- Security suites 183/183. Contract/boundary/outbox suites 59/59. S2 adapter flakes from concurrent-edit period NOT reproduced in isolation (119/119).

## Gate checklist (master prompt §14)

All four boundaries implemented; three deployables boot with OpenAPI parity verified; sidecars untouched; public APIs byte-compatible (347+19 paths counted); both request planes work; adapters preserved verbatim; frontend untouched and compatible; ownership enforced by ratchet tests; migrations single-head + check green; contracts pass; streaming/cancel/ledger/limits/budgets/guardrails/security/failure-injection pass; no unexplained regressions.

## Known issues carried to Stage 2

1. Probe cache-hit returns 200 vs fresh-miss 502 (body correct) — fix status polarity.
2. `test_org_member_analytics` midnight flake — anchor seed to midday UTC.
3. HTTP redeem endpoint + S1 C-02 pass-through wiring — cutover items (same-process covers Stage 1).
4. Relay deployment as sidecar/job — cutover item.
5. Unknown-model 422 vs 404-oracle — needs ruling before Stage 2 (default: preserve per-surface current behavior).

## Commits on rust-dev (Stage 1)

`04d1cfd` audit → `844c240` baseline/inventory/tracker → `0052d97` contracts/ADRs → `faf3d39` decomposition → `2bc53e6` outbox/compose → `9fb5480` broker → (this gate) pin fix + report.
