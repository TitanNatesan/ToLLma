# Live Verification Tracker (V2)

Status values: VERIFIED / FAILED / BLOCKED / NOT_TESTED / ACCEPTED_RISK.

## Stage 1 — Independent audit: DONE (2026-11-09)

All 6 phase commits exist; single head `memory_p6b_widen_checks`; OpenAPI 327 paths; all claimed modules present and wired except by-design-unwired embd/ocr sub-apps. Full report: `LIVE_AUDIT_REPORT.md`.

**Gap confirmed (defect): user-level embedding configuration does NOT exist.** Registry is admin-only; users select but cannot register. Remediation: owner-scoped embedding-model rows + user CRUD (Stage 6 item L1). Also: stale CAP_FILTERS (8/14 flags), KB pin accepts disabled rows, agent_runs router anomaly (works).

## Stage 2 — Environments

| Env | Status | Notes |
|---|---|---|
| Postgres / Valkey / backend / frontend | VERIFIED | compose healthy, :8000/:3000 |
| Qdrant | VERIFIED | `tollms-qdrant-test` qdrant:v1.12.4 on :6333 (test-only container, not compose) |
| Embedding inference | VERIFIED (surrogate) | fastembed bge-small-en-v1.5 (384d) real vectors; Qwen3-VL-Embedding-2B BLOCKED (no GPU/hosted key) |
| OCR inference | BLOCKED | Qwen-VL-OCR needs GPU/hosted VLM; native-text path verifiable with real PDFs |
| MCP server | READY | `mcp` 1.28.1 installed; will run real FastMCP server over HTTP |
| Live LLM provider | BLOCKED | no provider keys in env; chat E2E via FakeAdapter = plumbing only |

## Stage 3 — Live AI infra

| Item | Status | Evidence |
|---|---|---|
| Qwen3 identity/dims/encoding | BLOCKED | no model access; UNVERIFIED flag correct |
| Surrogate embedding E2E (register/embed/Qdrant/retrieve) | VERIFIED | live test_live_qdrant_verify.py 3/3: real fastembed bge-small-384 vectors + real Qdrant (collection/search/filter/delete/read-back) |
| User-level alt model config | VERIFIED | L1 committed (`9a3fd17`); user CRUD + 404-oracle + KB pin scope/status + vault resolution, 6/6 tests |
| Migration + rollback live | VERIFIED | 384d to 768d dual-write/backfill/cutover/rollback/retire on real Qdrant + PG mapping rows |
| Cross-tenant isolation (vectors) | VERIFIED | as-A sees zero B points AND zero B text, symmetric, via real retrieve_test |
| OCR native path live | TESTING | real PDFs via pypdf |
| Qwen-VL-OCR inference | BLOCKED | no VLM access |
| MCP live | TESTING | real FastMCP server |

## Stage 4 — E2E workflows: TESTING (plumbing via fakes where provider-blocked; labeled honestly)

## Stage 5 — Security/reliability live: TESTING

## Stage 6 — Defects

| ID | Defect | Status |
|---|---|---|
| L1 | No user-level embedding registration (admin-only registry) | FIXED + VERIFIED (owner-scoped rows, `9a3fd17`, live-tested) |
| L2 | KB pin accepts disabled/unverified rows (fails only at embed) | FIXED (422 at pin time, in L1) |
| L3 | Stale frontend CAP_FILTERS (8/14) | OPEN |

## Stage 7 — Operational: PENDING

## Stage 8 — Reports: `LIVE_INTEGRATION_REPORT.md`, `PRODUCTION_READINESS_REPORT.md` PENDING

## Infra campaign (2026-11-09)

- embd exhaustive VERIFIED (63-test battery, CFG-E fixed). OCR exhaustive VERIFIED (43 tests; inference proven via vision endpoint, deployment config OPEN). E2E A-E + concurrency VERIFIED (15 tests, 2 fixes). Deliverables: EMBD_TEST_REPORT, OCR_TEST_REPORT, EMBD_OCR_SECURITY_REPORT, EMBD_OCR_E2E_REPORT, EMBD_OCR_DEFECT_REGISTER, EMBD_OCR_FINAL_READINESS_REPORT.
