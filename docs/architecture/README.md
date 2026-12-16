# Architecture Documentation

Authoritative architecture set for ToLLma as implemented in the current tree. Every document distinguishes **implemented** behavior, **designed/deferred** work, and **proposal-only** material. Source code is the final arbiter; references in each document point to the owning modules.

| Document | Scope |
|---|---|
| [01-system-overview.md](01-system-overview.md) | Purpose, capabilities, design principles, implemented vs deferred scope, repository layout |
| [02-system-context.md](02-system-context.md) | Actors, external systems, trust boundaries, context diagram |
| [03-container-and-service-architecture.md](03-container-and-service-architecture.md) | Compose services (12 definitions: 11 long-running + one-shot migrate), deployables, ports, networks, healthchecks, service ownership |
| [04-component-architecture.md](04-component-architecture.md) | Backend layers/engines (incl. canonical accounting + durable worker), frontend components, sidecars, code map |
| [05-request-lifecycle.md](05-request-lifecycle.md) | End-to-end flows: dual public API edges (Rust public LLM chat edge; platform public media API edge), platform in-app streaming, async agent queue + worker, eval lifecycle |
| [06-ai-gateway-architecture.md](06-ai-gateway-architecture.md) | Rust authoritative public LLM chat edge (dual-edge split vs platform public media API edge, policy-drift limitation): ingress, auth, operational limits, canonical accounting integration, idempotency, guardrails, SSE, costing |
| [07-provider-runtime-architecture.md](07-provider-runtime-architecture.md) | Canonical provider runtime: 10-endpoint invoke/probe, adapters, credential router/broker, runtime-owned breaker and retries |
| [08-platform-workspace-architecture.md](08-platform-workspace-architecture.md) | Platform + workspace deployable: authoritative public media API edge (`/v1/images/*`, `/v1/videos/generations`), identity, tenancy, keys, canonical accounting/budgets, registry, conversations, KB/RAG/memory, async agents/evals, guardrails, admin, schedulers + single durable worker |
| [09-frontend-architecture.md](09-frontend-architecture.md) | Next.js app routes, state, API services (`apiBase()` only to platform :8000), streaming, UI subsystems, accessibility/testing |
| [10-data-and-storage-architecture.md](10-data-and-storage-architecture.md) | PostgreSQL ownership (101 tables, head `p4a_async_runtime`), Valkey operational keyspaces, Qdrant KB + memory collections, filesystem, data lifecycle and purge |
| [11-security-architecture.md](11-security-architecture.md) | Trust boundaries, authn/authz, exact internal service allowlists, secrets/KEK, egress/SSRF, headers/CSRF, audit, rate/budget fail polarity |
| [12-observability-and-reliability.md](12-observability-and-reliability.md) | Logs/events/spans/traces, prompt logging, health/readiness, failure modes, background workers, backups, QA remediation status, known gaps |
| [TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md](TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md) | Source-verified complete topology: five Mermaid diagrams (A–E), connection matrices, ports, seams, data ownership, planned vs implemented, gaps |
| [diagrams/README.md](diagrams/README.md) | Catalog of diagrams embedded in the architecture set and how they are validated |

Detailed low-level designs live under [`../design/README.md`](../design/README.md). Operational procedures live under [`../operations/README.md`](../operations/README.md).

## Conventions used in this set

- **CURRENT / IMPLEMENTED** — verified from source, compose, configuration, or tests in this tree.
- **REMOVED / COMPATIBILITY SHIM** — retired service/route/env or implemented seam with no production caller; documented explicitly so it is not mistaken for active behavior.
- **PROPOSED / DEFERRED** — not implemented; kept only where it affects interpretation of current limits.
- References use repo-relative paths. Line numbers are avoided where they drift; file-level references are verified to exist.
- Mermaid diagrams use standard `flowchart`, `sequenceDiagram`, or `erDiagram` syntax and are validated by `/tmp/opencode/validate_mermaid.mjs` (mermaid@12.4.1 + jsdom in `frontend/node_modules`) during documentation passes.
