# Current Backend Architecture (as implemented)

> Evidence-based. All paths under `backend/src/tollms/` unless noted. Verified 2026-11-24 against branch `org`.
> Companion V1 doc: `docs/ARCHITECTURE.md` (133 lines, accurate in structure, stale in the details listed in §9).

## 1. What it is

A single Python 3.12 FastAPI monolith (`create_app()` in `main.py:118`), ~330 source files, ~42 API packages, ~40 model files, 15-migration single-head Alembic chain (head `325e07fea96b`), ~185 backend test files. Three auxiliary Python/FastAPI sidecars (`embd/`, `ocr/`, `laya/`) run as separate compose services and are called over HTTP. Frontend is Next.js, independent of backend internals (REST + SSE only).

> **Superseded-as-live note (2026-12-13, history preserved):** the monolith described above is now the profile-gated **rollback** path (`profiles: ["monolith"]`), NOT the active edge. Live topology: Rust `gateway` on host `:8101` (live) + `gateway-python-legacy` fallback on `:8103` + `platform-workspace` on `:8000` + `provider-runtime` on `:8102` (see `docs/architecture/01_CURRENT_IMPLEMENTATION_INVENTORY.md` §3.1 + `docs/architecture/FINAL_CODEBASE_ARCHITECTURE_AUDIT.md` §§2-3; cutover wiring `docs/development/RUST_CUTOVER.md:16-24`). This file's 2026-11-24 inventory is retained as the decomposition baseline.

## 2. Layering (enforced by convention + one boundary test)

Per `.opencode/rules/fastapi-backend.md` and `docs/ARCHITECTURE.md:5`:

```
api/<feature>/{router.py, schemas.py, service.py}   (feature/application services)
        ↓
services/<engine>/                                   (reusable engines, keyed by engine)
        ↓
models/ + db/ + core/                                (ORM, session, config/crypto/auth)
```

Rules verified in code: routers hold no business logic; `service.py` files own CRUD/orchestration; engines never import `api/` (guarded by `tests/test_services_boundary.py`); `models/__init__.py` is the sole aggregate import and `alembic/env.py` imports only it. Two known services→api inversions exist (both lazy, function-level): `services/generation.py:617-618` imports `tollms.api.attachments`, `services/guardrails/llm.py:36-37` imports `api.models` providers — flagged must-fix in `TOLLMA_V2_TARGET_ARCHITECTURE.md` §4.1.

## 3. Two request planes

**Internal session-user plane** — `api/gateway/router.py` (`/api/v1/gateway/*` + `/api/v1/chat/*`), 45 routers total registered in `main.py:208-252`. Auth gate is `require_active_user` (`core/dependencies.py:96`): JWT Bearer or httpOnly cookie → Valkey session → PG user + verified-email + deletion/age gates. Key scoping is additive (`_require_chat_key`, `api/gateway/service.py:461`).

**Public API-key plane** — `api/public_gateway/router.py` (`/v1/*`): `POST /v1/chat/completions`, `/v1/responses`, `/v1/messages` (Anthropic), `/v1/images/*`, `/v1/videos/generations`, `GET /v1/models`, `/v1/me`. Auth is `api_key_required` (`api/public_gateway/service.py:249`, sync): Bearer or `x-api-key` → SHA-256 lookup → `KeyContext` (30s Valkey cache + tombstones). Org keys are pinned to their org's providers. **NOT FOUND on the public plane**: `/v1/embeddings`, `/v1/audio/*` (adapters exist; no routes). Embeddings are internal-only (`api/embedding_service/` → `services/embeddings/client.py` → `http://embd:8002`).

**Virtual keys / fallback chains: NOT FOUND as implemented.** `models/api_key.py:123` reserves `metadata_` for "future virtual-key routing"; no fallback/load-balance code exists.

## 4. Gateway pipeline (both planes converge on the same engines)

`translators.py` (wire → `UnifiedRequest`) → `model_resolution.resolve_model()` (sync, exact `AIModel.model_id` match, 30s Valkey row-ID cache) → `factory.build_adapter()` (provider family picks adapter class; model's `primary_endpoint` picks adapter; sync) → `limits.check_request()` (Valkey reservation) + `key_policy.enforce_chat_policy()` (ordered: owner → enabled/expiry → IP → allow-list → Postgres spend → pools → Valkey) → `adapter.chat_stream()` (async generator of `StreamChunk`) → `costing.calculate()` (pure: repo per-token×1M wins per field, model per-1M fills gaps; unpriced rows persist NULL, never zeros) → ledger writes (`ApiRequestLog` public / `RequestLog` + `Message` token/cost columns internal) → prompt-log enqueue → guardrail post (audit-only on streams).

Resilience per request: `reliability/breaker.py` (5 failures → open 30s, half-open probe), `reliability/idempotency.py` (Valkey `SET NX`, 600s in-progress / 86400s completed, 30s waiter), `services/generation.py:GenerationManager` (internal plane: `asyncio.create_task`, Valkey active-state + cancel flag; client disconnect never stops the task; restart sweeps RUNNING→FAILED). Media (image/video/audio) rides the same lifecycle via `dispatch.call_endpoint()`.

## 5. Provider integrations (all raw HTTP except Bedrock)

`services/gateway/adapters/`: `openai.py` (Chat + Responses + embeddings/images/audio/video via `httpx.AsyncClient`, no vendor SDK; `CustomAdapter` = OpenAI-chat alias covering Ollama/vLLM/LiteLLM/Azure proxies), `anthropic.py` (raw `httpx`, `x-api-key`), `gemini.py` (raw `httpx` SSE; Vertex via `google-auth` service-account, `asyncio.to_thread`), `bedrock.py` (`boto3` bedrock + bedrock-runtime `converse_stream`, `asyncio.to_thread`, inference-profile resolution). Shared `base.py`: `usage_extras()` (sync, never raises; maps OpenAI/Anthropic/Gemini cache+reasoning fields), `chat()` collector, SSE helpers, thinking budgets. `validate_credentials` / `discover_models` on every adapter; discovery results are enriched by the model-repository mapping engine and cached in `provider.metadata_["discovery"]` — registration is a separate explicit step.

## 6. Data and state ownership (summary; full matrix in Document 5)

~40 tables in `models/`. Ownership is enforced at the service layer, not the DB layer (no RLS): **404-oracle everywhere** — cross-owner reads return 404, never 403 (`api/orgs/common/guards.py`, conversation/message getters, KB/memory/traces/tools/secrets). Personal-vs-org scoping via `user_id` + nullable `org_id` with CHECK constraints (`ck_providers_owner_scope`, XOR constraints on KB/agents/tools/secrets/evals/prompts). Three fact ledgers: `messages` (token/cost columns), `request_logs`, `api_request_logs`, rolled up by `services/admin/rollup.py` into `usage_daily_aggregates`. Vectors live **only** in Qdrant (`services/kb/qdrant_store.py`, REST over `httpx`, no `qdrant-client`); PG holds text/metadata joined by `{collection_name, point_id}`. Object bytes are local disk (`storage/`, `kb://` URIs); **S3: NOT FOUND**. Secrets at rest: Fernet (`core/crypto.py`); API keys: SHA-256 hash + Valkey tombstones.

## 7. Background work (no Celery/ARQ/NATS)

Two APScheduler `BackgroundScheduler`s started in `main.py` lifespan, both skipped under pytest: `services/jobs/scheduler.py` (`budget-holds` 5m, `eval-worker` 5m, `provider-health` 24h, `usage-rollup` 1h, `ops-cleanup`/`account-deletion`/`promptlog-cleanup`/`memory-sweep`/`retention-purge` daily) and `services/model_repository/scheduler.py` (startup + every 6h). Plus: in-process prompt-log queue (`services/prompt_logging/queue.py`, 1000-deep, drop-on-full), failure-triggered provider revalidation (Valkey 300s throttle, `api/providers/service.py:319`), generation tasks (in-process asyncio). **Outbound webhooks: NOT FOUND** (only internal `observability/events.py` counters + SMTP notices).

## 8. Model intelligence

`services/model_repository/`: `sources.py` fetches **Models.dev only** (`api.json` + `models.json` + `catalog.json`; LiteLLM/OpenRouter as sync sources: NOT FOUND — they appear only as URL-hint slugs in `mapping.py`), `canonical.py` (lowercase, separator→`/`, openrouter-prefix strip), `sync.py` (`merge_records`: first-non-null scalars, OR caps, endpoint union; fail-closed: empty merge or any fetch failure → no deactivation), `lookup.py` (Valkey 24h model / 1h search caches), `mapping.py` (discovered→repo: provider_specific → global → fallback), `scheduler.py`. Repository is global/unowned; registered models link via `repository_model_key` + snapshot and may override pricing/caps.

## 9. Agents, KB/memory, guardrails (what exists vs docs)

- **LangGraph/agent framework: NOT FOUND.** `services/agents/executor.py` is a custom bounded loop (`run_loop`, max 10 iterations / 10 tool calls / $1.00 / 300s), ledger-persisted (`agent_runs/steps/approvals`), cooperative cancel, `recover_run` restart-recovery; model calls route through the gateway (`build_gateway_model_call`), tools through `services/tools/*`. Runs execute **synchronously in-request** (no queue/worker). Memory (`models/memory.py:MemoryFact` + Qdrant) is a long-term facts vault, not agent checkpoint state.
- **Guardrails**: policy CRUD (`api/guardrails/`) + enforcement (`services/guardrails/enforcement.py:check_pre_sync/record_post_sync`, sync entry points running in a dedicated worker thread, 12s timeout, `failure_action` decides block vs fail-open). Evaluators: deterministic, Laya (`POST {LAYA_URL}/evaluate`, semaphore 20), LLM, OpenAI moderation, JEV. Laya is a separate service (`laya/`, typed-decision checkpoint, `GET /health`, `POST /evaluate`).
- **KB/RAG**: `api/kb/` + `services/kb/` (chunking, Qdrant `qdrant_store`, retrieval, ingestion, sweeper), `kb_ingest_jobs` idempotency-keyed, dual-write embedding migration tables; `embd/` sidecar serves embeddings (`POST /v1/embeddings`, `Bearer INTERNAL_EMBED_TOKEN`); `ocr/` sidecar extracts documents (PaddleOCR default, `Bearer INTERNAL_OCR_TOKEN`).

## 10. Strengths

Thin-router + engine layering is real and tested; single-head migrations; 404-oracle tenant isolation consistently applied; fail-closed accounting (reservations → reconcile → dual ledgers + daily rollup); fail-closed model sync; idempotent public plane; single `UnifiedRequest` pipeline serving 4 wire protocols; raw-HTTP adapters (no SDK lock-in except boto3/google-auth); 185 test files with hermetic defaults (fakes/MockTransport, `VALKEY_DB=15`).

## 11. Weaknesses (migration-relevant)

Single-process in-memory state (generation registry, prompt-log queue) is lost on restart; agent runs are synchronous in-request (no durability under load, no horizontal scale); two services→api layer inversions; public plane has no embeddings/audio routes despite adapters; no outbound webhooks/event bus (analytics cross-service reads would need one); Valkey is a hard dependency for correctness paths (reservations, idempotency) with only fail-open on the read paths; `docs/ARCHITECTURE.md` jobs diagram is stale (health is 24h, not 5m; 5m jobs are budget-holds + eval-worker; no orphan sweep); V2 target doc's "no vector store / no embedding service" claim is stale (Qdrant + embd/ocr all exist).
