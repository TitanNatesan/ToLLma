# Existing Feature and Test Inventory — Stage 0

Branch: `rust-dev` (`04d1cfd`). Source: 4 Stage 0 read-only audits (architecture, database, security, tests), all evidence `path:line`-backed.
Every feature has an ID (F-xx). Preservation is tracked in `docs/migration/REQUIREMENT_TRACKER.md`.

## Request planes

| ID | Feature | Implementation | Key tests |
|---|---|---|---|
| F-01 | Public API-key gateway `/v1/*` (chat, responses, Anthropic messages, images, video, models, me) | `api/public_gateway/service.py:1100` `execute_unified` | `public_gateway/test_unified_policy`, `test_sdk_compat`, `test_translation`, `test_hardening`, `test_limits`, `test_org_spend_cap`, `test_api_logs` |
| F-02 | Session-user gateway `/api/v1/gateway` + `/api/v1/chat` (chat, stream, reattach, cancel, status) | `api/gateway/service.py:1172` `run_chat`, `:1710` `start_generation` | `test_gateway`, `test_chat_keys*`, `test_concurrent_branch_regeneration` |
| F-03 | SSE streaming + reattach + cancel + partial persist | `services/generation.py` (`GenerationManager`), `_drain_to_sse` | `test_generations`, `test_streaming_usage`, `test_streaming_regeneration_tree` |
| F-04 | `UnifiedRequest` pipeline (translate → resolve → policy → dispatch → finalize) | `services/gateway/translators.py`, `model_resolution.py`, `factory.py`, `dispatch.py` | `test_translation`, `test_endpoints`, `test_sdk_compat` |

## Providers and models

| ID | Feature | Implementation | Key tests |
|---|---|---|---|
| F-05 | Provider CRUD, Fernet encrypt, masked reads | `api/providers/service.py` | `test_providers`, `test_provider_lifecycle`, `test_wizard` |
| F-06 | Validate / discover / draft-validate / register | same + `mapping.py` | `test_discovery`, `test_validation_matrix`, `test_provider_catalog` |
| F-07 | 5 adapter families (OpenAI+Custom, Anthropic, Gemini, Vertex, Bedrock) + usage extraction + tool calling | `services/gateway/adapters/*` | `test_openai_*` (3), `test_anthropic_*` (2), `test_bedrock*` (2), `test_caching*` (5), `test_cross_reasoning_provider` |
| F-08 | Registered-model registry + allow-list sync | `api/models/*` | `test_org_models`, `test_org_provider_models` |
| F-09 | Model-repository sync (models.dev only, fail-closed, startup+6h) + lookup/mapping | `services/model_repository/*` | `test_model_repository`, `test_model_canonical_catalog`, `test_intelligence` |

## Money and safety

| ID | Feature | Implementation | Key tests |
|---|---|---|---|
| F-10 | Costing (Decimal, repo-wins-per-field, NULL-when-unpriced) | `services/gateway/costing.py` | `test_intelligence`, `test_cost_estimator` |
| F-11 | Rate limits (rpm/rph/rpd/tpm/tpd, per-model, overbudget flag; fail-open) | `services/gateway/limits.py` | `test_audit_ratelimit`, `public_gateway/test_limits` |
| F-12 | Key policy (owner→expiry→IP→allow-list→pg-spend→pools→Valkey; 404-oracle) | `services/gateway/key_policy.py:219` | `test_chat_keys*`, `test_audit_keys_ip`, `test_routing_budgets_p2` |
| F-13 | Breaker (5→open 30s) + retry (safe codes only) + idempotency (600/86400s, 30s waiter) | `services/reliability/*` | `test_reliability_p2b`, `test_idempotency_scoped_p1` |
| F-14 | Dual ledgers (`api_request_logs` public / `request_logs` internal / `messages` triplet) + hourly rollup | `services/gateway/api_logs.py`, `services/request_logs.py`, `services/admin/rollup.py` | `test_streaming_usage`, `test_request_logs`, `test_analytics_consistency` |
| F-15 | Budgets: pools, holds (acquire/settle/refund/expire, 5m sweep) | `services/budgets/*` | `test_routing_budgets_p2` |
| F-16 | Deterministic guardrails + Laya/LLM/moderation/JEV, failure_action, trigger audit | `services/guardrails/*` | `test_guardrails_*` (10), `test_audit_guardrails` |

## Workspace and intelligence

| ID | Feature | Implementation | Key tests |
|---|---|---|---|
| F-17 | Conversations/tree/versions/branches/select, 404-oracle | `api/conversations/*`, `api/messages/*` | `test_conversation_tree*` (2), `test_message_history`, `test_cross_branch_compact` |
| F-18 | Compaction (auto+manual, summary nodes) | `api/conversations/compaction.py` | `test_compaction*` (3), `test_summarizer_isolation` |
| F-19 | Attachments (upload/link/extract), shares, exports, PG FTS search | `api/{attachments,shares,exports,search}/*` | `test_attachments`, `test_shares`, `test_exports`, `test_search` |
| F-20 | KB/RAG (ingest/version/jobs, chunk, embed, Qdrant, retrieve, purge) | `api/kb/*`, `services/kb/*` | `test_kb_*` (4), `test_rag_local_pipeline` |
| F-21 | Embedding-model registry + BYOK + dual-write migrations | `api/{embedding_models,embedding_service}/*` | `test_embedding_*` (3), `test_embd_contract_drift` |
| F-22 | Memory facts vault + expiry | `api/memory/*` | `test_memory_p6` |
| F-23 | Agents (CRUD, bounded loop 10/10/$1/300s, cancel/park/recover, sync-in-request) | `api/{agents,agent_runs}/*`, `services/agents/*` | `test_agents_phase5`, `test_agent_runs_p5b` |
| F-24 | Tools/MCP registry, DNS-pinned egress, approvals, secrets vault | `services/tools/*`, `api/tools/*`, `models/secrets.py` | `test_tools_p5c`, `test_tool_dns_pinning` |
| F-25 | Prompt logging (queue, hierarchy, key targets, retention) | `api/prompt_logging/*` | `test_prompt_logging*` (9) |
| F-26 | Prompts/traces/scores/evals/benchmarks | `api/{prompts,traces,scores,evals,benchmarks}/*` | `test_prompts_*` (2), `test_tracing_p6`, `test_evals_*` (2), `test_benchmark_runs` |
| F-27 | Model repository data (see F-09) + provider catalog | `models/model_repository.py`, `provider_catalog.py` | `test_provider_catalog` |

## Platform

| ID | Feature | Implementation | Key tests |
|---|---|---|---|
| F-28 | Auth (signup/login/refresh rotation/session cap 10/JWT 15m/30d, Google OAuth, verify, reset) | `api/auth/*`, `core/{dependencies,sessions,passwords}.py` | `test_auth`, `test_session_hardening`, `test_password_reset`, `test_email_verification` |
| F-29 | Orgs/RBAC (404-oracle guards, teams, permission sets, invites) | `api/orgs/*` | `test_organizations`, `test_org_phase_b`, `test_teams`, `test_scope_isolation` |
| F-30 | API keys (policies, IP rules, model permissions, routing) | `api/keys/*`, `models/api_key.py` | `keys/test_api_keys`, `test_key_usage_stamps`, `test_primary_default_lifecycle` |
| F-31 | Admin (aggregated-only reads, rollup, live health) | `api/admin/*`, `services/admin/*` | `admin/test_admin_*` (6) |
| F-32 | Analytics (dual-ledger SUMs, per-key + org + platform) | `services/analytics/*` | `test_analytics*` (4), `analytics_api/test_analytics_api` |
| F-33 | Settings/privacy (DSR, retention, consents)/legal/governance/incidents | `api/{settings,privacy,legal,governance,incidents}/*` | `test_privacy_*` (4), `test_legal_age`, `test_governance_*` (2), `test_incidents_*` (2) |

## Cross-cutting

| ID | Feature | Implementation | Key tests |
|---|---|---|---|
| F-34 | Background jobs (holds 5m, eval 5m, health 24h, rollup 1h, 5 daily) + promptlog queue | `services/jobs/scheduler.py`, `services/prompt_logging/queue.py` | `test_retention_sweeps_p1`, `test_evals_worker_p1`, `test_prompt_logging_queue` |
| F-35 | Sidecars: embd `:8002`, ocr `:8003`, laya `:8001` (unchanged contracts) | `embd/`, `ocr/`, `laya/` | `test_embd_*` (3), `test_ocr_*` (3), `test_rag_local_*` |
| F-36 | Auth rate limiting + session hardening (fail-closed 503) | `core/rate_limit.py`, `core/sessions.py` | `test_phase2_security`, `test_p25_full_security` |
| F-37 | Media pipeline (images/video/audio transcription fallback, 256 KiB idem cap) | adapters + `dispatch.call_endpoint` + `_execute_media` | `test_media*` (2) |

## Test totals (Stage 0, `rust-dev`)

- Backend: 181 modules (164 top + 17 subdir). Baseline run 2026-11-25: infra BLOCKED (no Postgres; 2135 setup errors, 0 failed, 9 skipped) — see `docs/migration/baseline/BASELINE_REPORT.md`.
- Frontend unit: 62 files (vitest, hermetic, not executed in Stage 0).
- E2E: 68 specs (Playwright, stubbed backend except 5 live-gated specs, not executed in Stage 0).
- No backend pytest CI exists; no markers; ruff/mypy not installed.

## Explicitly NOT FOUND (must not be invented in migration)

LangGraph/agent framework, ARQ/Celery/NATS, S3 object storage, pgvector, outbound webhooks, virtual-key fallback chains, public `/v1/embeddings` or `/v1/audio/*` routes.
