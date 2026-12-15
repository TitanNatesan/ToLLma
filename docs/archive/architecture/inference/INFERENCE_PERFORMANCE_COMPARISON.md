# Inference Performance Comparison

- **Date:** 2026-12-08
- **Mission:** ToLLma inference-engine migration
- **Lane:** migration-reports (`general`)
- **Scope:** before/after latency, throughput, quality and resources for the embedding and OCR engines
- **Method:** file reads only. **No shell commands were executed in this lane.** Every number is quoted from `INFERENCE_ENGINE_BENCHMARKS.md`, which records the mission's measured runs. Nothing was re-run or re-measured here.

## Section checklist

- [x] Methodology and source
- [x] Embedding before/after
- [x] Embedding alternatives (ORT fp32, int8)
- [x] Quality comparison
- [x] OCR before/after
- [x] CPU and memory summary
- [x] Interpretation and limitations
- [x] Status summary

## 1. Methodology and source

All values come from `INFERENCE_ENGINE_BENCHMARKS.md` (§1 methodology, §4 embedding, §5 OCR, §8 reproducibility pointers). Key properties of that measurement set:

- Same fixed fixtures for every engine, warm services only.
- 2 CPU / 2 GiB container caps except where a row says otherwise.
- CPU-only AMD Zen2 host with AVX2; ~4.3 GiB of 21 GiB RAM available; swap in use.
- Embedding harness: 2 warmups, then 20 singles, 3 × batch-32 and 20 requests at concurrency 2 per round, two rounds.
- Paired values are `run1`/`run2`.

## 2. Embedding before/after

Model: `bge-small-en-v1.5`, 384 dimensions. Before = ST/torch baseline; after = TEI `cpu-1.10.1`.

| Metric | Before (ST) | After (TEI) | Change |
|---|---|---|---|
| Singles p50 (ms) | 190.5 / 188.6 | 21.3 / 24.9 | **~8.9x / 7.6x faster** |
| Singles p95 (ms) | 1111 / 916 | 304 / 313 | lower (raw values; p95 is weak at this sample size) |
| Batch-32 p50 (ms) | 5013 / 4786 | 1270 / 1434 | **~3.9x / 3.3x faster** |
| Concurrency-2 p50 (ms) | 849 / 898 | 52 / 61 | **~16.3x / 14.7x faster** |
| Singles throughput (items/s) | 2.56 / 2.67 | 9.66 / 9.42 | higher |
| Image | 2.28 GB | 940 MB | smaller |
| Post-run RSS | 165.5 MiB | 269.1 MiB | higher |
| Startup | n/m | 0.75 s | not comparable (baseline cold start unmeasured) |

Summary: **8x singles / 4x batch-32 / 15x concurrency-2** (rounded), with identical vectors.

### Alternatives recorded

| Engine | Singles p50 | Batch-32 p50 | Conc-2 p50 | Startup | Verdict |
|---|---|---|---|---|---|
| ORT fp32 | 20.9 / 18.1 | 2162 / 1924 | 44.8 / 42.4 | 2.17 s | Parity singles, better conc-2, **worse batch-32** than TEI; in-process simplicity |
| ORT int8 | 14.7 / 13.3 | 1384 / 1335 | 32.3 / 30.5 | 2.17 s | **REJECTED** on quality |

## 3. Quality comparison

| Engine | recall@3 | precision@3 | nDCG@3 | Top-3 agreement | Cross-engine cosine |
|---|---|---|---|---|---|
| ST baseline | 0.9 | 0.3 | 0.7262 | reference | reference |
| TEI | 0.9 | 0.3 | 0.7262 | 10/10 | 1.0 (max diff ≤ 1.93e-7) |
| ORT fp32 | 0.9 | 0.3 | 0.7262 | 10/10 | 1.0 (max diff ≤ 1.93e-7) |
| ORT int8 | 0.8 | 0.2667 | 0.75 | 3/10 | min 0.9461 |

int8 is rejected despite its nDCG@3 because top-3 agreement is 3/10 and the minimum cosine is 0.9461.

## 4. OCR before/after

Per-page p50 in ms (`INFERENCE_ENGINE_BENCHMARKS.md` §5.1). Before = PaddleOCR t4; after = PaddleOCR t2.

| Fixture | Before (t4) | After (t2) | Change |
|---|---|---|---|
| clean | 1776 | 1086 / 899 | 37-49% lower |
| lowres | 1185 | 725 / 647 | lower |
| rotated15 | 2408 | 1514 / 1288 | lower |
| table | 3719 | 2270 / 2021 | lower |
| blank | failed | 236 / 185 | recorded as-is |
| corrupt | failed | failed | unchanged rejection |

CER/WER are identical between t4 and t2 (0.0 on the four text fixtures). RapidOCR 1.4.4 is 2.6-10x slower on the same fixtures and is rejected; MKLDNN crashes.

## 5. CPU and memory summary

| Item | Value |
|---|---|
| Host | 21 GiB RAM (~4.3 GiB available), swap in use; 8C/16T Ryzen 7 5700U |
| `embd` cap | 2g / 2cpu |
| `tei` cap | 2g / 2cpu |
| `ocr` cap | 2g / 2cpu |
| ST baseline RSS | 165.5 MiB |
| TEI RSS | 269.1 MiB |
| ORT fp32 memory | VmHWM 893 MB / cgroup peak 1504 MB |
| OCR t2 peak RSS | 775 MB (t4 working set: 239 MiB) |

CPU time is not separately profiled beyond these caps and latencies; both embedding engines ran under the same 2-CPU container limit.

## 6. Interpretation and limitations

Trustworthy: large deltas (embedding engine choice, OCR thread count, RapidOCR gap) and the exact-vector parity result.

Not trustworthy: small deltas between engines or runs, p99, and anything requiring cold-start comparison. The host was shared and RAM-constrained, ORT/OCR ran in-process while TEI/ST ran over HTTP, and only bge-small was benchmarked. See `INFERENCE_ENGINE_BENCHMARKS.md` §7 for the full per-lane limitation list.

## 7. Status summary

| Lane | Status |
|---|---|
| Embedding TEI vs ST | **PERFORMANCE_IMPROVED** |
| OCR threads=2 vs t4 | **PERFORMANCE_IMPROVED** |
| RapidOCR 1.4.4 | **NO_MEANINGFUL_IMPROVEMENT** |
| ORT int8 | **NO_MEANINGFUL_IMPROVEMENT** (rejected on quality; recorded as rejected, not adopted) |
| Warm-only, small-sample, shared-host caveats | **ACCEPTED_LIMITATION** |

Status legend: `VERIFIED` = checked as fact; `IMPLEMENTED_AND_TESTED` = code exists and its tests pass; `PERFORMANCE_IMPROVED` / `NO_MEANINGFUL_IMPROVEMENT` = measured outcome; `BLOCKED_<reason>` = not achievable in this environment, reason named; `ACCEPTED_LIMITATION` = known and accepted.
