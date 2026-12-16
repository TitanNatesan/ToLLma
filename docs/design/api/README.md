# API Design

| File | Scope |
|---|---|
| [public-api-contracts.md](public-api-contracts.md) | Dual public edge contracts: Rust public LLM chat edge (`/v1/*` chat) + platform-workspace authoritative public media API edge (`/v1/images/*`, `/v1/videos/generations`), route ownership, platform-origin routes, in-app `/api/v1/*` surface and endpoint inventory |
| [internal-api-contracts.md](internal-api-contracts.md) | Service-to-service `/internal/v1/*` seams, exact service-identity allowlists, canonical accounting/credential/guardrail seams, legacy compatibility shims, removed seams, schema/fixture index, contract gaps |
| [error-and-streaming-contracts.md](error-and-streaming-contracts.md) | Error envelope/codes, retryability, rate-limit/deadline headers, SSE formats, interruption/cancellation semantics |

Contract schemas and fixtures are authoritative under `docs/migration/contracts/` (JSON Schema draft 2020-12, consumed by backend/runtime tests and Rust differential tests; deprecated endpoint schemas remain test-pinned follow-ups). Design companion field-level rationale is in `docs/migration/architecture/INTER_SERVICE_CONTRACTS.md` (annotated historical design; implementation status notes apply — credential broker, canonical accounting, exact allowlists, and removed seams are implemented/superseded as marked).
