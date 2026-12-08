# OCR Migration Report

- **Date:** 2026-12-08
- **Mission:** ToLLma inference-engine migration
- **Lane:** migration-reports (`general`)
- **Scope:** `ocr` engine selection and tuning; PDF path boundary
- **Method:** file reads only. **No shell commands were executed in this lane.** Latency and resource numbers are quoted from `INFERENCE_ENGINE_BENCHMARKS.md` (recorded measurements); contracts from `INFERENCE_ENGINE_MIGRATION_AUDIT.md` and the cited code.

## Section checklist

- [x] Scope and outcome
- [x] Retained stack and model identity
- [x] The only change (`OCR_CPU_THREADS=2`)
- [x] Tuning evidence
- [x] Candidates and verdicts
- [x] MKLDNN must remain false
- [x] PDF path unchanged
- [x] Resources
- [x] Tests
- [x] Limitations
- [x] Status summary

## 1. Scope and outcome

**The OCR engine was evaluated and retained.** No engine swap happened: PaddleOCR 3.7.0 with PP-OCRv5 mobile det+rec stays, and the only migration change is `OCR_CPU_THREADS=2` (environment in compose). RapidOCR was evaluated and rejected; MKLDNN is blocked by a CPU kernel gap.

## 2. Retained stack and model identity

| Field | Value | Source |
|---|---|---|
| Engine | PaddleOCR 3.7.0 (PaddlePaddle 3.3.1, PaddleX 3.7.2) | audit §4.2 from `ocr/requirements.txt` |
| Bundle | `pp-ocrv5-mobile` | `ocr/src/ocr/engine/adapters.py:300-303` |
| Detector | `PP-OCRv5_mobile_det` | `ocr/src/ocr/engine/adapters.py:301` |
| Recognizer | `PP-OCRv5_mobile_rec` | `ocr/src/ocr/engine/adapters.py:302` |
| Cache | `OCR_MODEL_CACHE` → `PADDLE_PDX_CACHE_HOME` | `ocr/src/ocr/engine/adapters.py:383-388`, `docker-compose.yml:295` |
| Service | FastAPI on 8003, Bearer `INTERNAL_OCR_TOKEN`, internal-only | `ocr/src/ocr/api/router.py:23-46`, `docker-compose.yml:278-307` |

Unknown bundles and model mismatches fail closed; the service never silently substitutes OCR models (`ocr/src/ocr/engine/adapters.py:413-417`, `ocr/src/ocr/engine/adapters.py:498-501`).

## 3. The only change: `OCR_CPU_THREADS=2`

- Compose sets `OCR_CPU_THREADS: "2"` (`docker-compose.yml:296-298`).
- The code default stays 4 when unset (`ocr/src/ocr/engine/adapters.py:438-439`), so this is an environment change, not an engine change.
- The container remains capped at 2 CPUs (`docker-compose.yml:289-290`), so 2 threads matches the quota.

## 4. Tuning evidence

Per-page p50 in ms; paired t2 values are run1/run2 (`INFERENCE_ENGINE_BENCHMARKS.md` §5.1).

| Fixture | PaddleOCR t4 (baseline) | PaddleOCR t2 | t2 vs t4 |
|---|---|---|---|
| clean | 1776 | 1086 / 899 | ~39% / ~49% lower |
| lowres | 1185 | 725 / 647 | ~39% / ~45% lower |
| rotated15 | 2408 | 1514 / 1288 | ~37% / ~47% lower |
| table | 3719 | 2270 / 2021 | ~39% / ~46% lower |
| blank | failed | 236 / 185 | recorded as-is |
| corrupt | failed | failed | unchanged rejection |

- **Verdict:** `PERFORMANCE_IMPROVED` with `threads=2`; 37-49% lower p50 than t4.
- **Accuracy:** CER/WER are identical between configurations (0.0 on the four text fixtures), so the speedup costs no fidelity (`INFERENCE_ENGINE_BENCHMARKS.md` §5.1, §5.3).

## 5. Candidates and verdicts

| Candidate | Verdict | Evidence |
|---|---|---|
| **PaddleOCR PP-OCRv5 mobile, t2** | **RETAINED / PERFORMANCE_IMPROVED** | 37-49% lower p50, identical CER/WER. |
| RapidOCR 1.4.4 | **REJECTED / NO_MEANINGFUL_IMPROVEMENT** | 2.6-10x slower per page (e.g. clean 11805 ms vs 1776 ms), worse fidelity, higher memory (320 MiB wset / 606 MB peak). It wins only on image size (565 MB vs 2.3 GB) and startup (1.15-1.69 s). |
| MKLDNN=true | **REJECTED / BLOCKED_CPU_KERNEL_GAP** | Crashes at both t2 and t4 (oneDNN `ConvertPirAttribute2RuntimeAttribute` unsupported). |
| PaddleOCR ONNX/HPI | Considered, not adopted | Still requires the Paddle runtime; extra capabilities are out of scope. |
| Triton | Not recommended | CUDA-based NGC image for a 33M-parameter model; no GPU on the host. |
| VLM OCR | Not viable | 4.3 GiB available RAM is insufficient. |

## 6. MKLDNN must remain false

`OCR_ENABLE_MKLDNN` defaults to false and `enable_mkldnn` resolves false (`ocr/src/ocr/engine/adapters.py:433-437`). The benchmark records a **crash** from the oneDNN kernel gap, so this is a correctness block, not a performance result. The compose comment saying oneDNN "was slower for this workload" (`docker-compose.yml:296-297`) is superseded by the crash record: **benchmark evidence wins**, and MKLDNN stays off on this CPU.

## 7. PDF path unchanged

The backend rasterizes PDFs with pypdfium2 at 150 dpi, with a 50-page cap, 30 s/page and a 120 s total deadline (`backend/src/tollms/services/kb/raster.py:15-19`, `backend/src/tollms/services/kb/raster.py:33-40`, `backend/src/tollms/services/kb/raster.py:143-155`, `backend/src/tollms/services/kb/raster.py:205`). The OCR service consumes page images only, sent in one call per document (`INFERENCE_ENGINE_MIGRATION_AUDIT.md` §6). No OCR-engine change touches this path.

## 8. Resources

- PaddleOCR t2: **775 MB peak RSS** (t4 baseline: 239 MiB working set) (`INFERENCE_ENGINE_BENCHMARKS.md` §5.2).
- Container cap: 2g / 2cpu (`docker-compose.yml:289-290`) — the measured peak fits the cap.
- RapidOCR for comparison: 320 MiB working set / 606 MB peak, 565 MB image.

## 9. Tests

- `ocr` container recreated with `OCR_CPU_THREADS=2` and reported **healthy** (readiness gate passed).
- Readiness requires warmup success **and** `OCR_CAPABILITY_CONFIRMED=true` (`ocr/src/ocr/engine/defaults.py:23-37`).
- Full test matrix: `INFERENCE_TEST_RESULTS.md`.

## 10. Limitations

- Warm-only measurements, 5 repeats per fixture; p50 only, p99 weak.
- Run-to-run spread (e.g. clean 1086 vs 899 ms) means only large deltas are trustworthy.
- Not iso-threaded across engines: the fair comparison is t2 PaddleOCR vs RapidOCR at 2cpu.
- MKLDNN result is a crash, not a performance measurement.
- OCR harness numbers are in-process; no HTTP transport overhead included.
- PDF rasterization path is unbenchmarked here.
- Partial resource records: image size/startup recorded only for the engines listed in the benchmarks §5.2.

## 11. Status summary

| Claim | Status |
|---|---|
| PaddleOCR retained with `OCR_CPU_THREADS=2` | **PERFORMANCE_IMPROVED** |
| RapidOCR 1.4.4 | **NO_MEANINGFUL_IMPROVEMENT** (rejected) |
| MKLDNN on this CPU | **BLOCKED_CPU_KERNEL_GAP** |
| Triton | **BLOCKED_NO_GPU_HARDWARE** |
| VLM OCR | **BLOCKED_MEMORY_BUDGET** |
| OCR container healthy with threads=2 | **VERIFIED** |
| Warm-only / small-sample / PDF-unbenchmarked evidence | **ACCEPTED_LIMITATION** |

Status legend: `VERIFIED` = checked as fact; `IMPLEMENTED_AND_TESTED` = code exists and its tests pass; `PERFORMANCE_IMPROVED` / `NO_MEANINGFUL_IMPROVEMENT` = measured outcome; `BLOCKED_<reason>` = not achievable in this environment, reason named; `ACCEPTED_LIMITATION` = known and accepted.
