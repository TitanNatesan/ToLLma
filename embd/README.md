# embd — independent internal embedding service (model-agnostic)

Self-hosted embedding runtime on CPU (sentence-transformers, no external
calls). Default model **`BAAI/bge-small-en-v1.5`** (MIT, 384d, ~127MB);
switch models with config or the admin API — never silently.

## Run

```bash
uvicorn embd.api.app:app --port 8002   # PYTHONPATH=src
```

First run downloads the configured weights into `EMBD_MODEL_CACHE`
(`/models` in compose, a persistent named volume — restarts reuse it, never
re-downloads) and marks them with a per-model `.ready` marker. Pre-pull:

```bash
PYTHONPATH=src python3 scripts/download_model.py [--model-id ...] [--revision ...]
```

## API (Bearer `INTERNAL_EMBED_TOKEN`, except /health + /ready)

- `POST /v1/embeddings` — `{model?, input[1..128], kind?}` →
  `{model, revision, dimensions, embeddings, usage, request_id, took_ms}`
- `POST /v1/embed` — legacy `{model_key, inputs, kind}` contract, same engine
  (kept; `Deprecation: true`, canonical is `/v1/embeddings`)
- `POST /v1/embed-image` — `{model_key, images_b64[1..32], instruction?}` →
  joint text/image space (422 unless the active model is multimodal)
- `GET /v1/models` — verified catalog with `downloaded`/`active` flags
- `GET /v1/status` — active model, runtime, lifecycle, dims (live-detected),
  metrics, cache
- `POST /v1/admin/download {model_id, revision?}` — pre-pull a catalog model
- `GET /v1/admin/downloads` — per-model download state
- `POST /v1/admin/switch {model_id, revision?}` — commit-or-keep switch
  (download → load → test-inference → commit; failure preserves active).
  The response carries a non-blocking `memory_warning` (string or null):
  when host total RAM is below the model's `min_mem_gb` estimate (bge 1,
  minilm 1, gemma 4, qwen 10 GB), the switch still applies — the warning
  tells the operator to expect slow loads or OOM on small boxes.
- `POST /v1/admin/benchmark {texts[]}` — `{per_input_ms, batch_ms, dims, device}`
- `GET /health` — open liveness; `GET /ready` — open verdict (loaded flag +
  last-validate timestamp, NO inference inside the probe)

## Configure (`EMBD_*`, validated at startup — never silent fallback)

- `EMBD_MODEL_ID` (default `BAAI/bge-small-en-v1.5`), `EMBD_MODEL_REVISION`
  (default its pinned sha), `EMBD_MODEL_CACHE` (`/models`)
- `EMBD_DEVICE` (`auto`→cpu; cpu-only build), `EMBD_PRECISION`
  (`float32` default, `bf16` optional)
- `EMBD_MAX_BATCH_SIZE` (32), `EMBD_MAX_CONCURRENCY` (2),
  `EMBD_MAX_SEQUENCE_LENGTH` (empty = per-model default),
  `EMBD_NORMALIZE` (true — service always L2-normalizes),
  `EMBD_QUERY_PREFIX` / `EMBD_DOC_PREFIX` (operator retrieval prefixes)
- `EMBD_MIN_FREE_GB` (5): download/switch-fetch preflight floor —
  refuses with an actionable 422 when cache-dir free space is below it;
- `EMBD_AUTO_DOWNLOAD` / `EMBD_AUTO_LOAD` (true),
  `EMBD_ALLOWED_MODELS` (default the 4 verified catalog IDs — admin switches
  outside the list are rejected 422)
- `HF_TOKEN` (required at download for gated models, e.g. EmbeddingGemma)
- `INTERNAL_EMBED_TOKEN`: shared secret with the backend

Catalog: `BAAI/bge-small-en-v1.5` (default), `google/embeddinggemma-300m`
(gated), `Qwen/Qwen3-VL-Embedding-2B` (multimodal; existing local adapter
wrapped, not rewritten), `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`.

Layout: `src/embd/{api,engine,core}` — no imports from backend.
`core/exceptions.py` is a copy of the backend error envelope kept in sync
by hand; the wire contract (error shape, status codes) is the source of truth.
