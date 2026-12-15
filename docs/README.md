# ToLLma Documentation

This directory is the authoritative documentation system for ToLLma. Start with the central index: [`DOCUMENTATION_INDEX.md`](DOCUMENTATION_INDEX.md). The classification of all historical documents and the governance rules are recorded in [`DOCUMENTATION_GOVERNANCE_REPORT.md`](DOCUMENTATION_GOVERNANCE_REPORT.md).

## Structure

| Directory | Purpose |
|---|---|
| [`architecture/`](architecture/README.md) | Current system architecture, service/deployable topology, request lifecycle, gateway, runtime, platform/workspace, frontend, data/storage, security, observability, diagrams |
| [`design/`](design/README.md) | Low-level designs: database/ERD/indexes, API contracts, authentication/authorization, providers/models/inference services, usage/billing, conversations/KB/memory, agents/tools/secrets, guardrails, background processing |
| [`operations/`](operations/README.md) | Local development, configuration, Docker/services, migrations, backup/recovery, troubleshooting, observability, deployment readiness |
| [`security/`](security/README.md) | Threat model, implemented security controls, accepted risks/limitations, DevSecOps/CI policy |
| [`development/`](development/README.md) | Coding standards, testing strategy, contribution guide, KEK rotation and Rust cutover notes |
| [`reference/`](reference/README.md) | Feature status, FAQ, roadmap, environment variables, ports, glossary, brand |
| [`legal/`](legal/00-README.md) | Legal document set (retained in place; preserved) |
| [`compliance/`](compliance/operations/README.md) | Compliance/privacy/legal operations documentation (retained in place; preserved) |
| [`opensource/`](opensource/INVENTORY.md) | Open-source inventory, licence policy, SBOM and generator (retained in place; preserved) |
| [`archive/`](archive/README.md) | Historical/audit/migration/acceptance material, including manual QA reports and evidence — non-authoritative |
| [`migration/contracts/`](migration/contracts/README.md) | Active internal-contract JSON schemas and fixtures (source of truth for contract tests) |
| [`migration/architecture/INTER_SERVICE_CONTRACTS.md`](migration/architecture/INTER_SERVICE_CONTRACTS.md) | Active field-level internal contract design record (referenced by project rules/source; status notes apply) |
| [`quality/agents/`](quality/agents/ORCHESTRATOR_ARCHITECTURE.md) | Active orchestration docs referenced by `AGENTS.md` (preserved in place) |

## Authoritative sources and assets outside docs

- Active project instructions: [`../AGENTS.md`](../AGENTS.md), [`../.opencode/rules/`](../.opencode/rules/) (workflow, database, fastapi-backend, frontend, test, docker, coding-standards, axum-backend), [`../.opencode/agents/`](../.opencode/agents/), [`../.opencode/commands/`](../.opencode/commands/), [`../.opencode/memory.md`](../.opencode/memory.md) (append-only task history), [`../frontend/AGENTS.md`](../frontend/AGENTS.md), and active skills under `../.agents/skills/`.
- Configuration source of truth: [`../.env.example`](../.env.example); topology: [`../docker-compose.yml`](../docker-compose.yml).
- Product entry: [`../README.md`](../README.md).

## Documentation rules

- One authoritative document per architectural topic (see architecture/design/operations/security/development/reference indices). Do not duplicate content across docs; link instead.
- Distinguish implemented behavior from proposed/deferred work; cite repo-relative source paths; verify env names/ports/service names against current compose/`.env.example`/source.
- Historical/audit/migration reports belong under `archive/` and are explicitly non-authoritative. Do not add new overview/status reports outside the canonical structure without updating the index.
- Legal, compliance, and open-source documents are retained separately and must not be deleted or folded into engineering docs without approval.
- Every docs directory has a README/index; relative links and Mermaid blocks are validated per documentation change (see governance report).
