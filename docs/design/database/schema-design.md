# Schema Design

## Conventions

- **Database**: PostgreSQL 17; ORM SQLAlchemy 2.x; migrations Alembic (`backend/alembic/versions/`, 21 revisions, single linear head `sec05_kek_status_index`).
- **Keys**: UUID primary keys (some append-only/event-ledger tables use integer/UUID ids per model definition); explicit FKs with indexes; `ForeignKey` + `relationship()` + `back_populates` on ORM models.
- **Timestamps/soft delete**: `created_at`, `updated_at` on tables; business tables carry `is_deleted`, `deleted_at`, `deleted_by`. Append-only ledgers (prompt logs, guardrail triggers, security audit, outbox events) are immutable by design and may omit soft-delete.
- **Partial uniqueness**: personal vs org scopes use partial unique indexes, e.g. provider name uniqueness `(user_id, name) WHERE org_id IS NULL` and `(org_id, name) WHERE org_id IS NOT NULL`; API keys org-name-live, one primary personal key per user, one default personal key per user; message sibling version uniqueness for non-root families; outbox money events `(request_id, type) WHERE request_id IS NOT NULL AND type IN ('usage.recorded','hold.settled','hold.refunded')`.
- **Secrets**: never stored plaintext. Provider credentials and prompt-log bodies use Fernet KEK envelopes (`core/crypto.py`); tool/agent secrets use versioned encrypted secret rows; API keys store SHA-256 hash only; session/auth state lives in Valkey, not tables (no sessions table).
- **Transactions**: `get_db()` session never commits; feature services own commits. Outbox `append_event` is same-transaction and never commits; one committer per request for money authority (`MONEY-002` design rule). Best-effort ledger branches use savepoints/isolated commits where documented.

## Domain table inventory (100 tables / 41 model modules)

| Model module | Tables |
|---|---|
| `user.py`, `organization.py` | `users`, `organizations`, `memberships`, `invitations`, `permission_sets`, `permission_set_permissions`, `membership_permission_sets`, `teams`, `team_memberships`, `team_permission_sets`, `notifications`, `audit_logs` |
| `password_reset.py` | `password_reset_tokens` |
| `api_key.py` | `api_keys`, `api_key_policies`, `api_key_ip_rules`, `api_key_model_permissions`, `api_request_logs` |
| `budgets.py`, `outbox.py`, `usage_aggregate.py` | `budget_pools`, `budget_events`, `budget_holds`, `outbox_events`, `usage_daily_aggregates` |
| `provider.py`, `registered_model.py`, `provider_catalog.py`, `canonical_model.py`, `model_repository.py`, `embedding_models.py` | `providers`, `models`, `provider_catalog`, `canonical_model`, `model_repository`, `model_repository_sources`, `model_repository_sync_runs`, `embedding_models` |
| `routing.py` | `key_routing_configs`, `routing_decisions` |
| `conversation.py`, `message.py`, `message_history.py`, `attachment.py`, `share.py`, `search_index.py`, `request_log.py` | `conversations`, `messages`, `message_versions`, `generation_runs`, `attachments`, `conversation_shares`, `conversation_search_index`, `request_logs`, `export_events` |
| `kb.py`, `memory.py`, `embedding_mappings.py` | `knowledge_bases`, `kb_documents`, `kb_chunks`, `kb_ingest_jobs`, `kb_chunk_embeddings`, `kb_embedding_migrations`, `memory_facts`, `memory_fact_embeddings` |
| `agents.py`, `tools.py`, `secrets.py` | `agents`, `agent_versions`, `agent_tool_bindings`, `agent_kb_bindings`, `agent_guardrail_bindings`, `agent_runs`, `agent_steps`, `agent_approvals`, `agent_grants`, `tools`, `mcp_servers`, `tool_credentials`, `tool_invocations`, `secrets`, `secret_versions`, `secret_access_events` |
| `guardrail.py`, `evals.py`, `scores.py`, `benchmark.py`, `prompts.py`, `prompt_logging.py`, `tracing.py` | `guardrail_policies`, `guardrail_rules`, `guardrail_evaluator_configs`, `guardrail_assignments`, `guardrail_triggers`, `eval_datasets`, `eval_items`, `eval_runs`, `scores`, `benchmark_runs`, `prompt_templates`, `prompt_versions`, `prompt_associations`, `prompt_logs`, `prompt_logging_settings`, `prompt_logging_key_targets`, `prompt_logging_key_overrides`, `traces`, `spans` |
| `privacy.py`, `legal.py`, `security_audit.py`, `incidents.py`, `governance.py`, `purge_audit.py` | `consent_records`, `retention_policies`, `dsr_requests`, `dsr_events`, `legal_documents`, `legal_acceptances`, `legal_requests`, `security_audit`, `incidents`, `vulnerability_reports`, `complaints`, `subprocessors`, `provider_policies`, `abuse_reports`, `purge_audit_log` |

## Core invariants

- **Tenant ownership XOR**: personal rows have `user_id` set and `org_id` null; org rows have `org_id` set. `prompt_logging_settings`, `retention_policies`, and `scores` enforce XOR checks; queries pin workspace scope and return 404 on cross-workspace access.
- **Conversation ownership**: conversations/messages/attachments/shares always belong to a user, never org/team; usage events/request logs carry server-derived `org_id` from the resolving key.
- **Organization invariants**: exactly one root user per active org; root transfer/cascade protections; suspend/removal revokes org keys; deletion requires zero members.
- **Message tree**: `messages.parent_message_id` self-FK `SET NULL`; `version_number >= 1` CHECK; no-self-parent CHECK; sibling unique `(conversation_id, parent_message_id, version_number)` with roots service-sequenced (Postgres NULL distinct); `conversations.active_leaf_message_id` FK `SET NULL`; partial unique active assistant index per conversation; `client_key` unique per user for idempotent message adoption.
- **Budget holds**: scopes `user|org|key|agent`, statuses `held|settled|refunded|expired`, `amount_micros > 0`, idempotent `request_id` partial unique; `run_id` FK to `agent_runs`;
- **Outbox**: `MONEY_TYPES` partial unique `(request_id, type)` adoption; event payload JSONB carries usage/cost/money data; ledger rows are separate (`api_request_logs`, `request_logs`, `messages`).
- **Prompt logs**: workspace XOR scope; encrypted input/output/text fields; `expires_at` set at capture from setting retention (no restamp on later changes); trace/session/cost/token/level/status columns nullable for pre-migration history (`NULL` = unknown, never zero).
- **Traces/spans**: span `kind` CHECK over 13 values (`request`, `agent`, `step`, `model`, `tool`, `ocr`, `embedding`, `retrieval`, `guardrail`, `usage`, `cost`, `latency`, `error`); `FORBIDDEN_KEY_PARTS` enforced in application code for refs-only payloads.
- **Provider catalog/model repository**: sync-owned rows never hand-edited; association key `model_key = {provider-slug}/{provider-model-id}`; canonical links set only when resolved; canonical disappearance sets NULL link, never deletes; failed sync preserves last-known-good.
- **Secrets**: provider credential fields encrypted string envelopes; provider `kek_version`/status index introduced by `sec04_credential_kek`/`sec05_kek_status_index`; tool/agent secrets version rows append-only with purpose-only access events.
- **Legal documents**: immutable published rows (no update/delete routes), acceptance rows idempotent on document hash; legal-hold flag on incidents blocks all account purges.

## Migration history landmarks

Base squashed `229b12f96076_initial_schema_consolidated` → conversation tree (`38aa765cebc8`) → summary role (`c41d7e2a9b03`) → capability flags (`c986cb801cce`) → routing/budgets/holds (`routing_rel13_key_routing_budgets`) → prompts/embeddings (`prompts_embd15_phase3`) → KB tables (`kb_phase4_tables`) → agents/tools/secrets (`agents_p5_models`) → memory (`memory_p6_models`, widenable checks) → owner scope (`embd_owner_scope`) → eval attempts (`262c5b5bc23a_p1_eval_run_attempts`) → scoped idempotency (`325e07fea96b_p1_scoped_idempotency`) → outbox table (internal revision) → credential KEK (`sec04_credential_kek`) → hold FK/request id (`db03`, `db05`) → missing FK indexes (`db02_db11_missing_fk_indexes`) → index debt close (`db12_index_debt_close`) → head `sec05_kek_status_index`.

Every DB object created by a migration must be declared in metadata (including partial indexes) so `alembic check` reports no operations. Applied migrations are never edited (docstrings only); changes are additive with downgrade functions.
