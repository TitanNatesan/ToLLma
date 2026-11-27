# BACKEND DEPENDENCY & INTEGRATION INVENTORY (code-evidenced)

## 1. INTERNAL DEPENDENCY GRAPH (who imports whom — direction matters)

```
main/platform/gateway_app
 └─ api.*.router ─┬─ core.(config|exceptions|dependencies|security|rate_limit|crypto)
                  ├─ services.gateway.{key_policy|limits|costing|dispatch|factory|model_resolution|translators|unified|caching|attachments|api_logs} (pipeline)
                  ├─ services.{generation|reliability.*|budgets.*|api_keys|outbox.*|routing|tracing|prompt_logging|analytics|admin|search|request_logs}
                  ├─ services.kb.* / agents.* / tools.* / evals.* / guardrails.* / embeddings / ocr / model_repository / secrets
                  └─ models.* + db.session + services.cache
runtime_app.routers ── services.gateway.{dispatch|adapters} + reliability.breaker (NO db, NO schedulers)
rust/s1-gateway ── NO python imports; parity by port (limits/idempotency/costing/guardrails/translate/s2/store/breaker)
```

Key hubs (highest fan-in): `services.gateway.dispatch.call_endpoint:19` (S2 invoke + generation),
`services.cache.manager.get_manager:227` (every domain), `core.exceptions` (every router),
`model_resolution` (every chat path), `outbox.append_best_effort:75` (every write path).
Forbidden directions (verified absent): routers never import each other; services never import routers;
`runtime_app` never imports `db.session` (except credentials temp); Rust imports nothing Python.

## 2. EXTERNAL DEPENDENCIES (Python `backend/pyproject.toml` + `uv.lock`; Rust `Cargo.*`; sidecars reqs)

Python runtime (observed imports): fastapi, uvicorn, sqlalchemy, alembic, pydantic, httpx, redis/valkey-client,
jose/jwt, passlib/argon2, apscheduler (`jobs/scheduler.py`), qdrant-client, boto3 (bedrock adapter),
anthropic/openai/google-genai SDKs (adapters), slowapi-style custom limiter (`core/rate_limit.py`), smtp
(`email/service.py`). Infra: postgres:17, valkey:8 (pinned sha), qdrant:v1.12.4, python base images for
embd/ocr/laya (torch/PaddleOCR). Rust (`Cargo.lock`): axum, tokio, reqwest, redis/valkey client, serde,
jsonwebtoken (service_auth), chrono, tracing. No new deps proposed — ladder rung 5 satisfied by installed set.

## 3. PROVIDER ADAPTER MATRIX (`services/gateway/adapters/`)

| Adapter (LOC) | Endpoints (via `factory.resolve_endpoint:64`) | Auth | Timeout (`breaker.provider_timeout:114`) | Validate/Discover | Tests |
|---|---|---|---|---|---|
| openai.py (772) | chat, stream, embed, image, audio transcribe/speak, video | Bearer | default | `validate_credentials:204`+`discover_models:208` | `test_caching_openai_key.py`, `test_bedrock*` contrast |
| anthropic.py (285) | chat, stream (+tool-use streaming), caching tiers | x-api-key+version | default | same iface | `test_anthropic_tool_use/streaming.py` |
| gemini.py (400) | chat, stream, embed | key param | longer (large context) | same iface | `test_caching_gemini.py` |
| bedrock.py (532) | chat, stream (Converse), embed | SigV4 (region) | longest (cold inference) | same iface | `test_bedrock.py`, `test_bedrock_tools.py`, `test_caching_bedrock_payload.py` |
| base.py (352) | iface: `chat:212`,`chat_stream:198`,`validate:204`,`discover:208`,`embed:274`,`generate_image:278`,`transcribe:284`,`speak:288`,`generate_video:292`; thinking/reasoning mappers `:104-136`; `sse_data_lines:308`, `usage_extras:328` | — | — | — | — |

All adapters fail through `provider_error_payload` (`wiring.py:145`) → `ProviderError` subclasses
(`exceptions.py:148-190`) → 502/504/429 envelope; secrets never leak (`sanitize_validation_message:49`).

## 4. SIDECAR CONTRACTS (exact)

- **embd** (`embd/src/embd/api/{router:45-225,app:25,schemas}.py`, `engine/*`, `core/*`; config env
  `EMBD_MODEL_ID/REVISION/CACHE/DEVICE/PRECISION/MAX_BATCH_SIZE(32)/MAX_CONCURRENCY(2)/MAX_SEQUENCE_LENGTH/
  NORMALIZE/AUTO_DOWNLOAD/AUTO_LOAD/ALLOWED_MODELS`, `HF_TOKEN`; compose: no host port, 2g/2cpu,
  vol `embd_model_cache`): 12 routes (§Q); auth `INTERNAL_EMBED_TOKEN` (`require_internal_token:58`);
  errors: 401 token / 413 batch-or-bytes (`_check_bytes:78`) / 503 not-ready (`ready:109`); backend client
  `services/embeddings/client.py` (+`errors.py` mapping). Drift guard: `test_embd_contract_drift.py`.
- **ocr** (`ocr/src/ocr/api/{router:23-133,app:27-35,schemas}.py`, `engine/service.py`, `core/*`; env
  `OCR_MODEL_CACHE`, `INTERNAL_OCR_TOKEN`; compose: no host port, 2g/2cpu, vol `ocr-model-cache`):
  6 routes (§Q); `POST /v1/extract:49` authed; readiness 503 until warmup + `OCR_CAPABILITY_CONFIRMED`
  (`ready:101-132`); `scripts/prepull_models.py` warms vol; backend `services/ocr/{client,routing}.py`
  (local-vs-sidecar routing with fallback).
- **laya** (`laya/{app.py:45-127,engine.py:42-149,config.py:13-71,mapping.py,questions.py,MODEL_VERSION}`,
  `eval/*`; compose `127.0.0.1:8001:8001`): 3 routes (§Q); `POST /evaluate:101` service-authed (backend
  `guardrails/laya.py` client); `engine.startup:82` preloads router (`:99-106`), `_resolve_device:46`
  auto torch device, `MODEL_VERSION` pin; eval harness `eval/{sweep,run_eval,bench_threads,probe}.py` +
  `EVAL_REPORT.md`. Failure mode: skipped evaluator, deterministic still enforced (B40).

## 5. COMPOSE SERVICE MATRIX (`docker-compose.yml`)

| Service | Build/Image | Port | Deps (condition) | Env source | Data |
|---|---|---|---|---|---|
| postgres | postgres:17 | ${POSTGRES_PORT}:5432 | — | .env | postgres_data |
| valkey | valkey:8@sha256:3fbd… | ${VALKEY_PORT}:6379 | — | — | valkey_data (AOF) |
| qdrant | qdrant:v1.12.4 | none (net qdrant:6333) | — | — | qdrant_data; healthcheck NONE |
| backend | ./backend | ${BACKEND_PORT}:8000 | postgres+valkey healthy; qdrant/embd/ocr started | .env | ./backend bind |
| gateway-py | ./backend (cmd gateway_app) | ${GATEWAY_PORT:-8101}:8000 | postgres+valkey healthy | .env + S2/S3/S4_URL + token | defined, not started w/ backend |
| runtime-py | ./backend (cmd runtime_app) | ${RUNTIME_PORT:-8102}:8000 | postgres+valkey healthy | .env + S2/S3/S4_URL + token | defined, not started |
| platform-py | ./backend (cmd platform_app) | ${BACKEND_PORT}:8000 (REUSES) | postgres+valkey healthy | .env + S2/S3/S4_URL + token | cutover target; stop backend first |
| embd | ./embd | none (embd:8002) | — | .env EMBD_* | embd_model_cache |
| ocr | ./ocr | none (ocr:8003) | — | .env OCR_* | ocr-model-cache |
| laya | ./laya | 127.0.0.1:8001:8001 | — | — | none (image-baked) |
| frontend | ./frontend | ${FRONTEND_PORT}:3000 | backend healthy | BACKEND_URL=http://backend:8000 | node_modules/.next vols |

Port-collision trap (B132): backend↔platform-py share BACKEND_PORT by design; orchestrator must stop one.

## 6. CONFIG SURFACE (`core/config.py:200L` + compose .env + sidecar envs)

`DATABASE_URL`, `VALKEY_URL/REDIS_URL`, `QDRANT_URL` (default http://qdrant:6333), `EMBEDDING_BASE_URL`
(default http://embd:8002), `OCR_URL` (default http://ocr:8003), `LAYA_URL` (default http://laya:8001),
`INTERNAL_SERVICE_TOKEN`, `INTERNAL_EMBED_TOKEN`, `INTERNAL_OCR_TOKEN`, `JWT_SECRET`, `KEK` (Fernet),
`CORS_ORIGINS`, `ENVIRONMENT/LOG_LEVEL/DEBUG`, `SMTP_*`, `S2/S3/S4_BASE_URL`, `EMBD_*` (12, §4),
`OCR_MODEL_CACHE`, `GOOGLE_*` (OAuth), `FRONTEND/BACKEND/GATEWAY/RUNTIME/POSTGRES/VALKEY_PORT`.
`test_config.py` pins required keys.

## 7. OBSERVABILITY & OPS INTEGRATIONS

Health: compose hits `GET /health/ready` (functional SELECT 1; 503 degraded) for py services; embd/ocr
`/ready` (no-inference probes); laya `/health+/ready`; valkey ping; qdrant manual. Metrics: cache
`metrics.py`, admin `activity.py` counters, `live_health.py`; analytics aggregates feed dashboards.
Audit: `emit_event` on admin reads (`main.py` access_log) → `security_audit`/admin activity; credential access
events (`credentials.py:60`); `purge_audit_log`. Tracing: `traces/spans` sanitized recorder.
