# Usage, Accounting, and Budget — Low-Level Design

This document covers token/cost accounting, canonical PostgreSQL financial authority (`usage_ledger` + durable `budget_holds`), budget pools/caps, operational rate limits, outbox events, and analytics rollups. The historical Valkey spend-counter/budget-hold dual-authority model is superseded.

## Token, cost, and pricing model

- **Units**: prices are per-1M tokens; bills are Decimal; wire prices/costs are decimal strings; internal money math uses integer micro-USD (`1_000_000` micros per USD) with ceiling conversion for reservations so estimates never under-reserve. Canonical authority stores Decimal per-`usage_ledger` columns.
- **Cost calculation** (`services/gateway/costing.py`, Rust `costing.rs` parity):
  - Provider prompt totals are inclusive of cache tokens: `billed_prompt = max(0, prompt - cache_read - cache_write)` charged at input rate; cache read/write charged at their explicit rates; `billed_completion = max(0, completion - reasoning)` charged at output rate; reasoning charged at explicit reasoning rate else output rate.
  - `is_priced(prices)` true when any rate nonzero; when false, **cost is NULL** (never `$0` / never fabricated); UI shows "unpriced".
  - `pricing_pin(repo)`: `models.dev:<repo updated_at iso>`, `registered-model` when only registered prices applied, null when unknown. History never re-prices; pin travels with `usage_ledger` rows.
  - Missing provider token counters fall back to char-based estimator (`services/tokens.py`, len//4 heuristics) and set `usage_estimated=true`; identical inputs produce identical outputs (golden parity tests).
  - Provider usage now includes top-level cache/reasoning token fields from runtime invoke responses; typed media usage is carried on media responses and mapped into ledger metadata.

## Canonical accounting authority (`services/accounting/`, PostgreSQL)

`services/accounting/service.py` owns the single financial authority; `migrations` `acct_p3_canonical_ledger` created `usage_ledger` and extended `budget_holds`. Internal endpoints `/internal/v1/accounting/{reserve,finalize,refund,snapshot}` are gateway-only thin transport wrappers. Both public edges converge here: Rust gateway uses the HTTP seams for public LLM chat, while the platform public media API edge (`api/public_gateway`, Python) and Python chat/agents call the same engine through `services.accounting` (in-process). Accounting money authority is shared; admission/policy orchestration is separate per public edge (dual-edge drift limitation, see [`../../architecture/TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md`](../../architecture/TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md) §14.1).

### Tables

- **`usage_ledger`** (unique `request_id`): canonical durable usage/cost row — source, status, attribution (user/org/api_key/provider/model/conversation/message/agent_run), endpoint, token fields (prompt/completion/cache_read/cache_write/reasoning/total), cost fields (input/output/total/cache_read/cache_write/reasoning; NULL when unknown/unpriced), currency, `usage_estimated`, `pricing_version`, latency/timestamps, error_code, hold_id, provider/model labels, streaming/regeneration flags, request metadata. Indexed for org/created, key/created, user/created, provider/model/created, status, hold, created.
- **`budget_holds`** (durable): scope `user|org|key|agent` (+ legacy scope columns), optional api_key_id/run_id, request_id/fingerprint, amount_micros, status `held|settled|refunded|expired`, expires_at (default TTL 300 s), lifecycle columns from the canonical migration.
- **Legacy projections**: `api_request_logs` (public metadata log) and `request_logs` (internal chat log) remain as compatibility projection rows written inside canonical finalize transactions. `messages` usage/cost columns remain chat-message metadata. They are not financial authority; analytics/admin/org rollups/usage aggregates read `usage_ledger`.

### Operations

- **Reserve** (`POST /internal/v1/accounting/reserve`; Rust `enforce`, Python chat/media/agents):
  - Transactional and idempotent by `request_id` + deterministic fingerprint/status validation (conflicting reuse → 409/422 taxonomy).
  - Atomically checks caps/pools using `usage_ledger` actuals + open holds (holes included): key lifetime max budget/reset window, daily/monthly spend limits, and budget pools for org/model/user/key scopes. DB/accounting failure fails closed 503; money denial maps 403/429 taxonomy.
  - Inserts a durable `held` `budget_holds` row; returns hold id. No provider invocation may proceed without a bound hold.
- **Finalize** (`POST /internal/v1/accounting/finalize`; Rust terminal success/partial/failed paths, Python terminal finalize):
  - Transactional and idempotent: locks hold, validates request_id/fingerprint/terminal status, writes exactly one `usage_ledger` row (cost NULL when unpriced; partial/streamed observed usage estimated when needed), transitions hold terminal (`settled` or `refunded` depending outcome), stages same-transaction outbox events (`usage.recorded`/release events and `ledger.persisted`), writes legacy projection rows (`api_request_logs`/`request_logs`) in the same commit.
  - Success is never returned to a caller without a committed ledger response; finalize failure fails the request closed 503 and refunds/releases the hold.
  - Semantics cover `success`, `failed`, `cancel`/`cancelled`, and `partial` usage; zero-usage refund is a finalize-equivalent outcome with a zero-usage ledger row/projection as defined by the service.
- **Refund** (`POST /internal/v1/accounting/refund`): releases a held reservation with zero-usage finalize semantics; used for provider failures with no observed usage, pre-invoke denials after reserve, stream disconnects with no usage, etc.
- **Snapshot** (`POST /internal/v1/accounting/snapshot`): authoritative spend from `usage_ledger` actuals + open holds for scopes/dates; backs Rust `/v1/me` and spend display. Legacy `GET /internal/v1/spend-snapshot` is a compatibility shim.
- **Expire**: scheduled `budget-holds` job expires stale held rows; expired holds are excluded from spend (their eventual late outcomes follow finalize idempotency semantics).
- **Pools** (`services/budgets/pools.py`): `BudgetPool` scope_type/scope_id, limit_usd, window `rolling` or `calendar_month`; caps only; canonical reserve enforces breaches; events `budget_events` record threshold breaches. Pool CRUD under `/api/v1/budgets/pools` and org routes; cap changes audited; cap cannot drop below allocated total.
- **ORG allocations**: org max spend pool; org-issued key budgets allocated within unallocated pool (sum live key budgets = allocated); key revoke/removal returns remainder; per-leg hard stop for org-keyed legs only; no org-level rate limits (budgets govern, per-key operational limits continue).

Legacy `/internal/v1/budget-reserve`, `/budget-settle`, `/budget-refund`, `/pool-check`, and `/ledger-append` remain implemented compatibility shims over canonical accounting/engines with no production caller; `/internal/v1/spend-snapshot` no longer returns a fail-open zero on DB failure (it delegates to canonical snapshot fail-closed).

## Operational rate limits (Valkey — never money authority)

Valkey keyspace `tollma:apilim:*` holds operational fixed-window rate counters only:
- `rpm/rph/rpd/tpm/tpd` per key (window 60/3600/86400 s); optional model-scoped windows; `Retry-After` to window edge.
- Denials are 429/403 with `Retry-After` where applicable; unreadable rate windows fail open per availability policy. Money caps, pools, and spend are enforced by PostgreSQL accounting reserve, fail-closed. There is no Valkey spend fallback or overbudget money flag path in default operation (legacy helper names may remain in compatibility modules/tests only).
- Idempotency `tollma:idem:*` remains operational claim/replay state; it is not accounting authority.

## Idempotency and exactly-once accounting

- Edge `Idempotency-Key`: fingerprint-bound per key scope; duplicate completed replay has zero provider I/O and zero accounting touch; in-flight duplicate waits 30 s then 409; mismatch 422. Oversized media outcomes > partition limit not replayable (accepted risk; public media idempotency lives on platform).
- Canonical accounting reserve/finalize/refund are idempotent on `request_id` (+fingerprint/status guards), so retries/replays cannot double-write ledger/hold transitions.
- `client_key` (internal/public generation) unique per user is a second adoption mechanism: same-key retries adopt existing message/generation; concurrent same-conversation starts conflict 409; adoption does not duplicate ledger writes.
- Outbox: `append_event` stages same-transaction, never commits; caller commits once. `MONEY_TYPES = ("usage.recorded", "hold.settled", "hold.refunded")`; partial unique `uq_outbox_events_request_type` on `(request_id, type)` WHERE request_id NOT NULL AND type IN money types → duplicate append adopts existing row; `ledger.persisted` informational. Durable `outbox_events` audit/idempotency table with no consumer; daily `retention-purge` hard-purges rows older than `OUTBOX_RETENTION_DAYS` (180 days); `append_best_effort` rejects money events with `ValueError` (post-commit best-effort only for non-money events); Valkey stream relay/`tollma:events` removed.

## Failure semantics

| Failure | Accounting behavior |
|---|---|
| Accounting reserve failure / DB outage | Fail closed 503 before provider I/O; no phantom spend |
| Finalize failure | Request fails closed 503; hold refunded; no success without committed ledger |
| Rate-limit denial after reserve | Hold refunded explicitly before returning denial |
| Credential mint / guardrail pre block after reserve | Hold refunded explicitly; request fails closed/blocked |
| Provider failure with no usage | Canonical refund zero-usage path; failed projection recorded |
| Provider stream interrupted / disconnect | Canonical finalize with observed/estimated partial usage, or refund when zero usage; no retry after bytes |
| Valkey outage | Operational rate windows/idempotency fail open (accepted risk); sessions/high-risk limits fail closed; accounting/money authority remains PostgreSQL fail-closed |
| Post-call actuals over cap | Call completes (already invoked) and finalize records actual ledger/cost; subsequent reserve sees ledger actuals and denies over-cap |
| Restart mid-generation | Platform startup/shutdown sweep marks stale RUNNING rows FAILED; holds expire via scheduler/status rules |

## Analytics rollups and reads

- `usage_ledger` is the canonical fact table for admin/user analytics, org rollups, costs/tokens/models/providers/errors, and daily `usage_daily_aggregates` rebuild (hourly `usage-rollup` job; UTC boundaries; frontend label explicitly UTC per DEF-QA-11). Public-gateway analytics/key analytics source filtering uses the exact source set `("public", "public_media", "public_chat")`.
- Legacy projection tables remain readable for compatibility reads where not yet migrated; new aggregates derive from `usage_ledger`.

## Migration and operational notes

- `acct_p3_canonical_ledger`: additive/non-destructive create `usage_ledger`, keyset-batched backfill from legacy `api_request_logs`/`request_logs` (newest-first; duplicate legacy request_ids keep latest `(created_at, id)`; synthetic legacy ids longer than 64 chars and rejected as caller ledger ids), indexes built before `budget_holds` DDL to limit lock overlap; legacy tables remain. Historical attribution approximations are documented in the migration docstring (legacy public logs lack source/currency split; model/provider UUID mapping only when unambiguous).
- Operational caveats (final migration review verdict **APPROVE_WITH_NOTES**): the migration runs in one transaction; `budget_holds` holds ACCESS EXCLUSIVE during its DDL/attribution UPDATE/index creation (usage_ledger indexes build before that DDL to limit overlap, but locks commit at end) — plan a maintenance window when `budget_holds`/`usage_ledger` are large. The `request_logs` backfill keyset scan `(created_at, id)` has no supporting index (large-table scalability note), and `request_logs.message_id` lookup used by downgrade guard has no supporting index. Downgrade is destructive/lossy and guarded (refuses when unprojected/unarchived canonical ledger rows exist or new hold lifecycle columns contain data legacy columns cannot recover); narrow guard edge remains where a canonical row with `projection='none'` shares a `request_id` with a projected legacy row.
- `p4a_async_runtime` is current head (async worker columns, not accounting).

## Tests

Backend: `tests/test_pricing_parity.py`, `test_failover_polarity.py`, `test_reliability_p2b.py`, `test_outbox.py`, budget/hold/accounting suites, key policy/limits tests, streaming usage/finalize tests, analytics parity tests, canonical security tests; Rust: `costing_oracle.rs`, `differential.rs`, `hold_lifecycle.rs`, `valkey_faults.rs`, `tests/vectors/{costing,micros}.json`; historical manual QA remediation evidence in `docs/archive/quality/manual-qa/` (DEF-QA-01 background).

## Known limitations / accepted risks

- Operational rate windows and idempotency claims fail open on Valkey outage (accepted; accounting/money stays PostgreSQL fail-closed).
- Pre-flight reservations: concurrent bursts within reservation headroom can settle above cap before later requests denied (documented).
- Oversized media idempotent replay unsupported.
- Single-active-replica scheduler/worker policy; locks/row claims not leader election.
- No billing/invoicing/subscription layer; `usage_daily_aggregates` is the rollup foundation.
- Gateway local key-context cache keeps valid non-revoked entries for 30 s, but every cached hit checks Valkey revocation tombstone `tollma:keytomb:*` and platform context invalidation `tollma:apikey:*` and fails closed 503 if the store is unavailable; revocation/invalidation takes effect immediately.
- Legacy compatibility seams (`spend-snapshot`/budget/pool/ledger) remain uncalled by production; follow-up cleanup with contract fixtures.
