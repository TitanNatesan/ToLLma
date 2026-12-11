# Performance Baseline (PT-03 consolidation)

- **Lane**: PT-03 performance closeout
- **Repo / branch**: `/home/ond/Projects/ToLLms`, `rust-dev`
- **Date**: 2026-12-09
- **Mode**: documentation synthesis only. **No new measurements were taken for this document**; every number is quoted from a recorded source with its path. Nothing was re-run.
- **Scope**: one reference for the recorded baselines of backend request latency, SQL work, Postgres/Valkey/sidecars, load behavior, Rust gateway, inference (embedding/OCR), frontend, database statistics and build/test time.

Legend:

- A number followed by a source path is a recorded measurement from that source.
- **MISSING** = no baseline exists anywhere in the searched docs.
- **UNMEASURED** = the source deliberately did not probe it (reason in the source).
- **UNKNOWN** = the source could not determine it from the evidence.
- Rows marked *mission memory* come from `.opencode/memory.md` (the 2026-12-03 performance-mission entry), not from a `docs/quality` report.

---

## 1. Source inventory

| Source | What it contributes |
|---|---|
| `docs/quality/performance/MICROSERVICE_PERFORMANCE_REPORT.md` (PT-01) | Internal HTTP latency, SQL counts, Postgres/Valkey/sidecar probes, call matrix, analysis |
| `docs/quality/performance/STRESS_TEST_RESULTS.md` (PT-02) | Controlled load matrix, endurance, Rust `/health` baseline, post-run connections and memory |
| `docs/quality/baseline/DEEP_TESTING_BASELINE.md` | Backend/Rust/frontend test-suite baseline at `rust-dev` `29252b8` |
| `docs/quality/audit/TOLLMA_COMPREHENSIVE_CODEBASE_AUDIT.md` | Shape-based performance findings only; §18 explicitly records **no performance numbers were measured** |
| `docs/architecture/inference/INFERENCE_ENGINE_BENCHMARKS.md` | Raw embedding/OCR/quality measurements (the source of the comparison doc) |
| `docs/architecture/inference/INFERENCE_PERFORMANCE_COMPARISON.md` | Consolidated inference before/after |
| `docs/implementation/v2/EMBD_PERFORMANCE_REPORT.md` | Older embd-service (bge-small, float32 CPU) latency/RSS record |
| `docs/migration/baseline/BASELINE_REPORT.md` | Pre-migration backend suite baseline (707 s) |
| `docs/migration/final/PERFORMANCE_COMPARISON_REPORT.md` | Explicitly declares the Rust perf claim **UNPROVEN**; no benchmarking run |
| `docker-compose.yml` | Per-service memory/CPU caps (ceilings, not measured usage) |
| `.opencode/memory.md` (2026-12-03 entry, line 5682) | DB statistics baseline from the earlier performance mission |

---

## 2. Environment and resource caps

Container ceilings from `docker-compose.yml` (grep of `mem_limit`/`cpus`):

| Service | Memory cap | CPU cap | Compose line |
|---|---|---|---|
| `postgres` | 2g | 2.0 | `docker-compose.yml:16-17` |
| `backend` (profile `monolith`) | 4g | 2.0 | `docker-compose.yml:38-39` |
| `gateway-python-legacy` | 4g | 2.0 | `docker-compose.yml:94-95` |
| `gateway-rs` | 2g | 2.0 | `docker-compose.yml:136-137` |
| `provider-runtime` | 4g | 2.0 | `docker-compose.yml:170-171` |
| `platform-workspace` | 4g | 2.0 | `docker-compose.yml:206-207` |
| `qdrant` | 4g | 2.0 | `docker-compose.yml:246-247` |
| `embd` | 2g | 2.0 | `docker-compose.yml:269-270` |
| `tei` | 2g | 2.0 | `docker-compose.yml:323-324` |
| `ocr` | 2g | 2.0 | `docker-compose.yml:344-345` |
| `laya` | 4g | 2.0 | `docker-compose.yml:386-387` |
| `valkey` | 512m | 1.0 | `docker-compose.yml:413-414` |

Observed usage against caps during PT-02 (`docker compose stats --no-stream`, `STRESS_TEST_RESULTS.md` §4.1): platform-workspace 393.8 MiB / 4 GiB (9.61%), gateway-rs 3.47 MiB / 2 GiB, postgres 131.7 MiB / 2 GiB, valkey 5.16 MiB / 512 MiB, provider-runtime 23.7 MiB / 4 GiB, tei 8.84 MiB / 2 GiB. The postgres cap comment records a 2026-12-09 measurement of 130.4 MiB RSS and 0.11% CPU (`docker-compose.yml:13-15`).

Environment caveat for all numbers below: shared Linux dev host, other containers and tenants active; host CPU contention is real and its magnitude is **UNKNOWN** (`STRESS_TEST_RESULTS.md` §1, §7).

---

## 3. Backend: internal HTTP latency (PT-01)

Probes ran inside `tollms-platform-workspace` against `http://localhost:8000`, serial, status 200 for all (`MICROSERVICE_PERFORMANCE_REPORT.md` §B.1).

### 3.1 Round 1 - one keep-alive client

| Endpoint | n | p50 ms | p95 ms | min / max ms | Source |
|---|---|---|---|---|---|
| `POST /internal/v1/key-context` (cache warm after 1st) | 15 | 10.79 | 192.80 | 8.26 / 615.04 | PT-01 §B.2 |
| `GET /internal/v1/spend-snapshot` | 15 | 13.90 | 28.01 | 12.16 / 58.13 | PT-01 §B.2 |
| `GET /internal/v1/model-entry` | 15 | 19.36 | 128.75 | 13.68 / 359.41 | PT-01 §B.2 |
| `POST /internal/v1/pool-check` | 10 | 19.15 | 31.31 | 16.39 / 36.64 | PT-01 §B.2 |
| `POST /internal/v1/guardrail-eval` (pre, short text) | 10 | 12.54 | 52.02 | 9.93 / 77.40 | PT-01 §B.2 |

Cold-start outliers are first samples after idle (615 ms key-context, 359 ms model-entry); steady-state samples are far lower (PT-01 §B.2, §B.3).

### 3.2 Round 2 - fresh client per request vs shared keep-alive client

The fresh-client mode is what production `internal_post` did (`transport.py:106`); the shared mode is the upper bound of connection-reuse benefit.

| Endpoint | Mode | n | p50 ms | p95 ms | min / max ms | Source |
|---|---|---|---|---|---|---|
| spend-snapshot | fresh/call | 15 | 47.37 | 139.45 | 39.87 / 245.18 | PT-01 §B.2 |
| spend-snapshot | shared | 15 | 21.69 | 32.21 | 18.82 / 40.62 | PT-01 §B.2 |
| model-entry | fresh/call | 15 | 48.55 | 73.06 | 42.18 / 77.84 | PT-01 §B.2 |
| model-entry | shared | 15 | 25.38 | 38.05 | 22.56 / 56.72 | PT-01 §B.2 |
| key-context | fresh/call | 15 | 39.65 | 79.22 | 34.57 / 90.25 | PT-01 §B.2 |
| key-context | shared | 15 | 16.75 | 18.82 | 14.07 / 20.02 | PT-01 §B.2 |

PT-01's observation: a new connection per call roughly **doubles** p50 for the same in-process endpoint (§B.2).

---

## 4. Backend: SQL work per endpoint (PT-01)

Counted with a `before_cursor_execute` listener on direct handler calls, read-only (`MICROSERVICE_PERFORMANCE_REPORT.md` §B.2):

| Handler | SQL statements | Source |
|---|---|---|
| `POST /key-context` first call (cache miss) | 5 | PT-01 §B.2 |
| `POST /key-context` second call (cache hit, personal key) | 0 | PT-01 §B.2 |
| `GET /spend-snapshot` | 2 | PT-01 §B.2 |
| `GET /model-entry` | 2 | PT-01 §B.2 |
| `POST /model-entry` | 5 | PT-01 §B.2 |
| `POST /pool-check` | 1 (no pools exist) | PT-01 §B.2 |
| `POST /guardrail-eval` (pre) | 0 (no policies) | PT-01 §B.2 |

The `POST /model-entry` count is 5 because the handler resolves the model twice and the repository up to four times (`repository/internal.py:351-371,262-307,83,279-289`; PT-01 §C.1).

---

## 5. Postgres, Valkey and sidecars (PT-01)

Probed from platform-workspace, warm path unless noted (`MICROSERVICE_PERFORMANCE_REPORT.md` §B.3):

| Probe | n | p50 ms | p95 ms | min / max ms | Source |
|---|---|---|---|---|---|
| Postgres `SELECT 1` | 10 | 0.85 | 1.31 | 0.40 / 1.48 | PT-01 §B.3 |
| Postgres key-context hot read (`api_keys` + policy + ip_rules + permissions) | 10 | 8.27 | 364.68 | 6.39 / 654.88 | PT-01 §B.3 |
| Valkey `PING` | 10 | 0.29 | 0.38 | 0.24 / 0.40 | PT-01 §B.3 |
| embd `GET /ready` | 10 | 3.04 | 66.82 | 1.98 / 112.51 | PT-01 §B.3 |
| tei `GET /health` | 10 | 1.04 | 2.54 | 0.93 / 3.62 | PT-01 §B.3 |
| ocr `GET /ready` | 10 | 1.96 | 6.53 | 1.55 / 8.96 | PT-01 §B.3 |

The key-context p95/max is a cold-connection outlier (first sample 654.88 ms; steady-state 6-9 ms); the query is 4 SELECTs (main + 3 `selectinload`), hence ~8 ms warm vs the 0.85 ms `SELECT 1` round trip (PT-01 §B.3). Sidecar readiness probes do no inference (PT-01 §B.3).

---

## 6. Load and saturation baseline (PT-02)

Bounded matrix against read-only internal endpoints, shared keep-alive client, `asyncio.Semaphore(c)`; 3 warm-ups per series excluded; 370 measured requests total (`STRESS_TEST_RESULTS.md` §2.2). Because production opened a new connection per call, PT-01 measured ~2x p50 - these are **server-side floors**, not production latency (§1 of PT-02).

### 6.1 Per-level results

| Series | c | n | Errors | p50 ms | p95 ms | Source |
|---|---|---|---|---|---|---|
| guardrail-eval | 1 | 25 | 0 | 11.82 | 14.78 | PT-02 §3.1 |
| guardrail-eval | 2 | 25 | 0 | 31.73 | 43.15 | PT-02 §3.1 |
| guardrail-eval | 4 | 25 | 0 | 60.99 | 88.71 | PT-02 §3.1 |
| guardrail-eval | 8 | 25 | 0 | 72.22 | 150.20 | PT-02 §3.1 |
| pool-check | 1 | 25 | 0 | 15.61 | 21.94 | PT-02 §3.2 |
| pool-check | 4 | 25 | 0 | 45.17 | 86.89 | PT-02 §3.2 |
| spend-snapshot | 1 | 25 | 0 | 15.14 | 17.50 | PT-02 §3.3 |
| spend-snapshot | 4 | 25 | 0 | 59.70 | 74.48 | PT-02 §3.3 |
| endurance guardrail-eval | 2 | 120 | 0 | 30.68 | 47.53 (p99 70.23) | PT-02 §3.4 |
| gateway-rs `GET /health` | 4 | 50 | 0 | 7.99 | 15.29 | PT-02 §3.5 |

Endurance halves (§3.4): first half p50 33.22 / p95 51.30; second half p50 27.90 / p95 41.27 - negative drift, no degradation signature. One 417.81 ms first-half outlier.

### 6.2 Saturation findings

- guardrail-eval p95 grew 10.2x from c=1 to c=8 with no throughput gain (58-90 req/s noisy band) - **saturated** (PT-02 §5 finding 1, §6).
- pool-check p95 4.0x and spend-snapshot p95 4.3x from c=1 to c=4 (PT-02 §6).
- Server CPU 72.9-86.6% of one core for guardrail levels; sync-handler endpoints reached 113% at c=4 via the anyio threadpool (PT-02 §3, §5 finding 2).
- No errors anywhere: 0 non-200, 0 timeouts, 0 5xx; worst level p95 150.2 ms vs the stated 500 ms threshold (PT-02 §5 finding 3).
- Memory flat: +140 KB over the guardrail matrix, +4 KB over endurance, +0.03% total (PT-02 §4.2). Leak-freedom is **UNMEASURED** (endurance ended at 120 requests / 2.65 s).
- Post-run connections (§4.3): app pool 0 checked out (1 connection open), `pg_stat_activity` 12 (6 idle, 1 active, 5 background), Valkey `PING` x20 p50 0.284 ms. Pre-run baseline **UNMEASURED**.

---

## 7. Rust gateway baseline (PT-02)

| Endpoint | c | n | Errors | p50 ms | p95 ms | min / max ms | Source |
|---|---|---|---|---|---|---|---|
| `GET /health` (gateway-rs) | 4 | 50 | 0 | 7.99 | 15.29 | 4.13 / 17.60 | PT-02 §3.5 |

Liveness only; the Rust data path is **UNMEASURED** (PT-02 §3.5). `docs/migration/final/PERFORMANCE_COMPARISON_REPORT.md` explicitly marks any Rust-vs-Python latency/throughput claim **UNPROVEN** (no load harness, no live providers).

Rust correctness baseline (not latency): `cargo test --locked --offline` 85/85, clippy clean, `fmt --check` exit 0 (`DEEP_TESTING_BASELINE.md` §2).

---

## 8. Inference baselines

Two independent measurement sets exist. They used different harnesses and engine generations and **must not be compared across documents**.

### 8.1 Embedding - `bge-small-en-v1.5`, 384d (`INFERENCE_ENGINE_BENCHMARKS.md` §4.1)

Paired cells are `run1`/`run2`.

| Engine | Singles p50 ms | Singles p95 ms | Batch-32 p50 ms | Conc-2 p50 ms | Items/s | Image | RSS | Startup |
|---|---|---|---|---|---|---|---|---|
| ST/torch baseline | 190.5 / 188.6 | 1111 / 916 | 5013 / 4786 | 849 / 898 | 2.56 / 2.67 | 2.28 GB | 165.5 MiB | n/m |
| TEI cpu-1.10.1 | 21.3 / 24.9 | 304 / 313 | 1270 / 1434 | 52 / 61 | 9.66 / 9.42 | 940 MB | 269.1 MiB | 0.75 s |
| ORT fp32 | 20.9 / 18.1 | 319 / 303 | 2162 / 1924 | 44.8 / 42.4 | 9.53 / 10.24 | in-process | VmHWM 893 MB / cgroup peak 1504 MB | 2.17 s |
| ORT int8 | 14.7 / 13.3 | 288 / 262 | 1384 / 1335 | 32.3 / 30.5 | 10.74 / 11.98 | in-process | same as fp32 | same as fp32 |

Quality parity (`INFERENCE_ENGINE_BENCHMARKS.md` §4.2): recall@3 0.9, precision@3 0.3, nDCG@3 0.7262 for ST, TEI and ORT fp32; TEI top-3 agreement 10/10 and cross-engine cosine 1.0 (max diff ≤ 1.93e-7). ORT int8: recall 0.8, precision 0.2667, nDCG 0.75, top-3 agreement 3/10, min cosine 0.9461 - **REJECTED** on quality.

`INFERENCE_PERFORMANCE_COMPARISON.md` §2 summarizes as **~8x singles / 4x batch-32 / 15x concurrency-2** (rounded), with identical vectors.

### 8.2 OCR - `pp-ocrv5-mobile`, per-page p50 ms (`INFERENCE_ENGINE_BENCHMARKS.md` §5.1)

| Engine | clean | lowres | rotated15 | table | blank | corrupt | RSS |
|---|---|---|---|---|---|---|---|
| PaddleOCR baseline (t4) | 1776 | 1185 | 2408 | 3719 | failed | failed | 239 MiB wset |
| PaddleOCR t2 run1/run2 | 1086 / 899 | 725 / 647 | 1514 / 1288 | 2270 / 2021 | 236 / 185 | failed | 775 MB peak |
| RapidOCR 1.4.4 (2cpu) | 11805 | 11798 | 7292 | 9609 | ok-empty | LoadImageError | 320 MiB wset / 606 MB peak |
| PaddleOCR MKLDNN=true | CRASH (oneDNN kernel gap) at t2 and t4 | - | - | - | - | - | - |

CER/WER are 0.0 on the four text fixtures for t4 and t2 (`INFERENCE_ENGINE_BENCHMARKS.md` §5.1, §5.3). t2 is 37-49% lower p50 on clean and lower on every other fixture (`INFERENCE_PERFORMANCE_COMPARISON.md` §4).

### 8.3 Legacy embd-service record (`EMBD_PERFORMANCE_REPORT.md`)

Older bge-small float32 CPU service measurements: warm single query 210 ms, document 384 ms, batch-32 ~622 ms (~19 ms/input), concurrency-4 ~3.8 s total, `/ready` ~13 ms, RSS ~0.36-0.4 GB steady / 1.13 GB peak, cold start ~30-67 s. Recorded here for completeness; a different harness and engine generation from §8.1. Note the `/ready` figure differs from PT-01's 3.04 ms p50 - different runs and load, not reconciled.

---

## 9. Frontend baseline

**MISSING** - no measured frontend runtime baseline exists in the searched docs (no Lighthouse, Web Vitals, bundle size or render timing recorded).

What is recorded instead:

| Item | Value | Source |
|---|---|---|
| Typecheck | `npx tsc --noEmit` exit 0 | `DEEP_TESTING_BASELINE.md` §5 |
| Unit tests | 62 files / 528 tests passed in 3.58 s (vitest v5.0.0) | `DEEP_TESTING_BASELINE.md` §5 |
| E2E | BLOCKED (needs browser), not run | `DEEP_TESTING_BASELINE.md` §5 |

The audit's frontend findings are structural/qualitative (chart-stack duplication, missing boundaries, etc. - `TOLLMA_COMPREHENSIVE_CODEBASE_AUDIT.md` §16) and contain no timings. The earlier performance mission's frontend audit (3 P0: per-token full-store setState, per-message N× query hooks, per-chunk markdown re-parse) is recorded in `.opencode/memory.md:5685` with no measured numbers.

---

## 10. Database statistics baseline

From the 2026-12-03 performance-mission entry (`.opencode/memory.md:5682`), DB lane read-only, 68 MB dev DB:

| Statistic | Value |
|---|---|
| Dev DB size | 68 MB |
| Migration head at the time | single head `db02_db11` |
| Buffer cache residency | 100% |
| Locks | none observed |
| `model_repository` scans | 4253 seq scans, 41.7M rows read |
| Indexes never scanned | 425 of 504 |
| Rollback ratio | 26.3% (needs backend log correlation) |
| FKs without supporting indexes | 27 (incl. hot-path columns) |
| Hot-path query plans | plain EXPLAIN shows index use at current scale |

The audit's DB findings are shape-based (e.g. `DB-08` exports N+1, `DB-02` missing `agent_runs(agent_id)` index) with no measured latency (`TOLLMA_COMPREHENSIVE_CODEBASE_AUDIT.md` §18, §565).

---

## 11. Build/test-time baselines

| Metric | Value | Source |
|---|---|---|
| Backend full suite (pre-migration `org` baseline) | 2074 passed / 2 env-failed / 68 skipped, 707 s wall | `docs/migration/baseline/BASELINE_REPORT.md` §Results |
| Backend full suite (`rust-dev` deep-testing baseline) | 2 failed (env) / 2132 passed / 68 skipped, 716.92 s (cited log) | `docs/quality/baseline/DEEP_TESTING_BASELINE.md` §1 |
| Backend new-dirs subset | 58 passed, 11.92 s | `DEEP_TESTING_BASELINE.md` §1 |
| Rust suite | 85/85 | `DEEP_TESTING_BASELINE.md` §2 |
| Frontend unit suite | 528 tests / 62 files, 3.58 s | `DEEP_TESTING_BASELINE.md` §5 |

These are suite wall times, not request latencies; they are included because they are the only recorded timing baselines for those stacks.

---

## 12. How to re-measure

Exact commands are quoted from the source docs where they exist. Where a source describes a method but preserves no exact command, that is said explicitly.

### 12.1 Backend internal endpoints + SQL counts (PT-01 method)

- Method: run probes **inside** the `tollms-platform-workspace` container against `http://localhost:8000`, with `Authorization: Bearer $INTERNAL_SERVICE_TOKEN` from the environment, never printing tokens or bodies (`MICROSERVICE_PERFORMANCE_REPORT.md` §B.1).
- Command shape documented in `STRESS_TEST_RESULTS.md` Appendix B:

  ```
  docker compose exec -T platform-workspace python -c "<load probe: httpx + asyncio semaphore, per-level /proc deltas>"
  ```

  The exact probe scripts were inline and are not checked in; only the method and command shape survive in the docs.

### 12.2 Load / stress matrix (PT-02)

`STRESS_TEST_RESULTS.md` Appendix B:

```
docker compose ps
docker compose exec -T platform-workspace python -c "<load probe: httpx + asyncio semaphore, per-level /proc deltas>"
docker compose exec -T platform-workspace python -c "<pg_stat_activity count + engine.pool.status()>"
docker compose exec -T platform-workspace python -c "<Valkey PING x20 latency>"
docker compose stats --no-stream
docker compose logs --tail 30 platform-workspace
```

Thresholds to reuse: 0 errors, p95 < 500 ms per level, 0 timeouts/5xx, saturation flag at p95 ≥ 5x c=1, RSS delta ≤ 5% (`STRESS_TEST_RESULTS.md` §2.4).

### 12.3 Inference (embedding / OCR / quality)

`INFERENCE_ENGINE_BENCHMARKS.md` §8 re-run pattern (canonical workspace `/tmp/inference-bench` inside the platform-workspace container):

```
docker compose exec -T platform-workspace python - <<'EOF'
import runpy
runpy.run_path("/tmp/inference-bench/harness/emb_bench.py", run_name="__main__")
EOF
```

Swap `emb_bench.py` for `ocr_bench.py` or `quality_eval.py`. Harnesses and recorded JSONs are listed in §8 of that doc; `embd`/`ocr` tokens come from the container environment and are never printed.

### 12.4 Backend / Rust / frontend suites

| Stack | Command | Source |
|---|---|---|
| Backend (host) | `POSTGRES_HOST=127.0.0.1 VALKEY_HOST=127.0.0.1 .venv/bin/python -m pytest tests -q --tb=short -rf -p no:cacheprovider` from `backend/` | `BASELINE_REPORT.md` §Environment |
| Backend (compose) | `docker compose -p tollms exec -T -e TOLLMS_TEST_DB=... -e VALKEY_DB=11 platform-py python -m pytest -q -rf` | `docs/quality/orchestration/EXECUTION_LOG.md:65` |
| Rust | `cargo test --locked --offline` (then `cargo clippy --locked --offline --all-targets`, `cargo fmt --check`) | `DEEP_TESTING_BASELINE.md` §2 |
| Frontend | `npx tsc --noEmit` and `npx vitest run` from `frontend/` | `DEEP_TESTING_BASELINE.md` §5 |

### 12.5 Postgres / Valkey / sidecar probes

Method described in `MICROSERVICE_PERFORMANCE_REPORT.md` §B.3 (probes from platform-workspace). Exact probe scripts are not preserved in the docs - **command MISSING**, only the method and results are recorded.

### 12.6 Database statistics

**Command MISSING** - `.opencode/memory.md:5682` records the statistics but not the SQL/commands used to collect them. Re-collect read-only (e.g. `pg_stat_user_tables`, `pg_stat_user_indexes`, `pg_stat_database`) and store the output beside this file.

### 12.7 Frontend runtime performance

**MISSING** - no harness or baseline exists. If needed, add a Lighthouse/Web-Vitals run against the running app; none is recorded.

---

## 13. Gap register (MISSING baselines)

| Area | Status | Note |
|---|---|---|
| Frontend runtime performance (LCP/INP/CLS, bundle, render) | MISSING | Only tsc/vitest timings exist (§9) |
| Rust gateway data-path latency/throughput | UNMEASURED | Health only (§7); FINAL-02 marks Rust perf UNPROVEN |
| Streaming / SSE under load | MISSING | PT-01/PT-02 did not probe streaming |
| Provider call latency (real or mock provider) | MISSING | PT-02 used read-only internal endpoints, not the chat path |
| Postgres/Valkey probe scripts | MISSING | Method recorded, commands not preserved (§12.5) |
| Database pre-run baseline for connections | UNMEASURED | PT-02 §4.3 |
| Multi-worker scaling | UNMEASURED | Single uvicorn process only (PT-02 §7) |
| Time-based endurance / leak proof | UNMEASURED | 120 requests in 2.65 s (PT-02 §7) |
| Frontend e2e | BLOCKED | needs browser (`DEEP_TESTING_BASELINE.md` §5) |
| Production traffic baseline | MISSING | No production environment exists (`REQUIREMENT_TRACKER.md` EX-06) |
