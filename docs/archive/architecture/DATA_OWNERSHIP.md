# Data Ownership

Status: production-readiness inventory (branch `rust-dev`, 2026-12-08).
Method: table list from `backend/src/tollms/models/*.py` (`__tablename__`),
writers from direct `insert/update/delete` reads of `api/**`, `services/**`,
`apps/**`. No graph index (stale). Source of partition mounts:
`backend/apps/platform_app/main.py` inline ownership comments.
Schema target: `docs/migration/architecture/ADR/ADR-03.md:6` (one Postgres 17,
schemas `gateway`/`platform`/`workspace`, per-service Alembic chains, no
cross-schema FKs). Registry semantics: `docs/quality/architecture/REGISTRY_OWNERSHIP.md`.
Ledger semantics: `docs/quality/architecture/LEDGER_OWNERSHIP.md`.

## 1. Ownership table (target deployable → tables)

"Owned" means the service is the only writer. "Read-only external" lists data
it reads through another owner. Access path is today's path; migration notes
give the target.

### S1 gateway (Rust target; `gateway-python-legacy` today)

| Owned tables | Read-only external data | Access path | Migration notes |
|---|---|---|---|
| None in the target design (Valkey session keys only). Today it writes `api_request_logs` (`services/gateway/api_logs.py:261`), `request_logs` (`services/request_logs.py:76` via generation), the `messages` triplet (`services/generation/finalize.py:262`) and enqueues `prompt_logs` (`services/prompt_logging/queue.py:87`) | `api_keys`/key policy, `providers`, `models`, budgets, `outbox_events` consumers | Direct PG today; target: `key-context`, `model-entry`, `budget-*`, `ledger-append` internal APIs (`INTER_SERVICE_CONTRACTS.md:134-142`) | Move every write behind `ledger-append`; S1 must never open PG to owner tables (`ADR-04.md:6`). `api_request_logs` target owner is S3; `request_logs`+`messages` target owner is S4 |

### S2 provider-runtime

| Owned tables | Read-only external data | Access path | Migration notes |
|---|---|---|---|
| None (`apps/runtime_app/main.py:5-8`: "provider-runtime owns no tables") | One `providers` row via `LocalCredentialProvider` (`apps/runtime_app/main.py:7-8,28,63`) | Direct read today; `ADR-11.md:5` proposes a 60s single-use `credential_ref` broker | After broker redeem, provider-runtime opens no DB connection (`apps/runtime_app/main.py:7-9`); credential proposal is NOT implemented (`ADR-11.md:1`) |

### S3 platform partition (`platform-workspace` image, platform-OWNED mounts)

| Owned tables | Read-only external data | Access path | Migration notes |
|---|---|---|---|
| Identity/tenancy: `users`, `organizations`, `memberships`, `permission_sets`, `permission_set_permissions`, `membership_permission_sets`, `teams`, `team_memberships`, `team_permission_sets`, `invitations`, `audit_logs`, `notifications` (also written by S4 guardrails, §2.7), `password_reset_tokens` | Key context for request auth; org membership for S4 callers | Direct DB; `services/orgs/membership.py:39,44` for authz | `users`/`organizations` are the two shared identity roots (see §3); cross-schema FKs must become logical UUIDs (`ADR-03.md:5-6`) |
| API keys: `api_keys`, `api_key_policies`, `api_key_ip_rules`, `api_key_model_permissions`, `api_request_logs` (target), `key_routing_configs`, `routing_decisions` | `providers`, `models` for permission rows | Direct DB; key-context seam (`api/keys/internal.py:127,151`) | `api_request_logs` is currently written by S1 (`api_logs.py:261`); cut to `ledger-append target=api_request_logs` (`LEDGER_OWNERSHIP.md:9`) |
| Budgets: `budget_pools`, `budget_events`, `budget_holds` | Spend counters in Valkey (`services/gateway/limits.py:869`) | Direct DB + holds API (`api/budgets/internal.py:91-204`) | Holds are the S1→S3 reservation seam (`INTER_SERVICE_CONTRACTS.md:112-122`) |
| Providers/models registry: `providers`, `models`, `provider_catalog`, `governance.provider_policies`, `abuse_reports` | Repository pricing (`model_repository`) | Direct DB (`api/providers/router.py:49`, `api/models/router.py:21`); `provider-entry` seam (`api/providers/internal.py:34`) | `model_repository` is S4-owned per `ADR-03.md:5`; `providers`↔`models` keeps its non-FK logical links (`REGISTRY_OWNERSHIP.md:14-15`) |
| Privacy/legal/security: `consent_records`, `retention_policies`, `dsr_requests`, `dsr_events`, `legal_documents`, `legal_acceptances`, `security_audit` | User/org ids | Direct DB (`api/privacy/router.py:69`, `api/legal/router.py:15`, `api/security/router.py:17`) | Purge path is the largest deleter (§2.8) |
| Ops/analytics: `incidents`, `legal_requests`, `vulnerability_reports`, `complaints`, `subprocessors`, `purge_audit_log`, `usage_daily_aggregates` | Ledgers for aggregates | Direct DB; rollup writes `usage_daily_aggregates` (`services/admin/rollup.py:132-138`) | Rollup is a derived view; it must never become money authority |

### S4 workspace partition (`platform-workspace` image, workspace-OWNED mounts)

| Owned tables | Read-only external data | Access path | Migration notes |
|---|---|---|---|
| Conversations/messages: `conversations`, `messages`, `message_versions`, `generation_runs`, `attachments`, `conversation_shares`, `conversation_search_index` | `api_keys`, `providers`, `models`, budget holds | Direct DB today; generation writes from both S1 and S4 (§2.1-2.3) | `ADR-12` proposes S4 creates message ids and owns row state; S1 keeps SSE buffers (PROPOSAL, `ADR-12.md:1`) |
| Ledger: `request_logs`, `export_events` | `api_request_logs` for merged analytics | Direct DB; `ledger-append target=request_logs` (`api/request_logs/internal.py:361`) | Only `request_logs` emits `usage.recorded` (`LEDGER_OWNERSHIP.md:10`) |
| Prompt logging: `prompt_logs`, `prompt_logging_settings`, `prompt_logging_key_targets`, `prompt_logging_key_overrides` | Key/provider/model names for display | Direct DB via queue (`services/prompt_logging/queue.py:87`); no `ledger-append` target yet (`LEDGER_OWNERSHIP.md:23`) | Retention only NULLs bodies, never deletes rows (`services/prompt_logging/retention.py:29-37`) |
| Tracing: `traces`, `spans` | Prompt-log rows | Direct DB (`services/tracing/recorder.py:52-57`) | Canonical tables stay here (`LEDGER_OWNERSHIP.md:14`) |
| KB/memory: `knowledge_bases`, `kb_documents`, `kb_chunks`, `kb_ingest_jobs`, `kb_chunk_embeddings`, `kb_embedding_migrations`, `memory_fact_embeddings`, `memory_facts` | Embedding model registry; Qdrant vectors | Direct PG + Qdrant (`services/kb/qdrant_store.py:79`); `embd` sidecar for vectors | PG holds point mappings; vectors live in Qdrant (`REGISTRY_OWNERSHIP.md:17`) |
| Guardrails: `guardrail_policies`, `guardrail_rules`, `guardrail_evaluator_configs`, `guardrail_assignments`, `guardrail_triggers` | Model/provider catalog for evaluators | Direct DB; remote eval seam `POST /internal/v1/guardrail-eval` (`api/evals/internal.py:155`) | Per `ADR-08.md:5`, deterministic scan is compiled into S1; policy rows stay S4 |
| Evals/scores: `eval_datasets`, `eval_items`, `eval_runs`, `scores`, `benchmark_runs` | Model outputs, datasets | Direct DB; raw SQL for `eval_runs` (`api/evals/service.py:148,191`; `services/evals/worker.py:108,192`) | `Score.experiment_id` is the run id (`LEDGER_OWNERSHIP.md:13`) |
| Agents/secrets/tools: `agents`, `agent_versions`, `agent_tool_bindings`, `agent_kb_bindings`, `agent_guardrail_bindings`, `agent_runs`, `agent_steps`, `agent_approvals`, `agent_grants`, `secrets`, `secret_versions`, `secret_access_events`, `tools`, `mcp_servers`, `tool_credentials`, `tool_invocations` | KB ids, guardrail ids, tool endpoints | Direct DB (`api/agents/router.py:37`, `api/tools/router.py:39`) | Secrets are encrypted at rest; versions append-only by convention |
| Prompts/shares/exports: `prompt_templates`, `prompt_versions`, `prompt_associations`, `conversation_shares`, `export_events` | Conversation/message rows | Direct DB (`api/prompts/router.py:34`, `api/shares/router.py:17`, `api/exports/router.py:18`) | Export events are per-user deletion targets (`services/jobs/scheduler.py:444`) |
| Model repository: `canonical_model`, `model_repository`, `model_repository_sources`, `model_repository_sync_runs`, `embedding_models` | External models.json; provider catalog | Direct DB sync (`services/model_repository/sync.py:244`) | `ADR-03.md:5` ratifies `model_repository→S4`; sync-owned rows are never hand-edited (`REGISTRY_OWNERSHIP.md:10-11`) |
| Outbox: `outbox_events` | Writer tables | `services/outbox/append.py:24`; relay `services/outbox/relay.py:46,90` | Per-writer schema in the split; PG outbox → Valkey Streams (`ADR-07.md:6`) |

### Shared infrastructure and sidecars

| Component | Owned data | Access path | Migration notes |
|---|---|---|---|
| `postgres` | All relational tables above | SQLAlchemy sessions (`core/dependencies.py:29`; `core/deps.py:1-6` re-export shim) | One instance, three schemas at target (`ADR-03.md:6`) |
| `valkey` | Rate windows, spend counters, reservations, idempotency, key-context cache, generation buffers | `services/cache/client.py:46`; Rust `rust/gateway/src/limits.rs:317` | Spend is never cached stale (`ADR-13.md:5`) |
| `qdrant` | Vectors only, per embedding model (`kb_chunks__<model_key>`) | `services/kb/qdrant_store.py:1-11` | Payload carries ids only — no text, no secrets (`qdrant_store.py:9-11`) |
| `embd`, `ocr`, `laya` sidecars | No PG tables; model caches | HTTP (`services/embeddings/client.py:58`, `services/ocr/client.py:35`, `services/guardrails/laya.py:55`) | Sidecars unchanged (`ADR-14.md:14-18`) |
| `frontend` | None | HTTP | — |

## 2. Cross-domain writer findings

These are the places where more than one module writes the same table. Each
must be resolved before schema-per-service cutover.

1. **`messages` + `conversations`** written by four modules: `api/conversations`
   (`service.py:169-175` Conversation, `:349-378` Message via `add_message` at
   `:309`), `api/messages` (`service.py:331-340`, `:407-429`, `:436` update,
   `:443-472`), `api/gateway` (`chat_service.py:370-400`,
   `stream_service.py:376-406`, `tree_service.py:186-204`, `_shared.py:441`
   update), and `services/generation` (`__init__.py:142-154,545`;
   `finalize.py:309-313`).
2. **`generation_runs`** written by `api/gateway`
   (`tree_service.py:193-204`, `stream_service.py:395-406`,
   `chat_service.py:399-400`) and `api/messages` (`service.py:473`), then
   updated by `services/generation/finalize.py:309-313`.
3. **`conversation_search_index`** written by `services/search.py:44,78,101`
   and deleted by `api/messages/service.py:309`.
4. **`secret_versions`** written by `api/agents/service.py:708,790` and
   `services/secrets/resolution.py:76,131`.
5. **`prompt_logs`** written by `services/prompt_logging/queue.py:87` and
   `capture.py:181-182`, then deleted/updated by
   `api/prompt_logging/records.py:383,390,411,420`.
6. **`eval_runs` + `scores`** written by `api/evals/service.py:148` (INSERT),
   `:191` (UPDATE), `:212` (Score) and `services/evals/worker.py:90` (Score),
   `:108`, `:192` (UPDATE).
7. **`notifications`** written by `services/guardrails/notify.py:125,213` and
   `services/orgs/audit.py:22`.
8. **Retention/account-purge deletes ~40 tables**:
   `services/jobs/scheduler.py:300-735` (`_purge_user_data`) issues 36 explicit
   `delete()` calls (agents, grants, runs, models, keys, logs, conversations,
   eval rows, guardrail rows, KB, tools, secrets, privacy rows, …) plus
   `db.delete(user)` at `:785`, whose FK cascades reach the remaining tables.
   The prompt-log retention job itself only NULLs ciphertext
   (`services/prompt_logging/retention.py:29-37`), it does not delete.
9. **`outbox_events`** appended by any writer through
   `services/outbox/append.py:24` and consumed by
   `services/outbox/relay.py:46,90`.

## 3. Shared identity facts

Verified by scanning `ForeignKey("…")` declarations in
`backend/src/tollms/models/*.py` (26 files reference users, 17 reference orgs):

- `users` is referenced by **59 FK columns across 50 tables**.
- `organizations` is referenced by **28 FK columns across 28 tables**.

These are exactly the FKs that `ADR-03.md:6` forbids across schemas. The
migration must replace them with logical UUID columns plus ownership checks in
each service (`ADR-03.md:5` already shows the bare-UUID precedent:
`kb_chunk_embeddings.chunk_id`, `BudgetHold.run_id` at `models/budgets.py:88`).

## 4. Migration plan (ADR-03 schema-per-service)

Current state: **one linear Alembic chain**, 19 revisions in
`backend/alembic/versions/`, head `db02_db11_missing_fk_indexes`
(`db02_db11_missing_fk_indexes.py:39-40`; no revision declares it as
`down_revision`). ADR-03 targets per-service chains
(`ADR-03.md:6`), so the split of this chain is itself part of the work.

Additive phases (no destructive step until verified):

1. **Inventory (this doc).** Writer matrix + identity FKs above.
2. **Additive schema setup.** Create `gateway`/`platform`/`workspace` schemas
   and per-service Alembic envs; keep every table where it is. Add outbox and
   dispatch tables. No data moves.
3. **Dual-write.** Owning service writes; legacy writer keeps writing the same
   rows in the same transaction until its readers migrate. Ledger rows are the
   hard case: `api_request_logs`, `request_logs`, `messages` are three distinct
   ledgers and must not be merged (`LEDGER_OWNERSHIP.md:3`).
4. **Backfill + validate.** Row counts per table, FK orphan checks, and ledger
   reconciliation (request id agreement is fail-closed per
   `LEDGER_OWNERSHIP.md:18`).
5. **Cut reads** to the owning service's internal API
   (`key-context`, `model-entry`, `ledger-append`, `budget-*`).
6. **Cut writes**, stop the legacy writer, keep the old table read-only.
7. **Contract.** Drop old tables only after the compatibility window closes
   and validation is green.

Compatibility window duration: **UNKNOWN** — no ADR states a number.

Validation gates: single Alembic head + `alembic check`; FK/index catalog
diff; per-table row counts; ledger totals equal before/after; no cross-schema
FKs. Rollback: keep the source table and dual-write until step 7; each
migration keeps its `downgrade()` (e.g. `db02_db11_missing_fk_indexes.py:68-70`).

Live catalog facts carried into the plan:

- **27 FKs without supporting indexes** (`docs/quality/REQUIREMENT_TRACKER.md:215`,
  DB-01) — 14 of them cascade/set-null; the missing-index set is exactly what a
  schema move would have to carry.
- **`security_audit.actor_org_id` has no index**
  (`models/security_audit.py:94`; `REQUIREMENT_TRACKER.md:216`, DB-02).
- **Duplicate `key_routing_configs` index pair**: the unique constraint on
  `api_key_id` (`alembic/versions/routing_rel13_key_routing_budgets.py:41`)
  already creates an index, and `ix_key_routing_configs_key` is created on the
  same column (`:43`; mirrored at `models/routing.py:28`); `ix_key_routing_configs_created`
  (`:44`, `routing.py:29`) is the second index of the pair.

## 5. UNKNOWNs

- Which tables the final `gateway` schema keeps (only `api_request_logs` is
  named in the contracts; Valkey state is not a table).
- Whether `api_request_logs` moves to S3 before or after the Rust gateway
  becomes the only edge.
- Partition ownership of `embedding_models` and `provider_catalog`: registry
  semantics say platform/BYOK (`REGISTRY_OWNERSHIP.md:13,16`), mounts say
  workspace (`apps/platform_app/main.py:39-40,62`). Both are evidenced; the
  ADRs do not resolve it.
- Compatibility window duration and the deploy-cadence trigger for the S3/S4
  split (`ADR-02.md:5` says it is open).
