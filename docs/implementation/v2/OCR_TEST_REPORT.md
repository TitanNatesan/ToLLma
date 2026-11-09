# OCR Test Report (infrastructure campaign)

Config audit: `OCR_BASE_URL` unset, `OCR_MODEL` unset, `OCR_API_KEY` empty, `OCR_CAPABILITY_CONFIRMED` unset → service self-defaults to `qwen-vl-ocr` UNVERIFIED, `/ready` 503 fail-closed. Viability: **VIABLE** — OpenWebUI `ucx0204/glm-4.6V-Flash-Q8` transcribed a generated fixture 8/8 phrases (test-only wiring, nothing committed).

| ID | Category | Scenario | Type | Expected | Actual | Status |
|---|---|---|---|---|---|---|
| L201–L203,L205 | positive/real inference | PNG/JPEG/multipage/table via real OcrClient→router→engine→adapter | live | content + order + provenance | cer 0.000–0.391, key phrases exact | PASS |
| L204 | real inference | transient gateway 401 | live | fail-closed, no fabrication | failed closed, no text invented | PASS (provider-side) |
| R301–R304 | routing | native-sufficient zero calls; scanned exactly-1; retry no poison | live+instrumented | routing contract | holds | PASS |
| N401–N415 | negative | 15 malformed/boundary/traversal cases | live | fail-closed, text=="" | all fail closed | PASS |
| F501–F512 | failures | dead provider, bad creds, timeout, malformed, partial, restart, ready | live+mock | fail-closed + retry regressions | PASS (incl. new retry tests) | PASS |
| S601–S605 | security | auth matrix, traversal, TMPDIR residue, isolation, truncation | live | deny + clean + ≤500 chars | PASS | PASS |

Defect fixed: transient 401/408/429/5xx + unparseable-output retry-once in `ocr/.../adapters.py` (no retry storms; persistent breakage still fails fast). Evidence: `backend/tests/test_ocr_exhaustive.py` (43 tests), `ocr/tests/test_engine.py` (19 passed). ~38 vision calls.

Caveats: backend sends no page images for PDFs (no rasterizer — feature gap, scanned PDFs fail explicitly); gateway transient-401 rate ~20% (infra-side; retry landed).
