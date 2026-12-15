# Module and Service Inventory

> Every significant module with file, responsibility, dependencies, DB access, external I/O, tests, and candidate service boundary + language.
> Sync/async per source (`def` = sync/threadpool, `async def` = async). Side effects marked.

## A. Request ingress (candidate: Edge / Gateway service — Rust preferred)

| Module | File | Responsibility | Dependencies | DB access | External I/O | Tests |
|---|---|---|---|---|---|---|
| Public gateway router | `api/public_gateway/router.py` (`/v1/*`) | OpenAI/Anthropic/images/video wire handling, SSE framing | `service.py`, `translators.py` | none directly | none (delegates) | `public_gateway/test_translation`, `test_sdk_compat`, `test_unified_policy`, `test_hardening` |
| Public gateway service | `api/public_gateway/service.py` (`execute_unified`, async; `api_key_required`, sync) | Idempotency, scope pin, capability/allow-list gates, budget reservation, dispatch, finalize, ledger | `model_resolution`, `factory`+`dispatch`, `key_policy`, `limits`, `reliability/*`, `guardrails/enforcement`, `costing`, `api_keys/keys`, Valkey, `prompt_logging/queue` | `ApiRequestLog`, `Provider`/`AIModel` reads, `BudgetHold` | provider APIs via adapters | `test_unified_policy`, `test_limits`, `test_org_spend_cap`, `test_api_logs`, `test_streaming_usage` |
| Internal gateway router | `api/gateway/router.py` (`/api/v1/gateway/*`, `/api/v1/chat/*`) | Session-user chat/stream/reattach/cancel/status | `service.py` | none directly | SSE only | `test_gateway`, `test_streaming_*`, `test_generations` |
| Internal gateway service | `api/gateway/service.py` (`run_chat`, `start_generation`, `stream_events`, async) | Key gate, resolve, idempotency (`client_key`), generation driver, `_finalize_usage` | `generation.py`, adapters, `key_policy`, `limits`, `request_logs`, `guardrails` | `Message`, `RequestLog`, `Conversation` | provider APIs, attachments | `test_gateway`, `test_chat_keys*`, `test_concurrent_branch_regeneration` |
| Translators | `services/gateway/translators.py` | Wire→`UnifiedRequest` (chat/responses/messages/images/video) | Pydantic only | none | none (pure) | `test_translation`, `test_openai_tool_calls`, `test_anthropic_tool_use` |
| Model resolution | `services/gateway/model_resolution.py` (sync, 30s Valkey) | provider/model hint → `AIModel` row | Valkey, `lookup.PROVIDER_HINTS` | `Provider`/`AIModel` reads | none | `test_bedrock`, `test_registry` |
| Key policy engine | `services/gateway/key_policy.py` (sync) | Ordered enforcement: owner→enabled/expiry→IP→allow-list→Postgres spend→pools→Valkey | `limits`, `budgets/pools`, `budgets/holds`, `api_keys/keys` | spend SUMs over both ledgers | none (Valkey + PG) | `test_chat_keys*`, `test_routing_budgets_p2` |
| Limits | `services/gateway/limits.py` (sync wrappers, Valkey buckets) | rpm/rph/rpd/tpm/tpd + spend reservations, overbudget trip | Valkey (`limits:*`) | none | none | `test_audit_ratelimit`, `test_reliability_p2b` |
| Reliability | `services/reliability/{breaker,idempotency,reconcile}.py` | Breaker (5→open 30s), idempotency (Valkey NX 600/86400s), reservation reconcile | Valkey | none | none | `test_reliability_p2b`, `test_idempotency_scoped_p1`, `test_streaming_usage` |
| Generation driver | `services/generation.py` (`GenerationManager`, in-memory `_active` + Valkey pointers) | Internal-plane async fan-out, cancel, reattach, sweep | Valkey, `Message` rows | `Message` writes | provider streams | `test_generations`, `test_streaming_regeneration_tree` |
| Caching plan | `services/gateway/caching.py` | Prompt-cache plan per family | `model.metadata_` / repo flags | none (reads rows via callers) | none | `test_caching*` (5 files) |

What calls it: frontend (`api.ts` `postStream/consumeStream`), external SDKs (`/v1/*`). What it calls: adapters, ledgers, Valkey. Data owned: `ApiRequestLog`/`RequestLog` rows (append), generation Valkey pointers (ephemeral). Side effects: DB ledger writes, Valkey reservations, provider charges (real money). Sync: validation/lookup sync; provider I/O + SSE async. Independent scaling: **yes — highest fan-out, stateless except Valkey**. Separable: yes behind `UnifiedRequest`-shaped contract (needs canonical contracts first).

## B. Provider runtime (candidate: Provider Runtime service — Python preferred, Rust possible for OpenAI/Anthropic)

| Module | File | Responsibility | Dependencies | DB | External I/O | Tests |
|---|---|---|---|---|---|---|
| Adapter factory + dispatch | `services/gateway/{factory,dispatch}.py` (sync + async) | Endpoint→adapter class, instance + `provider_timeout` | `AIModel.primary_endpoint` | reads rows | none until dispatch | `test_endpoints` |
| OpenAI (+Custom alias) | `services/gateway/adapters/openai.py` (async, `httpx`) | Chat/Responses/embeddings/images/audio/video; `<think>` wrap; tool deltas | `base.py` | none | OpenAI-compatible `base_url`s | `test_openai_tool_calls`, `test_openai_responses_tools` |
| Anthropic | `services/gateway/adapters/anthropic.py` (async, `httpx`) | Messages API, cache + thinking budgets, tool_use blocks | `base.py` | none | `api.anthropic.com` | `test_anthropic_tool_use`, `test_anthropic_tool_streaming` |
| Gemini + Vertex | `services/gateway/adapters/gemini.py` (async, `httpx`; `google-auth` for Vertex) | `streamGenerateContent` SSE, thought/text split, image caps | `base.py` | none | Google endpoints | `test_caching_gemini` |
| Bedrock | `services/gateway/adapters/bedrock.py` (`boto3`, `asyncio.to_thread`) | Converse stream, inference-profile resolution, model-specific thinking | `base.py` | none | AWS Bedrock | `test_bedrock`, `test_bedrock_tools`, `test_caching_bedrock_payload` |
| Costing | `services/gateway/costing.py` (pure sync) | `calculate` / `prices_for_model` / `pricing_pin` / `is_priced` | reads rows via callers | none | none | `test_intelligence`, `test_cost_estimator` |
| Provider health | `services/provider_health.py` (+ `jobs/scheduler.py` 24h sweep) | `check_provider`, failure-triggered revalidation (300s throttle) | Valkey `provider_validation` (300s) | `Provider` rows | provider `/models`-ish probes | `test_provider_lifecycle` |

Ecosystem note: only Bedrock (`boto3`) and Vertex (`google-auth`) use vendor SDKs — and only for auth/signing, not protocol. Everything else is hand-rolled `httpx` SSE parsing, which is portable to Rust (`reqwest` + `eventsource`) but is battle-tested Python today with 10+ contract tests per family. Separable: yes — pure function of (credentials, UnifiedRequest) → event stream; stateless.

## C. Platform / control plane (candidate: Platform service — either language)

| Module | File | Responsibility | DB | Tests |
|---|---|---|---|---|
| Auth | `api/auth/{router,service,schemas}.py` | signup/login/refresh/logout/verify/reset/Google OAuth, session mint | `users`, `password_reset_tokens`, Valkey sessions | `test_auth`, `test_session_hardening`, `test_password_reset`, `test_email_verification` |
| Orgs + RBAC | `api/orgs/*` (overview/members/teams/permissions/providers/keys/budgets/requests/invitations/analytics/audit + `common/guards.py`) | Workspace, memberships, permission sets, 404-oracle gates | `organizations`, `memberships`, teams/*, invitations, `audit_logs` | `test_organizations`, `test_org_phase_b`, `test_teams`, `test_scope_isolation` |
| Keys | `api/keys/*` (+ `organization_service.py`, `routing.py`, `analytics.py`) | Key CRUD, policies, IP rules, model permissions, routing configs | `api_keys*`, `key_routing_configs`, `routing_decisions` | `keys/test_api_keys`, `test_chat_keys*`, `test_audit_keys_ip` |
| Providers (mgmt) | `api/providers/{router,service}.py` + `organization_service.py` | CRUD, Fernet encrypt/mask, validate/discover/draft/register, reliability | `providers` (+ Valkey 300/900s) | `test_providers`, `test_discovery`, `test_wizard` |
| Models (registry) | `api/models/*` | Registered-model CRUD, allow-list sync | `models` (`AIModel`) | `test_org_models`, `test_org_provider_models` |
| Admin | `api/admin/*` + `services/admin/*` (14 modules) | Aggregated-only reads, rollup, live health, cache/media/errors | all (read-only) + `usage_daily_aggregates` | `admin/test_admin_*` |
| Settings/privacy/legal/governance/incidents/security | `api/{settings,privacy,legal,governance,incidents,security}/*` | Prefs, DSR/retention, legal docs, provider policies, abuse/intake, audit | `privacy.py`, `legal.py`, `governance.py`, `incidents.py`, `security_audit.py` tables | `test_privacy_*`, `test_legal_age`, `test_governance_*`, `test_incidents_*`, `test_security_audit` |
| Budgets | `api/budgets/*`, `api/orgs/budgets/*`, `services/budgets/{pools,holds}.py` | Pools, holds (acquire/settle/refund/expire), breach events | `budget_pools/events/holds` | `test_routing_budgets_p2` |

CRUD-heavy, I/O-bound, low CPU; scaling needs are modest (admin/analytics read bursts). Either language works; Rust saves memory, Python keeps velocity. Separable as one service (shared 404-oracle guards + audit writer).

## D. Model intelligence (candidate: Catalog service — Python preferred)

| Module | File | Responsibility | DB | External | Tests |
|---|---|---|---|---|---|
| Sources | `services/model_repository/sources.py` | Models.dev `api.json`/`models.json`/`catalog.json` fetch + defensive normalize (sync `httpx`, 60s) | none | `models.dev` | `test_model_canonical_catalog` |
| Sync | `services/model_repository/sync.py` (`run_sync`, never raises) | Merge (first-non-null/OR/union), upsert, fail-closed deactivation, source rewrite, catalog sync | `model_repository*`, `canonical_model`, `provider_catalog` | via sources | `test_model_repository`, `test_intelligence` |
| Lookup/match | `services/model_repository/{lookup,canonical,mapping}.py` | `find_for_model`, search, canonicalize, discovered→repo map | reads repo tables + Valkey 24h/1h | none | `test_intelligence`, `test_registry` |
| Scheduler | `services/model_repository/scheduler.py` | Startup + 6h, lock-guarded | `SyncRun` rows | via sync | scheduler-off guard test |
| Router façade | `api/repository/{router,service}.py` (`/api/v1/model-repository/*`) | stats/search/lookup/sync/map/sync-history | via engines | none | `test_model_repository` |

Batch-oriented, testable offline (payload-injectable), failure-isolated by design. Only consumer of an external catalog host. Separable cleanly; schedule + API + tables move together.

## E. Conversations / knowledge / memory (candidate: split — Workspace service Python; Retrieval could follow)

| Module | File | Responsibility | DB | External | Tests |
|---|---|---|---|---|---|
| Conversations | `api/conversations/{router,service}.py` + `compaction.py` + `api/messages/*` | Tree CRUD, branches, versions, select, usage totals, compaction (async summarizer via gateway) | `conversations`, `messages`, `message_versions`, `generation_runs`, `conversation_search_index` | summarizer = own gateway | `test_conversation_tree*`, `test_compaction*`, `test_cross_*`, `test_message_history` |
| Attachments/exports/shares/search | `api/{attachments,exports,shares,search}/*`, `services/{attachments,search,exporters}.py` | Upload/link/extract, md/json/pdf/xlsx export, public links (Valkey 60s), PG FTS | `attachments`, `export_events`, `conversation_shares` | OCR sidecar (extract) | `test_attachments`, `test_exports`, `test_shares`, `test_search` |
| KB | `api/kb/*`, `services/kb/{ingestion,chunking,indexing,retrieval,qdrant_store,rag,raster,sweeper,eval}.py` | Upload/dedupe/version, jobs, chunk, embed, index, retrieve, purge | `knowledge_bases`, `kb_documents/chunks/ingest_jobs`, `kb_chunk_embeddings` | embd `:8002`, ocr `:8003`, Qdrant `:6333` | `test_kb_*` (5 files), `test_rag_local_*` |
| Embeddings mgmt | `api/{embedding_models,embedding_service}/*`, `services/{embeddings,embedding_mappings}/*` | Embedding model registry, BYOK scoping, dual-write migrations | `embedding_models`, `kb_chunk_embeddings`, `memory_fact_embeddings` | embd sidecar | `test_embd_*`, `test_embedding_*` |
| Memory | `api/memory/*`, `services/memory_expiry.py` | Facts vault CRUD, correction, expiry sweep | `memory_facts` (+Qdrant) | embd sidecar | `test_memory_p6` |
| Agents | `api/{agents,agent_runs}/*`, `services/agents/{executor,retrieval,attribution}.py`, `services/tools/*`, `services/secrets/*` | Agent/version/binding CRUD, bounded run loop (sync in-request), tool+MCP registry, approvals, grants | `agents*`, `agent_runs/steps/approvals/grants`, `tools`, `mcp_servers`, `secrets*`, `tool_invocations` | tools/MCP over HTTP; model via gateway | `test_agents_phase5`, `test_agent_runs_p5b`, `test_tools_p5c`, `test_tool_dns_pinning` |
| Prompts/traces/scores/evals/benchmarks | `api/{prompts,traces,scores,evals,benchmarks}/*`, `services/{tracing,evals}/*` | Template versions, spans, scores, datasets/runs, benchmark aggregates | `prompt_*`, `traces/spans`, `scores`, `eval_*`, `benchmark_runs` | none (evals call gateway) | `test_prompts_*`, `test_tracing_p6`, `test_evals_*`, `test_benchmark_runs` |
| Guardrails | `api/guardrails/*`, `services/guardrails/*` (9 modules) | Policy CRUD + pre/post enforcement, 5 evaluator kinds | `guardrail_*` + `notifications` | Laya `:8001`, OpenAI moderation | `test_guardrails_*` (10 files), `test_audit_guardrails` |
| Prompt logging | `api/prompt_logging/*`, `services/prompt_logging/*` | Capture queue, retention, hierarchy, key targets | `prompt_logging_*` | none | `test_prompt_logging*` (9 files) |

Conversations/KB/agents are the most entangled area (shared `user_id` scoping, conversation-linked runs, KB bindings on agent versions, compaction calling gateway). Splitting Workspace (conversations+messages+attachments) from Intelligence (KB+memory+agents+tools) is possible but the seam is active, not historical — keep together initially.

## F. Cross-cutting infrastructure (stays as libraries/sidecars, not services)

| Module | File | Notes |
|---|---|---|
| Config/crypto/deps/exceptions/rate-limit/egress | `core/{config,crypto,deps,dependencies,passwords,sessions,egress,exceptions,rate_limit}.py` | Replicated per service (config, error envelope) or shared crate/lib (error codes, SSRF rules) |
| Cache | `services/cache/*` | Valkey client + key registry + locks + decorators; becomes shared client lib + key-prefix ownership per service |
| Email | `services/email/*` | SMTP/outbox; stays a library or folds into Platform |
| Observability/analytics | `services/{observability,analytics}/*`, `api/{analytics,analytics_api,request_logs}` | Events + aggregation engines; analytics reads three ledgers — needs event feed post-split (see Document 5) |
| Jobs | `services/jobs/scheduler.py` | 9 APScheduler jobs; each job moves to its owning service's scheduler (budget-holds→Usage, health→Catalog/Runtime, rollup→Usage, cleanups→Platform) |
| Sidecars (already services) | `embd/` (`POST /v1/embeddings`), `ocr/` (`POST /v1/extract`), `laya/` (`POST /evaluate`) | Independent deployables today; unchanged in every proposal |
