# Quality Requirement Tracker — Part 8 Module Loop

Statuses: NOT_STARTED | DISCOVERED | SPECIFIED | IN_PROGRESS | TESTING | FAILED | BLOCKED | FIXING | REVIEWING | VERIFIED.
Only the orchestrator marks VERIFIED. Defects live in `docs/quality/defects/DEFECT_REGISTER.md` (orchestrator-maintained from cell reports).

| Module | REQ range | Owner cell | Status | Evidence |
|---|---|---|---|---|
| MONEY (costing/limits/key-policy/budgets/ledger/outbox/reliability) | FUN/DB/ERR money + INT ledger | cell-money | VERIFIED 2026-11-26 | 346 green; MONEY-001 fixed+proven; MONEY-002 accepted-limitation; MONEY-003/004 open P3 |
| AUTHZ (sessions/JWT/rate-limit/keys/org-guards/404-oracle) | SEC auth/isolation | cell-authz | VERIFIED 2026-11-26 | 513 green; D1 XFF-bypass P2 fixed+proven; D2/D3 open (register) |
| GUARDRAIL (deterministic + AI evaluators + failure-action) | guardrail REQs | cell-guard | VERIFIED 2026-11-26 | 243 pass/4 skip/1 env (laya DNS); D-1 fixed+proven; mount observation stale (router IS mounted) |
| GATEWAY (planes/SSE/generation/idempotency/breaker) | API/gateway + INT | cell-gateway + resume-sweep | VERIFIED 2026-11-27 | E2E-APP-001 single-flight adopt proven (hermetic + same-tick e2e, adopt +54ms, exactly 2 rows); gateway sweep + lifespan green; backend sweep 2610 passed (14 triaged, all closed) |
| PROVIDERS (adapters/factory/dispatch/probe/health) | PRV + adapter REQs | cell-providers + resume-sweep | VERIFIED 2026-11-27 | PRV-DEF-001 sanitize fix proven; probe/credential-broker/no-tables suites green (contracts run 180 passed); backend sweep regression green |
| PLATFORM (auth/orgs/keys/providers-mgmt/admin/analytics/compliance) | platform REQs | cell-platform-gaps + resume-sweep | VERIFIED 2026-11-27 | PLAT2-001 tombstone fix proven; AUTHZ-002 getdel single-winner proven; credref atomic-consume 6/6; backend sweep regression green |
| WORKSPACE (conversations/KB/agents/tools/memory/prompts/traces/evals) | workspace REQs | cell-workspace + resume e2e | VERIFIED 2026-11-27 | WS-MEM-001/MONEY-004 fixes proven; Rule B version snapshots + conv-intel:37 e2e green (v1/v2 dialog); manage:38 delete green; intelligence full 5/5 |
| RUST (gateway parity, HttpPorts, SSE bytes) | rust REQs | resume cell-rust-sweep | VERIFIED 2026-11-27 | cargo test 87/87, clippy 0 warnings, fmt clean; RUST-001..007 parity fixes covered (vectors + inline asserts); /tmp/rust-sweep-test.log |
| FRONTEND (screens/flows/a11y, Playwright) | UI REQs | resume cell-fe-e2e + review | VERIFIED 2026-11-27 | conv-intel:37 + manage:38 + generation:114 + intelligence-full all green on current code; E2E-APP-002/003/005 fixes independently reviewed 3/3 APPROVED; 538 vitest + tsc/eslint clean |
| CONTRACTS (schemas/fixtures/internal APIs) | INT contract | resume cell-contracts | VERIFIED 2026-11-27 | 19 files / 183 tests inventoried; authoritative host run 180 passed + 3 env-skips EXIT 0; CTR-D1/D2/D4 drift fixes proven; 12 container docs-path fails = staged test-env mount note (green on host) |
| SIDECARS (embd/ocr/laya) | sidecar REQs | resume cell-sidecars | VERIFIED 2026-11-27 | embd/ocr/laya Up+healthy, smokes pass (384-dim embeddings, pp-ocrv5-mobile, laya-td-1.0.0); failover matrix 31+3 green; EMBD-TAX-001 taxonomy pinned (C5 503 correct) |
| DEVOPS (compose health/DNS/env/ports) | deploy REQs | resume cell-devops-spot | VERIFIED 2026-11-27 | All tollms services healthy, no port remaps, no second stack; single alembic head 1cc5e1d21232 + check green, zero schema drift |
