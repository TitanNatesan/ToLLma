# Troubleshooting

## Quick diagnosis

```bash
export COMPOSE="docker compose -p tollms -f docker-compose.yml"
$COMPOSE ps
$COMPOSE stats --no-stream

curl -fsS http://127.0.0.1:8000/health/live     # platform-workspace liveness (alias of /health)
curl -fsS http://127.0.0.1:8000/health/ready    # platform-workspace (PG + alembic head)
curl -fsS http://127.0.0.1:8102/health/ready    # provider-runtime (always 200; Valkey reachable/bypass)
curl -fsS http://127.0.0.1:8101/health/ready    # Rust gateway (Valkey + invoke/broker/catalog)
curl -fsS http://127.0.0.1:8001/health          # laya (503 when unloaded); /ready 200/503 real readiness
$COMPOSE logs --tail=200 <service>
$COMPOSE logs --since 30m -f <service>
```

Internal-only services: probe from another container, e.g. `docker compose exec platform-workspace python -c "import urllib.request; print(urllib.request.urlopen('http://qdrant:6333/collections', timeout=3).status)"`, or `http://embd:8002/ready`, `http://ocr:8003/ready`.

## Common problems

### Service unhealthy / restart loop

1. Check `docker compose ps` and logs.
2. Frequent causes:
   - Python readiness 503 from migration head mismatch (`p4a_async_runtime`) → see below.
   - `platform-workspace` exits when `PROVIDER_RUNTIME_BASE_URL` is unset without explicit `PROVIDER_RUNTIME_ALLOW_EMBEDDED=true` (offline/tests only; boot gate refuses, client raises `ConfigurationError`).
   - `gateway` exits without `SERVICE_JWT_SECRET` (required at boot) or if startup probes fail (Valkey + platform-workspace + provider-runtime not ready).
   - `gateway`/`provider-runtime` internal calls 503/403: `INTERNAL_SERVICE_TOKEN` missing/unconfigured or service identity headers wrong (exact compile-time allowlist/JWT binding; `INTERNAL_ALLOWED_SERVICES`/`PROVIDER_RUNTIME_ALLOWED_IDENTITIES` env vars do not widen allowlists; platform/provider-runtime pins `SERVICE_NAME`/identity appropriately in tests; check logs).
   - `provider-runtime` does not depend on Postgres/embd/ocr/qdrant/laya; if it is unhealthy check Valkey/code only (do not add sidecar deps).
   - `ocr` stuck unready: warmup failed or `OCR_CAPABILITY_CONFIRMED` not true; dependents don't gate boot but OCR-routed KB docs fail.
   - `laya` unready: `/ready` returns 503 until checkpoint loaded + warmup succeeds; check model cache/logs (long start_period 120s).
   - `embd` unready during first model download/load; TEI crash-loop on fresh volume expected until embd populates snapshot.
   - Host port collision (fixed ports; stop duplicate stack/process rather than remapping; no `8103` legacy edge exists).
3. Fix cause, then `$COMPOSE up -d --force-recreate <service>`.

### Readiness 503 — migration mismatch

Symptom: `{"status":"degraded","database":"reachable","migration":{"expected":[...],"live":[...]}}`. Cause: DB `alembic_version` differs from files or stale process cached expected heads. Action: backup → `$COMPOSE run --rm migrate` → verify `alembic heads` single → restart Python services → verify `/health/ready`. Never hand-edit `alembic_version`.

### PostgreSQL down

Symptom: `/health/ready` 503 `database: unreachable`; auth/API unavailable. Check logs/disk; restart container; if volume corrupt restore from backup. Never `docker compose down -v` or delete `postgres_data`.

### Valkey down

Symptom: `/health/cache` `degraded` (still 200); users logged out; auth/abuse + per-principal mutating/high-risk limits fail closed 503; Rust gateway cached key-context revocation/invalidation checks (`tollma:keytomb:*`/`tollma:apikey:*`) fail closed 503; operational rate windows/idempotency fail open; provider-runtime `/health/ready` reports `bypass` (still 200); Rust `/health/ready` 503 when cache enabled. Action: restart valkey (AOF replays); users re-login. If `CACHE_ENABLED=false`, Rust readiness treats cache as satisfied but sessions still need Valkey. Canonical accounting/money enforcement remains PostgreSQL fail-closed regardless.

### Rust edge chat / public media API 503 / accounting errors

Rust chat reserve/finalize/refund/snapshot go to platform `/internal/v1/accounting/*` over `PLATFORM_BASE_URL`; the platform public media API edge (`/v1/images/*`, `/v1/videos/generations` on `:8000`) calls canonical accounting in-process. DB/accounting outage, malformed responses, or finalize failure fail closed 503 (a success is never returned without a committed ledger; holds are refunded on failure). Legacy `SPEND_SNAPSHOT_URL` is still accepted/validated but spend reads use canonical accounting snapshot; legacy `/internal/v1/spend-snapshot`, budget-reserve/settle/refund/pool-check/ledger-append are uncalled compatibility shims. Check platform logs/DB (`usage_ledger`/`budget_holds`) and migration head if 503 persists. Guardrail LLM-judge invalid/unparseable output raises `GuardrailEvaluationError` and resolves per policy `failure_action` (allow fallback vs block) with `failure_kind`; check guardrail trigger details. Rust edge forwarding headers (`X-Forwarded-For`/`X-Real-IP`) are honored only from direct peers listed in `TRUSTED_PROXIES`; if client IP appears as the proxy address, configure `TRUSTED_PROXIES` (Rust no longer trusts loopback/private implicitly; Python platform still does).

### Provider failures / validation blocked

- Validation/discovery/health use `provider-runtime` `/probe`; SSRF guard rejects private/loopback/link-local/CGNAT/metadata/unresolved hosts (422) and unwraps NAT64 well-known prefix `64:ff9b::/96`/IPv4-mapped IPv6 to validate embedded IPv4 (public allowed; private rejected) — local mock provider allowed only via exact `host.docker.internal` in non-prod; JEV evaluator has numeric/DNS SSRF validation with the same embedded-IPv4 checks. Fixed-endpoint providers reject unsupported endpoints.
- `provider-runtime` invoke supports all 10 endpoints (chat/responses/messages/converse, embeddings, images/generations+edits, audio/transcriptions+speech, video/generations); errors are typed `ProviderHTTPError` mapped 401/403→`INVALID_CREDENTIALS`, 404→`MODEL_NOT_FOUND`, 402→`PROVIDER_ERROR` non-retryable fixed message `provider payment required` (no raw body), 429→`RATE_LIMITED`, 5xx→`MODEL_UNAVAILABLE` with sanitized messages and preserved `provider_status`/`provider_code`. Unknown model returns HTTP 404 `MODEL_NOT_FOUND`; generic unmatched routes remain `NOT_FOUND`.
- `INVALID_CREDENTIALS` on fresh and cached hits; verify provider credentials/status in UI or `GET /api/v1/providers/{id}` / `security` / `reliability`.
- Circuit breaker open returns 503 `MODEL_UNAVAILABLE`; runtime owns bounded provider retries/breaker (Rust edge makes one logical invoke); wait for half-open or check provider health.
- Rate/budget 429/403: check key policy, IP rules, canonical accounting caps/pools (`usage_ledger` + open holds); operational rate-limit 429s are Valkey windows. Key revocation/policy invalidation takes effect immediately on cached gateway hits (checked against `tollma:keytomb:*`/`tollma:apikey:*`; Valkey check unavailable fails closed 503); non-revoked valid entries remain locally cached for up to 30 s.

### KB ingestion failures

- OCR-routed document failed: check `ocr` `/ready` (needs `OCR_CAPABILITY_CONFIRMED=true` and successful warmup), `/v1/models`, container logs. Native-text formats (txt/csv/md/json/docx/xlsx/pptx) route directly without OCR unless `force_ocr`; empty/corrupt docs fail explicitly (422/VALIDATION_ERROR).
- Embedding failures: check `embd` `/ready`, model loaded/pinned dims, `INTERNAL_EMBED_TOKEN`, `EMBEDDING_BASE_URL`; dimension mismatch 422; TEI failure under `auto` falls back to ST sticky until restart; `EMBD_TEXT_BACKEND=tei` surfaces errors instead of fallback.
- KB dialog Create disabled: embedding registry empty/unservable or load error — ensure servable models exist (`is_active`, `status=active`, dimensions set); picker only allows servable models.
- Queued/stuck jobs: single durable worker owned by platform-workspace (`services/jobs/worker.py`) claims `kb_ingest_jobs` (with `next_attempt_at` retry backoff) and embedding migration rows; startup recovery runs on boot. Check `kb_ingest_jobs` status/error and worker logs. Qdrant unreachable fails closed; check from platform container.
- Agent/eval runs queued: single durable worker passes `agent-runs`/`eval-runs` execute them (startup recovery reclaims stale rows); HTTP 202 queued is truthful, check `agent_runs`/`eval_runs` status/last_error and worker logs. `POST /api/v1/tools/{id}/test-invoke` on approval-required tool returning 422 is expected (invoke from an agent run).
- Memory recall: vector recall requires indexed `memory_fact_embeddings` (worker pass `memory-embeddings`); unindexed facts use lexical fallback; Qdrant/embd failures fail closed/retry.

### Qdrant unavailable

KB ingest/retrieval/memory fail closed; live-qdrant tests skip when unreachable. Qdrant has no host port by design; check container health probe (`/readyz`), logs, volume space; restart and verify `GET http://qdrant:6333/collections` from platform container. Do not delete `qdrant_data` casually.

### Email not delivered

Without SMTP (`SMTP_HOST` empty) verification/reset emails are logged/appended to outbox; in `ENVIRONMENT=local`, even with SMTP configured, recipient is rerouted to `SMTP_FROM` sandbox address and masked logs. Under pytest, email is captured in memory and never sent. Check logs for masked recipient + kind; configure SMTP for non-local delivery. Google OAuth missing credentials returns config error; configure `GOOGLE_CLIENT_*`.

### Account deletion blocked / purge not running

Account deletion requires fresh confirmation; if user is sole root of an active org, transfer root or add member first (`_ensure_org_transfer`). Purge is deferred globally if any `hold_active` incident/legal hold exists (fail-closed). Check `purge_audit_log` for failed rows and scheduler logs.

### Frontend issues

- Auth/session errors: cookie/CSRF origin must be in `BACKEND_CORS_ORIGINS` (or localhost dev allowed origins); check `NEXT_PUBLIC_API_URL`, `BACKEND_URL` (all browser calls use `apiBase()` to platform `:8000`; `NEXT_PUBLIC_GATEWAY_URL` removed).
- Signup returns generic acceptance for duplicates/production: expected (anti-enumeration); check email/verification outbox.
- Active generation 404 noise fixed: API returns `200 null`; ensure both frontend/backend updated together.
- Analytics range label shows UTC explicitly; exports use UTC boundaries.
- Rebuild compose frontend after env `NEXT_PUBLIC_*` changes (build/dev-time inlined).

### Tests failing / isolated DB

Use distinct `TOLLMS_TEST_DB` and non-zero `VALKEY_DB` for parallel runners; suite recreates the named DB and flushes only its own Valkey DB. Live tests requiring external services/credentials skip with markers. `alembic check` must be green before/after migrations.

## Escalation bundle

When escalating, include: service health outputs, recent logs (redacting secrets), compose config validity, `alembic heads/current`, request IDs/trace ids, and exact reproduction steps. Never include `.env` contents, API keys, credentials, or prompt content.
