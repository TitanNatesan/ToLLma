# 11 — Outbox Consumer Contract (REQ-P2-06 + REQ-P2-01)

Status: ratified. Source of truth for the `tollma:events` stream contract and
for background-worker pinning. No code changes proposed — this document pins
existing behavior so future consumers and deployables cannot drift from it.
Re-verified 2026-12-14 against the post-R-1 topology (monolith deleted): only
stale deployable names were corrected; stream identity, delivery semantics,
MONEY_TYPES rules and the no-consumer decision are unchanged.

Evidence pointers use `backend/src/tollms/...` paths, except `apps/...`
citations which live at `backend/apps/...`.

## 1. Stream identity

| Item | Value |
|---|---|
| Stream name | `tollma:events` (`services/outbox/relay.py:49` `STREAM`) |
| Sink | Valkey Stream via `XADD` |
| Retention | `MAXLEN ~ OUTBOX_STREAM_MAXLEN` (`= 100_000`, `relay.py:52`) — approximate, server-side trim on `XADD` |
| Durable record | `outbox_events` in Postgres (authoritative). The stream is best-effort fan-out over a durable PG log, not the record of truth (`relay.py:11-17`) |

`MAXLEN ~` is approximate by design: the real bound is the cap plus at most
one stream macro-node (100 entries). Memory stays bounded; the count is never
exact. Do not rely on exact stream length.

## 2. Delivery semantics: at-least-once

The relay is publish-then-mark: it `XADD`s each row, then marks
`published_at` in the same commit scope. A crash between `XADD` and mark
replays the row (`relay.py:3-9`, `models/outbox.py:1-6`).

Consequences (non-negotiable for every consumer):

1. **Duplicates are normal.** Every consumer MUST dedupe.
2. **Dedupe key is `(request_id, event_id)`** — `event_id` == outbox row id,
   both carried as stream fields by `_fields` (`relay.py:55+`, docstring
   `relay.py:3-5`).
3. Consumers must be idempotent on that key. No exactly-once processing is
   offered by the stream.

## 3. Producer rule: platform-workspace relay only

Exactly one producer exists: the outbox relay sidecar thread started by
`api/lifespan.py:start_background_pipelines` (`lifespan.py:75-89`,
`relay.py:204-210`), invoked only from `apps/platform_app/main.py:120`.

Forbidden producers:

- `gateway_app`, `runtime_app` — never start the relay.
- Monolith (deleted per R-1, 2026-12-14) — no longer a deployable; it never
  started the relay while it existed (`relay.py:205-206`,
  `platform_app/main.py:118-119`).

Cross-replica safety is the per-batch Valkey lock (crash-recovery dedup with
a TTL, not leader election — deploy one active replica). Row claims use
`FOR UPDATE SKIP LOCKED`, so even an expired-lock overlap stays duplicate-free
at claim time and the consumer dedupe absorbs the at-least-once replay
(`relay.py:207-219`).

## 4. Consumer rules

1. **Dedupe key mandatory.** No consumer may process a stream entry without
   deduping on `(request_id, event_id)` first (§2).
2. **No consumer groups today.** There is no consumer yet, so creating a
   group would be speculative (`relay.py:21-23`).
3. **P4 trigger condition.** Move to consumer groups (`XREADGROUP` + `XACK` +
   `MINID`-style trimming, i.e. ack-based retention) only when a **second
   consumer is demonstrated** — i.e. a real, deployed second reader whose
   delivery/retention needs cannot be met by the current
   publish-then-mark + `MAXLEN ~` fan-out (per ADR-07, `relay.py:27-28`).
   The second-consumer proposal must name the retention kena and own the
   group lifecycle (creation, ack discipline, trimming). Until then, plain
   `XREAD` + mandatory dedupe.
4. **Loss window accepted.** An entry trimmed before a consumer reads it is
   lost to that consumer. Accepted because 100k entries is far above current
   volume and unpublished PG rows always replay (`relay.py:18-21`).

## 5. MONEY_TYPES adopt rules (REQ-P2-01)

`models/outbox.py:28` defines:

```python
MONEY_TYPES = ("usage.recorded", "hold.settled", "hold.refunded")
```

Rules:

1. Only `MONEY_TYPES` carry the partial unique index
   `uq_outbox_events_request_type` on `(request_id, type)`,
   `WHERE request_id IS NOT NULL AND type IN (...)` (`models/outbox.py:44-55`).
2. A double-append with the same `(request_id, type)` for a money type
   **adopts the existing row** instead of inserting a second one —
   exactly-once ledger-append for money authority.
3. `ledger.persisted` rows are informational (one per owner commit), NOT
   unique-constrained; ledger rows themselves dedupe via their adopt rules
   (`models/outbox.py:11-12`).
4. Informational (non-money) event types may repeat — consumers must still
   dedupe on `(request_id, event_id)` per §2.
5. Full event catalog: `EVENT_TYPES` (`models/outbox.py:32-37`); design
   rationale in `docs/migration/stage-1/OUTBOX_DESIGN.md`.

## 6. Shutdown / replay behavior

| Case | Behavior |
|---|---|
| Relay `stop()` | Bounded join, at most 10s (`relay.py:305-320`). A publish still in flight is abandoned with the daemon thread; the row stays unpublished and replays. |
| Relay crash / restart | Unpublished == pending by construction (`relay.py:8-9`). All `published_at IS NULL` rows replay in causal order on next pass. No operator action needed. |
| Failed publish | Row stays unpublished, retried on next pass (`relay.py:8-9`). Field coercion in `_fields` closes the poison-row vector (`relay.py:55-60`). |
| Published rows | Retained until an operator cleanup — none exists in-process today (`relay.py:15-17`). |
| Consumer crash | Requirement on future consumers (no consumer exists yet per `relay.py:21-23`): a consumer MUST re-read from its last position; duplicates absorbed by mandatory `(request_id, event_id)` dedupe (§2). No redelivery protocol exists beyond replay-from-position. |

## Appendix A — Worker-pinning ratification (REQ-P2-01)

Each background worker has exactly one owner. No moves, no duplicates.
"No moves" means: do not relocate a start call to another deployable or
lifespan without amending this table. "No duplicates" means: no deployable
outside the owner column may start the worker.

| Worker | Owner (starts) | Never starts | Shutdown | Notes |
|---|---|---|---|---|
| Outbox relay | platform-workspace (`platform_app/main.py:120` via `lifespan.start_background_pipelines`, `lifespan.py:75-89`) | gateway, runtime (monolith deleted) | `stop_background_pipelines` (`lifespan.py:92-99`), ≤10s join | Single producer of `tollma:events` (§3) |
| KB ingest worker | platform-workspace (same call site) | gateway, runtime (monolith deleted) | same, ≤30s join; orphaned job rows recovered at next startup / 10-min sweep after 1h stale window (`ingest_worker.py:215-242`, `426-433`) | Lock-guarded, `FOR UPDATE SKIP LOCKED` claims |
| Promptlog queue | platform-workspace (`platform_app/main.py:121`) AND gateway (`gateway_app/main.py:64`) — one in-process queue per deployable process, in-process queue, never crossing a deployable boundary | runtime only (`runtime_app/main.py:42-50` Valkey-only lifespan) | `promptlog_queue.stop()` on lifespan exit; best-effort drain ≤10s (`queue.py:176-188`) | In-process `queue.Queue`, fail-open enqueue (`queue.py:231-291`: `put_nowait`, `Full` → `dropped`) |
| Model-repository scheduler | platform-workspace (`platform_app/main.py:112` via `start_schedulers`) | gateway, runtime | `stop_schedulers` (`lifespan.py:66-72`) | Startup + every 6h, `tollma:lock:model_repo_sync` |
| Operations (jobs) scheduler | platform-workspace (same call site) | gateway, runtime | same | 9 jobs, shared `tollma:lock:model_repo_scheduler`, coalesce + `max_instances=1` per job |
| Stale-generation sweep | gateway (`gateway_app/main.py:62`, `_sweep_stale_generations`) | platform (must not reference `sweep_stale_running` — pinned by `test_sweep_ownership`; `lifespan.py:8-15`) | n/a (one-shot at startup/shutdown) | A-03 single-owner rule; platform only stops drivers via `stop_generation_tasks`; monolith deleted |
| Runtime app | n/a — Valkey-only lifespan, no schedulers, no DB engine (`runtime_app/main.py:5`) | all of the above | n/a | Explicitly worker-free by design |

Replica policy (global): single active replica per owner deployable. Locks
are crash-recovery dedup with a TTL, not leader election — a second live
scheduler/consumer would contend on the same locks and log skips, never
double-run (`lifespan.py:102-109`, `log_scheduler_ownership`).
