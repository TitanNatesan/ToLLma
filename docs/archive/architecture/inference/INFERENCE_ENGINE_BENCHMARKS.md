# Inference Engine Benchmarks

- **Date:** 2026-12-08
- **Mission:** ToLLma inference-engine migration
- **Lane:** benchmarks-documentation (`general`)
- **Scope:** embedding engine (`bge-small-en-v1.5`, 384d) and OCR engine (`pp-ocrv5-mobile`) candidates
- **Mode:** documentation only. **No shell commands were run in this lane**; only file reads/writes were used. Every number below is a recorded measurement from the mission's benchmark harnesses, quoted as measured and not re-run here.

## Section checklist

- [x] Methodology (§1)
- [x] Hardware and environment (§2)
- [x] Dataset provenance (§3)
- [x] Embedding latency, throughput and resources (§4)
- [x] Embedding quality and cross-engine parity (§4.2)
- [x] OCR per-fixture latency and resources (§5)
- [x] OCR tuning and verdicts (§5.3)
- [x] Selection decision (§6)
- [x] Limitations per lane (§7)
- [x] Reproducibility pointers (§8)
- [x] Completeness checklist for this document (§9)

## 1. Methodology

- **Fixtures:** the same fixed fixtures for every engine, kept under `/tmp/inference-bench`.
- **Resource caps:** 2 CPU / 2 GiB container caps, except where a row notes otherwise. Thread-count variants are labelled per row (`t4`, `t2`, `2cpu`).
- **Measurements:** warm only (services already loaded and exercised).
- **Host:** CPU-only AMD Zen2 with AVX2 (§2).
- **Units:** latencies in milliseconds (p50 unless labelled p95); throughput in items/s or pages/s.
- **Run pairs:** a cell with two values is two repeated runs of the same configuration (`run1`/`run2`), as explicitly labelled for the OCR `t2` row.
- **Embedding harness** (`/tmp/inference-bench/harness/emb_bench.py`): 2 warmups, then per round 20 single requests, 3 × batch-32 requests, and 20 requests at concurrency 2; two rounds; edge-case and repeatability checks; server-reported dimensions/usage recorded.
- **OCR harness** (`/tmp/inference-bench/harness/ocr_bench.py`): 1 warmup (clean) + 5 repeats × 6 fixtures; latency percentiles, page latency, CER/WER against ground truth (Levenshtein, normalized).
- **Quality harness** (`/tmp/inference-bench/harness/quality_eval.py`): retrieval over a 20-passage corpus with 10 queries, binary relevance; recall@3, precision@3, nDCG@3, plus cosine and dimension consistency across engines.

## 2. Hardware and environment

| Item | Recorded value |
|---|---|
| CPU | AMD Ryzen 7 5700U, 8C/16T, Zen2, AVX2 (no AVX-512, no VNNI) |
| GPU | None: no NVIDIA GPU, and no Docker GPU passthrough (runc only) |
| RAM | 21 GiB total; ~4.3 GiB available during the benches; swap in use |
| Disk | 152 G free |

> The sibling migration audit (`INFERENCE_ENGINE_MIGRATION_AUDIT.md` §10) records older documents claiming 13.8 GB and marks current RAM unknown from files; the values above are what the bench host reported at measurement time.

## 3. Dataset provenance

All fixtures are **self-authored synthetic** data, with **no sensitive data**: embedding inputs (short, long, max-length, code, multilingual, repeats, adversarial and whitespace-only cases), a mixed batch-32 set, six OCR images (`clean`, `lowres`, `rotated15`, `table`, `blank`, `corrupt`) with ground truth, and a small retrieval corpus/queries set. Artifacts live under `/tmp/inference-bench` (§8).

## 4. Embedding lane

Model: `bge-small-en-v1.5`, 384 dimensions. Engines: the current ST/torch baseline, TEI `cpu-1.10.1` over HTTP, and ONNX Runtime `fp32`/`int8` in-process.

### 4.1 Latency, throughput and resources

| Engine | singles p50 | singles p95 | batch32 p50 | conc2 p50 | items/s (singles) | Image | RSS | Startup |
|---|---|---|---|---|---|---|---|---|
| ST/torch baseline | 190.5 / 188.6 | 1111 / 916 | 5013 / 4786 | 849 / 898 | 2.56 / 2.67 | 2.28 GB | 165.5 MiB | n/m |
| TEI cpu-1.10.1 | 21.3 / 24.9 | 304 / 313 | 1270 / 1434 | 52 / 61 | 9.66 / 9.42 | 940 MB | 269.1 MiB | 0.75 s |
| ORT fp32 | 20.9 / 18.1 | 319 / 303 | 2162 / 1924 | 44.8 / 42.4 | 9.53 / 10.24 | n/a (in-process) | VmHWM 893 MB / cgroup peak 1504 MB | 2.17 s |
| ORT int8 | 14.7 / 13.3 | 288 / 262 | 1384 / 1335 | 32.3 / 30.5 | 10.74 / 11.98 | n/a (in-process) | same as fp32 | same as fp32 |

Legend: latency columns are ms; `p95` is for singles; `items/s` is single-request throughput. Paired values are run1/run2. `Image` is container image size; `RSS` is the post-run working set for the HTTP engines and `VmHWM`/cgroup peak for the in-process ORT engines; `Startup` is service startup time. `n/m` = not measured; `n/a` = not applicable.

### 4.2 Quality and cross-engine parity

| Engine | recall@3 | precision@3 | nDCG@3 | Top-3 agreement vs baseline | Cross-engine cosine | Recorded verdict |
|---|---|---|---|---|---|---|
| ST/torch baseline | 0.9 | 0.3 | 0.7262 | reference | reference | baseline |
| TEI cpu-1.10.1 | 0.9 | 0.3 | 0.7262 | 10/10 | 1.0 (max diff ≤ 1.93e-7) | parity |
| ORT fp32 | 0.9 | 0.3 | 0.7262 | 10/10 | 1.0 (max diff ≤ 1.93e-7) | parity |
| ORT int8 | 0.8 | 0.2667 | 0.75 | 3/10 | min 0.9461 | **REJECTED** |

Notes, all as recorded:

- **Repeatability:** identical input twice gives identical output for every engine.
- **`kind` parameter:** TEI exposes no `kind` parameter, so kind sensitivity is n/a there. On the baseline, `kind=query` vs `kind=document` for the same text gives cosine 1.0 (no instruction prefix is applied).
- **Empty string:** TEI returns HTTP 400; the baseline returns HTTP 200.
- **int8:** although its nDCG@3 (0.75) is above the baseline, top-3 agreement is 3/10 and the minimum cosine is 0.9461; the recorded verdict is REJECTED.

### 4.3 Selection for embedding

**Decision: migrate to TEI `cpu-1.10.1`.**

- **Batch-heavy serving wins:** versus the baseline, TEI is ~8.9x/7.6x faster on singles, ~3.9x/3.3x on batch-32, and ~16.3x/14.7x at concurrency 2 (run1/run2, ratios derived from §4.1).
- **Identical vectors:** cosine 1.0 (max diff ≤ 1.93e-7) and top-3 agreement 10/10.
- **ORT fp32 is the documented alternative:** parity singles, better concurrency-2 latency, and simpler operations (in-process, no HTTP server), at the cost of slower batch-32 and a 2.17 s startup.
- **ORT int8 rejected** on quality (§4.2).

## 5. OCR lane

Model: `pp-ocrv5-mobile`. Engines: the current PaddleOCR baseline and thread/backend variants, plus RapidOCR `1.4.4`.

### 5.1 Per-page latency (p50 ms) and resources

CER/WER are 0.0 on the text fixtures (`clean`, `lowres`, `rotated15`, `table`).

| Engine | clean | lowres | rotated15 | table | blank | corrupt | RSS |
|---|---|---|---|---|---|---|---|
| PaddleOCR baseline (t4) | 1776 | 1185 | 2408 | 3719 | failed | failed | 239 MiB wset |
| RapidOCR 1.4.4 (2cpu) | 11805 | 11798 | 7292 | 9609 | ok-empty | LoadImageError | 320 MiB wset / 606 MB peak |
| PaddleOCR t2 run1/run2 | 1086 / 899 | 725 / 647 | 1514 / 1288 | 2270 / 2021 | 236 / 185 | failed | 775 MB peak |
| PaddleOCR MKLDNN=true | CRASH (oneDNN kernel gap) both t2/t4 | n/a | n/a | n/a | n/a | n/a | n/a |

Legend: `failed` = the extract request failed; `ok-empty` = success with empty text; `LoadImageError` = the corrupt fixture was rejected by the decoder; `wset` = working set, `peak` = peak memory. Paired values are run1/run2.

### 5.2 Recorded operational metrics

- **RapidOCR:** image 565 MB vs PaddleOCR's 2.3 GB; startup 1.15-1.69 s.
- **PaddleOCR t2:** 775 MB peak RSS (vs 239 MiB working set for the t4 baseline).
- **RapidOCR:** 320 MiB working set / 606 MB peak.

### 5.3 Verdicts

- **RapidOCR 1.4.4:** `NO_MEANINGFUL_IMPROVEMENT` - 2.6-10x slower and worse fidelity, despite the much smaller image.
- **OCR thread tuning:** `PERFORMANCE_IMPROVED` with `threads=2` - 37-49% lower p50 than t4, and it is an environment-only change.
- **MKLDNN=true:** crashes with a oneDNN kernel gap at both t2 and t4, so it must remain disabled.

### 5.4 Selection for OCR

**Decision: retain PaddleOCR with `OCR_CPU_THREADS=2`; `OCR_ENABLE_MKLDNN` must remain false.** The PDF path is unchanged (rasterization stays in the backend with pypdfium2).

## 6. Selection summary

| Lane | Decision | Deciding evidence |
|---|---|---|
| Embedding | TEI `cpu-1.10.1` | Identical vectors and 3.3-16.3x lower latency than baseline (§4) |
| Embedding (alternative) | ORT fp32 | Parity singles, better concurrency-2 latency, simpler in-process operations |
| Embedding (rejected) | ORT int8 | Top-3 agreement 3/10, min cosine 0.9461 |
| OCR | PaddleOCR, `OCR_CPU_THREADS=2`, MKLDNN false | 37-49% lower p50 at t2; MKLDNN crashes; RapidOCR 2.6-10x slower |
| OCR (rejected) | RapidOCR 1.4.4 | `NO_MEANINGFUL_IMPROVEMENT` |
| PDF | Unchanged (backend pypdfium2) | Out of the engine swap |

## 7. Limitations

### Embedding lane

- **Warm-only:** all numbers are warm. The baseline's cold start was not measured (`Startup` = `n/m`), so startup is only comparable between TEI (0.75 s) and ORT (2.17 s).
- **Small samples:** 20 singles per round and n=5 repeats for some checks; p50/p95 are usable sanity checks, p99 is weak at these sample sizes.
- **Shared-host noise:** the host had ~4.3 GiB available of 21 GiB with swap in use and other workloads, so small deltas between engines or runs are not trustworthy.
- **In-process vs HTTP:** ORT runs in-process while TEI and the ST baseline run as HTTP services, so transport and server concurrency semantics are included only for the HTTP engines; batch/concurrency behavior is not directly comparable.
- **One model only:** only `bge-small-en-v1.5` (384d) was benchmarked; the other catalog models were not measured.
- **`kind` semantics:** TEI has no `kind` parameter, so kind sensitivity could only be measured on the baseline (cosine 1.0 query-vs-document).
- **Small quality set:** 10 queries over 20 passages; the quality metrics are directional, not statistically strong.

### OCR lane

- **Warm-only:** all per-page numbers are warm, on the same shared host.
- **Small samples:** 5 repeats per fixture; p50 is the only reported statistic and p99 is weak.
- **Run-to-run spread:** the t2 row varies between runs (e.g. clean 1086 vs 899 ms), so only large deltas (such as the 37-49% thread-count improvement or the 2.6-10x RapidOCR gap) should be trusted.
- **Not iso-threaded:** the baseline ran t4, RapidOCR 2cpu, and the tuned run t2; the t2-vs-RapidOCR comparison is the fair one.
- **MKLDNN crash:** the MKLDNN result is a kernel-gap crash, not a performance measurement.
- **In-process OCR engines:** no HTTP transport overhead is included in the OCR numbers.
- **Fidelity verdict:** CER/WER were 0.0 on the text fixtures; the "worse fidelity" qualifier in the RapidOCR verdict is quoted verbatim from the bench records.
- **PDF path not benchmarked:** backend pypdfium2 rasterization is unchanged and was not part of these measurements.
- **Partial resource records:** image size and startup were recorded only for the engines listed in §5.2; the rest are unknown.

## 8. Reproducibility pointers

- **Canonical workspace:** `/tmp/inference-bench` inside the `platform-workspace` container (host `/tmp` is not mounted into it). The host directory `/tmp/inference-bench` mirrors the reusable parts (harnesses, ground truth, baseline result JSONs, README).
- **Harnesses:** `harness/emb_bench.py`, `harness/ocr_bench.py`, `harness/quality_eval.py`; engine-specific runners `tei/emb_bench_tei.py`, `tei/quality_eval_tei.py`, `ort/bench_ort.py`, `ocr-tuning/bench.py`, `rapidocr/bench_rapidocr.py`.
- **Recorded results:** `baseline/emb_results.json`, `baseline/quality_results.json`, `baseline/ocr_results.json`, `tei/emb_results_tei.json`, `tei/quality_results_tei.json`, `ort/bench_ort_results.json`, `ocr-tuning/results/*.json`, `rapidocr/results.json`.
- **Cross-engine vectors:** `tei/cross_engine.json`, `ort/cross_engine_torch.json`, `tei/cross_engine.py`, `ort/torch_ref.py`.
- **Re-run pattern** (from `/tmp/inference-bench/README.md`):

  ```
  docker compose exec -T platform-workspace python - <<'EOF'
  import runpy
  runpy.run_path("/tmp/inference-bench/harness/emb_bench.py", run_name="__main__")
  EOF
  ```

- **Environment:** tokens come from the container environment (`INTERNAL_EMBED_TOKEN`, `INTERNAL_OCR_TOKEN`) and are never printed; services are reachable only on the compose network (`embd:8002`, `ocr:8003`).

## 9. Completeness checklist for this document

- [x] Embedding table: 4 engine configurations with singles p50/p95, batch32, conc2, items/s, image, RSS, startup
- [x] Embedding quality: recall/precision/nDCG, top-3 agreement, cross-engine cosine, int8 rejection
- [x] Embedding behavior notes: repeatability, `kind`, empty-string status codes
- [x] OCR table: 6 fixtures × 4 engine configurations with failure statuses and RSS
- [x] OCR verdicts: RapidOCR, thread tuning, MKLDNN crash
- [x] Hardware and environment recorded
- [x] Selection recorded for embedding, OCR and the PDF path
- [x] Methodology, dataset provenance, per-lane limitations, and reproducibility pointers
- [x] Sibling audit document left untouched

---

**Report:** `docs/architecture/inference/INFERENCE_ENGINE_BENCHMARKS.md` created. **No shell commands were run in this lane.**
