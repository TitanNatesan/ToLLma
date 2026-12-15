# embd + OCR Defect Register

| ID | Defect | Severity | Status | Fix | Regression test |
|---|---|---|---|---|---|
| CFG-E | Unknown EMBD_ADAPTER_KIND → bare ValueError 500 (retryable, unactionable) | Medium | FIXED | 422 INVALID_CONFIGURATION, non-retryable | `test_embd_exhaustive.py::test_i03` |
| OCR-R1 | Transient gateway 401/408/429/5xx + nondeterministic JSON compliance failed extractions with no retry | Medium | FIXED | retry-once on transient/unparseable, then fail closed (no storms) | F509–F512 |
| E2E-M1 | mark_failed lost mapping rows when embed threw pre-queue | Medium | FIXED | mint row on failure path | `test_infra_e2e.py` |
| E2E-M2 | Ingest retry 500 on chunk UQ after embed failure | Medium | FIXED | replace stale rows; 422 when live rows exist | `test_infra_e2e.py` |
| UPSTREAM-1 | Provider returns 1 vector for N>1 inputs; empty string → dims-0 | Upstream | ACCEPTED (fail-closed, pinned) | single-input-per-call; adapter refuses | E24/E25 |
| UPSTREAM-2 | Gateway transient-401 rate ~20%; GLM JSON compliance coin-flip | Upstream | ACCEPTED (retry + alerting recommended) | — | — |
| GAP-1 | Backend sends no page images for PDFs (no rasterizer) | Feature gap | OPEN | needs poppler-class dep | — |

Pre-existing test-file + compose + seed issues fixed along the way: embd seed model id (`:latest` tag required), embd platform-default env override, qdrant healthcheck removal (no probe tools in image).
