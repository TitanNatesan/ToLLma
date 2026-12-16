# Background Processing — Low-Level Design

## Worker ownership (single-active rule)

| Worker | Owner deployable | Claiming / lock | Never starts in |
|---|---|---|---|
| Single durable worker (`services/jobs/worker.py`) — passes: `agent-runs`, `eval-runs`, `kb-ingest`, `kb-embedding-migrations`, `memory-embeddings` | `platform-workspace` (`api/lifespan.py::start_platform_worker`) | Row claims `FOR UPDATE SKIP LOCKED`; per-pass exception isolation; startup recovery hooks; poll 1 s; no per-pass Valkey lock | gateway, runtime |
| Operations scheduler (9 jobs) | `platform-workspace` (`api/lifespan.py::start_schedulers`) | Per-job lock `tollma:lock:scheduler:<job-id>` | gateway, runtime |
| Model-repository scheduler | `platform-workspace` | `tollma:lock:model_repo_sync` | gateway, runtime |
| KB purge backends registration | `platform-workspace` lifespan | — | gateway, runtime |
| Prompt-log capture | Synchronous fail-open append in `services/prompt_logging/capture.py` (in request/ledger path); **in-memory queue/thread removed** | — | — |
| Generation driver tasks + stale-generation sweep | In-process generation manager in `platform-workspace`; startup/shutdown sweep `QUEUED/RUNNING→FAILED` **only** `platform-workspace` (`apps/platform_app/main.py`) | in-process + DB guard | Rust gateway holds no generation state; runtime none |
| Provider-runtime | None (Valkey-only lifespan; no schedulers/DB/workers) | — | — |
| Outbox relay/consumer | **Removed**; durable `outbox_events` audit/idempotency table remains (same-transaction append; daily 180-day retention sweep; no consumer) | — | — |

Replica policy: deploy one active replica per owner. Row claims and per-job Valkey locks are crash-recovery dedup, not leader election; a second scheduler/worker may contend/log skips (durable row claims prevent duplicate pass work).

## Single durable worker (`services/jobs/worker.py`)

Starts after cache and KB purge backends are ready; runs `recover_on_startup()` once, then sequential passes each cycle. No dedicated container/DNS identity.

| Pass | Module | Behavior |
|---|---|---|
| `agent-runs` | `services/agents/worker.py` | Startup/periodic recovery: stale running runs requeued up to bounded attempts then failed; claims queued runs (`FOR UPDATE SKIP LOCKED`, attempts+1, heartbeat), decrypts Fernet input, executes `services/agents/executor.py::run_loop/recover_run` with production defaults (canonical provider-runtime model call, real tool registry/MCP/approvals builder with stored HTTP endpoint, KB retrieval via `services/kb/rag.py`, memory recall hook, guardrail bindings), persists steps/status, handles approval parking/resume/cancel, canonical accounting per run |
| `eval-runs` | `services/evals/worker.py` | Reclaims stalled runs/exhausted attempts; claims queued `eval_runs`; authorizes target owner scope; executes all 9 targets via `services/evals/executor.py` (`model_behavior`, `prompt_version`, `agent_version`, `retrieval_quality`, `retrieval_config`, `embedding_quality`, `ocr_quality`, `guardrail`, `tool_execution`) with documented `input_ref` contract; unsupported/unresolvable per-case errors; deterministic failures → terminal `partial`; whole-run infra retries then `failed`; persists `model_id`/`finished_at` |
| `kb-ingest` | `services/kb/ingest_worker.py` | Startup recovery; claims queued/retryable `kb_ingest_jobs` with `next_attempt_at` backoff; reads stored blob; extracts via native/OCR routing; chunks; embeds via shared executor (local embd or external BYOK via runtime canonical embeddings); dual-writes per-model `kb_chunk_embeddings` + Qdrant upsert; updates job/document status; failures bounded retries/attempt tracking |
| `kb-embedding-migrations` | `services/kb/migration_worker.py` | Claims active `kb_embedding_migrations`, backfills a bounded batch of chunks into target model collection using target model's embedding callback, tracks indexed/total counts for count-gated cutover |
| `memory-embeddings` | `services/embeddings/worker.py` | Claims queued/failed `memory_fact_embeddings`; validates fact active/non-expired; decrypts content in memory; embeds document-side via shared executor; upserts id-only Qdrant memory point; marks indexed/failed with bounded attempts (max 3); cleans deleted/expired/orphan mappings (best-effort point drop + row delete); plaintext never logged |

## Operations scheduler (`services/jobs/scheduler.py`)

APScheduler `BackgroundScheduler`; skipped under pytest; **each job guards its own lock** `tollma:lock:scheduler:<job-id>` (different jobs never starve each other; same-job overlap skips), per-item exception-isolated, coalesced, `max_instances=1`:

| Job | Cadence | Behavior |
|---|---|---|
| `budget-holds` | Every 5m | Expire stale `held` budget holds (`services/accounting.expire` / holds reconcile semantics); canonical unless late finalize arrives |
| `approval-expiry` | Every 5m | Expire pending agent/tool approvals (`services/tools/approvals.py::sweep_expired_approvals`) |
| `provider-health` | Daily (24h) | Re-validates active providers via canonical `provider_runtime` client probe → runtime `/internal/v1/probe`; updates health/reliability state; emits events |
| `usage-rollup` | Hourly | Rebuilds `usage_daily_aggregates` for yesterday + today from `usage_ledger` via idempotent upsert (`services/admin/rollup.py`) |
| `ops-cleanup` | Daily | Deletes used/expired reset/verification tokens |
| `account-deletion` | Daily | Sends 7-day/1-day reminders (stages 1→3), purges due accounts per-user; any active legal hold defers all purges globally (fail-closed); per-user rollback + failed `PurgeAuditLog` row on error, continues other users. Purge covers ~40 tables with explicit deletes + cascades, Qdrant point drops, KB/attachment blob deletion, session/key revocation; root-of-org protection transfers or blocks (`_ensure_org_transfer`) |
| `promptlog-cleanup` | Daily | NULLs expired prompt-log encrypted bodies/tokens keeping metadata rows |
| `memory-sweep` | Daily | Expires memory facts and drops mapped Qdrant points (best-effort) |
| `retention-purge` | Daily | Hard-purge terminal retention rows: settled/refunded/expired budget holds, old budget events, durable `outbox_events` older than `OUTBOX_RETENTION_DAYS` (180 days), terminal KB ingest jobs; lock-guarded, fail-open, idempotent |

The prior `eval-worker` scheduler job was removed; eval execution belongs to the durable worker `eval-runs` pass.

## Model-repository sync scheduler

`services/model_repository/scheduler.py`: startup run + every 6h under `LOCK_REPO_SYNC`; fetch models.dev api.json/models.json/catalog consistency check, canonicalize provider-model associations, upsert provider catalog, per-record fault isolation, preserve raw payloads, record `model_repository_sync_runs`; failed/empty merge changes only bookkeeping; manual trigger via API lock-guarded (concurrent → 422). See `docs/design/providers-and-models/README.md`.

## Durable outbox (audit/idempotency table; retention cleanup; no consumer)

Implemented in `services/outbox/append.py`; the relay/stream (`services/outbox/relay.py`, `tollma:events`) and consumer are deleted:

- **Durable record**: `outbox_events` in PostgreSQL is the durable audit/idempotency event record. `append_event` stages a row in the caller transaction and never commits; caller owns commit. Canonical accounting finalize/refund stages ledger/hold events in the same transaction. `append_best_effort` commits only for documented post-commit branches for **non-money informational events**; passing any `MONEY_TYPES` event logs an error and raises `ValueError` before touching the session (money events must use owning-transaction `append_event` and can never be silently dropped).
- **Event types & money adoption**: `MONEY_TYPES = ("usage.recorded", "hold.settled", "hold.refunded")` identified by partial unique index `uq_outbox_events_request_type` on `(request_id, type)` WHERE request_id IS NOT NULL AND type IN (...). Double-append for money type adopts existing row; non-money events (`ledger.persisted`, etc.) may repeat.
- **Consumers**: none in repository; Valkey Stream fan-out/`tollma:events` removed. Future consumers read durable rows directly and dedupe `(request_id, event_id)`.
- **Retention cleanup**: daily `retention-purge` calls `purge_old_events`; rows older than `OUTBOX_RETENTION_DAYS` (180 days) are hard-purged (idempotent, fail-open 0), aligned past the 90-day terminal hold/180-day budget-event windows so money-event idempotency rows outlive replay windows. This is the only row-retention mechanism for the table.
- **Full event payloads**: `usage_record.schema.json` defines `usage.recorded`; ledger rows carry `request_id`.

## KB ingest / purge

- Ingest runs in the single durable worker pass (`kb-ingest`), row-claimed with `FOR UPDATE SKIP LOCKED`; job states queued/processing/ready/failed; bounded retry via `next_attempt_at`; failures leave no partial ready document. Extraction routes native vs OCR (`ocr` service); PDF rasterization settings apply.
- Document purge sweeper enforces tombstone-first order: PG tombstone (`status='purged'`, reads fail closed) → Qdrant delete per collection → read-back confirmation with bounded retries/backoff → storage object delete → hard-delete chunk/mapping rows; unconfirmed points abort before rows delete; crashes leave detectable orphans cleaned later.
- Embedding migration backfill is a durable worker pass (`kb-embedding-migrations`); API lifecycle controls create/dual-write/cutover/rollback/retire with count gating.

## Prompt logging (synchronous fail-open)

- No queue/thread: `services/prompt_logging/capture.py` resolves policy, truncates, encrypts and persists synchronously in the caller/ledger path, fail-open (config/capture errors logged and dropped, never break the request); `services/prompt_logging/queue.py` is removed.
- Capture resolution (`resolution.py`): workspace pin from key row first (fail-closed unknown on lookup error) → setting disabled/absent no-capture → zero-retention veto (fail-closed suppress, counter `promptlog.zero_check_failed`) → global mode match or keys-mode allow-list/override (empty targets no-capture) → effective scope-stamped row kwargs and `expires_at`. Default off; no team layer.
- The internal seam `POST /internal/v1/prompt-log-append` uses the same capture engine (dedupe `(request_id, generation_id)`; policy-disabled returns `stored=false`).

## Generation sweep, approvals, and recovery

- `platform-workspace` startup/shutdown: marks `QUEUED/RUNNING` generations `FAILED` (`services/generation/runs.py::sweep_stale_running`), clears non-durable active-state cache; shutdown stops drivers/drains ≤10 s then sweeps. Rust gateway has no generation state; provider-runtime none.
- Approval expiration sweep (`approval-expiry` job) expires pending approvals; worker claim/recovery handles stale agent runs and parked approvals on restart.
- Evals reclaim stalled running runs at startup/periodically; exhausted attempts fail terminally.

## Failure and ordering guarantees

- Worker passes isolate per-pass exceptions; row claims prevent duplicate processing across passes/replicas; startup recovery hooks run before first pass.
- Scheduler jobs never crash process; per-job try/except + logs; lock contention skips.
- Outbox is durable same-transaction PostgreSQL; no best-effort Valkey fan-out path exists anymore.
- Purge fail-closed on legal hold; per-user transaction rollback protects other purges; storage/Qdrant best-effort with logs and read-time orphan dropping.
- Email routing: pytest captured, local sandbox reroute, otherwise SMTP/outbox log; never silently drops.

## Tests

`test_outbox.py`, `test_reliability_p2b.py`, scheduler/purge/retention tests, KB ingest/purge sweeper/migration tests, memory embedding worker tests, eval worker/executor tests, agent worker tests, prompt-log capture/resolution tests, ownership tests (`test_sweep_ownership`, `test_phase1_architecture.py` asserting deleted `gateway_app`, no outbox relay, no prompt-log queue), contract `ledger_append`/`usage_record` fixtures.

## Known limitations

- Single-active-replica scheduling/worker assumption; row claims/locks are not leader election.
- `outbox_events` has no in-repo consumer; durable audit/idempotency rows are hard-purged daily after 180 days (`OUTBOX_RETENTION_DAYS`) by `retention-purge`; same-transaction append only, and money events are rejected by `append_best_effort`.
- No external job broker/worker deployable; backups/OTel/alerting remain manual/gap areas.
- Prompt-log capture is synchronous (latency on request path bounded/fail-open); prompt-log metadata persists after body expiry.
- Scheduler `wait=False` shutdown can drop in-flight scheduled work (accepted risk); durable worker join bounded and in-flight claims recover at next startup.
- MCP/external tool live verification requires public HTTPS endpoints + creds (loopback/private SSRF-blocked).
