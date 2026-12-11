# Operations Runbook

> **Status: CURRENT STATE.** This is a dev-grade Docker Compose deployment
> (`docker-compose.yml:1-408`). All published ports are loopback-only, and there is no
> production target, no TLS, and no centralized logging. Production cutover is
> **NOT AUTHORIZED** (`docs/quality/CUTOVER_CHECKLIST.md:1-3,31-33`;
> `docs/quality/FINAL_RELEASE_READINESS_REPORT.md:148-153`).
> Claims cite `file:line`; unverifiable items are **UNKNOWN**.

## 1. Service map and health endpoints

| Service | Role | Profile | Host port | In-network address | Health probe |
|---|---|---|---|---|---|
| `postgres` | System of record (PG 17) | default | `127.0.0.1:5432` | `postgres:5432` | `pg_isready` (`docker-compose.yml:14-19`) |
| `valkey` | Cache, sessions, rate windows, reservations, idempotency | default | `127.0.0.1:6379` | `valkey:6379` | `valkey-cli ping` (`:374-379`) |
| `qdrant` | Vector index | default | none | `qdrant:6333` | none; probe `GET /collections` (`:237-241`) |
| `embd` | Embedding runtime | default | none | `embd:8002` | `GET /ready` (`:279-286`) |
| `tei` | Text embeddings behind embd | default | none | `tei:80` | `GET /health` (`:310-315`) |
| `ocr` | Document extraction | default | none | `ocr:8003` | `GET /ready` (`:339-346`) |
| `laya` | Guardrail evaluator | default | `127.0.0.1:8001` | `laya:8001` | `GET /health` (`:359-364`) |
| `migrate` | One-shot `alembic upgrade heads` | default | none | — | exit code 0 (`:70-78`) |
| `gateway-python-legacy` | S1 edge (live) | default | `127.0.0.1:8101` | `gateway-python-legacy:8000` | `GET /health/ready` (`:107-112`) |
| `provider-runtime` | S2 provider I/O | default | `127.0.0.1:8102` | `provider-runtime:8000` | `GET /health/ready` (`:179-184`) |
| `platform-workspace` | S3+S4 platform/workspace, schedulers, background pipelines | default | `127.0.0.1:8000` | `platform-workspace:8000` | `GET /health/ready` (`:217-222`) |
| `gateway-rs` | Rust edge (**shadow only**) | `rust-gateway` | `127.0.0.1:8103` | `gateway-rs:8000` | no compose healthcheck; host-probe `/health/live`, `/health/ready`, `/health/cache` (`:147-151`; `rust/gateway/src/routes.rs:5-6`) |
| `backend` | Monolith (rollback only) | `monolith` | `127.0.0.1:8000` | `backend:8000` | `GET /health/ready` (`:42-50`) |
| `frontend` | Next.js UI | `monolith` | `127.0.0.1:3000` | `frontend:3000` | none (`:381-398`) |

Topology: `docs/architecture/TOLLMA_TARGET_ARCHITECTURE.md:19-53`;
`docs/architecture/FINAL_CODEBASE_ARCHITECTURE_AUDIT.md:23-66`.

## 2. Diagnosis commands

```bash
export COMPOSE="docker compose -p tollms -f docker-compose.yml"

# State, resources
$COMPOSE ps
$COMPOSE stats --no-stream

# Host-facing health (loopback)
curl -fsS http://127.0.0.1:8000/health/ready   # platform-workspace (or monolith)
curl -fsS http://127.0.0.1:8101/health/ready   # gateway-python-legacy
curl -fsS http://127.0.0.1:8102/health/ready   # provider-runtime
curl -fsS http://127.0.0.1:8103/health/live    # gateway-rs (shadow)
curl -fsS http://127.0.0.1:8001/health         # laya

# Internal-only services (from inside their own container)
$COMPOSE exec postgres sh -c 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
$COMPOSE exec valkey valkey-cli ping
$COMPOSE exec embd python -c "import urllib.request; print(urllib.request.urlopen('http://localhost:8002/ready', timeout=3).status)"
$COMPOSE exec ocr  python -c "import urllib.request; print(urllib.request.urlopen('http://localhost:8003/ready', timeout=3).status)"
$COMPOSE exec platform-workspace python -c "import urllib.request; print(urllib.request.urlopen('http://qdrant:6333/collections', timeout=3).status)"

# Logs
$COMPOSE logs --tail=200 <service>
$COMPOSE logs --since 30m -f <service>
```

## 3. Common incidents

### 3.1 Service unhealthy / restart loop

1. `$COMPOSE ps` → identify `(unhealthy)` or `Restarting`.
2. `$COMPOSE logs --tail=200 <service>`.
3. Frequent causes:
   - readiness 503 from a migration-head mismatch → §3.2;
   - `gateway-rs` exits 1 without `SERVICE_JWT_SECRET` and restarts
     (`docs/development/RUST_CUTOVER.md:32-36`; `rust/gateway/src/main.rs:24-29`);
   - `ocr` stuck unready until warmup succeeds and `OCR_CAPABILITY_CONFIRMED=true`
     (`.env.example:342-344`);
   - `embd` unready while the model downloads on first boot (`docker-compose.yml:279-286`);
   - port collision between `backend` and `platform-workspace` (both `:8000`,
     `docker-compose.yml:52-66`);
   - dependency unhealthy cascade via `depends_on` conditions.
4. Fix the cause, then `$COMPOSE up -d --force-recreate <service>`.

### 3.2 Readiness 503: migration head mismatch

Symptom: `/health/ready` returns 503 with
`{"status":"degraded","database":"reachable","migration":{"expected":[...],"live":[...]}...}`
(`backend/src/tollms/api/health/router.py:97-105`).

Cause: the DB `alembic_version` differs from the migration heads in
`backend/alembic/versions` — new code deployed without migrating, or a stale process
that cached the old expected-head set (`health/router.py:33`).

Action:

```bash
# 1. Backup first
# 2. Run migrations
$COMPOSE run --rm migrate
$COMPOSE run --rm migrate alembic heads     # must be a single head
# 3. Restart app services so the expected-head cache is recomputed
$COMPOSE up -d --force-recreate gateway-python-legacy provider-runtime platform-workspace
# 4. Verify
curl -fsS http://127.0.0.1:8000/health/ready
```

Never hand-edit `alembic_version`.

### 3.3 PostgreSQL down

- Symptom: `/health/ready` 503 `{"status":"degraded","database":"unreachable"}`
  (`health/router.py:90-96`); auth and almost everything fail.
- Check: `$COMPOSE ps postgres`, container logs, host disk space.
- Action: restart the container; if the volume is corrupted, restore from backup
  (`docs/deployment/BACKUP_AND_RECOVERY.md` §4).
- **Never** `docker compose down -v`, never delete the `postgres_data` volume: PostgreSQL
  is the source of truth (`docs/security/devsecops/BACKUP_RESTORE.md:3`).

### 3.4 Valkey down

- Symptom: `/health/cache` reports `degraded` (still 200,
  `backend/src/tollms/api/health/router.py:113-138`); users are logged out; auth abuse
  guards fail closed (`backend/src/tollms/core/config.py:114-115`); some paths fail open
  with the Postgres backstop by design
  (`docs/quality/FINAL_RELEASE_READINESS_REPORT.md:64-67`).
- Action: `$COMPOSE restart valkey`. AOF replays (`docker-compose.yml:373`). Forced
  re-login is benign (`BACKUP_RESTORE.md:11-15`).

### 3.5 Provider outage

- Symptom: 5xx/timeouts from `/v1` and chat, breaker open, provider marked broken.
- Context: providers are validated daily and re-validated on failure (throttled)
  (`docs/OPERATIONS.md:7-15`).
- Action: inspect gateway/runtime logs, wait for the provider or use an alternate
  configured provider. Do **not** flip broker defaults or switch traffic to the Rust
  gateway as a "fix" — cutover is not authorized (`CUTOVER_CHECKLIST.md:31-33`).

### 3.6 Queue backlog

- **Outbox relay:** stream `tollma:events`, trimmed to ~100k entries
  (`backend/src/tollms/services/outbox/relay.py:11-14,49-52`). Observe:
  ```bash
  $COMPOSE exec valkey valkey-cli XLEN tollma:events
  $COMPOSE logs --tail=200 platform-workspace | grep -i outbox
  ```
  The relay is started only by `platform-workspace`
  (`backend/src/tollms/api/lifespan.py:75-89`; `backend/apps/platform_app/main.py:115`),
  poll ≤1 s idle / 5 s backoff, single-consumer lock (`relay.py:285-302`).
- **KB ingestion:** `kb_ingest_jobs` advance through
  `upload → extract → chunk → embed → index → done|failed`; poll 2 s, orphan recovery
  after 1 h, sweep every 10 min (`backend/src/tollms/api/kb/ingest_worker.py:215-228`).
- Action: confirm `platform-workspace` is healthy; restart it if the consumer thread died.
  Do not run a second `platform-workspace` replica: the design is single-active-replica
  (`lifespan.py:80-83`; `backend/src/tollms/services/jobs/scheduler.py:1060-1065`).

### 3.7 Disk full

```bash
df -h
docker system df
docker volume ls
```

- Logs are capped at 10 MB × 3 files per service (`docker-compose.yml:13` and 12 more
  services), so logs are rarely the cause.
- Usual culprits: PostgreSQL data, Qdrant index, model caches, backups.
- `embd` refuses downloads/switches below `EMBD_MIN_FREE_GB` (default 5)
  (`.env.example:304-305`; `embd/src/embd/engine/downloader.py:150`).
- Safe cleanup: `docker image prune`, `docker builder prune`. **Never** prune volumes or
  delete model caches while services run; never prune a volume without a verified backup.

## 4. Scheduled jobs

Started by `platform-workspace` (and the monolith, if running) via
`start_schedulers` (`backend/src/tollms/api/lifespan.py:57-63`). All jobs are
lock-guarded, coalesced, `max_instances=1`; deploy a single active replica
(`scheduler.py:968-974`).

| Job id | Cadence | Purpose |
|---|---|---|
| `budget-holds` | 5 min | Release/expire budget holds (`scheduler.py:976-984`) |
| `provider-health` | 24 h | Re-validate active providers (`:985-993`) |
| `usage-rollup` | 1 h | Rebuild usage aggregates (`:994-1002`) |
| `ops-cleanup` | 24 h | Delete used/expired password-reset tokens (`:1003-1011`) |
| `account-deletion` | 24 h | Grace reminders + hard purge (`:1012-1020`) |
| `promptlog-cleanup` | 24 h | Prompt-log retention (`:1021-1029`) |
| `memory-sweep` | 24 h | Memory maintenance (`:1030-1038`) |
| `retention-purge` | 24 h | Data-retention purge (`:1039-1047`) |
| `eval-worker` | 5 min | Eval queue; fails closed `NO_EXECUTOR` until an executor is configured (`:1048-1056`; `FINAL_CODEBASE_ARCHITECTURE_AUDIT.md:100`) |
| Model-repository sync | startup + every 6 h | Models.dev-only catalog sync, lock-guarded (`docs/OPERATIONS.md:56`; `lifespan.py:57-63`) |

`docs/OPERATIONS.md:48-56` documents a five-row subset of this table (it predates some
jobs); the scheduler is authoritative.

## 5. Background pipelines

Started only by `platform-workspace` via `start_background_pipelines`
(`backend/src/tollms/api/lifespan.py:75-89`; `backend/apps/platform_app/main.py:115`):

| Pipeline | What it does | How to observe |
|---|---|---|
| Outbox relay | PG `outbox_events` → `XADD tollma:events` (Valkey Streams), best-effort delivery | `valkey-cli XLEN tollma:events`; platform logs `outbox relay started: stream=...` (`relay.py:285-302`) |
| KB ingest worker | Claims `kb_ingest_jobs` with `FOR UPDATE SKIP LOCKED`; drives extract → chunk → embed → Qdrant index | Job rows in Postgres; platform logs; 2 s poll / 1 h orphan recovery (`ingest_worker.py:215-234`) |

> Note: `docs/architecture/FINAL_CODEBASE_ARCHITECTURE_AUDIT.md:98-99` and
> `docs/architecture/TOLLMA_TARGET_ARCHITECTURE.md:124,212` still describe the relay and KB
> worker as never started. The current code starts them in `platform-workspace`; code wins.

## 6. Log locations

- Every service writes stdout/stderr to Docker's `json-file` driver, capped at
  `max-size: 10m`, `max-file: 3` (`docker-compose.yml:13,28,86,129,159,192,229,249,296,
  323,352,370,386`).
- Read with `$COMPOSE logs <service>`; add `--since`, `--tail`, `-f`.
- There is no file-based log directory, no log aggregation, and no metrics/tracing backend
  in this repository. **UNKNOWN / REQUIRED-FOR-PROD:** centralized logging and alerting.
- Log hygiene: emails masked, tokens never logged (`docs/OPERATIONS.md:44-46`).

## 7. Escalation

| Severity | Examples | First action |
|---|---|---|
| SEV-1 | Data loss, Postgres down/corrupt, secret exposure, public outage | Stop writers, preserve evidence, restore from backup, rotate exposed secrets through the approved runbook |
| SEV-2 | Edge/readiness red on a live service, provider outage, queue stuck | Follow §3, restart the affected service, verify readiness |
| SEV-3 | Cache degraded, single sidecar unready, shadow gateway down | Fix during business hours; the shadow has no traffic impact |

Owner authorizations still required (do not self-authorize): production credential
rotation, traffic cutover / Rust gateway deploy / broker-default flip, and the
trust-legal items listed in `docs/quality/FINAL_RELEASE_READINESS_REPORT.md:126-132`.
KEK rotation additionally requires signed gates
(`docs/development/CREDENTIAL_ROTATION.md:83-94`). On-call roster and contact
details are **UNKNOWN** (not in the repo).

## 8. Maintenance

### 8.1 Migration procedure (with backup)

```bash
# 1. Backup (never skip) - see docs/deployment/BACKUP_AND_RECOVERY.md §2.1
# 2. Deploy the new revision first (migration files must exist in the image/bind mount)
# 3. Apply
$COMPOSE run --rm migrate
# 4. Verify
$COMPOSE run --rm migrate alembic heads    # single head
$COMPOSE run --rm migrate alembic check    # no drift
# 5. Restart app services (readiness re-reads heads)
$COMPOSE up -d --force-recreate gateway-python-legacy provider-runtime platform-workspace
# 6. Verify
curl -fsS http://127.0.0.1:8000/health/ready
curl -fsS http://127.0.0.1:8101/health/ready
curl -fsS http://127.0.0.1:8102/health/ready
```

(`docs/OPERATIONS.md:63-77`; `docker-compose.yml:70-78`;
`docs/development/MICROSERVICE_DEVELOPMENT.md:172-179`)

### 8.2 Rebuild after Dockerfile/dependency changes

Bind mounts make rebuilds unnecessary for code edits; rebuild only on Dockerfile or
dependency changes (`docs/development/MICROSERVICE_DEVELOPMENT.md:100-107`):

```bash
$COMPOSE build gateway-python-legacy provider-runtime platform-workspace
$COMPOSE up -d --force-recreate gateway-python-legacy provider-runtime platform-workspace
```

### 8.3 Other maintenance

- Air-gap/model prep: `$COMPOSE run --rm ocr python scripts/prepull_models.py`
  (`docker-compose.yml:331-333`; `docs/development/MICROSERVICE_DEVELOPMENT.md:163-170`).
- Credential (KEK) rotation: only via `docs/development/CREDENTIAL_ROTATION.md` with the
  approval gates signed; the key is frozen on `v1` today.
- Release security checklist: `docs/security/devsecops/RELEASE_CHECKLIST.md:3-13`.

## 9. Do-not list

1. **No second stack** and no project rename: container names are fixed
   (`tollms-*`), so a second compose project collides. Never change `-p tollms`
   (`docs/development/MICROSERVICE_DEVELOPMENT.md:14-19`).
2. **No casual port remapping.** Container ports are fixed (8000 backend, 3000 frontend);
   `*_PORT` vars only move the host side, and changing `BACKEND_PORT` requires updating
   `NEXT_PUBLIC_API_URL` (`.env.example:26-49`). `BACKEND_PORT` is shared by `backend` and
   `platform-workspace` on purpose.
3. **Never run `backend` and `platform-workspace` together** — both bind `:8000`
   (`docs/development/MICROSERVICE_DEVELOPMENT.md:5-6`).
4. **Never commit `.env`** or real secrets
   (`docs/security/devsecops/RELEASE_CHECKLIST.md:8`).
5. **No database resets**: no `down -v`, no dropping/restoring over the live Postgres
   volume, no hand-editing `alembic_version` (PostgreSQL is the source of truth,
   `BACKUP_RESTORE.md:3`).
6. **Never edit an applied migration**; add a new revision.
7. **No cutover, Rust traffic switch, broker-default flip, or KEK rotation** without
   explicit owner authorization (`CUTOVER_CHECKLIST.md:31-33`;
   `CREDENTIAL_ROTATION.md:83-94`).
8. **No tests on `VALKEY_DB=0`** and no shared test DB names
   (`docs/development/MICROSERVICE_DEVELOPMENT.md:82-98`).
9. **No second scheduler/consumer replica** (single active replica policy,
   `FINAL_CODEBASE_ARCHITECTURE_AUDIT.md:166`).
10. **No volume pruning without a verified backup**, and none while services are running.
