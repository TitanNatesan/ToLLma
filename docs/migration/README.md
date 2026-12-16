# Migration Directory (Active Contract Assets Only)

This directory retains only active contract assets referenced by project rules, source comments, and tests. Historical migration reports/ADRs are archived under [`../archive/migration/`](../archive/migration/) and are non-authoritative.

| Path | Purpose |
|---|---|
| [contracts/README.md](contracts/README.md) | JSON Schema contracts and fixtures (authoritative for contract tests; consumed by backend runtime/contract tests and Rust differential tests) |
| [architecture/INTER_SERVICE_CONTRACTS.md](architecture/INTER_SERVICE_CONTRACTS.md) | Field-level internal contract design record referenced by `.opencode/rules/fastapi-backend.md` and source comments (current status note at top: canonical accounting, exact allowlists, removed seams; historical sections marked) |
| [stage-1/OUTBOX_DESIGN.md](stage-1/OUTBOX_DESIGN.md) | Durable `outbox_events` table design record referenced by `backend/src/tollms/models/outbox.py`; relay/`tollma:events` superseded/removed; current background ownership in [`../design/background-processing/README.md`](../design/background-processing/README.md) |

Current documentation index: [`../DOCUMENTATION_INDEX.md`](../DOCUMENTATION_INDEX.md).
