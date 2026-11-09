# ToLLma V2 — Master Implementation Tracker

Campaign started: 2026-11-08. Branch `org`. Authority: existing security behavior > ADRs > contracts > roadmap > conventions.

## Phase status

| Phase | Status | Report |
|---|---|---|
| 1 Foundation & Reliability | COMPLETED | `PHASE_1_REPORT.md` |
| 2 Gateway Intelligence & Reliability | COMPLETED | `PHASE_2_REPORT.md` |
| 3 Prompts, Embedding (`embd`), OCR | COMPLETED | `PHASE_3_REPORT.md` |
| 4 Knowledge Bases & RAG | COMPLETED | `PHASE_4_REPORT.md` |
| 5 Agents, Tools, MCP, Approvals | COMPLETED | `PHASE_5_REPORT.md` |
| 6 Memory, Evals, Multimodal, Hardening | NOT_STARTED | — |

## Phase 1 requirements

| ID | Description | Status | Owner | Evidence |
|---|---|---|---|---|
| 1.1 | Dependency boundaries: remove services→api inversions (generation.py:617-618, guardrails/llm.py:36-37, jobs/scheduler.py:31) | COMPLETED | backend | pending |
| 1.2 | Tenancy/authorization: shared scope-resolution helper reuse, 404-oracle preserved | COMPLETED | explore | pending |
| 1.3 | Prompt-log reliability: bounded-queue backpressure + overflow metrics, no silent loss, idempotent persistence | COMPLETED | backend | pending |
| 1.4 | Observability: correlation/trace IDs, span interface, PromptLog+Score preserved, redaction | COMPLETED | backend | pending |
| 1.5 | Capability model: generation/image/ocr/text-emb/multimodal-emb/rerank flags on registry, no assumption-marking | COMPLETED | backend | pending |
| 1.6 | Tests: queue-overflow, authz, boundary, capability, gateway regression | COMPLETED | tester | pending |

## Phase 2–6

Decomposed at phase entry. Canonical specs: `TOLLMA_V2_*.md` + `TOLLMA_V2_ARCHITECTURE_SUMMARY.json`.

## Live campaign (2026-11-09)

- Audit VERIFIED (L1/L2 fixed, L3 open). Qdrant/migration/isolation VERIFIED live. MCP VERIFIED live (+2 fixes). E2E 6/6 (model steps PLUMBING-ONLY). Security 17/17 (+2 race fixes). Reports: LIVE_INTEGRATION_REPORT.md, PRODUCTION_READINESS_REPORT.md (READY WITH CONDITIONS). Open: Q1 approval-resume decision.

## Readiness campaign wave 2 (2026-11-09)

- E2E/security/frontend/ops VERIFIED; 11 defects logged (D1 ACCEPTED/BLOCKED env, rest FIXED/DECIDED). Full backend suite tally pending; frontend 498/498 green.
