# Usage, Accounting, and Budget — Low-Level Design

This document covers token/cost accounting, public gateway limits and reservations (Python + Rust), durable budget holds/pools, spend snapshots, money outbox events, and analytics rollups.

## Token and cost model

- **Units**: prices are per-1M tokens; bills are Decimal; wire money is decimal strings per-1M; Valkey budget counters use integer micro-USD (`1_000_000` micros per USD) with ceiling conversion so estimates never under-reserve.
- **Cost calculation** (`services/gateway/costing.py`, Rust `costing.rs` parity):
  - Provider prompt totals are inclusive of cache tokens: `billed_prompt = max(0, prompt - cache_read - cache_write)` charged at input rate; cache read/write charged at their explicit rates; `billed_completion = max(0, completion - reasoning)` charged at output rate; reasoning charged at explicit reasoning rate else output rate.
  - `is_priced(prices)` true when any rate nonzero; when false, money fields persist NULL (never `$0`); UI shows "unpriced".
  - `pricing_pin(repo)`: `models.dev:<repo updated_at iso>`, `registered-model` when only registered prices applied, null when unknown. History never re-prices; pin travels with ledger rows.
  - Missing provider token counters fall back to char-based estimator (`services/tokens.py`, len//4 heuristics) and set `usage_estimated=true` only when both prompt/completion counters are missing; identical inputs produce identical outputs (golden parity tests).
  - Media costs use model/repository media rate cards where applicable (`metadata` details on media message rows); unpriced media remains null.
- **Ledgers**: three distinct ledgers exist and must not be merged:
  1. `api_request_logs` — public edge metadata ledger (no payloads; request_id indexed; UA parsed; geo optional/null; success-only `last_used_at` stamp; ledger append failures fail closed at the gateway).
  2. `request_logs` — internal chat/generation status ledger (status success/failed/cancelled/regenerated, streaming/regeneration/usage_estimated flags); only `request_logs` emits `usage.recorded`.
  3. `messages` — chat message rows carrying usage triplet/cost/latency/status/pricing provenance; generation finalize writes once per terminal path.
  - `_terminal_payload`/finalize semantics: exactly one terminal path per outcome (`_finish_completed/cancelled/failed`), partial content billed as estimated actuals, shutdown/interrupt persists FAILED with reason, cancel flag in Valkey polled while streaming.
- **Analytics rollups**: `services/admin/rollup.py` rebuilds UTC daily aggregates (`usage_daily_aggregates`, unique scope day/user/provider/model) idempotently for yesterday+today hourly; admin live aggregation authoritative for short ranges, rollups as long-range accelerator; analytics byte-identical goldens tested (`test_analytics_parity.py`). Range boundaries/labels UTC (frontend labels UTC, DEF-QA-11).

## Per-key limits and reservations (`services/gateway/limits.py`, Rust `limits.rs`)

Valkey keyspace `tollma:apilim:*`:
- Fixed-window counters: `rpm/rph/rpd/tpm/tpd` per key (window seconds 60/3600/86400); optional model-scoped `model:{provider}:{model}` windows; `Retry-After` = seconds to window end.
- Spend counters: `spend:{period_index}` (period = epoch // (budget_reset_days*86400) or `all`; TTL = days*86400 or none), `spend:d:{YYYY-MM-DD}` (TTL 2d), `spend:m:{YYYY-MM}` (TTL 40d), per-model spend, org spend `org-spend`.
- Reservation slot: `reserve:{provider}:{model}:{request_id}` (legacy without request_id) TTL 3600s; `check_request` atomically INCRs token/cost counters by estimate and verifies caps. If readable spend + estimate over cap → deny 403 and roll back own reservation. Unreadable counters/rate windows fail open (logged).
- `record_usage` reconciles estimate→actuals (INCRBY delta clamped at zero), never denies completed calls; if actuals land over any cap, sets `overbudget` flag (TTL to next UTC day) + audit log; subsequent requests denied 403 before reserving.
- Ordering in `key_policy.enforce_chat_policy`: owner active/deleted/pending → key enabled/expiry (404-oracle semantics upstream) → IP allow/deny (deny wins, fail-closed on missing/unparseable IP when rules exist) → model allow-list → Postgres spend fallback (`postgres_deny` for capped keys) → budget pools (`check_pools` legacy fail-open / `check_pools_closed` fail-closed for new paths) → Valkey limits.
- Rust parity: `limits.rs` keys/formulas mirror Python; `live.rs::fallback_spend` and `HttpPorts.spend_since` implement spend source polarity below; `costing_oracle.rs` validates math.

## Spend snapshot and Valkey fallback polarity

- **Broker snapshot** (`SPEND_SNAPSHOT_URL`, compose pins `http://platform-workspace:8000/internal/v1/spend-snapshot`): Rust calls `GET /internal/v1/spend-snapshot?scope_type=key&scope_id=…` with internal auth headers. `200 {"spent_usd":"0"}` is a valid zero; transport/non-2xx/non-string payload → 503 `DATABASE_ERROR` fail-closed (no silent zero). Platform endpoint response schema: `docs/migration/contracts/spend_snapshot.schema.json` (fail-open zero shape retained; pre-existing accepted residual: platform spend-snapshot endpoint returns zero on internal DB failure, though key resolution normally fails first during an outage).
- **Valkey fallback** (no URL configured): reads lifetime period spend key via a single `MGET` (`Cache::read_many_raw`):
  - missing key → spend 0 (fresh key is not an outage; prevents DEF-QA-01 false 503);
  - present corrupt value → 503 (never zero, never second read);
  - read outage/error → 503 fail-closed.
  Fallback intentionally over-estimates windowed spend (lifetime counter) so it can only over-deny.
- **Misconfigured URL**: warn at startup, spend gate 503 `DATABASE_ERROR` at first use until fixed/unset.
- Python `spend-snapshot` endpoint and schema remain 200 fail-open zeros shape; Rust treats error paths as 503 explicitly (documented residual).

## Durable holds and budget pools

### Holds (`services/budgets/holds.py`, `models/budgets.py`)

- `BudgetHold`: scope `user|org|key|agent`, scope_id, optional api_key_id/run_id, `amount_micros > 0`, `request_id`, status `held|settled|refunded|expired`, `expires_at` default TTL 300s.
- `create_hold`: idempotent on `request_id` (pre-check + partial unique savepoint race adoption); `acquire(db, ctx, provider, model, scope_type, scope_id, estimated_tokens, estimated_cost, request_id, client_ip, org_cap, ttl, run_id)` runs `enforce_chat_policy` then creates hold.
- `settle_hold`: held→settled atomic guard (`status == "held"`), reconciles Valkey via `reconcile_chat_usage` (actuals) when ctx present, stages `hold.settled` outbox event in same transaction when request_id set (single commit).
- `refund_hold`: held→refunded, releases reservation 0/0 via reconcile when ctx present, stages `hold.refunded` outbox same transaction; reason audited.
- `reconcile_expired`: scheduled job flips stale held rows to expired with **no Valkey touch** (Valkey reservation TTL self-heals); terminal rows retained/reconciled per sweep policy.
- Segment `reason`/events write `budget_events` (e.g. threshold_exceeded) for pool breaches; pool check writes event best-effort.

### Pools (`services/budgets/pools.py`)

- `BudgetPool`: scope_type/scope_id, limit_usd, window `rolling` (all-time) or `calendar_month` (since first UTC day of month), caps only (never reserves itself).
- Spend math: ledger actuals in-window + **OPEN holds only** (`held`); settled/refunded/expired holds excluded to prevent double-billing (their actuals already in ledgers). `usd_to_micros` ceiling matches gateway reservation ceiling.
- `check_pools` legacy fail-open (logs, returns None on DB error); `check_pools_closed` fail-closed 503 for new session-billed paths (agent session runs, embedding probe). Breach returns `pool_limit_exceeded:{scope_type}` with pool id; writes one `threshold_exceeded` event per breach.
- API: `/api/v1/budgets/pools` CRUD/events; org pools under `/api/v1/orgs/{org_id}/budgets`; cap changes audited; cap cannot drop below allocated total.

### ORG allocations

- Org max spend pool; org-issued key budgets allocated within unallocated pool (sum live key budgets = allocated); key revoke/removal returns remainder to unallocated; per-leg hard stop for org-keyed legs only (mixed conversations continue personal legs); no org-level rate limits (budgets govern, per-key limits continue).

## Idempotency and exactly-once accounting

- Edge `Idempotency-Key`: fingerprint-bound per key scope; duplicate completed replay has zero provider I/O and zero accounting touch; in-flight duplicate waits 30s then 409; mismatch 422. Media >256 KiB outcomes not replayable (same-key retry can re-bill; accepted risk).
- `client_key` (internal/public generation) unique per user is a second adoption mechanism: same-key retries adopt existing message/generation; concurrent same-conversation starts conflict 409; adoption does not duplicate ledger writes.
- Generation finalize writes ledger row once per terminal path; finalize uses guarded status transitions; startup sweep marks dead RUNNING rows FAILED.
- Outbox: `append_event` stages same-transaction, never commits; caller commits once. `models/outbox.py`: `MONEY_TYPES = ("usage.recorded", "hold.settled", "hold.refunded")`; partial unique `uq_outbox_events_request_type` on `(request_id, type)` WHERE request_id NOT NULL AND type IN money types → duplicate append adopts existing row (exactly-once money authority). `ledger.persisted` is informational (not unique-constrained); non-money events may repeat and consumers dedupe `(request_id, event_id)`.

## Failure semantics

| Failure | Accounting behavior |
|---|---|
| Ledger append seam failure | Gateway request fails closed 503; reservation refunded; no unlogged success |
| Spend snapshot/fallback failure | Spend gate fails closed 503 before provider I/O |
| Budget reserve seam failure | Fail closed 503 (no phantom spend); outstanding reservations refund via TTL heal |
| Holds/pools DB failure | Legacy pool check fail-open; new session-billed paths use fail-closed check; ledger truth remains fail-closed |
| Valkey outage during stream | Reservation/idempotency fail open (accepted risk); post-call ledger still required; duplicate risk documented |
| Post-call actuals over cap | Call not denied; overbudget flag trips (TTL to UTC day end); later calls denied 403 |
| Provider stream interrupted | Partial usage estimated/persisted; no retry after bytes; interrupted frame emitted |
| Restart mid-generation | Sweep marks stale RUNNING rows FAILED; holds expire via reconciler/Valkey TTL |

## Tests

Backend: `tests/test_pricing_parity.py`, `test_failover_polarity.py`, `test_reliability_p2b.py`, `test_outbox.py`, `test_budgets*`, `test_limits*`, `test_key_policy*`, `test_streaming_usage.py`, `test_analytics_parity.py`; Rust: `costing_oracle.rs`, `differential.rs`, `hold_lifecycle.rs`, `valkey_faults.rs`, `tests/vectors/{costing,micros}.json`; manual QA remediation evidence in `docs/archive/quality/manual-qa/` (DEF-QA-01).

## Known limitations / accepted risks

- Reservation/idempotency fail open on Valkey outage (accepted; ledger fail-closed for money authority).
- Pre-flight reservations: concurrent bursts within reservation headroom can settle above cap before later requests denied (documented).
- Platform spend-snapshot endpoint retains fail-open zero shape on internal DB failure (accepted residual; gateway key resolution normally fails first).
- Oversized media idempotent replay unsupported (>256 KiB).
- Multi-replica: spend/holds use Valkey atomic counters; single-active job locks are not leader election.
- No billing/invoicing/subscription layer; `usage_daily_aggregates` is the rollup foundation.
- Gateway in-process key-context cache can lag policy edits ≤30s.
