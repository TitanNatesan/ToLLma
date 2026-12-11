# Stress Test Results (PT-02)

- **Lane**: PT-02 controlled load matrix
- **Repo / branch**: `/home/ond/Projects/ToLLms`, `rust-dev`
- **Date**: 2026-12-09
- **Mode**: bounded load probes against read-only internal endpoints + one Rust health baseline; one doc written. No code, compose or env changes; no data mutations; no commits.
- **Probe platform**: `tollms-platform-workspace` container (single uvicorn process, PID 1) against the live docker-compose stack on the same host.
- **Baseline reference**: `docs/quality/performance/MICROSERVICE_PERFORMANCE_REPORT.md` (PT-01) - same endpoints, same container, serial keep-alive probes.

Legend: `UNKNOWN` = not determinable from the evidence; `UNMEASURED` = deliberately not probed (reason given). Every number below is measured in this run unless explicitly attributed to PT-01.

---

## 1. Environment

| Item | Value |
|---|---|
| Stack | docker compose, 11 containers (`postgres`, `valkey`, `qdrant`, `embd`, `tei`, `ocr`, `laya`, `platform-workspace`, `provider-runtime`, `gateway-python-legacy`, `gateway-rs`) |
| Target under test | `tollms-platform-workspace` - one uvicorn process, `--host 0.0.0.0 --port 8000`, no workers flag (single event loop) |
| Container limits | 4 GiB memory limit for platform-workspace (from `docker compose stats`) |
| Rust baseline target | `tollms-gateway-rs`, reached from the probe container as `http://gateway-rs:8000` (host port 8103) |
| Host | shared Linux dev host, other containers and tenants active. At the post-run `stats` sample `provider-runtime` showed 45.0% CPU and `tei` 11.4% while idle from our perspective - CPU contention is real and **UNKNOWN** in magnitude |
| Probe client | `httpx` shared keep-alive `AsyncClient` inside the container, `asyncio.Semaphore(c)` for concurrency |
| Auth | `Authorization: Bearer $INTERNAL_SERVICE_TOKEN` read from `os.environ` inside the container; **token never printed** |
| Bodies | **not printed**; only status codes, latencies and byte-free aggregates recorded |

Why the shared client: it isolates server-side capacity. Production `internal_post` opens a **new client (connection) per call** (`backend/src/tollms/services/clients/transport.py:106`), which PT-01 measured at roughly **2x** the p50 of a shared client. Real-world latency is therefore *higher* than the numbers here; these numbers are the server-side floor.

---

## 2. Method

### 2.1 Endpoints (read-only, reused from PT-01)

| Label | Request | Payload | DB work per PT-01 |
|---|---|---|---|
| `guardrail-eval` | `POST /internal/v1/guardrail-eval` | `{"stage":"pre","text":"short stress probe text","source":"internal"}` + unique `X-Request-ID` | 0 SQL (no guardrail policies exist in this DB) |
| `pool-check` | `POST /internal/v1/pool-check` | `{"key_id":<random uuid>,"user_id":<random uuid>,"estimated_cost_usd":"0"}` | 1 SQL (no pools exist) |
| `spend-snapshot` | `GET /internal/v1/spend-snapshot?scope_type=key&scope_id=<random uuid>` | none | 2 SQL |
| `gateway-rs /health` | `GET http://gateway-rs:8000/health` | none | none (liveness route only) |

Random UUIDs are read-only identifiers: the queries return zero rows and write nothing. `pool-check` can only append an event on a breach, and no pools exist.

### 2.2 Matrix

| Series | Concurrency | Requests per level |
|---|---|---|
| guardrail-eval | 1, 2, 4, 8 | 25 each |
| pool-check | 1, 4 | 25 each |
| spend-snapshot | 1, 4 | 25 each |
| endurance (guardrail-eval) | 2 | up to 120 requests or 120 s, whichever first |
| gateway-rs /health | 4 | 50 |

Global bounds respected: concurrency <= 8, requests per level <= 200 (endurance 120), endurance <= 3 minutes. 3 warm-up requests per series were sent and excluded from the statistics (they still appear in wall time of the container, not of the levels). Total measured requests: 370.

### 2.3 Collection

- Per request: wall latency (`perf_counter` around the await), HTTP status (or exception class). No response content read beyond status.
- Per level from inside the container: `/proc/1/stat` utime+stime delta -> server CPU seconds and CPU% of one core (assumes `CLK_TCK=100`, the Linux default), `/proc/1/status` `VmRSS` before/after -> RSS delta. These deltas include the server's background schedulers/pipelines, not only probe traffic.
- After the matrix: `docker compose stats --no-stream`, `docker compose logs --tail 30 platform-workspace`, `pg_stat_activity` count + app pool status through the app's own session/engine, and 20 Valkey `PING`s through the app's cache client.
- Percentiles: nearest-rank on sorted samples, `round()` index. With n=25 the p95 is the 24th of 25 samples (one sample above it); **p99 is only reported when n >= 100** (endurance), as instructed.

### 2.4 Thresholds (stated up front, justified)

| Criterion | Threshold | Justification |
|---|---|---|
| Error rate | **0** (any non-200 or timeout = FAIL) | Read-only internal calls; production callers raise on any non-2xx (`transport.py:116`), so any failure is either overload or a defect. There is no acceptable failure budget for baseline capacity. |
| p95 latency | **< 500 ms** per level | 1% of the 50 s internal timeout (`transport.py:25`); PT-01's worst legitimate serial p95 was ~363 ms (cold key-context SQL) and steady-state HTTP p95 was <= 193 ms. 500 ms tolerates dev-host jitter yet flags an order-of-magnitude regression. |
| Timeouts / 5xx | **0** | Same as error rate. |
| Saturation flag (reported, not gated) | p95 at max concurrency >= **5x** p95 at c=1 | Latency growth without proportional throughput gain is the signature of queueing; 5x is well outside the PT-01 run-to-run spread of the same endpoint. |
| Memory | RSS delta <= **5%** of starting RSS across a run to call "no growth" | Allocator noise and lazy caches move RSS by KBs; 5% (~21 MB) is a conservative leak-signal bound. Even so, a 120-request endurance window cannot prove leak-freedom (see §7). |

---

## 3. Results

### 3.1 guardrail-eval (`POST /internal/v1/guardrail-eval`, pre, no policies)

| c | n | status | errors | p50 ms | p95 ms | min ms | max ms | wall s | server CPU s | CPU % of 1 core |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 25 | 200x25 | 0 | 11.82 | 14.78 | 7.13 | 15.21 | 0.288 | 0.21 | 72.9 |
| 2 | 25 | 200x25 | 0 | 31.73 | 43.15 | 16.30 | 51.13 | 0.431 | 0.34 | 78.8 |
| 4 | 25 | 200x25 | 0 | 60.99 | 88.71 | 32.11 | 97.64 | 0.416 | 0.35 | 84.1 |
| 8 | 25 | 200x25 | 0 | 72.22 | 150.20 | 16.55 | 151.64 | 0.277 | 0.24 | 86.6 |

p99 not reported: n=25 < 100 per level. c=1 p50 (11.82 ms) matches PT-01's serial keep-alive p50 (12.54 ms), which validates the harness.

### 3.2 pool-check (`POST /internal/v1/pool-check`, no pools)

| c | n | status | errors | p50 ms | p95 ms | min ms | max ms | wall s | server CPU s | CPU % of 1 core |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 25 | 200x25 | 0 | 15.61 | 21.94 | 10.62 | 24.61 | 0.400 | 0.32 | 80.0 |
| 4 | 25 | 200x25 | 0 | 45.17 | 86.89 | 29.04 | 124.23 | 0.328 | 0.37 | 113.0 |

### 3.3 spend-snapshot (`GET /internal/v1/spend-snapshot`, random scope)

| c | n | status | errors | p50 ms | p95 ms | min ms | max ms | wall s | server CPU s | CPU % of 1 core |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 25 | 200x25 | 0 | 15.14 | 17.50 | 12.52 | 18.96 | 0.381 | 0.28 | 73.4 |
| 4 | 25 | 200x25 | 0 | 59.70 | 74.48 | 24.72 | 78.17 | 0.373 | 0.42 | 112.7 |

Both sync-handler endpoints exceed 100% of one core at c=4 because FastAPI runs `def` handlers in the anyio threadpool (multiple OS threads); the event loop is still one.

### 3.4 Endurance (guardrail-eval, c=2, 120 requests)

The request cap was reached before the time deadline: **120 requests in 2.65 s** (deadline 120 s).

| Window | n | status | errors | p50 ms | p95 ms | p99 ms | max ms |
|---|---|---|---|---|---|---|---|
| Overall | 120 | 200x120 | 0 | 30.68 | 47.53 | 70.23 | 417.81 |
| First half (req 1-60) | 60 | 200x60 | 0 | 33.22 | 51.30 | 70.23 | 417.81 |
| Second half (req 61-120) | 60 | 200x60 | 0 | 27.90 | 41.27 | 44.01 | 46.20 |

Drift: p50 **-16%** and p95 **-20%** from first to second half - no upward drift. One 417.81 ms outlier occurred in the first half (single sample; the second half max is 46.20 ms). Server CPU 1.51 s over 2.65 s (56.9% of one core), RSS delta **+4 KB**.

### 3.5 Rust shadow gateway baseline (`gateway-rs`, health only)

| Endpoint | c | n | status | errors | p50 ms | p95 ms | min ms | max ms |
|---|---|---|---|---|---|---|---|---|
| `GET /health` | 4 | 50 | 200x50 | 0 | 7.99 | 15.29 | 4.13 | 17.60 |

Health only, no data path: this says the Rust process answers liveness quickly over the compose network; it says nothing about its request/data performance.

---

## 4. Resource usage

### 4.1 Post-matrix container snapshot (`docker compose stats --no-stream`)

| Container | CPU % (instant) | Memory |
|---|---|---|
| platform-workspace | 0.55 | 393.8 MiB / 4 GiB (9.61%) |
| gateway-rs | 0.00 | 3.47 MiB / 2 GiB |
| postgres | 0.20 | 131.7 MiB / 2 GiB |
| valkey | 6.52 | 5.16 MiB / 512 MiB |
| provider-runtime | 45.02 | 23.7 MiB / 4 GiB |
| tei | 11.38 | 8.84 MiB / 2 GiB |

Caveat: `stats --no-stream` CPU% is a short instantaneous sample, not the load average; the per-level CPU numbers in §3 come from `/proc` jiffy deltas and are the load evidence. The 45% provider-runtime sample is background work unrelated to this test and a reminder that the host is shared. platform-workspace `VmRSS` from `/proc` was ~421 MB across the run while the cgroup figure shows 393.8 MiB (shared pages counted differently); both are far below the 4 GiB limit.

### 4.2 Per-level RSS (server process)

| Series | RSS at start -> end | Delta |
|---|---|---|
| guardrail-eval matrix | 420,880 -> 421,020 KB | +140 KB |
| pool-check + spend-snapshot | 421,020 -> 421,124 KB | +104 KB |
| endurance | 421,068 -> 421,072 KB | +4 KB |

Total across the run: +0.03% of starting RSS. No growth signal; not a leak proof (see §7).

### 4.3 Post-matrix connection state

| Probe | Result |
|---|---|
| `select count(*) from pg_stat_activity` | **12** (6 `idle`, 1 `active`, 5 background/no-state) |
| App SQLAlchemy pool (`engine.pool.status()`) | size 5, overflow -4, **0 checked out** (1 connection open) |
| Valkey `PING` x20 | **PONG**, p50 **0.284 ms**, p95 0.390 ms, min 0.183, max 0.402 |

No connection was left checked out after the load. A pre-test baseline was not captured, so "growth vs baseline" is **UNKNOWN**; the absolute numbers and the zero checked-out count show no held/leaked connections.

### 4.4 Logs (`docker compose logs --tail 30 platform-workspace`)

All probe requests logged `200 OK`; no exception, traceback or timeout from the load. The tail also contains one unrelated `GET /v1/models -> 401` from another client (opencode CLI, not this test) - noted so it is not misread as a probe failure.

---

## 5. Findings

1. **Latency grows strongly with concurrency while throughput stays flat - saturation is visible.** guardrail-eval p50 went 11.8 -> 31.7 -> 61.0 -> 72.2 ms from c=1 to c=8 (6.1x), while throughput stayed in a noisy 58-90 req/s band (25/wall: 87, 58, 60, 90). pool-check p50 15.6 -> 45.2 ms and spend-snapshot 15.1 -> 59.7 ms from c=1 to c=4 (2.9x and 3.9x). The single-event-loop process is the bottleneck: queued requests wait on one loop, and sync DB work blocks it (PT-01 C.3/C.6, `evals/internal.py:156-160`). Short bursts make the throughput figures noisy; the latency growth is the robust signal.
2. **CPU is the constraint, not memory or connections.** The server burned 72.9-86.6% of one core at every guardrail level (including c=1, which includes background pipelines), and sync-handler endpoints used **>1 core** (113%) at c=4 via the threadpool - yet latency still rose 3-4x because the loop and DB/threadpool handoffs serialize.
3. **No errors anywhere.** 370 measured requests: 0 non-200, 0 timeouts, 0 5xx. The p95 threshold (500 ms) was never approached (worst level p95 150.2 ms).
4. **No memory growth.** +140 KB over 100 guardrail requests, +4 KB over 120 endurance requests (+0.03% total). The endurance window is too short to conclude leak-freedom.
5. **No connection growth observed after the run.** App pool 0 checked out, PG total 12 (mostly idle/background), Valkey p50 0.284 ms. Baseline before the run: UNMEASURED.
6. **Endurance drift is negative (improves), not positive.** Second-half p50/p95 are 16%/20% lower; no degradation signature in 120 requests. The cap (120 requests) was hit in 2.65 s, so this is not a time endurance test.
7. **Rust gateway liveness baseline is healthy**: p50 8.0 ms, p95 15.3 ms, 50/50 200s. Its data path is UNMEASURED.
8. **Cross-check with PT-01 holds**: c=1 p50s (11.8 / 15.6 / 15.1 ms) match PT-01's serial keep-alive p50s (12.5 / 19.2 / 13.9 ms) within dev-host noise, so the harness is not inflating or deflating numbers.

---

## 6. PASS/FAIL per level

Thresholds as stated in §2.4. All levels PASS the gated criteria; the saturation flag is reported separately.

| Series | c | p95 ms | Error rate | Verdict | Saturation flag (p95 vs c=1) |
|---|---|---|---|---|---|
| guardrail-eval | 1 | 14.78 | 0 | **PASS** | - |
| guardrail-eval | 2 | 43.15 | 0 | **PASS** | 2.9x |
| guardrail-eval | 4 | 88.71 | 0 | **PASS** | 6.0x |
| guardrail-eval | 8 | 150.20 | 0 | **PASS** (thresholds) | **10.2x - saturated** |
| pool-check | 1 | 21.94 | 0 | **PASS** | - |
| pool-check | 4 | 86.89 | 0 | **PASS** | 4.0x |
| spend-snapshot | 1 | 17.50 | 0 | **PASS** | - |
| spend-snapshot | 4 | 74.48 | 0 | **PASS** | 4.3x |
| endurance (guardrail-eval) | 2 | 47.53 | 0 | **PASS** | no upward drift |
| gateway-rs /health | 4 | 15.29 | 0 | **PASS** | - |

Interpretation: the service survives the bounded matrix cleanly (no errors, no leaks), but guardrail-eval at c=8 shows clear queueing saturation: 10x p95 for no throughput gain. That is a capacity finding, not a correctness failure.

---

## 7. Limitations (explicit)

- **Dev host, shared CPU**: other containers (provider-runtime at 45% in the stats sample) and tenants compete; absolute latencies carry **UNKNOWN** host-load noise. Ratios within a series are more trustworthy than absolute ms.
- **Small n**: 25 per level -> p95 is one sample; p99 is only reported for the 120-request endurance run. Percentile estimates are unstable at this size.
- **Short endurance**: the 120-request cap was hit in 2.65 s, so time-based latency drift, slow memory leaks and connection creep over minutes are **UNMEASURED**. No leak claim is made.
- **Shared keep-alive client**: production opens a new client per call (PT-01 measured ~2x p50), so real call latency is higher than these server-side numbers.
- **Empty-data paths**: guardrail-eval ran with no policies (0 SQL), pool-check with no pools (1 SQL), spend-snapshot on a random scope (2 SQL, zero rows). With real policies/pools, guardrail-eval can scale with laya timeouts (`laya.py:26-31`) - **UNMEASURED**.
- **CPU attribution**: `/proc/1` jiffies include background schedulers/pipelines; HZ=100 is assumed. Per-level CPU is an upper bound on probe-attributable CPU.
- **UNMEASURED / UNKNOWN**: `key-context` (needs a raw key; creating one is a write), Rust gateway data path (health only), PG/Valkey baseline before the run, host CPU count/steal, production traffic mix.
- **Single process**: only one uvicorn worker exists; multi-worker scaling is **UNMEASURED**.

---

## 8. Summary (10 lines)

1. Bounded matrix of 370 measured requests (c<=8, <=200/level, <=3 min) against read-only internal endpoints: **0 errors, 0 timeouts, 0 non-200**.
2. guardrail-eval p50: 11.82 / 31.73 / 60.99 / 72.22 ms at c=1/2/4/8 - **6.1x growth**, p95 10.2x at c=8 -> saturated.
3. pool-check p50 15.61 -> 45.17 ms and spend-snapshot 15.14 -> 59.70 ms from c=1 to c=4.
4. Throughput stayed ~58-90 req/s while latency grew -> single-event-loop queueing, not a warm-up artifact.
5. Server CPU 73-87% of one core for guardrail levels; sync endpoints reached 113% (threadpool) yet still slowed 3-4x.
6. No errors: worst level p95 was 150.2 ms, far under the 500 ms threshold (1% of the 50 s internal timeout).
7. Memory flat: +140 KB over the guardrail matrix, +4 KB over endurance (+0.03% total); leak-freedom **UNMEASURED** (endurance ended at 120 requests in 2.65 s).
8. Post-run: app pool 0 checked out, 12 PG sessions (6 idle, 1 active, 5 background), Valkey PING p50 0.284 ms - no held connections.
9. Endurance halves: p50 33.2 -> 27.9 ms, p95 51.3 -> 41.3 ms - **no upward drift**; one 418 ms first-half outlier.
10. Rust shadow gateway `GET /health` at c=4: p50 7.99 ms, p95 15.29 ms, 50/50 200s; its data path is **UNMEASURED**.

---

## Appendix A - Raw probe records

```json
{"endpoint": "guardrail-eval", "c": 1, "n": 25, "wall_s": 0.288, "status": {"200": 25}, "errors": 0, "err_rate": 0.0, "p50": 11.82, "p95": 14.78, "min": 7.13, "max": 15.21, "cpu_s": 0.21, "cpu_pct": 72.9, "rss_start_kb": 420880, "rss_end_kb": 420880, "rss_delta_kb": 0}
{"endpoint": "guardrail-eval", "c": 2, "n": 25, "wall_s": 0.431, "status": {"200": 25}, "errors": 0, "err_rate": 0.0, "p50": 31.73, "p95": 43.15, "min": 16.3, "max": 51.13, "cpu_s": 0.34, "cpu_pct": 78.8, "rss_start_kb": 420880, "rss_end_kb": 420900, "rss_delta_kb": 20}
{"endpoint": "guardrail-eval", "c": 4, "n": 25, "wall_s": 0.416, "status": {"200": 25}, "errors": 0, "err_rate": 0.0, "p50": 60.99, "p95": 88.71, "min": 32.11, "max": 97.64, "cpu_s": 0.35, "cpu_pct": 84.1, "rss_start_kb": 420900, "rss_end_kb": 420940, "rss_delta_kb": 40}
{"endpoint": "guardrail-eval", "c": 8, "n": 25, "wall_s": 0.277, "status": {"200": 25}, "errors": 0, "err_rate": 0.0, "p50": 72.22, "p95": 150.2, "min": 16.55, "max": 151.64, "cpu_s": 0.24, "cpu_pct": 86.6, "rss_start_kb": 420940, "rss_end_kb": 421020, "rss_delta_kb": 80}
{"endpoint": "pool-check", "c": 1, "n": 25, "wall_s": 0.4, "status": {"200": 25}, "errors": 0, "err_rate": 0.0, "p50": 15.61, "p95": 21.94, "min": 10.62, "max": 24.61, "cpu_s": 0.32, "cpu_pct": 80.0, "rss_start_kb": 421020, "rss_end_kb": 421020, "rss_delta_kb": 0}
{"endpoint": "pool-check", "c": 4, "n": 25, "wall_s": 0.328, "status": {"200": 25}, "errors": 0, "err_rate": 0.0, "p50": 45.17, "p95": 86.89, "min": 29.04, "max": 124.23, "cpu_s": 0.37, "cpu_pct": 113.0, "rss_start_kb": 421020, "rss_end_kb": 421108, "rss_delta_kb": 88}
{"endpoint": "spend-snapshot", "c": 1, "n": 25, "wall_s": 0.381, "status": {"200": 25}, "errors": 0, "err_rate": 0.0, "p50": 15.14, "p95": 17.5, "min": 12.52, "max": 18.96, "cpu_s": 0.28, "cpu_pct": 73.4, "rss_start_kb": 421108, "rss_end_kb": 421112, "rss_delta_kb": 4}
{"endpoint": "spend-snapshot", "c": 4, "n": 25, "wall_s": 0.373, "status": {"200": 25}, "errors": 0, "err_rate": 0.0, "p50": 59.7, "p95": 74.48, "min": 24.72, "max": 78.17, "cpu_s": 0.42, "cpu_pct": 112.7, "rss_start_kb": 421112, "rss_end_kb": 421124, "rss_delta_kb": 12}
{"endpoint": "guardrail-eval", "phase": "endurance", "c": 2, "cap": 120, "deadline_s": 120.0, "elapsed_s": 2.65, "overall": {"n": 120, "status": {"200": 120}, "errors": 0, "err_rate": 0.0, "p50": 30.68, "p95": 47.53, "p99": 70.23, "min": 17.17, "max": 417.81}, "first_half": {"n": 60, "status": {"200": 60}, "errors": 0, "err_rate": 0.0, "p50": 33.22, "p95": 51.3, "p99": 70.23, "min": 17.17, "max": 417.81}, "second_half": {"n": 60, "status": {"200": 60}, "errors": 0, "err_rate": 0.0, "p50": 27.9, "p95": 41.27, "p99": 44.01, "min": 18.28, "max": 46.2}, "cpu_s": 1.51, "cpu_pct": 56.9, "rss_start_kb": 421068, "rss_end_kb": 421072, "rss_delta_kb": 4}
{"endpoint": "gateway-rs GET /health", "c": 4, "n": 50, "status": {"200": 50}, "errors": 0, "err_rate": 0.0, "p50": 7.99, "p95": 15.29, "min": 4.13, "max": 17.6}
```

## Appendix B - Bounded commands used

```
docker compose ps
docker compose exec -T platform-workspace python -c "<load probe: httpx + asyncio semaphore, per-level /proc deltas>"
docker compose exec -T platform-workspace python -c "<pg_stat_activity count + engine.pool.status()>"
docker compose exec -T platform-workspace python -c "<Valkey PING x20 latency>"
docker compose stats --no-stream
docker compose logs --tail 30 platform-workspace
```

All read-only; no writes to Postgres, Valkey, Qdrant or the filesystem; no tokens or response bodies printed.
