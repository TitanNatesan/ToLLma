# API Design

| File | Scope |
|---|---|
| [public-api-contracts.md](public-api-contracts.md) | External `/v1/*` edge contracts, route ownership Rust vs Python, platform-origin routes, in-app `/api/v1/*` surface and endpoint inventory |
| [internal-api-contracts.md](internal-api-contracts.md) | Service-to-service `/internal/v1/*` seams, schema/fixture index, headers, idempotency, scoping rules, contract gaps |
| [error-and-streaming-contracts.md](error-and-streaming-contracts.md) | Error envelope/codes, retryability, rate-limit/deadline headers, SSE formats, interruption/cancellation semantics |

Contract schemas and fixtures are authoritative under `docs/migration/contracts/` (JSON Schema draft 2020-12, consumed by backend/runtime tests and Rust differential tests). Design companion field-level rationale is in `docs/migration/architecture/INTER_SERVICE_CONTRACTS.md` (annotated historical design; implementation status notes apply — the credential broker is implemented).
