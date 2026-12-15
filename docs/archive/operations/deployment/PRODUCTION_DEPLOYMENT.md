# Production Deployment

> **Status: CURRENT STATE + REQUIRED FOR PROD.**
> No production deployment target exists in this repository. Docker Compose is the only
> deployment mechanism and it is dev-grade: every published port is loopback-bound, there is
> no TLS termination, no reverse proxy, no production image, and no prod/staging compose
> overlay. Production cutover is **NOT AUTHORIZED / NO-GO**
> (`docs/quality/FINAL_RELEASE_READINESS_REPORT.md:102-113,148-153`;
> `docs/quality/CUTOVER_CHECKLIST.md:1-3,31-33`).
> Sections marked **REQUIRED-FOR-PROD** describe what must exist before a real deployment;
> they are not implemented here. Claims cite `file:line`; anything not verifiable from the
> repo is marked **UNKNOWN**.

## 1. Prerequisites

Today (dev-grade stack):

- Docker Engine with a Linux daemon and Docker Compose v2 (`README.md:76-78`).
- Free host ports: 3000, 8000, 5432, 6379 for the default stack (`README.md:78`), plus
  8101 (Rust gateway live edge), 8102 (provider runtime), and 8001 (Laya) which the default profile
  also publishes; 8103 (Python fallback, burn-in)
  (`docker-compose.yml:119,164,201,440,471,504`).
- A checkout of the `rust-dev` branch.
- `.env` created from `.env.example` (`README.md:80-84`). Never commit it.
- Disk for: PostgreSQL data, Qdrant vectors, uploads, and model caches. Model weights
  download on first boot into named volumes (`docker-compose.yml:340,416,443`);
  the default embedding model is ~127 MB (`docker-compose.yml:317`). Full host sizing is
  **UNKNOWN** (no hardware profile is recorded in the repo).
- `HF_TOKEN` only for gated Hugging Face models (`.env.example:321-323`).

**REQUIRED-FOR-PROD:** production-grade images (§3), TLS termination (§8), an external
secret store or strictly permissioned env file (§9), off-host backups
(`BACKUP_AND_RECOVERY.md`), and a ratified readiness gate (§6.4).

## 2. Environment model (dev vs staging vs prod) — honest statement

- `ENVIRONMENT` accepts `local`, `dev`, `staging`, `prod*` by documentation
  (`.env.example:12-15`). Only the `prod*` prefix changes behavior in code:
  it triggers the fail-closed boot gates `ensure_prod_secrets`
  (`backend/src/tollms/core/config.py:379-407`) and
  `ensure_internal_service_token` (`config.py:333-354`).
- There is **no staging deployment** and **no production deployment**. No staging or prod
  compose file/overlay exists; the only compose file is the dev-grade
  `docker-compose.yml` (`docs/quality/FINAL_RELEASE_READINESS_REPORT.md:102-106`;
  `docs/architecture/TOLLMA_TARGET_ARCHITECTURE.md:213`;
  `docs/architecture/FINAL_CODEBASE_ARCHITECTURE_AUDIT.md:162-167`).
- "Staging" appears only as a *restore target* for database recovery
  (`docs/security/devsecops/BACKUP_RESTORE.md:7-8`), not as a deployed environment.
- `DEBUG` has no production guard in code; it is only passed to the FastAPI app
  (`backend/src/tollms/main.py:115`). The release checklist requires `DEBUG=false`
  (`docs/security/devsecops/RELEASE_CHECKLIST.md:9`).

In short: `ENVIRONMENT=prod*` is a *configuration posture* (boot gates), not a deployed
production environment. Everything below describes the stack as it exists.

## 3. Image build

Compose builds from these contexts: `./backend` (migrate, gateway-python-legacy,
provider-runtime, platform-workspace, monolith backend), `./embd`, `./ocr`, `./laya`,
`./frontend`, `./rust/gateway` (`docker-compose.yml:44,94,112,158,194,236,305,365,395,433,489`).

```bash
export COMPOSE="docker compose -p tollms -f docker-compose.yml"

# Default-profile images (backend-derived services + sidecars)
$COMPOSE build

# Rust gateway live edge (default profile, no gate)
$COMPOSE build gateway

# Monolith rollback images (profile-gated)
$COMPOSE --profile monolith build backend frontend
```

Direct build is also documented for the Rust gateway:
`docker build -t tollms-gateway:dev rust/gateway` (`rust/gateway/Dockerfile:2-3`).

Current Dockerfile posture (not production images):

| Image | State | Evidence |
|---|---|---|
| backend (and all Python deployables) | Single-stage `python:3.12-slim`, installs the **dev** dependency group, CMD applies migrations then runs uvicorn with `--reload` | `backend/Dockerfile:1-38` |
| frontend | `node:22-alpine`, runs the Next.js **dev server** (`npm run dev`) | `frontend/Dockerfile:1-13` |
| embd / ocr | Single-stage, run as root (no `USER`) | `embd/Dockerfile:1-25`, `ocr/Dockerfile:1-27` |
| laya | Single-stage, runs as non-root `laya` user | `laya/Dockerfile:13-16` |
| rust gateway | Multi-stage release build (`cargo build --release --locked`), non-root uid 10001 | `rust/gateway/Dockerfile:6-19` |

**REQUIRED-FOR-PROD:** production images (no dev dependency group, no `--reload`, no dev
server, non-root users where missing), pinned digests for all base images, and an image
registry/retention policy. The Rust Dockerfile itself notes digest pinning is a follow-up
(`rust/gateway/Dockerfile:4`).

## 4. Compose commands

Always keep the project name `tollms` and the stock file — the container names and volumes
are project-scoped and fixed (`docs/development/MICROSERVICE_DEVELOPMENT.md:14-19`;
`docker-compose.yml:17,45,95,113,159,195,237,278,306,365,396,434,467,490`).

### 4.1 Canonical split stack (current live topology)

```bash
$COMPOSE up -d
```

Bare `up -d` starts `postgres`, `valkey`, `qdrant`, `embd`, `tei`, `ocr`, `laya`,
`migrate`, `gateway`, `gateway-python-legacy`, `provider-runtime`, `platform-workspace`
(`docs/development/MICROSERVICE_DEVELOPMENT.md:21-33`; `docker-compose.yml:14-274`).
The retired monolith `backend` and compose `frontend` carry `profiles: ["monolith"]`
and are skipped (`docker-compose.yml:43,488`).

Start one service without touching the data services:

```bash
$COMPOSE up -d gateway-python-legacy   # or provider-runtime | platform-workspace
```

(`docs/development/MICROSERVICE_DEVELOPMENT.md:42-46`)

### 4.2 Monolith rollback profile

`backend` and `platform-workspace` both claim `BACKEND_PORT` (default 8000) by design:

```bash
$COMPOSE stop platform-workspace        # releases :8000
$COMPOSE --profile monolith up -d backend
```

(`docs/development/MICROSERVICE_DEVELOPMENT.md:35-40`; `docker-compose.yml:52,243`)

The compose `frontend` is paired with the monolith backend via
`BACKEND_URL: http://backend:8000` (`docker-compose.yml:497-499`); day-to-day UI is host
`next dev :3000` (`README.md:89`; `docker-compose.yml:43-52`).

### 4.3 Rust gateway live edge

```bash
docker compose up -d gateway
```

(`docs/development/RUST_CUTOVER.md:16-24`; `docker-compose.yml:157-191`)

## 5. Startup order

Compose dependency graph (`depends_on`):

1. `postgres` and `valkey` become healthy (healthchecks `docker-compose.yml:35-40,480-485`).
2. `qdrant` probes `GET /readyz` (`docker-compose.yml:296-301`); `embd` and `ocr` become
   healthy (`:350-357,417-426`); `tei` becomes healthy (`:387-392`).
3. `migrate` runs after Postgres is healthy and must exit 0
   (`docker-compose.yml:93-109`).
4. `platform-workspace` and `gateway-python-legacy` start only after `migrate` completed
   successfully (`docker-compose.yml:128-134,256-262`).
5. `provider-runtime` waits for Postgres/Valkey/sidecars but **not** `migrate`
   (`docker-compose.yml:213-221`) — it can boot before a migration finishes. Treat
   readiness (§6) as the gate, not container start order.
6. `gateway` waits for Postgres, Valkey, `migrate`, `platform-workspace` healthy and
   `provider-runtime` healthy (`docker-compose.yml:178-183`).

The monolith `backend` applies migrations itself on boot (`alembic upgrade heads` in
`backend/Dockerfile:31-38`); the split services do **not** migrate on boot
(`docs/development/MICROSERVICE_DEVELOPMENT.md:172-179`).

## 6. Readiness gates

### 6.1 Service probes

| Service | Probe | Where |
|---|---|---|
| postgres | `pg_isready` | `docker-compose.yml:35-40` |
| valkey | `valkey-cli ping` | `docker-compose.yml:480-485` |
| qdrant | `GET /readyz` probe | `docker-compose.yml:296-301` |
| embd | `GET :8002/ready` | `docker-compose.yml:350-357` |
| tei | `GET :80/health` | `docker-compose.yml:387-392` |
| ocr | `GET :8003/ready` | `docker-compose.yml:417-426` |
| laya | `GET :8001/health` | `docker-compose.yml:454-463` |
| migrate | one-shot, exit 0 | `docker-compose.yml:93-109` |
| gateway-python-legacy | `GET :8000/health/ready` | `docker-compose.yml:141-146` |
| provider-runtime | `GET :8000/health/ready` | `docker-compose.yml:228-233` |
| platform-workspace | `GET :8000/health/ready` | `docker-compose.yml:269-274` |
| backend (monolith) | `GET :8000/health/ready` | `docker-compose.yml:65-73` |
| gateway | compose `GET /health/ready` | `docker-compose.yml:186-191`; `rust/gateway/src/routes.rs:283-301` |
| frontend | none | `docker-compose.yml:517-525` |

Python apps also expose `/health` (liveness) and `/health/cache`
(`backend/src/tollms/api/health/router.py:60-62,113-138`).

### 6.2 `/health/ready` semantics

The Python readiness probe returns **503** (never 200 with a degraded body) when:

- Postgres is unreachable (`backend/src/tollms/api/health/router.py:90-96`), or
- the live `alembic_version` does not exactly equal the migration heads parsed from
  `backend/alembic/versions` (`health/router.py:33-57,97-105`).

A migration-head mismatch therefore makes a *running* service unhealthy even though the
database is reachable. After deploying new migration files and running them, restart the
app services: the expected-head set is cached per process (`health/router.py:33`).

`ocr` readiness additionally stays 503 until warmup extraction succeeds and
`OCR_CAPABILITY_CONFIRMED=true` (`.env.example:342-344`;
`docker-compose.yml:417-426`).

`gateway` `/health/ready` returns 503 unless Valkey (when caching is enabled) and the
invoke/broker/catalog downstreams are reachable (`rust/gateway/src/routes.rs:283-301`).

### 6.3 Boot gates

- `ensure_prod_secrets`: with `ENVIRONMENT=prod*`, refuses boot if `JWT_SECRET` is blank or
  `SECRET_KEY`/`JWT_SECRET` look like placeholders (`config.py:357-407`). Wired in the
  monolith (`backend/src/tollms/main.py:105`), platform (`apps/platform_app/main.py:135`),
  gateway (`apps/gateway_app/main.py:96`) and runtime (`apps/runtime_app/main.py:42`).
- `ensure_internal_service_token`: refuses boot when `ENVIRONMENT=prod*` **or** any of
  `PROVIDER_RUNTIME_BASE_URL`/`PLATFORM_BASE_URL`/`WORKSPACE_BASE_URL` is set and
  `INTERNAL_SERVICE_TOKEN` is empty (`config.py:320-354`).
- Rust gateway refuses to start without `SERVICE_JWT_SECRET`
  (`rust/gateway/src/main.rs:155-158`). Required on bare `up -d` since the
  Rust edge starts by default.

### 6.4 Release and cutover gates

- Release security checklist: `docs/security/devsecops/RELEASE_CHECKLIST.md:3-13`.
- Traffic cutover has six open gates (failure injection at cutover topology, rollback
  rehearsal, readiness-gate definition, checklist execution, load/latency harness,
  relay/redeem/Rust packaging): `docs/quality/CUTOVER_CHECKLIST.md:22-30`.
  The readiness-gate *definition* is still MISSING (`CUTOVER_CHECKLIST.md:26`) even though
  service probes exist (§6.1).
- Credential rotation approval gates are unsigned:
  `docs/development/CREDENTIAL_ROTATION.md:83-94`.

## 7. Migrations

Back up first (`docs/OPERATIONS.md:63-66`). Then, with the stack up:

```bash
# Canonical one-shot migrate service (same image, same command)
$COMPOSE run --rm migrate

# Equivalent documented form via the monolith profile
$COMPOSE --profile monolith run --rm backend alembic upgrade heads

# Verify single head / no drift
$COMPOSE run --rm migrate alembic heads
$COMPOSE run --rm migrate alembic check
```

(`docker-compose.yml:93-109`; `docs/OPERATIONS.md:63-77`;
`docs/development/MICROSERVICE_DEVELOPMENT.md:172-179`)

After migrating: restart the app services and confirm `/health/ready` returns 200 on each
(§6.2; `docs/OPERATIONS.md:73-74`). Never edit an applied migration; the single head today is
`db02_db11_missing_fk_indexes`
(`docs/architecture/FINAL_CODEBASE_ARCHITECTURE_AUDIT.md:121`).

## 8. TLS and reverse proxy — **REQUIRED-FOR-PROD**

Today the stack is loopback-only: every published host port is bound to `127.0.0.1`
(`docker-compose.yml:26,52,119,164,201,243,440,471,504`), and Qdrant/embd/tei/ocr publish no
host port at all (`docker-compose.yml:276-302,304-340,359-386,394-416`). There is no TLS
termination, certificate handling, or reverse proxy in this repository.

Before any real deployment:

- Terminate TLS (and HTTP/2 as needed) at a reverse proxy in front of the stack; keep the
  app ports loopback/private behind it.
- Set `TRUSTED_PROXIES` to the proxy IPs/CIDRs so `X-Forwarded-For` is honored; unlisted
  public peers fall back to the direct peer IP
  (`.env.example:232-233`; `backend/src/tollms/core/config.py:123-126`).
- Set `BACKEND_CORS_ORIGINS` to the production domain(s) only, and
  `NEXT_PUBLIC_API_URL` to the public API URL
  (`docs/security/devsecops/RELEASE_CHECKLIST.md:9`;
  `.env.example:34-38,138`).
- Certificate management/ACME is **UNKNOWN** (nothing exists in the repo).

## 9. Secrets injection

Current model: a single `.env` is loaded via `env_file` into `backend`,
`migrate`, `gateway-python-legacy`, `gateway`, `provider-runtime`, `platform-workspace`,
`embd`, and `ocr` (`docker-compose.yml:46,96,114,160,196,238,307,397`).
This is intentionally broad pending per-service scoping (`.env.example:1-4`). There is no
Docker secret, Vault, or cloud secret-manager integration in the repo.

Rules:

- **Never commit `.env`.** The release gate requires
  `git ls-files | grep -x .env` to be empty
  (`docs/security/devsecops/RELEASE_CHECKLIST.md:8`).
- `SECRET_KEY` and `JWT_SECRET` must be unique, random, and non-placeholder in prod
  (`config.py:379-407`; `RELEASE_CHECKLIST.md:8-9`).
- `INTERNAL_SERVICE_TOKEN`: 32-byte hex, generated with `secrets.token_hex(32)`
  (`docs/development/MICROSERVICE_DEVELOPMENT.md:138-161`).
- `SERVICE_JWT_SECRET`: Rust-gateway-only, distinct trust domain from `JWT_SECRET`,
  required at gateway boot (`docs/development/RUST_CUTOVER.md:3-14`;
  `rust/gateway/src/main.rs:155-158`).
- `INTERNAL_EMBED_TOKEN` / `INTERNAL_OCR_TOKEN`: shared Bearer secrets between backend and
  sidecars; empty means data routes 401 (`.env.example:266-269,329-332`;
  `embd/src/embd/api/router.py:53-66`). These are *not* covered by `ensure_prod_secrets`,
  which checks only `JWT_SECRET`/`SECRET_KEY` (`config.py:379-407`).
- Credential-encryption KEKs: `CREDENTIAL_KEKS`, `CREDENTIAL_KEK_CURRENT`,
  `CREDENTIAL_KEK_PREVIOUS` (`.env.example:107-116`); rotation is frozen on `v1`
  from `SECRET_KEY` until the approval gates are signed
  (`docs/development/CREDENTIAL_ROTATION.md:1-5,83-94`).

**REQUIRED-FOR-PROD:** an external secret source or at least a root-owned, 0600 `.env`
outside the repo, per-service secret scoping, and a rotation schedule.

## 10. Resource expectations

Compose caps (backstops, not measured requirements — `docker-compose.yml:29-32`):

| Service | Memory | CPUs | Evidence |
|---|---|---|---|
| backend (monolith) | 4g | 2.0 | `docker-compose.yml:56` |
| gateway-python-legacy | 4g | 2.0 | `docker-compose.yml:121` |
| gateway (live edge) | 2g | 2.0 | `docker-compose.yml:165` |
| provider-runtime | 4g | 2.0 | `docker-compose.yml:203` |
| platform-workspace | 4g | 2.0 | `docker-compose.yml:245` |
| qdrant | 4g | 2.0 | `docker-compose.yml:287` |
| embd | 2g | 2.0 | `docker-compose.yml:320` |
| tei | 2g | 2.0 | `docker-compose.yml:383` |
| ocr | 2g | 2.0 | `docker-compose.yml:406` |
| postgres, valkey, laya, frontend, migrate | see service blocks | see service blocks | `docker-compose.yml:15-40,93-109,432-485,487-525` |

Notes: each deployable runs a single uvicorn worker (no `--workers` in compose commands,
`FINAL_CODEBASE_ARCHITECTURE_AUDIT.md:150`); OCR inference is serialized through one
Paddle instance (`FINAL_CODEBASE_ARCHITECTURE_AUDIT.md:152`); S3+S4 must stay in one
process (`docker-compose.yml:247-255`). Aggregate host sizing remains **UNKNOWN**.

## 11. Rollback procedure

### 11.1 Rust edge (fallback ready)

```bash
$COMPOSE stop gateway
```

No data implications; the Python fallback on `:8103` keeps serving
(`docker-compose.yml:111-146,157-191`).

### 11.2 Split stack → monolith

```bash
$COMPOSE stop platform-workspace           # it holds :8000
$COMPOSE --profile monolith up -d backend
```

(`docs/development/MICROSERVICE_DEVELOPMENT.md:35-40`.)

Reverse (monolith → split): stop `backend` (and compose `frontend` if running), then
`$COMPOSE up -d platform-workspace`.

### 11.3 Release rollback and data caveats

- Redeploy the previous revision/images; rollback at this stage is a Compose/env change,
  never a data migration (`docs/architecture/TOLLMA_TARGET_ARCHITECTURE.md:194-203`).
- Migrations are additive; there is no recorded production downgrade execution.
  Whether a downgrade was tested per release is tracked by
  `docs/security/devsecops/RELEASE_CHECKLIST.md:10`; if the schema is incompatible with
  the old code, restore from backup (`BACKUP_AND_RECOVERY.md`;
  `docs/security/devsecops/BACKUP_RESTORE.md:5-9`).
- Valkey loss/rollback only forces re-login; it is not data loss
  (`docs/security/devsecops/BACKUP_RESTORE.md:11-15`). Edge rollback refs drain within a
  ≤60 s TTL (`docs/quality/CUTOVER_CHECKLIST.md:25`).
- Traffic cutover rollback (not authorized today): revert the cutover default and unset
  the inter-service base URLs (`docs/quality/CUTOVER_CHECKLIST.md:25`;
  `docs/architecture/TOLLMA_TARGET_ARCHITECTURE.md:194-203`).

## 12. Deployment checklist

Pre-deploy:

- [ ] Target revision identified; release checklist green
      (`docs/security/devsecops/RELEASE_CHECKLIST.md:3-13`).
- [ ] Fresh backup taken (`BACKUP_AND_RECOVERY.md`).
- [ ] `.env` present, git-ignored, not containing dev placeholders if `ENVIRONMENT=prod*`
      (`config.py:379-407`).
- [ ] `INTERNAL_SERVICE_TOKEN` set (32-byte hex) if any inter-service URL is set.
- [ ] Single Alembic head; `alembic check` green.
- [ ] Host ports free; no second stack (fixed container names).
- [ ] Disk headroom for models, logs, DB growth.

Deploy:

- [ ] `$COMPOSE build` (includes the Rust edge; no profile gate).
- [ ] `$COMPOSE run --rm migrate` (fresh volumes: `up -d` runs `migrate` automatically).
- [ ] `$COMPOSE up -d`.
- [ ] If the Rust edge is part of the change:
      `$COMPOSE up -d gateway`.

Post-deploy:

- [ ] `/health/ready` returns 200 on gateway (:8101), gateway-python-legacy (:8103),
      provider-runtime (:8102), platform-workspace (:8000).
- [ ] `docker compose ps` shows all services healthy (Qdrant excluded by design).
- [ ] `curl -fsS http://127.0.0.1:8101/health/live` for the live edge.
- [ ] Login + one chat request through the UI; KB upload if the change touches ingestion.
- [ ] Logs reviewed (`docker compose logs --since 15m`), no secret material.

Rollback-ready:

- [ ] Monolith rollback command prepared (§11.2).
- [ ] Backup path recorded; restore procedure reviewed
      (`docs/security/devsecops/BACKUP_RESTORE.md`).
