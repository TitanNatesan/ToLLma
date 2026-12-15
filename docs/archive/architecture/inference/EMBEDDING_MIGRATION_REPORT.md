# Embedding Migration Report

- **Date:** 2026-12-08
- **Mission:** ToLLma inference-engine migration
- **Lane:** migration-reports (`general`)
- **Scope:** `embd` text-embedding path; TEI sidecar; ST retention for multimodal/non-compatible models
- **Method:** file reads only. **No shell commands were executed in this lane.** Numbers are quoted from `INFERENCE_ENGINE_BENCHMARKS.md` (recorded measurements), contracts from `INFERENCE_ENGINE_MIGRATION_AUDIT.md` and the cited code.

## Section checklist

- [x] Scope and outcome
- [x] Model identity
- [x] Engine and image
- [x] Wiring (config → manager → runtime → TEI client → compose)
- [x] Contract behavior and parity guarantees
- [x] Tests and evidence
- [x] Qdrant / downstream compatibility
- [x] Limitations
- [x] Status summary

## 1. Scope and outcome

The `embd` FastAPI service keeps its full contract and delegates **text** embedding to a TEI sidecar when the active model is TEI-compatible and the backend resolves. Everything else stays on sentence-transformers (ST): image/multimodal embeddings, non-TEI-compatible models, and empty-string inputs.

- **Selected:** TEI `cpu-1.10.1` for TEI-compatible text models.
- **Retained:** ST for the rest (`embd/src/embd/engine/manager.py:247-267`).
- **Not changed:** `embd` API schemas/router/readiness, backend clients, Qdrant collections.

## 2. Model identity

| Field | Value | Source |
|---|---|---|
| Model id | `BAAI/bge-small-en-v1.5` | `embd/src/embd/engine/catalog.py:36-45`, `docker-compose.yml:222` |
| Revision | `5c38ec7c405ec4b44b94cc5a9bb96e735b38267a` | `embd/src/embd/engine/catalog.py:38`, `docker-compose.yml:223` |
| Dimensions | 384 (live-discovered, not pinned) | `embd/src/embd/engine/catalog.py:1-7`, `embd/src/embd/engine/catalog.py:42` |
| Context | 512 | `embd/src/embd/engine/catalog.py:40` |
| Metric | cosine | `embd/src/embd/engine/catalog.py:19` |
| TEI-compatible | yes (BERT CLS + normalize, no prompts) | `embd/src/embd/engine/catalog.py:44` |
| Weights | ~127 MB safetensors | `embd/src/embd/engine/catalog.py:41` |

The other catalog models (`google/embeddinggemma-300m`, `Qwen/Qwen3-VL-Embedding-2B`, `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`) are unchanged and stay on their existing runtimes (`embd/src/embd/engine/catalog.py:47-81`, `embd/src/embd/engine/catalog.py:90-92`).

## 3. Engine and image

- **TEI image:** `ghcr.io/huggingface/text-embeddings-inference:cpu-1.10.1`, pinned by digest `sha256:65757d88b73e0a897d63716e4069116e90789b3dd7524dab420133f175e3718f` (`docker-compose.yml:254`).
- **Command:** serves the pinned bge-small snapshot in place from the read-only cache mount with `--port 80` and `--auto-truncate` (`docker-compose.yml:258-267`).
- **Resources:** 2g / 2cpu, no host port (`docker-compose.yml:249-269`).
- **Healthcheck:** `curl -fsS http://localhost:80/health` (`docker-compose.yml:271-276`).
- **Measured footprint:** 940 MB image, 269.1 MiB post-run RSS, 0.75 s startup (`INFERENCE_ENGINE_BENCHMARKS.md` §4.1).

## 4. Wiring

| Layer | Behavior | Source |
|---|---|---|
| Config | `EMBD_TEI_URL` default `http://tei:80`; `EMBD_TEXT_BACKEND` default `auto`, validated to `auto|tei|st` | `embd/src/embd/engine/config.py:72-76`, `embd/src/embd/engine/config.py:151-158` |
| Compose | Both variables passed through to `embd` | `docker-compose.yml:234-237` |
| Manager | Builds a `TeiClient` only for `tei_compatible` models when backend ≠ `st`; in explicit `tei` mode a non-compatible model logs a warning and keeps the local runtime | `embd/src/embd/engine/manager.py:235-267` |
| Runtime | `STTextRuntime` holds the optional TEI client and mode; one semaphore bounds both paths; dims pinned across both | `embd/src/embd/engine/runtime.py:29-53` |
| Availability | `st` → never; `tei` → always; `auto` → health probe once per process, cached | `embd/src/embd/engine/runtime.py:117-124` |
| TEI embed | Prefixes applied like ST, response order-preserved by index, malformed/short/non-finite output rejected, dims checked, L2-normalized | `embd/src/embd/engine/runtime.py:126-147`, `embd/src/embd/engine/tei.py:43-71` |
| Fallback | `auto` + availability error only → sticky ST until restart; 4xx and dimension errors never disable TEI | `embd/src/embd/engine/runtime.py:168-183` |
| Error taxonomy | TEI 429/401/403/404/other mapped through `normalize_embedding_error` | `embd/src/embd/engine/tei.py:52-61` |

## 5. Contract behavior and parity guarantees

- **API unchanged:** `/v1/embeddings`, `/v1/embed`, `/v1/embed-image`, `/v1/admin/*`, `/v1/status`, `/v1/models`, `/health`, `/ready` all remain served by `embd` (`embd/src/embd/api/router.py:87-128`, `embd/src/embd/api/router.py:141-221`).
- **Identity unchanged:** same model id/revision; dimensions still come from live inference (`embd/src/embd/engine/manager.py:271-311`).
- **Vectors identical:** cross-engine cosine 1.0, max element diff ≤ 1.93e-7, top-3 agreement 10/10, identical recall/precision/nDCG (`INFERENCE_ENGINE_BENCHMARKS.md` §4.2).
- **Normalization:** service-side L2 on both paths (`embd/src/embd/engine/runtime.py:147`, `embd/src/embd/engine/runtime.py:202`).
- **Dimension guard:** first served width pinned; mismatch is a hard error (`embd/src/embd/engine/runtime.py:106-115`).
- **`kind`:** accepted and ignored by TEI (no query/document mode); operator prefixes still applied (`embd/src/embd/engine/runtime.py:133-140`). Measured query-vs-document cosine 1.0 on the baseline (`INFERENCE_ENGINE_BENCHMARKS.md` §4.2).
- **Empty strings:** TEI is skipped when any input is empty; ST handles it (TEI returns HTTP 400) (`embd/src/embd/engine/runtime.py:160-164`, `INFERENCE_ENGINE_BENCHMARKS.md` §4.2).
- **Truncation:** TEI `--auto-truncate` at the model max (512) for parity with ST (`docker-compose.yml:265-267`).

## 6. Tests and evidence

Summarized here; the full matrix is in `INFERENCE_TEST_RESULTS.md`.

- **Hermetic embd tests:** 9 new TEI routing tests in `embd/tests/test_tei_routing.py` plus 34 existing tests passed. The new file covers routing, `kind` no-op, prefix application, empty-string skip, dimension mismatch, sticky fallback, 4xx keeps TEI enabled, 429 mapping, and the explicit-`tei` non-compatible warning (`embd/tests/test_tei_routing.py:1-5`, `embd/tests/test_tei_routing.py:69-227`).
- **Backend contract suites:** 56 passed / 16 skipped in the build lane; 134 passed / 16 skipped across 8 files plus 32 failover tests in the tester lane.
- **Live spot-check:** 384 dimensions, unit norm, 41 ms.
- **Reviewer:** CHANGES_REQUIRED (2 Majors + 6 Minors) → all fixed → re-review APPROVED (9/9 findings, no regressions).

## 7. Qdrant and downstream compatibility

Because the model, revision, dimensions, normalization and vectors are unchanged, the Qdrant contract is untouched: collection naming `<kind>__<model_key>`, registry dimensions and metric, and the mandatory payload key set continue to hold (`backend/src/tollms/services/embedding_mappings/mapping.py:25-42`, `backend/src/tollms/services/kb/qdrant_store.py:31-33`, `backend/src/tollms/services/kb/qdrant_store.py:106-116`, `backend/src/tollms/models/embedding_models.py:88-98`). The backend `EmbdClient` contract is also unchanged (`backend/src/tollms/services/embeddings/client.py:118-124`).

## 8. Limitations

- Warm-only measurements; the ST baseline cold start was not measured.
- p99 is weak at the recorded sample sizes; shared-host noise affects small deltas.
- TEI/ST run over HTTP while ORT ran in-process, so transport semantics differ between some rows.
- Only `bge-small-en-v1.5` was benchmarked as TEI-compatible; other catalog models were not measured.
- Auto fallback is sticky until restart (`embd/src/embd/engine/runtime.py:172-181`).
- `EMBD_MAX_SEQUENCE_LENGTH` nuance: ST applies the override, TEI truncates at the model max (512) (`embd/src/embd/engine/runtime.py:76-84`, `docker-compose.yml:265-267`).
- TEI healthcheck `curl` availability inside the image is unverifiable offline.
- No GPU on the host.
- The embd image ships no pytest, so tests ran via ephemeral pytest in the container (documented limitation).

## 9. Status summary

| Claim | Status |
|---|---|
| TEI text routing with ST retention, shared semaphore, dimension guard, taxonomy | **IMPLEMENTED_AND_TESTED** |
| 3.3-16.3x lower latency than ST with identical vectors | **PERFORMANCE_IMPROVED** |
| Vector/retrieval parity with the previous engine | **VERIFIED** |
| Sticky fallback, single-model benchmarking, warm-only numbers | **ACCEPTED_LIMITATION** |

Status legend: `VERIFIED` = checked as fact; `IMPLEMENTED_AND_TESTED` = code exists and its tests pass; `PERFORMANCE_IMPROVED` / `NO_MEANINGFUL_IMPROVEMENT` = measured outcome; `BLOCKED_<reason>` = not achievable in this environment, reason named; `ACCEPTED_LIMITATION` = known and accepted.
