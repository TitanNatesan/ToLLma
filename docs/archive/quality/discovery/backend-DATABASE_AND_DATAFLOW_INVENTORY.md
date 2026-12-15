# BACKEND DATABASE & DATAFLOW INVENTORY (100 tables, code-evidenced)

Engine: `create_engine(DATABASE_URL, pool_pre_ping)` + `SessionLocal` (`db/session.py:9-10`);
`Base/TimestampedModel/SoftDeleteMixin` (`db/base.py:11-25`). Migrations: 15 revisions
(`alembic/versions/*.py`, latest `routing_rel13_key_routing_budgets.py`, `memory_p6_*`, `prompts_embd15_phase3.py`).
Valkey: `services/cache/*` (manager/keys/constants/locks/metrics); Qdrant: `services/kb/qdrant_store.py`;
outbox: `outbox_events`.

## 1. IDENTITY & AUTH (4 tables)

| Table (file:line) | Key columns / purpose | Writers / Readers | Dataflow |
|---|---|---|---|
| users (`user.py:37`) | email unique, pw hash, verified, age_confirmed, deleted_at (soft) | auth router; settings | signup→verify→login→session(Valkey); delete→restore/purge |
| password_reset_tokens (`password_reset.py:16`) | hashed token, single-use, expiry | auth B7 | request→consume→invalidate |
| sessions → Valkey only | `session:{id}`, `user_sessions:{uid}` (`keys.py:84-88`) | login/logout/security | no Postgres table (by design) |
| security_audit (`security_audit.py:70`) | actor, action, ip, result | security router; emit paths | admin reads; append-only |

## 2. API KEYS & ROUTING (6)

api_keys + api_key_policies + api_key_ip_rules + api_key_model_permissions (`models/api_key.py`),
key_routing_configs + routing_decisions (`models/routing.py`). Flow: create(masked+hash)→Valkey ctx
(`keys._cache_key:148`)→auth check tombstone-first→`last_used` touch→policy/IP/model/route enforcement→
spend buckets→tombstone on rotate/delete. Decisions rows feed `_audit_route`.

## 3. MONEY: BUDGETS + LEDGER + AGGREGATES (8)

budget_pools/events/holds (`budgets.py:43-93`); request_logs + export_events (`request_log.py:25-90`);
api_request_logs (gateway view); usage_daily_aggregates (`usage_aggregate.py:21`); outbox_events
(`outbox.py:44`). Flow: estimate→hold row+Valkey reserve→execute→settle/refund→events→ledger row
(direct or outbox→relay→S4)→nightly rollup→aggregates→analytics reads. Retention: `purge_terminal:171`,
`purge_old_events:233`. Costs NULL when unpriced (never 0).

## 4. PROVIDERS / MODELS / CATALOG / REPOSITORY (9)

providers (`provider.py:36`, creds encrypted via `core.crypto`); models (`registered_model.py:98`,
capabilities+endpoints, `CHAT_ENDPOINTS` gate `invoke.py:52`); provider_catalog (`provider_catalog.py`);
model_repository + _sources + _sync_runs (`model_repository.py:28-152`); canonical_model
(`canonical_model.py`). Flow: vendor sync (scheduler)→sources+runs→repository rows→canonical map→pricing
snapshot→Valkey (`repository_*:47-55`)→pipeline resolution→fallback estimator. Embeddings twin:
embedding_models (`embedding_models.py`) + kb_chunk_embeddings + kb_embedding_migrations +
memory_fact_embeddings (`embedding_mappings.py:42-136`).

## 5. CONVERSATIONS / MESSAGES / GENERATIONS (6)

conversations (`conversation.py:20`, active path pointer); messages (`message.py:55`);
message_versions + generation_runs (`message_history.py:16-38`); conversation_search_index
(`search_index.py:19`); conversation_shares (`share.py`). Flow: chat→run row→progress→terminal→message+
version→search index (`search.index_message:60`)→usage totals; branches fork versions; compaction summarizes
via S4. Shares expose token-scoped reads.

## 6. KB (4) + QDRANT (external) + EMBD (external)

knowledge_bases + kb_documents + kb_chunks + kb_ingest_jobs (`kb.py:81-218`). Flow §R4: upload→job→extract
(ocr)→chunk→embed (embd)→Qdrant points + chunk rows→retrieval (Qdrant+filters)→RAG assemble→attribution.
Jobs idempotent (`IdempotentJobStore:444`); sweeper/GDPR purge writes `purge_audit_log`.

## 7. AGENTS / TOOLS / MCP (13)

agents + agent_versions + agent_tool_bindings + agent_kb_bindings + agent_guardrail_bindings
+ agent_runs + agent_steps + agent_approvals + agent_grants (`agents.py:56-404`); tools + mcp_servers
+ tool_credentials + tool_invocations (`tools.py`). Flow §R5: version→publish→grant→invoke→run→steps
(+approvals park)→tools (audit rows)→terminal. Grants scope every step.

## 8. GUARDRAILS (5) + LAYA (external, no tables)

guardrail_policies + guardrail_rules + guardrail_evaluator_configs + guardrail_assignments +
guardrail_triggers (`guardrail.py`). Flow: assignment (global/key/agent scope)→pre-scan (deterministic→laya→
llm/moderation)→action→trigger row→post-scan on completion→notify (dedup). Rust mirrors deterministic eval
in-process (`guardrails.rs:412`).

## 9. PROMPTS / LOGGING / TRACING / SCORES (11)

prompt_templates + prompt_versions + prompt_associations (`prompts.py:43-144`); prompt_logging_settings
+ prompt_logging_key_targets + prompt_logging_key_overrides + prompt_logs (`prompt_logging.py:34-141`);
traces + spans (`tracing.py:42-84`, sanitized); scores (`scores.py:24`, no consumer — B106).
Flow: render pure (no writes); test-compare may call models (usage-tracked); logs via async queue
(hierarchy resolution); retention purge keeps metadata in none-mode.

## 10. PRIVACY / LEGAL / INCIDENTS / GOVERNANCE (13)

consent_records + retention_policies + dsr_requests + dsr_events (`privacy.py:52-211`);
legal_documents + legal_acceptances (`legal.py`); incidents + legal_requests + vulnerability_reports +
complaints + subprocessors (`incidents.py`); provider_policies + abuse_reports (`governance.py`).
Flow: consent→policy→DSR (export/erasure cascades to vectors+logs, audited)→purge; intake (OPEN)→triage
(ADMIN)→case rows.

## 11. ORGS / TEAMS / MEMBERSHIP (10)

organizations + memberships + permission_sets + permission_set_permissions + membership_permission_sets
+ teams + team_memberships + team_permission_sets + invitations + audit_logs (`organization.py:57-111`).
Flow: create→invite (SMTP token)→accept (provision or link)→role/suspend→keys inherit
(`_assignee_active` revokes on suspension)→audit every mutation. Orgs scope: providers, models, keys,
budgets, agents, KB.

## 12. MEMORY / ATTACHMENTS / MISC (8)

memory_facts (`memory.py:35`) + embeddings; attachments (`attachment.py:18`, object store);
benchmark_runs (`benchmark.py:24`); eval_datasets + eval_items + eval_runs (`evals.py`);
notifications (`__init__` scan — notifications model); export_events (covered §3).
Flow: facts versioned on correct; attachments validated (`FileNotSupportedError`) then referenced by messages;
evals queued→worker→results; notifications fire-and-forget.

## 13. VALKEY KEYSPACE (authoritative builders `cache/keys.py:12-118`, TTLs `constants.py`)

`provider:{id}`, `provider_models:{id}`, `provider_validation:{id}`, `provider_refresh_lock:{id}`,
`provider_revalidation:{id}`; `model:{id}`, `repository_model:{k}`, `repository_match:*`, `repository_search:*`;
`conversation:{id}`, `conversation_messages:{id}`, `usage_totals:{cid}:{uid?}`; `generation:{id}`,
`generation_by_conversation:{cid}`; `session:{id}`, `user_sessions:{uid}`, `verify_email:{h}`,
`oauth_state:{s}`, `auth_rate_limit:{scope}:{id}`, `login_attempts:{digest}`; `analytics:{uid}:{digest}`;
spend buckets (Py `limits.py:94-153` / Rust `limits.rs:74-110`): daily/monthly/model/org + reservation +
overbudget flags; idempotency claims (`idempotency.py:113`); probe cache (`probe_cache_key`); locks
(`locks.py`); metrics (`metrics.py`). Rule: Valkey is performance-only — every spend/ledger truth also lands in
Postgres; cache loss degrades to Postgres/S4 snapshot (`SpendSource:55`).

## 14. QDRANT + OBJECT FLOWS

Qdrant collections per KB (`qdrant_store.py`): points carry chunk_id+embedding_model_key; migration dual-writes
two namespaces then cutover flips read key. No host port; backend fails closed on unreachable (RAG empty, chat
continues). Objects (attachments, export files): backend→storage backend (`attachments.py`), referenced by id;
erasure deletes objects+vectors+rows and writes `purge_audit_log`.

## 15. CROSS-SERVICE DATAFLOW SUMMARY (Stage-1 seams → cutover)

S1 gateway → S3 platform: `key-context` (auth), `spend-snapshot`/`budget-reserve|settle|refund` (money),
`provider-entry` (S2 creds). S1/S2 → S4 workspace: `model-entry`/`pricing-snapshot` (resolve),
`ledger-append` (truth), `guardrail-eval` (policy), `summarize` (compact). All `INTERNAL_SERVICE_TOKEN`+
identity, 50ms SLO, fail-closed. Relay: outbox→S4 ledger (`relay_forever`). Truth table: money=Postgres
holds/events+ledger; cache=Valkey (lossy); vectors=Qdrant (rebuildable from chunks); prompts/logs=Postgres
(retention-bounded).
