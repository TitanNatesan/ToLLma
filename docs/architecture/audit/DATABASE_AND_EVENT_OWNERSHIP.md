# Database and Event Ownership

> Source: `backend/src/tollms/models/*.py`, `backend/alembic/versions/*.py` (head `325e07fea96b`), enforcement paths in `api/*/service.py`.
> Convention cited: "every table has one authoritative owning service; no direct cross-service writes."

## 1. Ownership matrix (recommended S1/S2/S3/S4 from Document 4)

| Table(s) | Current purpose | Proposed owner | Other consumers | Access pattern |
|---|---|---|---|---|
| `users`, `password_reset_tokens` | Identity, credentials, deletion schedule | S3 Platform | S1 (session/key-owner verdict, read-only) | S1 reads via key-context/membership APIs; writes only S3 |
| `organizations`, `memberships`, `teams`, `team_memberships`, `permission_sets*`, `invitations`, `audit_logs`, `notifications` | Workspace graph, RBAC, audit | S3 | S1 (membership check), S4 (owner scoping) | Read APIs; audit via async events |
| `api_keys`, `api_key_policies`, `api_key_ip_rules`, `api_key_model_permissions` | Key identity, budgets, IP/model gates | S3 | S1 (context compile, spend) | S1 caches context 30s; writes (rotate/revoke) only S3 |
| `api_request_logs` | Public-plane ledger | S3 (append via S1 ledger-append API) | Analytics rollup | S1 appends through API, never SQL |
| `providers`, `models` (`AIModel`) | Connections + registered models | S3 (mgmt) | S1 (resolve + credentials ref), S2 (decrypted creds per request — passed by S1, never read directly) | S1/S2 receive materialized refs, never query these tables |
| `key_routing_configs`, `routing_decisions` | Routing prefs + decision record | S3 | S1 (read prefs) | Read API |
| `budget_pools`, `budget_events`, `budget_holds` | Pools, breaches, durable holds | S3 (holds) / S4 (agent-run holds reference by bare `run_id`) | S1 (acquire/settle/refund via API) | API only; sweeps owned by S3 scheduler |
| `model_repository`, `model_repository_sources`, `model_repository_sync_runs`, `canonical_model`, `provider_catalog` | Global catalog (unowned today) | S4 Intelligence | S1 (pricing/caps read API) | S1 caches with pricing-pin; sync job in S4 |
| `conversations`, `messages`, `message_versions`, `generation_runs`, `conversation_search_index` | Chat state, tree, FTS | S4 Workspace | S1 (append assistant rows via ledger API; reattach reads via API) | No direct S1 SQL |
| `request_logs`, `usage_daily_aggregates`, `export_events` | Internal ledger + rollups | S4 (S3 reads aggregates for platform analytics) | S1 appends via API; S3 reads rollups | API + outbox events |
| `attachments` | Uploads, extracted text | S4 | S1 (multipart assembly via API) | API |
| `conversation_shares` | Public links | S4 | Edge (share lookups via API + Valkey) | API + cache |
| `knowledge_bases`, `kb_documents`, `kb_chunks`, `kb_ingest_jobs` | RAG corpus + jobs | S4 | Agents (retrieval via API) | API; vectors in Qdrant (below) |
| `embedding_models`, `kb_chunk_embeddings`, `kb_embedding_migrations`, `memory_fact_embeddings` | Embedding registry + PG↔Qdrant join | S4 | Retrieval reads | API |
| `memory_facts` | Facts vault | S4 | Agents (scoped recall) | API with scope gate |
| `agents`, `agent_versions`, `agent_tool_bindings`, `agent_kb_bindings`, `agent_guardrail_bindings`, `agent_runs`, `agent_steps`, `agent_approvals`, `agent_grants` | Agent definitions + durable execution ledger | S4 | S1 (none — agents call S1 as clients) | Internal to S4 |
| `tools`, `mcp_servers`, `tool_credentials`, `tool_invocations` | Tool/MCP registry + invocation record | S4 | Agent worker | Internal to S4 |
| `secrets`, `secret_versions`, `secret_access_events` | BYOK secret store | S3 (credential broker) | S2 (materialized secret per request via S1), S4 (refs only) | S2 never reads tables; receives decrypted material per call |
| `guardrail_policies/rules/evaluator_configs/assignments/triggers` | Policy config + trigger record | S4 (config + evaluators); S1 embeds deterministic subset (compiled snapshot) | S1 (snapshot read) | Snapshot push/pull, never live join |
| `prompt_logging_settings/key_targets/overrides/logs` | Prompt ledger | S4 | S1 (enqueue via API/queue) | Fast-path async, fail-open |
| `prompt_templates/versions/associations` | Prompt versions | S4 | Agents, compaction | Internal to S4 |
| `traces`, `spans` | Distributed trace record | S4 (reader); writers are all services via event API | S1/S2/S3 emit | Append API |
| `scores` | Evaluation scores | S4 | Evals, analytics | Internal to S4 |
| `eval_datasets/items/runs` | Eval harness | S4 | Eval worker (in S4) | Internal to S4 |
| `benchmark_runs` | Benchmark aggregates | S4 | Admin reads | Internal to S4 |
| `consent_records`, `retention_policies`, `dsr_requests/events` | Privacy | S3 | Sweeps in S3 scheduler | Internal to S3 |
| `legal_documents/acceptances`, `provider_policies`, `abuse_reports`, `incidents`, `legal_requests`, `vulnerability_reports`, `complaints`, `subprocessors`, `purge_audit_log`, `security_audit` | Compliance + trust | S3 | Admin/audit reads | Internal to S3 |

## 2. PostgreSQL strategy: shared instance, schema-per-service (NOT database-per-service)

One Postgres 17 instance (current compose `postgres` service) with **separate schemas** (`gateway`, `platform`, `workspace`) and per-service migration ownership. Rationale: zero operational justification today for independent instances (single team, single region, local-first open-source story); schema separation gives unambiguous ownership + per-service `alembic check` without distributed transactions or cross-instance consistency work. Graduate to separate instances only on measured noisy-neighbor or compliance evidence (Document 8, ADR-03).

Migration ownership: each service owns its schema's Alembic chain; shared-enum changes (e.g. `message_role`) are versioned additions coordinated through the contracts repo. Cross-schema FKs are **forbidden**; references are bare UUIDs + read APIs (the codebase already uses this pattern: `kb_chunk_embeddings.chunk_id` was bare UUID until `kb_phase4` tightened it — new cross-service refs stay bare by rule).

## 3. Cross-service reads (no direct table access)

S1 never opens PG connections to S3/S4 tables. Hot-path reads are versioned internal APIs with Valkey caching in S1: `key-context` (30s, current `CONTEXT_TTL_SECONDS`), `model-entry` (24h + pricing-pin invalidation, current `REPOSITORY_MODEL`), `spend-snapshot` (per-request, no cache). Cold paths (admin, analytics) read rollups/leader replicas, never live request tables.

## 4. Event schemas (new; none exist today — outbound webhooks NOT FOUND)

Outbox table per writer schema (`outbox_events`: `id`, `aggregate`, `aggregate_id`, `type`, `payload JSONB`, `occurred_at`, `published_at NULL`). Relay worker publishes to Valkey Streams (upgrade to NATS JetStream only when a second broker consumer exists). Minimal v1 event set:

| Event | Producer | Consumers | Payload |
|---|---|---|---|
| `usage.recorded` | S1 (via S3/S4 ledger-append) | rollup, analytics, budget sweeps | `request_id, key_id, user_id, org_id, provider, model, tokens{6}, costs{6}, latency_ms, streaming, estimated` |
| `key.lifecycle` (`created/rotated/revoked/disabled`) | S3 | S1 (tombstone), audit | `key_id, user_id, org_id, state` |
| `audit.event` | all | S3 audit writer, notify | `actor, action, target, org_id, metadata` |
| `catalog.synced` | S4 | S1 (pricing-pin refresh) | `sync_run_id, created/updated/deactivated, pricing_version` |
| `guardrail.triggered` | S1/S4 | S3 (notify), analytics | `policy_id, action, severity, excerpts_hash` (never raw text — matches current redacted-excerpt behavior) |
| `agentrun.terminal` | S4 | billing reconcile, notify | `run_id, status, total_tokens, total_cost_usd` |

Consistency: at-least-once delivery + idempotent consumers (`request_id`/`event_id` dedupe, matching today's `uq_*_request_delivery` and idempotency patterns). Ordering: per-aggregate causal order only; no global ordering. Accounting correctness comes from the ledger-append API (synchronous, transactional in the owner) — events are for derived views, never for money.

## 5. Valkey / Qdrant / object-store ownership

- **Valkey**: shared instance, **key-prefix ownership** per the existing `services/cache/keys.py` registry (`tollma:<section>:` stays; sections reassigned: `limits/idempotency/gateway*` → S1, `keytomb/session` → S3, `repository/conversation/generation` → S4). Locks keep the `locked_sync` protocol.
- **Qdrant**: owned by S4 (collections `<kind>__<model_key>` unchanged; PG-first authz filter preserved — S1/S2 never touch Qdrant).
- **Object store** (`storage/`, `kb://` URIs): owned by S4; S1 receives bytes/materialized refs, never paths (matches current `Attachment.storage_path` never-serialized rule).

## 6. Migration considerations (data)

No table moves between databases (shared instance), so data migration is schema-rename + grant changes, fully online: create schemas → move tables (`ALTER SCHEMA …`) → per-service roles with schema-scoped grants → deploy readers → cut over. Rollback is reverse grants (single deployable initially, Document 4 §7). The one semantic migration is ledger-append: dual-write (direct SQL + API) behind a flag for one release, then API-only — verified by the existing `test_streaming_usage` exactly-once tests extended across the seam.
