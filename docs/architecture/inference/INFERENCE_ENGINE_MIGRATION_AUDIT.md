# Inference Engine Migration Audit

- **Date:** 2026-12-08
- **Mission:** ToLLma inference-engine migration
- **Lane:** audit-document (`general`)
- **Scope:** `embd`, `ocr`, backend callers/contracts, Qdrant coupling, deployment constraints
- **Method:** file reads only. **No shell commands were executed in this lane** (shell bounds: no shell commands), so anything that requires running the machine (image sizes, current RAM/disk, CPU ISA, Docker runtime) is marked **UNKNOWN** unless a file records it. Every claim below carries a `path:line` source. Code wins over mission notes on conflict; conflicts are listed in §10.

## Section checklist

- [x] Embedding identity (EMBD)
- [x] OCR identity
- [x] API contracts (EMBD, OCR, backend clients)
- [x] Callers and composition
- [x] Qdrant compatibility
- [x] Constraints (hardware, resources, runtime)
- [x] Risks
- [x] Acceptance-criteria checklist placeholder (§11)
- [x] Conflict / unverifiable register (§10)

## 1. Executive summary

- **EMBD** is an independent internal FastAPI sidecar on port 8002, Bearer-gated by `INTERNAL_EMBED_TOKEN`, running sentence-transformers on CPU with a verified 4-model catalog; the default is `BAAI/bge-small-en-v1.5` (`embd/src/embd/engine/catalog.py:33-41`, `embd/src/embd/engine/catalog.py:83-84`, `embd/Dockerfile:22-25`).
- **OCR** is an independent internal FastAPI sidecar on port 8003, Bearer-gated by `INTERNAL_OCR_TOKEN`, running PaddleOCR PP-OCRv5 mobile det+rec on CPU; PDF rasterization happens in the backend, not in the OCR service (`ocr/Dockerfile:22-27`, `backend/src/tollms/services/kb/raster.py:1-19`).
- Both services are **internal-only** (no host ports in compose) and are declared as compose services `embd` and `ocr` reached at `http://embd:8002` / `http://ocr:8003` (`docker-compose.yml:204-243`, `docker-compose.yml:245-271`, `backend/src/tollms/core/config.py:213-221`).
- The backend talks to them only through HTTP clients: `EmbdClient` (`backend/src/tollms/services/embeddings/client.py`) and `OcrClient` (`backend/src/tollms/services/ocr/client.py`).
- Qdrant is coupled to the embedding space by collection name `<kind>__<model_key>`, registry dimensions, registry metric, and a fixed payload key set; vectors are assumed L2-normalized (`backend/src/tollms/services/embedding_mappings/mapping.py:36-42`, `backend/src/tollms/services/kb/qdrant_store.py:31-33`, `embd/src/embd/engine/runtime.py:124-125`).
- The host is CPU-only with no GPU recorded; both sidecars are capped at 2 GB / 2 CPU, and OCR serializes all inference through one Paddle instance (`docs/implementation/v2/EMBD_PROBLEM_REGISTER.md:33`, `docker-compose.yml:219-220`, `docker-compose.yml:256-257`, `ocr/src/ocr/engine/adapters.py:510-511`).

## 2. Verified environment and hardware

| Item | Evidence | Verdict |
|---|---|---|
| CPU model | `docs/implementation/v2/EMBD_PROBLEM_REGISTER.md:33` ("16× AMD Ryzen 7 5700U"), `docs/implementation/v2/EMBD_PERFORMANCE_REPORT.md:3` ("16× Ryzen 7 5700U CPU-only") | **Ryzen 7 5700U recorded.** Mission additionally states 8C/16T Zen2 AVX2 with no AVX-512; core topology and ISA are **not recorded in any file read** → mission-provided, not file-verified. |
| GPU | `docs/implementation/v2/EMBD_PROBLEM_REGISTER.md:33` ("NO GPU") | **No GPU recorded.** Mission states no NVIDIA GPU and no Docker GPU passthrough (runc only). A grep of `docker-compose.yml` for `gpu`/`nvidia` returned no device reservations (the only `runtime:` substring matches are `provider-runtime` URLs), which is consistent with CPU-only, but the Docker runtime itself is not provable from files → passthrough claim **UNKNOWN**. |
| RAM | `docs/implementation/v2/EMBD_PROBLEM_REGISTER.md:33` ("13.8GB RAM (~5.5GB free at audit)"), `docs/implementation/v2/EMBD_PERFORMANCE_REPORT.md:3` ("13.8GB RAM") | **CONFLICT.** Mission states 21 GiB total, ~4.3 GiB available, swap in use. Docs record an older 13.8 GB measurement. Current value **UNKNOWN** (no shell in this lane). |
| Disk | No file records free disk | **UNKNOWN.** Mission states 152 G free; not verifiable without shell. |
| Container runtime | `docker-compose.yml` (no GPU runtime keys) | **UNKNOWN** for "runc only"; no file proves the runtime. |

> No shell commands were run in this lane; the table above deliberately does not restate unverifiable numbers as facts.

## 3. Embedding identity (EMBD)

### 3.1 Service shape

- FastAPI app titled `embd`, mountable or standalone; standalone command `uvicorn embd.api.app:app --port 8002` (`embd/src/embd/api/app.py:1-11`, `embd/src/embd/api/app.py:25-61`).
- Container exposes 8002 and runs `uvicorn embd.api.app:app --host 0.0.0.0 --port 8002` (`embd/Dockerfile:22-25`).
- Internal-only: no host port in compose; backend reaches it at `http://embd:8002` (`docker-compose.yml:204-212`).
- Auth: `INTERNAL_EMBED_TOKEN` Bearer; `/health` and `/ready` stay open, every `/v1` data/admin route requires the token (`embd/src/embd/api/router.py:53-66`, `embd/src/embd/api/router.py:141-221`, `embd/src/embd/api/app.py:8-10`).
- Single active model lifecycle owned by `ModelManager` (`embd/src/embd/engine/manager.py:1-13`, `embd/src/embd/engine/manager.py:97-111`).

### 3.2 Default model and verified catalog

Default: `BAAI/bge-small-en-v1.5`, revision `5c38ec7c405ec4b44b94cc5a9bb96e735b38267a` (`embd/src/embd/engine/catalog.py:33-41`, `embd/src/embd/engine/catalog.py:83-84`, `embd/src/embd/engine/config.py:56-57`).

| Model | Revision | Dims hint | Context | Metric | Modalities | Notes | min_mem_gb |
|---|---|---|---|---|---|---|---|
| `BAAI/bge-small-en-v1.5` | `5c38ec7c405ec4b44b94cc5a9bb96e735b38267a` | 384 | 512 | cosine | text | BERT CLS+Normalize; no required prefix; ~127 MB safetensors (`catalog.py:33-41`) | 1.0 |
| `google/embeddinggemma-300m` | `57c266a740f537b4dc0581e1b0cda161fdafa75` | 768 | 2048 | cosine | text | gated; query/doc prompts; float32/bf16; ~1.27 GB (`catalog.py:43-54`) | 4.0 |
| `Qwen/Qwen3-VL-Embedding-2B` | `9f2f7e710d6d81056aa5c0a4f04764fec6bb7bda` | 2048 | 32768 | cosine | text, multimodal | 2048d native multimodal; wrapped local adapter; `/v1/embed-image` (`catalog.py:56-67`) | 10.0 |
| `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` | `e8f8c211226b894fcb81acc59f3b34ba3efd5f42` | 384 | 128 | cosine | text | mean-pooling, service normalizes; ~449 MB (`catalog.py:69-77`) | 1.0 |

- Catalog entries carry **static metadata only**; output dimensions are never pinned there (`embd/src/embd/engine/catalog.py:1-7`, `embd/src/embd/engine/catalog.py:25-28`).
- `metric` is cosine everywhere in the catalog (`embd/src/embd/engine/catalog.py:19`).
- Text runtime selection: bge/gemma/minilm use `STTextRuntime`; Qwen uses `QwenRuntime` wrapping the local Qwen adapter (`embd/src/embd/engine/catalog.py:86-88`, `embd/src/embd/engine/manager.py:235-252`).

### 3.3 Runtime stack

- `sentence-transformers==6.2.0`, `transformers==5.22.2`, `huggingface-hub==2.4.0`, `fastapi==0.162.2`, `uvicorn[standard]==0.54.0`, `pydantic==2.14.3`, `httpx==0.28.1`, `numpy==2.5.4`, `pillow==12.3.0` (`embd/requirements.txt:1-10`).
- Torch/torchvision come from the PyTorch **CPU wheel index** (`https://download.pytorch.org/whl/cpu`), not default PyPI (`embd/Dockerfile:10-17`).
- `STTextRuntime` loads plain ST checkpoints with `trust_remote_code=False` (`embd/src/embd/engine/runtime.py:59-64`); the Qwen adapter uses `trust_remote_code=True` (`embd/src/embd/engine/adapters.py:322-325`).
- Weights are downloaded as an HF snapshot with allow/ignore patterns that keep torch artifacts and exclude ONNX/OpenVINO/TF/Flax/Rust (`embd/src/embd/engine/downloader.py:34-47`). Accepted weight files are `model.safetensors`, `pytorch_model.bin`, or `model.safetensors.index.json` (`embd/src/embd/engine/downloader.py:34-35`).

### 3.4 Normalization and scoring

- Text runtime always L2-normalizes service-side (`embd/src/embd/engine/runtime.py:124-125`); config default `normalize=True` (`embd/src/embd/engine/config.py:64`).
- Qwen adapter passes `normalize_embeddings=True` to the model encode (`embd/src/embd/engine/adapters.py:338-342`, `embd/src/embd/engine/adapters.py:398-403`).
- Catalog metric is cosine; Qdrant distance is chosen from the registry metric (`embd/src/embd/engine/catalog.py:19`, `backend/src/tollms/services/kb/qdrant_store.py:31`).

### 3.5 Readiness and health

- Lifecycle states: `UNCONFIGURED, CONFIGURED, DOWNLOADING, LOADING, READY, SWITCHING, UNLOADING, FAILED, DEGRADED` (`embd/src/embd/engine/manager.py:46-47`).
- `READY` is set **only after a live test inference** returns finite vectors with dims > 0; never on weight presence (`embd/src/embd/engine/manager.py:3-7`, `embd/src/embd/engine/manager.py:254-294`).
- `/ready` is a **verdict-only** probe: loaded flag + lifecycle + last-validate timestamp, **no inference inside the probe**; unauthenticated callers get the verdict, authenticated callers also get model/dims/detail; returns 503 when not ready (`embd/src/embd/api/router.py:108-128`).
- `/health` is open liveness; model keys are only returned when authenticated (`embd/src/embd/api/router.py:87-97`).
- Boot never crashes on load failure: the lifespan logs and leaves `/ready` at 503 (`embd/src/embd/api/app.py:37-53`).

### 3.6 Cache and batching

- Model cache is `/models` in compose, backed by the `embd_model_cache` volume (`embd/src/embd/engine/config.py:58`, `embd/src/embd/engine/config.py:132`, `docker-compose.yml:224`, `docker-compose.yml:235`).
- Cache layout reuses the HF hub cache under `<cache>/hub`; per-model `.ready` markers prevent partial caches being presented as ready (`embd/src/embd/engine/downloader.py:1-7`, `embd/src/embd/engine/downloader.py:63-70`, `embd/src/embd/engine/downloader.py:153-199`).
- Contract cap: `MAX_BATCH = 128` (`embd/src/embd/engine/types.py:29`); per-item char cap 15000 (`embd/src/embd/api/schemas.py:7-11`).
- Internal chunking uses `max_batch_size` (default 32) as the step (`embd/src/embd/engine/config.py:61`, `embd/src/embd/engine/manager.py:346-351`).
- Concurrency: `max_concurrency` default 2, enforced by a semaphore in `STTextRuntime` (`embd/src/embd/engine/config.py:62`, `embd/src/embd/engine/runtime.py:44`, `embd/src/embd/engine/runtime.py:110`). The Qwen adapter path does not add a semaphore (`embd/src/embd/engine/adapters.py:360-374`) — see risk R6.
- Pre-inference request byte guard: 4 MiB (`embd/src/embd/api/router.py:36-39`, `embd/src/embd/api/router.py:78-82`).

## 4. OCR identity

### 4.1 Service shape

- FastAPI app titled `ocr`, mountable or standalone; standalone command `uvicorn ocr.api.app:app --port 8003` (`ocr/src/ocr/api/app.py:1-12`, `ocr/src/ocr/api/app.py:35-45`).
- Container exposes 8003 and runs `uvicorn ocr.api.app:app --host 0.0.0.0 --port 8003` (`ocr/Dockerfile:22-27`).
- Internal-only: no host port in compose; backend reaches it at `http://ocr:8003` (`docker-compose.yml:245-253`).
- Auth: `INTERNAL_OCR_TOKEN` Bearer; `/health` and `/ready` are open verdicts, `/v1/extract` and `/v1/models` require the token (`ocr/src/ocr/api/router.py:23-46`, `ocr/src/ocr/api/router.py:49-87`, `ocr/src/ocr/api/router.py:100-129`).

### 4.2 Model stack and pinned bundle

- `paddleocr==3.7.0`, `paddlepaddle==3.3.1`, `paddlex==3.7.2`, `pillow==13.0.0`, `numpy==2.3.5` (`ocr/requirements.txt:1-9`).
- Pinned bundle `pp-ocrv5-mobile` maps to `PP-OCRv5_mobile_det` + `PP-OCRv5_mobile_rec` (`ocr/src/ocr/engine/adapters.py:300-303`).
- Unknown bundle ids fail closed; the service never silently substitutes OCR models (`ocr/src/ocr/engine/adapters.py:412-417`, `ocr/src/ocr/engine/adapters.py:498-501`).
- PaddleOCR init disables doc orientation, unwarping and textline orientation (`ocr/src/ocr/engine/adapters.py:420-427`).
- `OCR_ENABLE_MKLDNN` defaults to false and `OCR_CPU_THREADS` defaults to 4 (`ocr/src/ocr/engine/adapters.py:436-439`).
- Models are cached in `OCR_MODEL_CACHE` (`/models` in compose) via `PADDLE_PDX_CACHE_HOME` (`ocr/src/ocr/engine/adapters.py:383-388`, `ocr/Dockerfile:3-6`, `docker-compose.yml:258-263`).
- Optional explicit pre-pull: `ocr/scripts/prepull_models.py:1-43`.

### 4.3 Local adapter behavior

- One `PaddleOCR` instance per extractor, loaded lazily under a lock (`ocr/src/ocr/engine/adapters.py:405-445`).
- All inference is serialized through `self._infer_lock` because there is one Paddle instance (`ocr/src/ocr/engine/adapters.py:510-511`).
- Blocks are emitted as `kind="line"` only; no layout/table structure is produced on the local path (`ocr/src/ocr/engine/adapters.py:470-494`; `OCRPage.tables` is never populated there).
- Confidence comes only from PaddleOCR `rec_scores`; absent scores are omitted, never invented (`ocr/src/ocr/engine/adapters.py:458-494`).
- Image validation is fail-closed before inference: 10 MiB/page, 6000 px per side, mime allowlist png/jpeg/jpg/webp/bmp/tiff (`ocr/src/ocr/engine/adapters.py:307-348`).
- Empty inference output is a 422 `VALIDATION_ERROR`, not a retryable 502 (`ocr/src/ocr/engine/adapters.py:519-527`).

### 4.4 Warmup and readiness

- Startup runs warmup in a worker thread (`asyncio.to_thread`) from the lifespan (`ocr/src/ocr/api/app.py:26-32`).
- Warmup loads models and proves extraction on a synthetic fixture; `_warmed_up` is true only on non-empty text (`ocr/src/ocr/engine/adapters.py:541-557`).
- `supports_ocr_extraction` is `True` only when the operator sets `OCR_CAPABILITY_CONFIRMED=true`; otherwise it is `None` (unconfirmed) and fails closed (`ocr/src/ocr/engine/defaults.py:23-37`, `ocr/src/ocr/engine/adapters.py:96-106`).
- `/ready` is 200 only when capability is confirmed **and** warmup succeeded; unauthenticated callers get `{ready}`, authenticated callers get model/detail (`ocr/src/ocr/api/router.py:100-129`).

### 4.5 Caps and result schema

- 50 pages per document (`ocr/src/ocr/api/schemas.py:6-10`, `ocr/src/ocr/engine/service.py:27`, `ocr/src/ocr/engine/service.py:166-170`).
- 10 documents per batch (`ocr/src/ocr/api/schemas.py:17-18`, `ocr/src/ocr/engine/service.py:28`, `ocr/src/ocr/api/service.py:68-70`).
- 10 MiB per page and 6000 px per side (`ocr/src/ocr/engine/adapters.py:308-309`).
- Pre-decode batch byte guard: 320,000,000 base64 chars (`ocr/src/ocr/api/service.py:73-84`).
- Result fields from `ExtractionResult.to_dict()`: `text`, `pages[{page_no,text,blocks[{kind,text,page_no,bbox,confidence,level}],tables,width,height,confidence}]`, `reading_order`, `headings`, `paragraphs`, `tables`, `confidence`, `metadata`, `method`, `model`, `adapter`, `page_count`, `truncated` (`ocr/src/ocr/engine/types.py:106-135`).
- Per-document envelope: `{doc_id,status,result,error,error_code}`; batch envelope `{results:[...]}` (`ocr/src/ocr/api/schemas.py:21-30`).

### 4.6 Measured performance (recorded, not re-measured here)

- Per-page warm inference 6.6–11.1 s on a 16-core dev box (`ocr/README.md:77-83`).
- RSS peak 630 MB (pre-pull + warmup); in-container steady 526 MiB (`ocr/README.md:86`).
- Cold start ~21 s wall with warm cache (`ocr/README.md:81`).

## 5. API contracts

### 5.1 EMBD HTTP surface

| Endpoint | Auth | Request | Response | Source |
|---|---|---|---|---|
| `POST /v1/embeddings` | Bearer | `{model?, input[1..128] (each ≤15000 chars), kind: query\|document}` | `{model, revision, dimensions, embeddings, usage, request_id, took_ms}` | `embd/src/embd/api/router.py:153-160`, `embd/src/embd/api/schemas.py:36-50` |
| `POST /v1/embed` (legacy) | Bearer | `{model_key, inputs[1..128], kind}` | `{model_key, dimensions, embeddings, tokens}` + `Deprecation: true` | `embd/src/embd/api/router.py:169-185`, `embd/src/embd/api/schemas.py:14-33` |
| `POST /v1/embed-image` | Bearer | `{model_key, images_b64[1..32], instruction? ≤2000}` | `{model_key, dimensions, embeddings, tokens}`; 422 unless active model is multimodal | `embd/src/embd/api/router.py:188-198`, `embd/src/embd/api/schemas.py:23-33`, `embd/src/embd/engine/manager.py:370-406` |
| `GET /v1/models` | Bearer | — | verified catalog rows with `downloaded`/`active` flags | `embd/src/embd/api/router.py:146-148`, `embd/src/embd/engine/manager.py:161-184` |
| `GET /v1/status` | Bearer | — | active model, runtime, lifecycle, dims, metrics, cache | `embd/src/embd/api/router.py:141-143`, `embd/src/embd/engine/manager.py:130-159` |
| `POST /v1/admin/download` | Bearer | `{model_id, revision?}` | download result | `embd/src/embd/api/router.py:203-205` |
| `GET /v1/admin/downloads` | Bearer | — | per-model download state | `embd/src/embd/api/router.py:208-210` |
| `POST /v1/admin/switch` | Bearer | `{model_id, revision?}` | commit-or-keep switch result + `memory_warning` | `embd/src/embd/api/router.py:213-215`, `embd/src/embd/engine/manager.py:449-520` |
| `POST /v1/admin/benchmark` | Bearer | `{texts[1..32]}` | `{per_input_ms, batch_ms, dims, device}` | `embd/src/embd/api/router.py:218-221`, `embd/src/embd/engine/manager.py:522-538` |
| `GET /health` | open | — | `{status: ok}` (+ model keys if authed) | `embd/src/embd/api/router.py:87-97` |
| `GET /ready` | open | — | `{ready, lifecycle, last_validate_ts}` (+ model/dims/detail if authed); 503 when not ready | `embd/src/embd/api/router.py:108-128` |

- Model identity is single-slot: only the active model id (or the `platform-default` alias) is accepted; anything else is 404 with a hint naming the serving model (`embd/src/embd/engine/manager.py:310-324`, `embd/src/embd/api/router.py:163-166`).
- Max image size per `/v1/embed-image` item: 10 MB post-decode (`embd/src/embd/engine/adapters.py:109-110`, `embd/src/embd/engine/adapters.py:217-241`).

### 5.2 OCR HTTP surface

| Endpoint | Auth | Request | Response | Source |
|---|---|---|---|---|
| `POST /v1/extract` | Bearer + optional `Idempotency-Key` | `{documents:[{doc_id, images_b64[≤50], mime_type, native_text, content_hash, force_ocr}]}` (1..10 docs) | `{results:[{doc_id,status,result,error,error_code}]}` | `ocr/src/ocr/api/router.py:49-77`, `ocr/src/ocr/api/schemas.py:6-30` |
| `GET /v1/models` | Bearer | — | `[{model, adapter, supports_ocr_extraction, verified}]` | `ocr/src/ocr/api/router.py:80-87` |
| `GET /health` | open | — | `{status: ok}` | `ocr/src/ocr/api/router.py:90-92` |
| `GET /ready` | open | — | `{ready}`; Bearer adds `{model, detail}`; 503 when not ready | `ocr/src/ocr/api/router.py:100-129` |

- Native-text shortcut: sufficient embedded text skips image decoding/OCR; a decode error only explains failure when the item actually failed (`ocr/src/ocr/api/router.py:59-77`, `ocr/src/ocr/engine/service.py:45-63`, `ocr/src/ocr/engine/service.py:152-160`).
- Idempotency replay is bounded LRU + 24 h TTL, keyed by `(idempotency_key, doc_id, content_hash)` (`ocr/src/ocr/engine/service.py:31-34`, `ocr/src/ocr/engine/service.py:103-150`).

### 5.3 Backend client contracts

`EmbdClient` (`backend/src/tollms/services/embeddings/client.py`):

- `embed_texts` → `POST /v1/embeddings` (`client.py:118-124`); legacy `embed` delegates to it (`client.py:126-129`).
- `embed_image` → `POST /v1/embed-image` (`client.py:131-164`).
- `get_status` → `GET /v1/status`; `models`/`list_models` → `GET /v1/models` (`client.py:166-176`).
- `admin_download`, `admin_downloads`, `admin_switch`, `admin_benchmark` → `/v1/admin/*` (`client.py:178-203`).
- `health` → `/health`, `ready` → `/ready` (`client.py:234-238`).
- Timeout default 300 s (`client.py:62-64`); wire shape validated as list-of-non-empty-vector + int dims, malformed → 503 (`client.py:40-55`).

`OcrClient` (`backend/src/tollms/services/ocr/client.py`):

- `extract` → `POST /v1/extract` with optional `Idempotency-Key` (`client.py:75-105`).
- `models` → `/v1/models`, `health` → `/health`, `ready` → `/ready` (`client.py:107-114`).
- Timeout default 120 s (`client.py:38-47`); wire shape validated as `results` list of dicts carrying `doc_id`+`status`, malformed → 503 (`client.py:21-32`).

## 6. Callers and composition

- **Platform composition (code truth):** `platform-workspace` mounts `embedding_models_router` and `embedding_service_router` (`backend/apps/platform_app/main.py:39-40`, `backend/apps/platform_app/main.py:194-195`). `embedding_service_router` is the platform-admin embd management proxy at `/api/v1/embedding-service` (`backend/src/tollms/api/embedding_service/router.py:22-85`), backed by `EmbdClient` (`backend/src/tollms/api/embedding_service/service.py:38-43`, `backend/src/tollms/api/embedding_service/service.py:122-329`).
- **No OCR API router exists in the backend, and neither `create_embd_app()` nor `create_ocr_app()` is mounted outside tests** (grep over `backend/`, `embd/`, `ocr/` for the factories: only test files and the services' own `app.py`). The mountable design is documented at `embd/src/embd/api/app.py:1-11` and `ocr/src/ocr/api/app.py:1-12`, but compose runs both as standalone containers (`docker-compose.yml:204-271`).
- **KB ingestion** uses `OcrClient` as `extraction_service` for OCR-needed documents (`backend/src/tollms/services/kb/ingestion.py:378-441`), including the PDF per-page path that rasterizes in the backend and sends the rendered PNGs in one OCR call (`backend/src/tollms/services/kb/ingestion.py:240-375`, `backend/src/tollms/services/kb/ingestion.py:289-303`).
- **PDF rasterization lives in the backend**, not OCR: pypdfium2, default 150 dpi, 50-page cap, 30 s/page, 120 s total deadline (`backend/src/tollms/services/kb/raster.py:15-19`, `backend/src/tollms/services/kb/raster.py:33-40`, `backend/src/tollms/services/kb/raster.py:143-155`, `backend/src/tollms/services/kb/raster.py:205`).
- **KB indexing** batches embeddings at `INDEX_BATCH_SIZE = 32` per POST, well below the 128 contract cap (`backend/src/tollms/services/kb/indexing.py:37-38`, `backend/src/tollms/services/kb/indexing.py:167-183`).
- **Retrieval** embeds the query with the KB's pinned model and searches Qdrant with a server-built tenant + allow-list + model filter (`backend/src/tollms/services/kb/retrieval.py:90-135`).
- **Wiring defaults:** `embedding_base_url` defaults to `http://embd:8002` (aliases `EMBEDDING_BASE_URL`/`EMBD_URL`); `ocr_base_url` defaults to `http://ocr:8003` (aliases `OCR_BASE_URL`/`OCR_URL`); empty values fall back to defaults (`backend/src/tollms/core/config.py:210-231`).

## 7. Qdrant compatibility

- **Collection naming:** `<kind>__<model_key>` for kinds `kb_chunks` and `memory_facts`; `:` in a model key is replaced with `-` because Qdrant REST rejects `:` in path params; model keys must match `^[a-z0-9][a-z0-9_.:\-]{0,127}$` (`backend/src/tollms/services/embedding_mappings/mapping.py:25-42`, `backend/src/tollms/services/kb/qdrant_store.py:36-40`).
- **Dimensions:** the registry row's `dimensions` pins the collection; `None` (unverified) is rejected, and a vector whose length differs from the pin is rejected as a cross-space write/query (`backend/src/tollms/services/kb/qdrant_store.py:106-116`, `backend/src/tollms/services/kb/qdrant_store.py:157-166`, `backend/src/tollms/models/embedding_models.py:88-98`).
- **Distance:** registry `metric` maps `cosine → Cosine`, `dot → Dot` (`backend/src/tollms/services/kb/qdrant_store.py:31`, `backend/src/tollms/services/kb/qdrant_store.py:165-166`); the DB constrains metric to `cosine|dot` (`backend/src/tollms/models/embedding_models.py:58-59`).
- **Payload keys:** `{org_id, user_id, kb_id, doc_id, chunk_id, embedding_model_id}` are mandatory on upsert (`backend/src/tollms/services/kb/qdrant_store.py:31-33`, `backend/src/tollms/services/kb/qdrant_store.py:179-185`); search filters pin tenant + authorized chunk ids + `embedding_model_id` (`backend/src/tollms/services/kb/qdrant_store.py:119-130`), and returned points are re-validated (`backend/src/tollms/services/kb/qdrant_store.py:133-140`, `backend/src/tollms/services/kb/retrieval.py:137-153`).
- **Normalization:** EMBD guarantees L2-normalized vectors (`embd/src/embd/engine/runtime.py:124-125`, `embd/src/embd/engine/adapters.py:338-342`); the registry has a `normalize` flag defaulting true (`backend/src/tollms/models/embedding_models.py:98`). Qdrant's store itself only checks dimensions, not norm (`backend/src/tollms/services/kb/qdrant_store.py:106-116`) — cosine scoring therefore relies on the service-side normalization contract.
- **Never mixed spaces:** one collection per model space; dual-write during migration writes each space once (`backend/src/tollms/services/kb/indexing.py:110-219`), and mapping rows are unique per `(chunk, model)` (`backend/src/tollms/services/embedding_mappings/mapping.py:49-67`).

## 8. Constraints

### 8.1 Resource caps (compose)

| Service | mem_limit | cpus | Source |
|---|---|---|---|
| `embd` | 2g | 2.0 | `docker-compose.yml:219-220` |
| `ocr` | 2g | 2.0 | `docker-compose.yml:256-257` |
| `platform-workspace` | 4g | 2.0 | `docker-compose.yml:156-157` |
| `qdrant` | 4g | 2.0 | `docker-compose.yml:196-197` |

### 8.2 Runtime constraints

- **CPU-only:** torch is installed from the CPU wheel index (`embd/Dockerfile:10-17`); PaddlePaddle CPU is the OCR runtime (`ocr/requirements.txt:7-9`); no GPU recorded (`docs/implementation/v2/EMBD_PROBLEM_REGISTER.md:33`).
- **No torch thread tuning in embd:** a grep for `set_num_threads`, `set_num_interop`, `OMP_NUM_THREADS`, `torch.set` over `embd/` returned no matches; torch uses its defaults while the container is capped at 2 CPUs (`docker-compose.yml:220`).
- **OCR thread count:** `OCR_CPU_THREADS` defaults to 4 inside a 2-CPU container (`ocr/src/ocr/engine/adapters.py:438-439`, `docker-compose.yml:257`).
- **OCR serialization:** one Paddle instance, all inference under `_infer_lock` (`ocr/src/ocr/engine/adapters.py:510-511`).
- **Readiness gates:** EMBD `/ready` requires a successful load + test inference (`embd/src/embd/engine/manager.py:254-294`); OCR `/ready` requires `OCR_CAPABILITY_CONFIRMED=true` **and** warmup success (`ocr/src/ocr/engine/defaults.py:25-37`, `ocr/src/ocr/api/router.py:112-129`). Compose sets only `OCR_MODEL_CACHE` for OCR (`docker-compose.yml:258-262`) and loads `.env` (`docker-compose.yml:248`), so whether the capability flag is set lives in `.env` (not read in this lane).
- **Internal-only networking:** no host ports for `embd`/`ocr`; Dockerfiles only `EXPOSE` 8002/8003 (`docker-compose.yml:211-212`, `docker-compose.yml:252-253`, `embd/Dockerfile:22`, `ocr/Dockerfile:22`).
- **Containment:** this audit is confined to this one document; no source, compose, env, or git operations were performed.

## 9. Risks

| ID | Risk | Evidence | Impact |
|---|---|---|---|
| R1 | **Qwen 2B cannot fit the embd 2g cap.** Catalog estimates 10 GB host RAM for Qwen (`embd/src/embd/engine/catalog.py:66`) while the container is capped at 2g (`docker-compose.yml:219`). The switch only emits a non-blocking `memory_warning` (`embd/src/embd/engine/manager.py:82-94`, `embd/src/embd/engine/manager.py:498-501`). | cited | Slow load or OOM after switching to Qwen/multimodal. |
| R2 | **OCR asks for 4 CPU threads under a 2-CPU quota**, so Paddle may be throttled rather than parallel. | `ocr/src/ocr/engine/adapters.py:438-439`, `docker-compose.yml:257` | Latency variance; measured 6.6–11.1 s/page on a 16-core box (`ocr/README.md:82`) may not transfer. |
| R3 | **EMBD torch threads are untuned**, so torch may size its pool from host CPUs, not the 2-CPU cgroup quota. | grep over `embd/` (no matches), `docker-compose.yml:220` | CPU contention/throttling under load. |
| R4 | **Qdrant distance is immutable after collection creation.** `ensure_collection` treats HTTP 409 as success, so changing the registry metric later does not recreate the collection. | `backend/src/tollms/services/kb/qdrant_store.py:165-177` | Silent metric mismatch between registry and live collection if a metric is edited. |
| R5 | **OCR readiness depends on an operator env flag not visible in compose.** `OCR_CAPABILITY_CONFIRMED` must be `true` or `/ready` stays 503. | `ocr/src/ocr/engine/defaults.py:25-37`, `ocr/src/ocr/api/router.py:112-129`, `docker-compose.yml:258-262` | Service appears up but never ready if `.env` misses the flag. |
| R6 | **Concurrency bound is only on the ST text runtime**, not the Qwen adapter path. | `embd/src/embd/engine/runtime.py:44`, `embd/src/embd/engine/runtime.py:110`, `embd/src/embd/engine/adapters.py:360-374` | Unbounded concurrent Qwen inference can exhaust memory/CPU. |
| R7 | **Model switch changes the embedding space.** Registry identity is immutable once mappings exist, forcing a new model + dual-write/cutover instead of an in-place dims change. | `backend/src/tollms/api/embedding_service/service.py:232-260`, `backend/src/tollms/services/embedding_mappings/mapping.py:1-6` | A careless switch fragments spaces; the guard mitigates but operators can still pin a KB to a stale model. |
| R8 | **Page caps must stay aligned.** Backend rasterization and OCR both cap at 50 pages. | `backend/src/tollms/services/kb/raster.py:36`, `ocr/src/ocr/engine/service.py:27`, `ocr/src/ocr/api/schemas.py:6-10` | Divergence would silently drop pages or reject documents. |
| R9 | **Host is CPU-only and RAM-constrained**; no GPU is recorded and RAM evidence is conflicting/older. | `docs/implementation/v2/EMBD_PROBLEM_REGISTER.md:33`, `docs/implementation/v2/EMBD_PERFORMANCE_REPORT.md:3` | Migration performance must be measured on the target host, not inferred from the 16-core dev box. |

## 10. Conflicts and unverifiable items

| Item | Mission statement | File evidence | Verdict |
|---|---|---|---|
| Host RAM | 21 GiB total, ~4.3 GiB available, swap in use | Docs record 13.8 GB at audit time (`docs/implementation/v2/EMBD_PROBLEM_REGISTER.md:33`, `docs/implementation/v2/EMBD_PERFORMANCE_REPORT.md:3`) | **CONFLICT / current UNKNOWN.** No shell in this lane to re-measure. |
| `platform-workspace` "composes both routers" | Mission note | `platform-workspace` mounts the embd admin proxy routers (`backend/apps/platform_app/main.py:194-195`); no OCR router exists and neither service app is mounted outside tests (grep; `embd/src/embd/api/app.py:3`, `ocr/src/ocr/api/app.py:3`) | **CONFLICT. Code wins:** platform-workspace composes the embd management routers and uses `OcrClient` in KB ingestion; it does not mount the `embd`/`ocr` FastAPI apps. |
| EMBD image size | 2.28 GB | No file records it; no shell allowed | **UNKNOWN.** Not asserted. |
| OCR image size | 2.3 GB | No file records it; no shell allowed | **UNKNOWN.** Not asserted. |
| CPU topology/ISA | 8C/16T Zen2 AVX2, no AVX-512 | CPU model recorded (`docs/implementation/v2/EMBD_PROBLEM_REGISTER.md:33`); core count/ISA not in files | **Model verified; topology/ISA UNKNOWN** from files. |
| Docker GPU passthrough | runc only, no passthrough | No GPU keys in compose; docs say NO GPU (`docs/implementation/v2/EMBD_PROBLEM_REGISTER.md:33`) | **No GPU corroborated; runtime "runc only" UNKNOWN.** |
| Free disk | 152 G | No file records it | **UNKNOWN.** |

## 11. Acceptance criteria checklist (placeholder for the migration)

> Placeholder: criteria are proposed, not yet validated. Each item must be evidenced by the migration's own test run before being checked.

- [ ] **Embedding identity parity:** same model id, revision, dimensions, and L2 normalization as today (`embd/src/embd/engine/catalog.py:33-41`, `embd/src/embd/engine/runtime.py:124-125`).
- [ ] **`POST /v1/embeddings` wire parity:** request `{model?, input[1..128], kind}` and response `{model, revision, dimensions, embeddings, usage, request_id, took_ms}` (`embd/src/embd/api/schemas.py:36-50`).
- [ ] **`POST /v1/embed-image` parity** including 422 on non-multimodal active model (`embd/src/embd/api/router.py:188-198`, `embd/src/embd/engine/manager.py:370-406`).
- [ ] **Admin/status/models parity:** `/v1/admin/{download,downloads,switch,benchmark}`, `/v1/status`, `/v1/models` (`embd/src/embd/api/router.py:141-221`).
- [ ] **Health/readiness semantics parity:** `/ready` verdict-only with 503 gate; `/health` open liveness (`embd/src/embd/api/router.py:87-128`).
- [ ] **OCR `/v1/extract` parity:** per-document `{doc_id,status,result,error,error_code}`, batch ≤10 docs, ≤50 pages/doc (`ocr/src/ocr/api/schemas.py:6-30`).
- [ ] **OCR result schema parity:** `text/pages/reading_order/headings/paragraphs/tables/confidence/metadata/method/model/adapter/page_count/truncated` (`ocr/src/ocr/engine/types.py:106-135`).
- [ ] **OCR caps parity:** 10 MiB/page, 6000 px/side, mime allowlist (`ocr/src/ocr/engine/adapters.py:307-313`).
- [ ] **PDF rasterization stays backend-side:** pypdfium2, 150 dpi, 50-page cap, 30 s/page, 120 s total (`backend/src/tollms/services/kb/raster.py:33-40`).
- [ ] **Backend client contracts unchanged:** `EmbdClient` and `OcrClient` endpoint/method surface (`backend/src/tollms/services/embeddings/client.py`, `backend/src/tollms/services/ocr/client.py`).
- [ ] **Qdrant compatibility:** `<kind>__<model_key>` naming, registry dims, registry metric, payload key set, L2-normalized vectors (`backend/src/tollms/services/embedding_mappings/mapping.py:36-42`, `backend/src/tollms/services/kb/qdrant_store.py:31-33`, `backend/src/tollms/services/kb/qdrant_store.py:106-116`).
- [ ] **Auth preserved:** `INTERNAL_EMBED_TOKEN` / `INTERNAL_OCR_TOKEN` Bearer on all `/v1` routes (`embd/src/embd/api/router.py:53-66`, `ocr/src/ocr/api/router.py:23-35`).
- [ ] **Compose contract preserved:** service names `embd`/`ocr`, internal ports 8002/8003, no host ports (`docker-compose.yml:204-271`).
- [ ] **Resource behavior re-measured on the target host:** RSS, per-page OCR latency, embedding throughput under the 2g/2cpu caps (current evidence only from `ocr/README.md:77-87`).
- [ ] **Qwen switch under the 2g cap resolved** (raise cap with evidence or document the limitation) (`embd/src/embd/engine/catalog.py:66`, `docker-compose.yml:219`).
- [ ] **OCR capability flag documented:** `OCR_CAPABILITY_CONFIRMED=true` required for readiness (`ocr/src/ocr/engine/defaults.py:25-37`).

## 12. Evidence index (files read for this audit)

- **EMBD:** `embd/README.md`, `embd/Dockerfile`, `embd/requirements.txt`, `embd/scripts/download_model.py`, `embd/src/embd/api/{app,router,schemas}.py`, `embd/src/embd/engine/{catalog,config,types,adapters,runtime,manager,downloader}.py`
- **OCR:** `ocr/README.md`, `ocr/Dockerfile`, `ocr/requirements.txt`, `ocr/scripts/prepull_models.py`, `ocr/src/ocr/api/{app,router,schemas,service}.py`, `ocr/src/ocr/engine/{adapters,defaults,service,types}.py`
- **Backend:** `backend/src/tollms/services/embeddings/{client,__init__}.py`, `backend/src/tollms/services/ocr/{client,routing,__init__}.py`, `backend/src/tollms/services/kb/{ingestion,indexing,retrieval,qdrant_store,raster}.py`, `backend/src/tollms/services/embedding_mappings/mapping.py`, `backend/src/tollms/api/embedding_service/{router,service}.py`, `backend/src/tollms/core/config.py`, `backend/src/tollms/models/embedding_models.py`, `backend/apps/platform_app/main.py`
- **Deployment:** `docker-compose.yml`
- **Hardware references:** `docs/implementation/v2/EMBD_PROBLEM_REGISTER.md`, `docs/implementation/v2/EMBD_PERFORMANCE_REPORT.md`

---

**Report:** `docs/architecture/inference/INFERENCE_ENGINE_MIGRATION_AUDIT.md` created. Section checklist complete (§3–§7, §9–§11), with unverifiable items explicitly marked UNKNOWN in §10. **No shell commands were run in this lane.**
