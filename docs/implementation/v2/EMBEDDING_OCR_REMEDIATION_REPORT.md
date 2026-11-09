# Embedding/OCR Remediation Report

| ID | Symptom | Root cause | Fix | Regression test | Status |
|---|---|---|---|---|---|
| R1 | `/ready` 200 with dead adapter | readiness reflected registry only | probe adapter `health()` per servable row; 503 when none healthy | `test_embd_rootcause.py` (2) | FIXED + live-verified post-rebuild |
| CFG-E | unknown adapter kind → bare ValueError 500 | unhandled ValueError in factory path | 422 INVALID_CONFIGURATION, non-retryable | `test_embd_exhaustive.py::test_i03` | FIXED (prior round) |
| E2E-M1 | mark_failed lost mapping rows when embed threw pre-queue | no row existed to mark | mint row on failure path | `test_infra_e2e.py` | FIXED (prior round) |
| E2E-M2 | ingest retry 500 on chunk UQ | stale rows not replaced | replace stale; 422 when live rows exist | `test_infra_e2e.py` | FIXED (prior round) |
| OCR-N1 | null-shape gateway reply → bare TypeError → misleading MODEL_UNAVAILABLE | OCR adapter missing TypeError catch (backend adapters have it) | catch TypeError → PROVIDER_ERROR unparseable + single retry | `ocr/tests/test_engine.py` (+3) | FIXED + live-verified post-rebuild |
| NEW-D1 | .env.example missing EMBD_SEED_*/PLATFORM_DEFAULT | docs drift | added commented knobs | config grep | FIXED |
| NEW-D2 | postgres missing restart policy | compose omission | `restart: unless-stopped` | `compose config -q` | FIXED |
| UPSTREAM-1 | N>1 → 1 vector; empty → dims-0 | Ollama deployment limitation | fail-closed (no fix; documented) | E24/E25 pinned | ACCEPTED |
| UPSTREAM-2 | transient gateway 401s/empty JSON (~20%) | provider-side instability | single retry; monitor recommendation | F-series | ACCEPTED (mitigated) |
| GAP-1 | backend sent no page images (no rasterizer) | missing capability | pypdfium2 rasterizer + per-page routing (prior round) | `test_raster_p0.py` (21) | FIXED |
