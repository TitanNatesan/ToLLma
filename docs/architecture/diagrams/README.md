# Diagram Catalog

Mermaid diagrams are embedded in the architecture and design documents where they clarify a flow. This index lists them by document so reviewers can locate and validate them.

| Diagram | Location | Type | Shows |
|---|---|---|---|
| System context | [`02-system-context.md`](../02-system-context.md) | `flowchart TB` | Actors, ToLLma deployables/data stores, external systems |
| Compose topology | [`03-container-and-service-architecture.md`](../03-container-and-service-architecture.md) | `flowchart LR` | Service calls and data flow across compose services |
| Public chat request sequence | [`05-request-lifecycle.md`](../05-request-lifecycle.md) | `sequenceDiagram` | Rust edge → platform seams → runtime → provider, accounting/settlement |
| Request pipeline (text) | [`06-ai-gateway-architecture.md`](../06-ai-gateway-architecture.md) | text block | Ordered gateway pipeline stages |
| Usage reservation/settlement | [`../design/usage-and-billing/README.md`](../../design/usage-and-billing/README.md) | `sequenceDiagram` / `flowchart` | Estimate-reserve → provider call → settle/refund, overbudget flag |
| Provider execution | [`../design/providers-and-models/README.md`](../../design/providers-and-models/README.md) | `flowchart LR` | Provider family/endpoint adapter selection and probe/validation |
| Conversation tree data model | [`../design/database/erd.md`](../../design/database/erd.md) | `erDiagram` | Core relational entities and relationships |
| Tenant isolation / auth | [`../design/authentication-and-authorization/README.md`](../../design/authentication-and-authorization/README.md) | `flowchart` | Session/key auth, org permission resolution, 404-oracle boundaries |
| Knowledge base ingestion and retrieval | [`../design/conversations-and-knowledge/README.md`](../../design/conversations-and-knowledge/README.md) | `flowchart LR` / `sequenceDiagram` | Ingest pipeline, Qdrant indexing, 5-step retrieval protocol |
| Agent execution loop | [`../design/agents-and-tools/README.md`](../../design/agents-and-tools/README.md) | `sequenceDiagram` | Persisted loop, model/tool calls, approvals, caps |
| Guardrail evaluation | [`../design/guardrails/README.md`](../../design/guardrails/README.md) | `flowchart TB` | Policy resolution, deterministic/remote evaluation, pre/post enforcement |
| Background workers and outbox | [`../design/background-processing/README.md`](../../design/background-processing/README.md) | `flowchart LR` | Worker ownership, locks, outbox relay, stream contract |
| Failure and recovery | [`12-observability-and-reliability.md`](../12-observability-and-reliability.md) | table | Dependency failure modes |

Validation: all diagrams are checked by the documentation validation pass (balanced Mermaid fences, node/edge syntax review; `mmdc` is not installed in this environment). See [`../../DOCUMENTATION_GOVERNANCE_REPORT.md`](../../DOCUMENTATION_GOVERNANCE_REPORT.md) for tool availability and results.
