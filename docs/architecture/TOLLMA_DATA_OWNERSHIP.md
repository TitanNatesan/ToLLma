# ToLLma Data Ownership

> Companion to `TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md` (§4 + §10) and
> `TOLLMA_SERVICE_OWNERSHIP.md`. This file owns: per-domain owner, direct-vs-mediated
> matrix, tenant isolation, txn boundaries, duplication/sync risks.
> Verified against `models/*.py`, `services/cache/keys.py`, `services/cache/constants.py`,
> `api/keys/internal.py`, `services/api_keys/keys.py`, `services/outbox/append.py`,
> `rust/gateway/src/store.rs`. Partial/Unverified items are marked inline.

Legend: `owner` = sole writer; `direct` = SQL `SessionLocal`; `mediated` = internal HTTP
or same-process seam; `borrowed` = same-process until CUTOVER.

## 1. Per-domain owner

| Domain | Owner | Tables / stores |
|---|---|---|
| Identity / tenancy / orgs | platform | `users`, `organizations`, `memberships`, `permission_sets*`, `teams*`, `invitations`, `audit_logs` |
| API keys + policy | platform | `api_keys`, `api_key_policies`, `ip_rules`, `model_permissions`, `key_routing_configs`, `routing_decisions` |
| Provider credentials | platform | `providers` (+ `models`, `provider_catalog`); decrypt only in `keys/internal.py:276-292` |
| Conversations / messages | workspace (platform-workspace co-host) | `conversations`, `messages`, `message_versions`, `generation_runs`, `attachments`, `conversation_search_index`, `shares` |
| Budgets / holds / events | platform | `budget_pools`, `budget_events`, `budget_holds` |
| Outbox | writer-owned rows; relay owned by platform | `outbox_events` (relay `services/outbox/relay.py`, lock `tollma:lock:outbox_relay`) |
| KB / vectors | workspace | PG: `knowledge_bases`, `kb_documents`, `kb_chunks`, `kb_ingest_jobs`, `kb_chunk_embeddings`, migrations; vectors: Qdrant per-model collections |
| Embedding registry | workspace | `embedding_models`, `memory_fact_embeddings` |
| Memory | workspace | `memory_facts` (+ `memory_fact_embeddings`) |
| Agents / runs / tools | workspace | `agents*`, `agent_runs`, `agent_steps`, `approvals`, `grants`, `tools`, `mcp_servers`, `tool_credentials`, `tool_invocations` |
| Guardrails | workspace | `guardrail_policies`, `rules`, `evaluator_configs`, `assignments`, `triggers` |
| Prompts / templates | workspace | `prompt_templates`, `versions`, `associations` |
| Evals / scores / traces | workspace | `eval_datasets`, `eval_items`, `eval_runs`, `scores`, `benchmark_runs`, `traces`, `spans` |
| Secrets | workspace (agents surface) | `secrets`, `secret_versions`, `secret_access_events` |
| Governance / privacy / ops | platform | `provider_policies`, `consent_records`, `retention_policies`, `dsr_*`, `legal_*`, `security_audit`, `incidents`, `notifications`, `usage_daily_aggregates` |
| Ledgers | split, never merged | platform: `api_request_logs`; workspace: `request_logs` (+ `messages` triplet) |
| Prompt logs | workspace | `prompt_logs`, `prompt_logging_settings`, `key_targets`, `key_overrides` |

## 2. Direct-vs-mediated matrix

| Service | Postgres | Valkey | Qdrant |
|---|---|---|---|
| monolith (opt-in) | direct (all owner tables) | direct (`tollma:*`) | direct REST |
| platform-workspace | direct (platform + workspace tables) | direct (cache, locks, `tollma:events` XADD) | direct REST (`qdrant_store.py`) |
| gateway-py | direct, sweep rows only (`gateway_app/main.py:72-80`) | direct | none (depends_on = boot order only) |
| provider-runtime | borrowed: same-process `SessionLocal` for platform-owned provider read (`session.py:1-9`, `runtime_app/main.py:6-9`); zero DB after CUTOVER | probe-cache only | none |
| gateway-rs SHADOW | never (`store.rs`-verified Valkey-only; full-workspace PG-absence: Partial — verified `store.rs` + `providers.rs` HTTP seams, not every file) | direct (limits/idem/spend-fallback) | never |

Alembic-vs-live drift: Unverified — 20 migrations claimed as system of record;
live-schema diff not audited here.

## 3. Tenant isolation

- Owner XOR: `tools` / `mcp_servers` enforce exactly-one owner
  (`owner_user_id XOR owner_org_id`, `models/tools.py:41`); `scores` enforces
  user-XOR-org (`models/scores.py:30-32`).
- Live org-liveness: `KeyContext` compile checks `_assignee_active(db, org_id, user_id)`
  on cache hit and miss (`services/api_keys/keys.py:353-435`,
  `api/keys/internal.py:184-207`); disabled/expired/owner-blocked key returns
  context so the edge maps to 403, unknown/revoked returns 404-oracle.
- Platform-admin org-blind: admin/aggregate reads scope by explicit org/user key,
  never ambient identity; membership gates (`require_org_member/perm`) own authz.
- Gaps (accepted): `conversations.user_id`-only FK — org scoping is app-side, no
  `org_id` FK; `budget_pools/scope_id` + `budget_holds.scope_id` carry
  check-constrained `scope_type` with no FK to the scoped table (logical UUID);
  guardrail system templates carry neither user nor org (`org_id IS NULL` +
  `is_template`, `models/guardrail.py:96-130`) and rely on read-path filtering.

## 4. Transaction boundaries

- `get_db` per-request (`core/dependencies.py:29-35`): one `SessionLocal` per
  request, closed after; async handlers offload sync calls via `run_db_sync`
  (`db/session.py:31-40`).
- Outbox owner-tx (`services/outbox/append.py:1-8,24-72`): `append_event` only
  `flush`es — the caller owns the commit; money types adopt on
  `(request_id, type)` via pre-check + partial-UQ savepoint fallback.
- Money two-commit MONEY-002 (accepted): owner commit first, then
  `append_best_effort` commits the outbox event in its own commit
  (`append.py:75-88`, `api/agent_runs/service.py:250-255`,
  `services/agents/executor.py:393-395`); crash between commits = terminal
  hold + lost event (reconciler + Valkey TTL heal).
- Flush-vs-commit mixed: hot paths mix `db.flush()` (outbox, memberships,
  embeddings, request_logs) with owning `db.commit()` (promptlog queue,
  retention, generation finalize, eval worker); `db.expire` used on lost
  default-key races (`api/keys/service.py:589,656`).

## 5. Duplication / sync risks

| Risk | Sides | Rule |
|---|---|---|
| Spend authority PG-vs-Valkey | `budget_holds` rows vs Valkey counters | Valkey enforces, PG mirrors; reconciler expires stale held rows; Valkey heals by TTL |
| KeyContext staleness | PG `api_keys` vs 30s cache | `CONTEXT_TTL_SECONDS = 30` (`services/api_keys/keys.py:27`); tombstones outlive cache (`TOMBSTONE_TTL_SECONDS = 90`, checked first) |
| Credential refs | Valkey-only `tollma:credref:*` 60s | single-use atomic GETDEL, request-bound, fail-closed (`api/keys/internal.py:227-274`) |
| KB dual-write order | PG chunk text (system of record) vs Qdrant vectors | PG owns metadata/mappings; Qdrant fail-closed per request, never boot-gating; `dual_write_model_id` migration path (`api/kb/migrations.py:101-116`) |
| PG-text / Qdrant-vector skew | chunk rows vs collections | `indexed_chunks` derived from `kb_chunk_embeddings`, never trusted (`migrations.py:76-87`) |
| Spend fallback | PG `key_policy.postgres_deny` vs Rust Valkey counters | `SPEND_SNAPSHOT_URL` unset = Valkey-lifetime fallback, fail-closed |

## 6. Ownership diagram

```mermaid
flowchart LR
    subgraph PG["Postgres (system of record)"]
        ID["identity keys budgets providers<br/>platform-owned"]
        WS["conversations ledger KB memory<br/>agents guardrails prompts evals<br/>workspace-owned"]
        OB["outbox_events<br/>writer-owned rows"]
    end
    subgraph VY["Valkey"]
        KX["KeyContext 30s + tombstone 90s"]
        CR["credref 60s single-use"]
        SP["spend counters + holds mirror"]
        EV["tollma:events stream"]
    end
    subgraph QD["Qdrant"]
        VV["vectors only<br/>PG owns metadata"]
    end
    MONO["monolith"] -->|"direct"| PG
    PLAT["platform-workspace"] -->|"direct + relay"| PG
    GWPY["gateway-py"] -->|"sweep only"| PG
    RUN["runtime"] -.->|"borrowed until CUTOVER"| PG
    PLAT -->|"XADD"| EV
    PLAT --> KX & CR & SP
    GWPY --> KX & SP
    RUN --> CR
    PLAT -->|"REST upsert/search"| VV
```

## 7. Event-driven flow

```mermaid
sequenceDiagram
    participant O as owner tx
    participant B as outbox_events
    participant R as relay thread
    participant V as tollma:events
    O->>B: append_event flush (owner commit owns row)
    O->>O: commit owner row + event atomically
    R->>B: poll unpublished (lock outbox_relay 600s)
    R->>V: XADD tollma:events (BEST-EFFORT)
    R->>B: mark published_at commit
    Note over O,V: money events adopt on (request_id,type); crash between owner commit and best-effort append = MONEY-002 accepted loss
```
