# Embedding Model Setup (Qwen3-VL-Embedding-2B)

- Official repo: `Qwen/Qwen3-VL-Embedding-2B` —
  https://huggingface.co/Qwen/Qwen3-VL-Embedding-2B
- Pinned revision: `9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda`
  (verified `sha` match via Hub API 2026-11-10).
- License: Apache-2.0. Arch: `Qwen3VLForConditionalGeneration` (~2.1B).
- Artifacts: single `model.safetensors` 4,255,140,312 bytes + tokenizer,
  processor, `1_Pooling/`, `modules.json`, chat template (~4.27GB total).

## Procedure

1. `docker compose up -d embd` (creates `embd_model_cache` volume).
2. Pre-pull (recommended, avoids first-request latency):
   `docker compose run --rm embd python scripts/download_model.py`
3. Start: `docker compose up -d embd`; confirm
   `GET /ready` → `{"ready":true,"model_keys":["qwen3-vl-embedding-2b"]}`
   (Bearer `INTERNAL_EMBED_TOKEN` for detail; open verdict without).
4. Restart-safe: marker `.embd-qwen3-vl-2b.ready` skips re-download;
   offline reload verified (`HF_HUB_OFFLINE=1` serves from volume).

## Model facts

- Native dims **2048** (MRL supports 64–2048; served native). NOT 768 —
  new Qdrant collection `kb_chunks__qwen3-vl-embedding-2b` (cosine); the old
  768 collection is untouched; `check_space` refuses cross-space writes.
- L2-normalized, dot-product (= cosine) scoring; instruction-aware
  (default "Represent the user's input."); 32K context (reference truncates
  8K — chunk below it); joint text+image space.
- Text-only path needs no projector; image path uses the model's own
  processor (no separate `mmproj` — that is a GGUF/llama.cpp concept).

## Upgrade / replacement

- New revision: update `EMBD_MODEL_REVISION` (compose + `.env.example`),
  delete the marker, restart, verify `/ready` + warmup, re-run embd suite.
- Third-party replacement: set `EMBD_ADAPTER_KIND=openai-compatible|custom`
  + `EMBD_ADAPTER_URL/KEY` + seed row; registry dims verified live only.
- NEVER mix revisions/dims in one collection — create a new collection
  (migration dual-write/cutover flow in `api/kb/service.py`).
