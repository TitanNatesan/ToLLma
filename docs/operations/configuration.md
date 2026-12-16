# Configuration

`.env.example` is the documented source of truth for Compose environment variables and placeholders (never real secrets); code-level offline/tests-only flags not enabled in Compose (e.g. `PROVIDER_RUNTIME_ALLOW_EMBEDDED`) are documented below. Compose loads `.env` via shared `env_file` for most services (broad by design pending per-service scoping); `frontend` receives a scoped environment map; `laya` runs with image defaults and no `env_file`; `postgres` uses only `POSTGRES_*`; `gateway` pins upstream/service coordinates explicitly.

## Core variables (by group)

| Group | Variables / notes |
|---|---|
| Project/runtime | `PROJECT_NAME`, `PROJECT_DESCRIPTION`, `ENVIRONMENT` (`local`, `dev`, `test`, `staging`, `prod`, `production`, `prod*`), `DEBUG` (must be false in prod; `ensure_prod_debug_off`) |
| Frontend | `FRONTEND_PORT` (host publish only), `NEXT_PUBLIC_API_URL` (all browser calls including streaming/attachments/pickers via `apiBase()`), `BACKEND_URL` (SSR target, compose defaults `http://platform-workspace:8000`), `NEXT_PUBLIC_APP_NAME`, `NEXT_PUBLIC_APP_DESCRIPTION`; `NEXT_PUBLIC_GATEWAY_URL` removed |
| Host ports | `BACKEND_PORT` (platform-workspace `:8000`), `GATEWAY_PORT=8101` (Rust), `RUNTIME_PORT=8102` (provider-runtime), `FRONTEND_PORT=3000`, `POSTGRES_PORT=5432`, `VALKEY_PORT=6379`; all loopback-bound, container ports fixed (8000/3000/5432/6379); `GATEWAY_FALLBACK_PORT`/`8103` removed. |
| Inter-service | `INTERNAL_SERVICE_TOKEN` (32-byte hex; see fail-closed contract below), `PROVIDER_RUNTIME_BASE_URL` (required for platform boot/client; Compose pins `http://provider-runtime:8000`), `PROVIDER_RUNTIME_ALLOW_EMBEDDED` (explicit offline/tests opt-in when URL unset; default false; missing URL without opt-in refuses platform boot/client; never production), `PLATFORM_BASE_URL`, `WORKSPACE_BASE_URL` (canonical names; `PLATFORM_WORKSPACE_BASE_URL` alias fills either; legacy `S2/S3/S4_BASE_URL` dropped), `SPEND_SNAPSHOT_URL` (legacy Rust setting retained/validated; compose pins `http://platform-workspace:8000/internal/v1/spend-snapshot`; production spend reads use canonical `/internal/v1/accounting/snapshot` on the platform base) |
| Service identity | `SERVICE_JWT_SECRET` (Rust edge only, distinct from `JWT_SECRET`, required at gateway boot; fail-closed; sender JWT cache ≤30 s keyed by service identity `sub`), `SERVICE_IDENTITY` (default `gateway/{version}`); route allowlists are compile-time constants — `INTERNAL_ALLOWED_SERVICES`/`PROVIDER_RUNTIME_ALLOWED_IDENTITIES` never widen or replace them |
| Rust gateway knobs | `BIND_ADDR` default `0.0.0.0:8000`, `DEFAULT_DEADLINE_MS=120000`, `EVALUATOR_TIMEOUT_MS=5000`, `INTERNAL_TIMEOUT_MS` default 50000, `TRUSTED_PROXIES` (explicit-only direct proxy IPs/CIDRs for forwarding-header trust on Rust; unset = no peer trusted incl. loopback/private), `VALKEY_URL` override, `CACHE_ENABLED` |
| Postgres | `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_HOST=postgres`, `POSTGRES_PORT=5432`; pool tuning `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT_S`, `DB_POOL_RECYCLE_S` |
| CORS/HTTP | `BACKEND_CORS_ORIGINS` (browser origins; local extras auto-added only when `ENVIRONMENT=local`), `TRUSTED_PROXIES` (Python platform: IPs/CIDRs beyond implicit loopback/private direct-peer trust; Rust gateway: explicit-only direct proxy IPs/CIDRs — loopback/private untrusted unless listed, unset = no peer trusted) |
| Storage | `STORAGE_DIR` (legacy alias `LOCAL_STORAGE_PATH`), `MAX_UPLOAD_MB=25` |
| Valkey | `VALKEY_HOST=valkey`, `VALKEY_PORT=6379`, `VALKEY_PASSWORD`, `VALKEY_DB=0`, `CACHE_ENABLED=true`; sessions require Valkey |
| Auth/security | `SECRET_KEY` (required; KEK v1 source), `JWT_SECRET` (required, independent; no fallback), `JWT_ALGORITHM=HS256`, `ACCESS_TOKEN_MINUTES=15`, `REFRESH_TOKEN_DAYS=30`, `VERIFICATION_TOKEN_HOURS=24`, `VERIFICATION_RESEND_COOLDOWN_SECONDS=60`, `SESSION_ABSOLUTE_LIFETIME_DAYS=90`, `SESSION_IDLE_TIMEOUT_HOURS=8`, `SESSION_MAX_PER_USER=10`, `AUTH_RATE_LIMIT_ATTEMPTS=60`, `AUTH_RATE_LIMIT_WINDOW_SECONDS=60`, `LOGIN_MAX_ATTEMPTS=5`, `LOGIN_LOCKOUT_SECONDS=900`, `PASSWORD_RESET_TTL_MINUTES=60`, `PASSWORD_RESET_INVALIDATE_SESSIONS=true` |
| Credential KEK | `CREDENTIAL_KEKS` JSON `{kid: secret}` for non-v1 KEKs, `CREDENTIAL_KEK_CURRENT` (default v1), `CREDENTIAL_KEK_PREVIOUS` (decrypt fallback during rotation); rotation runbook [`../development/CREDENTIAL_ROTATION.md`](../development/CREDENTIAL_ROTATION.md) |
| OAuth/email | `GOOGLE_CLIENT_ID/SECRET`, `GOOGLE_REDIRECT_URI`, `FRONTEND_URL`, `SMTP_HOST`, `SMTP_PORT=587`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM`, `SMTP_USE_TLS=true` |
| Qdrant | `QDRANT_URL=http://qdrant:6333` |
| Embeddings (`embd`) | `EMBEDDING_PROVIDER=internal`, `EMBEDDING_BASE_URL=http://embd:8002` (alias `EMBD_URL`), `EMBEDDING_MODEL=baai-bge-small-en-v1.5` (alias `EMBEDDING_PLATFORM_DEFAULT`), `EMBD_MODEL_ID=BAAI/bge-small-en-v1.5`, `EMBD_MODEL_REVISION` pinned sha, `EMBD_MODEL_CACHE=/models`, `EMBD_DEVICE=auto|cpu`, `EMBD_PRECISION=float32|bf16`, `EMBD_MAX_BATCH_SIZE=32`, `EMBD_MAX_CONCURRENCY=2`, `EMBD_MAX_SEQUENCE_LENGTH`, `EMBD_NORMALIZE=true`, `EMBD_QUERY_PREFIX`, `EMBD_DOC_PREFIX`, `EMBD_AUTO_DOWNLOAD/LOAD=true`, `EMBD_ALLOWED_MODELS`, `EMBD_MIN_FREE_GB=5`, `EMBD_TEI_URL=http://tei:80`, `EMBD_TEXT_BACKEND=auto|st|tei`, `HF_TOKEN`, `INTERNAL_EMBED_TOKEN` (shared secret backend↔embd; empty → data routes 401) |
| OCR | `OCR_PROVIDER=internal`, `OCR_BASE_URL=http://ocr:8003` (alias `OCR_URL`), `OCR_ADAPTER_KIND=local|qwen-vl-ocr`, `OCR_MODEL=pp-ocrv5-mobile`, `OCR_MODEL_CACHE=/models`, `OCR_API_KEY` (legacy third-party only), `OCR_MAX_PAGES=50`, `OCR_CPU_THREADS` (compose pins 2), `OCR_CAPABILITY_CONFIRMED=false` (operator gate), `INTERNAL_OCR_TOKEN` |
| Laya | `LAYA_URL=http://laya:8001`, `LAYA_TIMEOUT_MS=5000` (service itself: `LAYA_MODEL`, `LAYA_DEVICE`, thresholds; no shared env_file) |
| KB/PDF | `KB_MAX_DOC_CHARS=500000`, `KB_MAX_DOC_BYTES=104857600`, `KB_MAX_CHUNK_CHARS=8000`, `PDF_RASTER_DPI=150`, `PDF_RASTER_MAX_PAGES=50`, `PDF_RASTER_TIMEOUT_S=30.0` |
| Logging | `LOG_LEVEL=INFO` (DEBUG/INFO/WARNING/ERROR/CRITICAL); optional `GEOIP_DB_PATH` (unset → geo NULL) |

## Boot gates and fail-closed behavior

- Required Python Settings fields: `SECRET_KEY`, `JWT_SECRET`, `POSTGRES_*` (missing/invalid prints actionable configuration error naming variables).
- `ensure_prod_secrets`: in `ENVIRONMENT=prod*`, refuses boot if `JWT_SECRET` blank or `SECRET_KEY`/`JWT_SECRET` contain placeholder markers.
- `ensure_internal_service_token`: refuses boot when `ENVIRONMENT=prod*` or any split base URL (`PROVIDER_RUNTIME_BASE_URL`/`PLATFORM_BASE_URL`/`WORKSPACE_BASE_URL`) is set and token is empty or malformed (set-but-malformed token refused in every env). Empty token with no split URLs is allowed local-dev only; internal routes return 503 per request when unconfigured.
- `ensure_prod_debug_off`: refuses `DEBUG=true` in prod.
- `ensure_provider_runtime_configured`: platform boot refuses when `PROVIDER_RUNTIME_BASE_URL` is unset unless explicit `PROVIDER_RUNTIME_ALLOW_EMBEDDED=true` is set (offline/tests only); the canonical `provider_runtime` client likewise fails closed with `ConfigurationError` when both URL and opt-in are absent. Compose pins the runtime URL.
- Internal service-identity allowlists are compile-time constants; `INTERNAL_ALLOWED_SERVICES` and `PROVIDER_RUNTIME_ALLOWED_IDENTITIES` are ignored and never widen or replace them.
- Rust gateway: unknown environment refuses boot; `SERVICE_JWT_SECRET` required always; prod placeholder/blank `SERVICE_JWT_SECRET`/`INTERNAL_SERVICE_TOKEN` refuse boot; startup probes required downstreams (Valkey + provider-runtime invoke + platform broker/catalog) before binding; legacy `SPEND_SNAPSHOT_URL` malformed warns; spend reads use canonical accounting snapshot.
- Token/secret generation: `python3 -c "import secrets; print(secrets.token_hex(32))"` for `INTERNAL_SERVICE_TOKEN` / `SERVICE_JWT_SECRET`; secrets stay gitignored/out of commits (`.env` must never be tracked).

## Inter-service wiring map

- `gateway` compose env pins `PLATFORM_BASE_URL`/`WORKSPACE_BASE_URL` = `http://platform-workspace:8000`, `PROVIDER_RUNTIME_BASE_URL` = `http://provider-runtime:8000`, legacy `SPEND_SNAPSHOT_URL` = spend-snapshot URL, `VALKEY_HOST=valkey`, `VALKEY_PORT=6379`.
- `provider-runtime` pins `PLATFORM_BASE_URL` default `http://platform-workspace:8000` for credential resolve/redeem; requires internal token; depends only on Valkey healthy and is on `edge`+`app-data` (no ml).
- `platform-workspace` pins `PROVIDER_RUNTIME_BASE_URL=http://provider-runtime:8000` for canonical provider execution and explicitly sets `PLATFORM_BASE_URL=""`, `WORKSPACE_BASE_URL=""`, `PLATFORM_WORKSPACE_BASE_URL=""` to defeat shared `.env` self-HTTP deadlock (same-process fallbacks stay active for platform/workspace seams). Outside Compose, platform boot requires `PROVIDER_RUNTIME_BASE_URL` or explicit `PROVIDER_RUNTIME_ALLOW_EMBEDDED=true` (tests/offline only).
- Sidecar config is independent: `embd`/`ocr` are internal-only with their own tokens/caches; TEI is reached only by embd (`EMBD_TEI_URL`), never a backend contract; `laya` runs with image defaults and no env_file.

## Environment operational notes

- `ENVIRONMENT=prod*` is a configuration posture (boot gates/prod headers), not a deployed production environment. There is no staging/prod compose overlay.
- `DEBUG=true` default is local-dev only; prod release checklist requires false.
- `CACHE_ENABLED=false` disables cache usage (ValKey bypass) but sessions still require Valkey; Rust edge readiness treats disabled cache as satisfied.
- No `x-observability` anchor/collector exists; logs are JSON-file 10m × 3.
- Changing host ports requires updating browser URLs (`NEXT_PUBLIC_API_URL`, Playwright baseURL) accordingly; container ports are fixed. `POSTGRES_PORT`/`VALKEY_PORT`/`FRONTEND_PORT` have no compose fallback and must be set in env.
- `.env.example` documents deprecated aliases (`EMBD_URL`, `OCR_URL`, `LOCAL_STORAGE_PATH`, `EMBEDDING_PLATFORM_DEFAULT`); canonical names preferred. Legacy `S2/S3/S4_BASE_URL`, `GATEWAY_FALLBACK_PORT`, `NEXT_PUBLIC_GATEWAY_URL` are retired.
- `EMBEDDING_PROVIDER`/`OCR_PROVIDER` accept internal-only validated values; external BYOK embeddings are configured via embedding registry rows (provider/credential ref) and execute through runtime canonical embeddings.

See also `.env.example` (authoritative complete list), [`../reference/environment-variables.md`](../reference/environment-variables.md) (grouped reference), and [`../operations/docker-and-services.md`](docker-and-services.md).
