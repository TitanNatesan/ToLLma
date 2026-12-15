# ToLLma V2 — Pre-Implementation Review (DESIGN-ONLY)

Date: 2026-11-08. Branch `org`. No source, tests, config, migrations, or database state touched —
only the six V2 architecture deliverables were edited and this review file created.
Verification: `python3` cross-doc check — all 38 JSON tables and 29 APIs referenced across the
Markdown docs, zero stale canonical names, all Mermaid fences balanced.

## 1. Issues found (7 required areas + 1 cross-doc)

1. **Version lifecycle underspecified.** Published `agent_versions`/`prompt_versions` had no
   `published_at` anchor, no draft cap, no pointer invariant for `agents.active_version_id` /
   `prompt_templates.current_version_id`, and rollback/archive semantics lived only in prose.
2. **Single point column per chunk/fact.** `kb_chunks.qdrant_point_id` / `embedding_model_id`
   (and memory equivalents) cannot represent dual-write, backfill progress, validation, cutover,
   rollback, or retirement without destructive UPDATEs.
3. **Credential model too narrow.** `tool_credentials.credential_ref` (provider-credential name)
   covered HTTP tools only, overloaded the provider registry, and had no rotation/versioning/audit
   story for MCP servers or future integrations.
4. **Budget reservation lifecycle implicit.** Agent/tool spend was pointed at the existing
   Valkey reservation path with no durable representation of outstanding holds across
   restarts — run-level caps unenforceable after a crash.
5. **Agent-run attribution ambiguous.** `agent_runs` lacked `initiated_by`, tenant scope,
   `agent_id`, `api_key_id`, `trace_id`, and lifecycle timestamps — authorization and audit
   queries would have required joins through nullable polymorphic paths.
6. **Qdrant authz underspecified.** "Tenant filter first" did not define the PG-first resolution
   order, client-filter handling, per-point result validation, or deletion consistency.
7. **Schema hygiene gaps.** MCP direction (`TOOLS → MCP_SERVERS`) was backwards in the ERD;
   `tools.mcp_server_id` column missing; binding tenant-compatibility unenforced; retention/
   zero-retention/FK semantics scattered; budget-event retention undefined.
8. **Cross-doc drift.** Three naming variants across docs (roadmap `prompt_template_versions`,
   `agent_mcp_bindings`, `agent_model_bindings`, `agent_run_steps`, `agent_tool_grants`,
   `eval_dataset_items`, `budget_pool_events`; management endpoints written as `/v1/*`;
   mismatched reliability path, agent-run paths, migration contents, interrupt envelope).

## 2. Corrections made

- **Lifecycle (§ERD 4/12, contracts §3/6, ADRs):** `published_at` immutability anchor on both
  version tables; one-open-draft rule; allowed transitions `draft→published→archived` only;
  publish/rollback = parent-pointer moves (`active_version_id` added to `agents`);
  pointer invariant (same-parent + `published`); `RESTRICT` FKs; service guard 422 +
  regression tests instead of triggers. New **ADR-18**.
- **Embeddings (§ERD 8b/8c/24b, contracts §4, ADR-15):** `kb_chunk_embeddings` +
  `memory_fact_embeddings` (`UNIQUE(chunk|fact, model)`, per-space `point_id`/`collection_name`,
  `queued|indexed|failed|stale`) + `kb_embedding_migrations` state machine with validation
  evidence; protocol dual-write → validate (count + spot cosine + recall parity) → single-UPDATE
  cutover → reverse-UPDATE rollback → offline retire. Point/space columns removed from chunk/fact rows.
- **Secrets (§ERD 22–22d, contracts §7/7b, ADR-16):** generic `secrets` (XOR scope, kind,
  rotation deadlines) + immutable `secret_versions` (Fernet blobs) + append-only
  `secret_access_events`; write-only material APIs, metadata-only reads, executor-only
  in-memory resolution; `tool_credentials.secret_id` + `mcp_servers.secret_id` pointers;
  EXISTS provider credentials untouched (optional adoption). `tools.mcp_server_id` added with
  kind-consistency CHECK; ERD MCP direction fixed.
- **Budgets (§ERD 30b, contracts §11, ADR-19, roadmap P1):** `budget_holds`
  (`held→settled→refunded→expired`, micro-USD, reconciler-refunded) written only for work
  outliving its request; single-request path unchanged; every agent step re-enters
  `enforce_chat_policy` + run-cap check; invariant settled + held ≤ cap chaos-tested.
  ADR-10/14 updated; no parallel limiter introduced.
- **Attribution (§ERD 16, contracts §6):** `agent_id`, `owner_user_id/org_id` (XOR, copied at
  invoke, service-checked), `initiated_by_user_id NOT NULL`, `api_key_id NULLABLE`,
  `trace_id`, `started_at/finished_at`, per-scope indexes; mid-run revocation re-checked per
  billable step.
- **Qdrant authz (ERD Qdrant strategy, arch §4.7 row 8, ADR-17):** mandatory 5-step protocol
  (PG scope → PG ID set → server-built filter with tenant predicate + ID allow-list + model pin →
  per-point validation fail-closed → text from PG only); client filters narrow-only, unknown keys
  422; deletion fail-closed at read time + read-back sweeper; six mandatory test classes.
- **Hygiene (§ERD Cross-cutting, all docs):** FK semantics table (CASCADE/SET NULL/RESTRICT with
  EXISTS precedents); binding same-scope rule (422 + publish re-validation); KB purge order
  (Qdrant + objects before PG rows) with two-phase object sweep; zero-retention suppression rules
  (retrieval bodies never in logs/spans/evals; mandatory `expires_at` on zero-retention memory);
  trace/span retention inheritance; `budget_events` 13-month retention; immutable/append-only
  service-guard + test matrix.
- **Consistency:** canonical names fixed everywhere (`prompt_versions`, `prompt_associations`,
  `agent_tool_bindings`, `agent_kb_bindings`, `agent_guardrail_bindings`, `agent_steps`,
  `agent_grants`, `eval_items`, `budget_events`); management routes `/api/v1/*`, public invoke
  stays `POST /v1/agents/{id}/invoke`; reliability read at
  `GET /api/v1/providers/{id}/reliability`; agent runs/approvals under `/api/v1/agents/...`;
  budgets via pools + events (no debit/credit routes); migration contents updated
  (`routing_rel13` +holds, `kb_embd14` +mapping tables, `agents_tools16` +secrets/agent cols,
  `memory17` +mapping); interrupt envelope unified to contracts shape.
- **ADRs:** new ADR-15 (mapping tables), ADR-16 (vault), ADR-17 (PG-first authz), ADR-18
  (lifecycle), ADR-19 (holds); ADR-03/10/11/14 consequences updated. Product-owner [HARD]
  constraints preserved — no approved decision was weakened.

## 3. Remaining risks

1. **Extra read-path joins** (mapping tables, PG ID-set resolution) add retrieval latency —
   bounded by top-k × fan-out, must be measured in P2 perf tests (risk accepted, monitor).
2. **Reconciler correctness** (holds vs Valkey vs ledgers) is the hardest money-path logic in V2 —
   kill-mid-request chaos test is load-bearing; do not dilute its acceptance gate.
3. **Secret resolution hop per tool call** — cacheable in-request only; audit that no cache
   persists material across requests (test required in P4).
4. **Zero-retention + retrieval interplay** relies on every read path checking scope policy —
   code-review checklist item for P2/P5, plus a dedicated test class.
5. **Draft-cap and pointer-invariant races** (two concurrent publishes) — service must serialize
   on the parent row (`SELECT … FOR UPDATE` pattern); test concurrent publish.
6. **Phasing discipline** — P4 (agents/tools) must not start before P1 holds + P2 mapping +
   P3 spill-to-disk land; the roadmap's sequential Alembic gate enforces part of this, code
   review must enforce the rest.

## 4. P0 readiness assessment

**P0 is READY to begin.** P0 ships no schema changes (tenancy helpers, layer-inversion fixes,
queue-depth metrics/alerts) and none of the corrections above alter P0's scope — they only add
precision to the consumers P0 unblocks. Acceptance gates unchanged: zero `services → api`
imports, inversion grep clean, Alembic head unchanged, full pytest + OpenAPI dup check green.
No P0 work is invalidated by the review; no P0 work needs redoing.

## 5. Blockers

**None for P0.** Pre-P1 entry conditions (not blockers yet): reconciler design ownership for
`budget_holds` (P1), embedding-model shortlist for the registry seed (P2), eval-harness scope for
recall-parity gates (P2/P3). Deferred items (GraphRAG, semantic cache, billing) remain gated on
their documented entry criteria — no action needed.

## Validation performed

- First-hand EXISTS re-verification: Fernet (`core/crypto.py:12-14`), provider credential
  encrypt/decrypt paths (`api/providers/service.py:58-66,222,261`), `enforce_chat_policy` order
  (`key_policy.py:219-280`), `check_request` reserve + rollback (`limits.py:564-640`),
  `record_usage` delta reconcile (`limits.py:615+`), FK conventions (`message.py:113-128`,
  `conversation.py:40-63`, `attachment.py:33-37`), zero-retention (`resolution.py:53-97`),
  404-oracle (`guards.py:357-374`).
- Automated: JSON parses; 38 tables + 29 APIs + Qdrant patterns present across all five
  Markdown docs; zero stale canonical names; all Mermaid fences balanced.
- `git status`: only the six V2 docs (modified), this review file + memory append (new),
  plus pre-existing unrelated entries. No application code touched.
