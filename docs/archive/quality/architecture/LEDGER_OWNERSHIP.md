# Ledger Ownership Record (A-07)

Source: read-only verification 2026-11-30. Rule: **never merge distinct ledgers to fix routing.**

## Owners

| Log | Owner engine | Writer path | Notes |
|---|---|---|---|
| `api_request_logs` | `services.gateway.api_logs.log_request` | Public gateway via `platform_client.append_api_log` (aliased `log_request`); internal `POST /internal/v1/ledger-append target=api_request_logs` | Commits inside engine; outbox separate commit |
| `request_logs` | `services.request_logs.record` (caller-owns-commit) | Internal gateway via `workspace_client.append_request_log`; `POST /internal/v1/ledger-append target=request_logs` | Single money authority: only `request_logs` emits `usage.recorded`; api_request_logs emits metadata-only `ledger.persisted` |
| `messages` triplet | `services.generation._store_final` (mirrored, not edited) | Internal gateway generation completion | — |
| `prompt_logs` | `services.prompt_logging.queue.enqueue_post` | Both gateways via `enqueue_promptlog` (separate session, fail-open) | No `ledger-append` target yet (CUTOVER) |
| `scores` | eval engine (`Score.experiment_id` = run id) | Eval worker | — |
| `traces`/`spans` | Canonical tables; assembly via `services.tracing.inspector`; reads raw-SQL | Traces API | — |

## Routing

Both gateways go through seam clients, never direct PG to owner tables. Stable payloads: Decimal-as-string on the wire; unknown wire fields ignored; envelope/row `request_id` agreement fail-closed; idempotency adopts without new tables.

## Recorded gaps (tracked, not merged)

1. Split commit boundary: `api_request_logs` commits inside its engine while others commit in the append handler, outbox in a separate commit.
2. `prompt-log` has no `ledger-append` target yet (CUTOVER).
3. Concurrent-duplicate double-append tracked as S1-06 risk.
