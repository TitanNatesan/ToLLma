# 12 — Observability and Reliability

## Signals available today

| Signal | Mechanism | Status |
|---|---|---|
| Structured application logs | Python stdlib logging to stdout/stderr; Rust `tracing`/`tracing-subscriber` JSON logs; Docker `json-file` driver capped 10m × 3 per service | Active |
| Event log | `services/observability/events.py::emit` writes JSON lines on `tollms.events` (ids/codes/reasons only; secret-field blocklist; never raises) | Active; file/stdout sink only |
| Metrics counters | `incr_counter` writes merged Valkey keys `tollma:metrics:<name>[:k=v]` with 90d TTL; client cache metrics; `/health/cache` exposes hit rate/keys/server info | Active (no scraper/Prometheus endpoint) |
| Traces/spans | `traces` and `spans` tables; `services/tracing/recorder.py` stores refs only (13 span kinds; forbidden content keys fail closed); `/api/v1/traces` list/detail; `/traces` UI | Active (application-level, not OTel) |
| Prompt logs | `prompt_logs` opt-in encrypted ledger with trace/session/status/level/cost/token columns, scores, CSV/JSONL metadata export, retention body expiry | Default off; active when enabled |
| Request ledgers | `request_logs`, `api_request_logs`, `messages` usage/cost columns; admin/user analytics | Active |
| Health/readiness | Python `/health`, `/health/ready` (DB + migration head), `/health/cache`; Rust `/health`, `/health/live`, `/health/ready`, `/health/cache`; runtime `/health/live|ready`; sidecar `/health|/ready`; admin `/api/admin/health` + SSE stream | Active |
| OTLP/collector | Compose `x-observability` anchor defines inert off defaults (`OTEL_SDK_DISABLED=true`, empty endpoint/service); no collector, exporter libraries, dashboards, or paging | **Not implemented** (plan-only) |
| Backup automation | Manual procedure + restore drill evidence; no automated job/schedule | **Not implemented** (runbook only) |

## Logging and event hygiene

- `emit(event, **fields)` logs one JSON object; field names containing secret/PII markers (`password`, `token`, `secret`, `credential`, `api_key`, `email`, `ip`, `content`, `prompt`, `message`, `body`, etc.) are filtered; scalars truncated to 256 chars; failures degrade to warning logs.
- Access log middleware logs method/path/status/duration (and UA prefix on platform/workspace) with an 8-hex local request id; `/api/admin` reads emit `admin.read` events with actor id; gateway variant skips admin tracking.
- Email logs mask addresses (first char + domain); token/URLs never logged. Secret values never logged in config errors (kid only, values redacted in Debug).
- Prompt-log capture stores Fernet-encrypted bodies only when workspace/key policy enables capture input/output; headers/keys never persist; `status_message` scrubbed and capped; trace/session identifiers are id-ish only.

## Health and readiness semantics

- **Python apps**:
  - `/health` always `{"status":"ok"}` (liveness).
  - `/health/ready` connects Postgres, runs `SELECT 1`, reads `alembic_version`, parses expected heads from `backend/alembic/versions`. If DB unreachable → 503 `{"status":"degraded","database":"unreachable"}`; if migration heads mismatch → 503 with expected/live lists; success 200 with `database: reachable`, migration expected/live, `catalog_seeded` (reported only, never gates readiness).
  - `/health/cache` returns 200 with `status: healthy|degraded`, hit rate, keys, server info; never 500 on cache outage.
  - `provider-runtime` `/health/ready` reports Valkey `reachable|bypass`, always 200 (probe cache is best-effort).
- **Rust gateway**: `/health/live` always 200; `/health/ready` 503 unless Valkey (when cache enabled) and invoke/broker/catalog probes reachable; `/health/cache` reports degraded still 200. Startup readiness gate refuses to bind when required downstreams are unreachable.
- **Sidecars**: `embd` `/ready` is 503 until model loaded/validated (no probe inference); `ocr` `/ready` requires warmup + `OCR_CAPABILITY_CONFIRMED=true`; `laya` `/ready` requires checkpoint loaded + warmup; compose dependents use `service_started` (not healthy) for embd/ocr/qdrant so cold startups don't wedge the stack.

## Failure modes and degradation

| Dependency | Failure impact | Recovery / behavior |
|---|---|---|
| PostgreSQL | Auth/API unavailable; readiness 503; platform seams 503 | Restart/restore; readiness recovers; migration mismatch requires migrate + app restart (head set cached per process) |
| Valkey | Sessions fail closed (users logged out); auth abuse limits fail closed; rate windows/spend fallback/idempotency fail open (documented); Rust readiness 503 when cache enabled; prompt-log capture resolver fails closed to no-capture | Restart valkey (AOF replay); sessions re-login; counters self-heal |
| Qdrant | KB ingest/retrieval/memory vector operations fail closed; live tests skip when unreachable | Restore/restart; PG text remains authoritative; orphan points dropped at read time |
| embd/TEI | Embedding requests fail closed (`MODEL_UNAVAILABLE`/503); KB ingest jobs fail individually; TEI outage under `auto` falls back to ST sticky until restart | Health /ready recovers; retry ingest; switch models via admin API commit-or-keep |
| OCR | OCR-routed KB documents fail; native-text formats still ingest (native-text fix); dependents never gate boot | Set `OCR_CAPABILITY_CONFIRMED=true` after verification; retry job |
| Laya | Guardrail evaluation degrades per policy `failure_action` (fail-open default or block); health cached 30s; 503 never becomes allow silently | Raise/retry; policy configuration |
| Provider API | Circuit breaker opens per provider; retries bounded pre-byte; SSE interruption envelope after bytes | Half-open probe after cooldown; provider health/day validation |
| Internal seam outage | Money/ledger/key seams fail closed 503; guardrail bridge timeout rules; spend snapshot failure 503 with reservation refund | Retry request; health probes surface |
| Client cancel / process restart | Generation CANCELLED with partial output or startup sweep `QUEUED/RUNNING→FAILED` by gateway-python-legacy only | New request / retry creates new generations |
| Dispatcher/worker crash | Schedulers/relay/ingest locks TTL recover next run; unpublished outbox rows replay; stuck KB jobs swept after 1h+10min | Automatic; operator inspects logs/queues |

## Background jobs and outbox reliability

- APScheduler operations jobs (`services/jobs/scheduler.py`): provider health daily + throttled failure-triggered revalidation, hourly usage rollup (yesterday+today, idempotent upsert), stale budget-hold reconcile (5m), reset-token cleanup daily, account deletion notices/purge daily. Lock-guarded (`tollma:lock:model_repo_scheduler`), coalesced, `max_instances=1`, per-item exception isolation, skipped under pytest.
- Model repository sync (`services/model_repository/scheduler.py`): startup + every 6h under `tollma:lock:model_repo_sync`; failed/empty runs preserve last-known-good; manual trigger lock-refused 422 if concurrent.
- Outbox relay (`services/outbox/relay.py`): claim `FOR UPDATE SKIP LOCKED` under `LOCK_OUTBOX_RELAY`; `XADD` to `tollma:events` then mark published in same commit; at-least-once; consumer dedupe key `(request_id, event_id)`; money types partial unique `(request_id, type)` adoption; stream `MAXLEN ~ 100000`; pending rows replay on restart; no consumer exists yet (XREAD+dedupe contract). Shutdown join ≤10s; abandoned in-flight rows stay unpublished and replay.
- KB ingest worker/sweeper: single owner `platform-workspace`, `LOCK_KB_INGEST`, `FOR UPDATE SKIP LOCKED`, crash recovery at startup + 10-minute sweep for stuck >1h jobs; purge sweeper tombstone-first with Qdrant read-back confirmation.
- Stale generation sweep: `gateway-python-legacy` only (startup/shutdown sweep `QUEUED/RUNNING→FAILED`; partial output persisted as FAILED); platform-workspace must never call `sweep_stale_running`; Rust gateway holds no generation state.
- Prompt-log queue: in-process per deployable (platform and gateway-py each have own queue), bounded, drop-not-block with dropped counters, shutdown drain ≤10s; fail-open enqueue.
- Worker ownership contract is detailed in [`../design/background-processing/README.md`](../design/background-processing/README.md).

## Backups and recovery

Backup/restore is a manual runbook today: nightly `pg_dump -Fc` (proposed; not scheduled in repo), restore into staging scratch DB with row-count/head/app-read verification, Qdrant collection snapshot/restore procedure, Valkey loss = re-login, storage directory/volume backup. No production restore drill has been performed; RTO/RPO proposed RTO ≤4h / RPO ≤24h unratified. See [`../operations/backup-and-recovery.md`](../operations/backup-and-recovery.md).

## Manual QA remediation status

Manual QA baseline (2026-12-15) identified 11 defects; remediation (same day) fixed and re-tested all of them. Baseline reports and evidence (screenshots + retest evidence) are preserved under `docs/archive/quality/manual-qa/`.

| ID | Severity | Issue | Resolution | Status |
|---|---|---|---|---|
| DEF-QA-01 | P1 | Rust edge 503 on every chat (SPEND_SNAPSHOT_URL unset + Valkey fallback treated missing counter as outage); runtime rejected broker refs | `SPEND_SNAPSHOT_URL` wired to platform spend-snapshot; fallback missing counter = zero, corrupt/read outage = 503 via single `read_many_raw`; `CredentialProviderRouter` dispatches `vault:s3-cred:` → broker else local | RESOLVED (live 200 non-stream/SSE, exact settlement, budget deny, 401/404) |
| DEF-QA-02 | P2 | Wizard success toast overlapped Next and dismissed dialog | `GlassToaster` z-40 stacking context under z-50 dialogs | RESOLVED |
| DEF-QA-03 | P2 | Agent test-invoke `model_call seam is required`, run stayed queued | `test_invoke` resolves `_gateway_model_call`; `_start_run` failures transition run `failed` (`invocation_failed`) | RESOLVED (run succeeded 14 tokens) |
| DEF-QA-04 | P3 | Short plain-text KB docs OCR-routed | Non-PDF native formats use `native-text` directly unless `force_ocr`; sufficiency floor disabled for non-empty native text; empty fails `VALIDATION_ERROR`; PDF/OCR floor unchanged | RESOLVED |
| DEF-QA-05 | P3 | KB dialog required pasting embedding model UUID | KB dialog fetches embedding registry/default, selects servable models (`is_active && status==="active" && dimensions != null`), preselected default, disables Create on empty/unservable/error | RESOLVED |
| DEF-QA-06 | P3 | Duplicate org names indistinguishable in switcher | Slug unique; workspace menu renders unique `/<slug>` line; regression test added | RESOLVED |
| DEF-QA-07 | P3 | Duplicate signup returned 422 email-registered | Generic 200 `SignupAccepted` without cookies for duplicates and all production signups; validation before duplicate lookup; UI generic toast → `/login`; concurrent race handled | RESOLVED |
| DEF-QA-08 | P3 | `active-generation` 404 used as none | Returns `200 null` when conversation exists without generation; unknown/foreign 404; frontend type nullable | RESOLVED |
| DEF-QA-09 | P3 | Agent invoke 404 on Rust edge | Documented route ownership: Rust owns chat/responses/messages/models/me; `/v1/agents/{id}/invoke` platform-origin only; media 422 by design | RESOLVED (documented) |
| DEF-QA-10 | P4 | Stale org context in sidebar after 404/403 | URL org fallback only while org list loading or org id loaded; otherwise personal nav | RESOLVED |
| DEF-QA-11 | P4 | Analytics local-time range label vs UTC export filename | Header range label formatted UTC from API range; data/export unchanged | RESOLVED |

Accepted residual notes: gateway in-process key-context cache can lag policy edits ≤30s; budget admission uses pre-flight estimates (burst within reservation headroom can settle above cap before subsequent denies); one pre-fix orphaned run remains queued in the local QA database; external provider/SMTP/OAuth/production signup live paths remain credential/environment-gated. Verification runs recorded in the archived remediation report: Rust 298 passed / clippy+fmt clean; backend 2979 passed / 98 skipped; frontend tsc/lint clean, 739 Vitest passed; 83 Playwright targets passed (2 initially failed, resolved); `alembic check` no operations; 11/11 compose services healthy.

## Remaining observability/reliability gaps

- No OTLP exporter/collector, Prometheus endpoint, dashboards, or alerting; only logs + Valkey counters + DB ledgers/spans.
- No automated backup schedule or restore drill in repo.
- Credential KEK rotation approval gates unsigned; no production rotation.
- Production cutover not authorized (see operations deployment-readiness).
- Cross-plane trace stitching absent (public vs internal id spaces distinct by design); no span hierarchy for tool calls persisted beyond trace/span rows and refs.
- Admin audit table for admin reads is event log only (not persisted to a dedicated table).
- Multi-replica scheduling relies on lock contention; no leader election.
