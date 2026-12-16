# S1-06 — OUTBOX_DESIGN: ledger-append exactly-once + transactional outbox

Stage 1 single-deployable seam. Status: **table design implemented; relay/stream superseded and removed (2026-12-16)**.

> **Current state:** PostgreSQL `outbox_events` remains a durable same-transaction **audit/idempotency** table appended by `services/outbox/append.py` and staged by canonical accounting finalize/refund (ledger + hold + outbox + legacy projections in one transaction). Daily `retention-purge` hard-purges rows older than `OUTBOX_RETENTION_DAYS` (180 days); `append_best_effort` rejects money events with `ValueError` (money events require owning-transaction `append_event`). The Valkey Stream relay `services/outbox/relay.py`, stream `tollma:events`, `published_at` publishing flow, and consumer-stream sections below are **removed/not present**. No in-repo consumer exists; future consumers read durable rows and dedupe `(request_id, event_id)`. Sections 1–4 and 6 table/event semantics still describe the durable table; section 5/7 relay/stream operations are historical.

## 1. Tables

`outbox_events` (migration `1cc5e1d21232`; current head `p4a_async_runtime`):

| column | type | notes |
|---|---|---|
| id | UUID PK | `event_id` (future consumer dedupe key) |
| aggregate | TEXT | `request` / `request_log` / `api_request_log` / `message` / `hold` |
| aggregate_id | TEXT | row id (or request_id for usage events) |
| type | TEXT | `usage.recorded` / `ledger.persisted` / `hold.settled` / `hold.refunded` |
| payload | JSONB | per-catalog shapes below |
| occurred_at | timestamptz | staged order |
| published_at | timestamptz NULL | retained legacy column; no relay publishes now |
| schema_version | INT | 1 |
| request_id | TEXT NULL | partial UQ `(request_id, type)` for money events only |

Partial unique index `uq_outbox_events_request_type`:
`WHERE request_id IS NOT NULL AND type IN ('usage.recorded','hold.settled','hold.refunded')`.

## 2. Event catalog

- `usage.recorded` — one per AI request; payload = UsageRecord contract (tokens + Decimal-as-string costs + streaming/estimated). Canonical accounting finalize stages it in the same transaction; duplicate append for a money type adopts the existing row (partial UQ).
- `ledger.persisted` — informational; not unique-constrained; may repeat.
- `hold.settled` / `hold.refunded` — emitted by canonical accounting finalize/refund when a hold transitions terminal; payload: hold/scope/amount + tokens/actual_cost_usd or reason + request_id (legacy compatibility shims map onto canonical outcomes).

## 3. Transaction boundaries

- Canonical accounting finalize/refund commits `usage_ledger` + `budget_holds` terminal transition + same-transaction `outbox_events` + legacy projections (`api_request_logs`/`request_logs`) in one transaction; failure rolls back and caller fails closed 503.
- Other writers stage outbox rows in their owner transaction via `append_event` (never commits); `append_best_effort` exists only for documented post-commit **non-money** branches and rejects `MONEY_TYPES` with `ValueError`.
- Daily `retention-purge` hard-purges rows older than `OUTBOX_RETENTION_DAYS` (180 days; `purge_old_events`, idempotent/fail-open); no consumer exists.
- `requests_logs`/`messages` ledger-append branches are legacy compatibility paths; `messages` ledger target removed.

## 4. Settle/refund once-semantics

Keyed idempotent on canonical accounting `request_id` (+fingerprint/status row guards); concurrent duplicates serialize on hold row lock and losses return current terminal status without double-moving ledger/hold. Old hold endpoints (`budget-settle`/`budget-refund`) are compatibility shims with no production caller.

## 5. Relay worker (`services/outbox/relay.py`) — REMOVED

The relay module is deleted; no process XADDs `tollma:events`; no `published_at` marking, no stream trimming, no consumer groups. `published_at` remains a dormant column.

## 6. Consumer rules (for future durable readers)

1. Dedupe on `(request_id, event_id)`; `event_id` is globally unique.
2. Never treat redelivery as a new charge — money authority is `usage_ledger`/`budget_holds`.
3. Per-aggregate causal order only (`occurred_at`); no global ordering.
4. `usage.recorded` is the countable event; `ledger.persisted` is informational.
5. Read durable `outbox_events` rows directly (no Valkey stream exists); no in-repo consumer yet.

## 7. Valkey Streams ops — historical / not applicable

`tollma:events` stream, `MAXLEN` trimming, `XLEN`/`XRANGE`, and relay lag inspection are no longer part of the identified topology. Inspect durable rows with SQL (e.g. `SELECT type, count(*) FROM outbox_events GROUP BY type`). No stream consumer/relay exists in the repository.
