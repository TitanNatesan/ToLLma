# Embedding/OCR Test Matrix (infrastructure campaign)

Legend: PASS = real inference observed. Live suites: `test_embd_rootcause.py`, `test_ocr_exhaustive.py` (43), `test_raster_p0.py` (21), `test_ocr_p05_live.py`, `test_infra_e2e.py` (15), `test_embd_exhaustive.py` (63), ocr/engine (22), embd/engine (27).

| Area | Scenario | Type | Model | Expected | Actual | Status |
|---|---|---|---|---|---|---|
| embd | direct single/repeat/batch/empty/long/unicode/unknown/bad-key | live | nomic-embed-text:latest 768d | 200/dims/deterministic; 500/401 edges | all match; N>1→1 vector, empty→dims-0 | PASS |
| embd | API single/batch/invalid/unknown/auth/unparseable/dead/timeout/concurrent/restart | live | same via embd :8002 | 200/422/404/401/503/502 | 502 N>1 + dims-0 refused; ready fixed R1 | PASS |
| embd | full ToLLma path + Qdrant 768/Cosine + retrieve top-1 | live | same | correct retrieval | 0.6831 top-1 | PASS |
| embd | 768→384 switch | live | bge-base-768 (synthetic 384 space) | 422 refuse | refused, no mixing | PASS |
| external | nomic via OpenWebUI; openai-3-small; gemini-001; bedrock titan | live/probe | various 768/1536/3072 | dims + norms | verified; gemini-004 retired; bedrock no IAM grant | PASS/BLOCKED |
| OCR config | endpoint/model/auth/limits/readiness/dead-base | live | glm-4.6V-Flash (test endpoint) | explicit states | all explicit; dead+CONFIRMED→ready 200 (documented) | PASS |
| OCR direct | print/rotated/columns/lang/oversized vs low-res/table/small/empty/corrupt | live | same | CER/WER or fail-closed | 0.000s or fail-closed; null crash FIXED | PASS |
| OCR PDF | text/scanned/mixed/multipage/tables/corrupt/encrypted/caps | live | same + rasterizer | routing + order + no dups | verified incl. 0-call native proof | PASS |
| OCR failure | creds/timeout/5xx/malformed/pages/partial/restart/recovery | live+hermetic | same | fail-closed + retry | verified; in-process restart recovered | PASS |
| OCR-to-RAG | upload→extract→chunk→embed→Qdrant→retrieve→cite (4 doc types) | live | vision + nomic-768 | citations correct | CER 0.000–0.040 | PASS |
| security | auth matrices, traversal, residue, isolation, truncation | live | — | deny + clean | all deny; 0 residue; ≤500 chars | PASS |
| ops | readiness transitions, restarts, combined load, logs | live | — | accurate + clean | ~1-2s recovery; no leaks | PASS |

No mocks on live paths. Skips are hermetic-only runs, never counted as live.
