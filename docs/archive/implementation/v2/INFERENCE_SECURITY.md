# Inference Security (self-hosted embd/ocr)

Independent review verdict: **PASS with HIGH findings — all HIGH fixed
except documented residual H1** (see below). Fixes verified in rebuilt images.

## Fixed (this campaign)

- H2: embd per-item 15k-char cap + 4MiB total pre-inference guard (422).
- H3: exact `==` pins in both `requirements.txt` (from live `pip freeze`);
  rebuilds are reproducible; README matches installed truth.
- H4: OCR max 50 images/doc + 320M-char pre-decode byte guard (422/413).
- M2: `OcrClient` mirrors `EmbdClient` error taxonomy (401/404/≥400 mapping,
  wire-shape check, truncated server-side logs).
- M3: outer deadlines on ingest extract/index (600s) + retrieve probe
  (120s); per-chunk sequential embeds retained (no batching refactor).
- M4: `.env` synced with new knobs (gitignored; secrets untouched).

## Residual / accepted

- H1 (resource overcommit): caps now embd 8g (measured peak 5.1) + ocr 2g
  (measured 0.63) + qdrant 4g + backend 4g on a 13GB box. Limits are
  ceilings, not reservations; under concurrent full-load ingest the kernel
  OOM-killer picks non-deterministically. Operator actions: run ingest-heavy
  loads with desktop apps closed, or move to a ≥16GB host / 2-host split.
  embd healthcheck may flap `unhealthy` under CPU saturation (single-worker
  uvicorn busy inferring) — cosmetic; authenticated `/ready` stays truthful.
- M1 (`trust_remote_code`): required by Qwen3-VL; risk held by pinned
  revision `9f2f7e7` + Hub transport; consider vendoring `modeling_qwen3_vl`
  on next upgrade. M5 (no doc chunk-count backstop): documented; existing
  `KB_MAX_DOC_BYTES`/`MAX_UPLOAD_BYTES` bound it. L1 (`/v1/max-batch` open):
  non-sensitive, kept. L2 (OCR idempotency in-process LRU): correct bounds,
  stateless extraction. L3 (Qdrant `healthcheck: NONE`): pre-existing, backend
  fails closed.

## Standing controls (verified, unchanged)

Private networking (no host ports on embd/ocr/qdrant); backend-only Bearer
auth with constant-time compare; no browser/frontend exposure (frontend has
no internal URLs/tokens); no credential logging; error truncation (≤500
chars); singleton model locks (no duplicate loads); no user-controlled URLs
or file paths; zero temp-file residue; per-model Qdrant isolation with
server-built tenant+model filters; no public model-management endpoints;
timeouts on every transport; OOM fail-closed (503, never fake vectors).
