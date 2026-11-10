# ocr — independent internal document extraction service

Structured OCR / visual document understanding behind a stable HTTP
interface. Keeps OCR configuration independent from embedding configuration.

Default path is **fully local**: PaddleOCR PP-OCRv5 mobile det+rec on CPU —
no external calls. Third-party adapters (Qwen-VL-OCR) stay available via
explicit operator config.

## Run

```bash
uvicorn ocr.api.app:app --port 8003   # PYTHONPATH=src
```

Or via compose (`tollms-ocr`, internal-only, no host port).

## API

- `POST /v1/extract` — Bearer `INTERNAL_OCR_TOKEN`
- `GET /v1/models` — Bearer required
- `GET /health` — open liveness
- `GET /ready` — open minimal verdict; Bearer for full detail

## Configure

- `OCR_ADAPTER_KIND=local` (default) or `qwen-vl-ocr` (legacy third-party)
- `OCR_MODEL=pp-ocrv5-mobile` (pinned bundle id, see below)
- `OCR_MODEL_CACHE=/models` (persistent cache volume; first run downloads)
- `OCR_CPU_THREADS=4`, `OCR_ENABLE_MKLDNN=false` (plain Paddle CPU; oneDNN
  lacks PP-OCRv5 kernels on some CPUs and fails closed at inference)
- `OCR_MAX_PAGES=50`, `OCR_API_KEY=` (legacy adapter only)
- `OCR_CAPABILITY_CONFIRMED=true` — operator gate (fail-closed): `/ready`
  stays 503 until warmup extraction succeeds AND this is true
- `INTERNAL_OCR_TOKEN`: shared secret with the backend

Layout: `src/ocr/{api,engine,core}` — no imports from backend.
`core/exceptions.py` is a copy of the backend error envelope kept in sync
by hand; the wire contract (error shape, status codes) is the source of truth.

## Pinned local release (measured 2026-11-10)

- Packages: `paddleocr==3.7.0`, `paddlepaddle==3.3.1`, `paddlex==3.7.2`,
  `pillow>=11,<14`, `numpy>=1.26,<3` — license **Apache-2.0** (all).
- Bundle `pp-ocrv5-mobile`:
  - det `PP-OCRv5_server_det` → `PP-OCRv5_mobile_det` (4.8 MB)
  - rec `PP-OCRv5_server_rec` → `PP-OCRv5_mobile_rec` (17 MB)
  - total download ≈ 22 MB into `OCR_MODEL_CACHE/official_models/`;
    restarts reuse the cache (no re-download). Pre-pull explicitly:
    `PYTHONPATH=src OCR_MODEL_CACHE=/models python scripts/prepull_models.py`
- Why mobile over server (measured, same fixtures, 16-core CPU box):
  server det+rec (166 MB) ≈ 35 s/page vs mobile det+rec (22 MB) ≈ 5–7 s/page
  at identical CER 0.09 on clean print. Server line kept as the documented
  fallback when per-page accuracy beats latency (set det/rec names —
  operator action, not code).
- Validation caps (fail closed, before any inference): 10 MiB/page,
  6000 px per side, mime allowlist
  `png/jpeg/webp/bmp/tiff`; empty/corrupt/unsupported/oversized images raise
  `VALIDATION_ERROR` with explicit messages. Blank pages (no text detected)
  fail closed per item. Confidence scores are reported **only** from
  PaddleOCR `rec_scores` (per line, normalized pixel bboxes → 0–1); absent
  scores are omitted, never invented.
- Zero-disk invariant: images decode via PIL → numpy arrays straight into
  `predict`; no temp files (asserted in `tests/test_local_ocr.py` with a
  private `TMPDIR`).

## Accuracy battery (synthetic PIL fixtures, live, mobile line)

| Fixture | CER | WER / note |
|---|---|---|
| clear print (2 lines) | 0.0000 | WER 0.0000 |
| rotated 15° | 0.0000 | — |
| table (Item/Qty/Price) | — | all 5 cell needles found (`Apples/12/Bread/Milk/0.99`) |
| multi-column | — | all 4 column needles found, order preserved |
| unicode/mixed-lang (fr/de + CJK) | — | accents + `中文测试` recognized; minor: `Ü`→`U`, `ï`→`i` dropped |

## Perf (16-core dev box, loaded; in-container warm where noted)

| Metric | Value |
|---|---|
| cold start (import + model load + warmup, warm cache) | 21 s wall (`warmup_s=17.7`) |
| per-page warm inference (dev box) | 6.6–11.1 s (clear 7.6 / rotated 6.6 / table 7.2 / columns 11.1 / unicode 6.9) |
| in-container: 2-page extract | 9.8 s, order preserved |
| in-container: 4-doc batch (table+unicode+blank+corrupt) | 15.5 s |
| 4-way concurrent batch | 11.4 s dev box / 4.9 s in-container |
| RSS peak (pre-pull + warmup, `/usr/bin/time -v`) | 630 MB; in-container steady 526 MiB |
| model download (one-time, cached) | det 4,945,966 B + rec 17,196,301 B ≈ 22.1 MB |

## Readiness for OCR_SELF_HOSTED

READY (default path): local PP-OCRv5 mobile det+rec, verified live —
full battery green, contracts intact, fail-closed gates proven
(unconfirmed `/ready` → 503; blank/corrupt inputs → explicit per-item
failure). See delivery report for the two defects found+fixed (oneDNN
kernel, libGL) and operator actions (`OCR_CAPABILITY_CONFIRMED=true`,
4g mem cap).
