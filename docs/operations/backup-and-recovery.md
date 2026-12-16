# Backup and Recovery

Status: manual procedure (design note + tested scratch restore flow); **no automated backup job/schedule is shipped** and no production restore drill has been performed. RTO/RPO proposals below are unratified. Never restore over the live `tollms` database — use isolated scratch databases/volumes first.

## What must be backed up

| Asset | Location | Criticality | Rebuildable? |
|---|---|---|---|
| PostgreSQL (all 101 tables: users, keys, canonical `usage_ledger`/`budget_holds`, legacy projections, conversations, KB metadata, agents, outbox_events, etc.) | `postgres_data` volume / host `:5432` | Critical (source of truth) | No |
| Qdrant vectors | `qdrant_data` volume; snapshots via REST | Important (vectors derived from PG metadata + embeddings, but expensive to re-ingest) | Mostly (re-ingest from KB originals) |
| Uploaded/KB blobs | local filesystem under configured `STORAGE_DIR` / backend volume layout (`attachments`, `kb` blobs) | Important (original content) | No (originals) |
| Valkey | `valkey_data` volume + AOF | Low (sessions/cache/counters) | Yes/self-healing; loss = forced re-login |
| Model caches | `embd_model_cache`, `ocr-model-cache`, `laya_model_cache` | Low | Yes (re-download) |
| Config/secrets | gitignored `.env` + external secret manager (production requirement) | Critical for restore of service identity/credentials | Operator-managed |

## PostgreSQL backup and restore

Backup (custom format):

```bash
# Host/container example (adjust container name/credentials; never commit dumps)
docker exec tollms-postgres pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" \
  --format=custom --file=/tmp/tollms_backup_<TS>.dump
docker cp tollms-postgres:/tmp/tollms_backup_<TS>.dump ./backups/
```

Proposed production policy: nightly `pg_dump -Fc`; WAL archiving (`pgbackrest`/`wal-g`) when lower RPO needed; dumps encrypted at rest; retention 7 daily / 4 weekly; pre-deploy and pre-migration snapshot.

Restore (verified scratch flow):

```bash
docker exec tollms-postgres dropdb -U postgres --if-exists tollms_verify_restore
docker exec tollms-postgres createdb -U postgres tollms_verify_restore
docker exec tollms-postgres pg_restore -U postgres -d tollms_verify_restore \
  --no-owner --no-acl /tmp/tollms_backup_<TS>.dump

# Verify table count + alembic head match; compare per-table row counts; app-level read
docker exec tollms-postgres psql -U postgres -d tollms_verify_restore \
  -tAc "select count(*) from pg_tables where schemaname='public'; select version_num from alembic_version;"
# row-count comparison loop (see archived verification guide for exact commands)
# Cleanup scratch DB/dump after verification
```

Historical verification evidence (archived `DEPLOYMENT_AND_RECOVERY_GUIDE.md`): 100/100 tables restored, zero row-count mismatches, head matched, app-level read OK. Current schema is **101 tables / head `p4a_async_runtime`**; re-run verification on any restore, including canonical `usage_ledger`/`budget_holds` row counts and legacy projection consistency.

## Qdrant backup and restore

Qdrant has no host port; use REST from inside a container (e.g. `docker compose exec platform-workspace python` with `http://qdrant:6333`), or run curl equivalents from inside the backend network. Procedure verified on a scratch collection:

1. Create snapshot: `POST /collections/{collection}/snapshots`.
2. Download snapshot bytes (`GET /collections/{collection}/snapshots/{name}`) and store off-host.
3. Restore: recreate collection with matching vector size/distance (from `embedding_models` registry), upload snapshot via `POST /collections/{collection}/snapshots/upload?priority=snapshot` (multipart `snapshot`).
4. Verify point count/payloads via `/points/count` and `/points/scroll`; cleanup test artifacts.
- Qdrant volume `qdrant_data` persists across restarts; document collection/dimension/pin metadata is in PostgreSQL (`embedding_models`, `kb_chunk_embeddings`, `kb_documents`).

## Valkey

- AOF enabled (`valkey-server --appendonly yes`) + `valkey_data` volume. Loss impact: forced re-login and reset ephemeral caches/limits; no durable data loss (sessions/caches/counters reconstruct from traffic). Restore = restart with AOF; accept session invalidation.
- Do not rely on Valkey for record-keeping; it holds operational/session/coordination state only (no money authority, no outbox stream). Durable `outbox_events` rows live in PostgreSQL backups.

## Storage blobs

- Local filesystem uploads/KB originals must be backed up alongside PostgreSQL dumps (same snapshot point when possible). Restore and verify ownership/access through owned endpoints; path traversal guards reject invalid paths. S3 object storage is not implemented in backend (local storage only; production requirement).

## Restore drill and RTO/RPO

- Proposed (unratified): RTO ≤4h / RPO ≤24h for single-node self-hosting.
- Restore drill log in `docs/security/devsecops/BACKUP_RESTORE.md` is empty ("pending first drill"). Perform and record a drill before any production use.
- Legal hold note: any active legal hold blocks account purge jobs (global fail-closed gate); backups must honor retention/deletion policy requirements.
- Migration note: `acct_p3_canonical_ledger` downgrade is destructive/lossy and guarded (including narrow guard edge where a `projection='none'` canonical row shares a request_id with a projected legacy row); restore from backup rather than downgrade where canonical `usage_ledger` data exists, and take a pre-migration snapshot for large upgrades. Final review verdict APPROVE_WITH_NOTES: plan a maintenance window for budget_holds ACCESS EXCLUSIVE/DDL/update/indexes in the single transaction and note request_logs backfill/request_logs.message_id guard lookups lack supporting indexes.

## Related

[`../security/devsecops/BACKUP_RESTORE.md`](../security/devsecops/BACKUP_RESTORE.md) (security policy summary), [`deployment-readiness.md`](deployment-readiness.md), [`database-migrations.md`](database-migrations.md).
