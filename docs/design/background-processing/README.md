# Background Processing — Low-Level Design

## Worker ownership (single-active rule)

| Worker | Owner deployable | Lock | Never starts in |
|---|---|---|---|
| Operations scheduler (9 jobs) | `platform-workspace` (`api/lifespan.py::start_schedulers`) | `tollma:lock:model_repo_scheduler` | gateway, runtime |
| Model-repository scheduler | `platform-workspace` | `tollma:lock:model_repo_sync` | gateway, runtime |
| Outbox relay | `platform-workspace` (`start_background_pipelines`) | `tollma:lock:outbox_relay` + row `FOR UPDATE SKIP LOCKED` | gateway, runtime |
| KB ingest worker + sweeper | `platform-workspace` (same pipeline; `api/kb/ingest_worker.py`) | `tollma:lock:kb_ingest` + job claim locks | gateway, runtime |
| KB purge backends registration | `platform-workspace` lifespan | — | gateway, runtime |
| Prompt-log queue | One in-process queue per deployable that creates captures: `platform-workspace` and `gateway-python-legacy` | in-process `queue.Queue` | runtime (Valkey-only lifespan) |
| Generation driver tasks + stale-generation sweep | In-process generation manager; stale sweep **only** `gateway-python-legacy` (`backend/apps/gateway_app/main.py` startup/shutdown) | in-process + DB guard; gateway app owns sweep | platform must not call `sweep_stale_running`; Rust gateway holds no generation state; runtime none |
| Provider-runtime | None (Valkey-only lifespan; no schedulers/DB) | — | — |
| Agent run background tasks | Spawned by request handlers in `platform-workspace` (FastAPI background/async tasks), state persisted in `agent_runs`/`agent_steps` | row status/guards; no global lock | gateway, runtime |

Replica policy: deploy one active replica per owner. Valkey locks are TTL crash-recovery dedup, not leader election; a second scheduler/worker contends and logs skips rather than double-running.

## Operations scheduler (`services/jobs/scheduler.py`)

APScheduler `BackgroundScheduler`; skipped under pytest; every job lock-guarded (`LOCK_SCHEDULER`), per-item exception-isolated, coalesced `max_instances=1`:

| Job | Cadence | Behavior |
|---|---|---|
| Provider health validation | Daily (24h) | Re-validates active providers; updates health/reliability state; emits events |
| Usage rollup | Hourly | Rebuilds `usage_daily_aggregates` for yesterday + today via idempotent upsert (`services/admin/rollup.py`) |
| Budget holds reconciliation | Every 5m | `holds.reconcile_expired` flips stale `held` rows to `expired`; does not touch Valkey (TTL self-heals) |
| Password-reset token cleanup | Daily | Deletes used or expired `password_reset_tokens` |
| Account deletion notices/purge | Daily | Sends 7-day/1-day reminders (stages 1→3), purges due accounts per-user; any active legal hold defers all purges globally (fail-closed); per-user rollback + failed `PurgeAuditLog` row on error, continues other users |

Purge covers ~40 tables with explicit deletes + cascades, Qdrant point drops via `services/memory_expiry._drop_grouped`, KB/attachment blob deletion, session revocation; root-of-org protection transfers or blocks (`_ensure_org_transfer`).

## Model-repository sync scheduler

`services/model_repository/scheduler.py`: startup run + every 6h under `LOCK_REPO_SYNC`; fetch Models.dev api.json/models.json/catalog consistency check, canonicalize provider-model associations, upsert provider catalog, per-record fault isolation, preserve raw payloads, record `model_repository_sync_runs`; failed/empty merge changes only bookkeeping; manual trigger via API lock-guarded (concurrent → 422). See `docs/design/providers-and-models/README.md`.

## Outbox relay and `tollma:events` stream contract

Implemented in `services/outbox/append.py` and `services/outbox/relay.py`; ratified behavior:

- **Durable record**: `outbox_events` in Postgres is authoritative. Append stages row in caller transaction and never commits (`append_event`); caller owns commit. `append_best_effort` commits only for post-commit branches (e.g. api_request_logs edge cases, holds).
- **Event types & money adoption**: `MONEY_TYPES = ("usage.recorded", "hold.settled", "hold.refunded")` identified by partial unique index `uq_outbox_events_request_type` on `(request_id, type)` WHERE request_id IS NOT NULL AND type IN (...). Double-append for money type adopts existing row (exactly-once money authority). Non-money events (`ledger.persisted`, etc.) may repeat; consumers dedupe.
- **Stream**: Valkey Stream `tollma:events` via `XADD` with `MAXLEN ~ OUTBOX_STREAM_MAXLEN` (100,000 approximate trim, real bound cap + at most one macro-node). Best-effort fan-out, not record of truth.
- **Delivery**: publish-then-mark: XADD row then set `published_at` in same commit scope; crash between replays (at-least-once). Failed publish stays unpublished and retries next pass; field coercion prevents poison rows. Rows claimed in batches with `FOR UPDATE SKIP LOCKED`; cross-replica guarded by `LOCK_OUTBOX_RELAY` TTL lock.
- **Consumer rules** (no consumer exists yet; creating group speculative): dedupe key mandatory `(request_id, event_id)` (event_id = outbox row id); use plain XREAD + dedupe; move to consumer groups (`XREADGROUP`/`XACK`/ack-based retention) only when a second real consumer is demonstrated; entries trimmed before read are lost to that consumer by accepted design; unpublished PG rows always replay.
- **Shutdown**: `stop()` bounded join ≤10s; in-flight publish abandoned daemon thread leaves row unpublished → replay; published rows retained until operator cleanup (no in-process cleanup).
- **Full event payloads**: `usage_record.schema.json` defines `usage.recorded`; ledger rows carry `request_id`; consumer dedupe/adaptation rules in contract docs.

## KB ingest worker and sweeper

- `platform-workspace` starts worker thread(s) in `start_background_pipelines` (shutdown join ≤30s). Jobs claimed with `FOR UPDATE SKIP LOCKED` under `LOCK_KB_INGEST`; job states queued/processing/ready/failed; per-step timeouts (600s extract/index cap); orphaned processing jobs recovered at startup and by 10-minute sweep when stuck >1h; failed jobs record error and leave no partial ready document.
- Document purge sweeper enforces tombstone-first order: PG tombstone (`status='purged'`, reads fail closed) → Qdrant delete per collection → read-back confirmation with bounded retries/backoff → storage object delete → hard-delete chunk/mapping rows; unconfirmed points abort before rows delete; crashes leave detectable orphans cleaned later.
- Embedding migration operations run synchronously via API/background endpoints with state rows `kb_embedding_migrations` (create/dual-write/backfill/cutover/rollback/retire).

## Prompt-log queue

- `services/prompt_logging/queue.py`: in-process bounded queue per deployable (platform-workspace + gateway-python-legacy each own one); writer thread batches/flushes rows; fail-open enqueue (`put_nowait`; full/error increments dropped counters, never blocks request); whole-row encryption happens before enqueue; graceful stop drains up to 10s; retention job/scheduler NULLs bodies past `expires_at` while keeping metadata.
- Capture resolution (`resolution.py`): workspace pin from key row first (fail-closed unknown on lookup error) → setting disabled/absent no-capture → zero-retention veto (fail-closed suppress, counter `promptlog.zero_check_failed`) → global mode match or keys-mode allow-list/override (empty targets no-capture) → effective scope-stamped row kwargs and `expires_at`. Default off; no team layer.

## Generation sweep and repair

- `gateway-python-legacy` startup: `_sweep_stale_generations("gateway restarted")` marks `QUEUED/RUNNING` messages/runs `FAILED` (tasks gone after restart), clears non-durable active-state cache. Shutdown: stops drivers, persists partial text as `FAILED`, sweeps. `platform-workspace` clears cached state on startup but never sweeps (pinned by ownership test). Rust gateway has no generation state.
- Approval expiration sweep helper (`services/tools/approvals.py::sweep_expired_approvals`) expires pending approvals; execution state remains persisted for cancel/recovery.

## Failure and ordering guarantees

- Scheduler jobs never crash process; per-job try/except + logs; lock contention skips.
- Outbox at-least-once; PG durable; Valkey stream bounded; money events unique per request/type.
- Purge fail-closed on legal hold; per-user transaction rollback protects other purges; storage/Qdrant best-effort with logs and read-time orphan dropping.
- Email routing: pytest captured, local sandbox reroute, otherwise SMTP/outbox log; never silently drops.

## Tests

`test_outbox.py`, `test_reliability_p2b.py`, scheduler/purge/retention tests, KB ingest/purge sweeper tests, prompt-log queue/resolution tests, ownership tests (sweep/scheduler), `test_sweep_ownership`, and contract `ledger_append`/`usage_record` fixtures.

## Known limitations

- In-process schedulers/queues assume one active replica per owner; lock TTL expiry can overlap work but row claims/dedupe prevent duplicates (not all jobs have row-level claims; documented limitation).
- Published outbox rows never auto-cleaned in-process; stream entries can be lost before consumer reads (accepted).
- No external job broker/worker deployable; backups/OTel/alerting remain manual/gap areas.
- Eval worker durable queue scheduling deferred (helpers exist); prompt-log purge of metadata is not implemented (bodies only).
- Scheduler `wait=False` shutdown can drop in-flight scheduled work (accepted risk); relay join bounded.
