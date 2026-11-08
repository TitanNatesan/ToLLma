# ToLLma V2 — Database ERD (PROPOSED)

> DESIGN-ONLY. Nothing here exists yet. Every table below is **PROPOSED**.
> Existing (EXISTS) objects are cited as `path:line` anchors only for reuse.
> Global model rules per `.opencode/rules/database.md`: every table gets
> `id UUID PK`, `created_at`, `updated_at`; business tables also get
> `is_deleted`, `deleted_at`, `deleted_by` — **except** tables explicitly
> marked IMMUTABLE (no soft-delete columns, no UPDATE/DELETE path).

## Verified anchors (EXISTS — reuse, don't duplicate)

| Anchor | Location |
|---|---|
| Thin routers `api/*/router.py` pattern | EXISTS `backend/src/tollms/api/keys/router.py:27`, `api/conversations/router.py:30`, `api/guardrails/router.py` |
| Error envelope `{success:false, error:{code,message,retryable,timestamp}}` + `ErrorCode` | EXISTS `backend/src/tollms/core/exceptions.py:1` (`ErrorCode` at `:22`) |
| 404-oracle (strangers/non-members get 404, never 403) | EXISTS `backend/src/tollms/api/orgs/common/guards.py:357` (`_member_org`), `:366` (`_require_perm`) |
| Key routes prefix `/api/v1/keys` | EXISTS `backend/src/tollms/api/keys/router.py:27` |
| Conversation routes prefix `/api/v1/conversations` | EXISTS `backend/src/tollms/api/conversations/router.py:30` |
| Trigger cursor pagination (`limit` + `cursor` → `X-Next-Cursor`) | EXISTS `backend/src/tollms/api/guardrails/router.py:119` |
| `PromptLog` model | EXISTS `backend/src/tollms/models/prompt_logging.py:137` |
| `Score` model (eval results sink) | EXISTS `backend/src/tollms/models/scores.py:21` |
| `Team` / `TeamMembership` models | EXISTS `backend/src/tollms/models/organization.py:149` |
| Provider credentials encrypted (`credentials_encrypted`, Fernet via `core/crypto.py`) | EXISTS `backend/src/tollms/models/provider.py:79` |

## Ownership convention (applies to all owner-scoped PROPOSED tables)

- `owner_user_id UUID NULLABLE FK → users.id`, `owner_org_id UUID NULLABLE FK → organizations.id`
- `CHECK ((owner_user_id IS NULL) <> (owner_org_id IS NULL))` — exactly one set (user XOR org).
- Personal scope = `owner_user_id` set; org workspace = `owner_org_id` set.
- Per-scope name uniqueness = partial unique indexes:
  `UNIQUE (owner_user_id, name) WHERE owner_user_id IS NOT NULL AND is_deleted = false`,
  `UNIQUE (owner_org_id, name) WHERE owner_org_id IS NOT NULL AND is_deleted = false`.
- Cross-owner access returns **404, never 403** (404-oracle, per `guards.py:357`).
- Tenant filter FIRST in every query (`owner_*` / `org_id` / `scope_*` predicate before anything else).

## What stays in PG vs Qdrant

- **PG (source of truth):** all metadata, lifecycle/status, configs, bindings, logs,
  hashes, ids, budgets, approvals, grants. Vectors NEVER in PG.
- **Qdrant (vectors only):** chunk embeddings + memory-fact embeddings.
  PG rows hold `qdrant_point_id UUID UQ`; Qdrant payload mirrors tenant/routing fields.
- **Existing sinks reused:** request/response bodies → EXISTS `PromptLog`
  (`prompt_logging.py:137`); eval scores → EXISTS `Score` (`scores.py:21`);
  request metrics → existing `request_logs`; notifications → existing `notifications` table.

---

## PROPOSED tables

### 1. `key_routing_configs` (PROPOSED)

Purpose: per-API-key model-routing switch + preferences. One row per key max.

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `api_key_id` | UUID NOT NULL UQ FK → api_keys.id | `UNIQUE(api_key_id)`; `ON DELETE CASCADE` |
| `enabled` | BOOL NOT NULL DEFAULT false | routing off by default |
| `default_model` | JSONB NULLABLE | e.g. `{"model_id": "…", "provider_id": "…"}` |
| `prefs` | JSONB NOT NULL DEFAULT `'{}'` | cost/quality/latency weights, e.g. `{"cost":0.5,"quality":0.3,"latency":0.2}` |
| `allow_user_override` | BOOL NOT NULL DEFAULT true | caller may pass explicit model |
| `created_at` / `updated_at` | TIMESTAMP | no soft-delete (lifecycle follows key) |

Indexes: `UNIQUE(api_key_id)`; FK index on `api_key_id`.
Tenant: inherits key's tenant (key is already user- or org-scoped).
Retention: deleted with key (CASCADE).

### 2. `routing_decisions` (PROPOSED, IMMUTABLE log)

Purpose: append-only audit of each routing choice. No UPDATE/DELETE API.

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `api_key_id` | UUID NOT NULL FK → api_keys.id | `ON DELETE SET NULL`? No — `RESTRICT`-ish: keep log; use `SET NULL` only if key hard-deleted. Default: `ON DELETE SET NULL` + keep row. Simpler: `NOT NULL`, keys are soft-deleted so FK stays. |
| `request_id` | TEXT NOT NULL | joins to `request_logs` / gateway trace |
| `candidates` | JSONB NOT NULL | `[{model_id, score, cost_usd, …}]` |
| `selected_model` | TEXT NOT NULL | model id chosen |
| `reasons` | JSONB NOT NULL | weight breakdown / rule hits |
| `latency_ms` | INT NOT NULL | routing overhead only |
| `created_at` | TIMESTAMP | no `updated_at`, no soft-delete |

Indexes: `(api_key_id, created_at)`, `UNIQUE(request_id)` (one decision per request).
Retention: time-based (e.g. 13 months, same as request logs); bulk purge by `created_at`.

### 3. `prompt_templates` (PROPOSED, soft-delete)

Purpose: named prompt, versioned via `prompt_versions`.

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `owner_user_id` / `owner_org_id` | UUID NULLABLE FKs | XOR CHECK |
| `name` | TEXT NOT NULL | UQ per scope (partial indexes, see convention) |
| `description` | TEXT NULLABLE | |
| `variable_schema` | JSONB NOT NULL DEFAULT `'{}'` | `{var: {type, required, default}}` |
| `current_version_id` | UUID NULLABLE FK → prompt_versions.id | set on publish; NULL = draft-only |
| `is_archived` | BOOL NOT NULL DEFAULT false | archived ≠ deleted |
| `created_at` / `updated_at` + soft-delete cols | | business table |

Indexes: partial UQs per scope; `(owner_org_id)`, `(owner_user_id)`, `created_at`.
Checks: XOR owner; `current_version_id` must belong to this template (enforced in service, not DB).

### 4. `prompt_versions` (PROPOSED, IMMUTABLE)

Purpose: immutable snapshot. No UPDATE/DELETE. New content = new row.

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `template_id` | UUID NOT NULL FK → prompt_templates.id `ON DELETE CASCADE` | |
| `version_no` | INT NOT NULL | `UNIQUE(template_id, version_no)` |
| `system_text` | TEXT NULLABLE | |
| `user_template` | TEXT NOT NULL | `{{var}}` placeholders |
| `params` | JSONB NOT NULL DEFAULT `'{}'` | temperature, max_tokens, … |
| `sha256` | TEXT NOT NULL | hash of canonical content; dupe guard |
| `status` | TEXT NOT NULL DEFAULT `'draft'` | `draft\|published\|archived` CHECK (same lifecycle + pointer rules as §12) |
| `published_at` | TIMESTAMPTZ NULLABLE | immutability anchor (see §12); service rejects writes once set |
| `created_by` | UUID NOT NULL FK → users.id | |
| `created_at` | TIMESTAMP | no `updated_at`, no soft-delete |

Indexes: `UNIQUE(template_id, version_no)`, `(template_id, created_at)`, `(sha256)`.
Note: `prompt_templates.current_version_id` may reference only a same-template row with
`status='published'` (service CHECK + test, mirrors `agents.active_version_id`).

### 5. `prompt_associations` (PROPOSED)

Purpose: which prompt version fills which agent-version slot.

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `agent_version_id` | UUID NOT NULL FK → agent_versions.id `ON DELETE CASCADE` | |
| `prompt_version_id` | UUID NOT NULL FK → prompt_versions.id `ON DELETE RESTRICT` | never orphan a referenced prompt |
| `slot` | TEXT NOT NULL DEFAULT `'default'` | e.g. `system`, `planner`, `critic` |
| `created_at` / `updated_at` | | |

Constraints: `UNIQUE(agent_version_id, prompt_version_id, slot)`.
Indexes: `(agent_version_id)`, `(prompt_version_id)`.

### 6. `knowledge_bases` (PROPOSED, soft-delete)

Purpose: RAG corpus; retrieval-configured.

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `owner_user_id` / `owner_org_id` | UUID NULLABLE FKs | XOR CHECK |
| `name` | TEXT NOT NULL | UQ per scope |
| `embedding_model_id` | UUID NOT NULL FK → embedding_models.id | |
| `chunking_config` | JSONB NOT NULL DEFAULT `'{}'` | `{strategy, size, overlap}` |
| `retrieval_config` | JSONB NOT NULL DEFAULT `'{}'` | `{top_k, score_threshold, filters}` |
| soft-delete + timestamps | | |

Indexes: partial UQs per scope; `(embedding_model_id)`.

### 7. `kb_documents` (PROPOSED, versioned rows)

Purpose: uploaded file; **new version = new row**, old retained per retention.

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `kb_id` | UUID NOT NULL FK → knowledge_bases.id `ON DELETE CASCADE` | |
| `filename` | TEXT NOT NULL | |
| `mime` | TEXT NOT NULL | allowlist validated in service |
| `size_bytes` | BIGINT NOT NULL CHECK `> 0` | + service-level max |
| `storage_uri` | TEXT NOT NULL | object-store key, never public URL |
| `content_hash` | TEXT NOT NULL | SHA-256, duplicate detection: `UNIQUE(kb_id, content_hash)` |
| `version_no` | INT NOT NULL | `UNIQUE(kb_id, filename, version_no)` |
| `status` | TEXT NOT NULL | `uploaded\|extracting\|chunking\|embedding\|ready\|failed` CHECK |
| `error` | TEXT NULLABLE | failure detail when `failed` |
| timestamps | | no soft-delete (status + retention purge instead) |

Indexes: `(kb_id, status)`, `(kb_id, filename, version_no) UQ`, `(kb_id, content_hash) UQ`.

### 8. `kb_chunks` (PROPOSED)

Purpose: chunk metadata + display text. **Vectors live ONLY in Qdrant; the per-model point
mapping lives in §8b `kb_chunk_embeddings` (one chunk → N embedding rows, one per model).**

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `doc_id` | UUID NOT NULL FK → kb_documents.id `ON DELETE CASCADE` | |
| `chunk_no` | INT NOT NULL | `UNIQUE(doc_id, chunk_no)` |
| `chars` | TEXT NOT NULL | chunk text stays in PG (retrieval display + audit) |
| `token_count` | INT NOT NULL CHECK `>= 0` | |
| `metadata_` | JSONB NOT NULL DEFAULT `'{}'` | doc+chunk level (`page`, `section`, …) |
| `status` | TEXT NOT NULL | pipeline state for the KB's CURRENT read model: `pending\|embedded\|failed` CHECK |
| timestamps | | |

Indexes: `UNIQUE(doc_id, chunk_no)`, `(doc_id, status)`.

### 8b. `kb_chunk_embeddings` (PROPOSED, migration backbone)

Purpose: one row per (chunk, embedding model). Enables dual-write, backfill, validation,
cutover, rollback, and retirement WITHOUT touching chunk rows or mixing spaces.

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `chunk_id` | UUID NOT NULL FK → kb_chunks.id `ON DELETE CASCADE` | |
| `embedding_model_id` | UUID NOT NULL FK → embedding_models.id `ON DELETE RESTRICT` | never delete a model row with live mappings |
| `collection_name` | TEXT NOT NULL | denormalized (e.g. `kb_chunks__e5-large-v2`); validated against registry at write |
| `point_id` | UUID NOT NULL UQ | Qdrant point id for THIS space |
| `indexing_status` | TEXT NOT NULL DEFAULT `'queued'` | `queued\|indexed\|failed\|stale` CHECK (`stale` = superseded by cutover, pending retirement) |
| `error` | TEXT NULLABLE | last embed/upsert failure |
| `created_at` | TIMESTAMP | no updated_at (status transitions append-equivalent via `indexed_at` below) |
| `indexed_at` | TIMESTAMPTZ NULLABLE | set on confirmed Qdrant upsert |

Constraints: `UNIQUE(chunk_id, embedding_model_id)` — exactly one point per chunk per space.
Indexes: `(chunk_id)`, `(embedding_model_id, indexing_status)` (backfill/validation scans),
`UNIQUE(point_id)`.

**Embedding migration protocol (no destructive replacement):**
1. Register new `embedding_models` row (`is_active=false`); create `kb_chunks__<new_key>` collection.
2. Insert `kb_chunk_embeddings` rows (`queued`) for the new model; record `kb_embedding_migrations`
   row (§8c, `state=in_progress`); backfill job embeds + upserts, flips rows to `indexed`.
3. Dual-write: new/changed chunks write BOTH read-model and target-model rows during migration.
4. Validate: every chunk has an `indexed` row for the new model (count compare) + spot self-checks
   (re-embed sample ⇒ cosine ≈ 1.0 against stored point via payload read-back) + eval-set recall
   parity (P3 harness) before cutover. Validation results stored on the migration row.
5. Cutover: single UPDATE `knowledge_bases.embedding_model_id` → new model (read path resolves
   collection + mapping rows for the pinned model only). Old rows flip to `stale` (not deleted).
6. Rollback: UPDATE the pin back; `stale` rows remain queryable until retired. No re-embed needed.
7. Retirement: after retention window with no rollback, drop old collection offline + delete `stale`
   mapping rows. Old `embedding_models` row deactivated, never hard-deleted while referenced.

### 8c. `kb_embedding_migrations` (PROPOSED)

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `kb_id` | UUID NOT NULL FK → knowledge_bases.id `ON DELETE CASCADE` | |
| `from_model_id` | UUID NOT NULL FK → embedding_models.id `RESTRICT` | |
| `to_model_id` | UUID NOT NULL FK → embedding_models.id `RESTRICT` | CHECK `from <> to` |
| `state` | TEXT NOT NULL DEFAULT `'in_progress'` | `in_progress\|validated\|cut_over\|rolled_back\|retired` CHECK |
| `total_chunks` / `indexed_chunks` | INT NOT NULL DEFAULT 0 | backfill progress |
| `validation` | JSONB NULLABLE | `{count_ok, spot_cosine_min, recall_parity, checked_at}` |
| `cut_over_at` | TIMESTAMPTZ NULLABLE | |
| timestamps | | |

Indexes: `(kb_id, state)`, `UNIQUE(kb_id, to_model_id)` (one live migration per target).

### 9. `kb_ingest_jobs` (PROPOSED, restart-aware)

Purpose: durable ingest pipeline state; workers claim by `idempotency_key`.

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `doc_id` | UUID NOT NULL FK → kb_documents.id `ON DELETE CASCADE` | |
| `state` | TEXT NOT NULL DEFAULT `'queued'` | `queued\|running\|done\|failed` CHECK |
| `attempt` | INT NOT NULL DEFAULT 0 | incremented on each claim |
| `last_error` | TEXT NULLABLE | |
| `idempotency_key` | TEXT NOT NULL UQ | client or pipeline key; 24h+ TTL semantics in service |
| timestamps | | heartbeat via `updated_at` (stale `running` = reclaimable after N min) |

Indexes: `UNIQUE(idempotency_key)`, `(state, updated_at)` (reclaim scan), `(doc_id)`.

### 10. `embedding_models` (PROPOSED, shared catalog)

Purpose: registry of embedding models; drives Qdrant collection config.

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `model_key` | TEXT NOT NULL UQ | e.g. `'e5-large-v2'` |
| `provider` | TEXT NOT NULL | `local\|external` CHECK |
| `dimensions` | INT NOT NULL CHECK `> 0` | |
| `metric` | TEXT NOT NULL | `cosine\|dot` CHECK |
| `modalities` | TEXT[] NOT NULL DEFAULT `'{text}'` | |
| `query_prefix` | TEXT NOT NULL DEFAULT `''` | e.g. e5 `"query: "` |
| `doc_prefix` | TEXT NOT NULL DEFAULT `''` | e.g. e5 `"passage: "` |
| `normalize` | BOOL NOT NULL DEFAULT true | L2-normalize before upsert |
| `version` | TEXT NOT NULL DEFAULT `'1'` | model weights version |
| `is_active` | BOOL NOT NULL DEFAULT true | |
| timestamps | | no soft-delete; deactivate via `is_active` |

Indexes: `UNIQUE(model_key)`, `(is_active)`.

### 11. `agents` (PROPOSED, soft-delete)

Purpose: agent identity; versions hold behavior.

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `owner_user_id` / `owner_org_id` | UUID NULLABLE FKs | XOR CHECK |
| `name` | TEXT NOT NULL | UQ per scope |
| `description` | TEXT NULLABLE | |
| `visibility` | TEXT NOT NULL DEFAULT `'private'` | `private\|org` CHECK |
| `active_version_id` | UUID NULLABLE FK → agent_versions.id | set on publish/rollback; NULL = no published version yet. Service CHECK: referenced row must belong to this agent AND have `status='published'` |
| soft-delete + timestamps | | |

Indexes: partial UQs per scope.

### 12. `agent_versions` (PROPOSED, IMMUTABLE after publish)

Purpose: immutable behavior snapshot. Publish/rollback = pointer moves on the parent
(`agents.active_version_id`), never edits.

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `agent_id` | UUID NOT NULL FK → agents.id `ON DELETE CASCADE` | |
| `version_no` | INT NOT NULL | `UNIQUE(agent_id, version_no)` |
| `instructions` | TEXT NOT NULL | system instructions |
| `model_config` | JSONB NOT NULL | `{mode: explicit\|routing, model_id?, routing_prefs?}` |
| `memory_config` | JSONB NOT NULL DEFAULT `'{}'` | recall/write policy |
| `execution_limits` | JSONB NOT NULL | `{max_iterations, max_tool_calls, max_cost_usd, max_duration_s}` |
| `status` | TEXT NOT NULL DEFAULT `'draft'` | `draft\|published\|archived` CHECK |
| `published_at` | TIMESTAMPTZ NULLABLE | set once on first publish; NOT NULL iff `status <> 'draft'`. Immutability anchor: service rejects ANY write to rows with `published_at IS NOT NULL` (422 `IMMUTABLE_VERSION`); regression tests attempt UPDATE/DELETE paths |
| `created_by` | UUID NOT NULL FK → users.id | |
| `created_at` | TIMESTAMP | no `updated_at`, no soft-delete |

Indexes: `UNIQUE(agent_id, version_no)`, `(agent_id, status)`.

**Version lifecycle (agents + prompt_versions, shared):** `draft` (mutable; at most one open
draft per agent/template, service-enforced) → `publish(version_no)` (validates bindings resolve
+ limits sane; sets `status='published'`, `published_at=now()`, moves the parent pointer
`agents.active_version_id` / `prompt_templates.current_version_id`) → later edits create a NEW
draft row (copy-on-write, `version_no = max+1`); `publish` may target an older published row
(= rollback: pointer move only, history untouched); `archive` (`published→archived`, terminal:
hidden from pickers, runs/invokes referencing it rejected 409). Allowed transitions only:
`draft→published`, `published→archived`. Pointer invariant (service CHECK + test): the parent
pointer may reference only a same-parent row with `status='published'`. All FKs into published
version rows are `RESTRICT`; version rows are never hard-deleted while referenced.

### 13. `agent_tool_bindings` (PROPOSED)

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `agent_version_id` | UUID NOT NULL FK → agent_versions.id `ON DELETE CASCADE` | |
| `tool_id` | UUID NOT NULL FK → tools.id `ON DELETE RESTRICT` | |
| `config` | JSONB NOT NULL DEFAULT `'{}'` | per-agent tool config (timeouts, allowlist) |
| timestamps | | |

Constraints: `UNIQUE(agent_version_id, tool_id)`.

### 14. `agent_kb_bindings` (PROPOSED)

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `agent_version_id` | UUID NOT NULL FK → agent_versions.id `ON DELETE CASCADE` | |
| `kb_id` | UUID NOT NULL FK → knowledge_bases.id `ON DELETE RESTRICT` | |
| `retrieval_override` | JSONB NULLABLE | per-agent `top_k`/threshold override |
| timestamps | | |

Constraints: `UNIQUE(agent_version_id, kb_id)`.

### 15. `agent_guardrail_bindings` (PROPOSED)

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `agent_version_id` | UUID NOT NULL FK → agent_versions.id `ON DELETE CASCADE` | |
| `policy_id` | UUID NOT NULL FK → guardrail_policies.id `ON DELETE RESTRICT` | EXISTS policy table reused |
| timestamps | | |

Constraints: `UNIQUE(agent_version_id, policy_id)`.

### 16. `agent_runs` (PROPOSED)

Purpose: one execution of an agent version; optionally attached to a conversation.
**Attribution is explicit columns — no polymorphic ownership.** Every authorization and audit
query filters these directly.

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `agent_version_id` | UUID NOT NULL FK → agent_versions.id `ON DELETE RESTRICT` | keep history |
| `agent_id` | UUID NOT NULL FK → agents.id `ON DELETE CASCADE` | denormalized for scope queries (must match version's agent; service CHECK) |
| `owner_user_id` / `owner_org_id` | UUID NULLABLE FKs | XOR tenant scope, copied from `agents` at invoke (service CHECK equality); drives authz + retention |
| `initiated_by_user_id` | UUID NOT NULL FK → users.id `ON DELETE SET NULL`? No — audit identity must survive: `NOT NULL`, users are soft-deleted so FK stays | human (or service account) that invoked |
| `api_key_id` | UUID NULLABLE FK → api_keys.id `ON DELETE SET NULL` | set for public `POST /v1/agents/{id}/invoke`; NULL = session-auth UI/test run |
| `conversation_id` | UUID NULLABLE FK → conversations.id `ON DELETE SET NULL` | EXISTS conversations reused |
| `trace_id` | TEXT NOT NULL | joins PROPOSED `traces` + EXISTS PromptLog rows |
| `status` | TEXT NOT NULL DEFAULT `'queued'` | `queued\|running\|awaiting_approval\|cancelled\|succeeded\|failed` CHECK |
| `idempotency_key` | TEXT NOT NULL UQ | replay-safe invoke |
| `total_tokens` | INT NOT NULL DEFAULT 0 | rollup from steps |
| `total_cost_usd` | NUMERIC(12,6) NOT NULL DEFAULT 0 | |
| `latency_ms` | INT NULLABLE | end-to-end |
| `started_at` / `finished_at` | TIMESTAMPTZ NULLABLE | lifecycle timestamps (`finished_at` set on terminal state) |
| `error_code` | TEXT NULLABLE | maps to EXISTS `ErrorCode` values |
| `cancelled_by` | UUID NULLABLE FK → users.id | |
| timestamps | | no soft-delete (history) |

Authorization without ambiguity: session runs → owner scope + `initiated_by` must hold agent
`runner` grant/perm; public invoke → `api_key_id` owner scope must equal run owner scope AND key
must hold `runner` grant on the agent (checked at invoke, re-checked per billable step so
mid-run revocation stops the run). Audit queries: runs-by-user (`initiated_by_user_id`), runs-by-key
(`api_key_id`), runs-by-tenant (`owner_*`), runs-by-version — all single-column filters.

Indexes: `UNIQUE(idempotency_key)`, `(agent_version_id, created_at)`, `(conversation_id)`, `(status, created_at)`, `(owner_org_id, created_at)`, `(owner_user_id, created_at)`, `(api_key_id, created_at)`.

### 17. `agent_steps` (PROPOSED)

Purpose: step ledger. **NO request/response bodies — reference PromptLog/trace ids only.**

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `run_id` | UUID NOT NULL FK → agent_runs.id `ON DELETE CASCADE` | |
| `seq` | INT NOT NULL | `UNIQUE(run_id, seq)` |
| `kind` | TEXT NOT NULL | `llm\|tool\|retrieval\|memory\|approval` CHECK |
| `status` | TEXT NOT NULL | `queued\|running\|succeeded\|failed\|skipped` CHECK |
| `prompt_log_id` | UUID NULLABLE FK → prompt_logs.id | EXISTS PromptLog body ref |
| `trace_id` | TEXT NULLABLE | joins to PROPOSED `traces` |
| `latency_ms` | INT NULLABLE | |
| `tokens` | JSONB NULLABLE | `{in, out}` |
| `cost_usd` | NUMERIC(12,6) NULLABLE | |
| `error_code` | TEXT NULLABLE | |
| timestamps | | |

Indexes: `UNIQUE(run_id, seq)`, `(run_id)`, `(prompt_log_id)`.

### 18. `agent_approvals` (PROPOSED)

Purpose: human-in-the-loop gates for high-risk tool calls.

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `run_id` | UUID NOT NULL FK → agent_runs.id `ON DELETE CASCADE` | |
| `step_id` | UUID NULLABLE FK → agent_steps.id `ON DELETE SET NULL` | |
| `status` | TEXT NOT NULL DEFAULT `'pending'` | `pending\|approved\|rejected\|expired` CHECK |
| `requested_by` | UUID NOT NULL | user or system id requesting |
| `decided_by` | UUID NULLABLE FK → users.id | |
| `expires_at` | TIMESTAMP NULLABLE | expiry → `expired` via sweeper |
| timestamps | | |

Indexes: `(run_id, status)`, `(status, expires_at)` (expiry scan).

### 19. `agent_grants` (PROPOSED)

Purpose: share an agent with a user or a team.

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `agent_id` | UUID NOT NULL FK → agents.id `ON DELETE CASCADE` | |
| `grantee_user_id` | UUID NULLABLE FK → users.id | |
| `grantee_team_id` | UUID NULLABLE FK → teams.id | EXISTS `Team` (`organization.py:149`) |
| `role` | TEXT NOT NULL | `viewer\|editor\|runner` CHECK |
| timestamps | | |

Checks: `CHECK ((grantee_user_id IS NULL) <> (grantee_team_id IS NULL))` — exactly one grantee.
Constraints: `UNIQUE(agent_id, grantee_user_id)`, `UNIQUE(agent_id, grantee_team_id)` (partial where non-null, or composite with nulls-not-distinct — use two partial UQs).

### 20. `tools` (PROPOSED, soft-delete)

Purpose: HTTP or MCP tool definition; secrets never stored here.

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `owner_user_id` / `owner_org_id` | UUID NULLABLE FKs | XOR CHECK |
| `kind` | TEXT NOT NULL | `http\|mcp` CHECK |
| `name` | TEXT NOT NULL | UQ per scope |
| `mcp_server_id` | UUID NULLABLE FK → mcp_servers.id `ON DELETE RESTRICT` | REQUIRED iff `kind='mcp'`; MUST be NULL iff `kind='http'` (service CHECK + test). Tenant compatibility: tool and server must share owner scope (service check, 422) |
| `schema_` | JSONB NOT NULL | JSON-Schema of args; validated in service (name `schema_` — `schema` is reserved) |
| `timeout_s` | INT NOT NULL DEFAULT 30 CHECK `> 0` | |
| `max_concurrency` | INT NOT NULL DEFAULT 5 CHECK `> 0` | |
| `risk` | TEXT NOT NULL DEFAULT `'low'` | `low\|high` CHECK; high ⇒ approval flow |
| `approval_required` | BOOL NOT NULL DEFAULT false | high-risk tools set true |
| soft-delete + timestamps | | |

Indexes: partial UQs per scope; `(kind)`.

### 21. `mcp_servers` (PROPOSED)

Purpose: MCP endpoint registry; tools of `kind=mcp` reference these.

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `owner_user_id` / `owner_org_id` | UUID NULLABLE FKs | XOR CHECK |
| `name` | TEXT NOT NULL | UQ per scope |
| `base_url` | TEXT NOT NULL | validated https (except loopback dev) |
| `transport` | TEXT NOT NULL | `sse\|streamable-http` CHECK |
| `secret_id` | UUID NULLABLE FK → secrets.id `ON DELETE RESTRICT` | server auth (bearer/key); NULL = anonymous |
| `timeout_s` | INT NOT NULL DEFAULT 30 CHECK `> 0` | |
| soft-delete + timestamps | | |

Relationship: `tools` of `kind='mcp'` carry `mcp_server_id NOT NULL FK → mcp_servers.id
RESTRICT`; `kind='http'` rows must have `mcp_server_id IS NULL` (service CHECK + test).

### 22. `tool_credentials` (PROPOSED)

Purpose: tool → secret binding. **Stores a pointer only — NEVER secret material.**

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `tool_id` | UUID NOT NULL FK → tools.id `ON DELETE CASCADE` | `UNIQUE(tool_id)` — one credential per tool |
| `secret_id` | UUID NOT NULL FK → secrets.id `ON DELETE RESTRICT` | rotating/deleting a live secret is blocked |
| timestamps | | |

### 22b. `secrets` (PROPOSED) — generic secret-reference abstraction

Purpose: single vault-backed reference for HTTP-tool auth, MCP-server auth, future external
integrations, and OPTIONAL adoption for provider credentials (EXISTS `provider.credentials_encrypted`
stays untouched; new integrations use this). Secret material is Fernet-encrypted
(EXISTS `core/crypto.py:12-14`) and NEVER appears in API responses, logs, spans, or tool definitions.

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `owner_user_id` / `owner_org_id` | UUID NULLABLE FKs | XOR CHECK — tenant is the access boundary |
| `name` | TEXT NOT NULL | UQ per scope (partial UQs); human reference only |
| `kind` | TEXT NOT NULL | `provider\|tool\|mcp\|integration` CHECK |
| `current_version_no` | INT NOT NULL DEFAULT 1 | points at live `secret_versions` row |
| `expires_at` | TIMESTAMPTZ NULLABLE | rotation deadline; sweeper notifies, never auto-deletes |
| `rotated_at` | TIMESTAMPTZ NULLABLE | last rotation |
| `created_by` | UUID NOT NULL FK → users.id | |
| soft-delete + timestamps | | soft-delete hides from pickers; versions retained per audit |

Access checks (service, tested): owner scope + perm (`tools.manage` / `mcp.manage` / owning
integration perm); cross-owner → 404-oracle. Resolution (executor-only, server-side):
`tool_id → tool_credentials → secrets → current secret_versions row → decrypt in memory, use,
drop` — the plaintext never lands in a row, log, span, or `tool_invocations` (which stores
`args_hash` only). Every resolution appends a `secret_access_events` row (§22d).

### 22c. `secret_versions` (PROPOSED, IMMUTABLE)

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `secret_id` | UUID NOT NULL FK → secrets.id `ON DELETE CASCADE` | versions die with a hard-deleted secret only |
| `version_no` | INT NOT NULL | `UNIQUE(secret_id, version_no)` |
| `encrypted_blob` | TEXT NOT NULL | Fernet JSON `{material, hint?}`; `hint` = last-4 style metadata ONLY |
| `created_by` | UUID NOT NULL FK → users.id | |
| `created_at` | TIMESTAMP | no updated_at; no UPDATE/DELETE API |

Rotation = insert new row + bump `secrets.current_version_no` (single transaction). Readers always
resolve via `current_version_no`. Old versions retained for audit (never served after rotation).

### 22d. `secret_access_events` (PROPOSED, append-only)

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `secret_id` | UUID NOT NULL FK → secrets.id `ON DELETE SET NULL`? No — audit must survive: `NOT NULL`, secrets with access history are soft-deleted only (service block on hard delete while events exist) |
| `actor_user_id` | UUID NULLABLE FK → users.id `SET NULL` | who triggered the run/test |
| `purpose` | JSONB NOT NULL | `{run_id?, tool_id?, mcp_server_id?, action: 'tool_call'|'test_invoke'|'mcp_discover'}` — NO material, NO args |
| `created_at` | TIMESTAMP | no updated_at; retention = audit retention (same as org `audit_retention_days`) |

APIs are write-only for material: `POST` create / `POST rotate` accept plaintext once (TLS),
respond with `{id, name, kind, current_version_no, expires_at}` — never the secret. `GET` returns
metadata + `masked_hint` (last-4 style, same discipline as `mask()` in `core/crypto.py`).
`PUT`/rename only touches `name`/`expires_at`. No PATCH on material except rotate.

### 23. `tool_invocations` (PROPOSED, playground audit)

Purpose: audit of tool test-invokes. **Stores `args_hash`, NOT args** (args may carry PII/secrets).

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `tool_id` | UUID NOT NULL FK → tools.id `ON DELETE SET NULL`? keep audit: `RESTRICT`-leaning; use `SET NULL` with nullable col. Simpler: `NOT NULL`, tools soft-delete so FK stays. |
| `invoked_by` | UUID NOT NULL FK → users.id | |
| `args_hash` | TEXT NOT NULL | SHA-256 of canonical args |
| `status` | TEXT NOT NULL | `succeeded\|failed` CHECK |
| `latency_ms` | INT NULLABLE | |
| `error_code` | TEXT NULLABLE | |
| timestamps | | no soft-delete |

Indexes: `(tool_id, created_at)`, `(invoked_by, created_at)`.

### 24. `memory_facts` (PROPOSED)

Purpose: long-term memory. **Corrections = new row, never UPDATE.** Vectors live ONLY in
Qdrant; per-model points in §24b `memory_fact_embeddings` (same migration protocol as §8b/8c;
memory collections migrate with their own rows, never in place).

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `scope_type` | TEXT NOT NULL | `user\|org\|agent` CHECK |
| `scope_id` | UUID NOT NULL | id of the user/org/agent per `scope_type` (service-validated FK: users / organizations / agents) |
| `agent_id` | UUID NULLABLE FK → agents.id `ON DELETE SET NULL` | set when fact learned by an agent (provenance; NOT the scope unless agent-scoped) |
| `content_cipher` | TEXT NOT NULL | Fernet ciphertext (same pattern as PromptLog bodies + `provider.py:79`) |
| `importance` | FLOAT NOT NULL DEFAULT 0.5 CHECK 0–1 | recall ranking signal |
| `expires_at` | TIMESTAMP NULLABLE | TTL; NULL = permanent; sweeper flips `active→deleted` + drops points |
| `provenance` | JSONB NOT NULL | `{run_id, step_id, message_id, supersedes_id?}` |
| `supersedes_id` | UUID NULLABLE FK → memory_facts.id self | correction chain; `ON DELETE SET NULL` |
| `status` | TEXT NOT NULL DEFAULT `'active'` | `active\|corrected\|deleted` CHECK (state, not hard delete) |
| timestamps | | no `is_deleted` (status covers it) |

Scope-integrity CHECKs (DB-level where possible, service-validated where cross-table):
- `scope_type IN ('user','org','agent')`.
- Agent scope: `scope_type='agent'` REQUIRES `scope_id` = an existing `agents.id` (service check on
  write; recall filters `scope_type='agent' AND scope_id=<agent>` — never by `agent_id` alone).
- `agent_id` (learner) is provenance only and MUST NOT widen recall: recall predicate is
  `(scope_type, scope_id)` exclusively.
- Cross-scope recall is forbidden: user facts never surface in org/agent recall, org facts never
  in personal recall; `agent_grants` grant `runner` on an agent does NOT grant its agent-scoped
  memory to other scopes — recall stays `(agent, agent_id)`.

Indexes: `(scope_type, scope_id, status)`, `(agent_id)`, `(expires_at)` (sweeper).

### 24b. `memory_fact_embeddings` (PROPOSED)

Same shape and protocol as §8b (per-model points, `UNIQUE(fact_id, embedding_model_id)`,
`indexing_status queued|indexed|failed|stale`, `collection_name`, `point_id UQ`).

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `fact_id` | UUID NOT NULL FK → memory_facts.id `ON DELETE CASCADE` | |
| `embedding_model_id` | UUID NOT NULL FK → embedding_models.id `ON DELETE RESTRICT` | |
| `collection_name` | TEXT NOT NULL | e.g. `memory_facts__e5-large-v2` |
| `point_id` | UUID NOT NULL UQ | |
| `indexing_status` | TEXT NOT NULL DEFAULT `'queued'` | `queued\|indexed\|failed\|stale` CHECK |
| `error` | TEXT NULLABLE | |
| `created_at` / `indexed_at` | TIMESTAMP / TIMESTAMPTZ NULLABLE | |

### 25. `traces` (PROPOSED)

Purpose: distributed-trace root. `trace_id` is the external join key.

| Column | Type | Notes |
|---|---|---|
| `trace_id` | TEXT PRIMARY KEY | client- or gateway-generated (e.g. `tr_…`) |
| `scope_type` | TEXT NOT NULL | `user\|org` |
| `scope_id` | UUID NOT NULL | |
| `root_kind` | TEXT NOT NULL | `chat\|agent_run\|tool_invoke\|retrieval` |
| `status` | TEXT NOT NULL | `running\|succeeded\|failed` CHECK |
| `started_at` / `finished_at` | TIMESTAMP | `finished_at` NULL while running |
| `created_at` | TIMESTAMP | no updated_at (finished_at covers it) |

Indexes: `(scope_type, scope_id, started_at)`, `(status)`.

### 26. `spans` (PROPOSED)

Purpose: per-stage timing/cost ledger. **NO bodies.**

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `span_id` | TEXT NOT NULL UQ | external span id |
| `trace_id` | TEXT NOT NULL FK → traces.trace_id `ON DELETE CASCADE` | |
| `parent_span_id` | TEXT NULLABLE FK → spans.span_id self | NULL = root span |
| `kind` | TEXT NOT NULL | `gateway\|guardrail\|routing\|model\|retrieval\|embedding\|tool\|agent_step\|memory` CHECK |
| `latency_ms` | INT NULLABLE | |
| `tokens` | JSONB NULLABLE | `{in, out}` |
| `cost_usd` | NUMERIC(12,6) NULLABLE | |
| `error_code` | TEXT NULLABLE | |
| `started_at` / `finished_at` | TIMESTAMP | |

Indexes: `UNIQUE(span_id)`, `(trace_id)`, `(parent_span_id)`, `(kind)`.

### 27. `eval_datasets` (PROPOSED, soft-delete)

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `owner_user_id` / `owner_org_id` | UUID NULLABLE FKs | XOR CHECK |
| `name` | TEXT NOT NULL | UQ per scope |
| soft-delete + timestamps | | |

### 28. `eval_items` (PROPOSED)

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `dataset_id` | UUID NOT NULL FK → eval_datasets.id `ON DELETE CASCADE` | |
| `input_ref` | TEXT NOT NULL | pointer to input (PromptLog id, fixture key, or inline small text — NOT large blobs) |
| `expected` | JSONB NOT NULL | expected output / assertions |
| timestamps | | |

Indexes: `(dataset_id)`.

### 29. `eval_runs` (PROPOSED)

Purpose: run header; **per-item results sink = EXISTS `Score` table** (`scores.py:21`).

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `dataset_id` | UUID NOT NULL FK → eval_datasets.id `ON DELETE RESTRICT` | keep history |
| `target_type` | TEXT NOT NULL | `prompt_version\|agent_version\|retrieval_config` CHECK |
| `target_id` | TEXT NOT NULL | version/config id (TEXT — retrieval configs are JSONB, not rows) |
| `status` | TEXT NOT NULL DEFAULT `'queued'` | `queued\|running\|succeeded\|failed` CHECK |
| `aggregate` | JSONB NULLABLE | `{pass_rate, avg_score, n}` — rollup only |
| timestamps | | |

Indexes: `(dataset_id, created_at)`, `(target_type, target_id)`.

### 30. `budget_pools` (PROPOSED)

Purpose: spend cap per scope+window. **Enforcement reuses existing key-policy/limits path** (no parallel limiter); pools only hold caps. Agent/tool spend flows through the SAME reservation API — see §30b.

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `scope_type` | TEXT NOT NULL | `user\|org\|key\|agent` CHECK |
| `scope_id` | UUID NOT NULL | |
| `window` | TEXT NOT NULL DEFAULT `'rolling'` | `rolling\|calendar_month` CHECK |
| `limit_usd` | NUMERIC(12,2) NOT NULL CHECK `> 0` | |
| `notify_at_pct` | INT NOT NULL DEFAULT 80 CHECK 1–100 | threshold event trigger |
| timestamps | | no soft-delete (delete = remove cap) |

Constraints: `UNIQUE(scope_type, scope_id, window)`.

### 30b. `budget_holds` (PROPOSED) — durable mirror of outstanding reservations

Purpose: make the reservation lifecycle (§ADR-10) restart-aware. EXISTS `limits.check_request`
reserves in Valkey and `record_usage` reconciles the delta
(EXISTS `backend/src/tollms/services/gateway/limits.py:564,615`); Valkey holds are ephemeral and
fail-open on outage. `budget_holds` is the DURABLE twin: agent runs (multi-step, long-lived) and
retries write a hold row per outstanding reservation so a restart/reconciler can settle or refund
— never double-spend, never leak. Single chat calls need no hold row (reservation + reconcile
happen in one request); the executor writes holds only when work outlives the request (agent
steps, approved-then-executed tool calls, retries).

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `scope_type` / `scope_id` | TEXT + UUID NOT NULL | same scope vocabulary as `budget_pools` (`user\|org\|key\|agent`) |
| `api_key_id` | UUID NULLABLE FK → api_keys.id `ON DELETE SET NULL` | key whose limits gated the spend |
| `run_id` | UUID NULLABLE FK → agent_runs.id `ON DELETE CASCADE` | NULL for non-agent holds |
| `amount_micros` | BIGINT NOT NULL CHECK `> 0` | estimated cost, micro-USD (same unit as limits) |
| `status` | TEXT NOT NULL DEFAULT `'held'` | `held\|settled\|refunded\|expired` CHECK |
| `expires_at` | TIMESTAMPTZ NOT NULL | stale `held` past expiry ⇒ reconciler refunds |
| timestamps | | no soft-delete; settled/refunded rows purged by the same 13-month ledger retention as §31 |

Lifecycle: `hold` (reserve: Valkey `check_request` + hold row, one transaction) → `settle`
(actuals known: reconcile Valkey delta via `record_usage`, flip row `settled`, roll cost into
`agent_runs.total_cost_usd` / request ledgers) → `refund` (cancel/fail/provider-error: release
Valkey reservation, flip row `refunded`). Reconciler (existing scheduler pattern) closes orphans:
`held` + `expires_at` past ⇒ `refunded` + Valkey release. Invariant (tested): settled + held ≤
pool cap at every check; kill-mid-request chaos test must balance to zero.

Enforcement integration (NO duplicate accounting): every agent step and tool call executes through
the existing gated path — `enforce_chat_policy` (EXISTS `key_policy.py:219`: owner→enabled→expiry→
IP→allow-list→Postgres spend→Valkey limits) with the run's `api_key_id` (or the invoking user's
session key context), then run-level caps (`agent_versions.execution_limits`) checked against the
`agent_runs` rollup + open holds. Pool breach ⇒ same `429 RATE_LIMITED` + `budget_events` row as
key/org over-budget. Spend attribution: request ledgers (EXISTS) + `agent_runs`/`agent_steps`
rollups carry key/run/tenant — pools aggregate, never re-ledger.

### 31. `budget_events` (PROPOSED, append-only)

Purpose: threshold/reset ledger. **Notification delivery = later extension via existing `notifications` table** — this table records the event only.

| Column | Type | Notes |
|---|---|---|
| `id` | UUID PK | |
| `pool_id` | UUID NOT NULL FK → budget_pools.id `ON DELETE CASCADE` | |
| `kind` | TEXT NOT NULL | `threshold_exceeded\|reset` CHECK |
| `created_at` | TIMESTAMP | no updated_at |

Indexes: `(pool_id, created_at)`.
Retention: time-based purge (13 months, same as request ledgers); aggregates (monthly spend per
pool) materialized before purge so caps history stays explainable. No UPDATE/DELETE API.

---

## Cross-cutting schema rules (PROPOSED, apply to all tables above)

### FK deletion semantics

| Pattern | Meaning | Used for |
|---|---|---|
| `ON DELETE CASCADE` | owned child dies with parent | chunks/jobs/embeddings ← doc; versions ← template/agent (drafts only); steps/approvals ← run; spans ← trace; versions ← secret (hard-delete only) |
| `ON DELETE SET NULL` + NULLABLE | reference kept readable, link cleared | `conversation_id`, `api_key_id` (audit refs); `decided_by`, `cancelled_by` (actor refs) |
| `ON DELETE RESTRICT` | block while referenced | ALL FKs into immutable/published rows (`prompt_versions`, `agent_versions`, `tools`, `knowledge_bases`, `policies`, `embedding_models` with live mappings, `secrets` with live bindings) |

Existing convention preserved (EXISTS `models/message.py:113,120,125,128`: CASCADE for owned
children, SET NULL for `api_keys`/parent links). Users are soft-deleted so user FKs never cascade.

### Binding tenant compatibility (service-enforced, tested)

`agent_tool_bindings`, `agent_kb_bindings`, `agent_guardrail_bindings`, `prompt_associations`:
both ends must share owner scope — personal agents bind personal tools/KBs/prompts/policies only;
org agents bind same-org resources only. Cross-scope bind attempt ⇒ 422 `VALIDATION_ERROR`
(service CHECK at bind time AND re-validated at publish; publish fails on drift, e.g. tool moved
orgs). Rationale: bindings are the confused-deputy surface — a personal agent must never borrow an
org tool's credentials, and org policy must never be diluted by personal resources. `visibility='org'`
agents may be *run* by org members via `agent_grants`, but bindings stay same-org.

### Knowledge-base deletion + object-storage lifecycle

KB soft-delete hides from pickers; document rows are versioned history (never edited). Purge path
(retention job, per-KB `retention_days` defaulting to org policy): (1) mark chunks + mapping rows
for deletion; (2) delete Qdrant points (sweeper confirms by `point_id` read-back); (3) delete
`storage_uri` objects via object-store abstraction (two-phase: mark `storage_deleted_at`, sweep
after 7-day grace so in-flight retrievals drain); (4) hard-delete chunk/mapping rows; tombstone the
doc row (`status='purged'`, metadata kept for audit). Order is load-bearing: Qdrant + objects are
deleted BEFORE PG rows so a crash always leaves orphans that the sweeper (not dangling references
that retrieval could serve). Retrieval filters `status='ready'` chunks with live documents only.

### Zero-retention compatibility

Any scope with an applicable `zero_retention` policy (EXISTS `resolution.py:53` `_zero_retention_applies`):
retrieved chunk/fact text is NEVER written to `PromptLog` bodies, spans, eval items, or tool logs —
only `{kb_id, doc_id, chunk_id, score}` references. `recall-preview` and `retrieve-test` endpoints
refuse on zero-retention scopes unless the caller holds content-view perm (same gate as
`PromptLogs.ViewContent`). `memory_facts.content_cipher` on zero-retention scopes: allowed (vault,
not log) but `expires_at` is mandatory. Eval `input_ref` must be a pointer, never inline text.

### Prompt-log / trace retention

`traces` inherit the scope's PromptLog retention (`expires_at` computed from the same setting at
trace close); `spans` CASCADE with their trace; purge job deletes traces (+spans) past expiry in
the same pass as PromptLog expiry. No user DELETE on traces/spans (privacy erasure flows through
the existing privacy API, which must fan out to traces/spans/Qdrant payloads).

### Immutable + append-only enforcement

Service guard: any UPDATE/DELETE against a row with `published_at IS NOT NULL` (versions) or
against append-only tables (`routing_decisions`, `budget_events`, `secret_access_events`,
`tool_invocations`, `eval_runs` post-completion) ⇒ 422 `IMMUTABLE_VERSION` (no new error code
needed). No UPDATE/DELETE routes exist for these tables. Regression tests attempt each forbidden
write. DB backstop: `published_at` + CHECK `status` transitions documented above; triggers are
explicitly NOT used (keep logic in the service layer per codebase convention).

---

## Qdrant strategy (PROPOSED)

- Collections: `kb_chunks__<model_key>` and `memory_facts__<model_key>` — one collection per embedding model (dims/metric differ per model; never mix spaces).
  - Vector name: `dense`. Dims + distance metric read from the PROPOSED `embedding_models` row (`dimensions`, `metric`: cosine→`Cosine`, dot→`Dot`).
- Payload schema (`kb_chunks__*`): `{org_id, user_id, kb_id, doc_id, chunk_id, embedding_model_id}` (NO text, NO secrets).
  Payload schema (`memory_facts__*`): `{scope_type, scope_id, agent_id, fact_id, embedding_model_id}` (NO text, NO secrets).
- **Tenant filter FIRST in every query**: Qdrant `Filter` MUST include `org_id`/`user_id` (chunks) or `scope_type`+`scope_id` (facts) match before any vector search; service layer rejects filter-less queries.
- Migration (new model or dim change): **dual-write + backfill job + cutover. Never drop-recreate, never mix spaces.**
  1. Register new `embedding_models` row (`is_active=false` initially).
  2. Create new `kb_chunks__<new_key>` / `memory_facts__<new_key>` collection.
  3. Backfill job embeds + upserts into new collection, writing `kb_chunk_embeddings` rows (`queued` → `indexed`); old point rows stay live until cutover.
  4. Validate (count compare + spot cosine self-check + eval recall parity, recorded on the migration row), then cut over reads with a single `knowledge_bases.embedding_model_id` UPDATE; old rows flip to `stale` (retained for rollback). Retire by dropping the old collection offline + deleting `stale` rows after the retention window. Old `embedding_models` rows deactivate, never hard-delete while referenced (`RESTRICT`).

### Authorization: resolved in Postgres FIRST, never in Qdrant (PROPOSED, mandatory)

Client input is NEVER trusted as authorization. Retrieval executes this exact order:

1. **Resolve authorized scope in PG.** From the caller (session user or key context): load the
   agent/version (if agent recall) → its `owner_*` scope → authorized KB set =
   `knowledge_bases` rows where (`owner_*` = caller scope) AND (bound to this agent version via
   `agent_kb_bindings`, or directly requested by an owner) AND `is_deleted=false`; plus per-KB
   `retrieval_config` allow-lists. Same for memory: authorized set = facts matching
   `(scope_type, scope_id)` of the caller ONLY (see §24 scope rules).
2. **Resolve authorized chunk/fact IDs in PG.** `SELECT id FROM kb_chunks WHERE doc_id IN
   (authorized ready docs)` (or fact ids for memory). This ID set — computed server-side — is
   the authorization boundary. Client-supplied filters (`page`, `section`, score thresholds) may
   only NARROW within this set (ANDed), never widen it; unknown filter keys are rejected (422),
   never passed through.
3. **Build the Qdrant filter server-side.** `must: [{key: org_id|user_id|scope_*, match},
   {key: chunk_id|fact_id, match: {any: [<authorized ids, chunked>]}},
   {key: embedding_model_id, match}]`. Requests without a tenant predicate are rejected before
   any vector call (service guard + test). The embedding model for the query MUST equal the
   collection's pinned model (registry check; cross-space query ⇒ 422, never silent).
4. **Validate results.** For every returned point: `chunk_id`/`fact_id` ∈ authorized ID set AND
   payload tenant fields match the caller scope; mismatch ⇒ drop point + emit security counter
   + fail the request closed (a mismatch means PG/Qdrant drift — never serve it). Serve text from
   PG (`chars` / decrypted `content_cipher`), never from payload.
5. **Deletion consistency.** PG delete/purge ⇒ Qdrant point delete is a sweeper with read-back
   confirmation (§Cross-cutting). A point whose PG row is gone is treated as unauthorized (step 4
   drops it) even before the sweeper runs — deletion is fail-closed at read time.

Tests (mandatory per phase): cross-tenant retrieval (user A query ⇒ zero B points AND zero B
text), filter-injection (client `org_id`/`chunk_id` filter ⇒ ignored/422, server set wins),
drift (orphan point ⇒ dropped + counter), purge (doc delete ⇒ point gone on read-back),
model-mismatch (query with model B against collection A ⇒ 422), zero-retention (bodies suppressed,
refs only).

## Reuse — don't duplicate (EXISTS)

- AuthN/Z, teams, memberships → existing `users`, `organizations`, `teams` (`organization.py:149`), `guards.py`.
- Bodies/transcripts → EXISTS `PromptLog` (`prompt_logging.py:137`), `conversations`/`messages`.
- Scores → EXISTS `Score` (`scores.py:21`); request metrics → `request_logs`.
- Policy enforcement (keys, limits) → existing `ApiKeyPolicy`/limits path; budget pools hold caps, `budget_holds` mirror outstanding reservations durably; agent/tool spend reuses the same gate, never a parallel limiter.
- Secrets → PROPOSED `secrets` vault (Fernet EXISTS pattern `core/crypto.py:12-14`); EXISTS
  provider `credentials_encrypted` (`provider.py:79`) stays untouched with an optional adoption
  path; nothing secret-bearing outside these two stores.
- Guardrail policies → existing `guardrail_policies`; agents only bind via `agent_guardrail_bindings`.
- Notifications → existing `notifications` table; `budget_events` only records.

---

## Mermaid ERD (PROPOSED tables + EXISTS refs as dashed note)

```mermaid
erDiagram
    APIKEYS ||--o{ KEY_ROUTING_CONFIGS : has
    APIKEYS ||--o{ ROUTING_DECISIONS : logs
    PROMPT_TEMPLATES ||--o{ PROMPT_VERSIONS : versions
    PROMPT_VERSIONS ||--o{ PROMPT_ASSOCIATIONS : linked
    AGENT_VERSIONS ||--o{ PROMPT_ASSOCIATIONS : uses
    KNOWLEDGE_BASES ||--o{ KB_DOCUMENTS : contains
    KB_DOCUMENTS ||--o{ KB_CHUNKS : chunked
    KB_DOCUMENTS ||--o{ KB_INGEST_JOBS : processed
    KB_CHUNKS ||--o{ KB_CHUNK_EMBEDDINGS : mapped
    KNOWLEDGE_BASES ||--o{ KB_EMBEDDING_MIGRATIONS : migrates
    EMBEDDING_MODELS ||--o{ KNOWLEDGE_BASES : embeds
    EMBEDDING_MODELS ||--o{ KB_CHUNK_EMBEDDINGS : encodes
    EMBEDDING_MODELS ||--o{ MEMORY_FACT_EMBEDDINGS : encodes
    AGENTS ||--o{ AGENT_VERSIONS : versions
    AGENT_VERSIONS ||--o{ AGENT_TOOL_BINDINGS : binds
    TOOLS ||--o{ AGENT_TOOL_BINDINGS : bound
    AGENT_VERSIONS ||--o{ AGENT_KB_BINDINGS : binds
    KNOWLEDGE_BASES ||--o{ AGENT_KB_BINDINGS : bound
    AGENT_VERSIONS ||--o{ AGENT_GUARDRAIL_BINDINGS : binds
    GUARDRAIL_POLICIES ||--o{ AGENT_GUARDRAIL_BINDINGS : enforced
    AGENT_VERSIONS ||--o{ AGENT_RUNS : executes
    CONVERSATIONS ||--o{ AGENT_RUNS : attaches
    AGENT_RUNS ||--o{ AGENT_STEPS : steps
    AGENT_RUNS ||--o{ AGENT_APPROVALS : gates
    AGENT_STEPS ||--o{ AGENT_APPROVALS : gates
    AGENTS ||--o{ AGENT_GRANTS : shared
    TEAMS ||--o{ AGENT_GRANTS : grantee
    TOOLS ||--o{ TOOL_CREDENTIALS : refs
    TOOL_CREDENTIALS ||--o{ SECRETS : points
    MCP_SERVERS ||--o{ SECRETS : auth
    MCP_SERVERS ||--o{ TOOLS : serves
    TOOLS ||--o{ TOOL_INVOCATIONS : audited
    SECRETS ||--o{ SECRET_VERSIONS : versions
    SECRETS ||--o{ SECRET_ACCESS_EVENTS : audits
    MEMORY_FACTS ||--o{ MEMORY_FACTS : supersedes
    AGENTS ||--o{ MEMORY_FACTS : learns
    MEMORY_FACTS ||--o{ MEMORY_FACT_EMBEDDINGS : mapped
    TRACES ||--o{ SPANS : contains
    SPANS ||--o{ SPANS : parents
    EVAL_DATASETS ||--o{ EVAL_ITEMS : items
    EVAL_DATASETS ||--o{ EVAL_RUNS : runs
    SCORES ||--o{ EVAL_RUNS : sinks
    BUDGET_POOLS ||--o{ BUDGET_EVENTS : emits
    BUDGET_POOLS ||--o{ BUDGET_HOLDS : holds
    AGENT_RUNS ||--o{ BUDGET_HOLDS : reserves
    PROMPT_LOGS ||--o{ AGENT_STEPS : bodies

    APIKEYS {
        UUID id PK
        UUID owner_user_id FK
        UUID owner_org_id FK
    }
    KEY_ROUTING_CONFIGS {
        UUID id PK
        UUID api_key_id FK_UQ
        BOOL enabled
        JSONB default_model
        JSONB prefs
        BOOL allow_user_override
    }
    ROUTING_DECISIONS {
        UUID id PK
        UUID api_key_id FK
        TEXT request_id UQ
        JSONB candidates
        TEXT selected_model
        JSONB reasons
        INT latency_ms
    }
    PROMPT_TEMPLATES {
        UUID id PK
        UUID owner_user_id FK
        UUID owner_org_id FK
        TEXT name
        TEXT description
        JSONB variable_schema
        UUID current_version_id FK
        BOOL is_archived
    }
    PROMPT_VERSIONS {
        UUID id PK
        UUID template_id FK
        INT version_no
        TEXT system_text
        TEXT user_template
        JSONB params
        TEXT sha256
        UUID created_by FK
    }
    PROMPT_ASSOCIATIONS {
        UUID id PK
        UUID agent_version_id FK
        UUID prompt_version_id FK
        TEXT slot
    }
    KNOWLEDGE_BASES {
        UUID id PK
        UUID owner_user_id FK
        UUID owner_org_id FK
        TEXT name
        UUID embedding_model_id FK
        JSONB chunking_config
        JSONB retrieval_config
    }
    KB_DOCUMENTS {
        UUID id PK
        UUID kb_id FK
        TEXT filename
        TEXT mime
        INT size_bytes
        TEXT storage_uri
        TEXT content_hash
        INT version_no
        TEXT status
        TEXT error
    }
    KB_CHUNKS {
        UUID id PK
        UUID doc_id FK
        INT chunk_no
        TEXT chars
        INT token_count
        JSONB metadata_
        TEXT status
    }
    KB_CHUNK_EMBEDDINGS {
        UUID id PK
        UUID chunk_id FK
        UUID embedding_model_id FK
        TEXT collection_name
        UUID point_id UQ
        TEXT indexing_status
    }
    KB_EMBEDDING_MIGRATIONS {
        UUID id PK
        UUID kb_id FK
        UUID from_model_id FK
        UUID to_model_id FK
        TEXT state
    }
    KB_INGEST_JOBS {
        UUID id PK
        UUID doc_id FK
        TEXT state
        INT attempt
        TEXT last_error
        TEXT idempotency_key UQ
    }
    EMBEDDING_MODELS {
        UUID id PK
        TEXT model_key UQ
        TEXT provider
        INT dimensions
        TEXT metric
        TEXT modalities
        TEXT query_prefix
        TEXT doc_prefix
        BOOL normalize
        TEXT version
        BOOL is_active
    }
    AGENTS {
        UUID id PK
        UUID owner_user_id FK
        UUID owner_org_id FK
        TEXT name
        TEXT description
        TEXT visibility
        UUID active_version_id FK
    }
    AGENT_VERSIONS {
        UUID id PK
        UUID agent_id FK
        INT version_no
        TEXT instructions
        JSONB model_config
        JSONB memory_config
        JSONB execution_limits
        TEXT status
    }
    AGENT_TOOL_BINDINGS {
        UUID id PK
        UUID agent_version_id FK
        UUID tool_id FK
    }
    AGENT_KB_BINDINGS {
        UUID id PK
        UUID agent_version_id FK
        UUID kb_id FK
    }
    AGENT_GUARDRAIL_BINDINGS {
        UUID id PK
        UUID agent_version_id FK
        UUID policy_id FK
    }
    AGENT_RUNS {
        UUID id PK
        UUID agent_version_id FK
        UUID agent_id FK
        UUID owner_user_id FK
        UUID owner_org_id FK
        UUID initiated_by_user_id FK
        UUID api_key_id FK
        UUID conversation_id FK
        TEXT trace_id
        TEXT status
        TEXT idempotency_key UQ
        INT total_tokens
        NUMERIC total_cost_usd
        INT latency_ms
        TEXT error_code
    }
    AGENT_STEPS {
        UUID id PK
        UUID run_id FK
        INT seq
        TEXT kind
        TEXT status
        UUID prompt_log_id FK
        TEXT trace_id FK
        INT latency_ms
        JSONB tokens
        NUMERIC cost_usd
        TEXT error_code
    }
    AGENT_APPROVALS {
        UUID id PK
        UUID run_id FK
        UUID step_id FK
        TEXT status
        UUID requested_by
        UUID decided_by FK
        TIMESTAMP expires_at
    }
    AGENT_GRANTS {
        UUID id PK
        UUID agent_id FK
        UUID grantee_user_id FK
        UUID grantee_team_id FK
        TEXT role
    }
    TOOLS {
        UUID id PK
        UUID owner_user_id FK
        UUID owner_org_id FK
        TEXT kind
        TEXT name
        UUID mcp_server_id FK
        JSONB schema_
        INT timeout_s
        INT max_concurrency
        TEXT risk
        BOOL approval_required
    }
    MCP_SERVERS {
        UUID id PK
        UUID owner_user_id FK
        UUID owner_org_id FK
        TEXT name
        TEXT base_url
        TEXT transport
        INT timeout_s
    }
    TOOL_CREDENTIALS {
        UUID id PK
        UUID tool_id FK_UQ
        UUID secret_id FK
    }
    SECRETS {
        UUID id PK
        TEXT name
        TEXT kind
        INT current_version_no
    }
    SECRET_VERSIONS {
        UUID id PK
        UUID secret_id FK
        INT version_no
    }
    SECRET_ACCESS_EVENTS {
        UUID id PK
        UUID secret_id FK
    }
    TOOL_INVOCATIONS {
        UUID id PK
        UUID tool_id FK
        UUID invoked_by FK
        TEXT args_hash
        TEXT status
        INT latency_ms
        TEXT error_code
    }
    MEMORY_FACTS {
        UUID id PK
        TEXT scope_type
        UUID scope_id
        UUID agent_id FK
        TEXT content_cipher
        FLOAT importance
        TIMESTAMP expires_at
        JSONB provenance
        UUID supersedes_id FK
        TEXT status
    }
    MEMORY_FACT_EMBEDDINGS {
        UUID id PK
        UUID fact_id FK
        UUID embedding_model_id FK
        TEXT collection_name
        UUID point_id UQ
        TEXT indexing_status
    }
    TRACES {
        TEXT trace_id PK
        TEXT scope_type
        UUID scope_id
        TEXT root_kind
        TEXT status
    }
    SPANS {
        UUID id PK
        TEXT span_id UQ
        TEXT trace_id FK
        TEXT parent_span_id FK
        TEXT kind
        INT latency_ms
        JSONB tokens
        NUMERIC cost_usd
        TEXT error_code
    }
    EVAL_DATASETS {
        UUID id PK
        UUID owner_user_id FK
        UUID owner_org_id FK
        TEXT name
    }
    EVAL_ITEMS {
        UUID id PK
        UUID dataset_id FK
        TEXT input_ref
        JSONB expected
    }
    EVAL_RUNS {
        UUID id PK
        UUID dataset_id FK
        TEXT target_type
        TEXT target_id
        TEXT status
        JSONB aggregate
    }
    BUDGET_POOLS {
        UUID id PK
        TEXT scope_type
        UUID scope_id
        TEXT window
        NUMERIC limit_usd
        INT notify_at_pct
    }
    BUDGET_EVENTS {
        UUID id PK
        UUID pool_id FK
        TEXT kind
    }
    BUDGET_HOLDS {
        UUID id PK
        UUID pool_id FK
        UUID api_key_id FK
        UUID run_id FK
        BIGINT amount_micros
        TEXT status
    }
    GUARDRAIL_POLICIES {
        UUID id PK
    }
    CONVERSATIONS {
        UUID id PK
    }
    TEAMS {
        UUID id PK
    }
    SCORES {
        UUID id PK
    }
    PROMPT_LOGS {
        UUID id PK
    }
```

Note: `GUARDRAIL_POLICIES`, `CONVERSATIONS`, `TEAMS`, `SCORES`, `PROMPT_LOGS`,
`APIKEYS` are EXISTS tables shown for FK context only — not redefined here.

---

## Cross-doc consistency note

Table names used here are EXACT and shared with `TOLLMA_V2_API_CONTRACTS.md`:
`key_routing_configs`, `routing_decisions`, `prompt_templates`, `prompt_versions`,
`prompt_associations`, `knowledge_bases`, `kb_documents`, `kb_chunks`,
`kb_chunk_embeddings`, `kb_embedding_migrations`, `kb_ingest_jobs`,
`embedding_models`, `agents`, `agent_versions`, `agent_tool_bindings`, `agent_kb_bindings`,
`agent_guardrail_bindings`, `agent_runs`, `agent_steps`, `agent_approvals`, `agent_grants`,
`tools`, `mcp_servers`, `tool_credentials`, `secrets`, `secret_versions`,
`secret_access_events`, `tool_invocations`, `memory_facts`, `memory_fact_embeddings`, `traces`,
`spans`, `eval_datasets`, `eval_items`, `eval_runs`, `budget_pools`, `budget_events`,
`budget_holds`.
Reused EXISTS (not in ERD as new): `guardrail_policies`, `conversations`/`messages`,
ApiKeyPolicy/limits, `PromptLog`/`Score`/`request_logs`, `teams`, provider credentials.
