# 06 — Target Data Ownership (Stage B, APPROVED-TARGET)

Status: **APPROVED-TARGET** — desired end-state, not current behavior. Current behavior:
`01_CURRENT_IMPLEMENTATION_INVENTORY.md` §3.4 (100 tables / 41 model files,
20-migration linear chain head `db12_index_debt_close`), `TOLLMA_DATA_OWNERSHIP.md`,
`DATA_OWNERSHIP.md`. Every section below is **APPROVED-TARGET** unless marked **[C]**
(current, verified) or **[M]** (migration-only scaffolding, deleted at cutover).

Rule: **no new infra, no prod claims, no compose edits in this doc.**

## 1. Per-domain authoritative owner (TARGET)

`owner` = sole writer. All other services read via the listed seam or not at all.
Verified baselines: `__tablename__` grep (100 tables), `services/outbox/append.py:1`
(caller owns commit), `services/cache/keys.py` (`tollma:` prefix), `qdrant_store.py:32`
(`PAYLOAD_KEYS`), `models/tools.py:40-41` (owner-XOR).

| # | Domain | TARGET owner | Tables / stores | Read seam for non-owners |
|---|---|---|---|---|
| D-01 | Users / orgs / memberships / teams / invites | **platform** (platform-workspace, platform partition) | `users`, `organizations`, `memberships`, `permission_sets`, `permission_set_permissions`, `membership_permission_sets`, `teams`, `team_memberships`, `team_permission_sets`, `invitations`, `password_reset_tokens` | `require_org_member/perm` authz checks; `KeyContext._assignee_active` liveness read only |
| D-02 | API keys + policy + routing | **platform** (`api/keys/` router) | `api_keys`, `api_key_policies`, `api_key_ip_rules`, `api_key_model_permissions`, `key_routing_configs`, `routing_decisions` | `keys/internal.py` key-context seam; `tollma:keytomb:*` invalidation (not truth) |
| D-03 | Credentials broker + vault | **platform broker** (`api/providers/internal.py`) + **KEK vault** (`core/crypto.py:1`, `credentials_kek_id`) | `providers` credential columns, `tool_credentials` (`secret_id` pointers), guardrail evaluator credential pointers, embedding-model credential pointers | `credential_ref` only (60s single-use Valkey `tollma:credref:*`, atomic GETDEL, fail-closed `internal.py:227-274`); raw secrets never cross seams |
| D-04 | Catalog / repository / models | **platform-workspace**, one match path | `provider_catalog` (display seed), `model_repository` + `model_repository_sources` + `model_repository_sync_runs` (canonical sync), `models` (user rows), `canonical_model` | `repository/internal.py` model-match seam (sole match authority); catalog = display projection, models = user projection |
| D-05 | Budgets / holds / events | **platform** (`api/budgets/internal.py`) | `budget_pools`, `budget_holds`, `budget_events` | hold/settle/refund seams; one owner-commit per request (MONEY-002, `models/outbox.py:28`) |
| D-06 | Usage aggregates + request ledgers | **platform-workspace** (DB authority) | `usage_daily_aggregates`, `request_logs`, `api_request_logs`, `export_events` | `request_logs/internal.py` ledger-append seam; Rust `LedgerSink` → seam caller; analytics rollups derive, never write |
| D-07 | Conversations / messages / generations | **workspace** (platform-workspace, workspace partition) | `conversations`, `messages`, `message_versions`, `generation_runs`, `attachments`, `conversation_search_index`, `conversation_shares` | `conversations/internal.py` compaction seam; edge keeps SSE buffers only (no row writes post-cutover) |
| D-08 | KB + embeddings + memory | **workspace** (`api/kb/` + `ingest_worker.py:322-368`) | PG: `knowledge_bases`, `kb_documents`, `kb_chunks`, `kb_chunk_embeddings`, `kb_ingest_jobs`, `kb_embedding_migrations`, `memory_facts`, `memory_fact_embeddings`, `embedding_models`; vectors: Qdrant per-model collections | `qdrant_store.py` REST upsert/search; embd/ocr/laya are stateless servants |
| D-09 | Agents / tools / guardrails / evals / prompts | **workspace** | `agents`, `agent_versions`, `agent_tool_bindings`, `agent_kb_bindings`, `agent_guardrail_bindings`, `agent_runs`, `agent_steps`, `agent_approvals`, `agent_grants`, `tools`, `mcp_servers`, `tool_credentials`, `tool_invocations`, `guardrail_policies`, `guardrail_rules`, `guardrail_evaluator_configs`, `guardrail_assignments`, `guardrail_triggers`, `eval_datasets`, `eval_items`, `eval_runs`, `scores`, `benchmark_runs`, `traces`, `spans`, `prompt_templates`, `prompt_versions`, `prompt_associations`, `prompt_logs`, `prompt_logging_settings`, `prompt_logging_key_targets`, `prompt_logging_key_overrides`, `secrets`, `secret_versions`, `secret_access_events`, `search` (+groups), `shares`, `notifications` | `evals/internal.py` guardrail-eval seam (THE cross-read); `tools/{registry,mcp,approvals,security}.py` shared registry under two routes; one approval primitive (agents impl as base), tool/run bind points are callers |
| D-10 | Audit / governance / privacy / ops | **platform** (intake) + **incidents** (case lifecycle) | `audit_logs`, `security_audit`, `governance` rows (`provider_policies` projection, `abuse_reports`), `incidents`, `legal_requests`, `legal_documents`, `legal_acceptances`, `vulnerability_reports`, `complaints`, `subprocessors`, `consent_records`, `retention_policies`, `dsr_requests`, `dsr_events`, `purge_audit_log` | governance/security/legal keep INTAKE endpoints; lifecycle transitions route through `api/incidents/` |
| D-11 | Outbox | **writer-owned rows; relay owned by platform-workspace** | `outbox_events` | `services/outbox/append.py:1` same-txn append (never commits); relay thread polls under `LOCK_OUTBOX_RELAY`, `XADD tollma:events`, marks published |

**[C]** today: platform-workspace writes all tables (R-1 COMPLETE: monolith deleted);
gateway-python-legacy writes generations/request_logs/outbox; provider-runtime writes none post-cutover
(borrows one provider-row read via `SessionLocal` until cutover); gateway writes
none (HTTP seams only); sidecars/landing write none.

## 2. Shared-Postgres-with-explicit-ownership (TARGET decision, recorded)

- **Decision:** ONE Postgres 17 instance, explicit per-table owner (§1). **No
  DB-per-service.** Rejected: separate databases per service (join/ledger
  reconciliation cost, dual-write explosion, no demonstrated isolation need).
- Schemas (`gateway`/`platform`/`workspace`) + per-service Alembic chains are
  post-P7 research only, not TARGET (`DATA_OWNERSHIP.md` §4 additive plan
  deferred); **no destructive DDL before dual-write validation**; single head
  stays green (`alembic check`) per ADR-05 (`08` ADR-05 authoritative).
- Cross-schema FKs become logical UUIDs + app-level ownership checks
  (`users` 59 FK cols / `organizations` 28 FK cols today — the exact set a schema
  move must carry; precedent: `kb_chunk_embeddings.chunk_id`, `BudgetHold.run_id`).
- **Evaluation note:** separate-access (per-service roles / connection strings)
  was evaluated and deferred — one shared role today; introduce least-privilege
  roles only with a demonstrated cross-service bypass. Controlled access = app-level
  seams + `INTERNAL_SERVICE_TOKEN` gates, not DB roles.

## 3. Single source of truth per duplicated pair (TARGET dedupe plan)

12 pairs from `01` §3.4 D1–D12. `keep` = authority; others become callers,
projections, caches, or deleted.

| Pair | TARGET truth | Dedupe plan |
|---|---|---|
| D1 models × catalog × repository (triple) | `repository/internal.py` match path | models = user projection, catalog = display projection, `provider_catalog` = display seed; one match path |
| D2 `analytics` × `analytics_api` | single shared rollup service under `api/analytics/` | both prefixes stay as thin routes until ALL consumers migrate (incl. `analytics-settings.spec.ts`); then drop one with alias window |
| D3 governance abuse-reports × incidents cases × security vuln-reports × legal-requests | `api/incidents/` case lifecycle | governance/security/legal keep intake endpoints; lifecycle via incidents (C-13) |
| D4 provider-policies (governance) × providers policies | `api/providers/` policies | governance copy → projection, no direct writes (R-7 gate) |
| D5 approvals (agents × tools × runs) | one approval primitive (agents impl as base) | tool/run bind points → callers with (approver, scope) |
| D6 `conversation_search_index` × messages + `tollma:search:*` | `messages` rows | search-index table = intentional FTS mirror (keep, document); cache mirrors, never writes |
| D7 embedding-models (metadata) × embedding-service (live proxy) | both (different things) | metadata ≠ proxy — keep both; single collection-naming authority (`qdrant_store.py:36`) |
| D8 runtime adapter factory × gateway adapters ×4 | runtime `default_adapter_factory` | gateway adapters → registrations into the factory |
| D9 `usage_daily_aggregates` × Valkey `usage_totals` × analytics rollups | `usage_daily_aggregates` table | Valkey = read cache with TTL; rollups derive, never write |
| D10 org key submodules × keys router | `api/keys/` router | orgs submodules → membership/ownership scope only, no key-state writes |
| D11 health impls ×4 | per-deployable contracts (VS-05) | NOT deduped — ready means different things per deployable (runtime Valkey `bypass`, ocr capability gate, Rust `/health/live`) |
| D12 `provider_catalog` × repository canonical | repository canonical | `provider_catalog` = display seed only |

**[M]** removal gates (no removal without green evidence): monolith after
platform-workspace serves 100% B3 for 2 releases + rollback drill; same-process
fallbacks after zero borrowed reads for 1 release; PY-02 shim after zero
`service.*` imports; Python B1 after differential-parity gate + 1 release shadow;
temp gateway mounts after gateway owns B2 for 1 release. Never-remove: `chat_service`
persistence, PG tables, S4 evaluators, runtime invoke/probe, `internal_auth`.

## 4. Valkey keyspace ownership (TARGET)

Prefix `tollma:`, sections double as invalidation scopes (`keys.py:3-4`).
Valkey **enforces or caches, never owns** — PG owns, Valkey mirrors, reconciler/TTL heals.

| Keyspace | TARGET owner | Rule |
|---|---|---|
| `session` / `sessions:*`, `verify_email`, `oauth_state` | platform (auth) | Valkey-only by design (no DB session table) |
| `keytomb:*` (90s, checked first) | platform (keys) | invalidation signal, not truth; outlives 30s `KeyContext` cache |
| `credref:*` (60s single-use GETDEL) | platform broker | request-bound, fail-closed; runtime-only redeem (N-01) |
| provider / `_models` / `_validation` / `_revalidation`, model, repository (`model/match/search`) | platform-workspace (provider/catalog) | read caches; gateway consumes via `store::Cache` |
| conversation / `messages` / `usage:*`, generation / `by-conv`, `gateway:*` (reserved), `usage_totals`, `org-settings` (reserved) | workspace | mirrors of D-06/D-07; rollups derive, never write |
| `analytics`, `search`, `share` | workspace | read caches over owned rows |
| `ratelimit:*`, `login_attempts:*` | platform (auth) | Valkey-only counters, sha256 digest, no PII |
| `metrics:*` | platform-workspace | counters only |
| locks: `LOCK_REPO_SYNC`, `LOCK_SCHEDULER`, `LOCK_OUTBOX_RELAY`, `LOCK_KB_INGEST` (+`provider_refresh_lock`) | owning worker's deployable | single-active guards; ingest-lock stall + shutdown-budget are accepted residuals |
| `tollma:events` stream | platform-workspace relay | at-least-once `XADD` (`MAXLEN ~100k`); consumers MUST dedupe on `(request_id, event_id)`; no consumer group until a second consumer is demonstrated |

**[C]** no Valkey Streams consumers beyond the relay; ingest/promptlog are
in-process threads, not `XADD` consumers.

## 5. Qdrant collections (TARGET = current, ratified)

- Per-model collections `<kind>__<model_key>` (`qdrant_store.py:36` via
  `embedding_mappings.mapping.collection_name_for`); single naming authority.
- Payload allowlist exactly `(org_id, user_id, kb_id, doc_id, chunk_id,
  embedding_model_id)` (`qdrant_store.py:32`) — **no text, no secrets**;
  tenant check `check_payload()` enforces org/user scoping.
- PG owns chunk text + mappings (`indexed_chunks` derived from
  `kb_chunk_embeddings`, never trusted); Qdrant unreachable = fail-closed
  per-request, never boot-gating. Dual-write migration path via
  `dual_write_model_id` (`api/kb/migrations.py:101-116`).

## 6. Filesystem / object (TARGET = current, ratified)

- Attachments + KB originals under `STORAGE_DIR` / `LOCAL_STORAGE_PATH` (local FS,
  `config.py:194-198`), served only through owned endpoints.
- embd weights `/models` (`embd_model_cache`); TEI reads same vol `:ro`; OCR
  `/models` (`ocr-model-cache`); laya `/app/.cache`; purge backends (`kb/purge.py`) +
  `purge_audit_log` table.
- No S3/object store: rejected (no demonstrated need; local FS + owned endpoints suffice).

## 7. Transaction boundaries (TARGET = current, recorded)

- `get_db()` per-request (`core/dependencies.py:29`), **no commit inside** —
  callers own the commit; `run_db_sync()` offloads sync calls via `asyncio.to_thread`.
- Outbox append is same-transaction, never commits (`append.py:1`); one owner-commit
  per request (MONEY-002); `append_best_effort` commits only post-commit branches
  (api_request_logs, holds) — crash between commits = terminal hold + lost event
  (reconciler + Valkey TTL heal, accepted).
- Background threads (relay, KB ingest) open their own `SessionLocal`.
- Flush-vs-commit: hot paths mix `db.flush()` (outbox, memberships, embeddings,
  request_logs) with owning `db.commit()` (promptlog queue, retention, generation
  finalize, eval worker) — recorded, not changed.

## 8. Tenant isolation (TARGET decision, recorded)

- **Owner-XOR enforced at the DB layer:** `tools` / `mcp_servers` exactly-one owner
  (`(owner_user_id IS NULL) <> (owner_org_id IS NULL)`, `models/tools.py:40-41`);
  `scores` user-XOR-org (`models/scores.py:30-32`).
- Live org-liveness: `KeyContext` checks `_assignee_active` on hit and miss;
  disabled/expired/owner-blocked → 403 context, unknown/revoked → 404-oracle.
  Platform-admin reads scope by explicit org/user key, never ambient identity.
- **No RLS adopted (decision + reason):** verified — zero `ENABLE ROW LEVEL` /
  `CREATE POLICY` / RLS references in `models/` (grep 2026-12-13). Enforcement stays
  at app level (membership/owner checks + internal-auth gates). Rationale: single
  shared role + seam-mediated cross-service reads make RLS redundant cost without a
  demonstrated bypass; revisit only with evidence of a cross-service bypass.
- Accepted gaps (documented, not fixed here): `conversations.user_id`-only FK
  (org scoping app-side); `budget_pools/scope_id` + `budget_holds.scope_id`
  logical UUIDs without FK; guardrail system templates (`org_id IS NULL` +
  `is_template`) rely on read-path filtering.

## 9. Data-flow diagrams (TARGET)

```mermaid
flowchart LR
    subgraph PG["Postgres — system of record"]
        ID["D-01 identity · D-02 keys<br/>D-03 creds · D-04 catalog<br/>D-05 budgets · D-10 audit"]
        WS["D-07 conv/msgs · D-06 ledgers<br/>D-08 KB/memory · D-09 agents++"]
        OB["D-11 outbox_events<br/>writer-owned rows"]
    end
    subgraph VY["Valkey — enforce/cache, never own"]
        KX["KeyContext 30s + tombstone 90s"]
        CR["credref 60s single-use"]
        SP["spend counters + holds mirror"]
        EV["tollma:events stream"]
    end
    subgraph QD["Qdrant — vectors only"]
        VV["per-model collections<br/>PG owns metadata"]
    end
    RS["gateway (Rust, T)"] -->|"seams only, no PG"| ID
    RS --> KX & CR & SP
    RT["provider-runtime"] -->|"redeem credref"| CR
    PW["platform-workspace"] -->|"direct, sole writer + relay"| PG
    PW -->|"XADD"| EV
    PW -->|"REST upsert/search"| VV
    GP["gateway-py (C fallback :8103 / T rollback)"] -->|"sweep rows only (T)"| PG
```

```mermaid
sequenceDiagram
    participant O as owner tx (platform-workspace)
    participant B as outbox_events
    participant R as relay thread
    participant V as tollma:events
    O->>B: append_event flush (no commit)
    O->>O: commit owner row + event atomically
    R->>B: poll unpublished (LOCK_OUTBOX_RELAY)
    R->>V: XADD tollma:events (BEST-EFFORT)
    R->>B: mark published_at + commit
    Note over O,V: money adopts on (request_id,type); consumers dedupe on (request_id,event_id)
```

## Validation performed (read-only + fence sanity)

1. `grep -h __tablename__ models/*.py` — 100 values / 41 files (matches `01` §3.4).
2. `services/outbox/append.py:1,24,75` — same-txn append + best-effort split verified.
3. `services/cache/keys.py` — `tollma:` prefix + 4 locks catalogued.
4. `qdrant_store.py:32-40,133,181-185` — `PAYLOAD_KEYS` + naming + tenant check verified.
5. `models/tools.py:40-41` — owner-XOR verified; `models/` RLS grep — zero hits (no-RLS decision grounded).
6. `python3 -c` fence sanity + `git diff --check` on this file (below).
