# Low-Level Design Documentation

Canonical low-level designs for ToLLma subsystems. Each document describes actual entry points, modules, data structures/tables, validation rules, authz checks, failure handling, and tests. Architecture-level context and diagrams live in [`../architecture/README.md`](../architecture/README.md).

| Design | Scope |
|---|---|
| [`database/README.md`](database/README.md) | Schema design, ERD, indexes, migrations, data conventions |
| [`api/README.md`](api/README.md) | API overview: dual public edges (Rust LLM chat + platform public media API), platform/in-app API, internal seams, contracts and known gaps |
| [`authentication-and-authorization/README.md`](authentication-and-authorization/README.md) | Sessions/JWT/OAuth, API keys, org/team RBAC, tenant isolation, admin gates |
| [`providers-and-models/README.md`](providers-and-models/README.md) | Provider management, validation/discovery, adapters/endpoints, model registry/repository sync, routing, pricing |
| [`providers-and-models/inference-services.md`](providers-and-models/inference-services.md) | `embd`, `tei`, `ocr`, `laya` sidecar architecture and failure behavior |
| [`providers-and-models/models-dev-source-schema.md`](providers-and-models/models-dev-source-schema.md) | Models.dev source endpoints and field mapping (canonical source policy) |
| [`usage-and-billing/README.md`](usage-and-billing/README.md) | Canonical PostgreSQL accounting (`usage_ledger` + durable `budget_holds`), reserve/finalize/refund/snapshot protocol, pools/caps, operational Valkey rate limits, outbox money events, analytics rollups |
| [`conversations-and-knowledge/README.md`](conversations-and-knowledge/README.md) | Conversations/messages tree, branching, compaction, attachments, shares, search, KB/RAG dual-write + migration worker, memory vector worker/recall |
| [`agents-and-tools/README.md`](agents-and-tools/README.md) | Agents/versions async queued runs + durable worker, approvals expiry/resume, tools/MCP/security, secrets vault |
| [`guardrails/README.md`](guardrails/README.md) | Deterministic/remote evaluation, timeout precedence, policy resolution, pre/post enforcement, notifications |
| [`background-processing/README.md`](background-processing/README.md) | Single durable worker passes (agent/eval/KB/migration/memory), per-job scheduler locks, durable outbox table, synchronous prompt-log capture, stale-generation sweep |
