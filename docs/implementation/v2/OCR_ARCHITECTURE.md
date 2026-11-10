# OCR Architecture (self-hosted)

`ocr` is a private FastAPI extraction service. It runs **PaddleOCR PP-OCRv5
mobile** (det `PP-OCRv5_mobile_det` 5MB + rec `PP-OCRv5_mobile_rec` 17MB;
`paddleocr==3.7.0`, `paddlepaddle==3.3.1`, `paddlex==3.7.2`, Apache-2.0)
locally on CPU. No OpenWebUI, no external inference on the default path.

Why PaddleOCR: the required name `Qwen-VL-OCR` is a DashScope API-only model
ID — Qwen publishes zero OCR repos on the HuggingFace Hub (verified), so no
weights exist to self-host. Operator decision 2026-11-10: PaddleOCR.
Closest official Qwen alternative (`Qwen3-VL-2B-Instruct` + OCR prompt)
documented in MODEL_CAPABILITY_MATRIX.md.

## Runtime

- Detection + recognition pipeline, CPU (`enable_mkldnn=false` default —
  oneDNN lacks PP-OCRv5 CPU kernels; `OCR_ENABLE_MKLDNN` hatch kept).
- Singleton load under lock + serialised inference; lifespan warmup runs a
  real extraction. `/ready` true ONLY after warmup AND
  `OCR_CAPABILITY_CONFIRMED=true` (operator gate, fail-closed default).
- Load/infer failure → 503; blank image → per-item `failed` (never
  fabricated); corrupt/oversized → explicit `VALIDATION_ERROR` pre-inference.
- In-memory only: base64 → bytes → numpy; zero temp files (asserted).

## Model cache

- Named volume `ocr-model-cache` → `/models` (`OCR_MODEL_CACHE`).
- First run downloads ~22MB; restarts reuse ("Model files already exist").
  `ocr/scripts/prepull_models.py` for explicit pre-pull.

## API (Bearer `INTERNAL_OCR_TOKEN`; `/health` open, `/ready` open-verdict)

- `POST /v1/extract {documents[1..10]}` per doc
  `{doc_id, images_b64[1..50], mime_type, native_text?, content_hash,
  force_ocr}` → per-doc ok/failed/skipped + idempotency key support.
- Guards pre-decode: 50 images/doc, 320M-char batch-bytes cap (422/413);
  per-image 10MiB / 6000px / MIME allowlist.
- `GET /v1/models {model: pp-ocrv5-mobile, adapter: paddleocr-local,
  supports_ocr_extraction, verified}`.

## Resource profile (measured)

Cold start 21s (warmup 17.7s); RSS peak 630MB, steady ~526MiB; warm
6.6–11s/page; 4-doc batch 15.5s; 4×concurrency clean. Compose: `mem_limit 2g`,
`cpus 2.0`, no host port.
