# Environment Variables Reference

`.env.example` is the authoritative, complete list of documented Compose-facing variables with defaults/comments. This page groups them for navigation and also documents code-level offline/tests-only flags that are intentionally not enabled in Compose (for example `PROVIDER_RUNTIME_ALLOW_EMBEDDED`). When in doubt read `.env.example`, source config, and [`../operations/configuration.md`](../operations/configuration.md). Never commit real values or `.env`.

## Projects and runtime

`PROJECT_NAME`, `PROJECT_DESCRIPTION`, `ENVIRONMENT` (`local|dev|test|staging|prod|production|prod*`), `DEBUG`, `LOG_LEVEL`.

## Ports and URLs

`FRONTEND_PORT` (host 3000), `BACKEND_PORT` (host 8000; platform-workspace), `GATEWAY_PORT` (8101 Rust edge), `RUNTIME_PORT` (8102 provider-runtime), `POSTGRES_PORT` (5432), `VALKEY_PORT` (6379); `NEXT_PUBLIC_API_URL` (all browser calls via `apiBase()`), `BACKEND_URL` (SSR), `BACKEND_CORS_ORIGINS`, `TRUSTED_PROXIES` (Python platform: extra proxy peers beyond loopback/private default; Rust gateway: **explicit-only** direct proxy IPs/CIDRs — unset trusts no peer, including loopback/private Compose bridge peers). `GATEWAY_FALLBACK_PORT`/`NEXT_PUBLIC_GATEWAY_URL`/`8103` removed.

## Inter-service and service identity

`INTERNAL_SERVICE_TOKEN` (32-byte hex; empty local-dev only unless split URLs set, then boot fails; malformed always fails boot), `PROVIDER_RUNTIME_BASE_URL` (required for platform boot/canonical client; Compose pins `http://provider-runtime:8000`), `PROVIDER_RUNTIME_ALLOW_EMBEDDED` (explicit offline/tests opt-in to the embedded canonical execution core when `PROVIDER_RUNTIME_BASE_URL` is unset; default false; missing URL without opt-in refuses platform boot and fails closed in the client; never enable in production), `PLATFORM_BASE_URL`, `WORKSPACE_BASE_URL` (canonical; `PLATFORM_WORKSPACE_BASE_URL` alias; platform Compose forces platform/workspace empty and pins runtime URL), `SPEND_SNAPSHOT_URL` (legacy Rust setting retained/validated; canonical accounting snapshot is used), `SERVICE_JWT_SECRET` (Rust edge; required at boot; sender cache keyed by service identity `sub`), `SERVICE_IDENTITY`, `BIND_ADDR`, `DEFAULT_DEADLINE_MS`, `EVALUATOR_TIMEOUT_MS`, `INTERNAL_TIMEOUT_MS`, `VALKEY_URL` (Rust override). Internal service-identity allowlists are compile-time constants; `INTERNAL_ALLOWED_SERVICES`/`PROVIDER_RUNTIME_ALLOWED_IDENTITIES` never widen or replace them (do not rely on them for configuration).

## Databases and storage

`POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_HOST`, `POSTGRES_PORT`; `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT_S`, `DB_POOL_RECYCLE_S`; `QDRANT_URL`; `STORAGE_DIR` (alias `LOCAL_STORAGE_PATH`), `MAX_UPLOAD_MB`; `VALKEY_HOST`, `VALKEY_PORT`, `VALKEY_PASSWORD`, `VALKEY_DB`, `CACHE_ENABLED`.

## Security/auth

`SECRET_KEY` (required), `JWT_SECRET` (required, independent), `JWT_ALGORITHM`, `ACCESS_TOKEN_MINUTES`, `REFRESH_TOKEN_DAYS`, `VERIFICATION_TOKEN_HOURS`, `VERIFICATION_RESEND_COOLDOWN_SECONDS`, `SESSION_ABSOLUTE_LIFETIME_DAYS`, `SESSION_IDLE_TIMEOUT_HOURS`, `SESSION_MAX_PER_USER`, `AUTH_RATE_LIMIT_ATTEMPTS`, `AUTH_RATE_LIMIT_WINDOW_SECONDS`, `LOGIN_MAX_ATTEMPTS`, `LOGIN_LOCKOUT_SECONDS`, `PASSWORD_RESET_TTL_MINUTES`, `PASSWORD_RESET_INVALIDATE_SESSIONS`, `CREDENTIAL_KEKS`, `CREDENTIAL_KEK_CURRENT`, `CREDENTIAL_KEK_PREVIOUS`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI`, `FRONTEND_URL`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM`, `SMTP_USE_TLS`, `GEOIP_DB_PATH`.

## Embeddings, OCR, guardrail, KB

`EMBEDDING_PROVIDER`, `EMBEDDING_BASE_URL` (alias `EMBD_URL`), `EMBEDDING_MODEL` (alias `EMBEDDING_PLATFORM_DEFAULT`), `INTERNAL_EMBED_TOKEN`, `EMBD_MODEL_ID`, `EMBD_MODEL_REVISION`, `EMBD_MODEL_CACHE`, `EMBD_DEVICE`, `EMBD_PRECISION`, `EMBD_MAX_BATCH_SIZE`, `EMBD_MAX_CONCURRENCY`, `EMBD_MAX_SEQUENCE_LENGTH`, `EMBD_NORMALIZE`, `EMBD_QUERY_PREFIX`, `EMBD_DOC_PREFIX`, `EMBD_AUTO_DOWNLOAD`, `EMBD_AUTO_LOAD`, `EMBD_ALLOWED_MODELS`, `EMBD_MIN_FREE_GB`, `EMBD_TEI_URL`, `EMBD_TEXT_BACKEND`, `EMBD_MODEL_DTYPE` (legacy), `HF_TOKEN`; `OCR_PROVIDER`, `OCR_BASE_URL` (alias `OCR_URL`), `INTERNAL_OCR_TOKEN`, `OCR_API_KEY`, `OCR_MAX_PAGES`, `OCR_ADAPTER_KIND`, `OCR_MODEL`, `OCR_MODEL_CACHE`, `OCR_CAPABILITY_CONFIRMED`, `OCR_CPU_THREADS`, `OCR_ENABLE_MKLDNN`; `LAYA_URL`, `LAYA_TIMEOUT_MS` (Laya service uses its own `LAYA_MODEL/DEVICE/...` defaults); `KB_MAX_DOC_CHARS`, `KB_MAX_DOC_BYTES`, `KB_MAX_CHUNK_CHARS`, `PDF_RASTER_DPI`, `PDF_RASTER_MAX_PAGES`, `PDF_RASTER_TIMEOUT_S`.

## Frontend branding

`NEXT_PUBLIC_APP_NAME`, `NEXT_PUBLIC_APP_DESCRIPTION` (reserved/external use); brand rules `docs/BRAND.md`.

## Static-site deploy

Landing (GitHub Pages) uses workflow-managed `BASE_PATH`; see `landing/README.md`.

## Related

- [`../operations/configuration.md`](../operations/configuration.md) — behavior, boot gates, wiring
- [`../operations/docker-and-services.md`](../operations/docker-and-services.md) — services/ports/volumes
- [`../development/CREDENTIAL_ROTATION.md`](../development/CREDENTIAL_ROTATION.md) — KEK rotation env usage
