# Indexing and Partitioning

## Index strategy

- **Foreign keys**: every FK is indexed (covered by `db02_db11_missing_fk_indexes` and `db12_index_debt_close`); composite indexes often lead with `(fk, created_at)` for range/purge queries.
- **Tenant/scope predicates**: indexes on `user_id`, `org_id`, `status`, `created_at`; partial indexes for live rows (`is_deleted = false`) and scoped uniqueness (provider names personal/org; API key name per scope; one primary/default personal key; sibling version uniqueness; outbox money events).
- **Hot query indexes**:
  - Messages: `ix_messages_created_status`, provider/model+created composites, per-conversation parent lookups (`ix_messages_parent`, `ix_messages_conv_parent`), partial `ix_messages_roots`, partial unique active assistant per conversation, `ix_messages_client_key`.
  - Request/API logs: completed/status/error-code indexes; prompt-log trace_id/session_key indexes; guardrail trigger request_id index; prompt-log retention sweep uses expiry/created indexes as defined in models.
  - Analytics/admin: message/request-log/attachment created composites supporting grouped dashboard queries and UTC daily rollup (`uq_usage_daily_scope` on day/user/provider/model).
  - Agent runs: agent_id/-status/-created index; approval lookups by run/status; evaluation attempts.
  - Knowledge: document/kb scope, chunk doc/ready lookups, embedding mapping per-model joins, ingestion job status/lock claim indexes.
- **Prompt-log metadata**: `trace_id`, `session_key`, `generation_id` FK index; body expiry scan uses `expires_at` semantics defined in `models/prompt_logging.py`.
- **Security/audit**: `security_audit` indexes on `(occurred_at desc, event_id desc)`, `(actor_user_id, occurred_at)`, `(target_type, target_id)`; `security_audit.actor_org_id` coverage evaluated in remediation (`db02`/`sec05_kek_status_index`).
- **API key context**: compiled `KeyContext` is cached in Valkey (30s TTL, +60s tombstone) rather than DB; cache invalidation on key/policy/provider changes.

Do not add speculative indexes: verify with `EXPLAIN` on populated data. When adding an index in Alembic, declare it in the ORM model metadata (including `postgresql_where` partial predicates) so `alembic check` remains clean.

## Partitioning and schema split

- **Current**: single PostgreSQL database, public schema, one linear Alembic chain (head `sec05_kek_status_index`). No table partitioning is implemented.
- **Archive/schema-per-service plan**: ADR-03 proposed three schemas (`gateway`, `platform`, `workspace`) with per-service Alembic chains and no cross-schema FKs. This remains **plan-only/deferred**; 59 FK columns across 50 tables reference `users` and 28 FK columns across 28 tables reference `organizations`, so the migration would replace identity FKs with logical UUID columns + service-side checks. Dual-write/backfill/cutover phases were designed but not executed; alternative approaches (separate DBs/RLS) were rejected for lack of measured need (see archived schema split plan).
- **Scale strategy**: indexes + UTC daily rollup (`usage_daily_aggregates`) + Valkey caches handle current single-node scale. Long-range analytics can read rollups instead of raw messages; partitioning would be considered only on measured retention/query pressure.

## Data growth and cleanup

- `outbox_events` published rows are retained until manual cleanup; `tollma:events` stream is approximate `MAXLEN ~ 100000`.
- Prompt-log bodies expire per row (`retention job` NULLs ciphers; metadata remains); legal hold defers account purge (global gate).
- Budget holds terminal rows purged/reconciled on schedule; stale holds expired without touching Valkey counters (TTL self-heals).
- Qdrant per-model collections are separate vector spaces; old collections are retired through KB embedding migration flow, not mixed.

## Verification and drift guard

- Single Alembic head verified by `alembic heads` / `alembic check`; readiness endpoint compares live `alembic_version` to parsed expected heads and returns 503 on mismatch.
- Metadata declares every migration-created DB object (including partial indexes) — see `.opencode/rules/fastapi-backend.md` invariants.
- Migration safety/rollback guidance and active operations: [`../../operations/database-migrations.md`](../../operations/database-migrations.md) and [`../../operations/backup-and-recovery.md`](../../operations/backup-and-recovery.md).
