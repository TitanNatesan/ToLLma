# Local Deployment Guide (self-hosted inference)

## Hardware

- Minimum (measured): ~8GB free RAM for embd bf16 (peak 5.1GB + headroom) +
  ~1GB for ocr + DB/Qdrant/Valkey/backend. A 16GB host is comfortable; the
  13GB dev box serves but is heavily loaded (close desktop apps for ingest
  bursts). CPU-only is supported with slow image embeddings (~11 min
  full-res; text ~4–13s; OCR ~7–11s/page).
- GPU path (not verified here): sentence-transformers + CUDA for embd, or
  `vLLM --runner pooling` for serving; PaddleOCR has GPU wheels. No compose
  GPU config ships — add `deploy.resources.reservations.devices` + CUDA
  images when moving.

## First-time setup

```bash
cp .env.example .env   # then set secrets + CONFIRMED flags
docker compose up -d postgres valkey qdrant
docker compose run --rm embd python scripts/download_model.py   # ~4.3GB
docker compose run --rm ocr python scripts/prepull_models.py    # ~22MB
docker compose up -d embd ocr backend frontend
# verify:
curl -s http://localhost:8000/health/ready   # backend (host-mapped)
# in backend net: embd /ready -> qwen3-vl-embedding-2b, ocr /ready -> 503
# set OCR_CAPABILITY_CONFIRMED=true, restart ocr, /ready -> 200
```

## Configuration (`.env.example` canonical; `.env` gitignored)

`EMBEDDING_PROVIDER=internal`, `EMBEDDING_BASE_URL=http://embd:8002`,
`EMBEDDING_MODEL=qwen3-vl-embedding-2b`, `EMBD_ADAPTER_KIND=local`,
`EMBD_MODEL_CACHE=/models`, `EMBD_MODEL_REVISION=9f2f7e7...`;
`OCR_PROVIDER=internal`, `OCR_BASE_URL=http://ocr:8003`,
`OCR_MODEL=pp-ocrv5-mobile`, `OCR_ADAPTER_KIND=local`,
`OCR_MODEL_CACHE=/models`, `OCR_CAPABILITY_CONFIRMED=true` (after verify).
Secrets: `INTERNAL_EMBED_TOKEN`, `INTERNAL_OCR_TOKEN` (32+ chars, distinct).

## Operations

- Restart: `docker compose restart embd ocr` — caches persist (marker +
  "already exist" logs = no re-download). Health: `/ready` truthful;
  ignore transient `unhealthy` under full CPU saturation.
- Backup: volumes `embd_model_cache`, `ocr-model-cache`, `qdrant_data`,
  `postgres_data` (models re-downloadable; PG/Qdrant are the real state).
- Upgrade model: bump revision/bundle id → delete marker → restart →
  verify `/ready` + suites → cut over collection (embedding change only).
- Third-party: point `*_ADAPTER_URL/KEY` + seed row; registry verifies live.
- Troubleshooting: `/ready` 503 → logs show warmup error (OOM?
  missing cache? unconfirmed OCR?); 422s are guard rejections (limits in
  EMBD_ARCHITECTURE/OCR_ARCHITECTURE); ingest stuck → 600s step caps fire.
