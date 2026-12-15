# Database Integrity Report — FINAL-02

## Migration chains (linear, single head both sides)

| Side | Head | Parent chain tail | # revisions |
|---|---|---|---|
| `org` | `325e07fea96b` (P1 scoped idempotency) | `… → 07b886a5c52f → 325e07fea96b` | 15 files in `backend/alembic/versions/` |
| `rust-dev` | `1cc5e1d21232` (S1-06 outbox) | `… → 325e07fea96b → 1cc5e1d21232` | 16 files (+1) |

Proof: `git diff org rust-dev -- backend/alembic/versions/` shows **exactly one added file** (`1cc5e1d21232_s1_06_outbox_events.py`, +58/−0) and zero modifications to any existing revision. `down_revision = '325e07fea96b'`, no `branch_labels`/`depends_on` — linear extension, single head preserved. `alembic check` green on both sides (baseline report: org green; completion report: `1cc5e1d21232` green).

## New tables: ONE (`outbox_events`)

`upgrade()` = `create_table("outbox_events")` + 3 indexes only. Columns: `aggregate`, `aggregate_id`, `type`, `payload` (JSONB), `occurred_at`, `published_at` (nullable), `schema_version`, `request_id` (nullable), `id` (UUID PK), `created_at`, `updated_at`. Indexes: partial unique `(request_id, type)` for money events (`usage.recorded`/`hold.settled`/`hold.refunded` — double-append adopts), `(published_at, occurred_at)` unpublished scan, `(aggregate, aggregate_id)`. **No backfill** (all rows new by construction). `downgrade()` drops indexes + table; docstring notes unstaged events are lost while ledgers stay source (lossy-downgrade notice, accepted).

## Destructive DDL: NONE

No `drop_table`, `drop_column`, `alter_column` (narrowing), or data rewrite exists in the diff — the added revision contains only `create_table`/`create_index`. All 15 pre-existing revisions are byte-identical. No column was renamed, retyped, or removed on any existing table (~95 tables unchanged).

## Ownership / ledger behavior preserved

- Ledger engines untouched: `git diff --stat org rust-dev -- backend/src/tollms/services/request_logs* backend/src/tollms/services/observability backend/src/tollms/services/budgets/` → only additive `spend_snapshot_micros` in `pools.py` (+21, same dual-ledger SUM + OPEN-holds math, fail-open).
- Money-move paths (settle/refund) gained once-semantics via the outbox partial-unique key + relay dedupe (`s1_outbox/test_outbox.py`, 8 tests; ledger suites 63/63 green).
- Ownership ratchet: `s1_boundary/test_s3_ownership.py` (3 tests) + `test_no_tables.py` (S2 opens no DB tables) enforce the S1/S2/S3/S4 split without moving any existing table.
- ORM registration: `models/__init__.py` +1 line (`OutboxEvent` import); no existing model touched.

## Verdict

Single linear head `org 325e07fea96b` → `rust-dev 1cc5e1d21232`; one additive table; zero destructive DDL; ledger/ownership semantics preserved and ratchet-tested.
