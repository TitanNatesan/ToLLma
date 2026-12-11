# Microservice Performance Report (PT-01)

- **Lane**: PT-01 performance analysis
- **Repo / branch**: `/home/ond/Projects/ToLLms`, `rust-dev`
- **Date**: 2026-12-09
- **Mode**: code-derived call matrix (Part A), small serial probes (Part B), analysis (Part C), proposals (Part D). No code, compose or env changes; no data mutations; no commits.
- **Probe platform**: `tollms-platform-workspace` container (uvicorn, single process) against the live docker-compose stack on the same host.

Legend: every claim below is either `file:line` (code-derived) or a measured number from Part B. `UNKNOWN` = not determinable from the evidence; `UNMEASURED` = deliberately not probed (reason given).

---

## 0. Deployment topology observed (context for every number)

`docker compose ps` on 2026-12-09 showed: `postgres`, `valkey`, `qdrant`, `embd`, `tei`, `ocr`, `laya` and the three Python deployables `platform-workspace` (:8000), `provider-runtime` (:8102), `gateway-python-legacy` (:8101), plus the shadow Rust gateway (:8103).

Key nuance: the same gateway routers are mounted in **two** places.

- `platform-workspace` hosts platform + workspace + gateway routers in one process (`backend/apps/platform_app/main.py:171-223`).
- `gateway-python-legacy` hosts only the gateway surface (`backend/apps/gateway_app/main.py:134-137`).

Whether a cross-service HTTP edge is taken depends on which process serves the request:

- In `platform-workspace`, `PLATFORM_BASE_URL`/`WORKSPACE_BASE_URL` are intentionally unset (`docker-compose.yml:211-216`, DECOMP-SELF-001), so the client seams fall back to in-process calls.
- In `gateway-python-legacy` and `provider-runtime`, those URLs are set (`docker-compose.yml:96-100`, `172-176`), so the seams that have an HTTP branch take it.

The Rust edge (`rust/gateway`) is the only *current* consumer of several cutover seams (key-context, spend-snapshot, credential-mint, model-list: `rust/gateway/src/live.rs:274,319,553,511`); the Python gateway does not call them.

---

## Part A - Code-derived call matrix

### A.1 `gateway-python-legacy` -> platform / workspace / provider-runtime

Shared transport: `backend/src/tollms/services/clients/transport.py`.

| Property | Evidence |
|---|---|
| Base URLs from env (`PROVIDER_RUNTIME_BASE_URL`, `PLATFORM_BASE_URL`/`PLATFORM_WORKSPACE_BASE_URL`, `WORKSPACE_BASE_URL`) | `transport.py:29-50` |
| Internal auth: `Authorization: Bearer $INTERNAL_SERVICE_TOKEN` + `X-Request-ID`, `X-Service-Name/Version`, optional `X-Deadline-Ms`, `Idempotency-Key`, `X-Tollma-Session-Key` | `transport.py:53-82` |
| Unary timeout 50 s, **no retry loop** | `transport.py:25`, `85-123` |
| **New `httpx.AsyncClient` per call** (new connection pool / TCP connection each time) | `transport.py:106-115` |
| Sync callers under a running loop are executed in a **fresh thread with a fresh event loop** (`run_blocking`) | `transport.py:126-155` |

Edges (caller -> callee), with per-chat-request counts:

| # | Caller | Callee | Endpoint | Purpose | Timeout / retry | Count per chat request | Evidence |
|---|---|---|---|---|---|---|---|
| E1 | gateway `_enforce_chat_key` | workspace | `POST /internal/v1/guardrail-eval` (stage=pre) | pre-provider policy gate | 50 s / none | **1** | `api/gateway/_shared.py:699-710`; client `services/clients/workspace.py:126-138,155-173` |
| E2 | gateway `_guardrail_post` (non-stream) | workspace | `POST /internal/v1/guardrail-eval` (stage=post) | post audit, withhold on block | 50 s / none | **1** per completed turn | `api/gateway/chat_service.py:88-116,390-395` |
| E3 | generation finalize | workspace | `POST /internal/v1/guardrail-eval` (stage=post) | streaming post audit | 50 s / none | **1** per completed stream | `services/generation/finalize.py:297-298`; `services/generation/__init__.py:416-429` |
| E4 | gateway setup (estimate/cache/media) | workspace | `POST /internal/v1/model-entry` | pricing + prompt-cache plan | 50 s / none | **1** (memoized per Session per model) | `api/gateway/_shared.py:196-224,234,265,659`; client `workspace.py:21-32` |
| E5 | non-stream chat | workspace | `POST /internal/v1/model-entry` | finalize pricing | 50 s / none | **+1** (direct, bypasses memo) | `api/gateway/chat_service.py:354` |
| E6 | generation finalize | workspace | `POST /internal/v1/model-entry` | terminal pricing | 50 s / none | **+1** (background session, memo does not carry) | `services/generation/finalize.py:254` |
| E7 | gateway/public accounting | platform | `POST /internal/v1/ledger-append` (target=api_request_logs) | one API ledger row | 50 s / none | **1** per public API request | `api/public_gateway/_shared.py:85`; client `platform.py:127-139,142-177` |
| E8 | non-stream chat / generation | workspace | `POST /internal/v1/ledger-append` (target=request_logs) | one request ledger row | 50 s / none | **1** per terminal turn (+1 on failure) | `api/gateway/chat_service.py:423-449,527-544`; `services/generation/__init__.py:455-490` |
| E9 | gateway / generation | workspace | `enqueue_promptlog` -> prompt-log write | immutable prompt log | in-process today (URL deliberately ignored, CUTOVER) | **1** per terminal turn | `services/clients/workspace.py:176-187`; `api/gateway/chat_service.py:159,463`; `services/generation/__init__.py:389` |
| E10 | gateway key gate | platform | `POST /internal/v1/key-context` | key -> KeyContext | 50 s / none | **0 in Python** (defined, no caller) | client `platform.py:21-49`; only consumers are Rust `live.rs:274` |
| E11 | gateway policy | platform | `POST /internal/v1/pool-check` | budget-pool gate | n/a - always in-process | **0 HTTP** (1 in-process DB check) | `platform.py:112-124` (CUTOVER-only, ignores URL); `services/gateway/key_policy.py:378-396` |
| E12 | gateway | platform | `GET /internal/v1/spend-snapshot` | spend position | 50 s / none | **0 in Python** (no caller) | `api/budgets/internal.py:115-136`; Rust `live.rs:319` |
| E13 | gateway | platform | `POST /internal/v1/credential-mint` | mint single-use ref | 50 s / none | **0 in Python gateway** | `api/keys/internal.py:285-298`; Rust `live.rs:553` |
| E14 | gateway | provider-runtime | `POST /internal/v1/invoke` | provider execution | 50 s unary / none; SSE client `timeout=None` | **0 today** - requires a `credential_ref` the Python gateway never mints | `services/clients/provider_runtime.py:86-93,116-152,155-185,200`; Rust `upstream.rs:482` |

Additional provider-runtime edges:

- `provider_runtime.chat` falls back in-process when `credential_ref` is None (`provider_runtime.py:142-152`); `chat_stream` likewise (`179-184`); `call_endpoint` always uses `dispatch.call_endpoint` (`233-252`).
- Streaming HTTP branch opens its own client with `timeout=None` (`provider_runtime.py:200-207`) - no read timeout.

### A.2 `platform-workspace` internal seams and their DB work

All `/internal/v1/*` routes require `require_internal_auth` (service JWT or shared token, constant-time compare, fail-closed 503/401): `backend/src/tollms/api/internal_auth.py:95-106`. Routers mounted at `apps/platform_app/main.py:217-223`.

| Endpoint | Handler | DB / cache work | Evidence |
|---|---|---|---|
| `GET /internal/v1/key-context` | `keys/internal.py:133-147` | `authenticate`: Valkey tombstone GET + context GET; on miss 5 SQL (key + policy + ip_rules + model_permissions via selectinload + user), Valkey SET 30 s; then `_serialize` -> `org_cap_usd` (extra SQL only for org keys) | `api/keys/internal.py:88-130,142`; `services/api_keys/keys.py:27,375-438`; probe: **5 SQL cold, 0 SQL warm** (personal key) |
| `POST /internal/v1/key-context` | `keys/internal.py:157-216` | same, keyed by sha256 hash; malformed hash -> 422 | `keys/internal.py:170-216` |
| `POST /internal/v1/credential-mint` | `keys/internal.py:285-298` -> `235-257` | 1 Valkey SET (ref -> provider_id/request_id, TTL 60 s); fail-closed on store error | `keys/internal.py:246-256` |
| `POST /internal/v1/credential/redeem` | `keys/internal.py:301-342` | Valkey GETDEL (atomic single-use, `260-271`), provider row `db.get`, decrypt, 404/403/422 semantics | `keys/internal.py:320-342` |
| `GET /internal/v1/spend-snapshot` | `budgets/internal.py:115-136` | 2 SQL: ledger SUM + open-holds SUM; fail-open (0,0) | `services/budgets/pools.py:286-304`; probe: **2 SQL** |
| `POST /internal/v1/budget-reserve` | `budgets/internal.py:139-160` | INSERT hold row (idempotent on request_id) | `services/budgets/holds.py` via `create_hold` |
| `POST /internal/v1/budget-settle` | `budgets/internal.py:186-225` | `SELECT ... FOR UPDATE` + state machine + outbox row + commit | `budgets/internal.py:163-169,199-224` |
| `POST /internal/v1/budget-refund` | `budgets/internal.py:228-262` | same shape | `budgets/internal.py:239-261` |
| `POST /internal/v1/pool-check` | `budgets/internal.py:265-285` | 1 SQL matching pools (key+user+org), +1 SQL per matching pool, +1 event INSERT/COMMIT on breach; fail-open | `services/budgets/pools.py:145-174,221-236`; probe: **1 SQL** (no pools in DB) |
| `GET /internal/v1/model-entry` | `repository/internal.py:310-320` | requires `X-Request-ID`; registered-model lookup + repository lookup + pricing | `repository/internal.py:168-259`; probe: **2 SQL** |
| `POST /internal/v1/model-entry` | `repository/internal.py:337-372` | calls `model_entry` **then** `pricing_snapshot` which calls `model_entry` **again**, re-resolves the model, then `_prompt_caching` calls `find_for_model` again | `repository/internal.py:351-371,262-307,83,279-289`; probe: **5 SQL** |
| `POST /internal/v1/model-list` | `repository/internal.py:414-432` | one owner-scoped model query | `repository/internal.py:430-432` |
| `POST /internal/v1/ledger-append` | `request_logs/internal.py:361-394` | per target: dedupe SELECT + insert (+ outbox rows) + commit; api_request_logs commits inside engine + second SELECT; messages updates the row | `request_logs/internal.py:181-232,235-293,296-358` |
| `POST /internal/v1/guardrail-eval` | `evals/internal.py:155-210` | resolves policies, evaluates each (deterministic scan, then laya/openai/JEV with policy timeout), aftermath trigger/notify writes | `evals/internal.py:5-8,185-199`; probe: **0 SQL** in this DB (no policies) |
| `POST /internal/v1/summarize` | `conversations/internal.py:84-113` | conversation + path reads, compaction, **LLM call via provider adapter** | `conversations/internal.py:45-81`; `api/conversations/compaction.py:799` |
| `POST /internal/v1/prompt-log-append` | `request_logs/internal.py:508-542` | dedupe SELECT + capture insert (clip + Fernet encrypt) + commit | `request_logs/internal.py:466-505` |
| `GET /internal/v1/provider-entry` | `providers/internal.py:34-48` | `db.get(Provider)` | `providers/internal.py:40` |

Platform-workspace lifespan starts schedulers, background pipelines, the prompt-log queue and the cache: `apps/platform_app/main.py:101-122`.

### A.3 `provider-runtime` -> platform credential redeem

| Edge | Detail | Evidence |
|---|---|---|
| invoke -> credential resolve | `POST /internal/v1/invoke` resolves credentials before adapter construction | `apps/runtime_app/routers/invoke.py:54-56` |
| Local provider (default) | opens a DB session, `db.get(Provider)`, canonical decrypt, closes; **1 DB read per invoke** | `apps/runtime_app/credentials.py:70-111` |
| Broker provider (HTTP cutover) | `POST {PLATFORM_BASE_URL}/internal/v1/credential/redeem`, bearer service token, **5 s timeout, single attempt, no retry**; 404/410 -> NotFound, 403 -> Forbidden, other -> 503 | `credentials.py:114-116,119-169,171-221` |
| Broker provider (same-process) | Valkey GETDEL + provider row + decrypt | `credentials.py:223-262` |
| Wiring today | `LocalCredentialProvider` is the default; Broker is injected only in tests/cutover | `apps/runtime_app/main.py:63` |
| Runtime lifespan | Valkey only (probe cache); readiness does one Valkey ping | `apps/runtime_app/main.py:38-46,71-80` |
| Probe endpoint | `POST /internal/v1/probe` -> credential resolve + adapter validate/discover, cached in Valkey | `apps/runtime_app/routers/probe.py:37-93` |

So the redeem edge is **code-complete but inactive by default**: with `LocalCredentialProvider` there is no HTTP redeem, and the Python gateway never mints a ref (E13/E14 = 0).

### A.4 backend -> embd / ocr / laya / qdrant / valkey

All are outbound HTTP/Redis calls from the Python backend processes (platform-workspace or the monolith).

| Callee | Caller module | Endpoint / operation | Timeout | Retry | Expected count | Evidence |
|---|---|---|---|---|---|---|
| embd | `services/embeddings/client.py` | `POST /v1/embeddings`, `/v1/embed-image`, `GET /v1/status`, admin | **300 s** default | none | 1 per embedding batch / query / status call | `embeddings/client.py:30-37,62-68,73-116,118-124,131-168`; KB batching note `kb/indexing.py:37` |
| ocr | `services/ocr/client.py` | `POST /v1/extract`, `GET /v1/models`, `/health`, `/ready` | **120 s** default | none | 1 per document extraction | `ocr/client.py:35-57,52-70` |
| laya | `services/guardrails/laya.py` | `POST /evaluate` per guardrail policy; `GET /health` cached 30 s | policy `laya_timeout_ms` (default 5000, cap 30000) | none; semaphore 20 | 1 evaluate per policy per guardrail stage | `guardrails/laya.py:12,14-15,20-31,34-52,55-88` |
| qdrant | `services/kb/qdrant_store.py` | collection create, `PUT /points`, `POST /points/search`, delete, read-back | **30 s** default | none | 1 per upsert/search/delete operation | `kb/qdrant_store.py:143-155,168-170,186-192,194-210` |
| valkey | `services/cache/client.py`, `services/gateway/limits.py` | pooled Redis client; rate-limit INCR pipeline (+MGET); blacklist/locks | socket 2 s, pool 50 | none | 1 pipeline per policy check; GET per cache read | `cache/client.py:31-43`; `gateway/limits.py:207-214,287-306,564-572,869-906` |

### A.5 Per-request call budget (chat path, gateway-python-legacy, HTTP-cut active)

| Work | Count | Kind |
|---|---|---|
| Key authenticate | 1 | in-process (Valkey GET x2, DB on miss) |
| Guardrail pre | 1 | HTTP (E1) |
| Postgres spend fallback | 1+ | SQL (batched per cap) |
| Budget pool check | 1+ | SQL in-process (E11) |
| Valkey limits reserve | 1 | pipeline |
| Provider invoke | 1 | in-process adapter (E14 inactive) |
| Model-entry | 2 (stream) / 3 (non-stream) | HTTP (E4/E5/E6) |
| Guardrail post | 1 | HTTP (E2/E3) |
| Request-log append | 1 | HTTP (E8) |
| API-log append (public) | 1 | HTTP (E7) |
| Prompt log | 1 | in-process today (E9) |
| Valkey reconcile | 1 | pipeline |
| **Cross-service HTTP total** | **~4-5 (stream) / ~6-7 (non-stream)** | each with thread + loop + new connection |

---

## Part B - Measured latency

### B.1 Method

- Probes ran **inside `tollms-platform-workspace`** (`docker compose exec -T platform-workspace python`), serial, against `http://localhost:8000` for internal endpoints (platform-workspace serves them in-process), with `Authorization: Bearer $INTERNAL_SERVICE_TOKEN` read from the environment and never printed.
- Only status codes, content-length, and latency were recorded; **no response body was printed**.
- Warm-up/cold effects are visible because every series is reported with `min`/`max` and its first samples.
- Two rounds were run: round 1 (keep-alive client reused across requests, n=15/10) and round 2 (fresh client per request vs shared client, n=15 each). Total per compared endpoint across rounds: 30-45 tiny serial requests - still no load, but recorded honestly.
- Host load, CPU contention and other tenants' traffic are `UNKNOWN` (not measured); numbers are single-run medians, not a benchmark.

### B.2 Internal HTTP endpoints (platform-workspace, :8000)

Round 1, one keep-alive client (status 200 for all):

| Endpoint | n | p50 ms | p95 ms | min / max ms | content-length |
|---|---|---|---|---|---|
| `POST /internal/v1/key-context` (cache warm after 1st) | 15 | 10.79 | 192.80 | 8.26 / 615.04 | 1504 B |
| `GET /internal/v1/spend-snapshot` | 15 | 13.90 | 28.01 | 12.16 / 58.13 | 153 B |
| `GET /internal/v1/model-entry` | 15 | 19.36 | 128.75 | 13.68 / 359.41 | 661 B |
| `POST /internal/v1/pool-check` | 10 | 19.15 | 31.31 | 16.39 / 36.64 | 47 B |
| `POST /internal/v1/guardrail-eval` (pre, short text) | 10 | 12.54 | 52.02 | 9.93 / 77.40 | 59 B |

Round 2, **fresh client per request** (what `internal_post` does in production, `transport.py:106`) vs **shared keep-alive client**:

| Endpoint | Mode | n | p50 ms | p95 ms | min / max ms |
|---|---|---|---|---|---|
| `spend-snapshot` | fresh/call | 15 | 47.37 | 139.45 | 39.87 / 245.18 |
| `spend-snapshot` | shared | 15 | 21.69 | 32.21 | 18.82 / 40.62 |
| `model-entry` | fresh/call | 15 | 48.55 | 73.06 | 42.18 / 77.84 |
| `model-entry` | shared | 15 | 25.38 | 38.05 | 22.56 / 56.72 |
| `key-context` | fresh/call | 15 | 39.65 | 79.22 | 34.57 / 90.25 |
| `key-context` | shared | 15 | 16.75 | 18.82 | 14.07 / 20.02 |

Observation: a new connection per call roughly **doubles** p50 for the same in-process endpoint. The first request after idle also pays a one-off penalty (e.g. 615 ms key-context, 359 ms model-entry in round 1).

SQL executed per endpoint call (counted with a `before_cursor_execute` listener, same process, direct handler calls - read-only):

| Handler | SQL statements |
|---|---|
| `POST /key-context` first call (cache miss) | **5** |
| `POST /key-context` second call (cache hit, personal key) | **0** |
| `GET /spend-snapshot` | **2** |
| `GET /model-entry` | **2** |
| `POST /model-entry` | **5** |
| `POST /pool-check` | **1** (no pools exist) |
| `POST /guardrail-eval` (pre) | **0** (no policies) |

UNMEASURED with reasons:

- `GET /internal/v1/key-context` with a real raw key - raw keys are not stored (only hashes exist) and creating one would be a write; the hash-based `POST` variant was measured instead.
- `credential-mint` - would write a Valkey ref; `credential/redeem` needs a minted ref. Both are writes, so neither was probed.
- `ledger-append`, `budget-reserve/settle/refund`, `summarize`, `invoke`, `probe` - write rows, call an LLM, or call providers, so not probed.
- `model-list` - read-only but not in the PT-01 probe list.

### B.3 Postgres, Valkey and sidecars (from platform-workspace)

| Probe | n | p50 ms | p95 ms | min / max ms | Status |
|---|---|---|---|---|---|
| Postgres `SELECT 1` | 10 | 0.85 | 1.31 | 0.40 / 1.48 | ok |
| Postgres key-context hot read (`api_keys` + policy + ip_rules + permissions) | 10 | 8.27 | 364.68 | 6.39 / 654.88 | ok |
| Valkey `PING` | 10 | 0.29 | 0.38 | 0.24 / 0.40 | PONG |
| embd `GET /ready` | 10 | 3.04 | 66.82 | 1.98 / 112.51 | 200, 71 B |
| tei `GET /health` | 10 | 1.04 | 2.54 | 0.93 / 3.62 | 200, 0 B |
| ocr `GET /ready` | 10 | 1.96 | 6.53 | 1.55 / 8.96 | 200, 14 B |

The key-context query p95/max is a **cold-connection outlier** (first sample 654.88 ms; steady-state samples 6-9 ms - the same shape as the HTTP cold starts). `SELECT 1` at 0.85 ms is the warm round trip baseline; the key-context query is ~8 ms because it is 4 SELECTs (main + 3 selectinload).

Sidecar readiness probes are warm-path numbers: embd's first `/ready` took 112 ms, then 2-3 ms. These do not measure inference (embd `/ready` does no inference, `docker-compose.yml:291-293`).

---

## Part C - Analysis (only findings supported by A + B)

### C.1 Duplicate / N+1 calls per request

1. **Model-entry resolved 2-3 times per chat request.** Setup memoizes per SQLAlchemy Session (`_shared.py:196-224`), but `chat_service.py:354` bypasses the memo and `finalize.py:254` runs in the generation's own background session, where the memo does not exist. In HTTP-cut each is a full POST + thread + connection.
2. **The `POST /model-entry` handler resolves the same model twice and the repository lookup up to four times**: `model_entry` (`repository/internal.py:351`), `pricing_snapshot` -> `model_entry` again (`355`, `271`), a re-resolution (`279`/`283`), `find_for_model` (`289`), then `_prompt_caching` -> `find_for_model` (`371`, `83`). Measured: **5 SQL vs 2 for the GET**.
3. **Key-context cache hit still pays the full HTTP path** (auth dependency, pydantic validation, serialization, 1504 B JSON, new connection): measured 0 SQL but 16.75 ms p50 shared / 39.65 ms fresh. The tombstone + context Valkey GETs are the only remaining work (`keys.py:397-411`).
4. **Postgres spend + pool check both run per request** inside `enforce_chat_policy` (`key_policy.py:321-328`): at least 2 extra SQL statements plus the Valkey pipeline, serially, before the provider call.
5. **`_repo_for` memo only helps within one Session**; any code path that opens a new session (background generation, `_MediaGenerationAdapter` at `_shared.py:365`) re-resolves.

### C.2 Sequential dependencies

The chat path is a strict chain: key auth -> model resolve -> guardrail **pre** -> key policy (Postgres spend -> pool check -> Valkey reserve) -> provider call -> model-entry/finalize -> guardrail **post** -> request log -> prompt log -> reconcile (`chat_service.py:320-477`, `_shared.py:676-723`). Guardrail pre is on the critical path before provider I/O (`_shared.py:699-710`), and the terminal ledger writes are awaited before the response returns (`chat_service.py:423-450`). Nothing independent is overlapped (e.g. guardrail post, request-log append, prompt log, API log are independent but serial).

### C.3 Serialization cost

- **New `httpx.AsyncClient` per call** in `transport.py:106`, `provider_runtime.py:200`, `embeddings/client.py:74,91`, `ocr/client.py:54`, `laya.py:41,65`, `qdrant_store.py:153-155`. Measured cost: p50 roughly doubles (47.4 vs 21.7 ms; 48.6 vs 25.4; 39.7 vs 16.8).
- **Thread + event-loop hop per sync seam call under an async request** (`transport.py:139-155`): every model-entry, guardrail, ledger call from an async gateway handler runs in a new thread with a new loop, then joins.
- **Sync SQLAlchemy in `async def` handlers** blocks the single uvicorn event loop (platform-workspace runs one process, `docker-compose.yml:205`): e.g. spend-snapshot 2 SQL = 13.9 ms p50 on-loop; guardrail-eval is `async def` with a sync Session (`evals/internal.py:156-160`).
- JSON payloads are small (47-1504 B measured), so encode/decode is not the cost - connection and thread setup is.

### C.4 Timeout / retry amplification

- `internal_post` has a **50 s** timeout and no retries (`transport.py:25,85-123`); a stalled sibling holds the request for 50 s.
- Streaming invoke sets `timeout=None` (`provider_runtime.py:200`): a hung stream holds the connection indefinitely; cancellation relies on client disconnect/close (`driver.py:189-203`).
- Credential redeem: 5 s, single attempt (`credentials.py:116,181`).
- Guardrail-eval evaluates each applicable policy in order (`evals/internal.py:5-8`); laya allows up to 5 s per policy (`laya.py:26-31`), so pre-provider latency scales with policy count (n x 5 s worst case) before any LLM escalation. UNKNOWN: policy count in production.
- Self-call deadlock is documented: pointing platform-workspace's own URLs at itself would give a 50 s ReadTimeout/502 on every generation (`docker-compose.yml:211-216`).

### C.5 Connection reuse

- **HTTP: none** - a client per call (refs in C.3). Only the Rust edge, DB and Valkey reuse connections.
- **DB: pooled** engine with `pool_pre_ping=True` (`db/session.py:8-10`), so the ~654 ms cold sample is a stale connection being replaced, then reused.
- **Valkey: pooled** Redis client, max 50 connections, 2 s socket timeout (`cache/client.py:31-43`).

### C.6 Backpressure / cancellation

- Single uvicorn process per service (`docker-compose.yml:93,169,205`) - all concurrent requests share one event loop; blocking sync work (DB in async handlers, `run_blocking` join up to 55 s, `transport.py:152`) can starve everything.
- Streaming cancel propagates as close + Valkey cancel flag (`driver.py:189-203`); the HTTP-cut stream client has no read timeout (C.4).
- Ledger appends are synchronous in the response path; prompt-log is queued (`promptlog_queue.start()` in `gateway_app/main.py:59`, `platform_app/main.py:116`).
- `internal_post` raises on any non-2xx and callers treat it per §3 fail polarity (`transport.py:116`, `platform.py`/`workspace.py` docstrings) - no circuit breaker on the Python internal client (`services/reliability/breaker.py` is used for provider dispatch, not for internal HTTP).

---

## Part D - Optimization proposals (not implemented)

Ordered by expected impact / risk. Expected impact cites measured numbers where available.

1. **One long-lived `httpx.AsyncClient` per process (per event loop) for internal calls.**
   - Impact: measured p50 47.4 -> 21.7 ms (spend-snapshot), 48.6 -> 25.4 (model-entry), 39.7 -> 16.8 (key-context), i.e. roughly 20-25 ms saved per cross-service call; with 4-7 calls per chat request that is ~80-175 ms per request.
   - Risk: pool sizing, stale connections (needs a retry/backoff policy), and loop affinity (each `run_blocking` thread has its own loop - a per-loop client registry or removal of the thread hop is required). Evidence: `transport.py:106,139-155`.

2. **Remove the thread + fresh event loop hop for sync seams called from async handlers.**
   - Either make the call sites `await` async client functions, or use a sync `httpx.Client` from sync code. Impact: eliminates one thread create/join and two context switches per seam call (not separately measured; the fresh-vs-shared gap in B.2 is an upper-bound indicator).
   - Risk: touches many call sites (`_shared.py`, `chat_service.py`, `generation/*`); behavior must stay identical.

3. **Resolve model-entry once per request and pass it through.**
   - Impact: 2-3 HTTP calls collapse to 1 (stream: E4+E6; non-stream: E4+E5+E6), saving ~25-50 ms per request at measured p50, plus one background-session lookup per streamed turn.
   - Risk: pricing staleness within a request (already bounded by the request lifetime and pin semantics); needs a `GenerationSpec` field.

4. **Collapse the duplicate resolution inside `POST /model-entry`.**
   - Impact: 5 SQL -> 2 (measured), i.e. one fewer full lookup per call; relevant to every Rust-gateway request that uses this endpoint.
   - Risk: low - pure refactor of `repository/internal.py:337-372` to compute the entry once and derive the snapshot from it.

5. **Move independent terminal writes off the response path / batch them.**
   - Guardrail post, request-log append, API-log append, prompt log are independent (E2/E3, E7/E8, E9). Batch into one internal call or enqueue via the existing outbox (`services/outbox`).
   - Impact: removes 2-3 serial round trips from tail latency (~25-75 ms at measured p50 per HTTP call, more at p95).
   - Risk: audit ordering and fail-open semantics must be preserved; the ledger is idempotent per request_id (`request_logs/internal.py:16-33`).

6. **Key-context: cache the compiled serialized context in the gateway process.**
   - Impact: removes one cross-service call per request when the HTTP cut is active (E10 is 0 today, nonzero in the Rust cutover); the server-side cache hit is already 0 SQL, so the whole cost is transport (16.8-39.7 ms measured).
   - Risk: 30 s TTL + tombstone already bound staleness (`keys.py:27,30,397`); must keep the tombstone check.

7. **Bound guardrail pre latency.**
   - Deterministic scan first (already the order, `evals/internal.py:5-8`), then external evaluators with a per-stage total budget rather than n x 5 s. Impact: bounds pre-provider latency; current worst case scales with policy count.
   - Risk: policy coverage vs. fail-open/fail-closed `failure_action` semantics.

8. **Give the HTTP-cut stream client an idle read timeout.**
   - Impact: prevents indefinite connection hold on a hung provider stream (`provider_runtime.py:200`); no measured latency claim.
   - Risk: false interrupts on long time-to-first-token - use a generous idle timeout, not a total one.

9. **Replace ledger dedupe SELECT-then-INSERT with the existing unique index + `ON CONFLICT` adopt.**
   - Impact: one SQL round trip less per ledger append (`request_logs/internal.py:186-188,241`); small vs. transport costs.
   - Risk: the partial unique indexes differ per target; must keep the adopt-not-conflict response shape.

10. **Sidecar clients: reuse connections too** (embd, ocr, laya, qdrant).
    - Impact: readiness probes measured 1-3 ms warm; connection setup dominates small operations. Low absolute gain unless KB ingest/search is hot.
    - Risk: low.

---

## Summary (10 lines)

1. In `gateway-python-legacy` a chat request fans out ~4-5 (stream) to ~6-7 (non-stream) cross-service HTTP calls to platform/workspace (`_shared.py:703`, `chat_service.py:354,390,423`, `finalize.py:254,298`, `generation/__init__.py:465`).
2. Every internal call builds a **new `httpx.AsyncClient`** (`transport.py:106`); measured p50 roughly doubles vs a shared client (47.4 -> 21.7 ms spend-snapshot, 48.6 -> 25.4 model-entry, 39.7 -> 16.8 key-context).
3. Sync seams called from async handlers add a **thread + fresh event loop per call** (`transport.py:139-155`).
4. **Model-entry is resolved 2-3x per chat request** (setup memo, direct chat call, background finalize) and the POST handler resolves it twice internally (5 SQL vs 2 measured).
5. Platform internal endpoints are cheap server-side: spend-snapshot 2 SQL, pool-check 1 SQL, key-context 5 SQL cold / 0 warm, guardrail-eval 0 SQL with no policies.
6. Measured server-side p50 (keep-alive): key-context 10.8, spend-snapshot 13.9, model-entry 19.4, pool-check 19.2, guardrail-eval 12.5 ms.
7. Postgres warm round trip 0.85 ms; the key-context hot read is ~8 ms p50 (4 SELECTs) with cold-connection spikes up to 655 ms; Valkey PING 0.29 ms.
8. Sidecars are fast when warm: embd /ready 3.0, tei /health 1.0, ocr /ready 2.0 ms p50.
9. Guardrail pre sits on the critical path before provider I/O; worst-case latency scales with policy count x 5 s laya timeout (`laya.py:26-31`).
10. Top proposals: shared HTTP client (measured ~2x), drop the thread hop, resolve model-entry once, de-duplicate the POST handler, and batch terminal ledger writes.
