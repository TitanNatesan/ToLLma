# Test Results (V2 campaign)

Isolation: unique `TOLLMS_TEST_DB` per run; Valkey DBs 12–15 (DB 13 contended under parallel runs — prefer 12/14/15). Host runs need `POSTGRES_HOST=localhost VALKEY_HOST=localhost`; in-compose runs use service names.

| Suite | Result |
|---|---|
| Phase 1 (boundary, spans, registry, scope, gateway) | 363 pass |
| Phase 2 (routing_budgets, reliability + neighbors) | 400+ pass |
| Phase 3 (prompts, embd, ocr, probe) | 60 pass, 2 BLOCKED skips |
| Phase 4 (kb ×3) | 34 pass |
| Phase 5 (agents, agent-runs, tools) | 39 pass |
| Phase 6 (memory, evals, tracing) | 43 pass, 4 BLOCKED skips |
| Full-suite spot checks (P3: 1771, P5: 1839–1893) | pass (pre-existing/env-only flakes only) |
| Frontend vitest | 494 pass |
| Playwright (prompts, capabilities, knowledge, agents, tools, memory, evals, traces) | green desktop + 390px |
| `alembic check` / heads / OpenAPI dups | clean / single / 0 dups (327 paths) |

Environment-only (not product): host-network `laya` DNS; root-owned `test-results/` (use `--output=/tmp/...`); shared-Valkey flush interference (use private DB).
