# 12 — Observability and Reliability

## Signals available today

| Signal | Mechanism | Status |
|---|---|---|
| Structured application logs | Python stdlib logging to stdout/stderr; Rust `tracing`/`tracing-subscriber` JSON logs; Docker `json-file` driver capped 10m × 3 per service | Active |
| Event log | `services/observability/events.py::emit` writes JSON lines on `tollms.events` (ids/codes/reasons only; secret-field blocklist; never raises) | Active; file/stdout sink only |
| Metrics counters | `incr_counter` writes merged Valkey keys `tollma:metrics:<name>[:k=v]` with 90d TTL; client cache metrics; `/health/cache` exposes hit rate/keys/server info | Active (no scraper/Prometheus endpoint) |
| Traces/spans | `traces` and `spans` tables; `services/tracing/recorder.py` stores refs only (13 span kinds; forbidden content keys fail closed); `/api/v1/traces` list/detail; `/traces` UI | Active (application-level, not OTel) |
| Prompt logs | `prompt_logs` opt-in encrypted ledger with trace/session/status/level/cost/token columns, scores, CSV/JSONL metadata export, retention body expiry | Default off; active when enabled |
| Request ledgers | Canonical PostgreSQL `usage_ledger` (authority) + durable `budget_holds`; legacy `request_logs`/`api_request_logs` compatibility projections and `messages` usage/cost metadata; admin/user analytics derive from `usage_ledger` | Active |
| Health/readiness | Python `/health` (alias `/health/live`), `/health/ready` (DB + migration head), `/health/cache`; Rust `/health`, `/health/live`, `/health/ready`, `/health/cache`; runtime `/health/live|ready`; sidecar `/health|/ready` (Laya `/ready` 200 ready / 503 unloaded); admin `/api/admin/health` + SSE stream | Active |
| OTLP/collector | No collector/exporter/dashboard/paging (`x-observability` anchor removed from compose) | **Not implemented** (plan-only) |
| Backup automation | Manual procedure + restore drill evidence; no automated job/schedule | **Not implemented** (runbook only) |

## Logging and event hygiene

- `emit(event, **fields)` logs one JSON object; field names containing secret/PII markers (`password`, `token`, `secret`, `credential`, `api_key`, `email`, `ip`, `content`, `prompt`, `message`, `body`, etc.) are filtered; scalars truncated to 256 chars; failures degrade to warning logs.
- Access log middleware logs method/path/status/duration (and UA prefix on platform/workspace) with an 8-hex local request id; `/api/admin` reads emit `admin.read` events with actor id; gateway variant skips admin tracking.
- Email logs mask addresses (first char + domain); token/URLs never logged. Secret values never logged in config errors (kid only, values redacted in Debug).
- Prompt-log capture stores Fernet-encrypted bodies only when workspace/key policy enables capture input/output; headers/keys never persist; `status_message` scrubbed and capped; trace/session identifiers are id-ish only.

## Health and readiness semantics

- **Python apps**:
  - `/health` always `{"status":"ok"}` (liveness); `/health/live` is an alias for the same liveness response.
  - `/health/ready` connects Postgres, runs `SELECT 1`, reads `alembic_version`, parses expected heads from `backend/alembic/versions`. If DB unreachable → 503 `{"status":"degraded","database":"unreachable"}`; if migration heads mismatch → 503 with expected/live lists; success 200 with `database: reachable`, migration expected/live, `catalog_seeded` (reported only, never gates readiness).
  - `/health/cache` returns 200 with `status: healthy|degraded`, hit rate, keys, server info; never 500 on cache outage.
  - `provider-runtime` `/health/ready` reports Valkey `reachable|bypass`, always 200 (probe cache is best-effort).
- **Rust gateway**: `/health/live` always 200; `/health/ready` 503 unless Valkey (when cache enabled) and invoke (provider-runtime)/broker/catalog (platform) probes reachable; `/health/cache` reports degraded still 200. Startup readiness gate refuses to bind when required downstreams are unreachable (gateway depends on valkey, platform-workspace, provider-runtime).
- **Sidecars**: `embd` `/ready` is 503 until model loaded/validated (no probe inference); `ocr` `/ready` requires warmup + `OCR_CAPABILITY_CONFIRMED=true`; `laya` `/ready` is 503 until checkpoint loaded and warmup inference succeeds (real readiness); compose dependents use `service_started` (not healthy) for embd/ocr/qdrant/laya so cold startups don't wedge the stack.

## Failure modes and degradation

| Dependency | Failure impact | Recovery / behavior |
|---|---|---|
| PostgreSQL | Auth/API unavailable; readiness 503; platform seams 503 | Restart/restore; readiness recovers; migration mismatch requires migrate + app restart (head set cached per process) |
| PostgreSQL / canonical accounting | Auth/API unavailable; reserve/finalize/refund/snapshot fail closed 503; readiness 503; no success without committed ledger | Restore/restart; readiness recovers; migration mismatch requires migrate + app restart |
| Valkey | Sessions/auth fail closed; auth abuse and per-principal mutating/high-risk limits fail closed 503; Rust cached key-context revocation/invalidation checks (`tollma:keytomb:*`/`tollma:apikey:*`) fail closed 503; operational rate windows/idempotency fail open (documented); Rust readiness 503 when cache enabled; prompt-log capture resolver fails closed to no-capture | Restart valkey (AOF replay); sessions re-login; counters self-heal |
| Qdrant | KB ingest/retrieval/memory vector operations fail closed; memory recall lexical fallback only when no indexed mappings; live tests skip when unreachable | Restore/restart; PG text remains authoritative; orphan points dropped at read time |
| embd/TEI | Embedding requests fail closed (`MODEL_UNAVAILABLE`/503); KB ingest/memory jobs fail/retry individually; TEI outage under `auto` falls back to ST sticky until restart | Health /ready recovers; retry ingest; switch models via admin API commit-or-keep |
| OCR | OCR-routed KB documents fail; native-text formats still ingest (native-text fix); dependents never gate boot | Set `OCR_CAPABILITY_CONFIRMED=true` after verification; retry job |
| Laya/JEV/Moderation/LLM judge | Guardrail evaluation degrades per policy `failure_action` (fail-open default or block) with `failure_kind`; invalid/unparseable LLM judge output raises `GuardrailEvaluationError` so policy action decides (no fabricated allow); timeout precedence per-evaluator > policy > Laya default; 503 never becomes allow silently | Raise/retry; policy configuration |
| Provider API | Provider-runtime owns bounded retry/circuit breaker; edge makes one logical invoke; typed error mapping; SSE interruption envelope after bytes | Half-open probe after cooldown; provider health/day validation via runtime probe |
| Internal seam outage | Accounting/key/credential seams fail closed 503; guardrail bridge timeout rules; hold refund on failure paths | Retry request; health probes surface |
| Client cancel / process restart | Generation CANCELLED with partial output; stale `QUEUED/RUNNING→FAILED` swept by `platform-workspace` startup/shutdown only | New request / retry creates new generations |
| Worker/scheduler crash | Durable worker row claims recover at startup (agents/eval/KB/memory); scheduler per-job locks and row claims recover next tick; KB jobs recovered/swept | Automatic; operator inspects logs/tables |

## Background jobs and outbox reliability

- **Single durable worker** (`services/jobs/worker.py`): platform lifespan starts one thread; five row-claimed passes (`FOR UPDATE SKIP LOCKED`) — `agent-runs`, `eval-runs`, `kb-ingest`, `kb-embedding-migrations`, `memory-embeddings` — with startup recovery hooks and per-pass exception isolation. No per-pass Valkey lock; single active replica policy.
- **APScheduler operations** (`services/jobs/scheduler.py`): 9 per-job-locked clock jobs (`tollma:lock:scheduler:<job-id>`): `budget-holds` 5m, `approval-expiry` 5m, `provider-health` 24h, `usage-rollup` 1h (rebuilt from `usage_ledger`), `ops-cleanup` 1d, `account-deletion` 1d, `promptlog-cleanup` 1d, `memory-sweep` 1d, `retention-purge` 1d (terminal holds/events, durable outbox rows older than 180 days, terminal KB jobs); coalesced, `max_instances=1`, per-item exception isolation, skipped under pytest. Eval-worker scheduler job removed.
- Model repository sync (`services/model_repository/scheduler.py`): startup + every 6h under `tollma:lock:model_repo_sync`; failed/empty runs preserve last-known-good; manual trigger lock-refused 422 if concurrent.
- **Outbox**: `services/outbox/append.py` stages `outbox_events` in the caller transaction (money types `usage.recorded`, `hold.settled`, `hold.refunded` unique per request/type; `ledger.persisted` informational). Durable audit/idempotency table only; daily `retention-purge` hard-purges rows older than `OUTBOX_RETENTION_DAYS=180`; `append_best_effort` rejects money events (`ValueError`); relay/`tollma:events` removed (no stream consumer).
- **KB ingest/migration + memory workers**: durable row-claimed passes inside the single worker; KB purge sweeper tombstone-first with Qdrant read-back confirmation.
- **Stale generation sweep**: `platform-workspace` only (startup/shutdown sweep `QUEUED/RUNNING→FAILED`; partial output persisted as FAILED); Rust gateway holds no generation state.
- **Prompt logging**: synchronous fail-open append in `services/prompt_logging/capture.py` (encrypted before persistence); in-memory queue/thread removed.
- Worker ownership contract is detailed in [`../design/background-processing/README.md`](../design/background-processing/README.md).

## Backups and recovery

Backup/restore is a manual runbook today: nightly `pg_dump -Fc` (proposed; not scheduled in repo), restore into staging scratch DB with row-count/head/app-read verification, Qdrant collection snapshot/restore procedure, Valkey loss = re-login, storage directory/volume backup. No production restore drill has been performed; RTO/RPO proposed RTO ≤4h / RPO ≤24h unratified. See [`../operations/backup-and-recovery.md`](../operations/backup-and-recovery.md).

## Manual QA remediation status

Manual QA baseline (2026-12-15) identified 11 defects; remediation (same day) fixed and re-tested all of them. Baseline reports and evidence (screenshots + retest evidence) are preserved under `docs/archive/quality/manual-qa/`. The table is a historical QA record; later architecture changes (canonical PostgreSQL accounting, removed Python legacy edge, single durable worker, runtime 10-endpoint boundary) supersede mechanisms described where they conflict.

| ID | Severity | Issue | Resolution | Status |
|---|---|---|---|---|
| DEF-QA-01 | P1 | Rust edge 503 on every chat (SPEND_SNAPSHOT_URL unset + Valkey fallback treated missing counter as outage); runtime rejected broker refs | Historical fix wired spend-snapshot/fallback and fixed `CredentialProviderRouter`; later canonical PostgreSQL accounting (`usage_ledger` + durable `budget_holds`) replaced Valkey money fallback and `/internal/v1/accounting/*` is now the live spend/accounting seam | RESOLVED (historical; superseded by canonical accounting) |
| DEF-QA-02 | P2 | Wizard success toast overlapped Next and dismissed dialog | `GlassToaster` z-40 stacking context under z-50 dialogs | RESOLVED |
| DEF-QA-03 | P2 | Agent test-invoke `model_call seam is required`, run stayed queued | `test_invoke` resolves `_gateway_model_call`; `_start_run` failures transition run `failed` (`invocation_failed`) | RESOLVED (run succeeded 14 tokens) |
| DEF-QA-04 | P3 | Short plain-text KB docs OCR-routed | Non-PDF native formats use `native-text` directly unless `force_ocr`; sufficiency floor disabled for non-empty native text; empty fails `VALIDATION_ERROR`; PDF/OCR floor unchanged | RESOLVED |
| DEF-QA-05 | P3 | KB dialog required pasting embedding model UUID | KB dialog fetches embedding registry/default, selects servable models (`is_active && status==="active" && dimensions != null`), preselected default, disables Create on empty/unservable/error | RESOLVED |
| DEF-QA-06 | P3 | Duplicate org names indistinguishable in switcher | Slug unique; workspace menu renders unique `/<slug>` line; regression test added | RESOLVED |
| DEF-QA-07 | P3 | Duplicate signup returned 422 email-registered | Generic 200 `SignupAccepted` without cookies for duplicates and all production signups; validation before duplicate lookup; UI generic toast → `/login`; concurrent race handled | RESOLVED |
| DEF-QA-08 | P3 | `active-generation` 404 used as none | Returns `200 null` when conversation exists without generation; unknown/foreign 404; frontend type nullable | RESOLVED |
| DEF-QA-09 | P3 | Agent invoke 404 on Rust edge | Documented dual-edge route ownership: Rust gateway is authoritative public LLM chat ingress (chat/responses/messages/models/me; media 422 stubs); platform-workspace is authoritative public media API edge (`/v1/images/*`, `/v1/videos/generations`) and platform-origin agent invoke (`/v1/agents/{id}/invoke`); cross-edge policy drift/contract-test ownership tracked | RESOLVED (documented; limitation tracked) |
| DEF-QA-10 | P4 | Stale org context in sidebar after 404/403 | URL org fallback only while org list loading or org id loaded; otherwise personal nav | RESOLVED |
| DEF-QA-11 | P4 | Analytics local-time range label vs UTC export filename | Header range label formatted UTC from API range; data/export unchanged | RESOLVED |

Accepted residual notes: the historical gateway in-process key-context cache lag (≤30s) was superseded — cached hits now check Valkey tombstone `tollma:keytomb:*` and platform context invalidation `tollma:apikey:*` and fail closed when the store is unavailable, so revocation/policy invalidation is immediate (non-revoked valid hits remain locally cached up to 30 s); budget admission uses pre-flight estimates (burst within reservation headroom can settle above cap before subsequent denies); one pre-fix orphaned run remains queued in the local QA database; external provider/SMTP/OAuth/production signup live paths remain credential/environment-gated. Verification runs recorded in the archived remediation report: Rust 298 passed / clippy+fmt clean; backend 2979 passed / 98 skipped; frontend tsc/lint clean, 739 Vitest passed; 83 Playwright targets passed (2 initially failed, resolved); `alembic check` no operations; 11/11 compose services healthy.

## Remaining observability/reliability gaps

- No OTLP exporter/collector, Prometheus endpoint, dashboards, or alerting; only logs + Valkey counters + DB ledgers/spans.
- No automated backup schedule or restore drill in repo.
- Credential KEK rotation approval gates unsigned; no production rotation.
- Production cutover not authorized (see operations deployment-readiness).
- Cross-plane trace stitching absent (public vs internal id spaces distinct by design); no span hierarchy for tool calls persisted beyond trace/span rows and refs.
- Admin audit table for admin reads is event log only (not persisted to a dedicated table).
- Multi-replica scheduling relies on row claims and per-job lock contention; no leader election. In-process generation/streaming registry is process-local.
- No mTLS (shared token trust boundary); general provider-dial connect-time DNS pinning remains a TOCTOU residual (NAT64 `64:ff9b::/96` and IPv4-mapped IPv6 are unwrapped/validated by embedded IPv4 across core egress/tools/JEV). Migration `acct_p3_canonical_ledger` final verdict APPROVE_WITH_NOTES: budget_holds ACCESS EXCLUSIVE/DDL maintenance window, request_logs backfill index scalability note, narrow `projection='none'` downgrade-guard shared-id edge, request_logs.message_id guard index note; head `p4a_async_runtime`.
- Dual public edge policy drift: Rust LLM chat edge and platform public media API edge run separate policy/guardrail/idempotency pipelines over shared provider-runtime + canonical accounting; cross-edge parity contract-test ownership is a roadmap follow-up.
