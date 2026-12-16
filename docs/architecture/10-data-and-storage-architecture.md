# 10 — Data and Storage Architecture

## Storage topology

| Store | Technology | Compose service | Host exposure | Ownership |
|---|---|---|---|---|
| Relational system of record | PostgreSQL 17, SQLAlchemy 2.x + psycopg3, Alembic | `postgres` | loopback `:5432` | `platform-workspace` ONLY direct SQL owner; 101 tables across 41 model modules (+`__init__.py`); canonical `usage_ledger` + durable `budget_holds` |
| Cache / ephemeral state | Valkey 8 (append-only persistence) | `valkey` | loopback `:6379` | Sessions, compiled key context, operational rate limits/idempotency, locks, credential refs, caches, generation active-state; **not** source of truth; **no money authority** |
| Vector index | Qdrant 1.12.4 REST API over httpx | `qdrant` | internal `:6333` only | `platform-workspace` via `services/kb/qdrant_store.py`; per-model KB + memory collections |
| Object/filesystem | Local filesystem (`STORAGE_DIR` default `storage/uploads`) | host volume | none | Attachments and KB source blobs; accessed only through owned endpoints/storage helpers |
| Model caches | Named Docker volumes | `embd_model_cache`, `ocr-model-cache`, `laya_model_cache` | none | Sidecars; rebuildable downloads |
| Durable outbox | PostgreSQL `outbox_events` | `postgres` | loopback | Same-transaction durable audit/idempotency events (money types unique per `request_id,type`); daily 180-day retention hard-purge (`OUTBOX_RETENTION_DAYS`); no consumer; Valkey Stream relay/`tollma:events` removed |

No Valkey data is authoritative; wiping Valkey logs users out and resets operational counters/caches (self-healing), never loses durable rows. PostgreSQL is the source of truth. Detailed schema/index/migration design: [`../design/database/README.md`](../design/database/README.md).

## PostgreSQL schema domains

101 tables (`backend/src/tollms/models/*.py`), single linear Alembic chain of 23 migrations with head **`p4a_async_runtime`**.

| Domain | Tables (authoritative model files) |
|---|---|
| Identity & tenancy | `users`, `organizations`, `memberships`, `invitations`, `permission_sets`, `permission_set_permissions`, `membership_permission_sets`, `teams`, `team_memberships`, `team_permission_sets`, `notifications`, `audit_logs`, `password_reset_tokens` |
| Keys & gateway policy | `api_keys`, `api_key_policies`, `api_key_ip_rules`, `api_key_model_permissions`, `api_request_logs`, `key_routing_configs`, `routing_decisions` |
| Canonical accounting & budgets | `usage_ledger`, `budget_pools`, `budget_events`, `budget_holds`, `outbox_events`, `usage_daily_aggregates` |
| Providers & models | `providers`, `models`, `provider_catalog`, `canonical_model`, `model_repository`, `model_repository_sources`, `model_repository_sync_runs`, `embedding_models` |
| Conversations & content | `conversations`, `messages`, `message_versions`, `generation_runs`, `attachments`, `conversation_shares`, `conversation_search_index` |
| Knowledge & memory | `knowledge_bases`, `kb_documents`, `kb_chunks`, `kb_ingest_jobs`, `kb_chunk_embeddings`, `kb_embedding_migrations`, `memory_facts`, `memory_fact_embeddings` |
| Agents & tools & secrets | `agents`, `agent_versions`, `agent_tool_bindings`, `agent_kb_bindings`, `agent_guardrail_bindings`, `agent_runs`, `agent_steps`, `agent_approvals`, `agent_grants`, `tools`, `mcp_servers`, `tool_credentials`, `tool_invocations`, `secrets`, `secret_versions`, `secret_access_events` |
| Guardrails & evals | `guardrail_policies`, `guardrail_rules`, `guardrail_evaluator_configs`, `guardrail_assignments`, `guardrail_triggers`, `eval_datasets`, `eval_items`, `eval_runs`, `scores`, `benchmark_runs` |
| Prompts, logs, tracing | `prompt_templates`, `prompt_versions`, `prompt_associations`, `prompt_logs`, `prompt_logging_settings`, `prompt_logging_key_targets`, `prompt_logging_key_overrides`, `traces`, `spans`, `request_logs`, `export_events` |
| Compliance & governance | `consent_records`, `retention_policies`, `dsr_requests`, `dsr_events`, `legal_documents`, `legal_acceptances`, `legal_requests`, `security_audit`, `incidents`, `vulnerability_reports`, `complaints`, `subprocessors`, `provider_policies`, `abuse_reports`, `purge_audit_log` |

**Conventions** (`.opencode/rules/database.md`): UUID primary keys, `created_at`/`updated_at`, soft-delete columns (`is_deleted`, `deleted_at`, `deleted_by`) on business tables (append-only ledgers `prompt_logs`, `guardrail_triggers`, `security_audit`, `outbox_events`, `tool_invocations` may omit soft-delete), explicit `ForeignKey` + `relationship()`/`back_populates`, indexes on FKs/org_id/status/created_at/query columns, partial unique indexes declared in metadata so `alembic check` stays green. Secrets at rest are encrypted (provider credentials, prompt-log bodies via Fernet KEK envelopes).

## Acquisition / connection behavior

- Single `QueuePool` engine (`backend/src/tollms/db/session.py`), tuned via `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` / `DB_POOL_TIMEOUT_S` / `DB_POOL_RECYCLE_S`, `pool_pre_ping`; sync SQLAlchemy calls offloaded with `run_db_sync` / `asyncio.to_thread`.
- `get_db()` yields a request-scoped session and does not commit; services own transaction boundaries.
- Money/outbox writes: `services/outbox/append.py::append_event` stages in the caller's transaction and never commits; caller commits once per request (`MONEY_TYPES`: `usage.recorded`, `hold.settled`, `hold.refunded` idempotent on `(request_id, type)` via partial unique index). `append_best_effort` commits only post-commit branches for non-money informational events and rejects money events with `ValueError` (money events must use owning-transaction `append_event`). Daily `retention-purge` calls `purge_old_events` to hard-purge rows older than `OUTBOX_RETENTION_DAYS` (180 days); no consumer.
- Rust gateway writes nothing directly (HTTP seams); provider-runtime has no DB engine. Both public edges — Rust LLM chat via `/internal/v1/accounting/*` seams and platform public media API via in-process `services.accounting` — converge on canonical accounting finalize/refund, which writes `usage_ledger`, durable `budget_holds`, same-transaction `outbox_events`, and legacy projections (`api_request_logs`/`request_logs`) in one platform transaction. Old `api_request_logs`/`request_logs` rows and `messages` usage columns remain compatibility projections/metadata, not financial authority.
- Purge/retention deletion spans ~40 tables through `services/jobs/scheduler.py` with FK cascades plus explicit deletes, Qdrant point drops, storage blob deletes, and prompt-log body nulling; any active legal hold defers all purges (global fail-closed gate); `PurgeAuditLog` records outcome/counts.

## Valkey keyspaces (`services/cache/keys.py`, prefix `tollma:`)

| Section | Keys | Purpose |
|---|---|---|
| `provider`, `provider_models`, `provider_validation`, `provider_revalidation` | per provider id | Provider metadata, model discovery, validation cache, failure revalidation throttle |
| `model`, `repository` | per model/repo key | Registered model and repository lookup/search caches |
| `conversation`, `generation` | conversation id, generation id, by-conv | Message/usage caches, active-state pointers (non-durable; cleared on gateway restart) |
| `session`, `sessions` | session id / user id | Auth session record and per-user session set |
| `verify_email`, `oauth_state` | token/state hash | Verification and OAuth state |
| `ratelimit`, `login_attempts` | scope+identifier, sha256(email|ip) | Fixed-window auth abuse counters (no raw email/PII) |
| `apilim` | key/provider/model/window/operational flags | Gateway operational rate windows and flags only (no money authority; accounting is PostgreSQL `usage_ledger`/`budget_holds`) |
| `analytics`, `search`, `share` | digest/token | Bounded TTL caches (user analytics 60s, search, share lookup 60s) |
| `keytomb` | key hash | Revocation tombstone outliving key-context cache (+60s); Rust gateway checks it on every cached-hit path before serving and fails closed if Valkey is unavailable (revocation immediate) |
| `apikey` | key hash | Platform context invalidation/version marker; Rust gateway checks it on cached-hit paths (with `keytomb`) before serving, fails closed if store unavailable; mismatch forces refresh |
| `metrics` | name + sanitized labels | Fail-open observability counters (90d TTL) |
| `usage`, `budget`, `virtual_key`, `org`, `gateway` | reserved/no writers or settings caches | Reserved surfaces; org settings cache mirrors DB |
| Locks (`lock`) | `scheduler:<job-id>` (per-job operations jobs), `model_repo_sync`, per-provider refresh | Crash-recovery TTL locks; not leader election; durable worker uses row claims (`FOR UPDATE SKIP LOCKED`) |

Valkey is configured with `--appendonly yes`; loss/restart invalidates sessions and ephemeral limits/locks, forcing re-login and self-healing counters via TTL. `CACHE_ENABLED=false` bypasses cache; sessions still require Valkey (fail-closed 503).

## Qdrant collections and payload

- Collection naming: `collection_name_for(model_key, kind="kb_chunks")` → `<kind>__<model_key>` (colons sanitized); memory facts use `memory_facts__...` with the same transport. Dimension and distance come from the pinned `embedding_models` row; `check_space` rejects mismatched vectors with 422 (no silent cross-space mixing). KB ingest dual-writes per-model `kb_chunk_embeddings`; the durable worker backfills embedding migrations; the memory embedding worker indexes active facts and vector recall falls back to lexical scan only when no indexed mappings exist.
- Payload allowlist `PAYLOAD_KEYS = ("org_id", "user_id", "kb_id", "doc_id", "chunk_id", "embedding_model_id")`. No chunk text, prompts, or secrets are stored in Qdrant; text is served from PostgreSQL only.
- Tenant scoping: server-built filter combines tenant predicate + PG-authorized chunk-ID allow-list + model pin; every returned point is re-validated (`check_payload`) with membership/tenant/model checks, failing closed on drift (counter incremented, request fails). Qdrant unreachable → fail closed per request; never boot-gating.
- Deletion: PG tombstone first, then Qdrant delete + read-back confirmation with bounded retry/backoff, then storage object delete, then hard-delete chunk/mapping rows; crash leftovers are swept; retrieval drops orphans.

## Filesystem storage

- `STORAGE_DIR` (alias `LOCAL_STORAGE_PATH`) holds attachments and KB source blobs (`kb://{kb}/{doc}/{file}` layout under `storage_root()/kb`). Path traversal is guarded by resolve/prefix checks; files are served only through owned endpoints or internal retrieval.
- `MAX_UPLOAD_MB` caps uploads; KB caps are `KB_MAX_DOC_CHARS`, `KB_MAX_DOC_BYTES`, `KB_MAX_CHUNK_CHARS`, PDF raster settings (`PDF_RASTER_DPI`, `PDF_RASTER_MAX_PAGES`, timeout).
- Qdrant data lives in `qdrant_data` volume; Postgres in `postgres_data`; Valkey in `valkey_data`; sidecar caches in named volumes.

## Data lifecycle and retention

- **Users**: account delete request starts 15-day grace (idempotent), restore before purge; reminders at 7d/1d; purge deletes owned rows across domains, Qdrant points, storage objects, anonymizes/cleans ledgers where required, writes `PurgeAuditLog`; legal hold defers purge globally.
- **Prompt logs**: bodies encrypted; `expires_at` from setting retention days (or null = keep); retention job NULLs ciphers/tokens, metadata rows remain; explicit purge/delete endpoints; zero-retention privacy policy suppresses capture fail-closed.
- **Guardrail triggers**: immutability; stored excerpts redacted only; retention via privacy policy/jobs.
- **Secret versions**: write-only vault with version rows and purpose-only access events; credentials KEK envelopes `{"kid","ct"}` with legacy unprefixed treating as `v1`.
- **Outbox**: durable audit/idempotency `outbox_events` rows staged same-transaction and hard-purged daily after 180 days (`OUTBOX_RETENTION_DAYS`) by `retention-purge`; no consumer/relay; Valkey stream relay/`tollma:events` removed.

## Migration policy

- Additive migrations; never edit applied DDL (docstrings only). Single linear head; `alembic check` must report no new operations; one-shot `migrate` service runs `alembic upgrade heads` after Postgres healthy and gates app services via `service_completed_successfully`.
- Readiness checks compare live `alembic_version` to expected heads parsed in-process; mismatch → 503 until migrated and app restarted.
- Migration operational notes (final review verdict APPROVE_WITH_NOTES): `acct_p3_canonical_ledger` (23) backfills legacy `api_request_logs`/`request_logs` into `usage_ledger` non-destructively in keyset batches and extends `budget_holds`; plan a maintenance window for large tables — `budget_holds` holds ACCESS EXCLUSIVE during its DDL/attribution UPDATE/indexes in the single transaction (usage_ledger indexes build before that DDL to limit overlap, but locks commit at end). `request_logs` backfill keyset scan `(created_at, id)` lacks a supporting index (scalability note); `request_logs.message_id` lookup used by the downgrade guard also lacks a supporting index. Downgrade is destructive/lossy and guarded (refuses when unprojected canonical ledger rows exist or new hold lifecycle data cannot be recovered); narrow guard edge remains where a canonical row with `projection='none'` shares a request_id with a projected legacy row. `p4a_async_runtime` remains current head (additive async worker columns: agent input/claim, tool endpoint, eval model/finished_at, KB job next_attempt_at).
- Applied archive historical migration plans/reports are under `docs/archive/`; active schemas/fixtures for internal contracts remain under `docs/migration/contracts/`. Operational procedure: [`../operations/database-migrations.md`](../operations/database-migrations.md).
