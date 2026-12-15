# Archive — Historical and Non-Authoritative Documentation

Everything under `docs/archive/` is retained for traceability, audit evidence, or migration/acceptance history. **None of it is authoritative** for current behavior; canonical documentation lives in the top-level `docs/{architecture,design,operations,security,development,reference}/` directories and `docs/DOCUMENTATION_INDEX.md`.

## What is archived here

| Path | Original area | Why retained |
|---|---|---|
| `architecture/` | Stage A/B inventories, target architecture, ownership audits, inference migration reports, failure/connection studies, autonomous checkpoints | Historical design/audit/migration record; current architecture rewritten in `docs/architecture/` and `docs/design/` |
| `quality/` | Quality trackers, audits, discovery inventories, specifications, test catalogs, performance/security/naming/structure/orchestration reports, `manual-qa/` (baseline reports, remediation/retest reports, **evidence screenshots**), `manual-ui-testing/`, accepted risks | Historical QA/audit/acceptance value; manual QA evidence and baseline reports preserve remediation traceability. `docs/quality/agents/` (active orchestration docs referenced by `AGENTS.md`), `docs/quality/REQUIREMENT_TRACKER.md` (workflow command reference), and `docs/quality/METRICS_TRACING_PLAN.md` (compose comment reference) remain in place outside the archive. |
| `migration/` | ADR-01…ADR-16, migration final reports, stage reports, requirement tracker, audit/baseline | Historical migration decisions/evidence; active contract schemas/fixtures remain in `docs/migration/contracts/` and active `docs/migration/architecture/INTER_SERVICE_CONTRACTS.md` remains in place |
| `implementation/v2/` | V2 campaign phase reports, audits, readiness/defect/security reports, deployment guides, embedding/OCR reports | Historical implementation campaign record; current design extracted into canonical docs (inference sidecars, KB/RAG, deployment/ops) |
| `observability/` | Gap audits, implementation plan, design drafts, acceptance records | Historical observability design/acceptance; current state in `docs/architecture/12...`, `docs/operations/observability.md` |
| `branching/` | Branching/compaction reports (api/architecture/frontend/migration/sharing/testing) | Historical feature implementation reports; current behavior in `docs/design/conversations-and-knowledge/README.md` |
| `design-history/` | `requirements/organizations-and-teams.md`, `org-teams-design/01..08` | Requirements/design specification history; implemented behavior in `docs/design/authentication-and-authorization/README.md` |
| `market-research/` | Competitor/positioning/landing research | Historical product/marketing material, not product docs |
| `security/` | Historical audits/proposed diffs/security reports | Historical audit trail; current posture in `docs/security/` and active devsecops docs remain in `docs/security/devsecops/` |
| `root/` | Root-level TOLLMA_* discovery/architecture/roadmap drafts, summaries, open-source release report, reports/ | Historical root planning artifacts superseded by canonical docs |
| `legacy/` or `architecture/legacy` | `docs/ARCHITECTURE.md`, `docs/FEATURES.md`, `docs/FAQ.md`, `docs/ROADMAP.md`, etc. if moved here (superseded versions) | Superseded current-state docs kept for history; canonical replacements in reference/ |

## Preservation notes

- `docs/quality/manual-qa/**` (including all `evidence/` screenshots and retest evidence) is preserved unmodified under `docs/archive/quality/manual-qa/` — do not delete evidence files.
- `docs/legal/**`, `docs/compliance/**`, `docs/opensource/**`, LICENSE/NOTICE/THIRD_PARTY_NOTICES/SECURITY policy files are retained outside the archive untouched.
- Historical documents contain stale line references, retired service names (`s1-gateway`, `gateway-rs`, monolith `backend`), and superseded statuses; do not cite them as current behavior.
- For the classification of every original document (keep/consolidate/rewrite/archive/delete), reasons, and destinations, see [`../DOCUMENTATION_GOVERNANCE_REPORT.md`](../DOCUMENTATION_GOVERNANCE_REPORT.md).
