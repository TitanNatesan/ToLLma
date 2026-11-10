# OCR Model Setup (PaddleOCR PP-OCRv5 mobile)

- Packages (pinned `==` in `ocr/requirements.txt`):
  `paddleocr==3.7.0`, `paddlepaddle==3.3.1`, `paddlex==3.7.2`,
  `pillow>=11,<14`, `numpy>=1.26,<3`. License: Apache-2.0.
- Bundle id (`OCR_MODEL` default): `pp-ocrv5-mobile` →
  det `PP-OCRv5_mobile_det` (4,945,966 B) + rec `PP-OCRv5_mobile_rec`
  (17,196,301 B), ~22.1MB into `OCR_MODEL_CACHE/official_models/`.
- Measured choice: server line (166MB, ~35s/page) vs mobile (~22MB,
  ~5–7s/page) scored identical CER on fixtures → mobile pinned; server
  documented fallback (change bundle id + restart).

## Procedure

1. `docker compose up -d ocr` (creates `ocr-model-cache` volume).
2. Pre-pull: `docker compose run --rm ocr python scripts/prepull_models.py`.
3. Set `OCR_CAPABILITY_CONFIRMED=true` in `.env` ONLY after verifying step 4
   (capability must never be auto-enabled).
4. Verify: authed `GET /ready` →
   `{"ready":true,"model":"pp-ocrv5-mobile"}`; stock env yields 503
   `UNVERIFIED` by design.
5. Restart-safe: "Model files already exist. Using cached files." Restart
   persistence + inference repeat verified live.

## Notes

- `enable_mkldnn=false` default (oneDNN lacks PP-OCRv5 CPU kernels);
  `OCR_ENABLE_MKLDNN=true` hatch if kernels appear.
- Confidence: only Paddle-reported line scores are surfaced; no invented
  scores, no invented boxes.
- Third-party replacement: `QwenVLOCRExtractor` retained for explicit
  external vision endpoints (set `OCR_BASE_URL/MODEL/API_KEY`, keep the
  CONFIRMED gate semantics for that endpoint).
