# Diagram Catalog

Mermaid diagrams are embedded in the architecture and design documents where they clarify a flow. This index lists them by document so reviewers can locate and validate them.

| Diagram | Location | Type | Shows |
|---|---|---|---|
| System context | [`02-system-context.md`](../02-system-context.md) | `flowchart TB` | Actors, ToLLma deployables/data stores, external systems |
| Compose topology | [`03-container-and-service-architecture.md`](../03-container-and-service-architecture.md) | `flowchart LR` | Service calls and data flow across compose services |
| Public chat request sequence | [`05-request-lifecycle.md`](../05-request-lifecycle.md) | `sequenceDiagram` | Rust edge → platform seams → canonical accounting reserve → runtime → provider → finalize |
| Request pipeline (text) | [`06-ai-gateway-architecture.md`](../06-ai-gateway-architecture.md) | text block | Ordered gateway pipeline stages |
| Complete system architecture | [`TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md`](../TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md) | `flowchart LR` | Diagram A: 11 long-running services + `migrate`, all active/conditional edges |
| Request lifecycle topology | [`TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md`](../TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md) | `flowchart TB` | Diagram B: Rust public LLM chat edge, platform public media API edge, in-app streaming, async agent worker/evals/durable worker |
| Data ownership and storage | [`TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md`](../TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md) | `flowchart LR` | Diagram C: canonical accounting, Qdrant KB+memory, Valkey operational only, no outbox stream |
| Internal communication and infrastructure | [`TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md`](../TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md) | `flowchart LR` | Diagram D: exact-allowlist seams, runtime, accounting, networks, probes, startup deps |
| Deployment topology | [`TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md`](../TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md) | `flowchart TB` | Diagram E: 12 Compose service definitions, ports, volumes/binds, networks |
| Usage reservation/settlement | [`../design/usage-and-billing/README.md`](../../design/usage-and-billing/README.md) | tables / text | Canonical reserve → provider call → transactional finalize/refund, pools/caps, outbox events |
| Provider execution | [`../design/providers-and-models/README.md`](../../design/providers-and-models/README.md) | tables / text | Provider family/endpoint adapter selection and runtime probe |
| Conversation tree data model | [`../design/database/erd.md`](../../design/database/erd.md) | `erDiagram` | Core relational entities and relationships |
| Tenant isolation / auth | [`../design/authentication-and-authorization/README.md`](../../design/authentication-and-authorization/README.md) | tables / text | Session/key auth, org permission resolution, 404-oracle boundaries |
| Knowledge base ingestion and retrieval | [`../design/conversations-and-knowledge/README.md`](../../design/conversations-and-knowledge/README.md) | `flowchart LR` | Ingest dual-write pipeline, Qdrant indexing, 5-step retrieval protocol |
| Guardrail evaluation | [`../design/guardrails/README.md`](../../design/guardrails/README.md) | tables / text | Policy resolution, deterministic/remote evaluation, pre/post enforcement |
| Background workers | [`../design/background-processing/README.md`](../../design/background-processing/README.md) | tables / text | Single durable worker passes, per-job scheduler locks, synchronous prompt-log capture |
| Failure and recovery | [`12-observability-and-reliability.md`](../12-observability-and-reliability.md) | table | Dependency failure modes |

Validation: Mermaid blocks are validated with `/tmp/opencode/validate_mermaid.mjs` using repo-installed `mermaid@12.4.1` + `jsdom` from `frontend/node_modules` (run from `frontend`). Historical validation records live in [`../../DOCUMENTATION_GOVERNANCE_REPORT.md`](../../DOCUMENTATION_GOVERNANCE_REPORT.md) and may be superseded; active docs are the authority for current topology.
