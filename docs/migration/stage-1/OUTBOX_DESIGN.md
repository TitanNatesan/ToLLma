# S1-06 — OUTBOX_DESIGN: ledger-append exactly-once + transactional outbox

Stage 1 single-deployable seam. Status: implemented (S1-06).

## 1. Tables

`outbox_events` (migration `1cc5e1d21232`, head on `325e07fea96b`):

| column | type | notes |
|---|---|---|
| id | UUID PK | == `event_id` on the stream (consumer dedupe key) |
| aggregate | TEXT | `request` / `request_log` / `api_request_log` / `message` / `hold` |
| aggregate_id | TEXT | row id (or request_id for usage events) |
| type | TEXT | `usage.recorded` / `ledger.persisted` / `hold.settled` / `hold.refunded` |
| payload | JSONB | per-catalog shapes below |
| occurred_at | timestamptz | staged order (relay polls by this) |
| published_at | timestamptz NULL | NULL = pending; set on successful XADD |
| schema_version | INT | 1 |
| request_id | TEXT NULL | partial UQ `(request_id, type)` for money events only |

Partial unique index `uq_outbox_events_request_type`:
`WHERE request_id IS NOT NULL AND type IN ('usage.recorded','hold.settled','hold.refunded')`.

## 2. Event catalog

- `usage.recorded` — one per AI request, from the `request_logs` ledger-append
  branch only (single money authority; payload = UsageRecord contract:
  tokens + Decimal-as-string costs + streaming/estimated). Cross-ledger replay
  with the same `request_id` adopts the existing row (pre-check + UQ savepoint).
- `ledger.persisted` — informational, one per owner commit, from all three
  ledger branches (`api_request_logs`, `request_logs`, `messages` triplet).
  Not unique-constrained; ledger adopt rules bound it to one per request.
  The `api_request_logs` branch emits this only (metadata-only ledger, and its
  engine commits itself so the outbox follows in a second commit).
- `hold.settled` / `hold.refunded` — from `POST /internal/v1/budget-settle` /
  `/budget-refund`, emitted only when the transition actually fires
  (held → terminal). Payload: hold/scope/amount + tokens/actual_cost_usd or
  reason + request_id.

## 3. Transaction boundaries (kept, not restructured)

- `request_logs` + `messages` branches: outbox rows join the owner `db.commit()`
  (same transaction; failure rolls everything back → 500, S1 fails closed).
- `api_request_logs` branch: `log_request` commits itself (existing behavior);
  outbox follows via best-effort append + own commit (never raises).
- settle/refund: `holds` service commits itself; endpoint serializes with
  `SELECT … FOR UPDATE`, replays return the current row pre-service, outbox
  follows best-effort only on transition.

## 4. Settle/refund once-semantics

Keyed idempotent on `(hold_id, request_id)`: row lock in the endpoint +
state-machine guard (`held → settled/refunded/expired`, service backstop).
Concurrent duplicates serialize on the lock; losers see a terminal row and
return it. Refund-after-settle (or reverse) returns current status, emits
nothing, never double-moves.

## 5. Relay worker (`services/outbox/relay.py`)

- `relay_batch(db, client)`: poll unpublished (`ORDER BY occurred_at, id`,
  `FOR UPDATE SKIP LOCKED`), `XADD tollma:events` fields
  `{event_id, type, aggregate, aggregate_id, request_id, schema_version, payload}`,
  mark `published_at`, commit per row. Returns count. Never raises.
- `relay_forever(session_factory, client_factory)`: sidecar loop, idle 1s when
  drained, 5s backoff when Valkey is down. Never raises.
- Publish-then-mark: a crash between XADD and mark replays the row —
  at-least-once by design; consumers dedupe on `(request_id, event_id)`.
  Unpublished rows survive relay restarts (pending == unpublished).

## 6. Consumer rules

1. Dedupe on `(request_id, event_id)`; `event_id` is globally unique.
2. Never treat redelivery as a new charge — money authority is the ledger.
3. Per-aggregate causal order only (`occurred_at`); no global ordering.
4. `usage.recorded` is the countable event; `ledger.persisted` is informational.

## 7. Valkey Streams ops

- Stream `tollma:events`, cap with `MAXLEN ~` on growth (operator sets, e.g.
  `XADD … MAXLEN ~ 100000` — relay leaves trimming to the operator, not code).
- Inspect: `XLEN tollma:events`, `XRANGE tollma:events - + COUNT 10`.
- Lag: `SELECT COUNT(*) FROM outbox_events WHERE published_at IS NULL`.
- Poison rows: none — relay never parses payloads, only ships them.
- NATS JetStream replaces the sink only with a second consumer (ADR-07).
