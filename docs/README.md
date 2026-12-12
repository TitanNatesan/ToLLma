# Documentation Index

Status: navigation/source-of-truth index, 2026-12-11 (branch `rust-dev` @
`686603d`). This file maps each `docs/` area to its canonical file(s) and a
one-line purpose. It does not summarise their contents. Every linked path
below was existence-checked (`test -f`) when this index was written.

## 1. Authoritative status trio (quality)

These three are the canonical tracker / evidence / resume set. Per
`docs/quality/CODEBASE_OPTIMIZATION_COMPLETION_TRACKER.md:3-16` the
autonomous tracker is the canonical ledger, and per
[`quality/UNIFIED_STATUS_INDEX.md`](quality/UNIFIED_STATUS_INDEX.md) `:3`
("the autonomous tracker is canonical for every ID it rows") it outranks the
frozen Part-9 baseline in
[`quality/REQUIREMENT_TRACKER.md`](quality/REQUIREMENT_TRACKER.md).

| Role | Canonical file | Purpose |
|---|---|---|
| Tracker (canonical ledger) | [`quality/AUTONOMOUS_REQUIREMENT_COMPLETION_TRACKER.md`](quality/AUTONOMOUS_REQUIREMENT_COMPLETION_TRACKER.md) | Per-ID status rows with in-row evidence |
| Evidence | [`quality/AUTONOMOUS_REQUIREMENT_COMPLETION_EVIDENCE.md`](quality/AUTONOMOUS_REQUIREMENT_COMPLETION_EVIDENCE.md) | Evidence backing tracker rows |
| Resume | [`quality/AUTONOMOUS_REQUIREMENT_COMPLETION_RESUME.md`](quality/AUTONOMOUS_REQUIREMENT_COMPLETION_RESUME.md) | Resume checkpoint, updated in place |
| Cross-tracker index | [`quality/UNIFIED_STATUS_INDEX.md`](quality/UNIFIED_STATUS_INDEX.md) | Area index + recorded conflicts (C-1…C-10) + open gates |
| Open-rows index | [`quality/CODEBASE_OPTIMIZATION_COMPLETION_TRACKER.md`](quality/CODEBASE_OPTIMIZATION_COMPLETION_TRACKER.md) | Open actionable rows only; points back to the trio above |
| Frozen baseline | [`quality/REQUIREMENT_TRACKER.md`](quality/REQUIREMENT_TRACKER.md) | 2026-12-08/09 mission baseline (Part 9); not updated in place |

`CODEBASE_OPTIMIZATION_*` siblings: as of 2026-12-11 the only file matching
`docs/quality/CODEBASE_OPTIMIZATION_*` is
[`quality/CODEBASE_OPTIMIZATION_COMPLETION_TRACKER.md`](quality/CODEBASE_OPTIMIZATION_COMPLETION_TRACKER.md)
(exists). No `CODEBASE_OPTIMIZATION_*` evidence/resume sibling exists yet
(pending/absent) — the AUTONOMOUS_* trio above remains the evidence and
resume source of truth.

## 2. Area index

| Area | Canonical file(s) | Purpose (one line) |
|---|---|---|
| Repository root docs | [`ARCHITECTURE.md`](ARCHITECTURE.md), [`OPERATIONS.md`](OPERATIONS.md), [`ROADMAP.md`](ROADMAP.md), [`SECURITY.md`](SECURITY.md) | Top-level architecture, operations, roadmap, security pointers |
| `architecture/` | [`architecture/REPOSITORY_MODULE_OWNERSHIP.md`](architecture/REPOSITORY_MODULE_OWNERSHIP.md) (ownership index), [`architecture/SERVICE_OWNERSHIP.md`](architecture/SERVICE_OWNERSHIP.md), [`architecture/DATA_OWNERSHIP.md`](architecture/DATA_OWNERSHIP.md), [`architecture/SCHEMA_SPLIT_PLAN.md`](architecture/SCHEMA_SPLIT_PLAN.md) | Service/module ownership, data ownership, deferred schema-split plan |
| `architecture/` (contracts/target) | [`architecture/API_CONTRACTS.md`](architecture/API_CONTRACTS.md), [`architecture/TOLLMA_TARGET_ARCHITECTURE.md`](architecture/TOLLMA_TARGET_ARCHITECTURE.md), [`architecture/FINAL_CODEBASE_ARCHITECTURE_AUDIT.md`](architecture/FINAL_CODEBASE_ARCHITECTURE_AUDIT.md) | API contracts, target architecture, codebase audit |
| `architecture/audit/` | [`architecture/audit/MODULE_AND_SERVICE_INVENTORY.md`](architecture/audit/MODULE_AND_SERVICE_INVENTORY.md) | Point-in-time audit inventory (historical input to the ownership docs) |
| `architecture/inference/` | [`architecture/inference/INFERENCE_ENGINE_ARCHITECTURE.md`](architecture/inference/INFERENCE_ENGINE_ARCHITECTURE.md) | Inference engine architecture + migration reports in this subdir |
| `branching/` | [`branching/architecture.md`](branching/architecture.md) | Branching-model design notes (api/frontend/migration/testing siblings in dir) |
| `compliance/` | [`compliance/operations/README.md`](compliance/operations/README.md), [`compliance/privacy/RETENTION.md`](compliance/privacy/RETENTION.md) | Compliance operations runbooks; privacy retention/DSR |
| `deployment/` | [`deployment/PRODUCTION_DEPLOYMENT.md`](deployment/PRODUCTION_DEPLOYMENT.md), [`deployment/OPERATIONS_RUNBOOK.md`](deployment/OPERATIONS_RUNBOOK.md) | Production deployment + operations runbook |
| `development/` | [`development/MICROSERVICE_DEVELOPMENT.md`](development/MICROSERVICE_DEVELOPMENT.md), [`development/RUST_CUTOVER.md`](development/RUST_CUTOVER.md) | Microservice development guide; Rust cutover |
| `implementation/v2/` | [`implementation/v2/IMPLEMENTATION_TRACKER.md`](implementation/v2/IMPLEMENTATION_TRACKER.md) | v2 implementation tracker (historical phase reports in dir) |
| `legal/` | [`legal/00-README.md`](legal/00-README.md) | Legal document set index (ToS, privacy, DPA, … numbered 01–20) |
| `market-research/` | [`market-research/TOLLMA_POSITIONING_AND_MESSAGING.md`](market-research/TOLLMA_POSITIONING_AND_MESSAGING.md) | Positioning/messaging + competitor research |
| `migration/` | [`migration/FINAL_MIGRATION_REPORT.md`](migration/FINAL_MIGRATION_REPORT.md), [`migration/REQUIREMENT_TRACKER.md`](migration/REQUIREMENT_TRACKER.md) | Migration closeout report + tracker |
| `migration/architecture/` | [`migration/architecture/INTER_SERVICE_CONTRACTS.md`](migration/architecture/INTER_SERVICE_CONTRACTS.md), [`migration/architecture/ADR/ADR-14.md`](migration/architecture/ADR/ADR-14.md) | Inter-service contracts; ADR-01…ADR-15 decisions (ADR-14 = deployment topology) |
| `model-repository/` | [`model-repository/models-dev-source-schema.md`](model-repository/models-dev-source-schema.md) | Models.dev source schema for the model repository |
| `observability/` | [`observability/implementation-plan.md`](observability/implementation-plan.md), [`observability/acceptance.md`](observability/acceptance.md) | Observability implementation plan + acceptance |
| `opensource/` | [`opensource/INVENTORY.md`](opensource/INVENTORY.md) | Open-source inventory / licence policy / SBOM |
| `org-teams-design/` | [`org-teams-design/01-domain-model.md`](org-teams-design/01-domain-model.md) | Org/teams domain model (numbered 01–08 design set) |
| `quality/` | Trio in §1 + [`quality/CUTOVER_CHECKLIST.md`](quality/CUTOVER_CHECKLIST.md) + [`quality/DB-08_PURGE_DECOMPOSITION_PLAN.md`](quality/DB-08_PURGE_DECOMPOSITION_PLAN.md) | Status/evidence, cutover gates, DB-08 purge plan |
| `quality/architecture/` | [`quality/architecture/LEDGER_OWNERSHIP.md`](quality/architecture/LEDGER_OWNERSHIP.md), [`quality/architecture/REGISTRY_OWNERSHIP.md`](quality/architecture/REGISTRY_OWNERSHIP.md), [`quality/architecture/SERVICE_NAMING_AUDIT.md`](quality/architecture/SERVICE_NAMING_AUDIT.md) | Ledger, registry, and service-naming ownership decisions |
| `quality/agents/` | [`quality/agents/ORCHESTRATOR_ARCHITECTURE.md`](quality/agents/ORCHESTRATOR_ARCHITECTURE.md), [`quality/agents/AGENT_RESPONSIBILITY_MATRIX.md`](quality/agents/AGENT_RESPONSIBILITY_MATRIX.md), [`quality/agents/GRAPHIFY_USAGE.md`](quality/agents/GRAPHIFY_USAGE.md) | Agent orchestration architecture, responsibility matrix, Graphify usage |
| `quality/orchestration/` | [`quality/orchestration/EXECUTION_LOG.md`](quality/orchestration/EXECUTION_LOG.md), [`quality/orchestration/CONTINUATION_STATE.md`](quality/orchestration/CONTINUATION_STATE.md) | Execution log + continuation state |
| `quality/defects/` | [`quality/defects/DEFECT_REGISTER.md`](quality/defects/DEFECT_REGISTER.md) | Defect register |
| `quality/database/` | [`quality/database/MIGRATION_SAFETY.md`](quality/database/MIGRATION_SAFETY.md) | Migration safety |
| `quality/baseline/` | [`quality/baseline/DEEP_TESTING_BASELINE.md`](quality/baseline/DEEP_TESTING_BASELINE.md) | Deep-testing baseline |
| `quality/discovery/` | [`quality/discovery/DISCOVERY_CROSS_VALIDATION_REPORT.md`](quality/discovery/DISCOVERY_CROSS_VALIDATION_REPORT.md) | Discovery inventories + cross-validation |
| `quality/specifications/` | [`quality/specifications/DETAILED_FUNCTIONAL_REQUIREMENTS.md`](quality/specifications/DETAILED_FUNCTIONAL_REQUIREMENTS.md), [`quality/specifications/REQUIREMENT_TRACEABILITY_MATRIX.md`](quality/specifications/REQUIREMENT_TRACEABILITY_MATRIX.md) | Functional requirements + traceability matrix |
| `quality/test-catalog/` | [`quality/test-catalog/MASTER_TEST_CASE_CATALOG.md`](quality/test-catalog/MASTER_TEST_CASE_CATALOG.md) | Master test-case catalog (+ boundary/negative/security/UI catalogs) |
| `quality/performance/` | [`quality/performance/PERFORMANCE_BASELINE.md`](quality/performance/PERFORMANCE_BASELINE.md), [`quality/performance/FINAL_PERFORMANCE_REPORT.md`](quality/performance/FINAL_PERFORMANCE_REPORT.md) | Performance baseline + final report |
| `quality/manual-ui-testing/` | [`quality/manual-ui-testing/UI_TEST_PLAN.md`](quality/manual-ui-testing/UI_TEST_PLAN.md), [`quality/manual-ui-testing/UI_DEFECT_TRACKER.md`](quality/manual-ui-testing/UI_DEFECT_TRACKER.md) | Manual UI test plan/tracker/results |
| `quality/naming/` + `quality/structure/` | [`quality/naming/NAMING_FINAL_REPORT.md`](quality/naming/NAMING_FINAL_REPORT.md), [`quality/structure/STRUCTURE_FINAL_REPORT.md`](quality/structure/STRUCTURE_FINAL_REPORT.md) | Naming/structure audits + rename trackers (historical) |
| `quality/audit/` + `quality/security/` | [`quality/audit/TOLLMA_COMPREHENSIVE_CODEBASE_AUDIT.md`](quality/audit/TOLLMA_COMPREHENSIVE_CODEBASE_AUDIT.md), [`quality/security/ACCEPTED_RISKS.md`](quality/security/ACCEPTED_RISKS.md) | Comprehensive audit; accepted security risks |
| `requirements/` | [`requirements/organizations-and-teams.md`](requirements/organizations-and-teams.md) | Organizations-and-teams requirements |
| `security/` | [`security/THREAT_MODEL.md`](security/THREAT_MODEL.md), [`security/REMEDIATION.md`](security/REMEDIATION.md) | Threat model + remediation tracking |

Final-verdict reports (point-in-time, not live trackers) live in `quality/`:
[`quality/FINAL_PRODUCTION_READINESS_REPORT.md`](quality/FINAL_PRODUCTION_READINESS_REPORT.md),
[`quality/FINAL_RELEASE_READINESS_REPORT.md`](quality/FINAL_RELEASE_READINESS_REPORT.md),
[`quality/FINAL_ARCHITECTURE_VERIFICATION.md`](quality/FINAL_ARCHITECTURE_VERIFICATION.md) —
see [`quality/UNIFIED_STATUS_INDEX.md`](quality/UNIFIED_STATUS_INDEX.md) §1 for
which verdict applies to which area.

## 3. How to resolve conflicts

1. Live status: autonomous tracker (§1) wins over frozen Part 9 and over
   final reports (`quality/UNIFIED_STATUS_INDEX.md:3-8`).
2. Ownership: [`architecture/SERVICE_OWNERSHIP.md`](architecture/SERVICE_OWNERSHIP.md)
   + [`architecture/DATA_OWNERSHIP.md`](architecture/DATA_OWNERSHIP.md), indexed by
   [`architecture/REPOSITORY_MODULE_OWNERSHIP.md`](architecture/REPOSITORY_MODULE_OWNERSHIP.md);
   code lines quoted there win over stale doc lines (recorded conflict C-3 style).
3. Schema split: [`architecture/SCHEMA_SPLIT_PLAN.md`](architecture/SCHEMA_SPLIT_PLAN.md)
   is plan-only/deferred (§8) — it authorises no migration by itself.
4. Purge decomposition: [`quality/DB-08_PURGE_DECOMPOSITION_PLAN.md`](quality/DB-08_PURGE_DECOMPOSITION_PLAN.md)
   is the persisted DB-08 plan behind the tracker rows.
