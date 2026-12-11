# Environment Configuration

> **Status: CURRENT STATE.** `.env.example` is the documented source of truth
> (`.env.example:1`), loaded into services through the shared `env_file: [ .env ]` model
> (`docker-compose.yml:6,25,73,83,127,156,189,246,320,387`; broad by design pending
> per-service scoping, `.env.example:1-4`). This document inventories the groups, then lists
> variables that are read in code but missing from `.env.example`, then the prod-only boot
> gates. **Never read or commit real `.env` values**; names and placeholders only.
> Claims cite `file:line`; unverifiable items are **UNKNOWN**.

Legend: **Req** = Required (boot fails or core function fails without it) · Optional ·
Unused. **Secret** = must never be committed or logged.

## 1. `.env.example` groups

### PROJECT (`.env.example:5-18`)

| Variable | Purpose | Consumer | Req | Secret |
|---|---|---|---|---|
| `PROJECT_NAME`, `PROJECT_DESCRIPTION` | Display metadata | backend (`backend/src/tollms/core/config.py:62-63`); rust reads `PROJECT_NAME` only (`rust/gateway/src/config.rs:74`) | Optional (defaults) | No |
| `ENVIRONMENT` | Environment name; `prod*` enables fail-closed gates | backend (`config.py:64,333-339,392`), rust (`config.rs:75`) | Optional (default `local`) | No |
| `DEBUG` | Verbose/debug behavior; independent of `ENVIRONMENT` | backend (`config.py:65`; passed to app `backend/src/tollms/main.py:115`) | Optional | No |

Only the `prod*` prefix has code behavior; `DEBUG` has no prod guard in code (release
checklist requires `DEBUG=false`, `docs/security/devsecops/RELEASE_CHECKLIST.md:9`).

### FRONTEND (`.env.example:20-38`)

| Variable | Purpose | Consumer | Req | Secret |
|---|---|---|---|---|
| `FRONTEND_HOST` | Reserved; no code reads it | — | Unused (`.env.example:24-25`) | No |
| `FRONTEND_PORT` | Host-publish port of compose frontend (container listens 3000) | compose (`docker-compose.yml:391`) | Required for compose interpolation (no `:-` default); only meaningful with the `monolith` profile | No |
| `NEXT_PUBLIC_APP_NAME`, `NEXT_PUBLIC_APP_DESCRIPTION` | Reserved/external branding | frontend (`.env.example:30-33`) | Optional | No |
| `NEXT_PUBLIC_API_URL` | Browser → backend URL (build-time inlined; rebuild to change) | frontend browser code (`README.md:108`) | Required for the UI | No |
| `BACKEND_URL` | Container → container SSR URL; must pair with the running profile | compose frontend (`docker-compose.yml:388-390`) | Required for compose frontend | No |

### BACKEND / ports (`.env.example:40-71`)

| Variable | Purpose | Consumer | Req | Secret |
|---|---|---|---|---|
| `BACKEND_HOST` | Reserved; uvicorn binds 0.0.0.0 fixed | — | Unused (`.env.example:44-46`) | No |
| `BACKEND_PORT` | Host-publish port; **shared** by `backend` and `platform-workspace` | compose (`docker-compose.yml:29,193`) | Required (compose `${BACKEND_PORT}`, default 8000 in split services) | No |
| `GATEWAY_PORT` | Host port of `gateway-python-legacy` (default 8101) | compose (`docker-compose.yml:87`) | Optional (default) | No |
| `RUNTIME_PORT` | Host port of `provider-runtime` (default 8102) | compose (`docker-compose.yml:160`) | Optional (default) | No |
| `RUST_GATEWAY_PORT` | Host port of shadow `gateway-rs` (default 8103) | compose (`docker-compose.yml:130`) | Optional (default) | No |
| `BIND_ADDR` | Rust edge listen socket (default `0.0.0.0:8000`) | rust (`config.rs:76`) | Optional (commented) | No |
| `SERVICE_IDENTITY` | Rust service identity (default `gateway/{version}`) | rust (`config.rs:77`) | Optional (commented) | No |
| `DEFAULT_DEADLINE_MS` | Rust default edge deadline (default 120000) | rust (`config.rs:85`) | Optional (commented) | No |
| `EVALUATOR_TIMEOUT_MS` | Rust evaluator budget (default 5000) | rust (`config.rs:87`) | Optional (commented) | No |

Changing `BACKEND_PORT` requires updating `NEXT_PUBLIC_API_URL` manually
(`.env.example:48`). Container port 8000 is fixed.

### Inter-service wiring and core secrets (`.env.example:73-120`)

| Variable | Purpose | Consumer | Req | Secret |
|---|---|---|---|---|
| `INTERNAL_SERVICE_TOKEN` | Shared Bearer for `/internal/v1/*` between gateway/runtime/platform and the Rust edge | backend (`config.py:128-132`), rust (`config.rs:88`), compose (`docker-compose.yml:92,165,198`) | Required when `ENVIRONMENT=prod*` or any inter-service base URL is set; otherwise per-request 503 (`config.py:320-354`) | **Yes** |
| `PROVIDER_RUNTIME_BASE_URL` | Canonical S2 URL (`http://provider-runtime:8000`) | backend + rust (`config.py:137-140`; `config.rs:82`) | Optional (empty = same-process fallback) | No |
| `PLATFORM_BASE_URL` | Canonical S3 URL (`http://platform-workspace:8000`) | backend + rust (`config.py:141-145`; `config.rs:83`) | Optional (unset deliberately in platform-workspace, `docker-compose.yml:197-205`) | No |
| `WORKSPACE_BASE_URL` | Canonical S4 URL (same host as platform) | backend + rust (`config.py:146-150`; `config.rs:84`) | Optional | No |
| `PLATFORM_WORKSPACE_BASE_URL` | Shared alias filling either platform/workspace field when the specific var is unset | backend (`config.py:143-149`) | Optional | No |
| `API_V1_PREFIX` | REST prefix (default `/api/v1`) | backend (`config.py:70`) | Optional | No |
| `SECRET_KEY` | Fernet base / KEK `v1` derivation | backend crypto (`config.py:73`; `docs/development/CREDENTIAL_ROTATION.md:9-16`) | **Required** (no default); placeholder refused in prod (`config.py:357-407`) | **Yes** |
| `CREDENTIAL_KEKS`, `CREDENTIAL_KEK_CURRENT`, `CREDENTIAL_KEK_PREVIOUS` | Versioned credential-encryption KEK registry | backend crypto (`config.py` consumers; `docs/development/CREDENTIAL_ROTATION.md:18-24`) | Optional (default `v1` from `SECRET_KEY`) | **Yes** |
| `GEOIP_DB_PATH` | GeoIP enrichment of gateway API logs | backend gateway logging (`.env.example:118-120`) | Optional (unset = NULL geo fields) | No |

### POSTGRES (`.env.example:122-132`)

| Variable | Purpose | Consumer | Req | Secret |
|---|---|---|---|---|
| `POSTGRES_DB`, `POSTGRES_USER` | Database name / role | postgres container (`docker-compose.yml:8-9`), backend (`config.py:156-157`) | **Required** (no defaults) | No |
| `POSTGRES_PASSWORD` | DB password | postgres container, backend (`config.py:158`) | **Required** | **Yes** |
| `POSTGRES_HOST`, `POSTGRES_PORT` | DB address (`postgres:5432` in compose) | backend (`config.py:159-160`), compose (`docker-compose.yml:11`) | **Required** | No |

### CORS (`.env.example:134-138`)

| Variable | Purpose | Consumer | Req | Secret |
|---|---|---|---|---|
| `BACKEND_CORS_ORIGINS` | Allowed browser origins (comma-separated) | backend (`config.py:153`) | Optional (default `http://localhost:3000`); prod must be the real domain (`RELEASE_CHECKLIST.md:9`) | No |

### STORAGE (`.env.example:140-148`)

| Variable | Purpose | Consumer | Req | Secret |
|---|---|---|---|---|
| `STORAGE_DIR` | Upload/attachment root (preferred knob; `LOCAL_STORAGE_PATH` remains an alias) | backend (`config.py:169-175`) | Optional (default `storage/uploads`) | No |
| `MAX_UPLOAD_MB` | Upload size cap in MB | backend (`config.py:175`) | Optional (default 25) | No |

### VALKEY (`.env.example:150-163`)

| Variable | Purpose | Consumer | Req | Secret |
|---|---|---|---|---|
| `VALKEY_HOST`, `VALKEY_PORT`, `VALKEY_DB` | Cache/session/limits/reservations address | backend (`config.py:162-166`), rust (`config.rs:61-71`) | Optional (code defaults localhost:6379/0; compose sets `valkey`) | No |
| `VALKEY_PASSWORD` | Valkey AUTH | backend + rust (`config.py:165`; `config.rs:65`) | Optional (empty today) | **Yes** if set |
| `VALKEY_URL` | Composite Rust-only override of host/port/db/password | rust (`config.rs:61-71`) | Optional (commented) | May embed password → **Yes** if used |
| `CACHE_ENABLED` | Cache feature flag | backend (`config.py:167`), rust (`config.rs:79-81`) | Optional (default true) | No |

Note the boolean parsing differs: Python bool vs Rust `!= "0"` case-insensitive
(`docs/quality/audit/TOLLMA_COMPREHENSIVE_CODEBASE_AUDIT.md:259-260`); `CACHE_ENABLED=false`
is safe in both, other spellings may disagree.

### LAYA (`.env.example:165-170`)

| Variable | Purpose | Consumer | Req | Secret |
|---|---|---|---|---|
| `LAYA_URL` | Guardrail evaluator URL (must be non-empty http(s)) | backend (`config.py:177-189`) | Optional (default `http://laya:8001`) | No |
| `LAYA_TIMEOUT_MS` | Backend→Laya timeout budget | backend (`config.py:179`) | Optional (default 5000) | No |

The Laya service's own knobs are documented in §2 and cannot be passed through `.env` as the
compose service has no `env_file`/`environment` block (`docker-compose.yml:348-364`).

### LOGGING (`.env.example:172-176`)

| Variable | Purpose | Consumer | Req | Secret |
|---|---|---|---|---|
| `LOG_LEVEL` | One of DEBUG, INFO, WARNING, ERROR, CRITICAL | backend + rust (`config.rs:89`) | Optional (default INFO) | No |

### AUTH (`.env.example:178-233`)

| Variable | Purpose | Consumer | Req | Secret |
|---|---|---|---|---|
| `JWT_SECRET` | User-session signing key (distinct from service JWT) | backend (`config.py:75-77`) | **Required present**; empty legal only outside prod (`config.py:379-407`) | **Yes** |
| `JWT_ALGORITHM` | Only `HS256` supported | backend (`config.py:78`) | Optional | No |
| `ACCESS_TOKEN_MINUTES`, `REFRESH_TOKEN_DAYS`, `VERIFICATION_TOKEN_HOURS`, `VERIFICATION_RESEND_COOLDOWN_SECONDS` | Token lifetimes / resend cooldown | backend (`config.py:79-90`) | Optional | No |
| `SERVICE_JWT_SECRET` | Rust-gateway service-identity secret; **never** reuse `JWT_SECRET` | rust (`rust/gateway/src/main.rs:24-29`; `service_auth.rs:14-19`) | Required to boot `gateway-rs` | **Yes** |
| `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI` | Google OAuth (empty = 503 on `/auth/google/*`) | backend (`config.py:96-99`) | Optional | Client secret **Yes** |
| `FRONTEND_URL` | Email links / redirects | backend (`config.py:100`) | Optional | No |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM`, `SMTP_USE_TLS` | Transactional email; empty host = dev outbox | backend (`config.py:102-108`; `docs/OPERATIONS.md:36-43`) | Optional | Password **Yes** |
| `AUTH_RATE_LIMIT_ATTEMPTS`, `AUTH_RATE_LIMIT_WINDOW_SECONDS`, `LOGIN_MAX_ATTEMPTS`, `LOGIN_LOCKOUT_SECONDS` | Abuse protection (Valkey fixed-window) | backend (`config.py:114-121`) | Optional | No |
| `SESSION_ABSOLUTE_LIFETIME_DAYS`, `SESSION_IDLE_TIMEOUT_HOURS`, `SESSION_MAX_PER_USER` | Session hardening | backend (`config.py:82-88`) | Optional | No |
| `PASSWORD_RESET_TTL_MINUTES`, `PASSWORD_RESET_INVALIDATE_SESSIONS` | Password reset | backend (`config.py:109-112`) | Optional | No |
| `TRUSTED_PROXIES` | Extra trusted `X-Forwarded-For` peers (IPs/CIDRs) | backend (`config.py:123-126`) | Optional (commented); **required behind a proxy** | No |

### QDRANT (`.env.example:235-239`)

| Variable | Purpose | Consumer | Req | Secret |
|---|---|---|---|---|
| `QDRANT_URL` | Vector store URL (default `http://qdrant:6333`) | backend (`QDRANT_URL` consumer) | Optional | No |

### EMBD (`.env.example:241-323`)

| Variable | Purpose | Consumer | Req | Secret |
|---|---|---|---|---|
| `EMBEDDING_PROVIDER`, `EMBEDDING_BASE_URL`, `EMBEDDING_MODEL`, `EMBEDDING_PLATFORM_DEFAULT` | Backend RAG wiring (`internal` = local embd only) | backend (`.env.example:245-253`) | Optional | No |
| `EMBD_URL` | Deprecated alias of `EMBEDDING_BASE_URL` | backend (`.env.example:266-267`) | Optional (commented) | No |
| `INTERNAL_EMBED_TOKEN` | Backend ↔ embd Bearer; empty = embd data routes 401 | backend + embd (`embd/src/embd/api/router.py:53-66`) | Required for RAG | **Yes** |
| `EMBD_MODEL_ID`, `EMBD_MODEL_REVISION` | Active embedding model + pinned commit | embd (`embd/src/embd/engine/config.py:92-98`) | Optional (catalog defaults) | No |
| `EMBD_MODEL_CACHE` | Model cache path (compose volume `/models`) | embd (`embd/src/embd/engine/config.py:136`; `docker-compose.yml:278`) | Optional | No |
| `EMBD_DEVICE`, `EMBD_PRECISION`, `EMBD_MAX_BATCH_SIZE`, `EMBD_MAX_CONCURRENCY`, `EMBD_MAX_SEQUENCE_LENGTH`, `EMBD_NORMALIZE`, `EMBD_QUERY_PREFIX`, `EMBD_DOC_PREFIX`, `EMBD_AUTO_DOWNLOAD`, `EMBD_AUTO_LOAD`, `EMBD_ALLOWED_MODELS`, `EMBD_MIN_FREE_GB` | Runtime/admission/validation knobs | embd (`embd/src/embd/engine/config.py:86-166`) | Optional | No |
| `EMBD_TEI_URL`, `EMBD_TEXT_BACKEND` | TEI sidecar routing | embd (`embd/src/embd/engine/config.py:151-158`) | Optional | No |
| `EMBD_MODEL_DTYPE` | Legacy Qwen-adapter dtype (commented) | embd (`embd/src/embd/engine/adapters.py:132`) | Optional | No |
| `HF_TOKEN` | Hugging Face download token for gated models | embd (`.env.example:321-323`) | Optional (required only for gated models) | **Yes** |

### OCR (`.env.example:325-344`)

| Variable | Purpose | Consumer | Req | Secret |
|---|---|---|---|---|
| `OCR_PROVIDER`, `OCR_BASE_URL` | Backend OCR wiring (`internal` = local ocr) | backend (`.env.example:261-262`) | Optional | No |
| `OCR_URL` | Deprecated alias of `OCR_BASE_URL` | backend (`.env.example:329-330`) | Optional (commented) | No |
| `INTERNAL_OCR_TOKEN` | Backend ↔ ocr Bearer; empty = ocr data routes 401 | backend + ocr (`ocr/Dockerfile:24-25`) | Required for OCR | **Yes** |
| `OCR_API_KEY` | Third-party OCR adapter key | ocr (`.env.example:332`) | Optional | **Yes** if set |
| `OCR_MAX_PAGES` | Page cap | ocr (`.env.example:333`) | Optional | No |
| `OCR_ADAPTER_KIND` | `local` (PaddleOCR) or explicit third-party | ocr (`.env.example:334-336`) | Optional | No |
| `OCR_MODEL` | Pinned local model bundle id | ocr (`.env.example:337-338`) | Optional | No |
| `OCR_MODEL_CACHE` | Model cache path (compose volume `/models`) | ocr (`docker-compose.yml:334`; `ocr/Dockerfile:6`) | Optional | No |
| `OCR_CAPABILITY_CONFIRMED` | Operator gate: `/ready` stays 503 until true | ocr (`.env.example:342-344`) | Required for OCR readiness | No |

### KB (`.env.example:346-361`)

| Variable | Purpose | Consumer | Req | Secret |
|---|---|---|---|---|
| `KB_MAX_DOC_CHARS`, `KB_MAX_DOC_BYTES`, `KB_MAX_CHUNK_CHARS` | Ingestion limits | backend KB ingest (`.env.example:350-355`) | Optional | No |
| `PDF_RASTER_DPI`, `PDF_RASTER_MAX_PAGES`, `PDF_RASTER_TIMEOUT_S` | PDF rasterization | backend KB ingest (`.env.example:356-361`) | Optional | No |

## 2. Read in code but missing from `.env.example`

| Variable | Read at | Consumer | Default / behavior | Notes |
|---|---|---|---|---|
| `SPEND_SNAPSHOT_URL` | `rust/gateway/src/main.rs:36`; `rust/gateway/src/live.rs:51-60,140-153` | rust gateway | Unset → Valkey lifetime-counter fallback with a loud WARN | Documented in `docs/development/RUST_CUTOVER.md:35` as optional; set at cutover |
| `INTERNAL_TIMEOUT_MS` | `rust/gateway/src/config.rs:86` | rust gateway | 50000 ms (`config.rs:44`) | Internal-call timeout, clamped by request deadline |
| `LAYA_MODEL` | `laya/config.py:41` | laya | `typed-decisions` | |
| `LAYA_DEVICE` | `laya/config.py:42` | laya | `cpu` | |
| `LAYA_MAX_CONCURRENT` | `laya/config.py:43` | laya | 4 | |
| `LAYA_INFERENCE_TIMEOUT` | `laya/config.py:44-45` | laya | 25.0 s | |
| `LAYA_MAX_TEXT_CHARS` | `laya/config.py:46-47` | laya | 64 KiB | |
| `LAYA_MATCH_THRESHOLD` | `laya/config.py:53-54` | laya | 0.4 | Calibrated threshold |
| `LAYA_BLOCK_THRESHOLD` | `laya/config.py:55-56` | laya | 0.7 | |
| `LAYA_ACTION_BLOCK_MIN_CONF` | `laya/config.py:59-60` | laya | 0.5 | |
| `LAYA_THREADS` | `laya/config.py:61-67` | laya | `min(4, cpus)` | Measured: 4 threads beats 16 |
| `OCR_ENABLE_MKLDNN` | `ocr/src/ocr/engine/adapters.py:436-437` | ocr | `false` (`!= "true"` disables) | oneDNN lacks kernels for some PP-OCRv5 ops |
| `OCR_CPU_THREADS` | `ocr/src/ocr/engine/adapters.py:438-439` | ocr | `4`; compose sets `2` (`docker-compose.yml:337`) | Measured best: 2 |
| `TOLLMS_KB_STORE` | `backend/src/tollms/api/kb/purge.py:47-50` | platform-workspace | `tempfile.gettempdir()/tollms-kb` (i.e. `/tmp/tollms-kb` in the container) | No volume mounts it → object bytes are lost on container recreate unless set to a persistent path. Set it and back it up (`BACKUP_AND_RECOVERY.md`) |

The `LAYA_*` service knobs cannot be set through `.env` today because the compose `laya`
service has no `env_file`/`environment` block (`docker-compose.yml:348-364`; also
`docs/quality/audit/TOLLMA_COMPREHENSIVE_CODEBASE_AUDIT.md:264-265`).

## 3. Prod-only gates

These are the only behaviors keyed off `ENVIRONMENT=prod*` or secret presence:

1. **`ensure_prod_secrets`** (`backend/src/tollms/core/config.py:379-407`)
   - Refuses boot when `JWT_SECRET` is blank/placeholder, or `SECRET_KEY` is
     blank/placeholder. Placeholder markers: `changeme`, `change-me`, `change-in-prod`,
     `placeholder` (`config.py:357-367`).
   - Wired in: monolith `backend/src/tollms/main.py:105`; platform
     `backend/apps/platform_app/main.py:135`; gateway `backend/apps/gateway_app/main.py:96`;
     runtime `backend/apps/runtime_app/main.py:42`.
   - Tests: `backend/tests/test_prod_secret_gate.py`.
2. **`ensure_internal_service_token`** (`config.py:320-354`)
   - Refuses boot when `ENVIRONMENT=prod*` **or** any inter-service base URL is set, and
     `INTERNAL_SERVICE_TOKEN` is missing. Non-prod with no URLs: warns and lets internal
     routes return 503 per request.
3. **Rust service identity** (`rust/gateway/src/main.rs:24-29`)
   - `gateway-rs` always refuses to start without `SERVICE_JWT_SECRET` (not prod-gated,
   but only relevant when the Rust gateway runs).
4. **`DEBUG`**: no code gate; `DEBUG=false` is a release-checklist requirement
   (`docs/security/devsecops/RELEASE_CHECKLIST.md:9`).

## 4. Never-commit rule

- `.env` is git-ignored and must never be committed. The release gate is
  `git ls-files | grep -x .env` → empty
  (`docs/security/devsecops/RELEASE_CHECKLIST.md:8`).
- `.env.example` carries placeholders only (e.g.
  `SECRET_KEY=local-dev-secret-key-change-in-prod-32chars!!`, `.env.example:105`);
  these are refused in prod by `ensure_prod_secrets` and must never be reused as real
  values.
- Logs must not contain tokens or URLs with secrets; email addresses are masked
  (`docs/OPERATIONS.md:44-46`).
- Generate real values with `python3 -c "import secrets; print(secrets.token_hex(32))"`
  (`docs/development/MICROSERVICE_DEVELOPMENT.md:150-153`).

## 5. Open items

- **UNKNOWN:** whether any deployment currently sets `TOLLMS_KB_STORE`, `SPEND_SNAPSHOT_URL`,
  or the `LAYA_*` knobs (`.env` values are out of scope for this document).
- `VALKEY_URL`, `SERVICE_JWT_SECRET`, and the Rust tuning knobs are documented only as
  commented examples (`.env.example:62-71,158-160,193-199`).
