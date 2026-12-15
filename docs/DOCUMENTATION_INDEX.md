# Documentation Index

Central index of the ToLLma documentation system. Authoritative navigation; every canonical document appears once with its scope. See [`DOCUMENTATION_GOVERNANCE_REPORT.md`](DOCUMENTATION_GOVERNANCE_REPORT.md) for classification of original documents, archives, deletions, and validation results.

## Entry points

| Document | Purpose |
|---|---|
| [`../README.md`](../README.md) | Project overview, quick start, capabilities, stack, documentation links |
| [`architecture/01-system-overview.md`](architecture/01-system-overview.md) | System purpose, capabilities, design principles, implemented vs deferred scope |
| [`operations/local-development.md`](operations/local-development.md) | Developer/operator quick start and local stack workflow |
| [`design/api/public-api-contracts.md`](design/api/public-api-contracts.md) | Public edge/platform API contracts and route ownership |
| [`reference/features.md`](reference/features.md) | Implemented feature inventory |
| [`DOCUMENTATION_GOVERNANCE_REPORT.md`](DOCUMENTATION_GOVERNANCE_REPORT.md) | Documentation audit, classification, deletion/migration record, validation results |

## Architecture (`architecture/`)

| Document | Scope |
|---|---|
| [architecture/README.md](architecture/README.md) | Architecture set overview and conventions |
| [architecture/01-system-overview.md](architecture/01-system-overview.md) | Overview, capability status, principles, repo layout |
| [architecture/02-system-context.md](architecture/02-system-context.md) | Actors, external systems, trust boundaries, context diagram |
| [architecture/03-container-and-service-architecture.md](architecture/03-container-and-service-architecture.md) | Compose services, deployables, ports/networks, ownership, edge route ownership |
| [architecture/04-component-architecture.md](architecture/04-component-architecture.md) | Backend layers/engines, Rust modules, frontend components, core infrastructure |
| [architecture/05-request-lifecycle.md](architecture/05-request-lifecycle.md) | Public/in-app/agent request flows, streaming, failure/recovery |
| [architecture/06-ai-gateway-architecture.md](architecture/06-ai-gateway-architecture.md) | Rust edge: ingress/auth/limits/spend/idempotency/guardrails/SSE/costing/settlement |
| [architecture/07-provider-runtime-architecture.md](architecture/07-provider-runtime-architecture.md) | Provider runtime invoke/probe, adapters, credential router/broker, reliability |
| [architecture/08-platform-workspace-architecture.md](architecture/08-platform-workspace-architecture.md) | Platform/workspace APIs, tenancy, KB, agents, guardrails, admin, background overview |
| [architecture/09-frontend-architecture.md](architecture/09-frontend-architecture.md) | Next.js routes, state, API clients, streaming, UI subsystems, testing |
| [architecture/10-data-and-storage-architecture.md](architecture/10-data-and-storage-architecture.md) | PostgreSQL domains, Valkey keyspaces, Qdrant collections, storage, lifecycle |
| [architecture/11-security-architecture.md](architecture/11-security-architecture.md) | Trust boundaries, authn/authz, secrets/KEK, egress/SSRF, headers/CSRF, fail polarity |
| [architecture/12-observability-and-reliability.md](architecture/12-observability-and-reliability.md) | Logs/events/traces/prompt logs/health, failure modes, backups, QA remediation status |
| [architecture/diagrams/README.md](architecture/diagrams/README.md) | Diagram catalog and validation note |

## Design (`design/`)

| Document | Scope |
|---|---|
| [design/README.md](design/README.md) | Low-level design index |
| [design/database/README.md](design/database/README.md) | Database design index |
| [design/database/schema-design.md](design/database/schema-design.md) | Table domains, invariants, migrations landmarks |
| [design/database/erd.md](design/database/erd.md) | Mermaid ERDs for core domains |
| [design/database/indexing-and-partitioning.md](design/database/indexing-and-partitioning.md) | Index strategy, schema-split/partitioning status |
| [design/api/README.md](design/api/README.md) | API design index |
| [design/api/public-api-contracts.md](design/api/public-api-contracts.md) | Public `/v1/*`, platform `/api/v1/*`, route ownership, endpoint summary |
| [design/api/internal-api-contracts.md](design/api/internal-api-contracts.md) | `/internal/v1/*` seams, schemas/fixtures index, credential broker status |
| [design/api/error-and-streaming-contracts.md](design/api/error-and-streaming-contracts.md) | Error envelope/codes, idempotency, deadlines/retries, SSE contracts |
| [design/authentication-and-authorization/README.md](design/authentication-and-authorization/README.md) | Sessions/JWT/OAuth, signup anti-enumeration, API keys, org/RBAC, admin/internal gates |
| [design/providers-and-models/README.md](design/providers-and-models/README.md) | Providers, adapters, model registry/repository, routing, pricing |
| [design/providers-and-models/inference-services.md](design/providers-and-models/inference-services.md) | `embd`/`tei`/`ocr`/`laya` low-level architecture and failure behavior |
| [design/providers-and-models/models-dev-source-schema.md](design/providers-and-models/models-dev-source-schema.md) | Models.dev source endpoints and mapping policy |
| [design/usage-and-billing/README.md](design/usage-and-billing/README.md) | Costing, limits/reservations, spend source, holds/pools, outbox money events |
| [design/conversations-and-knowledge/README.md](design/conversations-and-knowledge/README.md) | Message tree/branching/compaction, attachments/shares/search, KB/RAG, memory |
| [design/agents-and-tools/README.md](design/agents-and-tools/README.md) | Agents/runs/approvals, tools/MCP/security, secrets vault |
| [design/guardrails/README.md](design/guardrails/README.md) | Deterministic/remote evaluation, resolution, enforcement, triggers/notifications |
| [design/background-processing/README.md](design/background-processing/README.md) | Schedulers, outbox/stream contract, KB ingest/purge, prompt-log queue, sweep |
| [migration/contracts/README.md](migration/contracts/README.md) | Active contract schemas/fixtures directory index |

## Operations (`operations/`)

| Document | Scope |
|---|---|
| [operations/README.md](operations/README.md) | Operations index |
| [operations/local-development.md](operations/local-development.md) | Setup, compose workflow, dev servers, tests |
| [operations/configuration.md](operations/configuration.md) | Env variables, boot gates, wiring, secrets |
| [operations/docker-and-services.md](operations/docker-and-services.md) | Service map, ports, networks, volumes, healthchecks, images/caps |
| [operations/database-migrations.md](operations/database-migrations.md) | Alembic workflow, migrate service, migration safety/rollback |
| [operations/backup-and-recovery.md](operations/backup-and-recovery.md) | PostgreSQL/Qdrant/Valkey/storage backup/restore procedures |
| [operations/troubleshooting.md](operations/troubleshooting.md) | Diagnosis commands and common failure diagnosis |
| [operations/observability.md](operations/observability.md) | Health/log/traces/prompt-log/admin observability operator guide |
| [operations/deployment-readiness.md](operations/deployment-readiness.md) | Production not-authorized status, required-for-prod, release gates, rollback |

## Security (`security/`)

| Document | Scope |
|---|---|
| [security/README.md](security/README.md) | Security docs index |
| [security/threat-model.md](security/threat-model.md) | Threat analysis and mitigation status |
| [security/security-controls.md](security/security-controls.md) | Implemented controls and verification assets |
| [security/security-limitations.md](security/security-limitations.md) | Accepted risks, residual exposures, deferred hardening |
| [SECURITY.md](SECURITY.md) | Security policy: reporting, versions, philosophy, disclosure |
| [security/devsecops/PIPELINE.md](security/devsecops/PIPELINE.md) | CI security/trust pipeline policy |
| [security/devsecops/RELEASE_CHECKLIST.md](security/devsecops/RELEASE_CHECKLIST.md) | Release security checklist |
| [security/devsecops/BACKUP_RESTORE.md](security/devsecops/BACKUP_RESTORE.md) | Backup/restore security policy note |
| [security/devsecops/SECURITY_RECONCILIATION.md](security/devsecops/SECURITY_RECONCILIATION.md) | Historical security wording reconciliation |

## Development (`development/`)

| Document | Scope |
|---|---|
| [development/README.md](development/README.md) | Development docs index |
| [development/coding-standards.md](development/coding-standards.md) | Rules summary, conventions, invariants |
| [development/testing-strategy.md](development/testing-strategy.md) | Test layers, isolation, reporting, commands |
| [development/contribution-guide.md](development/contribution-guide.md) | Setup, branches/commits/PR, review, security/license |
| [development/CREDENTIAL_ROTATION.md](development/CREDENTIAL_ROTATION.md) | KEK rotation runbook (gates pending) |
| [development/RUST_CUTOVER.md](development/RUST_CUTOVER.md) | Rust gateway service identity/cutover notes |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Pointer to canonical contribution guide |

## Reference (`reference/`)

| Document | Scope |
|---|---|
| [reference/README.md](reference/README.md) | Reference index |
| [reference/features.md](reference/features.md) | Implemented capabilities |
| [reference/faq.md](reference/faq.md) | FAQ |
| [reference/roadmap.md](reference/roadmap.md) | Implemented vs planned/deferred status |
| [reference/environment-variables.md](reference/environment-variables.md) | Grouped env var reference (`.env.example` authoritative) |
| [reference/service-ports.md](reference/service-ports.md) | Ports/network map |
| [reference/glossary.md](reference/glossary.md) | Terms/acronyms |
| [BRAND.md](BRAND.md) | Brand guide |

## Retained standalone documentation (preserved)

| Area | Entry point | Notes |
|---|---|---|
| Legal | [legal/00-README.md](legal/00-README.md) | Numbered legal set 01–20 (ToS, privacy, DPA, subprocessors, retention, disclosure, etc.) |
| Compliance | [compliance/operations/README.md](compliance/operations/README.md), [compliance/privacy/RETENTION.md](compliance/privacy/RETENTION.md), [compliance/legal/LEGAL_REVIEW.md](compliance/legal/LEGAL_REVIEW.md), [compliance/ai/DISCLAIMER.md](compliance/ai/DISCLAIMER.md) | AI governance, operations runbooks, privacy/DSR/retention, compliance implementation records |
| Open source | [opensource/INVENTORY.md](opensource/INVENTORY.md), [opensource/LICENSE_POLICY.md](opensource/LICENSE_POLICY.md), [opensource/SBOM.md](opensource/SBOM.md) | Inventory, license policy (CI checks), SBOM, notices generator |
| Root legal/security | [../LICENSE](../LICENSE), [../NOTICE](../NOTICE), [../THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md), [../SECURITY.md](../SECURITY.md), [../CHANGELOG.md](../CHANGELOG.md) | Preserved |
| Project component READMEs | [../backend/README.md](../backend/README.md), [../frontend/README.md](../frontend/README.md), [../embd/README.md](../embd/README.md), [../ocr/README.md](../ocr/README.md), [../laya/README.md](../laya/README.md), [../landing/README.md](../landing/README.md) | Component-level notes |
| Active workflow assets | [../AGENTS.md](../AGENTS.md), [../.opencode/rules/](../.opencode/rules/), [../.opencode/agents/](../.opencode/agents/), [../.opencode/commands/](../.opencode/commands/), [../frontend/AGENTS.md](../frontend/AGENTS.md), [quality/agents/ORCHESTRATOR_ARCHITECTURE.md](quality/agents/ORCHESTRATOR_ARCHITECTURE.md) | Preserved active instructions (not product docs) |
| Active contract/spec records | [migration/architecture/INTER_SERVICE_CONTRACTS.md](migration/architecture/INTER_SERVICE_CONTRACTS.md), [migration/contracts/README.md](migration/contracts/README.md), [migration/stage-1/OUTBOX_DESIGN.md](migration/stage-1/OUTBOX_DESIGN.md) | Referenced by rules/source/tests; retained (historical field text has status notes) |

## Archive (`archive/`)

Historical and audit documentation is retained but **non-authoritative**: see [archive/README.md](archive/README.md). Major archive areas:

- [archive/architecture/](archive/architecture/) — Stage A/B inventories, target/ownership/failure studies, ADR-linked designs, inference migration reports
- [archive/quality/](archive/quality/) — quality trackers/audits/discovery/specs/test catalogs/performance/naming/structure/orchestration; [manual-qa/](archive/quality/manual-qa/) (baseline reports, remediation, retest results, **evidence screenshots**); [manual-ui-testing/](archive/quality/manual-ui-testing/)
- [archive/migration/](archive/migration/) — ADR-01…ADR-16, migration closeout/stage reports, baseline/requirement tracker
- [archive/implementation/v2/](archive/implementation/v2/) — V2 campaign reports/audits/readiness/configuration guides
- [archive/observability/](archive/observability/) — historical observability gap audits/design/acceptance
- [archive/branching/](archive/branching/), [archive/design-history/](archive/design-history/), [archive/market-research/](archive/market-research/), [archive/security/](archive/security/), [archive/operations/](archive/operations/), [archive/legacy/](archive/legacy/), [archive/root/](archive/root/)

## Quality references retained at original path

- [quality/REQUIREMENT_TRACKER.md](quality/REQUIREMENT_TRACKER.md) — historical baseline tracker referenced by `.opencode/commands/module-sweep.md` (workflow asset reference; treat as historical status record, not current behavior)
- [quality/METRICS_TRACING_PLAN.md](quality/METRICS_TRACING_PLAN.md) — observability export plan referenced by `docker-compose.yml` comment (still largely factual; see operations/observability.md for current state)
- [quality/agents/ORCHESTRATOR_ARCHITECTURE.md](quality/agents/ORCHESTRATOR_ARCHITECTURE.md), [quality/agents/GRAPHIFY_USAGE.md](quality/agents/GRAPHIFY_USAGE.md), [quality/agents/AGENT_RESPONSIBILITY_MATRIX.md](quality/agents/AGENT_RESPONSIBILITY_MATRIX.md) — active orchestration docs referenced by `AGENTS.md` (preserved)
