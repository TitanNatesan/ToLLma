# Final Performance Report (PT-03)

- **Lane**: PT-03 performance closeout
- **Repo / branch**: `/home/ond/Projects/ToLLms`, `rust-dev`
- **Date**: 2026-12-09
- **Mode**: documentation synthesis only. **No new measurements were taken for this report.** Every before/after number is quoted from a recorded source and carries its path.
- **Companion**: `docs/quality/performance/PERFORMANCE_BASELINE.md` (consolidated baselines and re-measurement commands).

Evidence rules used here:

- **MEASURED** - a recorded before/after pair exists in a source document.
- **UNVERIFIED** - a before/after claim was requested but **no source in `docs/`, `.opencode/memory.md` or the working tree records it**. It is listed, not cited as fact, and must not be used in external claims.
- **IMPLEMENTED, NOT MEASURED** - the change is recorded as done, but no latency/throughput number exists.
- **VERIFIED, NO LATENCY** - correctness/query-count verified, but no performance number recorded.

---

## 1. Master before/after table

| # | Optimization | Before | After | Delta | Status | Evidence |
|---|---|---|---|---|---|---|
| 1 | Embedding text path: ST/torch → TEI `cpu-1.10.1` | singles p50 190.5 / 188.6 ms; batch-32 5013 / 4786 ms; conc-2 849 / 898 ms | 21.3 / 24.9 ms; 1270 / 1434 ms; 52 / 61 ms | **~8x singles, ~4x batch-32, ~15x conc-2** (rounded; 8.9x/7.6x, 3.9x/3.3x, 16.3x/14.7x exact) | **MEASURED** | `docs/architecture/inference/INFERENCE_ENGINE_BENCHMARKS.md` §4.1; `INFERENCE_PERFORMANCE_COMPARISON.md` §2 |
| 2 | Embedding quality parity | ST reference | TEI identical | cosine 1.0 (max diff ≤ 1.93e-7), top-3 10/10, same recall/precision/nDCG | **MEASURED** | `INFERENCE_ENGINE_BENCHMARKS.md` §4.2 |
| 3 | OCR thread count: t4 → t2 | clean 1776 ms p50 | clean 1086 / 899 ms | **37-49% lower p50**; lower on every fixture; CER/WER identical | **MEASURED** | `INFERENCE_ENGINE_BENCHMARKS.md` §5.1, §5.3; `INFERENCE_PERFORMANCE_COMPARISON.md` §4 |
| 4 | Internal transport: shared per-loop HTTP client + single bridge loop | guardrail-eval p50 21.1 ms | guardrail-eval p50 13.4 ms | **-7.7 ms p50** (derived); "seams 50/50" (quoted verbatim) | **MEASURED** | `docs/quality/REQUIREMENT_TRACKER.md:210` (BE-12) |
| 5 | Sync seam thread hop | 24.6 ms | 14.4 ms | requested claim | **UNVERIFIED** | No source records these numbers (see §3.3) |
| 6 | Repository lookup N+1 | 159 ms | 28 ms | requested claim | **UNVERIFIED** | No source records this pair (see §3.4) |
| 7 | Money-path batching: Valkey pipelines, Postgres aggregate, atomic `getdel` | 8-12 Valkey RTTs; 3 ledger SUMs | 3 RTTs; 1 aggregate; atomic pop | no latency number recorded | **IMPLEMENTED, NOT MEASURED** | `.opencode/memory.md:5686`; regression suite `REQUIREMENT_TRACKER.md:198` (BE-01) |
| 8 | Exports N+1 (PERF-01 / DB-08) | per-conversation query | single `IN` query | query-count tests 4/4 (constant 1 IN) | **VERIFIED, NO LATENCY** | `REQUIREMENT_TRACKER.md:70` |
| 9 | Hot decrypt cache (PERF-02) | decrypt per row | 120 s TTL cache + invalidation | tests 10/10 | **VERIFIED, NO LATENCY** | `REQUIREMENT_TRACKER.md:104` |
| 10 | `agent_runs(agent_id)` index (PERF-03) | no index | single-column index | test 3/3 | **VERIFIED, NO LATENCY** | `REQUIREMENT_TRACKER.md:136` |
| 11 | Frontend re-render work (FE-05/06/07) | whole-store subscriptions, per-delta markdown parse, O(messages×keys) fan-out | narrow selectors, memoized markdown, combined queries | no timing recorded | **VERIFIED, NO LATENCY** | `REQUIREMENT_TRACKER.md:243-245` |

---

## 2. Inference (embedding and OCR)

Source measurements: `docs/architecture/inference/INFERENCE_ENGINE_BENCHMARKS.md`; consolidation: `docs/architecture/inference/INFERENCE_PERFORMANCE_COMPARISON.md`. Warm services only, fixed fixtures, 2 CPU / 2 GiB caps, shared AMD Zen2 host (see limitations in §7).

### 2.1 Embedding - TEI vs ST

| Metric | ST baseline (run1/run2) | TEI (run1/run2) | Change |
|---|---|---|---|
| Singles p50 | 190.5 / 188.6 ms | 21.3 / 24.9 ms | ~8.9x / 7.6x faster |
| Singles p95 | 1111 / 916 ms | 304 / 313 ms | lower (p95 weak at this n) |
| Batch-32 p50 | 5013 / 4786 ms | 1270 / 1434 ms | ~3.9x / 3.3x faster |
| Conc-2 p50 | 849 / 898 ms | 52 / 61 ms | ~16.3x / 14.7x faster |
| Singles throughput | 2.56 / 2.67 items/s | 9.66 / 9.42 items/s | higher |
| Image | 2.28 GB | 940 MB | smaller |
| Post-run RSS | 165.5 MiB | 269.1 MiB | **higher** |
| Startup | n/m | 0.75 s | not comparable (baseline cold start unmeasured) |

Trade-off recorded, not hidden: latency and image size improve, but post-run RSS rises from 165.5 MiB to 269.1 MiB. Quality is identical (cosine 1.0, max diff ≤ 1.93e-7, top-3 agreement 10/10, same recall/precision/nDCG) - `INFERENCE_ENGINE_BENCHMARKS.md` §4.2.

Rejected alternatives recorded in the same source: ORT int8 (better latency, but recall 0.9→0.8, top-3 agreement 3/10, min cosine 0.9461 - REJECTED on quality); ORT fp32 (parity singles, better conc-2, worse batch-32).

### 2.2 OCR - threads=2

| Fixture | t4 p50 ms | t2 run1/run2 ms |
|---|---|---|
| clean | 1776 | 1086 / 899 |
| lowres | 1185 | 725 / 647 |
| rotated15 | 2408 | 1514 / 1288 |
| table | 3719 | 2270 / 2021 |
| blank | failed | 236 / 185 |
| corrupt | failed | failed |

Summary: 37-49% lower p50 on clean and lower on every fixture, with identical CER/WER (0.0 on the four text fixtures) - `INFERENCE_PERFORMANCE_COMPARISON.md` §4. Trade-off: t2 peak RSS 775 MB vs the t4 239 MiB working set (`INFERENCE_ENGINE_BENCHMARKS.md` §5.1). RapidOCR was rejected (2.6-10x slower), MKLDNN crashes (oneDNN kernel gap).

---

## 3. Backend

### 3.1 Internal transport (BE-12) - MEASURED

`REQUIREMENT_TRACKER.md:210` records: shared per-loop pooled httpx client (keep-alive 4 s < uvicorn 5 s), single shared bridge loop replacing thread-per-call, version-safe timeout catch, fallback client cleanup, documented ceilings; **measured guardrail-eval p50 21.1→13.4 ms, seams 50/50**; reviewer APPROVED.

- The improvement is **-7.7 ms p50** on guardrail-eval (derived from the quoted pair).
- "seams 50/50" is quoted verbatim; the tracker does not define it.
- Context from PT-01 (`MICROSERVICE_PERFORMANCE_REPORT.md` §B.2): with a shared keep-alive client, guardrail-eval had measured 12.54 ms p50 / 52.02 ms p95. The BE-12 harness is not documented in the tracker, so the two runs are not directly comparable.

### 3.2 Thread hop removal - MEASURED (as part of BE-12)

The same entry records "single shared bridge loop replacing thread-per-call". No separate latency figure was recorded for this sub-change beyond the combined 21.1→13.4 ms.

### 3.3 Sync seam 24.6 → 14.4 ms - UNVERIFIED

Searched: `docs/` (all Markdown), `.opencode/memory.md`, `backend/`, `rust/`, `frontend/src/`. No document records this pair. The only seam measurement on record is BE-12's "seams 50/50" (`REQUIREMENT_TRACKER.md:210`). **Do not cite 24.6→14.4 as measured.** If it came from an ephemeral session log, it is not reproducible from the repository.

### 3.4 Repository lookup N+1 159 → 28 ms - UNVERIFIED

Searched the same locations. No document records this pair. Two near-misses that are **not** the same claim:

- The only "159" in memory is an analytics endpoint measurement: **159-245 ms** on the dev dataset, <300 ms target (`.opencode/memory.md:2047`) - unrelated to a repository lookup.
- The performance mission recorded the `model_repository` full-table-scan baseline (4253 seq scans, 41.7M rows read; `.opencode/memory.md:5682`) and implemented "resolve-once memo" in `services/model_repository/lookup.py` (`.opencode/memory.md:5686`), but tests were deferred (`.opencode/memory.md:5694`) and **no measured delta was recorded**. The worktree still carries uncommitted changes to the repository API files (`backend/src/tollms/api/repository/internal.py`, `service.py`).

Conclusion: the 159→28 claim has no evidence in the repository and is marked UNVERIFIED. The related, *verified* N+1 fix is the exports N+1 (PERF-01/DB-08): single `IN` query helper at both call sites, query-count tests 4/4 constant 1 IN, reviewer APPROVED (`REQUIREMENT_TRACKER.md:70`) - with no latency number.

### 3.5 Money-path batch changes - IMPLEMENTED, NOT MEASURED

Recorded in `.opencode/memory.md:5686` (2026-12-03 mission): Valkey batch pipelines 8-12→3 RTTs + sleep removal; combined Postgres aggregate 3→1; `getdel` atomic pop. Later, BE-01 closed the regression gate: final full suite 2930 passed / 98 skipped / 0 failed (23m08s), `alembic check` clean, and both initial failure classes were test-suite defects fixed in tests only (`REQUIREMENT_TRACKER.md:198`). No before/after latency was ever recorded for these changes - correctness is green, speedup is unquantified.

---

## 4. Microservice matrix summary (PT-01)

Source: `docs/quality/performance/MICROSERVICE_PERFORMANCE_REPORT.md` §C, §D.

### 4.1 Top costs, in order of measured impact

| Rank | Cost | Measured evidence |
|---|---|---|
| 1 | New `httpx.AsyncClient` per internal call (new pool/TCP connection each time) | p50 roughly doubles vs shared client: spend-snapshot 47.4 vs 21.7 ms; model-entry 48.6 vs 25.4 ms; key-context 39.7 vs 16.8 ms (PT-01 §B.2) |
| 2 | Thread + fresh event loop per sync seam call under an async request | not separately measured; PT-01 §C.3 |
| 3 | Model-entry resolved 2-3x per chat request; `POST /model-entry` resolves twice internally | 5 SQL vs 2 for the GET (PT-01 §B.2, §C.1) |
| 4 | Sync SQLAlchemy in `async def` handlers on a single uvicorn loop | spend-snapshot 2 SQL = 13.9 ms p50 on-loop; guardrail-eval is async with a sync Session (PT-01 §C.3) |
| 5 | Serial terminal writes in the response path (guardrail post, request log, prompt log, API log) | PT-01 §C.2 |
| 6 | Guardrail pre on the critical path, worst case n policies x 5 s laya timeout | PT-01 §C.4 |

### 4.2 Proposal status (PT-01 Part D)

| # | Proposal | Status | Basis |
|---|---|---|---|
| 1 | One long-lived HTTP client per process/loop | **FIXED** | BE-12 (`REQUIREMENT_TRACKER.md:210`); the PT-01 tracker row also records "top cost per-call HTTP clients (fixed)" (`REQUIREMENT_TRACKER.md:272`) |
| 2 | Remove thread + fresh loop hop | **FIXED (per tracker)** | "single shared bridge loop replacing thread-per-call" (`REQUIREMENT_TRACKER.md:210`) |
| 3 | Resolve model-entry once per request | **OPEN** | No verified fix in docs; the worktree memo is unverified (§3.4) |
| 4 | Collapse duplicate resolution inside `POST /model-entry` | **OPEN** | 5 SQL vs 2 measured (PT-01 §B.2); no fix recorded |
| 5 | Move/batch independent terminal writes | **OPEN** | No batching recorded in the tracker |
| 6 | Cache compiled key-context in the gateway | **OPEN** | No fix recorded |
| 7 | Bound guardrail pre latency (per-stage budget) | **OPEN** | laya 5 s per policy remains (PT-01 §C.4) |
| 8 | Idle read timeout on the streaming client | **OPEN** | BE-12 residual: "streaming HTTP-cut client still `timeout=None` (`provider_runtime.py:200`)" (`REQUIREMENT_TRACKER.md:210`) |
| 9 | Ledger dedupe via unique index + `ON CONFLICT` | **OPEN** | No fix recorded |
| 10 | Reuse sidecar connections (embd/ocr/laya/qdrant) | **OPEN** | No fix recorded |

---

## 5. Stress and endurance (PT-02)

Source: `docs/quality/performance/STRESS_TEST_RESULTS.md` (read-only internal endpoints, shared keep-alive client, bounded c≤8).

- **370 measured requests, 0 errors, 0 timeouts, 0 non-200** (§5 finding 3). Worst level p95 was 150.2 ms against the stated 500 ms threshold.
- **Saturation at c=8**: guardrail-eval p50 grew 11.82→31.73→60.99→72.22 ms from c=1→2→4→8 (6.1x) and p95 grew 10.2x, with throughput flat in a noisy 58-90 req/s band (§3.1, §5 finding 1, §6).
- **CPU-bound, not memory/connection-bound**: server CPU 72.9-86.6% of one core per guardrail level; sync endpoints reached 113% at c=4 via the threadpool, yet latency still rose 3-4x (§5 finding 2).
- **Memory flat**: +140 KB over the guardrail matrix, +104 KB for pool-check/spend-snapshot, +4 KB over endurance; +0.03% total (§4.2). Leak-freedom is **UNMEASURED** (endurance hit its 120-request cap in 2.65 s).
- **Endurance no upward drift**: first half p50 33.22 / p95 51.30 ms → second half 27.90 / 41.27 ms (§3.4).
- **No held connections after load**: app pool 0 checked out, 12 PG sessions (6 idle, 1 active, 5 background), Valkey PING p50 0.284 ms (§4.3). Pre-run baseline UNMEASURED.
- **Rust shadow gateway `/health`** at c=4: p50 7.99 ms, p95 15.29 ms, 50/50 200s (§3.5). Data path UNMEASURED.

---

## 6. Residual bottlenecks (priority order)

Priorities: **P1** = affects every request or proven to saturate; **P2** = single path or bounded blast radius; **P3** = low expected gain / observability debt.

| Priority | Residual | Why it remains | Evidence |
|---|---|---|---|
| P1 | Single event loop with sync DB sessions inside async handlers | The saturation at c=8 is measured, but the fix is architectural (BE-05 is NOT_STARTED; sync SQLAlchemy `Session` is used pervasively). Any single blocking call starves all concurrent requests. | `STRESS_TEST_RESULTS.md` §5 finding 1; `REQUIREMENT_TRACKER.md:203` (BE-05) |
| P1 | Model-entry resolved 2-3x per chat request (and twice inside `POST /model-entry`) | The memo only lives for one SQLAlchemy Session; the generation finalize runs in its own background session. No verified fix in the docs; the worktree "resolve-once memo" is uncommitted/unverified. | PT-01 §C.1; `.opencode/memory.md:5686,5694` |
| P2 | Streaming HTTP-cut client `timeout=None` | Deliberately generous to avoid false interrupts on long time-to-first-token; an idle read timeout needs a design decision. A hung provider stream holds the connection indefinitely. | `REQUIREMENT_TRACKER.md:210`; `provider_runtime.py:200`; audit REL-01 |
| P2 | Guardrail pre worst case = policy count x 5 s laya timeout | `laya_timeout_ms` defaults to 5000 (cap 30000) per policy, and pre-provider evaluation is sequential. Bounding it requires a per-stage budget and a policy coverage / fail-open decision. | PT-01 §C.4; `guardrails/laya.py:26-31` |
| P2 | No metrics/tracing export | Only json-file logs exist (IN-09 NOT_STARTED), so regressions and saturation cannot be observed in production; all numbers in this report come from ad-hoc probes. | `REQUIREMENT_TRACKER.md:234` |
| P3 | Per-call clients for sidecars (embd/ocr/laya/qdrant) | Low absolute gain while sidecar calls are warm (readiness 1-3 ms); matters only if KB ingest/search becomes hot. | PT-01 §D.10 |
| P3 | Ledger append stays serial in the response path; dedupe SELECT-then-INSERT | Audit ordering and idempotency semantics constrain batching; PT-01 proposals 5 and 9 remain open. | PT-01 §C.2, §D.5, §D.9 |
| P3 | Key-context transport cost per request | 0 SQL warm but 16.75 ms p50 shared / 39.65 ms fresh (PT-01 §B.2); no gateway-side cache implemented. | PT-01 §D.6 |
| P3 | Frontend runtime performance unmeasured | No harness/baseline exists; structural findings (e.g. FE-08) remain open, and regressions cannot be prioritized without numbers. | §9 of the baseline doc; `REQUIREMENT_TRACKER.md:246` |
| P3 | Rust gateway data path unmeasured | No load harness against live providers; FINAL-02 marks Rust perf claims UNPROVEN. | `docs/migration/final/PERFORMANCE_COMPARISON_REPORT.md`; PT-02 §3.5 |

Also still open from PT-01: no retry/backoff policy on the internal HTTP client (50 s timeout, no retries, PT-01 §C.4) - BE-12 does not record adding retries.

---

## 7. Limitations of every number in this report

- **Dev host, shared CPU**: other containers and tenants compete; host load magnitude is UNKNOWN (`STRESS_TEST_RESULTS.md` §1, §7). Ratios within one series are more trustworthy than absolute milliseconds.
- **Small n**: 25 samples per stress level (p95 = one sample); PT-01 series are 10-45 serial requests; inference is 20 singles / 3 batch-32 / 20 conc-2 per round. p99 is only reported for PT-02 endurance (n=120).
- **Warm-only**: inference numbers are warm services (`INFERENCE_ENGINE_BENCHMARKS.md` §7); the ST baseline cold start was not measured.
- **Empty-data paths**: guardrail-eval ran with no policies (0 SQL), pool-check with no pools (1 SQL), spend-snapshot on a random scope (2 SQL, zero rows). Real policies can make guardrail-eval scale with laya timeouts - UNMEASURED (`STRESS_TEST_RESULTS.md` §7).
- **Server-side floor, not production latency**: PT-02 used a shared keep-alive client; production opened a new connection per call (~2x p50 per PT-01).
- **Single process**: one uvicorn worker; multi-worker scaling UNMEASURED (`STRESS_TEST_RESULTS.md` §7).
- **Short endurance**: 120 requests in 2.65 s - no time-based drift or slow-leak claim is made.
- **No production data or traffic**: no production environment exists (`REQUIREMENT_TRACKER.md` EX-06); all numbers are dev-stack numbers.
- **Inference host was RAM-constrained**: ~4.3 GiB available of 21 GiB with swap in use (`INFERENCE_ENGINE_BENCHMARKS.md` §2).
- **Cross-document inference numbers are not comparable**: `EMBD_PERFORMANCE_REPORT.md` used a different harness/engine generation than `INFERENCE_ENGINE_BENCHMARKS.md`.
- **Unverified claims are excluded**: the 24.6→14.4 ms seam and 159→28 ms repository lookup pairs could not be sourced anywhere in the repository and are not used as evidence in any conclusion.

---

## 8. Verdict

Supported by recorded evidence:

- The inference engine migration delivers large, measured latency wins with identical embedding quality: ~8x singles / ~4x batch-32 / ~15x conc-2 for TEI, and 37-49% lower OCR p50 at threads=2.
- The internal-transport change (shared per-loop client + single bridge loop) measured guardrail-eval p50 21.1→13.4 ms.
- The bounded load matrix survives cleanly (370 requests, 0 errors, flat memory, no held connections) but saturates at c=8 with 10.2x p95 - a capacity finding, not a correctness failure.

Not supported / not measured:

- 159→28 ms repository lookup and 24.6→14.4 ms seam claims (UNVERIFIED - no source).
- Money-path batching speedup (implemented, never measured).
- Any Rust gateway data-path, streaming, frontend runtime or multi-worker capacity claim.
- Any production-capacity claim.

---

## 9. Evidence checklist

- [x] Every MEASURED row cites a source path and section.
- [x] Requested-but-unsourced numbers (159→28, 24.6→14.4) marked UNVERIFIED with the search scope stated.
- [x] PT-01 matrix summarized; each of the 10 proposals marked fixed/open with a basis.
- [x] PT-02 stress/endurance numbers quoted (370 requests, 0 errors, c=8 saturation, flat memory).
- [x] Residual list ordered by priority with the reason each remains.
- [x] Limitations stated (dev host, small n, shared CPU, warm-only, no production data).
- [x] No commits, pushes or resets; only this document and `PERFORMANCE_BASELINE.md` were written.
