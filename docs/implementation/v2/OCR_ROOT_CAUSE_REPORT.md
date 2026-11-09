# OCR Root-Cause Report (internal ocr)

Date: 2026-11-09. OCR service healthy; model `ucx0204/glm-4.6V-Flash-Q8:latest` via OpenWebUI vision endpoint (test-configured, capability-confirmed in env).

## What was failing

1. **Null-shape crash (CONFIRMED, FIXED).** Garbage/non-image bytes → gateway HTTP 200 with `choices:null`-style slots → `r.json()["choices"][0]` raised bare `TypeError`, escaping `except (KeyError, IndexError, ValueError)` → surfaced as `MODEL_UNAVAILABLE: 'NoneType' object is not subscriptable`. Root cause: OCR adapter was the outlier (backend gateway adapters already catch `TypeError`). Fix: `ocr/src/ocr/engine/adapters.py:166` — added `TypeError` to the tuple; null shapes fail closed as `PROVIDER_ERROR "unparseable output"` with standard single retry. Regression: 3-case parametrized test in `ocr/tests/test_engine.py`. Rebuilt + verified (22 passed).
2. **Readiness reflected only the capability flag (clarified, not changed).** Dead `OCR_BASE_URL` + `CONFIRMED=true` → `/ready` 200. Root cause: readiness never probed the model. Accepted behavior with monitoring guidance (watch extract errors, not `/ready`); changing it is operator-visible, deferred with docs.
3. **Transient gateway failures (observed, mitigated).** ~20% transient 401s + nondeterministic empty-but-valid JSON. Single retry with backoff absorbs them; persistent breakage still fails fast/loud. No retry storms.

## What works (all live, real inference)

- Direct OCR: clear print CER 0.000, rotated 15° 0.000, multi-column 0.000, mixed-lang/unicode 0.000, oversized 0.000; low-res/table/small-text/no-text fail closed (never fabricated).
- PDF workflows: native 2-page (0 OCR calls, provenance per page), scanned 2-page via raster → OCR (CER 0.000, 36.5s chain), mixed (`native/ocr` split, no dups, CER 0.040), corrupt/encrypted/blank fail closed; page/byte caps enforced pre-OCR.
- OCR-to-RAG: chunk → live embd 768d → live Qdrant → retrieval → citations with ground truth.
- Failure matrix: bad creds/dead port/timeout/malformed/missing pages/partial batch/restart-recovery all fail-closed; concurrency clean; no temp residue; error truncation ≤500 chars, no leaks.

## Root causes by layer

- Model: vision endpoint proven capable (transcribed fixtures 8/8); quality nondeterminism is provider-side.
- Adapter: null-shape crash (fixed); single retry adequate; batch pages serial (observation).
- Infra: ocr process SIGTERM-like restart self-recovered mid-battery; no OOM.
- Integration: backend sends no page images for PDFs? No — rasterizer now renders image-only pages and sends images_b64; native pages skip OCR by design (verified 0 calls).

## Remaining limitations

True CJK fixtures (no CJK TTF in image); live bad-key test would need shared-infra reconfig (covered hermetically); batch pages serial; production endpoint is the test-configured OpenWebUI vision deployment until an operator substitutes a dedicated VLM (config fully documented, no code change needed).
