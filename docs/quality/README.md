# Quality Directory (Active References Only)

Most historical quality trackers, audits, discovery inventories, specifications, test catalogs, performance reports, and manual QA evidence have been archived under [`../archive/quality/`](../archive/quality/) and are **non-authoritative**. See [`../DOCUMENTATION_GOVERNANCE_REPORT.md`](../DOCUMENTATION_GOVERNANCE_REPORT.md) for the full classification.

Three active-reference items intentionally remain at their original paths so active workflow rules, commands, and compose/source comments are not broken:

| Path | Why preserved |
|---|---|
| [`agents/`](agents/ORCHESTRATOR_ARCHITECTURE.md) | Active orchestration docs referenced by `AGENTS.md` (`ORCHESTRATOR_ARCHITECTURE.md`, `GRAPHIFY_USAGE.md`, `AGENT_RESPONSIBILITY_MATRIX.md`) — preserved unchanged |
| [`REQUIREMENT_TRACKER.md`](REQUIREMENT_TRACKER.md) | Referenced by active `.opencode/commands/module-sweep.md`; historical baseline record, not current behavior |
| [`METRICS_TRACING_PLAN.md`](METRICS_TRACING_PLAN.md) | Referenced by `docker-compose.yml` comment; still describes plan/inert observability wiring (current state in [`../operations/observability.md`](../operations/observability.md)) |

Manual QA baseline reports, remediation/retest reports, and evidence screenshots are preserved under [`../archive/quality/manual-qa/`](../archive/quality/manual-qa/). Current remediation status is summarized in [`../architecture/12-observability-and-reliability.md`](../architecture/12-observability-and-reliability.md#manual-qa-remediation-status).
