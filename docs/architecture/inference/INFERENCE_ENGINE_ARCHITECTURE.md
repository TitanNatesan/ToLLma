# Inference Engine Architecture

- **Date:** 2026-12-08
- **Mission:** ToLLma inference-engine migration
- **Lane:** migration-reports (`general`)
- **Scope:** final inference topology for `embd` (text embeddings), the `tei` sidecar, `ocr`, and the unchanged PDF path
- **Method:** file reads only. **No shell commands were executed in this lane.** Facts are the mission's verified records plus the two baseline documents (`INFERENCE_ENGINE_MIGRATION_AUDIT.md`, `INFERENCE_ENGINE_BENCHMARKS.md`) and the cited code. Code wins over prose on conflict; conflicts are listed in §9.

## Section checklist

- [x] Final topology and service boundaries
- [x] Embedding request flow and routing modes
- [x] Why TEI sits behind embd (not in front)
- [x] Compatibility guarantees
- [x] OCR retained architecture
- [x] Decision rationale and alternatives
- [x] Hardware and deployment constraints
- [x] Failure/recovery and security
- [x] Limitations and status summary

## 1. Final shape

The migration adds one internal service and changes one OCR environment value. Nothing else moves:

- **`embd` keeps its full FastAPI contract** — `/v1/embeddings`, `/v1/embed`, `/v1/embed-image`, `/v1/admin/*`, `/v1/status`, `/v1/models`, `/health`, `/ready` (`embd/src/embd/api/router.py:87-128`, `embd/src/embd/api/router.py:141-221`).
- **Text embedding is delegated to TEI** when the active model is TEI-compatible and the backend resolves. TEI is an implementation detail behind `embd`, never a new contract for the backend.
- **Image/multimodal embeddings and non-TEI-compatible models stay on sentence-transformers (ST)**, unchanged.
- **`ocr` retains PaddleOCR PP-OCRv5 mobile det+rec**; the only change is `OCR_CPU_THREADS=2` (environment, compose).
- **The PDF path is unchanged**: the backend rasterizes with pypdfium2 and the OCR service consumes page images only.

## 2. Deployed topology

```
                 compose network only (no host ports for embd / tei / ocr)

   backend / platform-workspace
     │                         │
     │ http://embd:8002        │ http://ocr:8003
     ▼                         ▼
 ┌────────────────┐      ┌────────────────────┐
 │      embd      │      │        ocr          │
 │ FastAPI        │      │ FastAPI             │
 │ 2g / 2cpu      │      │ 2g / 2cpu           │
 │ Bearer-gated   │      │ Bearer-gated        │
 │                │      │ PaddleOCR PP-OCRv5  │
 │  ┌──────────┐  │      │ one serialized      │
 │  │   tei    │◄─┼──┐   │ Paddle instance     │
 │  │ :80      │  │  │   └────────────────────┘
 │  │ 2g/2cpu  │  │  │
 │  └──────────┘  │  │
 └────────────────┘  │
                     │ EMBD_TEI_URL=http://tei:80
             ┌───────┴────────┐
             │      tei       │
             │ cpu-1.10.1     │
             │ 2g / 2cpu      │
             │ no host port   │
             │ cache :ro      │
             └────────────────┘
```

| Service | Image | Host port | Caps | Key mount | Health |
|---|---|---|---|---|---|
| `embd` | built from `./embd` | none | 2g / 2cpu (`docker-compose.yml:219-220`) | `embd_model_cache:/models` (`docker-compose.yml:239`) | `/ready` verdict probe (`docker-compose.yml:240-247`) |
| `tei` | `ghcr.io/huggingface/text-embeddings-inference:cpu-1.10.1@sha256:65757d88b73e0a897d63716e4069116e90789b3dd7524dab420133f175e3718f` (`docker-compose.yml:254`) | none | 2g / 2cpu (`docker-compose.yml:268-269`) | `embd_model_cache:/data:ro` (`docker-compose.yml:270`) | `curl http://localhost:80/health` (`docker-compose.yml:271-276`) |
| `ocr` | built from `./ocr` | none | 2g / 2cpu (`docker-compose.yml:289-290`) | `ocr-model-cache:/models` (`docker-compose.yml:299`) | `/ready` verdict probe (`docker-compose.yml:300-307`) |

TEI is started with the pinned bge-small snapshot already cached in the shared volume, served in place, offline, and never writes to the read-only mount (`docker-compose.yml:249-262`).

## 3. Embedding request flow (embd)

1. **Model parameter check** — only the active model id (or `platform-default`) is accepted; anything else is 404 with a hint (`embd/src/embd/engine/manager.py:327-341`).
2. **Readiness** — `READY` is set only after a live test inference returned finite vectors with dims > 0 (`embd/src/embd/engine/manager.py:271-311`).
3. **Internal batching** at `EMBD_MAX_BATCH_SIZE` (default 32) (`embd/src/embd/engine/manager.py:363-368`).
4. **Runtime routing** in `STTextRuntime.embed` (`embd/src/embd/engine/runtime.py:149-202`):
   - empty input list → error (`embd/src/embd/engine/runtime.py:158-159`);
   - TEI is used only when a TEI client exists, every input is a non-empty string, and TEI resolves as available (`embd/src/embd/engine/runtime.py:160-164`);
   - TEI and ST calls share the **same concurrency semaphore** (`embd/src/embd/engine/runtime.py:45`, `embd/src/embd/engine/runtime.py:166-167`, `embd/src/embd/engine/runtime.py:186`);
   - a TEI failure is normalized; only an **availability** failure under `auto` flips TEI off (sticky until restart); 4xx request rejections are surfaced, never used to disable TEI (`embd/src/embd/engine/runtime.py:168-183`);
   - ST loads and encodes under the same semaphore when TEI is not used (`embd/src/embd/engine/runtime.py:184-202`).
5. **Normalization and dimension guard on both paths** — vectors are L2-normalized service-side (`embd/src/embd/engine/runtime.py:147`, `embd/src/embd/engine/runtime.py:201-202`); the first served width is pinned and any later mismatch raises `EmbeddingDimensionError` (`embd/src/embd/engine/runtime.py:106-115`, `embd/src/embd/engine/runtime.py:146`, `embd/src/embd/engine/runtime.py:200`).
6. **Response** is assembled by the manager exactly as before (`embd/src/embd/engine/manager.py:381-385`).

### Routing modes

| `EMBD_TEXT_BACKEND` | Behavior |
|---|---|
| `auto` (default) | Use TEI when healthy (probed once per process, cached); fall back to ST on availability failure and stay on ST until restart (`embd/src/embd/engine/runtime.py:117-124`, `embd/src/embd/engine/runtime.py:172-181`). |
| `tei` | Prefer TEI; for a model without a TEI route the manager logs a warning and keeps the local runtime (`embd/src/embd/engine/manager.py:238-246`). |
| `st` | Never construct/route to TEI (`embd/src/embd/engine/manager.py:254-255`, `embd/src/embd/engine/runtime.py:118-119`). |

Configuration is env-only and validated at startup: `EMBD_TEI_URL` must be http(s), `EMBD_TEXT_BACKEND` must be `auto|tei|st` (`embd/src/embd/engine/config.py:151-158`); compose passes both through (`docker-compose.yml:234-237`).

## 4. Why TEI sits behind embd (not in front)

- **The backend contract does not move.** `EmbdClient` still calls `embd:8002` (`backend/src/tollms/services/embeddings/client.py:118-124`); no backend code knows TEI exists.
- **Embedding identity stays owned by embd.** The catalog (model id + pinned revision), live dimension discovery, normalization and the dimension guard remain in one place (`embd/src/embd/engine/catalog.py:36-45`, `embd/src/embd/engine/runtime.py:106-115`).
- **Lifecycle stays owned by embd.** TEI has no model-management surface; embd keeps `/ready`, `/v1/models`, `/v1/status` and commit-or-keep switching (`embd/src/embd/engine/manager.py:466-537`).
- **Multimodal and non-compatible models have one place to stay.** `/v1/embed-image` and non-TEI models keep the ST/Qwen runtimes behind the same API (`embd/src/embd/engine/manager.py:247-267`).

Alternatives considered for this boundary: pointing the backend directly at TEI (rejected: loses the admin/switch/multimodal contract and the single normalization/dimension authority), and replacing embd entirely (same rejection, larger blast radius).

## 5. Compatibility guarantees

| Guarantee | Mechanism | Evidence |
|---|---|---|
| HTTP surface unchanged | Same router/schemas, including `/v1/embeddings`, `/v1/embed`, `/v1/embed-image`, admin routes, `/health`, `/ready` | `embd/src/embd/api/router.py:87-128`, `embd/src/embd/api/router.py:141-221` |
| Model identity unchanged | Same catalog id and pinned revision | `embd/src/embd/engine/catalog.py:36-45`, `docker-compose.yml:222-223` |
| Vector space unchanged | TEI and ST produce identical vectors for bge-small (cosine 1.0, max diff ≤ 1.93e-7) | `INFERENCE_ENGINE_BENCHMARKS.md` §4.2 |
| Dimensions guarded | First width pinned across TEI and ST paths | `embd/src/embd/engine/runtime.py:106-115` |
| L2 normalization | Service-side on both paths | `embd/src/embd/engine/runtime.py:147`, `embd/src/embd/engine/runtime.py:202` |
| 512-token truncation parity | TEI `--auto-truncate` at model max matches ST `max_seq_length` behavior | `docker-compose.yml:265-267` |
| Empty-string behavior unchanged | TEI is skipped when any input is empty; ST handles it (TEI returns HTTP 400 for empty strings) | `embd/src/embd/engine/runtime.py:163-164`, `INFERENCE_ENGINE_BENCHMARKS.md` §4.2 |
| `kind` semantics preserved | TEI has no query/document mode; `kind` is accepted and ignored there, operator prefixes are still applied | `embd/src/embd/engine/runtime.py:133-140` |
| Error taxonomy | TEI failures reuse `normalize_embedding_error` (429/401/403/404/provider) | `embd/src/embd/engine/tei.py:52-61` |
| Qdrant contract unchanged | Same model+revision → identical vectors → same collection name, dims, metric and payload | `backend/src/tollms/services/embedding_mappings/mapping.py:25-42`, `backend/src/tollms/services/kb/qdrant_store.py:31-33` |

## 6. OCR architecture (retained)

- **Engine:** PaddleOCR 3.7.0 with PaddlePaddle 3.3.1 and PaddleX 3.7.2, PP-OCRv5 mobile det+rec (`ocr/src/ocr/engine/adapters.py:300-303`; versions per the audit §4.2 from `ocr/requirements.txt`).
- **Model identity:** pinned bundle `pp-ocrv5-mobile` → `PP-OCRv5_mobile_det` + `PP-OCRv5_mobile_rec`; unknown bundles and model mismatches fail closed, never silently substituted (`ocr/src/ocr/engine/adapters.py:413-417`, `ocr/src/ocr/engine/adapters.py:498-501`).
- **Execution:** one `PaddleOCR` instance, lazily loaded under a lock, all inference serialized through `_infer_lock` (`ocr/src/ocr/engine/adapters.py:405-445`, `ocr/src/ocr/engine/adapters.py:510-511`).
- **Only change:** `OCR_CPU_THREADS=2` in compose (`docker-compose.yml:296-298`). The code default remains 4 when the env var is absent (`ocr/src/ocr/engine/adapters.py:438-439`).
- **MKLDNN stays false:** `OCR_ENABLE_MKLDNN` is unset/false and `enable_mkldnn` resolves false (`ocr/src/ocr/engine/adapters.py:433-437`). It crashes on this CPU (oneDNN `ConvertPirAttribute2RuntimeAttribute` unsupported), so it is a kernel gap, not a tuning result.
- **Readiness:** warmup must succeed and `OCR_CAPABILITY_CONFIRMED=true` must be set (`ocr/src/ocr/engine/defaults.py:23-37`).
- **PDF path unchanged:** the backend rasterizes with pypdfium2 at 150 dpi with a 50-page cap, 30 s/page and a 120 s total deadline, and the OCR service consumes page images only (`backend/src/tollms/services/kb/raster.py:15-19`, `backend/src/tollms/services/kb/raster.py:33-40`, `backend/src/tollms/services/kb/raster.py:143-155`, `backend/src/tollms/services/kb/raster.py:205`; page PNGs sent in one OCR call per `INFERENCE_ENGINE_MIGRATION_AUDIT.md` §6).

## 7. Decision rationale and alternatives

### Embedding

| Candidate | Verdict | Rationale |
|---|---|---|
| **TEI `cpu-1.10.1`** | **SELECTED** | 8x singles / 4x batch-32 / 15x conc-2 versus ST, with identical vectors (cosine 1.0, max diff ≤ 1.93e-7) and identical retrieval metrics (`INFERENCE_ENGINE_BENCHMARKS.md` §4.1-§4.3). |
| ORT fp32 | Documented alternative | Parity singles, better concurrency-2 latency, worse batch-32, in-process simplicity, but 2.17 s startup (`INFERENCE_ENGINE_BENCHMARKS.md` §4.3). |
| ORT int8 | **REJECTED** | Recall@3 0.9→0.8, top-3 agreement 3/10, min cosine 0.9461 (`INFERENCE_ENGINE_BENCHMARKS.md` §4.2). |
| ST-only (no change) | Retained only where required | Multimodal/non-compatible models and empty-string inputs stay on ST; for bge-small text it is 3.3-16.3x slower. |

### OCR

| Candidate | Verdict | Rationale |
|---|---|---|
| **PaddleOCR PP-OCRv5 mobile, `OCR_CPU_THREADS=2`** | **SELECTED** | 37-49% lower p50 than t4 with identical CER/WER; environment-only change (`INFERENCE_ENGINE_BENCHMARKS.md` §5.1-§5.3). |
| RapidOCR 1.4.4 | **REJECTED** | 2.6-10x slower, worse fidelity, higher memory; only wins image size (565 MB vs 2.3 GB) and startup (1.15-1.69 s) (`INFERENCE_ENGINE_BENCHMARKS.md` §5.1-§5.3). |
| MKLDNN=true | **REJECTED / blocked** | Crashes with a oneDNN kernel gap at t2 and t4 (`INFERENCE_ENGINE_BENCHMARKS.md` §5.1). |
| PaddleOCR ONNX/HPI | Considered, not adopted | Still needs the Paddle runtime; extra capabilities are out of scope for this migration. |
| Triton | Not recommended | CUDA-based NGC image for a 33M-parameter model; the host has no GPU. |
| VLM OCR | Not viable | 4.3 GiB available RAM is insufficient on this host. |

## 8. Hardware and deployment constraints

| Item | Value |
|---|---|
| CPU | AMD Ryzen 7 5700U, 8C/16T, Zen2, AVX2 (no AVX-512, no VNNI) |
| GPU | None: no NVIDIA GPU, no Docker GPU passthrough |
| RAM | 21 GiB total, ~4.3 GiB available during the benches, swap in use |
| Disk | 152 G free |
| Caps | `embd` 2g/2cpu, `tei` 2g/2cpu, `ocr` 2g/2cpu |
| Network | No host ports for the three inference services; compose network only |

The audit notes that some of these (topology/ISA, current RAM, free disk) were mission-provided rather than recorded in old files (`INFERENCE_ENGINE_MIGRATION_AUDIT.md` §2, §10); the benchmarks document records them as reported at measurement time (`INFERENCE_ENGINE_BENCHMARKS.md` §2).

## 9. Conflicts and unverifiable items

| Item | Record | Verdict |
|---|---|---|
| MKLDNN wording | `docker-compose.yml:296-297` says oneDNN "was slower for this workload"; the benchmark records a **crash** (kernel gap) at t2 and t4 | **Benchmark wins:** it is a correctness/kernel-gap block, not a performance result. MKLDNN remains disabled. |
| TEI healthcheck tooling | `docker-compose.yml:271-276` probes with `curl` inside the TEI image | **UNKNOWN offline:** whether the image ships `curl` cannot be verified without running it; accepted limitation. |
| OCR model artifact format | Model bundle lives in `OCR_MODEL_CACHE` via `PADDLE_PDX_CACHE_HOME` (`ocr/src/ocr/engine/adapters.py:383-388`) | Exact artifact format not recorded in the files read in this lane → **UNKNOWN**, not asserted. |

## 10. Failure and recovery semantics

- **TEI down under `auto`:** one fallback to ST, then sticky until restart (`embd/src/embd/engine/runtime.py:172-181`).
- **TEI rejects input (4xx):** no fallback; the same error taxonomy as ST is surfaced (`embd/src/embd/engine/tei.py:52-61`, `embd/src/embd/engine/runtime.py:182-183`).
- **Dimension drift:** hard `EmbeddingDimensionError`, never mixed spaces (`embd/src/embd/engine/runtime.py:106-115`).
- **Model switch failure:** commit-or-keep; the previous active model is preserved (`embd/src/embd/engine/manager.py:519-537`).
- **embd boot load failure:** lifespan logs and leaves `/ready` at 503; boot never crashes (`embd/src/embd/api/app.py:37-53` per the audit §3.5).
- **OCR:** a warmed-up single instance behind the infer lock; empty inference output is a 422 validation outcome, not a retryable 502 (`ocr/src/ocr/engine/adapters.py:519-527`).

## 11. Security

- All three inference services are internal-only with no host ports (`docker-compose.yml:204-307`).
- `embd` and `ocr` keep Bearer auth (`INTERNAL_EMBED_TOKEN`, `INTERNAL_OCR_TOKEN`; `embd/src/embd/api/router.py:58-66`, `ocr/src/ocr/api/router.py:23-35` per the audit §5).
- TEI carries no application secrets in compose and mounts the model cache read-only (`docker-compose.yml:253-276`).
- Error text is truncated and secret-redacted (`embd/src/embd/engine/manager.py:52-57`); TEI error bodies are capped at 200 chars (`embd/src/embd/engine/tei.py:24`, `embd/src/embd/engine/tei.py:52-53`).
- OCR validates images fail-closed (10 MiB/page, 6000 px/side, mime allowlist) before inference (`ocr/src/ocr/engine/adapters.py:307-348`).

## 12. Limitations

- Warm-only measurements; no cold-start comparison for the ST baseline.
- p99 is weak at the recorded sample sizes (n=5 repeats in places).
- Shared-host noise (~4.3 GiB available, swap in use).
- In-process (ORT/OCR harness) versus HTTP (TEI/ST) comparisons are not perfectly equivalent.
- Only `bge-small-en-v1.5` was benchmarked for TEI compatibility.
- Auto fallback is sticky until restart by design.
- `EMBD_MAX_SEQUENCE_LENGTH` nuance: the ST path applies the override, while TEI truncates at the model maximum (512) via `--auto-truncate` (`embd/src/embd/engine/runtime.py:76-84`, `docker-compose.yml:265-267`).
- TEI healthcheck `curl` availability is unverifiable offline.
- No GPU; MKLDNN crash is a kernel gap; the PDF path is unbenchmarked.

## 13. Status summary

| Claim | Status |
|---|---|
| Topology (embd + internal TEI + retained OCR, no host ports) | **VERIFIED** |
| Text routing TEI/ST with shared semaphore, dimension guard, error taxonomy | **IMPLEMENTED_AND_TESTED** |
| Sticky auto fallback, seq-length nuance, warm-only benchmarks | **ACCEPTED_LIMITATION** |
| GPU acceleration | **BLOCKED_NO_GPU_HARDWARE** |
| MKLDNN on this CPU | **BLOCKED_CPU_KERNEL_GAP** |
| VLM OCR on this host | **BLOCKED_MEMORY_BUDGET** |

Status legend: `VERIFIED` = checked as fact; `IMPLEMENTED_AND_TESTED` = code exists and its tests pass; `PERFORMANCE_IMPROVED` / `NO_MEANINGFUL_IMPROVEMENT` = measured outcome; `BLOCKED_<reason>` = not achievable in this environment, reason named; `ACCEPTED_LIMITATION` = known and accepted.
