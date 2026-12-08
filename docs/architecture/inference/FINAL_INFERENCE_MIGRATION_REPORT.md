# Final Inference Migration Report

- **Date:** 2026-12-08
- **Mission:** ToLLma inference-engine migration
- **Lane:** migration-reports (`general`)
- **Scope:** consolidated §20 close-out for the embedding and OCR inference-engine migration
- **Method:** file reads only. **No shell commands were executed in this lane.** All numbers are quoted from `INFERENCE_ENGINE_BENCHMARKS.md`; contracts from `INFERENCE_ENGINE_MIGRATION_AUDIT.md` and the cited code.

## Section checklist (§20 fields)

- [x] Original engines
- [x] Selected engines
- [x] Model ids and revisions
- [x] Formats
- [x] Hardware configuration
- [x] Docker image versions
- [x] API compatibility
- [x] Before/after latency and throughput
- [x] CPU and memory
- [x] OCR accuracy
- [x] Embedding retrieval quality
- [x] Qdrant compatibility
- [x] Integration
- [x] Failure and recovery
- [x] Security
- [x] Limitations
- [x] Independent reviewer verdict

## 1. Original engines

- **Embedding:** sentence-transformers (ST) on torch CPU inside `embd`, serving `bge-small-en-v1.5` (384d). ST remains for multimodal and non-TEI models.
- **OCR:** PaddleOCR 3.7.0, PP-OCRv5 mobile det+rec on CPU.
- **PDF:** backend-side pypdfium2 rasterization (unchanged).

## 2. Selected engines

- **Embedding:** TEI `cpu-1.10.1` for TEI-compatible text models, behind `embd`; ST retained as fallback and for image/multimodal/non-compatible models. `EMBD_TEXT_BACKEND` = `auto|tei|st` (`embd/src/embd/engine/config.py:72-76`).
- **OCR:** PaddleOCR PP-OCRv5 mobile det+rec retained, tuned with `OCR_CPU_THREADS=2` only (`docker-compose.yml:296-298`).
- **PDF:** unchanged backend pypdfium2 path.

## 3. Model ids and revisions

| Engine | Model | Revision |
|---|---|---|
| Embedding | `BAAI/bge-small-en-v1.5` | `5c38ec7c405ec4b44b94cc5a9bb96e735b38267a` (`embd/src/embd/engine/catalog.py:38`, `docker-compose.yml:223`) |
| OCR | `pp-ocrv5-mobile` = `PP-OCRv5_mobile_det` + `PP-OCRv5_mobile_rec` | Pinned bundle id; no separate revision sha recorded (`ocr/src/ocr/engine/adapters.py:300-303`) |
| Other catalog models | embeddinggemma-300m, Qwen3-VL-Embedding-2B, multilingual MiniLM | Unchanged, stay on existing runtimes (`embd/src/embd/engine/catalog.py:47-81`) |

## 4. Formats

- **Embedding weights:** Hugging Face safetensors snapshot (~127 MB) for bge-small (`embd/src/embd/engine/catalog.py:41`).
- **Serving protocol:** HTTP/JSON. TEI serves the OpenAI-compatible `POST /v1/embeddings` plus `GET /health` (`embd/src/embd/engine/tei.py:1-7`); `embd` keeps its own FastAPI contract (`embd/src/embd/api/router.py:87-221`).
- **OCR:** PaddleX model bundle cached under `OCR_MODEL_CACHE` (`ocr/src/ocr/engine/adapters.py:383-388`); the exact artifact format is not recorded in the files read in this lane → **UNKNOWN**, not asserted.
- **PDF → OCR:** page images (PNG renders) from backend rasterization (`backend/src/tollms/services/kb/raster.py:15-19`; audit §6).

## 5. Hardware configuration

| Item | Value |
|---|---|
| CPU | AMD Ryzen 7 5700U, 8C/16T, Zen2, AVX2 (no AVX-512, no VNNI) |
| GPU | None: no NVIDIA GPU, no Docker GPU passthrough |
| RAM | 21 GiB total; ~4.3 GiB available during measurement; swap in use |
| Disk | 152 G free |
| Container caps | `embd` 2g/2cpu, `tei` 2g/2cpu, `ocr` 2g/2cpu |
| Network | No host ports for the inference services; compose network only |

## 6. Docker image versions

| Image | Version |
|---|---|
| TEI | `ghcr.io/huggingface/text-embeddings-inference:cpu-1.10.1` pinned at `sha256:65757d88b73e0a897d63716e4069116e90789b3dd7524dab420133f175e3718f` (`docker-compose.yml:254`) |
| `embd` | Built from `./embd` (no tag; runtime stack includes sentence-transformers 6.2.0, transformers 5.22.2, fastapi 0.162.2 per audit §3.3) |
| `ocr` | Built from `./ocr` (no tag; PaddleOCR 3.7.0, PaddlePaddle 3.3.1, PaddleX 3.7.2 per audit §4.2) |

## 7. API compatibility

- `embd` schemas/router/readiness untouched: `/v1/embeddings`, `/v1/embed`, `/v1/embed-image`, `/v1/admin/*`, `/v1/status`, `/v1/models`, `/health`, `/ready` (`embd/src/embd/api/router.py:87-128`, `embd/src/embd/api/router.py:141-221`).
- Backend `EmbdClient` and `OcrClient` unchanged (`backend/src/tollms/services/embeddings/client.py:118-124`; audit §5.3).
- Backend contract suites green: 56 passed / 16 skipped (build lane), 134 passed / 16 skipped across 8 files plus 32 failover tests (tester lane).
- Qdrant collections, dimensions, metric and payload unchanged.

## 8. Before/after latency and throughput

| Lane | Before | After | Change |
|---|---|---|---|
| Embedding singles p50 | 190.5 / 188.6 ms | 21.3 / 24.9 ms | ~8.9x / 7.6x faster |
| Embedding batch-32 p50 | 5013 / 4786 ms | 1270 / 1434 ms | ~3.9x / 3.3x faster |
| Embedding conc-2 p50 | 849 / 898 ms | 52 / 61 ms | ~16.3x / 14.7x faster |
| Embedding singles throughput | 2.56 / 2.67 items/s | 9.66 / 9.42 items/s | higher |
| OCR per-page p50 | t4 baseline (e.g. clean 1776 ms, table 3719 ms) | t2 (e.g. clean 1086/899 ms, table 2270/2021 ms) | 37-49% lower |

Full tables: `INFERENCE_PERFORMANCE_COMPARISON.md`; methodology: `INFERENCE_ENGINE_BENCHMARKS.md` §1 and §8.

## 9. CPU and memory

- Host: 21 GiB RAM, ~4.3 GiB available; 8C/16T CPU-only.
- `embd` 2g/2cpu, `tei` 2g/2cpu, `ocr` 2g/2cpu (`docker-compose.yml:219-220`, `docker-compose.yml:268-269`, `docker-compose.yml:289-290`).
- Embedding RSS: ST 165.5 MiB → TEI 269.1 MiB; TEI image 940 MB vs ST image 2.28 GB.
- OCR t2 peak RSS 775 MB (within the 2g cap).

## 10. OCR accuracy

- CER/WER 0.0 on the four text fixtures (clean, lowres, rotated15, table) and identical between t4 and t2 (`INFERENCE_ENGINE_BENCHMARKS.md` §5.1).
- RapidOCR 1.4.4 was rejected with worse fidelity among its other costs.
- Blank/corrupt fixtures behaved as recorded (blank: failed at t4, 236/185 ms at t2; corrupt: rejected by both).

## 11. Embedding retrieval quality

| Engine | recall@3 | precision@3 | nDCG@3 | Top-3 agreement | Cross-engine cosine |
|---|---|---|---|---|---|
| ST baseline | 0.9 | 0.3 | 0.7262 | reference | reference |
| TEI | 0.9 | 0.3 | 0.7262 | 10/10 | 1.0 (max diff ≤ 1.93e-7) |
| ORT fp32 | 0.9 | 0.3 | 0.7262 | 10/10 | 1.0 (max diff ≤ 1.93e-7) |
| ORT int8 | 0.8 | 0.2667 | 0.75 | 3/10 | min 0.9461 (rejected) |

TEI is quality-neutral versus the baseline on the recorded retrieval set.

## 12. Qdrant compatibility

The model and revision are unchanged, so the vectors are identical (cross-engine cosine 1.0). Collection naming `<kind>__<model_key>`, registry dimensions, registry metric and the mandatory payload key set therefore remain valid without migration (`backend/src/tollms/services/embedding_mappings/mapping.py:25-42`, `backend/src/tollms/services/kb/qdrant_store.py:31-33`, `backend/src/tollms/services/kb/qdrant_store.py:106-116`, `backend/src/tollms/models/embedding_models.py:88-98`). **No Qdrant re-index or collection change is required.**

## 13. Integration

- Compose services `embd`, `tei`, `ocr` on the internal network; backend depends on `embd`/`ocr` being healthy (`docker-compose.yml:204-307`, `docker-compose.yml:39-40`).
- TEI shares the `embd_model_cache` volume read-only and is reached only at `http://tei:80` (`docker-compose.yml:236-237`, `docker-compose.yml:270`).
- Live spot-check: 384 dims, unit norm, 41 ms. OCR recreated healthy with threads=2.
- Reviewer approved the integrated diff after fixes.

## 14. Failure and recovery

- TEI unavailable under `auto` → one fallback to ST, sticky until restart; 4xx rejections never disable TEI (`embd/src/embd/engine/runtime.py:168-183`).
- Dimension drift → hard `EmbeddingDimensionError`, never mixed spaces (`embd/src/embd/engine/runtime.py:106-115`).
- Model switch is commit-or-keep; failure preserves the active model (`embd/src/embd/engine/manager.py:466-537`).
- `embd` boot never crashes on load failure; `/ready` stays 503 (`embd/src/embd/api/app.py:37-53` per audit §3.5).
- OCR serializes inference on one Paddle instance and warms up before readiness (`ocr/src/ocr/engine/adapters.py:510-511`, `ocr/src/ocr/engine/defaults.py:23-37`).

## 15. Security

- `embd`, `tei` and `ocr` are internal-only with no host ports (`docker-compose.yml:204-307`).
- Bearer auth preserved on `embd`/`ocr` (`INTERNAL_EMBED_TOKEN`, `INTERNAL_OCR_TOKEN`).
- TEI holds no application secrets in compose and mounts models read-only.
- Errors are truncated and secret-redacted (`embd/src/embd/engine/manager.py:52-57`, `embd/src/embd/engine/tei.py:24`).
- OCR validates images fail-closed before inference (`ocr/src/ocr/engine/adapters.py:307-348`).

## 16. Limitations

- Warm-only measurements; no cold-start comparison for the ST baseline.
- p99 weak at small samples (n=5 repeats in places).
- Shared-host noise (~4.3 GiB available, swap in use).
- In-process versus HTTP comparisons are not perfectly equivalent.
- Only `bge-small-en-v1.5` was benchmarked as TEI-compatible.
- Auto fallback is sticky until restart.
- `EMBD_MAX_SEQUENCE_LENGTH` nuance: ST applies the override; TEI truncates at the model max (512) via `--auto-truncate` (`embd/src/embd/engine/runtime.py:76-84`, `docker-compose.yml:265-267`).
- TEI healthcheck `curl` availability is unverifiable offline.
- No GPU; OCR MKLDNN crash is a CPU kernel gap, not a performance result.
- PDF rasterization path unbenchmarked.
- 16 skipped backend tests with skip reasons not itemized; embd tests ran via ephemeral pytest (the image ships no pytest).
- Carried over from the audit (not changed by this migration): the Qwen 2B multimodal model's ~10 GB host-RAM estimate versus the 2g `embd` cap remains an open risk (`embd/src/embd/engine/catalog.py:70`, `docker-compose.yml:219`, audit R1).

## 17. Independent reviewer verdict

**APPROVED.** Round 1 raised `CHANGES_REQUIRED` (2 Majors + 6 Minors as recorded); all findings were fixed and the re-review approved with 9/9 findings verified resolved and no regressions.

## 18. Status summary

| Claim | Status |
|---|---|
| TEI text path implemented behind an unchanged embd contract | **IMPLEMENTED_AND_TESTED** |
| Embedding latency improvement with identical vectors | **PERFORMANCE_IMPROVED** |
| OCR threads=2 speedup with identical CER/WER | **PERFORMANCE_IMPROVED** |
| RapidOCR / ORT int8 | **NO_MEANINGFUL_IMPROVEMENT** (rejected) |
| GPU acceleration | **BLOCKED_NO_GPU_HARDWARE** |
| OCR MKLDNN | **BLOCKED_CPU_KERNEL_GAP** |
| VLM OCR | **BLOCKED_MEMORY_BUDGET** |
| Warm-only / small-sample / sticky-fallback / unbenchmarked PDF | **ACCEPTED_LIMITATION** |
| Independent review | **VERIFIED** (APPROVED) |

Status legend: `VERIFIED` = checked as fact; `IMPLEMENTED_AND_TESTED` = code exists and its tests pass; `PERFORMANCE_IMPROVED` / `NO_MEANINGFUL_IMPROVEMENT` = measured outcome; `BLOCKED_<reason>` = not achievable in this environment, reason named; `ACCEPTED_LIMITATION` = known and accepted.
