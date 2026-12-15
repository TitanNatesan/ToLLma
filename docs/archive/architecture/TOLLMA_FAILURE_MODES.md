# ToLLma Failure Modes

> Companion to `TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md` (connection truth) and
> `TOLLMA_ARCHITECTURE_QUALITY_REVIEW.md` (verdict + register). This file owns the
> **failure-mode / recovery** diagrams for the doc set (the review owns the
> current-state C4). Polarity vocabulary: **fail-closed** (deny/degrade the request),
> **fail-open** (serve without the dependency), **best-effort** (try, count, move on),
> **advisory** (local state, rebuilds from traffic). Evidence is `file:line`; anything
> not traced here is marked Unverified, never drawn as fact.

## 1. Per-mode table

| # | Mode | Behavior | Polarity | Evidence `file:line` |
|---|---|---|---|---|
| F-01 | Postgres unreachable | Requests fail closed; no SQLite fallback; deployables gate on healthy PG | fail-closed | `docker-compose.yml:15-40` (PG service + health) · `db/session.py:20-28` (single QueuePool, `pool_pre_ping`) · `qdrant_store.py:172` (raise pattern for unreachable deps) |
| F-02 | Valkey unreachable | Cache/locks/streams bypass or degrade; breaker advisory state rebuilds from traffic; single-use `GETDEL` consume degrades (Lua fallback) | split: fail-open (advisory) / degraded (consume, locks, streams) | `services/reliability/breaker.py:3-6` (no Valkey needed) · `services/cache/manager.py:105-122` (GETDEL + fallback) · `backend/apps/runtime_app/main.py:77` (Valkey best-effort bypass) |
| F-03 | Qdrant unreachable | Request fails closed (`ValidationError`); never boot-gating; live tests SKIP | fail-closed per request | `services/kb/qdrant_store.py:52-57` (probe + SKIP), `:146-176` (raise on unreachable) |
| F-04 | embd / TEI unreachable | Embedding path errors; TEI auto/ST-fallback where configured; never boot-blocking | fail-closed per request / degraded | `services/embeddings/client.py:63-67` (300 s default, per-call client) · compose `embd:302-355`, `tei:361-390` (internal-only) |
| F-05 | OCR unreachable | Extraction degrades; capability-gated | degraded per request | `services/ocr/client.py:36-84` (`INTERNAL_OCR_TOKEN`, capability gate per connection doc §12) |
| F-06 | laya unreachable | Guardrail eval errors; request fails closed or falls back per guardrail kind (laya vs `openai_moderation` vs jev) | fail-closed per request | `services/guardrails/laya.py:1-67` (`POST {LAYA_URL}/evaluate`) · `models/guardrail.py:49-50` (`openai_moderation` kind) |
| F-07 | Provider 5xx / timeout / rate-limit | Bounded retry pre-first-byte only (safe codes), then breaker counts; open breaker fail-closes 30 s with retryable 502; half-open single probe | fail-closed (retryable) | `services/reliability/breaker.py:64-68` (retryable codes), `:90-92` (5 / 30 s / 3 attempts), `:137-195` (retry + breaker) · `rust/gateway/src/breaker.rs:1-4`, `:33-34` (parity) |
| F-08 | Mid-stream provider cut | No retry after first byte; SSE-drop interrupt envelope (retryable, id-correlated, content-free); terminal outcome feeds breaker; cancel propagates as close + Valkey flag | fail-closed stream (no silent truncate) | `rust/gateway/src/upstream.rs:364` (no retry after first byte) · `services/reliability/breaker.py:307` (SSE-drop envelope) · `services/clients/provider_runtime.py:170` (cancel propagation) · `services/generation/__init__.py:358-366` (no-mid-retry feed) |
| F-09 | Duplicate / replayed delivery | Outbox replays across XADD→mark crash window; consumers dedupe on `(request_id, event_id)`; promptlog partial unique index collapses redeliveries | at-least-once + dedupe | `services/outbox/relay.py:3-9`, `:209-219` (replay + dedupe contract) · `services/prompt_logging/queue.py:10-12` (`uq_prompt_logs_request_delivery`) |
| F-10 | Poison outbox row | Row fails XADD every pass forever; no attempt cap; stays unpublished, retried each pass | at-least-once, operator-owes-triage (no DLQ) | `services/outbox/relay.py:59` (no cap) · `:8-9` (unpublished == pending) |
| F-11 | Promptlog overload / PG pressure | 1 retry, then drop + metric; full queue (1000) drops with throttled warning; dead worker falls back to sync capture | best-effort fail-open (ledger never blocks generation) | `services/prompt_logging/queue.py:7-8` (1 retry/drop), `:30-36` (1000 cap + worker), `:14-16` (sync fallback), `:44-49` (throttled warn) |
| F-12 | Scheduler contention / missed tick | Lock-guarded jobs skip on contention; upsert-only repo sync never deletes; next tick resumes | skip-on-contention (no pile-up) | `services/cache/keys.py:3-4` (`tollma:lock:*` registry) · `services/evals/worker.py:126-133` (`SKIP LOCKED` claim pattern) · `backend/apps/platform_app/main.py:112-113` (ownership log) |
| F-13 | Auth / credential failure | Internal routes 401/403 (`require_internal_auth` + N-01 caller gates); single-use refs atomically burned via `GETDEL` (mismatch → None, never reused) | fail-closed | `api/internal_auth.py:95-106` (gate) · `api/keys/internal.py:263-267` (GETDEL burn), `:295-328` (N-01 403s) · `services/cache/manager.py:105-122` |
| F-14 | KEK compromise / rotation window | Envelope `{"kid","ct"}` decrypt selects KEK; previous-KID single-retry fallback; default still frozen v1 until runbook | fail-closed (InvalidToken) outside window | `core/crypto.py:8-17` (envelope + window), `:40-76` (env seams), `:95-101` (kid introspection) |
| F-15 | Egress / SSRF attempt | Request-time URL re-validation per dial; redirects off; Bedrock dial allowlist | fail-closed per dial | `services/gateway/adapters/base.py:13-20`, `:218` · `services/gateway/adapters/bedrock.py:26` |
| F-16 | Oversize media / stream abuse | Media idempotency cap 256 KiB enforced at gateway validation | fail-closed (413-class) | `api/public_gateway/idempotency.py:40` (`MEDIA_IDEM_MAX_BYTES = 256 * 1024`) · `api/public_gateway/_shared.py:1024` (sum check) |
| F-17 | Process crash / SIGTERM drain | Rust 25 s post-signal drain under 30 s grace; backend 10 s bounded joins; in-flight SSE cancels on drain expiry | bounded drain, then hard stop | `rust/gateway/src/main.rs:20-28`, `:45-47`, `:70-77` · `backend/apps/gateway_app/main.py:92` · `api/lifespan.py:41` |
| F-18 | Restart with in-flight work | Gateway sweep `QUEUED/RUNNING -> FAILED`; outbox unpublished replay; promptlog sync fallback; breaker advisory rebuild | reclaim on boot | `backend/apps/gateway_app/main.py:71-93` (sweep) · `services/generation/__init__.py:32-33`, `:523` (`sweep_stale_running`) · `services/outbox/relay.py:8-9` · `services/prompt_logging/queue.py:14-16` |
| F-19 | Internal HTTP 5xx during cutover | 50 s unary SLO, no transport retry; error raises to caller (same-process fallback path identical) | fail-closed to caller | `services/clients/transport.py:38` (50 s), `:15-16` (no retry), `:134-152` (raise on shape/transport error) |
| F-20 | Spend-snapshot backend absent | Snapshot read returns `(0, 0)` instead of raising; Rust edge falls back to Valkey-lifetime counters that over-deny, never under | split: snapshot read fail-open / spend gate fail-closed (degraded accuracy) | `api/budgets/internal.py:122` (fail-open 0) · `services/budgets/pools.py:290-295` (polarity in caller) · `rust/gateway/src/live.rs:51-68` (Valkey fallback over-denies; misconfigured 503) · scope `SPEND_SNAPSHOT_URL` unset behavior per connection doc §12 |

Unverified in this pass (carried from scope, no row above): exact Qdrant
collection-name sanitizer failure shape; Bedrock credential-path failure;
Google-OAuth/SMTP/GeoIP degraded-mode specifics; `tollma:events` consumer-side
loss window under trim pressure; 4 MiB-class stream-cap enforcement site.

## 2. Failure-mode / recovery diagram

Legend: solid = live path, dotted = degraded/borrowed path, `[brackets]` = owning deployable.

```mermaid
flowchart TB
    subgraph TRIG["Trigger"]
        TDEP["dependency down / timeout<br/>provider 5xx / poison row / SIGTERM"]
    end
    subgraph CLASS["Classify at the edge"]
        C1["retryable pre-first-byte?<br/>TIMEOUT RATE_LIMITED MODEL_UNAVAILABLE<br/>breaker.py:64-68"]
        C2["bytes already streamed?<br/>upstream.rs:364 YES = never retry"]
        C3["policy/auth/shape error?<br/>never retry breaker.py:72-79"]
    end
    subgraph PROTECT["Protect"]
        B1["breaker count 5 fails<br/>breaker.py:90"]
        B2["open 30s fail-closed 502<br/>breaker.py:91 + half-open probe"]
        B3["idempotent replay key<br/>request_id match-gate<br/>transport.py:98"]
    end
    subgraph DEGRADE["Degrade by polarity"]
        D1["PG down = fail-closed<br/>no fallback"]
        D2["Valkey down = advisory fail-open<br/>consume/locks degraded"]
        D3["Qdrant/sidecar down =<br/>fail-closed per request"]
        D4["ledger pressure = best-effort<br/>promptlog 1000-drop / outbox replay"]
    end
    subgraph RECOVER["Recover"]
        R1["restart sweep QUEUED/RUNNING to FAILED<br/>gateway_app/main.py:71-93"]
        R2["outbox unpublished replay<br/>relay.py:8-9"]
        R3["breaker rebuilds from traffic<br/>breaker.py:3-6"]
        R4["Rust 25s / backend 10s<br/>bounded drain"]
    end
    TDEP --> C1 --> C2 --> C3 --> B1 --> B2 --> B3
    B3 --> D1
    B3 --> D2
    B3 --> D3
    B3 --> D4
    D1 --> R1
    D2 --> R3
    D3 --> R1
    D4 --> R2
    R1 --> R4
    R2 --> R4
    R3 --> R4
```

## 3. Shutdown / drain sequence

```mermaid
sequenceDiagram
    participant ORCH as orchestrator<br/>(compose, 30s grace)
    participant RS as gateway-rs<br/>(tokio serve)
    participant PY as gateway-py / platform<br/>(uvicorn lifespan)
    participant DRV as generation drivers
    participant THR as worker threads<br/>(outbox/KB/promptlog)
    participant SCH as schedulers<br/>(APScheduler)
    ORCH->>RS: SIGTERM/SIGINT
    RS->>RS: pull graceful trigger<br/>drain remainder under 25s<br/>main.rs:45-47
    RS->>DRV: cancel SSE/stream bodies<br/>on drain expiry
    ORCH->>PY: SIGTERM
    PY->>DRV: shutdown_tasks(reason)<br/>await asyncio.wait 10s<br/>gateway_app/main.py:92
    PY->>THR: bounded joins<br/>in-flight work completes<br/>lifespan.py:92-93
    PY->>SCH: jobs/repository shutdown<br/>lifespan.py:71-72
    PY->>PY: sweep stale QUEUED/RUNNING<br/>to FAILED<br/>gateway_app/main.py:93
    PY->>ORCH: exit (before grace expiry)
    RS->>ORCH: exit (before 30s SIGKILL)
```

Notes:

- The 25 s Rust budget starts **at the signal**, not at boot (`main.rs:20-28`); a
  boot-scoped timer would expire ~25 s later and drop a healthy server.
- Settle-after-shutdown is attempted but never blocks drain expiry.
- Platform never sweeps generations (A-03: gateway owns the sweep;
  `platform_app/main.py:109-110`, `:130-131`).

## 4. Restart-recovery matrix

| Restarted component | In-flight state at crash | Recovery action (automatic) | Owner | Evidence `file:line` | Residual risk |
|---|---|---|---|---|---|
| gateway-py | `QUEUED`/`RUNNING` rows, live drivers, queued promptlogs | stop drivers (10 s) → sweep rows to `FAILED` → worker resumes; dead-worker promptlogs fall back to sync capture | gateway lifespan | `backend/apps/gateway_app/main.py:59-93` · `api/lifespan.py:33-49` · `queue.py:14-16` | drains on graceful stop (`stop()` joins a bounded 10 s; `_loop` exits only when empty: `queue.py:137-149,176-187`); worker-down enqueues fall back to sync capture (`queue.py:245-247`); residual = bounded drops under PG pressure (full-queue + 1-retry drops), not crash loss |
| platform-workspace | unpublished outbox rows, `queued/running` KB jobs, scheduler locks | unpublished rows replay on next relay pass; KB jobs re-claimed; locks expire | platform lifespan | `services/outbox/relay.py:8-9` · `ingestion.py:455-485` · `keys.py:3-4` locks | poison row replays forever (F-10, no DLQ); trimmed stream entries missed by slow consumers |
| provider-runtime | probe cache, in-flight invoke | Valkey probe cache is best-effort (bypass); invoke has no durable state — client retries | runtime lifespan | `backend/apps/runtime_app/main.py:5,77` | none durable; caller sees 502/504 and retries pre-first-byte |
| gateway-rs | breaker map, limits/idem keys (Valkey), in-flight proxied streams | breaker rebuilds from traffic; Valkey keys persist; streams cancel on drain expiry | rust serve + Valkey | `rust/gateway/src/breaker.rs:115-137` · `store.rs:195-382` · `main.rs:20-28` | post-restart cold breaker admits full traffic until 5 fails re-trip |
| postgres | committed rows (durable) | deployables reconnect via `pool_pre_ping`; no app replay needed | all DB-touching deployables | `db/session.py:20-28` | downtime window = fail-closed for all PG reads/writes (F-01) |
| valkey | cache/sessions/locks/stream entries | repopulate from PG on demand; locks re-acquired; stream trimmed at ~100k | each client manager | `services/cache/*` · `relay.py:49-52` | session/ratelimit/idempotency windows reset; spend fallback less accurate until counters rebuild |
| qdrant / embd / tei / ocr / laya | vectors / model caches / in-flight evals | reconnect per request; model volumes persist; in-flight request fails closed | platform clients | `qdrant_store.py:52-57` · compose volumes `qdrant_data/embd_model_cache/ocr-model-cache/laya_model_cache` | none durable; per-request 503/degraded until healthy |
