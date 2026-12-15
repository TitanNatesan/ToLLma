# ToLLma Architecture Quality Review

> Scope: quality verdict over the service-connection architecture described in
> `docs/architecture/TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md` (frozen connection
> map; this file reviews it, never edits it). Every claim below was spot-checked
> against `docker-compose.yml`, `backend/apps/*`, `backend/src/tollms/**`, and
> `rust/gateway/src/**` before writing; unverified items are labeled as such.
> No findings are invented: each register entry carries `file:line` evidence.

## 0. Classification legend

| Class | Meaning |
|---|---|
| Implemented | Live in code today, evidence cited |
| Partial | Live but incomplete / single-process / advisory |
| Profile-gated | Live only under a compose profile (`monolith`, `rust-gateway`) |
| Planned | Designed / CUTOVER-noted, not active |
| Unverified | Stated in scope, not traced to a call site in this pass |
| Deprecated | Superseded, kept for rollback only |

## 1. Verdict summary

The split is **sound but half-cut-over**: the HTTP seam (`/internal/v1/*`, JWT-or-token,
N-01 caller gates, 50 s SLO) is fully specified and the Rust shadow runs the full
authenticate→reserve→invoke→settle→ledger pipeline, yet **all production traffic still
flows through same-process fallbacks** — the Python deployables leave
`PLATFORM/WORKSPACE_BASE_URL` unset by design and CUTOVER-only callers ignore the URLs
even when set. Data ownership is clean on paper (PG system of record, Valkey
cache/locks/streams, Qdrant vectors-only) with one load-bearing exception: the
provider-runtime **borrows the monolith `SessionLocal`** until CUTOVER. Reliability
defaults to **fail-closed per request, fail-open per ledger** (promptlog/outbox never
block generation), which is the right polarity but leaves DLQ/consumer gaps
unowned. The single biggest risks are (a) the **shared QueuePool + borrowed sessions**
coupling the split deployables to one process, (b) **per-call HTTP clients** on the
hottest sidecar paths, and (c) **no distributed state** (breaker/registry/generation
are single-process and rebuild from traffic). Nothing below blocks the current
dev-grade topology; items marked High matter at cutover/production time.

## 2A. Service boundaries

- **Monolith superset ambiguity (Profile-gated).** `backend` mounts all routers opt-in
  (`docker-compose.yml:43` `profiles: ["monolith"]`) and double-claims the host port
  with `platform-workspace` (`docker-compose.yml:52` vs `:241`, both `...:8000`);
  profile-gating makes this safe but the monolith remains a silent superset of every
  seam it will later call over HTTP.
- **Platform over-mount (Implemented).** `backend/apps/platform_app/main.py:7-9`
  documents that the platform lifespan owns ALL schedulers, workspace background
  consumers (outbox relay, KB ingest), and KB purge backends — the widest lifespan of
  any deployable.
- **Gateway-only lifespan (Implemented).** Generation ownership sits in the gateway:
  `backend/apps/gateway_app/main.py:17` (restart sweep `QUEUED/RUNNING -> FAILED`),
  `:59-93` lifespan + 10 s bounded `asyncio.wait` on shutdown; platform explicitly
  must NOT sweep (`backend/apps/platform_app/main.py:109-110`, `:130-131` A-03 rule;
  `api/lifespan.py:33-49` only stops drivers).
- **Runtime same-process borrow (Partial / Planned removal).**
  `backend/apps/runtime_app/main.py:5` declares Valkey-only lifespan (no schedulers,
  no DB engine), yet credential paths borrow the monolith `SessionLocal`
  (`db/session.py:7` borrow note; `db/session.py:20-28` single QueuePool engine shared
  by every DB-touching deployable). CUTOVER deletes the fallback
  (`runtime_app/main.py:9`).
- **Rust shadow (Profile-gated).** `gateway-rs` is shadow-only under profile
  `rust-gateway` (`docker-compose.yml:158-165`), container `8000` / host `8103`, never
  production traffic; it touches **Valkey only** — no `sqlx`/`diesel`/postgres in
  `rust/gateway` (only `s3-cred` test-reference strings in `rust/gateway/tests/`),
  Redis via `rust/gateway/src/store.rs:195-382` (`GET`/`GETDEL`/`INCRBY`/`MGET`/pipes).

```mermaid
flowchart LR
    subgraph LEG["Legend"]
        L1["live"]
        L2[". . dotted = borrowed/absent"]
        L3["tags = profile-gated/shadow"]
    end
    subgraph EDGE["Edge"]
        GPY["gateway-py :8101<br/>public edge + chat"]
        GRS["gateway-rs :8103 SHADOW<br/>profile rust-gateway<br/>Valkey only"]
    end
    subgraph APP["Application + Platform"]
        MONO["backend MONOLITH opt-in<br/>profile monolith<br/>all routers"]
        PLAT["platform-workspace :8000<br/>schedulers+outbox+KB-ingest"]
        RUN["provider-runtime :8102<br/>Valkey-only + SessionLocal borrow"]
    end
    subgraph DATA["Data"]
        PG["postgres :5432<br/>system of record"]
        VAL["valkey :6379<br/>cache locks streams"]
        QD["qdrant :6333 internal<br/>vectors only"]
    end
    GPY -->|"CUTOVER HTTP else same-process"| PLAT
    GPY -->|"CUTOVER HTTP else same-process"| RUN
    GRS -->|"HTTP JWT-or-token"| PLAT
    GRS -->|"HTTP JWT-or-token"| RUN
    RUN -.->|"borrow until CUTOVER"| MONO
    MONO -->|"QueuePool sync psycopg"| PG
    PLAT -->|"QueuePool sync psycopg"| PG
    GPY -->|"sweep only"| PG
    PLAT -->|"RESP + XADD"| VAL
    GRS -->|"RESP limits/idem"| VAL
    PLAT -->|"httpx REST"| QD
```

## 2B. Communications

- **Internal SLO 50 s + sidecar heterogeneity (Implemented).**
  `services/clients/transport.py:38` `_INTERNAL_TIMEOUT_S = 50.0` with `:100-162`
  header builder + `internal_post`; sidecars differ: embeddings default 300 s
  (`services/embeddings/client.py:63`), Qdrant 30 s
  (`services/kb/qdrant_store.py:146-150`), Qdrant health probe 3 s (`:44-57`).
- **No transport retry (Implemented, by design).** `transport.py:15-16` states no retry
  and the PT-01 per-call-client cost note; bounded retry lives one layer up in the
  provider breaker (`services/reliability/breaker.py:137-152` `run_with_retry`,
  `MAX_ATTEMPTS = 3` at `:92`), never after streaming starts.
- **CUTOVER-only ignored URLs (Planned).** `services/clients/platform.py:117`
  (ignores `PLATFORM_BASE_URL` even when set), `services/clients/workspace.py:180-181`
  (ignores `WORKSPACE_BASE_URL`, startup warning),
  `services/clients/provider_runtime.py:89` (set URL alone stays same-process without
  `credential_ref`).
- **Auth HS256 + token + N-01 (Implemented).**
  `api/internal_auth.py:4-6` JWT-or-token contract, `:31-34` (`HS256`, 60 s TTL + 60 s
  leeway, parity with `rust/gateway/src/service_auth.rs`), `:86`
  `INTERNAL_SERVICE_TOKEN` fallback; N-01 allow-lists in
  `api/keys/internal.py:295-328` (gateway-only mint, runtime-only redeem/resolve,
  403 otherwise; `:224` notes mTLS as the CUTOVER remainder).
- **laya/Qdrant unauth by network-isolation (Implemented).** Qdrant has no host port
  (`docker-compose.yml:274-300`), embd/tei/ocr internal-only (`:302-428`), laya
  loopback debug (`:430-461`); the Python clients carry sidecar bearer tokens where
  they exist (`INTERNAL_EMBED_TOKEN`/`INTERNAL_OCR_TOKEN`) and none where the network
  is the boundary (Qdrant REST, `POST {LAYA_URL}/evaluate`).
- **24 frozen schemas (Unverified in this pass).** Carried from scope; contract
  surfaces were not re-enumerated here — no finding raised on the count.

## 2C. Data

- **Owner-XOR domains (Implemented, per connection doc §4/§10).** PG owns all durable
  rows (20 migrations); Valkey owns `tollma:` cache/sessions/locks/streams
  (`services/cache/keys.py:3-4` layout, `:170` metrics counters); Qdrant owns vectors
  only with PG-owned metadata; local disk owns `STORAGE_DIR` blobs. Direct PG today:
  monolith, platform-workspace, gateway-python-legacy (sweep/promptlog) only.
- **Shared QueuePool (Implemented).** `db/session.py:3` single-engine comment,
  `:20-28` `create_engine` (`pool_pre_ping`, env-sized pool) + single `SessionLocal`.
- **Runtime borrow (Partial).** See §2A: Valkey-only by design, SessionLocal borrow
  until CUTOVER.
- **Rust `store.rs`-verified Valkey-only (Implemented).** `rust/gateway/src/store.rs`
  uses `redis::Client` exclusively (`GET` `:215`, `GETDEL` `:223`, `INCRBY` `:234`,
  pipelines `:261-314`, `SET`/`DEL` `:321-382`); no PG/Qdrant/S3 client in the
  gateway binary.
- **No RLS, app-level-only (Implemented).** Enforcement is service code, not DB
  policy: `models/request_log.py:43` (app-level retention, never FK-driven),
  `services/orgs/membership.py:39-44` (`require_org_member`/`require_org_perm`
  gates on every org write path, e.g. `api/providers/organization_service.py:32-59`).
- **Conversations `user_id`-only / budget scope stringly-typed (Unverified in this
  pass).** Carried from scope; the ownership/scope columns were not re-audited here —
  no finding raised, flagged for the data-model review.
- **Outbox owner-tx + `SKIP LOCKED` (Partial).** Relay is platform-owned single
  producer (`services/outbox/relay.py:25-28`); publish-then-mark causal order
  (`:1-9`, `:209-219`); eval worker shows the claim pattern
  (`services/evals/worker.py:126-133` `FOR UPDATE SKIP LOCKED`).
- **PG/Qdrant dual-write, both orders (Unverified in this pass).** Ordering of
  PG-metadata vs Qdrant-point writes was not traced to one call site here — no
  finding raised, flagged for the KB review.
- **PG-vs-Valkey spend divergence, mitigated-in-code (Partial).**
  `api/budgets/internal.py:115-125` `spend-snapshot` merges ledger micros + holds;
  the snapshot *read* is fail-open `(0, 0)` (`internal.py:122` docstring;
  `services/budgets/pools.py:290-295` — polarity lives in the caller). The spend
  *gate* is fail-closed at the Rust edge: unset `SPEND_SNAPSHOT_URL` falls back
  to Valkey-lifetime counters that can only over-deny
  (`rust/gateway/src/live.rs:51-56`); set-but-malformed fails closed 503
  (`live.rs:65-68`). Legacy Python `check_pools` stays fail-open with Valkey as
  the live gate; new session-billed paths opt into `check_pools_closed`
  (`pools.py:150-232`).
  The mitigation exists; the divergence window itself is inherent to the fallback.

## 2D. Jobs / events

| Flow | Publisher | Storage | Transport | Consumer | Delivery | Ack | Retry | Idempotency | DLQ | Crash recovery | Monitoring |
|---|---|---|---|---|---|---|---|---|---|---|---|
| outbox relay | platform lifespan thread | PG `outbox_events` authoritative | `XADD tollma:events`, trim `MAXLEN ~100k` (`relay.py:49-52,105`) | **none yet** (`relay.py:22-23`) | at-least-once (`:1-9`, `:209-219` replay on crash between XADD and mark) | none (consumer-group + XACK deferred to second consumer) | unbounded re-pass of unpublished (`:8-9`); no attempt cap (`:59`) | consumers MUST dedupe on `(request_id, event_id)` (`:4-5`) | **none** | unpublished == pending, replays by construction | stream len / relay logs (pull) |
| promptlog queue | gateway/chat paths via `enqueue_post` | PG `prompt_logs` (worker Sessions) | in-memory `Queue(maxsize=1000)` + worker thread (`queue.py:30-36`) | single worker | best-effort fail-open (`queue.py:7-8`) | n/a (sync fallback `capture_post` when worker dead, `:14-16`) | **1 retry, then drop + metric** (`:7-8`) | partial unique index `(request_id, generation_id)` collapses redeliveries (`:10-12`); drops counted (`:38-42`) | **none** (drop-not-block, throttled full warning `:44-49`) | sync fallback covers dead worker; queued items are memory-only | `_dropped_full/_dropped_error/_duplicates` + Valkey counter |
| KB ingest | platform API enqueue | `kb_ingest_jobs` `queued\|running\|done\|failed` (`ingestion.py:455`) | worker thread, `LOCK_KB_INGEST` claim (`ingestion.py:473`) | KB-ingest worker (platform-only) | exactly-once-**claim** (scope wording; claim fn at `:473`) | job-row state transition | content failures → `failed` + reason, no raise (`:13`, `:135-137`); no retry queue observed in this pass | duplicate maps to existing `done` (`:485`) | **none** (terminal `failed` is the sink) | `queued/running` reclaim on restart (platform lifespan) | job-row states (pull) |
| schedulers | platform lifespan (APScheduler) | PG + Valkey `tollma:lock:*` | in-process jobs | jobs + repo-sync + operations (9) | skip-on-contention via locks (scope wording; lock registry `keys.py`) | n/a | next tick | upsert-only repo sync (never deletes) | n/a | locks expire; next tick resumes | scheduler ownership log (`platform_app/main.py:113`) |
| generation registry | gateway lifespan | in-memory `GenerationManager` + PG rows | in-process + Valkey cancel flag (`generation/__init__.py:26`) | gateway drivers | in-memory (single-process) | n/a | **no-mid-stream retry** (`__init__.py:358`, `driver.py:235`) | generation_id-keyed | n/a (stale → `FAILED`) | startup/shutdown sweep `QUEUED/RUNNING -> FAILED` (`gateway_app/main.py:62-93`) | breaker feeds + ledger fan-out |
| Rust workers | — | — | — | **none** (tokio serve + startup probe gate; no background workers observed) | n/a | n/a | bounded retry pre-first-byte only (`upstream.rs:364`) | idempotency keys via Valkey | n/a | advisory state rebuilds from traffic | readiness/health gates |

## 2E. Reliability (per failure mode; full matrix in `TOLLMA_FAILURE_MODES.md`)

- PG down → **fail-closed** (no SQLite fallback; deployables `depends_on` healthy PG).
- Valkey down → **split polarity**: breaker/advisory paths fail open and rebuild
  (`breaker.py:3-6`); credential single-use consume (`GETDEL`) and locks degrade.
- Qdrant/embd/ocr/laya down → **fail-closed per request, never boot-gating**
  (`qdrant_store.py:172` raises `ValidationError`; `:57` probe logs + SKIP in tests;
  TEI auto/ST-fallback; OCR capability-gated).
- Provider failure → breaker closed→open after **5** consecutive provider-caused
  failures (`breaker.py:90` `FAILURE_THRESHOLD = 5`), open fail-closes **30 s**
  (`:91` `OPEN_TTL_SECONDS = 30.0`), half-open single probe (`:15-17`); Rust parity
  (`rust/gateway/src/breaker.rs:1-4`, `:115-137` single-process advisory map).
- Streaming → breaker-guarded pre-first-byte only; **no retry after first byte**
  (`upstream.rs:364`; `breaker.py:10-14` `stream_started` disables retries); SSE caps
  verified at **256 KiB** media-idempotency (`api/public_gateway/idempotency.py:40`);
  a 4 MiB-class stream cap from scope is **Unverified** here.
- Shutdown → Rust **25 s** drain under 30 s `stop_grace_period`
  (`rust/gateway/src/main.rs:23-25`, `:45-47`); backend **10 s** bounded joins
  (`backend/apps/gateway_app/main.py:92`, `api/lifespan.py:41`).
- Restart → sweep reclaim: gateway startup/shutdown sweep stale generations to
  `FAILED` (`gateway_app/main.py:71-93`); outbox unpublished rows replay
  (`relay.py:8-9`); promptlog falls back to sync capture (`queue.py:14-16`).

## 2F. Security

- JWT-or-token edge/internal: `api/internal_auth.py:4-6`, `:31-38` (HS256, 60 s
  TTL/leeway, `INTERNAL_SERVICE_TOKEN` Bearer fallback); Rust parity
  (`service_auth.rs`).
- Edge 401 + policy order: session-cookie + CSRF Origin gates precede model/limit
  pipeline (connection doc §3 steps 3–4; identity routes skip the budget pipeline).
- N-01 caller gates: `api/keys/internal.py:295-328` (mint gateway-only, redeem/resolve
  runtime-only, 403 otherwise); mTLS + `X-Service-Version` enforcement is the
  **CUTOVER remainder** (`:224`, `:377`).
- Tenant XOR + live org-liveness: ownership checks per call
  (`services/orgs/membership.py:39-44`); org spend-cap liveness in key policy
  (`services/gateway/key_policy.py:26`); Qdrant payload must carry the full
  tenant/routing set (`qdrant_store.py:179-185`).
- Egress pinning: `services/gateway/adapters/base.py:13-20` request-time
  re-validation (`assert_safe_url`), redirects off (`:218`); Bedrock dial allowlist
  (`adapters/bedrock.py:26`).
- KEK frozen-no-rotation: `core/crypto.py:1-17` (v1 derived key stays default, no prod
  rotation until runbook; `CREDENTIAL_KEKS`/`_CURRENT`/`_PREVIOUS` env seams `:40-76`).
- Credential single-use atomicity: `GETDEL` consume
  (`services/gateway/limits.py:786`, `api/keys/internal.py:263-267`, `:369-377`,
  `services/cache/manager.py:105-122` with Lua fallback).
- Redaction **12-pattern**: `services/guardrails/deterministic.py:17-38` (12 entries:
  api-key-prefix, github-token, aws-access-key, aws-secret, api-key-assignment,
  bearer-token, private-key, fernet-token, google-oauth-access, google-oauth-refresh,
  private-key-body, jwt) + Bearer scrub (`services/provider_health.py:72`).
- Taxonomy parity (Unverified in this pass): guardrail kind taxonomy
  (`openai_moderation`, laya, jev) carried from connection doc §3/§8; Rust local
  `policies()` returns `vec![]` with remote eval live (connection doc §13) — no
  finding raised.

## 2G. Performance

- Single-process registries, documented-not-implemented distribution: breaker
  (`breaker.py:3-6`), generation manager (`generation/__init__.py:22`), Rust breaker
  map (`rust/gateway/src/breaker.rs:115-137`) — all rebuild from live traffic.
- Pool sizes: PG env-sized QueuePool (`db/session.py:23-26`
  `db_pool_size/timeout/recycle`); internal httpx pool
  (`transport.py:41-61` keep-alive + limits); per-provider timeouts via
  `provider_timeout`.
- Per-call `AsyncClient` gaps (verified): embeddings creates a client per call at
  **four** sites (`services/embeddings/client.py:74-75`, `:91-92`, `:139-140`,
  `:207-208`); Qdrant `_client()` per call (`qdrant_store.py:153-155`) plus a sync
  client per `ensure_collection` (`:168-170`); `transport.py:15-16` already flags the
  ~2× p50 cost (PT-01).
- Backpressure: promptlog `1000`-drop (`queue.py:30-33`); outbox stream trim `100k`
  (`relay.py:49-52`); shutdown bounded joins (10 s backend / 25 s Rust).
- Streaming: no-mid-retry (§2E); SSE media cap 256 KiB verified, 4 MiB unverified.
- Caps / `mem_limits` dev-grade (Unverified in this pass): compose memory limits were
  not re-audited here — flagged for the deploy review, no finding raised.

## 2H. Observability

- App logs are plain-text; structured signal is one JSON line per event on the
  dedicated `tollms.events` logger (`services/observability/events.py:3-17`,
  `:67-84` `emit`), counters via `incr_counter` (`:84+`) into Valkey
  (`services/cache/keys.py:170` `tollma:metrics:*`).
- `request_id` is minted and match-gated on internal POST routes
  (`transport.py:98` propagation headers; `api/evals/internal.py:175`,
  `api/repository/internal.py:319-384` 400/403 when missing/mismatched) but
  end-to-end propagation was **not traced** here (Partial).
- Spans are a log-only `(trace_id, span_id, started_at)` triple
  (`services/observability/spans.py:4-13`, `:25-57`); trace_id == request_id is the
  convention for new code, legacy rows fall back to conversation/generation ids.
- No OTEL / no `/metrics`: zero hits in `backend/src`, no OTEL crates in Rust,
  `otel-off` anchor only (`docker-compose.yml:549`;
  `docs/quality/METRICS_TRACING_PLAN.md:15-16`) — **Planned**.
- Valkey counters + cache metrics + admin aggregates exist (events, cache/metrics,
  analytics aggregations); **no SLIs/alerting** observed (Unverified absence — no
  finding beyond the Planned metrics endpoint).
- Queue stats are pull-based (`queue.py` counters + `stats()`; relay stream length);
  provider health via breaker snapshots (`api/providers/service.py:622-629`) and
  provider-health scrub (`provider_health.py:51-72`); audit ledgers via
  `ledger-append` internal routes (both partitions) and `request_logs`/`prompt_logs`
  tables.

## Findings register

Conventions: severity ∈ Critical/High/Medium/Low/Informational. `arch-change`
answers "does the fix change the freezing architecture?" Status ∈
Implemented/Partial/Profile-gated/Planned/Unverified/Deprecated.

### A. Actual defects (behavior or guarantee gaps, evidence-backed)

| ID | Sev | Area / service | Evidence `file:line` | Root cause | Impact | Recommendation | Effort | Deps | Arch-change | Status |
|---|---|---|---|---|---|---|---|---|---|---|
| BOUNDARY-01 | Medium | monolith ↔ platform-workspace | `docker-compose.yml:43,52,241` (dual `BACKEND_PORT` claim, both profile-gated) + `backend/apps/platform_app/main.py:7-9` (widest lifespan) | Monolith mounts the full router superset while platform owns the seams; port double-claim is safe only by profile | Silent superset ambiguity: same host port serves two different router sets depending on profile; rollback confusion | Keep exactly one of monolith/platform published per environment; document the port-claim rule in compose header | S | compose only | no | Profile-gated |
| COMM-01 | Medium | internal transport (all Python deployables) | `services/clients/transport.py:15-16` (no retry), `:38` (50 s SLO), `:100-162` (headers + post) | Retry deliberately excluded from transport; only provider calls get `run_with_retry` (`breaker.py:137-152`) | Transient internal 502/503 (e.g. post-deploy warm-up) surfaces to the caller instead of one safe replay; unary-only routes could retry idempotently | DEFERRED (see ROADMAP Deferred findings; no code change now): only on measured transient-5xx pain, add opt-in idempotent retry (GET + unary POST with `X-Request-ID` dedupe) in transport, never for streams — tensions the documented no-retry design (`transport.py:15-17`) | M | breaker idempotency map | no | Implemented |
| COMM-03 | Medium | embd / Qdrant sidecar clients | `services/embeddings/client.py:63` (300 s), `:74-208` (4× per-call `AsyncClient`) · `services/kb/qdrant_store.py:146-155` (30 s, per-call client) · `transport.py:38` (50 s internal) | Each client hard-codes its own timeout and constructs a client per call; no shared pool | 6× timeout spread + per-call TLS/pool setup on the hottest paths (`transport.py:15-16` PT-01 ~2× p50) | Share one pooled `AsyncClient` per sidecar (module-level, loop-safe) with explicit per-route timeouts | M | cache manager loop-bridge | no | Implemented |
| DATA-02 | High | provider-runtime ↔ monolith sessions | `backend/apps/runtime_app/main.py:5` (Valkey-only design) + `db/session.py:7` (borrow note), `:20-28` (single QueuePool) | CUTOVER incomplete: runtime borrows `SessionLocal` same-process | Split deployable shares a process-bound pool; cannot scale/gate runtime independently; failure couples both | Complete `PROVIDER_RUNTIME_BASE_URL` cutover: credential resolve/redeem over HTTP, delete borrow (`runtime_app/main.py:9`) | M | internal credential routes; owning phase ROADMAP P2 (effort M, aligned) | **yes** | Planned |
| EVENT-01 | Low | outbox relay (platform-workspace) | `services/outbox/relay.py:22-23` (no consumer yet), `:59` (no attempt cap), `:209-219` (at-least-once replay) | Producer shipped before any consumer; consumer-group + XACK deferred to second consumer | Speculative until a second consumer exists: `_fields` coercion already closes the legacy/NULL poison vector, so no cap is needed (`relay.py:55-61`); trimmed-before-read loss is accepted per the stream contract | ONLY if a second consumer is demonstrated (ROADMAP P4 trigger): introduce consumer group + XACK + MINID trimming, then poison-row quarantine after N passes — otherwise keep current, no change | M | NATS decision (ADR-07); owning phase ROADMAP P4 (arch-change NO) | no | Partial |
| EVENT-02 | Low | promptlog queue (gateway) | `services/prompt_logging/queue.py:7-8` (1 retry then drop), `:30-33` (1000 cap), `:38-49` (drop counters) | Fail-open ledger under bounded memory; drops are counted but content is gone | Under sustained PG pressure, ledger rows beyond 1000 + 1 retry are lost (accepted by design, but silent to operators) | Alert on `_dropped_full/_dropped_error` rate; document the ledger-loss window in the runbook | S | metrics endpoint | no | Implemented |
| REL-01 | Medium | breaker (Python + Rust) | `services/reliability/breaker.py:3-6` (single-process advisory), `:90-92` (5 fails / 30 s / 3 attempts) · `rust/gateway/src/breaker.rs:115-137` (rebuilds from traffic) | Breaker state is per-process; no shared view across replicas/workers | Rolling restart or 2-replica deploy resets protection; thundering herd re-trips the provider | DEFERRED (see ROADMAP Deferred findings; no code change now): back the breaker with Valkey only on demonstrated multi-replica need — until then accept single-replica advisory rebuild-from-traffic as the documented limit | M | Valkey key design | **yes** | Partial |
| SEC-02 | Medium | credential KEK rotation | `core/crypto.py:1-17` (v1 frozen, no prod rotation until runbook), `:40-76` (env seams exist) | Rotation seams exist but the runbook + dual-read drill never landed | KEK compromise means re-seal outage; `CREDENTIAL_KEK_PREVIOUS` window untested | Land the rotation runbook + drill on staging (dual-read → re-seal → revoke) | M | secrets handling | no | Partial |
| OBS-01 | Medium | metrics / tracing | `docker-compose.yml:549` (`otel-off` only) · `docs/quality/METRICS_TRACING_PLAN.md:15-16` (zero OTEL/`/metrics` hits) · `services/observability/spans.py:4-13` (log-only spans) | Observability shipped as logs + Valkey counters; exporter work deferred | No SLIs, no alerting, no trace sampling; `request_id` correlation is grep-based | DEFERRED (see ROADMAP Deferred findings; no code change now): enable the planned `/metrics` + OTEL exporter behind the existing anchor only on demonstrated SLO/alerting need; logs + Valkey counters suffice dev-grade; keep log spans as fallback | M | metrics plan | **yes** | Planned |

### B. Improvements (non-defect hardening, evidence-backed)

| ID | Sev | Area / service | Evidence `file:line` | Root cause | Impact | Recommendation | Effort | Deps | Arch-change | Status |
|---|---|---|---|---|---|---|---|---|---|---|
| COMM-02 | Low | CUTOVER seams | `services/clients/platform.py:117`, `workspace.py:180-181`, `provider_runtime.py:89` | URLs accepted but ignored until cutover | Operators may set URLs expecting traffic to move; it silently stays same-process | Fail-fast warning at startup when a CUTOVER URL is set but ignored (workspace already logs; extend to all three) | S | config | no | Planned |
| DATA-01 | Informational | PG engine sharing | `db/session.py:3`, `:20-28` | One QueuePool serves every DB-touching deployable | Pool contention across deployables; noisy-neighbor risk at scale | Per-deployable pool sizing via existing env knobs; split only if contention observed | S | config | no | Implemented |
| DATA-03 | Informational | tenant isolation posture | `models/request_log.py:43` (app-level, never FK) · `services/orgs/membership.py:39-44` (per-call gates) | No DB RLS by design; services enforce | Correct while every path routes through the gates; one raw-SQL bypass breaks the invariant | Add a CI grep-guard: new `Session` queries must route through org-guard helpers | S | CI | no | Implemented |
| SEC-01 | Informational | sidecar network boundary | `docker-compose.yml:274-300` (qdrant internal), `:302-461` (ml nets, laya loopback) | Qdrant/laya rely on private-network isolation, not credentials | Safe as long as networks stay private; a host-port addition silently exposes unauth endpoints | Add a compose lint: internal-only services must declare no `ports:` (allowlist laya debug) | S | compose | no | Implemented |
| SEC-03 | Informational | credential consume atomicity | `services/gateway/limits.py:786`, `api/keys/internal.py:263-267`, `services/cache/manager.py:105-122` | Single-use refs rely on `GETDEL` (+ Lua fallback) | Correct; fallback path is less audited than native `GETDEL` | Cover the Lua-fallback branch with a fault-injection test | S | tester | no | Implemented |
| SEC-04 | Informational | secret redaction coverage | `services/guardrails/deterministic.py:17-38` (12 patterns), `services/provider_health.py:72` (Bearer scrub) | 12 shapes covered; new secret shapes drift in over time | Unmatched shapes log in clear | Re-run the redaction corpus test when adding providers; track shape additions in the taxonomy note | S | evals | no | Implemented |
| PERF-02 | Low | shutdown / backpressure bounds | `backend/apps/gateway_app/main.py:92`, `api/lifespan.py:41` (10 s) · `rust/gateway/src/main.rs:45-47` (25 s) · `queue.py:30-33` (1000-drop) | Bounds are static constants | Fine dev-grade; production bursts may need tuning, not redesign | Expose drain timeouts + queue depth as env with current defaults | S | config | no | Implemented |

### C. Explicitly NOT findings (scope items without evidence this pass — no action)

- 24 frozen contract schemas; exact public-gateway route-prefix verb matrix; Bedrock
  credential call-site; Qdrant collection-name sanitizer; `tollma:events` consumer
  enumeration; conversations `user_id`-only column rule; budget-scope string typing;
  PG/Qdrant dual-write order; PG-vs-Valkey spend-divergence window size; guardrail
  taxonomy parity detail; 4 MiB-class stream cap; compose `mem_limits`; SLI/alerting
  absence beyond the Planned endpoint. Each is marked **Unverified** above and
  referred to its owning review (contracts, data-model, KB, deploy) rather than
  recorded as a defect here.
