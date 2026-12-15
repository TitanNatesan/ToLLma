# Architecture Documentation

Authoritative architecture set for ToLLma as implemented in the current tree. Every document distinguishes **implemented** behavior, **designed/deferred** work, and **proposal-only** material. Source code is the final arbiter; references in each document point to the owning modules.

| Document | Scope |
|---|---|
| [01-system-overview.md](01-system-overview.md) | Purpose, capabilities, design principles, implemented vs deferred scope, repository layout |
| [02-system-context.md](02-system-context.md) | Actors, external systems, trust boundaries, context diagram |
| [03-container-and-service-architecture.md](03-container-and-service-architecture.md) | Compose services, deployables, ports, networks, healthchecks, service ownership |
| [04-component-architecture.md](04-component-architecture.md) | Backend layers/engines, frontend components, sidecars, code map |
| [05-request-lifecycle.md](05-request-lifecycle.md) | End-to-end generation request flows: public edge, in-app streaming, agent invoke, persistence |
| [06-ai-gateway-architecture.md](06-ai-gateway-architecture.md) | Rust edge gateway (S1): ingress, auth, limits, spend source, idempotency, guardrails, SSE, costing, settlement |
| [07-provider-runtime-architecture.md](07-provider-runtime-architecture.md) | Provider runtime (S2): invoke/probe, adapters, credential router/broker, breaker and retries |
| [08-platform-workspace-architecture.md](08-platform-workspace-architecture.md) | Platform + workspace deployable (S3/S4): identity, tenancy, keys, budgets, registry, conversations, KB, agents, guardrails, admin, schedulers |
| [09-frontend-architecture.md](09-frontend-architecture.md) | Next.js app routes, state, API services, streaming, UI subsystems, accessibility/testing |
| [10-data-and-storage-architecture.md](10-data-and-storage-architecture.md) | PostgreSQL ownership, Valkey keyspaces, Qdrant collections, filesystem, data lifecycle and purge |
| [11-security-architecture.md](11-security-architecture.md) | Trust boundaries, authn/authz, secrets/KEK, egress/SSRF, headers/CSRF, audit, rate/budget fail polarity |
| [12-observability-and-reliability.md](12-observability-and-reliability.md) | Logs/events/spans/traces, prompt logging, health/readiness, failure modes, backups, QA remediation status, known gaps |
| [diagrams/README.md](diagrams/README.md) | Catalog of diagrams embedded in the architecture set and how they are validated |

Detailed low-level designs live under [`../design/README.md`](../design/README.md). Operational procedures live under [`../operations/README.md`](../operations/README.md).

## Conventions used in this set

- **CURRENT / IMPLEMENTED** — verified from source, compose, configuration, or tests in this tree.
- **APPROVED-TARGET** — accepted end-state whose migration scaffolding may still exist (e.g. gateway-python-legacy rollback edge).
- **PROPOSED / DEFERRED** — not implemented; kept only where it affects interpretation of current limits.
- References use repo-relative paths. Line numbers are avoided where they drift; file-level references are verified to exist.
- Mermaid diagrams use standard `flowchart`, `sequenceDiagram`, or `erDiagram` syntax and are validated by the documentation validation pass recorded in [`../DOCUMENTATION_GOVERNANCE_REPORT.md`](../DOCUMENTATION_GOVERNANCE_REPORT.md).
