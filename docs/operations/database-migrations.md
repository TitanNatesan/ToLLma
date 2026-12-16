# Database Migrations

## Current state

- PostgreSQL 17, single database, one linear Alembic chain of **23 revisions** in `backend/alembic/versions/`, current head **`p4a_async_runtime`** (101 tables).
- ORM metadata aggregate import: `alembic/env.py` imports only `tollms.models` (which imports all entity modules). Every DB object created by a migration — including partial indexes — must be declared in model metadata so `alembic check` reports no operations.
- Migrations are additive; applied migrations must never be edited (docstrings only). Each revision keeps a `downgrade()`; destructive changes require explicit review and forward-fix preference.

## Recent migrations and upgrade notes

| Revision | Parent | Summary / operational notes |
|---|---|---|
| `acct_p3_canonical_ledger` | `sec05_kek_status_index` | Creates canonical `usage_ledger`, backfills from legacy `api_request_logs`/`request_logs` in keyset batches (newest-first; deterministic duplicate handling; synthetic legacy-proof request_ids), extends `budget_holds` lifecycle columns; legacy tables remain compatibility projections. **Final migration review verdict: APPROVE_WITH_NOTES.** Remaining operational notes: (1) the migration runs in one transaction and `budget_holds` holds ACCESS EXCLUSIVE during its DDL/attribution UPDATE/index creation until commit (usage_ledger indexes build before that DDL to limit overlap, but all locks still commit at end) — plan a maintenance window on large tables; (2) the `request_logs` backfill keyset scan on `(created_at, id)` has no supporting index (scalability note for large tables); (3) narrow downgrade-guard edge where a canonical row with `projection='none'` shares a `request_id` with a projected legacy row can be treated as projected; (4) `request_logs.message_id` lookup used by the downgrade guard has no supporting index (scalability note). Historical attribution is documented lossy (legacy api logs get source=public/USD; request_logs source=internal_chat/endpoint=chat; provider/model UUIDs mapped only when unambiguous). Downgrade is destructive/lossy and guarded: refuses when unprojected/unarchived canonical ledger rows exist or new hold lifecycle columns contain data legacy columns cannot recover. Take a backup before downgrade. |
| `p4a_async_runtime` | `acct_p3_canonical_ledger` | Explicitly additive only (current head): `agent_runs.input_cipher`, `attempts`, `heartbeat_at`, `last_error` + `ix_agent_runs_status_heartbeat`; `tools.endpoint`; `eval_runs.model_id` FK `fk_eval_runs_model_id_models` + index + `finished_at`; `kb_ingest_jobs.next_attempt_at`. Downgrade drops the added columns/indexes/FK (lossy for persisted async worker state). |

Upgrade path: run `migrate` (`alembic upgrade heads`); fresh volumes self-heal. Resolve/backfill not required by migration code beyond the migration's own batched legacy backfill; no manual SQL step is required, but verify row counts/ledger parity and readiness after upgrade.

## Startup behavior

The one-shot `migrate` compose service runs `alembic upgrade heads` with the same backend image/env after Postgres is healthy and gates application services via `service_completed_successfully`. The Python app services themselves do **not** run migrations on boot. Fresh volumes self-heal via migrate service. Readiness (`GET /health/ready`) compares live `alembic_version` to heads parsed from migration files; a mismatch returns 503 until migrated and app services are restarted (head set cached per process).

## Common operations

```bash
export COMPOSE="docker compose -p tollms -f docker-compose.yml"

# Backup first (see backup-and-recovery.md)

# Apply migrations (one-shot service)
$COMPOSE run --rm migrate

# Check heads / no drift
$COMPOSE run --rm migrate alembic heads
$COMPOSE run --rm migrate alembic check

# Inside running platform container
$COMPOSE exec platform-workspace alembic current
$COMPOSE exec platform-workspace alembic history --verbose | head -60
```

After migrating: restart affected Python services (`$COMPOSE up -d --force-recreate platform-workspace provider-runtime`), verify `/health/ready` 200 on platform/provider-runtime, and check `gateway` readiness. Migrations only target Postgres; no `gateway-python-legacy` service exists.

## Authoring a migration

1. Edit model metadata first (table/column/index/FK/delete rules), then generate a revision (or hand-write) with a meaningful slug.
2. Keep the chain linear and single-head; update ORM metadata for partial indexes (`postgresql_where=text(...)`), unique constraints, and named indexes; ensure downgrade is explicit and tested where practical.
3. Run upgrade/downgrade checks on an isolated test database (never reset the dev DB); run `alembic check` green and full backend tests.
4. Do not edit an applied migration; fix forward with a new revision. Avoid destructive DDL without backup and documented approval.
5. Keep schema fixtures/contract seeds aligned (e.g. `provider_catalog` seed, legal document seeding script for local tests).

## Schema history landmarks

`229b12f96076_initial_schema_consolidated` → conversation tree `38aa765cebc8` → summary role `c41d7e2a9b03` → capability flags `c986cb801cce` → routing/budgets `routing_rel13_key_routing_budgets` → prompts/embeddings `prompts_embd15_phase3` → KB `kb_phase4_tables` → agents/tools/secrets `agents_p5_models` → memory `memory_p6_models`/`memory_p6b_widen_checks` → embedding owner scope `embd_owner_scope` → eval attempts `262c5b5bc23a` → scoped idempotency `325e07fea96b` → outbox `1cc5e1d21232_s1_06_outbox_events` → credential KEK `sec04_credential_kek` → hold FK/request id `db03`/`db05` → missing FK indexes `db02_db11_missing_fk_indexes` → index debt close `db12_index_debt_close` → KEK status `sec05_kek_status_index` → canonical accounting `acct_p3_canonical_ledger` → async runtime `p4a_async_runtime` (head).

Schema design details and index/partitioning status: [`../design/database/README.md`](../design/database/README.md) and [`../design/database/indexing-and-partitioning.md`](../design/database/indexing-and-partitioning.md).

## Rollback and recovery

- Prefer rolling forward with a corrective additive migration; rollback at deploy level is code rollback unless schema is incompatible.
- For incompatible schema changes, restore from the pre-deploy backup (see [backup-and-recovery.md](backup-and-recovery.md)) rather than relying on downgrade in production.
- `acct_p3_canonical_ledger` downgrade drops `usage_ledger`/new hold lifecycle columns and refuses under unprojected canonical data guard; backup first, never hand-edit `alembic_version`. Never run destructive cleanup against the dev `tollms` database; use isolated scratch DBs/containers.

## Migration safety notes

- Historical advisory `docs/archive/quality/database/MIGRATION_SAFETY.md` is archived; core rules remain: additive-first, single-head, `alembic check` green, row/ledger count validation before/after, explicit downgrade, no destructive DDL unapproved.
- Known index history: missing FK indexes closed via `db02_db11_missing_fk_indexes`/`db12_index_debt_close`; canonical `usage_ledger` indexes created in `acct_p3_canonical_ledger` before `budget_holds` DDL to limit lock overlap.
- The schema-per-service split plan (ADR-03) is deferred/plan-only; do not create multiple schemas or cross-schema FKs without an approved plan.
