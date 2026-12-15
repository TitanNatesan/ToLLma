# BACKEND COMPLETE MODULE INVENTORY (code-evidenced, rust-dev branch)

Scope: `backend/` (monolith `tollms`, Stage-1 deployables `apps/*`), `rust/s1-gateway`,
compose services, sidecars `embd/`, `ocr/`, `laya/`. READ-ONLY discovery; every row
verified from source. Line numbers are exact grep observations.

## 0. MANDATORY 14-ITEM REPORT (counts)

| # | Item | Count | Evidence |
|---|------|-------|----------|
| 1 | Python source modules (backend/src + backend/apps, excl. `__pycache__`) | 236 | `api`:222 files (incl. `__init__`/schemas/service) `core`:11 `models`:41 `services`:147 `db`:3 `apps`:11 `main.py`:1 — counts overlap because `api_py:222` already includes router+schemas+service+`__init__`; unique `.py` under `backend/src/tollms`+`backend/apps` ≈ 236 |
| 2 | HTTP endpoints, Python (all deployables) | 444 | 418 `@router.*` + 8 `@mcp_router/@chat_router` + 14 `@internal_router` + 2 S2 `invoke`/`probe` + 2 S2 `@app.get health` |
| 3 | HTTP routes, Rust `s1-gateway` | 9 | `rust/s1-gateway/src/routes.rs:1197-1206` (7 app routes + 2 health) + `/api/v1/gateway/chat` internal |
| 4 | Total externally reachable endpoints (Py+Rust) | 453 | 444 + 9 |
| 5 | DB tables (SQLAlchemy `__tablename__`) | 100 | `backend/src/tollms/models/*.py` |
| 6 | Alembic revisions | 15 | `backend/alembic/versions/*.py` |
| 7 | Deployable processes (compose services) | 12 | `docker-compose.yml`: postgres, backend, gateway-py, runtime-py, platform-py, qdrant, embd, ocr, laya, valkey, frontend (+volumes) |
| 8 | Gateway provider adapters (Python) | 5 | `services/gateway/adapters/`: `openai.py:772L`, `anthropic.py:285L`, `gemini.py:400L`, `bedrock.py:532L`, `base.py:352L` (+`factory.py`) |
| 9 | Documented behaviors (Feature Inventory) | 132 | `backend-COMPLETE_FEATURE_INVENTORY.md` |
| 10 | Backend test files | 167 | 166 `backend/tests/*.py` + 1 `s1_outbox/test_outbox.py` |
| 11 | Rust test files | 5 | `tests/api.rs:891L`, `costing_oracle.rs`, `differential.rs`, `sse_bytes.rs`, `sse_formats.rs` |
| 12 | Sidecar test files | 10 | embd 4, ocr 2, laya 4 |
| 13 | Error codes (canonical `ErrorCode` enum) | ~20 | `core/exceptions.py:22-62` |
| 14 | Modules with ZERO dedicated tests (gap) | ~18 | §8 below (e.g. `services/analytics/*`, `services/admin/*`, `services/cache/*`, most `api/*/service.py`) |

## 1. ENTRYPOINTS — deployable apps

| Path | Purpose | Parent / Children | Deps | DB | Config/External | Entry points / Public iface | Side effects | Errors | Tests |
|------|---------|-------------------|------|----|-----------------|-----------------------------|--------------|--------|-------|
| `backend/src/tollms/main.py:1-257` | Monolith FastAPI factory (all routers). Lifespan: Valkey connect, stale-generation sweep, clear cached state, start repository scheduler + jobs scheduler + promptlog queue, register kb purge backends | Parent: none (root app). Children: ALL `api.*.router` + 7 `internal_router` seams | `services.cache`, `services.generation`, `services.jobs.scheduler`, `model_repository.scheduler`, `prompt_logging.queue`, `observability.events` | `SessionLocal` sweep `sweep_stale_running` (`main.py:91-99`) | `core.config.get_settings`; CORS; `register_handlers`; admin read audit via `emit_event` | `create_app()` (not named; module-level `app`) | Starts 3 schedulers; mutates RUNNING generations → FAILED on boot | `register_handlers` envelope; access-log middleware never raises | `test_endpoints.py`, `test_health.py`, `test_infra_e2e.py` |
| `backend/apps/gateway_app/main.py:1-145` | S1 gateway deployable: health + `/v1/*` public gateway + `/api/v1/gateway/*` + `/api/v1/chat/*` only. Lifespan owns Valkey + stale sweep + promptlog queue; NO jobs/repo schedulers | Parent: split of monolith. Children: `health.router`, `public_gateway.router`, `gateway.router`, `chat_router` | `services.cache`, `services.generation`, `prompt_logging.queue` | `SessionLocal` sweep only | `S2_BASE_URL/S3_BASE_URL/S4_BASE_URL` NOT used here yet (py gateway calls in-process); `INTERNAL_SERVICE_TOKEN` n/a | `create_gateway_app()`, `app` | Same sweep semantics as monolith | Same envelope | Covered by gateway tests via monolith import; no gateway_app-specific test file — GAP |
| `backend/apps/platform_app/main.py:1-289` | S3+S4 platform deployable: mounts every router with ownership tags (`S1/S3/S4-OWNED`, `SHARED`, `STAGE1-SEAM`); lifespan = full monolith lifespan | Parent: split of monolith. Children: all routers + 7 internal seams | Same as monolith | Same as monolith | Same env as monolith | `create_app()`, `app` | Starts all schedulers | Same envelope | No platform_app-specific test — GAP |
| `backend/apps/runtime_app/main.py:1-79` | S2 provider-runtime deployable. Lifespan Valkey-only; NO DB engine, NO schedulers, NO generation state | Parent: none. Children: `routers.invoke`, `routers.probe` | `services.cache` only | None (Stage-1 `LocalCredentialProvider` reads providers table — slated to move behind broker redeem at cutover) | `INTERNAL_SERVICE_TOKEN` via `auth.require_internal_auth` | `create_app(credential_provider, adapter_factory, probe_fn)` seams; `GET /health/live`, `GET /health/ready` (`main.py:60-79`) | None persistent | `register_handlers` canonical envelopes | Contract tests inject fakes via `create_app` seams (see `test_*s2*`? — GAP: no dedicated runtime_app test file found) |
| `backend/apps/runtime_app/routers/invoke.py:1-141` | `POST /internal/v1/invoke` S1→S2 execution contract (§4-§7): non-stream verbatim `dispatch.call_endpoint`; stream forwards `StreamChunk` SSE verbatim | Child of runtime_app. Uses `services.gateway.dispatch`, `services.reliability.breaker` | Adapters via injected `adapter_factory` | None | `UnifiedProviderRequest` schema; `X-Request-ID` resp header; rejects `stream=true` on non-chat endpoints (`invoke.py:52-54`) | `invoke(body, request)` | Breaker allow/on_success/on_failure; mid-stream failure → canonical `interrupted` envelope, no post-bytes retry | `provider_error_payload` classified envelope; never raw (§7) | GAP — no direct test file |
| `backend/apps/runtime_app/routers/probe.py:1-90` | `POST /internal/v1/probe` credential validation + model discovery; Valkey-cached (success AND failure); secrets never land in Valkey (sha256-fingerprint key) | Child of runtime_app. Uses `api.providers.service.draft_validate` canonical path, `provider_health.sanitize_validation_message` | `services.cache.manager`, adapter probe | None (inline creds in-memory; `credential_ref` via provider seam) | `ProbeRequest/ProbeResponse`; cache key `probe_cache_key` (`wiring.py:182`) | `probe(body, request)`; invalid → `JSONResponse 502` (`probe.py:80`) | Valkey set (tolerant: outage degrades to uncached, never 500) | `ValidationError` 422 on bad shape; 502 invalid creds | GAP |
| `backend/apps/runtime_app/wiring.py:1-200` | S2 seams: `default_adapter_factory`, `to_canonical_messages`, `apply_request_tuning`, `chat_stream_call`, `provider_error_payload`, `sse_data/sse_error/interrupted_event`, `probe_cache_key`, `default_probe_fn` | Used by invoke+probe routers | Gateway adapters, `ProviderType` | None | `chat_endpoint` allow-list `CHAT_ENDPOINTS` (`models/registered_model.py`) | Pure functions + seams | None | Maps exc→(status, payload) (`wiring.py:145`) | GAP |
| `backend/apps/runtime_app/auth.py:1-41` | `require_internal_auth` (Bearer `INTERNAL_SERVICE_TOKEN`), `require_service_identity` allow-list | Used as FastAPI `Depends` by S2 routers | `core.config` (token) | None | `INTERNAL_SERVICE_TOKEN` env | `require_internal_auth`, `require_service_identity` | 401 on mismatch | `AuthenticationError` | GAP |
| `backend/apps/runtime_app/credentials.py:1-258` | Stage-1 `LocalCredentialProvider`: read-only provider-row lookup + decrypt; `audit_credential_access` (`credentials.py:60`) | Used by invoke/probe | `models.provider`, `core.crypto.decrypt`, `services.secrets.resolution` | YES — provider rows (temporary; cutover removes) | KMS/KEK via `core.crypto` | `resolve(credential_ref, request_id, purpose)` | Audit log write | Decrypt failure → ProviderError | GAP |
| `backend/apps/runtime_app/schemas.py:1-142` | `UnifiedProviderRequest`, `ProviderResponseBody`, `ProbeRequest/ProbeResponse` | Imported by routers | Pydantic only | None | None | Schemas | None | 422 schema validation | GAP |

## 2. `core/*` — cross-cutting

| Path | Purpose | Deps / DB | Public iface (file:line) | Side effects / Errors | Tests / Missing |
|------|---------|-----------|--------------------------|----------------------|-----------------|
| `core/config.py:200L` | `get_settings()` env config (`embedding_platform_default` `config.py:157` etc.) | No DB; reads env | `get_settings` | None | `test_config.py` |
| `core/crypto.py:32L` | Fernet envelope: `encrypt:17`, `decrypt:21`, `mask:28` | KEK env; no DB | 3 fns | Decrypt fail → raises (→500/502 upstream) | GAP — no direct test |
| `core/dependencies.py:166L` | `get_current_user:48`, `require_verified_user:80`, `require_active_user:96`, `require_fresh_confirmation:118`, `platform_admin_required:155`, token-from-request/cookie | DB sessions | 6 fns | 401/403 | `test_auth.py` (indirect) |
| `core/deps.py:15L` | Re-export shim | — | — | — | — |
| `core/egress.py:87L` | Outbound proxy/egress policy for provider calls | Env proxy | helpers | Fail-closed | GAP |
| `core/exceptions.py:278L` | `ErrorCode:22` (~20 codes), `ApplicationException:64` + 15 subclasses (`exceptions.py:99-204`), `to_payload`, `register_handlers:238` | No DB | Exception hierarchy + handler | ≥500 logged warning; canonical JSON envelope | `test_errors.py` |
| `core/passwords.py:140L` | Argon2/bcrypt hashing | No DB | hash/verify | — | via `test_auth.py` |
| `core/rate_limit.py:146L` | Valkey fixed-window `check_fixed_window:63`, `limit:75` decorator, login lockout `check_login_lockout:98`/`record_failed_login:125`/`clear_failed_logins:141` | Valkey | 6 fns | 429 `TooManyRequestsError`/`RateLimitedError` | `test_audit_ratelimit.py` |
| `core/security.py:109L` | JWT access/refresh (`ACCESS_COOKIE`, `decode_token`), CSRF/session | Valkey sessions | `decode_token` | 401 | `test_auth.py` |
| `core/sessions.py:377L` | Server session store (Valkey) | Valkey | session CRUD | — | via settings tests |

## 3. `api/*` — router domains (prefix → file; every file has router+schemas+service)

45 user domains + `health` + 7 internal seams. Auth default: JWT cookie/Bearer via
`core.dependencies`; public gateway: API-key (`public_gateway/service.py:258`); S2/internal:
`INTERNAL_SERVICE_TOKEN`. Representative route lines cited; FULL endpoint table is
`backend-API_ENDPOINT_INVENTORY.md`.

| Prefix | Router file | #routes | DB tables touched | Notes / Side effects |
|--------|-------------|---------|-------------------|----------------------|
| `/auth` | `api/auth/router.py:37` (routes `:65-:260`, 14) | 14 | users, password_reset_tokens, sessions(Valkey) | signup/login/google OAuth/refresh/logout/me/restore/forgot/reset; login lockout via `core.rate_limit`; `test_auth.py`, `test_email_*` |
| `/api/v1/chat` + `/api/v1/gateway` | `api/gateway/router.py:25,29` (`:32-:127`, 8 incl. chat_router 2 + mcp n/a) | 8 | conversations, messages, generation_runs, api_keys | In-app chat: keys/models/chat/stream/stream-poll/cancel/active; `GenerationManager` background tasks; `test_gateway.py`, `test_generations.py` |
| `/v1` (public) | `api/public_gateway/router.py:31` (`:218-:331`, 8) | 8 | api_keys, request_logs/api_request_logs, budget_holds/events, usage aggregates | Key-auth OpenAI/Anthropic-compatible API: chat/responses/messages/me/models/images/videos; full pipeline §5 of API doc |
| `/api/v1/providers` | `api/providers/router.py:28` (`:49-:133`, 11) | 11 | providers, models, provider_catalog | CRUD + draft-validate/register/validate/discover/security/reliability; `test_provider_lifecycle.py`, `test_discovery.py` |
| `/api/v1/models` | `api/models/router.py:14` (`:21-:50`, 5) | 5 | models | `service.py` model CRUD; `test_analytics_models.py` |
| `/api/v1/catalog` | `api/catalog/router.py:17` (`:20-:50`, 4) | 4 | provider_catalog | Public catalog reads; `test_catalog_template.py`, `test_model_canonical_catalog.py` |
| `/api/v1/model-repository` | `api/repository/router.py:25` (`:42-:148`, 9) | 9 | model_repository{,_sources,_sync_runs}, canonical_model | Stats/models/canonical/lookup/sync/map/history; scheduler-driven sync; `test_model_repository.py` |
| `/api/v1/keys` | `api/keys/router.py:31` (`:65-:179`, 13) | 13 | api_keys(+policies/ip/model_permissions), routing configs/decisions | Full key lifecycle + rotate/policy/routing; tombstones; `test_chat_keys*.py`, `test_audit_keys_ip.py` |
| `/api/v1/budgets` | `api/budgets/router.py:14` (`:17-:55`, 6) | 6 | budget_pools/events/holds | Pools CRUD + events; holds via internal seam; `test_*budget*` (via orgs) |
| `/api/v1/conversations` | `api/conversations/router.py:30` (`:33-:152`, 15) | 15 | conversations, messages, message_versions, generation_runs | CRUD/pin/messages/usage/branches/tree/path/compact/select; `test_conversation_tree*.py`, `test_compaction*.py` |
| `/api/v1/messages` | `api/messages/router.py:24` (`:27-:142`, 9) | 9 | messages, message_versions, generation_runs | History/edit-branch/regenerate/activate/delete/siblings/children; `test_message_history.py`, `test_concurrent_branch_regeneration.py` |
| `/api/v1/guardrails` | `api/guardrails/router.py:28` (`:52-:226`, 21) | 21 | guardrail_policies/rules/evaluators/assignments/triggers | Policies CRUD + clone/enable/test + evaluators + laya health + credential validate; `test_guardrails_*.py` (11 files) |
| `/api/v1/agents` + `/api/v1/secrets` | `api/agents/router.py:31,32` (`:37-:207`, 17) | 17 | agents(+versions/bindings/grants), agent_runs/steps/approvals, secrets | Agent lifecycle + publish/rollback/grants + run/step reads; `test_agents_phase5.py`, `test_agent_runs_p5b.py` |
| `/api/v1/agent-runs`(+`/v1/agents/.../invoke`) | `api/agent_runs/router.py:32` (`:44-:167`, 10) | 10 | agent_runs/steps/approvals | Test-run/invoke/get-steps/SSE-events/cancel/approve/reject; executor `run_loop`; `test_agent_runs_p5b.py` |
| `/api/v1/tools` + `/api/v1/mcp-servers` | `api/tools/router.py:33,34` (`:39-:176`, 9+6=15 w/ mcp+approvals) | 15 | tools, mcp_servers, tool_credentials/invocations | Tool CRUD + credential + test-invoke + approvals + MCP discover; `test_tools_p5c.py`, `test_cross_tools_compact.py`, `test_live_mcp_verify.py` |
| `/api/v1/kb` | `api/kb/router.py:31` (`:34-:221`, 18) | 18 | knowledge_bases, kb_documents/chunks/ingest_jobs, kb_chunk_embeddings, kb_embedding_migrations | KB CRUD + retrieval-config + documents + reindex + embedding-migration 5-step + retrieve-test; Qdrant + embd sidecar; `test_kb_*.py` (5), `test_embd_*.py` |
| `/api/v1/memory` | `api/memory/router.py:23` (`:26-:80`, 6) | 6 | memory_facts, memory_fact_embeddings | CRUD + recall-preview + correct; `test_memory_p6.py` |
| `/api/v1/prompts` | `api/prompts/router.py:31` (`:34-:193`, 17) | 17 | prompt_templates/versions/associations | Template lifecycle + render/test/compare + agent-slots; `test_*prompt*` |
| `/api/v1/prompt-logs` | `api/prompt_logging/router.py:25` (`:28-:149`, 9) | 9 | prompt_logging_settings/targets/overrides, prompt_logs | Settings + logs + export + purge + retention; async queue writer; `test_audit_promptlog.py`, `test_prompt_logging_*` |
| `/api/v1/evals` | `api/evals/router.py:29` (`:56-:176`, 11) | 11 | eval_datasets/items/runs(+results) | Datasets CRUD + runs + compare + failures; worker; `test_evals_p6.py`, `test_evals_worker_p1.py` |
| `/api/v1/benchmarks` | `api/benchmarks/router.py:18` (`:21-:46`, 3) | 3 | benchmark_runs | `test_benchmark_runs.py` |
| `/api/v1/traces` | `api/traces/router.py:15` (`:26-:41`, 2) | 2 | traces, spans | `test_traces_agent_scope_p1.py` |
| `/api/v1/search` | `api/search/router.py:15` (`:18,:47`, 2) | 2 | conversation_search_index | `services/search.py`; GAP — no search test file |
| `/api/v1/scores` | `api/scores/router.py:14` (`:17-:49`, 3) | 3 | scores | GAP |
| `/api/v1/shares` | `api/shares/router.py:14` (`:17-:65`, 6) | 6 | conversation_shares | +public token read; `test_cross_share_usage.py` |
| `/api/v1/exports` | `api/exports/router.py:15` (`:18-:80`, 4) | 4 | export_events, request_logs | `test_exports.py` |
| `/api/v1/request-logs` | `api/request_logs/router.py:15` (`:18,:41`, 2) | 2 | request_logs, export_events | `services/request_logs.py`; ledger seam |
| `/api/v1/analytics` | `api/analytics/router.py:27` (`:40-:115`, 9) | 9 | usage_daily_aggregates, request_logs | `test_analytics*.py` (4) |
| `/api/analytics` | `api/analytics_api/router.py:18` (`:31-:107`, 8) | 8 | same + api_request_logs | Key-scoped analytics + export |
| `/api/v1/embedding-models` | `api/embedding_models/router.py:22` (`:36-:93`, 7) | 7 | embedding_models | `test_embedding_models_*.py` |
| `/api/v1/embedding-service` | `api/embedding_service/router.py:22` (`:26-:79`, 7) | 7 | none (sidecar mgmt) | status/config/switch/download/models/benchmark → embd sidecar; `test_embedding_service_mgmt.py` |
| `/api/v1/chat/attachments` | `api/attachments/router.py:17` (`:20-:79`, 4) | 4 | attachments | `test_attachments.py`, `test_media*.py` |
| `/api/v1/security` | `api/security/router.py:14` (`:17-:56`, 3) | 3 | security_audit, secrets | audit list + revoke-all + KEK status; `test_live_sec_reliability_org.py` |
| `/api/v1/governance` | `api/governance/router.py:22` (`:25-:119`, 11) | 11 | provider_policies, abuse_reports | `test_governance_*.py` |
| `/api/v1/privacy` | `api/privacy/router.py:19` (`:69-:148`, 10) | 10 | consent_records, retention_policies, dsr_requests/events | `test_privacy_helpers.py` (partial — GAP on DSR flows) |
| `/api/v1/legal` | `api/legal/router.py:12` (`:15-:54`, 6) | 6 | legal_documents/acceptances | `test_legal_age.py`, `test_incidents_legal.py` |
| `/api/admin/*` (+compliance) | `api/admin/router.py:32` (`:70-:196`, 13) + `api/incidents/router.py:21` (`:29-:284`, 22) | 35 | all (read-only aggregates) + incidents/legal_requests/vuln/complaints/subprocessors | `platform_admin_required`; SSE `/health/stream`; `test_*audit*.py` |
| `/api/v1/settings` | `api/settings/router.py:26` (`:29-:123`, 9) | 9 | users, sessions | `test_account_deletion.py` |
| `/api/v1/notifications` | `api/notifications/router.py:14` (`:17-:33`, 4) | 4 | notifications | GAP |
| `/api/v1/orgs` (+9 sub-routers) | `api/orgs/router.py:29` + `overview:18`/`members:14`/`teams:21`/`invitations:24`/`keys:15`/`providers:18`/`budgets:14`/`analytics:15`/`audit:14`/`permissions:20`/`requests:14` (routes `:32`-`:78`, 60 total) | 60 | organizations, memberships, permission_sets(+permissions), teams, invitations, audit_logs | `test_teams.py`, `test_org_models.py`, `test_org_invite_new_user.py`, `test_live_sec_reliability_org.py` |
| `/health*` | `api/health/router.py:13` (`:16,:21,:44`, 3) | 3 | none (SELECT 1 probe) | liveness/readiness/cache; compose healthchecks hit `/health/ready` | `test_health.py` |
| internal seams `/internal/v1/*` | `keys/internal.py:45`, `budgets/internal.py:33`, `providers/internal.py:23`, `repository/internal.py:36`, `request_logs/internal.py:54`, `evals/internal.py:39`, `conversations/internal.py:34` | 14 | same as owners | Same-process Stage-1; caller checks service identity (§3 cutover) | `s1_outbox/test_outbox.py` (ledger path) |

## 4. `services/*` — engines (147 files; key modules)

| Path | Purpose | Parent/Children | Deps (internal/external/config) | DB | Entry points | Side effects | Errors | Tests / Missing |
|------|---------|-----------------|---------------------------------|----|--------------|--------------|--------|-----------------|
| `services/generation.py:1069L` | In-app chat generation driver: `GenerationManager:310` (spawn/run/flush/finish/cancel), ports `PersistPort:177`/`DbPersistPort:210`, sweep `sweep_stale_running:1030`, pricing `_price:617`, promptlog `_promptlog_capture:690`, guardrail `_guardrail_post:735`, images `_store_inline_images:750` | Parent: gateway routers. Children: adapters via `dispatch`, breaker, costing, cache | adapters, `reliability.breaker`, `gateway.costing`, `cache.manager`, `core.crypto` | generation_runs, messages, message_versions | `manager.spawn:432`, `manager._run:460`, `sweep_stale_running:1030` | Valkey active-state; DB rows; SSE queues | `_GenerationCancelled:899`; breaker done `:554`; fail-closed persist | `test_generations.py`, `test_media_continuity.py` / partial on cancel paths |
| `services/gateway/unified.py:61L` | `UnifiedRequest:15`, `media_parts_from_openai:45` canonical chat normalization | Used by public_gateway + gateway | `adapters.base` types | None | 2 fns | None | ValidationError | `test_cross_reasoning_provider.py` |
| `services/gateway/dispatch.py:62L` | `call_endpoint:19` breaker+retry wrapper, `chat_text:57` | Used by S2 invoke + generation | `reliability.breaker` | None | 2 fns | Breaker state | retryable→retry, else raise | via gateway tests |
| `services/gateway/factory.py:106L` | `default_endpoint:50`, `provider_supported_endpoints:57`, `resolve_endpoint:64`, `adapter_class:72`, `build_adapter:88` | Used by `_prepare`, S2 wiring | `models.provider/registered_model` | Reads provider rows | 5 fns | None | ModelNotCapable/NotFound | `test_discovery.py` |
| `services/gateway/model_resolution.py:198L` | Label→(provider,model,repo entry) resolution + pricing pin | Used by `_prepare` | `model_repository.lookup`, cache | model_repository, models | resolve fns | Cache set | ModelNotFoundError | `test_model_repository.py` |
| `services/gateway/key_policy.py:337L` | Chat-key policy: `ip_allowed:66`, `chat_key_context:93`, `postgres_spend:139`, `postgres_deny:164`, `enforce_chat_policy:219`, `reconcile_chat_usage:288` | Used by gateway router | `api_keys.keys`, budgets pools | api_keys, budget tables | 6 fns | Usage reconcile writes | deny tuples (reason, retry_after) | `test_chat_keys*.py` |
| `services/gateway/limits.py:670L` + `api/public_gateway/service.py:_prepare:586` | Public-key pipeline: auth→IP→allow-list→routing→budget reserve→idempotency→guardrail-pre→S2→usage→cost→ledger→promptlog (§5 API doc) | Core money path | Valkey (spend buckets, TTLs `limits.py:94-167`), `budgets.holds/pools`, `costing`, `idempotency`, `outbox` | request_logs, budget_holds/events, usage aggregates | `execute_unified:1120`, `check_request/record_usage` | Spend increments, holds, ledger rows | `_LimitsDenied`, `_denied_result:203` 429/402/403 mapped | `test_gateway.py`, `test_idempotency_scoped_p1.py`, `test_caching*.py` |
| `services/gateway/costing.py:133L` + `services/cost_estimator.py:493L` | `UsageTokens:49`, `PriceSet:58`, `calculate:82`, `prices_for_model:106`; media estimators `estimate_image_cost:233`, `estimate_video_cost:348`, `actual_image_cost:293` | Used by `_finalize_usage:330`, `_price` | `model_repository` pricing | models pricing cols | 8+ fns | None (pure) | NULL costs persisted, never zeros (`service.py:330-360`) | `test_cost_estimator.py` |
| `services/gateway/caching.py:174L` | Prompt-cache read/write against Valkey | Used by pipeline | Valkey | None | fns | Valkey writes | Tolerant (bypass on outage) | `test_caching*.py` (4 files) |
| `services/gateway/attachments.py:341L` + `api_logs.py:530L` | Multimodal parts + request logging | Pipeline | storage backend | attachments, api_request_logs | fns | Object writes | fail-closed w/ 500 mapping | `test_attachments.py`, `test_media.py` |
| `services/gateway/translators.py:419L` | OpenAI↔Anthropic↔Responses wire translation | Public gateway payload builders | None (pure) | None | fns | None | ValidationError on bad shape | `test_anthropic_tool_use.py`, `test_openai_responses_tools.py` |
| `services/gateway/adapters/*` | `BaseProviderAdapter:157` iface (`chat:212`, `chat_stream:198`, `validate_credentials:204`, `discover_models:208`, `embed:274`, `generate_image:278`, `transcribe:284`, `generate_video:292`); per-provider impls | Built by factory; driven by dispatch/generation/S2 | httpx, provider SDKs, `core.egress` proxy | None | 8 methods | Breaker signals; network I/O | ProviderError family; `provider_error_payload` | `test_bedrock*.py`, `test_caching_{openai,gemini,bedrock}_*.py` / gemini+bedrock partial |
| `services/reliability/breaker.py:314L` | `_Breaker:167`, `allow:185`, `on_success:205`, `on_failure:219`, `guarded_call:279`, `run_with_retry:135`, `provider_timeout:114` (per-type timeouts), `is_retryable_error:121` | Used by dispatch, S2, generation | In-process state | None | 8 fns | Circuit state | `interrupted_envelope:307` | `test_reliability_p2b.py`, `test_live_sec_reliability_org.py` |
| `services/reliability/idempotency.py:248L` | Valkey claims: `normalize_key:61`, `valid_key_shape:86`, `fingerprint:94`, `begin:125`, `wait_for_result:189` (30s), `complete:215`, `fail:224`, `replay_response:235`, `conflict_in_progress:246` (409) | Used by public gateway | Valkey | None | 9 fns | Claim keys (IN_PROGRESS 600s, COMPLETED 24h) | 409 conflict; fingerprint mismatch → new execution | `test_idempotency_scoped_p1.py` |
| `services/reliability/reconcile.py:73L` | `release:22`, `settle:44` (holds), `current_spend:67` | Budget settle path | budgets holds | budget_holds | 3 fns | Hold rows | Never raises (best-effort) | GAP |
| `services/outbox/append.py:89L` + `relay.py:142L` | `append_event:24`, `append_best_effort:75`; `relay_batch:46`, `relay_forever:90` transactional outbox → ledger | Pipeline → S4 ledger | DB outbox_events | outbox_events | 4 fns | Rows; HTTP relay | Best-effort append; relay retries | `s1_outbox/test_outbox.py` |
| `services/budgets/holds.py:202L` + `pools.py:258L` | `create_hold:35`, `acquire:69`, `settle_hold:102`, `refund_hold:135`, `reconcile_expired:202`; `check_pools:139`, `spend_snapshot_micros:262`, `purge_old_events:233` | Pipeline budget gates | DB | budget_pools/events/holds | 12 fns | Hold lifecycle rows | Over-budget → deny (402/429) | via gateway/org tests; direct unit GAP |
| `services/api_keys/keys.py:441L` | `generate_key:34`, `hash_key:40`, `parse_bearer:44`, `authenticate:375` (tombstone→cache→DB), `compile_context:210`, tombstones `write_tombstone:166` | Pipeline auth | Valkey ctx cache + tombstones | api_keys | 10 fns | last_used touch; tombstone writes | None→401 upstream | `test_chat_keys*.py`, `test_audit_keys_ip.py` |
| `services/routing/selector.py:82L+` | `select:82` strategy rank (`_rank_key:71`, allow-filter `:56`) | `_audit_route` | catalog models | key_routing_configs | `select` | none | Falls back to default model | GAP — no selector test |
| `services/guardrails/*` (10 files) | `enforcement.check_pre:41`/`record_post:100` (+sync bridges `:333,:415` with 12s isolate timeout), `evaluation.evaluate_policy:26`, `deterministic` scanners (`scan_secrets:58`, `scan_pii:71`, `scan_prompt_injection:85`, `scan_tool_action:98`, `scan_unsafe_output:111`), `jev` validate, `laya` client, `llm` escalate, `openai_moderation`, `notify`, `resolution` | Pipeline pre/post + admin CRUD | laya sidecar HTTP, OpenAI moderation API, Valkey | guardrail_* tables | ~20 fns | Trigger rows; notifications | Fail-closed (`_bridge_fail_closed:361`); blocked→403/423 | 11 `test_guardrail*.py` / jev+notify partial |
| `services/cache/*` (9 files) | `CacheManager:23` typed get/set/mset/ttl/expire (`manager.py:66-165`), sync bridges (`call_sync:274`), `keys.py` 20+ key builders, `constants.py` TTL registry, locks, metrics, serializers, decorators, client | Everywhere | Valkey | None | ~25 fns | Valkey I/O | Tolerant: bypass on outage (S2 probe path explicit) | `test_cache.py`, `test_caching.py` / manager unit GAP |
| `services/clients/s2.py:228L` + `s3.py` + `s4.py` | Stage-1 seams: `invoke_envelope:30`, `chat:111`, `chat_stream:150`, `call_endpoint:228` (+http fallbacks); S3 `authenticate_key:21`/`check_pools:112`/`append_api_log:125`; S4 `find_model_entry:21`/`append_request_log:68`/`guardrail_pre/post:126,141`/`enqueue_promptlog:176` | Same-process now; HTTP after cutover | httpx (dormant) | Via local fns now | 15 fns | Same as local paths | `_http_ready:86` guards | GAP — no seam test file |
| `services/kb/*` (9 files) | `ingestion.ingest_document:370`/`validate_file:85`/`IdempotentJobStore:444`, `retrieval.retrieve:90`/`retrieve_test:188`, `rag.assemble_context:74`/`retrieve_and_assemble:139`, `indexing`, `chunking`, `qdrant_store`, `raster`, `sweeper`, `eval` | KB router + agents RAG | Qdrant, embd, ocr sidecars | kb_* tables | ~20 fns | Qdrant vectors; jobs | Fail-closed retrieval (RAG never blocks chat) | `test_kb_*.py` (5) `test_raster_p0.py` |
| `services/agents/*` | `executor.run_loop:653`/`create_run:189`/`cancel_run:381`/`recover_run:848`/`park_for_approval:532`/`decide_approval:623`, `retrieval`, `attribution` | Agent runs | gateway model call builder `:452` | agent_runs/steps/approvals | ~20 fns | Run/step rows | Caps stop `:474`; cost over-stop `:812` | `test_agent_runs_p5b.py`, `test_agents_phase5.py` |
| `services/tools/*` | `registry.invoke:252`/`validate_args:87`/`requires_approval:176`, `mcp` transports, `approvals`, `security` | Tools router + executor | outbound HTTP (egress) | tools/invocations/credentials | ~12 fns | External HTTP; audit rows | Approval park; schema 422 | `test_tools_p5c.py` |
| `services/evals/*` | `runner`, `worker` (async eval queue), `metrics`, `analysis`, `embedding_eval`, `ocr_eval`, `fixtures` | Evals router | embd/ocr for evals | eval_* | ~12 fns | Run rows | Worker retries | `test_evals_p6.py`, `test_evals_worker_p1.py` |
| `services/prompt_logging/*` | `queue` (async batch writer started in lifespan), `capture`, `resolution` (hierarchy), `retention` | Pipeline capture | DB | prompt_logs | ~8 fns | Log rows (async) | Queue drop on overload (bounded) | `test_prompt_logging_*.py` (3) |
| `services/model_repository/*` (6) | `sync`, `scheduler`, `lookup`, `canonical`, `mapping`, `sources` | Resolution + repo router | Provider discovery APIs, Valkey repo cache | model_repository_* | ~12 fns | Sync run rows | Scheduler tolerant | `test_model_repository.py` |
| `services/embeddings/client.py` + `errors.py` | embd sidecar client | KB + evals | `http://embd:8002`, `INTERNAL_EMBED_TOKEN` | None | client fns | HTTP | Failover/error mapping | `test_embd_*.py` (3) + live |
| `services/ocr/*` | `client`, `routing` (local-vs-sidecar) | KB ingestion | `http://ocr:8003`, `INTERNAL_OCR_TOKEN` | None | fns | HTTP | Routing fallback | `test_ocr_p05_live.py`, `test_ocr_e2e_live_verify.py` |
| `services/tracing/*` | `recorder` (`sanitize_span:39`), `inspector` | Pipeline spans | DB | traces/spans | fns | Span rows | Sanitized (no secrets) | `test_traces_agent_scope_p1.py` |
| `services/analytics/*` (11) | aggregations/apikeys/costs/insights/latency/models/network/presets/providers/timeseries/tokens | Analytics routers | DB (usage aggregates) | usage_daily_aggregates, request_logs | fns | None (read) | — | `test_analytics*.py` (4) |
| `services/admin/*` (16) | activity/dashboard/api_keys/cache/costs/errors/health/live_health/media/models/providers/rollup/tokens/usage/users | Admin router | DB | all (read) | fns | `activity.request_started/finished` counters | Never raises (audit) | GAP — no admin service tests |
| `services/secrets/resolution.py` + `services/api_keys` | Credential decrypt + agent/tool secret scoping | S2 credentials, tools | `core.crypto` | secrets/versions/access_events | fns | Access-event rows | Decrypt fail → ProviderError | GAP |
| `services/jobs/scheduler.py` | APScheduler: retention sweeps, hold reconcile, repo trigger | Lifespan | DB | holds, events, logs | start/shutdown | Row purges | Isolated (never breaks boot) | GAP |
| `services/memory_expiry.py` | Memory fact TTL sweep | Scheduler | DB | memory_facts | fns | Soft-deletes | — | via `test_memory_p6.py` |
| `services/provider_health.py:49L+` | `sanitize_validation_message:49` + check fns | Probe path | adapters | None | fns | None | Secrets scrubbed from messages | via probe tests |
| `services/request_logs.py:151L` | `record:76`, `totals:126`, `by_provider:151`, `touch_key_last_used:53` | Ledger path | DB | request_logs | 4 fns | Rows | Never raises (best-effort) | GAP |
| `services/search.py:105L+` | `index_conversation:34`, `index_message:60`, `search:105` | Message/conversation writes | DB (FTS) | conversation_search_index | 4 fns | Index rows | Best-effort | GAP |
| `services/email/service.py` | Verification/reset mail routing | Auth | SMTP | None | fns | SMTP send | Tolerant | `test_email_*.py` |
| `services/observability/events.py` + `spans.py` | `emit:events` admin audit; span helpers | Middleware/pipeline | DB or Valkey | audit-ish | `emit` | Rows | Never raises | via audit tests |
| `services/exporters.py` | CSV/export builders | Exports router | DB | export_events | fns | Files | — | `test_exports.py` |
| `services/attachments.py` | Upload validation/storage | Attachments router | storage | attachments | fns | Object writes | `FileNotSupportedError` | `test_attachments.py` |

## 5. `models/*` — 100 tables (41 files; headline columns only, see DATAFLOW doc for ER)

Full DDL inventory: `backend-DATABASE_AND_DATAFLOW_INVENTORY.md`. File→tables:
`agents.py:56-404` (9: agents→grants), `api_key.py` (4: api_keys, policies, ip_rules, model_permissions),
`attachment.py:18`, `benchmark.py:24`, `budgets.py:43-93` (3), `canonical_model.py`,
`conversation.py:20`, `embedding_mappings.py:42-136` (3), `embedding_models.py`, `evals.py` (3: datasets/items/runs),
`governance.py` (2), `guardrail.py` (5), `incidents.py` (5), `kb.py:81-218` (4),
`legal.py` (2), `memory.py:35`, `message_history.py:16-38` (2), `message.py:55`,
`model_repository.py:28-152` (3), `organization.py:57-111` (10 incl. teams/invites/audit),
`outbox.py:44`, `password_reset.py:16`, `privacy.py:52-211` (4), `prompt_logging.py:34-141` (4),
`prompts.py:43-144` (3), `provider.py:36`, `provider_catalog.py`, `purge_audit.py:19`,
`registered_model.py:98`, `request_log.py:25-90` (2), `routing.py` (2),
`scores.py:24`, `search_index.py:19`, `secrets.py:36-120` (3), `security_audit.py:70`,
`share.py`, `tools.py` (4), `tracing.py:42-84` (2), `usage_aggregate.py:21`, `user.py:37`.

## 6. `rust/s1-gateway` — 18 modules, 8163 LOC total

| File (LOC) | Purpose | Parent/Children | Deps | Public iface | Side effects / Errors | Tests |
|------------|---------|-----------------|------|--------------|----------------------|-------|
| `main.rs:59` | Binary: `init_tracing`, serve `routes::app` | Root | `config::Settings`, `live` | `main()` | Binds port | Startup panic on bad env | — |
| `lib.rs:36` | Lib root re-exports | — | — | modules | — | — | — |
| `config.rs:115` | `Settings:7` (ports, S2/S3/S4 URLs, tokens, SLO `INTERNAL_SLO_MS`), `init_tracing:80` | Used by main+live | env | 2 items | — | Config error → panic | GAP |
| `ctx.rs:159` | `RequestContext:23` (`x-request-id` `HDR_REQUEST_ID:19`, `x-deadline-ms:20`), `request_context_middleware:104`, `CtxConfig:98` | Middleware in `routes::app` | headers only | 4 items | None | Deadline exceeded → 504 | `tests/api.rs` (indirect) |
| `error.rs:308` | `ErrorCode:18` (mirror of Python enum), `AppError:62` → HTTP mapping | Used by all handlers | — | 2 items | — | Canonical JSON envelope | `tests/api.rs` |
| `routes.rs:1232` | Handlers: `openai_chat`, `responses_chat`, `anthropic_chat`, `internal_chat` + `health_live/ready` + `not_implemented`; `app:1192` router assembly (`:1197-1206`); pre-guardrail audit `:901`, post `:1113`, stream BUG-6 comment `:1022`, message extract `:1174-1177` | Root; calls limits/idempotency/guardrails/costing/s2/store | S2/S3/S4 HTTP, Valkey `Cache` | `app<C,D>()`, 4 handlers | Ledger append `:629`, spend `:642`, reservations | `AppError` per handler | `tests/api.rs:891` (main), `differential.rs`, `sse_*` |
| `live.rs:755` |Live state: `KEY_CACHE_CAP:37` LRU, `SpendSource:55`, `HttpPorts:65` S2/S3/S4 clients, `INTERNAL_SLO_MS:46` (50ms) | Built by main, injected as `Arc<AppState>` | reqwest, Valkey | `HttpPorts`, state fns | Key-cache; spend writes | SLO breach → 504/degraded | `tests/api.rs` |
| `limits.rs:928` | Spend enforcement: micros accounting `MICROS_PER_USD:20`, TTLs `DAILY_TTL:21`/`MONTHLY_TTL:22`/`RESERVATION_TTL:23`, key builders `:74-110`, `LimitsDecision:164`, `is_overbudget:450`, `flag_overbudget:454`, `check_request:587`, `record_usage:642`, `current_spend:756` | Called by routes | `Cache` (Valkey) | 9 items | Spend counters | Over-budget deny | `tests/api.rs`, oracle |
| `idempotency.rs:354` | Claims: `IN_PROGRESS_TTL:15` 600s, `COMPLETED_TTL:16` 24h, `WAIT_TIMEOUT_SECS:17` 30s, `MAX_KEY_LENGTH:19` 128, `valid_key_shape:31`, `normalize_key:36`, `fingerprint_hex:54`, `canonical:63` + `python_canonical:72` (compat!), `Claim:135`, `begin:153`, `wait_for_result:235`, `complete:260`, `fail:274`, `replay_response:281` | Called by routes | `Cache` | 12 items | Claim keys | 409 conflict | differential vs Python |
| `costing.rs:304` | `UsageTokens:14`, `PriceSet:23`, `CostBreakdown:33`, `is_priced:43`, `calculate:51`, `RepoPrices:174`, `prices_for_model:182`, `pricing_pin:203/210`, `py_money_str:121` (Decimal compat) | Called post-S2 | Pure | 9 items | None | Unpriced → NULL cost | `costing_oracle.rs:74` (parity oracle vs Python) |
| `guardrails.rs:689` | Deterministic parity port: `Finding:18`, scanners `:76-201`, `redact_text:220`, `validate_structure:231`, `PolicyView:300`, `EvalResult:311`, `policy_allows_pre/post:330-333`, `effective_action:338`, `evaluate_deterministic:412`, `RemoteEvaluator:494` trait + `NoRemote:504` | Called pre/post | None (deterministic local) | 15 items | None | Block → deny | `differential.rs:268` |
| `translate.rs:636` | `Translated:31`, `from_openai_chat:268`, `from_responses:363`, `from_anthropic_messages:541` | Called by 3 public handlers | Pure | 4 items | None | 422 on bad shape | `tests/api.rs`, `sse_formats.rs` |
| `providers.rs:464` | Provider HTTP dispatch (reqwest) + timeouts | Called post-limits | Provider APIs | fns | Network I/O | ProviderError mapping | GAP (covered via stub in api tests) |
| `s2.rs:599` | S2 client types: `InvokeRequest:19`, `CredentialRef:64`, `InvokeMessage:76`, `ProviderStreamChunk:99`, `ChatResultData:124`, `accumulate_tool_call:198`, `StreamUpstream:246` trait, `StubS2:263`, `ReqwestS2:312`, `split_service_identity:320` | Used by routes when S2 mode | S2 HTTP | 10 items | Network I/O | Interrupted envelope | `tests/api.rs` (stub) |
| `store.rs:296` | `CacheValue:17`, `Cache:24` trait, `MemoryCache:41`, `ValkeyCache:142` | Backs limits/idem | Valkey | 4 items | Valkey I/O | Tolerant reads | GAP (indirect) |
| `breaker.rs:307` | `FAILURE_THRESHOLD:14`=5, `OPEN_TTL:15` 30s, `MAX_ATTEMPTS:16`=3, backoff `0.2→2.0s:17-18`, `is_retryable_code:24`, `is_retryable_error:60`, `provider_timeout:71`, `Breakers:99`, `interrupted_envelope:240` | Called by providers/s2 paths | In-process | 8 items | Circuit state | Open → 503 fast-fail | GAP (indirect via api tests) |
| `service_auth.rs:50` | `ServiceClaims:9`, `mint_service_token:15`, `verify_service_token:30` (S2↔S3 JWT) | S2/S3 clients | HMAC secret | 3 items | None | 401/403 | GAP |
| `sse.rs:872` | SSE framing: byte-exact formatters, terminal-chunk convention | Stream handlers | Pure | fns | None | Mid-stream → interrupted event | `sse_bytes.rs:45`, `sse_formats.rs:110` |
| `live.rs` ports | `HttpPorts:65` + `HttpPortsConfig:82` | Wiring | env URLs | 2 items | Client pools | — | — |

## 7. COMPOSE + SIDECARS

| Service | Image/Build | Ports/Net | Purpose | Backend contract | Health | Tests |
|---------|-------------|-----------|---------|------------------|--------|-------|
| postgres | `postgres:17` | `${POSTGRES_PORT}:5432`, vol `postgres_data` | System of record (100 tables) | `DATABASE_URL` → SQLAlchemy engine `db/session.py:9` | `pg_isready` 3s/3s/5 | `test_data_integrity.py` |
| valkey | `valkey:8` pinned sha | `${VALKEY_PORT}:6379`, AOF vol | Spend buckets, idempotency claims, ctx cache, probe cache, sessions, locks, SSE state | `services/cache/*`, `core.rate_limit`, `reliability.*` | `valkey-cli ping` | `test_cache.py` |
| qdrant | `qdrant:v1.12.4` | NO host port (internal `qdrant:6333`); `healthcheck: NONE` (fails closed) | KB vectors | `services/kb/qdrant_store.py` | manual `GET /collections` | `test_live_qdrant_verify.py` |
| embd | `./embd` | NO host port (`embd:8002`); `INTERNAL_EMBED_TOKEN`; 2g/2cpu; vol `embd_model_cache` | Self-hosted embeddings (default bge-small-en-v1.5 384d; model-agnostic hub) | `services/embeddings/client.py` → `POST /v1/embed{,dings,-image}`, `GET /v1/models /ready /health`, admin `/v1/admin/*` (`embd/src/embd/api/router.py:87-225`, 12 routes) | `/ready` validates loaded+timestamp (no inference in probe) | `embd/tests` 4 files; `test_embd_*.py`, `test_live_embedding_verify.py`, `test_embd_contract_drift.py` |
| ocr | `./ocr` | NO host port (`ocr:8003`); `INTERNAL_OCR_TOKEN`; PaddleOCR PP-OCRv5 CPU 2g/2cpu; vol `ocr-model-cache` | OCR extraction | `services/ocr/client.py` → `POST /v1/extract` (`ocr/src/ocr/api/router.py:49`), `GET /v1/models /health /ready` | `/ready` 503 until warmup + `OCR_CAPABILITY_CONFIRMED` | `ocr/tests` 2; `test_ocr_*.py` |
| laya | `./laya` | `127.0.0.1:8001:8001` loopback only | Guardrail text classifier (MoE router, device auto) | `services/guardrails/laya.py` → `POST /evaluate` (`laya/app.py:101`), `GET /health /ready` (`:71,:91`); `MODEL_VERSION` file; `config.py` env | `/health`+`/ready` | `laya/tests` 4 + `eval/` sweep |
| backend | `./backend` | `${BACKEND_PORT}:8000`; 4g/2cpu backstop | Monolith (all routers) | — | `GET /health/ready` via urllib (functional SELECT 1; 503 degraded) | 166 files |
| gateway-py | same img | `${GATEWAY_PORT:-8101}:8000`; `S2/S3/S4_BASE_URL`, `INTERNAL_SERVICE_TOKEN` | S1 gateway (defined, not started alongside backend) | — | same | GAP |
| runtime-py | same img | `${RUNTIME_PORT:-8102}:8000` | S2 runtime (defined, not started) | — | same | GAP |
| platform-py | same img | `${BACKEND_PORT}:8000` (reuses port; cutover target) | S3+S4 platform | — | same | GAP |
| frontend | `./frontend` | `${FRONTEND_PORT}:3000` | Next.js (out of scope) | `BACKEND_URL=http://backend:8000` | — | — |

## 8. MODULES WITH NO DEDICATED TESTS (gaps)

`apps/gateway_app`, `apps/platform_app`, `apps/runtime_app/*` (6 files), `core/crypto.py`,
`core/egress.py`, `services/admin/*` (16), `services/analytics/*` (11, indirect only),
`services/cache/manager.py`, `services/reliability/reconcile.py`, `services/routing/selector.py`,
`services/clients/s2.py/s3.py/s4.py`, `services/budgets/*` (direct unit), `services/search.py`,
`services/request_logs.py`, `services/secrets/*`, `services/jobs/scheduler.py`, `api/search`,
`api/scores`, `api/notifications`, `api/prompts/service.py`, `rust config/store/breaker/service_auth/providers`
(direct unit; covered indirectly via `tests/api.rs`).
Well-covered (≥1 dedicated file): auth, gateway pipeline, idempotency, breaker, costing,
guardrails (11 files), KB (5), agents, tools, evals, embeddings, OCR, conversations/messages,
orgs/teams, privacy (helpers only), traces, analytics (consistency), exports, costs, errors, health.
