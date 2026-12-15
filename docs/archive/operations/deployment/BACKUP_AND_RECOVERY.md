# Backup and Recovery

> **Status: CURRENT STATE + REQUIRED FOR PROD.**
> The backup policy exists as a short design note, not automation:
> `docs/security/devsecops/BACKUP_RESTORE.md:1-32`. No backup job is shipped in the repo,
> and the restore drill log is empty ("pending first drill", `BACKUP_RESTORE.md:28-32`).
> The RTO/RPO below are **proposed, not ratified**. Treat this document as the runbook to
> execute manually; the drill has **not** been performed.

## 1. What must be backed up

| Asset | Location | Criticality | Rebuildable? | Evidence |
|---|---|---|---|---|
| **PostgreSQL** | named volume `postgres_data` (project-prefixed, e.g. `tollms_postgres_data`) | **P0 — source of truth** | No | `docker-compose.yml:12,401`; `docs/security/devsecops/BACKUP_RESTORE.md:3-9` |
| **Uploaded/attachment storage** | host path that `STORAGE_DIR` resolves to (default `storage/uploads`) | **P0 for attachments** | No | `.env.example:144-148`; `backend/src/tollms/core/config.py:169-175` |
| **KB object store** | `TOLLMS_KB_STORE` | **P0 if used** | No | `backend/src/tollms/api/kb/purge.py:47-50`; `backend/src/tollms/api/kb/documents.py:123-129` |
| **Qdrant vectors** | named volume `qdrant_data` | P1 | Yes, but expensive (re-embed everything) | `docker-compose.yml:233,403`; `docs/architecture/FINAL_CODEBASE_ARCHITECTURE_AUDIT.md:123` |
| **Valkey** | named volume `valkey_data`, AOF enabled | P2 | Yes (sessions/cache) | `docker-compose.yml:372-373`; `BACKUP_RESTORE.md:11-15` |
| **Model caches** | `embd_model_cache`, `ocr-model-cache`, `laya_model_cache` | P3 | Yes (re-download) | `docker-compose.yml:404-406`; `docs/development/MICROSERVICE_DEVELOPMENT.md:163-170` |
| Frontend caches | `frontend_node_modules`, `frontend_next` | Disposable | Yes | `docker-compose.yml:407-408` |
| `.env` | host file | Secret | Re-create from `.env.example` + secret store | `.env.example:1-4` |

Notes:

- In compose the backend bind-mounts `./backend:/app` (`docker-compose.yml:41,103,175,213`),
  so the default relative `STORAGE_DIR=storage/uploads` resolves inside the container to
  `/app/storage/uploads` = host `backend/storage/uploads`. When running from the repo root
  without compose it is `storage/uploads`. Back up whichever path `STORAGE_DIR` actually
  resolves to.
- **KB object risk:** with `TOLLMS_KB_STORE` unset, KB objects are written under
  `tempfile.gettempdir()/tollms-kb` (`purge.py:48`) — `/tmp/tollms-kb` in the container, which
  is **not** on a volume and is lost when the container is recreated. Set
  `TOLLMS_KB_STORE` to a persistent, backed-up path.
- Qdrant is rebuildable from PostgreSQL's chunk map + the stored documents, but that is a
  full re-embedding job, not a quick restore (`docs/architecture/TOLLMA_TARGET_ARCHITECTURE.md:153`).

## 2. Backup commands

All commands use the fixed compose project name `tollms` (see
`docs/development/MICROSERVICE_DEVELOPMENT.md:14-19`). Create `backups/` outside the repo or
in a git-ignored location.

### 2.1 PostgreSQL (required)

```bash
mkdir -p backups
# Inside the container POSTGRES_USER/POSTGRES_DB come from the compose env (docker-compose.yml:8-10)
docker compose -p tollms exec -T postgres \
  sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' \
  > "backups/pg-$(date +%Y%m%d-%H%M%S).dump"
```

- Nightly `pg_dump -Fc` is the documented baseline; add WAL archiving
  (`pgbackrest`/`wal-g`) only when the RPO demands it (`BACKUP_RESTORE.md:5`).
- Encrypt dumps at rest and keep 7 daily / 4 weekly (`BACKUP_RESTORE.md:9`).
- Take a fresh dump immediately before any migration or restore (`BACKUP_RESTORE.md:6`;
  `docs/OPERATIONS.md:63-66`).

### 2.2 Storage and KB objects

```bash
tar czf "backups/storage-$(date +%Y%m%d).tgz" -C <parent-of-STORAGE_DIR> <basename-of-STORAGE_DIR>
# e.g. tar czf backups/storage-$(date +%Y%m%d).tgz -C backend storage
tar czf "backups/kb-$(date +%Y%m%d).tgz" -C <parent-of-TOLLMS_KB_STORE> <basename>
```

Stop writes (or the platform-workspace service) for a consistent archive if uploads are active.

### 2.3 Valkey (P2, reconstructible)

```bash
docker compose -p tollms exec valkey valkey-cli BGREWRITEAOF
# simplest consistent volume snapshot: brief stop is acceptable for a cache
docker compose -p tollms stop valkey
docker run --rm \
  -v tollms_valkey_data:/data:ro \
  -v "$PWD/backups":/backup \
  alpine tar czf /backup/valkey-$(date +%Y%m%d).tgz -C /data .
docker compose -p tollms start valkey
```

Confirm the actual volume name with `docker volume ls | grep tollms` if the project name differs.

### 2.4 Qdrant (P1, optional)

No Qdrant snapshot command is documented in this repo, and the service has no host port
(`docker-compose.yml:230-233`). **UNKNOWN:** whether the pinned Qdrant version's snapshot API
is exposed here. Safe documented-by-evidence route: stop `qdrant`, tar `qdrant_data`, start again.

```bash
docker compose -p tollms stop qdrant
docker run --rm -v tollms_qdrant_data:/data:ro -v "$PWD/backups":/backup \
  alpine tar czf /backup/qdrant-$(date +%Y%m%d).tgz -C /data .
docker compose -p tollms start qdrant
```

### 2.5 Model caches (P3, air-gap only)

Back up `embd_model_cache` / `ocr-model-cache` / `laya_model_cache` only to avoid re-downloading
in an air-gapped environment (`docs/development/MICROSERVICE_DEVELOPMENT.md:163-170`).
Otherwise skip: they rebuild on first boot (`docker-compose.yml:252-257,331-333,356-358`).

## 3. RPO / RTO

| Target | Value | Status |
|---|---|---|
| RTO | **≤ 4 h** | **Proposed**, not ratified (`docs/security/devsecops/BACKUP_RESTORE.md:23-26`) |
| RPO | **≤ 24 h** | **Proposed**, not ratified (`BACKUP_RESTORE.md:23-26`) |

What the current tooling actually delivers: with nightly dumps only, RPO can be up to 24 h;
there is no WAL archiving shipped, so a smaller RPO requires adding `pgbackrest`/`wal-g`
(`BACKUP_RESTORE.md:5`). RTO is **unproven** until a drill measures it. Hosting reality is
**UNKNOWN** and was to be ratified "in Wave 3" (`BACKUP_RESTORE.md:25-26`).

## 4. Restore procedure

Golden rules: never restore over the live database first; always take a safety snapshot
before restoring (`BACKUP_RESTORE.md:6`).

1. **Safety snapshot** of the current live DB (§2.1).
2. **Restore into staging** (a scratch database, never the live one):
   ```bash
   docker compose -p tollms exec -T postgres sh -c \
     'createdb -U "$POSTGRES_USER" tollms_restore_check'
   docker compose -p tollms exec -T postgres sh -c \
     'pg_restore --clean --if-exists -U "$POSTGRES_USER" -d tollms_restore_check' \
     < backups/pg-<timestamp>.dump
   ```
   (`BACKUP_RESTORE.md:7-8`; `docs/OPERATIONS.md:75-77`)
3. **Verify** against the restored copy:
   - `alembic heads` is a single head and the restored `alembic_version` matches
     (`BACKUP_RESTORE.md:8`; readiness logic `backend/src/tollms/api/health/router.py:97-105`).
   - Row counts on key tables (`users`, `provider_catalog`, `api_request_logs`,
     `messages`, `request_logs`, `kb_documents`).
   - Boot one app against it and hit `/health/ready` if feasible.
4. **Promote** only after verification: stop writers, restore into the live DB (or swap
   databases), restart the stack, confirm `/health/ready` 200 on each service
   (`docs/OPERATIONS.md:73-74`).
5. **Storage/KB**: re-sync the archives to the same paths, then verify ownership through
   the owned endpoints only (`BACKUP_RESTORE.md:17-21`).
6. **Valkey**: stop, replace `valkey_data` contents from the archive, start (AOF replay).
   Accept forced re-login; this is benign (`BACKUP_RESTORE.md:11-15`).
7. **Qdrant**: stop, restore `qdrant_data`, start; verify a KB search works. If the volume
   is lost, rebuild by re-ingesting/re-embedding from PostgreSQL + storage.

## 5. Restore drill

Status: **NOT YET PERFORMED.** The log in
`docs/security/devsecops/BACKUP_RESTORE.md:28-32` still shows "(pending first drill)".
Quarterly cadence is the documented intent (`BACKUP_RESTORE.md:28`).

Drill procedure (when executed):

1. Pick a scratch host/DB; never touch live volumes.
2. Produce a fresh backup with the commands in §2.
3. Restore per §4 into scratch resources and measure wall-clock time.
4. Verify: single Alembic head, row counts, one attachment, one KB search.
5. Record achieved RPO (age of the backup used) and RTO (time to a serving stack).
6. Destroy scratch resources.

Record future drills here (append only):

| Date | Operator | Scope (PG/Valkey/storage/Qdrant) | RPO achieved | RTO achieved | Result | Follow-ups |
|---|---|---|---|---|---|---|
| — pending first drill — | | | | | | |

## 6. Open items

- Backup automation is not shipped; off-host copy and encryption are policy, not code
  (`BACKUP_RESTORE.md:5,9`).
- **UNKNOWN:** actual dump retention, storage backend, and whether any operator currently runs
  backups at all.
- **REQUIRED-FOR-PROD:** automated scheduled dumps, off-host encrypted storage, alerting on
  backup failure, and at least one recorded successful drill.
