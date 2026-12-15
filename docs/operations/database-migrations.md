# Database Migrations

## Current state

- PostgreSQL 17, single database, one linear Alembic chain of 21 revisions in `backend/alembic/versions/`, head **`sec05_kek_status_index`**.
- ORM metadata aggregate import: `alembic/env.py` imports only `tollms.models` (which imports all entity modules). Every DB object created by a migration — including partial indexes — must be declared in model metadata so `alembic check` reports no operations.
- Migrations are additive; applied migrations must never be edited (docstrings only). Each revision keeps a `downgrade()`; destructive changes require explicit review and forward-fix preference.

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

After migrating: restart affected Python services (`$COMPOSE up -d --force-recreate platform-workspace provider-runtime gateway-python-legacy`), verify `/health/ready` 200 on each, and check `gateway` readiness.

## Authoring a migration

1. Edit model metadata first (table/column/index/FK/delete rules), then generate a revision (or hand-write) with a meaningful slug.
2. Keep the chain linear and single-head; update ORM metadata for partial indexes (`postgresql_where=text(...)`), unique constraints, and named indexes; ensure downgrade is explicit and tested where practical.
3. Run upgrade/downgrade checks on an isolated test database (never reset the dev DB); run `alembic check` green and full backend tests.
4. Do not edit an applied migration; fix forward with a new revision. Avoid destructive DDL without backup and documented approval.
5. Keep schema fixtures/contract seeds aligned (e.g. `provider_catalog` seed, legal document seeding script for local tests).

## Schema history landmarks

`229b12f96076_initial_schema_consolidated` → conversation tree `38aa765cebc8` → summary role `c41d7e2a9b03` → capability flags `c986cb801cce` → routing/budgets `routing_rel13_key_routing_budgets` → prompts/embeddings `prompts_embd15_phase3` → KB `kb_phase4_tables` → agents/tools/secrets `agents_p5_models` → memory `memory_p6_models`/`memory_p6b_widen_checks` → embedding owner scope `embd_owner_scope` → eval attempts `262c5b5bc23a` → scoped idempotency `325e07fea96b` → outbox/S1-06 revision → credential KEK `sec04_credential_kek` → hold FK/request id `db03`/`db05` → missing FK indexes `db02_db11_missing_fk_indexes` → index debt close `db12_index_debt_close` → head `sec05_kek_status_index`.

Schema design details and index/partitioning status: [`../design/database/README.md`](../design/database/README.md) and [`../design/database/indexing-and-partitioning.md`](../design/database/indexing-and-partitioning.md).

## Rollback and recovery

- Prefer rolling forward with a corrective additive migration; rollback at deploy level is code rollback unless schema is incompatible.
- For incompatible schema changes, restore from the pre-deploy backup (see [backup-and-recovery.md](backup-and-recovery.md)) rather than relying on downgrade in production.
- Never hand-edit `alembic_version`. Never run destructive cleanup against the dev `tollms` database; use isolated scratch DBs/containers.

## Migration safety notes

- Historical advisory `docs/archive/quality/database/MIGRATION_SAFETY.md` is archived; core rules remain: additive-first, single-head, `alembic check` green, row/ledger count validation before/after, explicit downgrade, no destructive DDL unapproved.
- Known index history: missing FK indexes closed via `db02_db11_missing_fk_indexes`/`db12_index_debt_close`; duplicate `key_routing_configs` index pair noted in archive (not harmful).
- The schema-per-service split plan (ADR-03) is deferred/plan-only; do not create multiple schemas or cross-schema FKs without an approved plan.
