# Quality Requirement Tracker — Part 8 Module Loop

Statuses: NOT_STARTED | DISCOVERED | SPECIFIED | IN_PROGRESS | TESTING | FAILED | BLOCKED | FIXING | REVIEWING | VERIFIED.
Only the orchestrator marks VERIFIED. Defects live in `docs/quality/defects/DEFECT_REGISTER.md` (orchestrator-maintained from cell reports).

| Module | REQ range | Owner cell | Status | Evidence |
|---|---|---|---|---|
| MONEY (costing/limits/key-policy/budgets/ledger/outbox/reliability) | FUN/DB/ERR money + INT ledger | cell-money | VERIFIED 2026-11-26 | 346 green; MONEY-001 fixed+proven; MONEY-002 accepted-limitation; MONEY-003/004 open P3 |
| AUTHZ (sessions/JWT/rate-limit/keys/org-guards/404-oracle) | SEC auth/isolation | cell-authz | VERIFIED 2026-11-26 | 513 green; D1 XFF-bypass P2 fixed+proven; D2/D3 open (register) |
| GUARDRAIL (deterministic + AI evaluators + failure-action) | guardrail REQs | cell-guard | VERIFIED 2026-11-26 | 243 pass/4 skip/1 env (laya DNS); D-1 fixed+proven; mount observation stale (router IS mounted) |
| GATEWAY (planes/SSE/generation/idempotency/breaker) | API/gateway + INT | — | NOT_STARTED | — |
| PROVIDERS (adapters/factory/dispatch/probe/health) | PRV + adapter REQs | — | NOT_STARTED | — |
| PLATFORM (auth/orgs/keys/providers-mgmt/admin/analytics/compliance) | platform REQs | — | NOT_STARTED | — |
| WORKSPACE (conversations/KB/agents/tools/memory/prompts/traces/evals) | workspace REQs | — | NOT_STARTED | — |
| RUST (gateway parity, HttpPorts, SSE bytes) | rust REQs | — | NOT_STARTED | — |
| FRONTEND (screens/flows/a11y, Playwright) | UI REQs | — | NOT_STARTED | — |
| CONTRACTS (schemas/fixtures/internal APIs) | INT contract | — | NOT_STARTED | — |
| SIDECARS (embd/ocr/laya) | sidecar REQs | — | NOT_STARTED | — |
| DEVOPS (compose health/DNS/env/ports) | deploy REQs | — | NOT_STARTED | — |
