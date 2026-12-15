# Troubleshooting

## Quick diagnosis

```bash
export COMPOSE="docker compose -p tollms -f docker-compose.yml"
$COMPOSE ps
$COMPOSE stats --no-stream

curl -fsS http://127.0.0.1:8000/health/ready    # platform-workspace
curl -fsS http://127.0.0.1:8103/health/ready    # gateway-python-legacy
curl -fsS http://127.0.0.1:8102/health/ready    # provider-runtime
curl -fsS http://127.0.0.1:8101/health/ready    # Rust gateway
curl -fsS http://127.0.0.1:8001/health          # laya
$COMPOSE logs --tail=200 <service>
$COMPOSE logs --since 30m -f <service>
```

Internal-only services: probe from another container, e.g. `docker compose exec platform-workspace python -c "import urllib.request; print(urllib.request.urlopen('http://qdrant:6333/collections', timeout=3).status)"`, or `http://embd:8002/ready`, `http://ocr:8003/ready`.

## Common problems

### Service unhealthy / restart loop

1. Check `docker compose ps` and logs.
2. Frequent causes:
   - Python readiness 503 from migration head mismatch → see below.
   - `gateway` exits without `SERVICE_JWT_SECRET` (required at boot) or if startup probes fail (platform-workspace/provider-runtime/Valkey not ready).
   - `gateway`/`provider-runtime` internal calls 503: `INTERNAL_SERVICE_TOKEN` missing/unconfigured.
   - `ocr` stuck unready: warmup failed or `OCR_CAPABILITY_CONFIRMED` not true; dependents don't gate boot but OCR-routed KB docs fail.
   - `embd` unready during first model download/load; TEI crash-loop on fresh volume expected until embd populates snapshot.
   - Host port collision (fixed ports; stop duplicate stack/process rather than remapping).
3. Fix cause, then `$COMPOSE up -d --force-recreate <service>`.

### Readiness 503 — migration mismatch

Symptom: `{"status":"degraded","database":"reachable","migration":{"expected":[...],"live":[...]}}`. Cause: DB `alembic_version` differs from files or stale process cached expected heads. Action: backup → `$COMPOSE run --rm migrate` → verify `alembic heads` single → restart Python services → verify `/health/ready`. Never hand-edit `alembic_version`.

### PostgreSQL down

Symptom: `/health/ready` 503 `database: unreachable`; auth/API unavailable. Check logs/disk; restart container; if volume corrupt restore from backup. Never `docker compose down -v` or delete `postgres_data`.

### Valkey down

Symptom: `/health/cache` `degraded` (still 200); users logged out; auth limits fail closed 503; public gateway rate windows fail open; Rust `/health/ready` 503 when cache enabled. Action: restart valkey (AOF replays); users re-login. If `CACHE_ENABLED=false`, Rust readiness treats cache as satisfied but sessions still need Valkey.

### Rust edge chat 503 / spend gate errors

Check `SPEND_SNAPSHOT_URL` (compose pins platform spend-snapshot URL). Unset falls back to Valkey lifetime counter; missing counter = zero; corrupt counter or read outage = 503 by design. Misconfigured URL logs warning and fails closed 503 until fixed. Platform spend-snapshot internal failure may return zero (accepted residual); check platform logs/DB if unexpected.

### Provider failures / validation blocked

- Validation/discovery uses runtime probe; SSRF guard rejects private/loopback/metadata/unresolved hosts (422) — local mock provider allowed only via exact `host.docker.internal` in non-prod. Fixed-endpoint providers reject unsupported endpoints.
- `INVALID_CREDENTIALS` on fresh and cached hits; verify provider credentials/status in UI or `GET /api/v1/providers/{id}` / `security` / `reliability`.
- Circuit breaker open returns 503 `MODEL_UNAVAILABLE`; wait for half-open or check provider health.
- Rate/budget 429/403: check key policy, IP rules, pool caps and overbudget flag (`tollma:apilim:{key_id}:overbudget` TTL to UTC midnight); note key-context cache lag up to 30s after policy edits.

### KB ingestion failures

- OCR-routed document failed: check `ocr` `/ready` (needs `OCR_CAPABILITY_CONFIRMED=true` and successful warmup), `/v1/models`, container logs. Native-text formats (txt/csv/md/json/docx/xlsx/pptx) route directly without OCR unless `force_ocr`; empty/corrupt docs fail explicitly (422/VALIDATION_ERROR).
- Embedding failures: check `embd` `/ready`, model loaded/pinned dims, `INTERNAL_EMBED_TOKEN`, `EMBEDDING_BASE_URL`; dimension mismatch 422; TEI failure under `auto` falls back to ST sticky until restart; `EMBD_TEXT_BACKEND=tei` surfaces errors instead of fallback.
- KB dialog Create disabled: embedding registry empty/unservable or load error — ensure servable models exist (`is_active`, `status=active`, dimensions set); picker only allows servable models.
- Queued/stuck jobs: worker owned by platform-workspace; startup recovery + 10-min sweep marks >1h stuck jobs; check `kb_ingest_jobs` status/error and logs. Qdrant unreachable fails closed; check from platform container.

### Qdrant unavailable

KB ingest/retrieval/memory fail closed; live-qdrant tests skip when unreachable. Qdrant has no host port by design; check container health probe (`/readyz`), logs, volume space; restart and verify `GET http://qdrant:6333/collections` from platform container. Do not delete `qdrant_data` casually.

### Email not delivered

Without SMTP (`SMTP_HOST` empty) verification/reset emails are logged/appended to outbox; in `ENVIRONMENT=local`, even with SMTP configured, recipient is rerouted to `SMTP_FROM` sandbox address and masked logs. Under pytest, email is captured in memory and never sent. Check logs for masked recipient + kind; configure SMTP for non-local delivery. Google OAuth missing credentials returns config error; configure `GOOGLE_CLIENT_*`.

### Account deletion blocked / purge not running

Account deletion requires fresh confirmation; if user is sole root of an active org, transfer root or add member first (`_ensure_org_transfer`). Purge is deferred globally if any `hold_active` incident/legal hold exists (fail-closed). Check `purge_audit_log` for failed rows and scheduler logs.

### Frontend issues

- Auth/session errors: cookie/CSRF origin must be in `BACKEND_CORS_ORIGINS` (or localhost dev allowed origins); check `NEXT_PUBLIC_API_URL`, `BACKEND_URL`.
- Signup returns generic acceptance for duplicates/production: expected (anti-enumeration); check email/verification outbox.
- Active generation 404 noise fixed: API returns `200 null`; ensure both frontend/backend updated together.
- Analytics range label shows UTC explicitly; exports use UTC boundaries.
- Rebuild compose frontend after env `NEXT_PUBLIC_*` changes (build/dev-time inlined).

### Tests failing / isolated DB

Use distinct `TOLLMS_TEST_DB` and non-zero `VALKEY_DB` for parallel runners; suite recreates the named DB and flushes only its own Valkey DB. Live tests requiring external services/credentials skip with markers. `alembic check` must be green before/after migrations.

## Escalation bundle

When escalating, include: service health outputs, recent logs (redacting secrets), compose config validity, `alembic heads/current`, request IDs/trace ids, and exact reproduction steps. Never include `.env` contents, API keys, credentials, or prompt content.
