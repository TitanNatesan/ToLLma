# ToLLma V2 Architecture Decisions (ADRs)

> Status: DESIGN-ONLY. Every record is `Status: proposed`.
> Convention: **EXISTS** = current behavior with `path:line` anchor.
> **PROPOSED** = decision for V2. Product-owner hard constraints are marked [HARD].

---

## ADR-01 — Tenant model: org = workspace, no workspaces table [HARD]

- Context: Scoping today is user_id XOR org_id with 404-oracle guards
  (EXISTS pattern `backend/src/tollms/api/orgs/common/guards.py`; conversations
  user-owned, EXISTS `backend/src/tollms/models/conversation.py`). There is no
  workspaces table (verified zero hits; only docstring metaphors at
  `backend/src/tollms/services/prompt_logging/retention.py:7` and
  `backend/src/tollms/api/prompt_logging/records.py:44-45`).
- Decision (PROPOSED): org IS the workspace. No `workspaces` table, ever.
  Every new table carries nullable `user_id` XOR `org_id` (same 404-oracle
  semantics). Reusable scoping lives in one `common/guards`-style helper
  extended to the new domains — not a new abstraction per module.
- Alternatives: (a) separate workspaces table — rejected: duplicates orgs,
  doubles every authz check; (b) per-module scoping helpers — rejected:
  diverges semantics, oracle leaks.
- Consequences: all V2 tables (`agents`, `knowledge_bases`, `prompt_templates`,
  `tools`, `memory_facts`, …) follow the same scoping; frontend keeps one
  personal/org switcher.
- Status: proposed.

## ADR-02 — Single-process-first execution with persist-state interfaces [HARD]

- Context: Execution state is in-memory today — generation registry
  (EXISTS `backend/src/tollms/services/generation.py:184`, `:303`, `:386`) and
  prompt-log queue (EXISTS `backend/src/tollms/services/prompt_logging/queue.py:30`,
  `:236` drop-on-full). Restarts lose state.
- Decision (PROPOSED): keep single-process-first; every stateful flow
  (ingest jobs `kb_ingest_jobs`, agent `agent_runs`/`agent_steps`, approvals,
  tool invocations, budget reservations) persists state rows that are
  idempotent and restart-aware. Document per flow whether it is
  single-process-safe or needs-durable (durable = deferred worker).
- Alternatives: (a) introduce workers now — rejected [HARD]: ops cost without
  demand; (b) stay pure in-memory — rejected: repeats current durability gap.
- Consequences: adding a worker later is additive (claim job rows, same
  transitions); until then, long jobs must tolerate restart by resume/retry.
- Status: proposed.

## ADR-03 — Qdrant for vectors, not pgvector [HARD]

- Context: No vector store exists (zero hits for qdrant/pgvector).
- Decision (PROPOSED): Qdrant holds vectors ONLY (`kb_chunks__<model>`,
  `memory_facts__<model>`); Postgres holds all metadata and is the authz
  source. Every Qdrant query carries a Postgres-resolved ID filter.
- Alternatives: pgvector — rejected per product-owner constraint (ANN ops at
  scale, per-model collections, independent scaling).
- Consequences: dual-write consistency handled by outbox + reconciler;
  similarity NEVER replaces authz filtering (security §4.7 row 8).
- Status: proposed.

## ADR-04 — Independent embedding service, Laya philosophy [HARD]

- Context: No embedding path exists; gateway targets providers directly.
- Decision (PROPOSED): standalone internal `embd` service at
  `EMDB_URL=http://embd:8002` with `POST /v1/embed`, `GET /v1/models`,
  `GET /health`, `GET /ready`. Registry table `embedding_models` pins
  (model, dims, metric, version). Text-first, modality-aware later; batch;
  query-vs-doc encoding flags; never mix embedding spaces (verify on
  read/write). Self-hosted + external models coexist behind the registry.
- Alternatives: (a) in-process embeddings — rejected: blocks independent
  scaling and multi-model support; (b) per-app provider SDK calls — rejected:
  no version/dims discipline.
- Consequences: network hop per embed (batch to amortize); migration plan per
  model version with `__<model>` collection suffixes; per-space points tracked in
  `kb_chunk_embeddings` / `memory_fact_embeddings`, never mixed.
- Status: proposed.

## ADR-05 — Defer GraphRAG + semantic cache [HARD]

- Context: Retrieval is greenfield; hybrid lexical/vector covers the
  documented needs first.
- Decision (PROPOSED): ship PG + Qdrant hybrid; schema carries
  provenance/edge slots for a future graph, but no graph traversal and no
  semantic cache in V2 scope.
- Alternatives: build GraphRAG now — rejected: cost/complexity before
  evals prove the need (module I evals will measure the gap).
- Consequences: multi-hop quality ceiling documented; eval datasets must
  include multi-hop items to trigger the revisit.
- Status: proposed.

## ADR-06 — Deterministic-first guardrails; streaming audit-only [HARD]

- Context: Guardrail engines exist under `services/guardrails/`
  (EXISTS inversion at `backend/src/tollms/services/guardrails/llm.py:36-37`
  to fix per §4.5).
- Decision (PROPOSED): deterministic checks (schema, allow-list, PII/secret
  patterns, arg validation) stay blocking everywhere. Non-deterministic
  (LLM-judge) verdicts during streaming are advisory/audit-only — logged to
  spans + PromptLog, never mid-stream cancellations.
- Alternatives: block streams on judge verdicts — rejected: latency +
  retro-cancel UX + non-reproducibility.
- Consequences: judge recall gaps accepted; streaming acceptance = 100% of
  advisory verdicts persisted with trace linkage.
- Status: proposed.

## ADR-07 — Billing out of scope [HARD]

- Context: Spend tracking exists (org budgets; ledger patterns) but no
  invoicing/billing provider integration is designed.
- Decision (PROPOSED): V2 tracks and caps spend (`budget_pools`,
  `budget_events`, reservation flow) but builds no billing/invoicing/dunning.
  Threshold notifications come later (designed-for).
- Alternatives: full billing — rejected: scope; out-of-scope per owner.
- Consequences: pools enforce hard stops; finance export is ledger reads only.
- Status: proposed.

## ADR-08 — No orchestration framework (no LangGraph/CrewAI) [HARD]

- Context: Agent execution is greenfield; no framework is installed.
- Decision (PROPOSED): bounded-loop runner in `services/agents/` with
  persist-state `agent_runs`/`agent_steps`; no LangGraph/CrewAI without a
  written justification + eval evidence. Bounded loops (iteration/token/cost/
  duration caps), cancel, partial-failure, approvals are framework-independent.
- Alternatives: adopt a framework — rejected unless justification shows it
  beats the ~200-line runner on evals without violating gateway-policy,
  audit, or layering rules.
- Consequences: full control of policy injection points; team owns runner bugs.
- Status: proposed.

## ADR-09 — Routing-after-allowlist ordering [HARD]

- Context: Key routing fields reserved-unwired
  (EXISTS `backend/src/tollms/models/api_key.py:124-128`).
- Decision (PROPOSED): fixed pipeline order — authenticate → allow-list →
  route (`key_routing_configs` → logged in `routing_decisions`) → budget
  reserve → guardrails → provider. Routing may only narrow the allowed set,
  never widen it.
- Alternatives: route-before-allowlist — rejected: lets config escalate to
  disallowed models.
- Consequences: misconfigured routing fails closed with a logged decision row.
- Status: proposed.

## ADR-10 — Retry/breaker accounting safety

- Context: Spend enforcement exists; retries/breakers must not bypass it.
- Decision (PROPOSED): reserve → settle/refund around every provider attempt;
  retries are replayable-only with a bounded budget; `Retry-After` honored and
  propagated; Valkey breakers + half-open probes trip through the same
  reservation path; async reconciler closes orphaned reservations.
- Alternatives: post-hoc metering — rejected: double-spend and negative pools
  on retry storms.
- Consequences: slightly higher write load per attempt (one reservation row);
  kill-mid-request chaos test must balance.
- Status: proposed.

## ADR-11 — Tool abstraction over MCP (never raw MCP in agents)

- Context: `UnifiedRequest.tools` pass-through cited in brief
  (`unified.py:27`); gateway never executes tools today.
- Decision (PROPOSED): HTTP + MCP servers sit behind one `Tool` interface in
  `services/tools/`; agents call the abstraction. Registry (`tools`,
  `mcp_servers` with `secret_id`, `tools.mcp_server_id`), JSON-schema validation,
  generic `secrets` vault (Fernet, write-only material, immutable versions, access audit
  — EXISTS pattern `backend/src/tollms/core/crypto.py:12-14`), SSRF/egress
  allow-list, per-tool authz, timeouts, arg/output guardrails, approvals,
  full audit (`tool_invocations` with `args_hash` only).
- Alternatives: direct MCP passthrough — rejected: no uniform authz/caps/audit.
- Consequences: new transports implement the interface; MCP quirks isolated in
  one adapter.
- Status: proposed.

## ADR-12 — Memory scope tiers (user / org / agent; 5 storage tiers)

- Context: No memory tables exist; history/compaction must NOT be rebuilt
  (message-branch model EXISTS `backend/src/tollms/models/message.py:25-26`).
- Decision (PROPOSED): scopes user/org/agent; tiers working, short-term,
  long-term facts (`memory_facts` + `memory_facts__<model>`), semantic,
  ephemeral (Valkey). Pipeline: extract → validate → dedup → importance →
  expiry; corrections keep provenance; scoped deletion cascades PG + Qdrant.
- Alternatives: single global store — rejected: cross-scope recall/leak.
- Consequences: recall always scope-filtered first; deletion is a cascade job.
- Status: proposed.

## ADR-13 — Spans-additive observability

- Context: PromptLog queue drops on full
  (EXISTS `backend/src/tollms/services/prompt_logging/queue.py:236`) — fix first.
- Decision (PROPOSED): spans (`traces`, `spans`) are additive metadata writes
  that never gate request success; overflow becomes counter + span + durable
  outbox. Coverage: gateway/agent/model/tool/retrieval/embedding; attribution
  on every span; error taxonomy; retention incl. zero-retention; no bodies
  when capture off.
- Alternatives: blocking telemetry — rejected: observability must not cause
  outages.
- Consequences: traces may lag under load but requests stay green; trace
  explorer reads eventually-consistent data.
- Status: proposed.

## ADR-14 — Budget pools vs existing enforcement (extend, no rebuild)

- Context: Org budgets + key limits exist; brief cites
  `key_policy.py` / `limits.py` enforcement points.
- Decision (PROPOSED): add `budget_pools` + `budget_events` as the
  multi-grain (user/org/key/agent) reservation ledger plus `budget_holds` as the durable mirror
  of outstanding reservations (ADR-19);
  existing enforcement stays and is wrapped, not rewritten. Threshold
  notifications designed-for, built later.
- Alternatives: rewrite enforcement — rejected: regression risk on the money path.
- Consequences: two tables, one reservation API; reconcile job shared with ADR-10.
- Status: proposed.

---

## ADR-15 — Embedding mapping tables, not point columns (PROPOSED)

- Context: a single `qdrant_point_id` column per chunk/fact cannot represent dual-write
  (two live spaces), backfill progress, or rollback without destructive UPDATEs.
- Decision (PROPOSED): `kb_chunk_embeddings` / `memory_fact_embeddings` —
  `UNIQUE(chunk|fact, embedding_model_id)`, per-space `point_id` + `collection_name` +
  `indexing_status (queued|indexed|failed|stale)`; `kb_embedding_migrations` state machine
  (`in_progress→validated→cut_over→rolled_back|retired`) with validation evidence; read pin =
  single `knowledge_bases.embedding_model_id` UPDATE; old rows go `stale`, never deleted until
  the retention window passes.
- Alternatives: (a) columns per model — rejected: schema change per model, no backfill state;
  (b) in-place re-embed — rejected: no rollback, mixed-space window during migration.
- Consequences: one extra join on the read path (mapping → point id); migration/rollback/retire
  are data operations, never DDL. Trade-off accepted for safe space evolution.
- Status: proposed.

## ADR-16 — Generic secrets vault (PROPOSED)

- Context: provider credentials (EXISTS Fernet column on `providers`) cover providers only;
  tools/MCP/integrations need the same discipline without a second invention.
- Decision (PROPOSED): `secrets` (XOR owner scope, kind, rotation deadlines) + immutable
  `secret_versions` (Fernet blobs) + append-only `secret_access_events`. Write-only material APIs;
  executor-only in-memory resolution; `tool_credentials`/`mcp_servers.secret_id` hold pointers.
  EXISTS provider credentials stay untouched (optional adoption path, not a migration).
- Alternatives: (a) reuse provider rows for tool secrets — rejected: wrong ownership/lifecycle,
  pollutes provider registry; (b) env-only secrets — rejected: no per-tenant isolation, no rotation
  audit.
- Consequences: one vault to audit; rotation is insert + pointer bump; every resolution is logged
  without material. Cost: resolution hop per tool call (cacheable in-request only, never persisted).
- Status: proposed.

## ADR-17 — Qdrant authorization resolved in Postgres first (PROPOSED)

- Context: similarity search cannot express ownership; client filters cannot be trusted.
- Decision (PROPOSED): fixed 5-step protocol — PG scope resolution → PG authorized ID set →
  server-built Qdrant filter (tenant predicate mandatory + ID allow-list + model pin) → result
  validation (membership + tenant match, fail-closed) → text served from PG only. Deletion is
  fail-closed at read time (orphan points dropped) with a read-back sweeper for hygiene.
- Alternatives: (a) Qdrant payload-only filtering on client filters — rejected: forgery, no join to
  grants; (b) per-tenant collections — rejected: collection sprawl, migration × tenants.
- Consequences: an extra PG ID-resolution query per retrieval (chunked `match any`); bounded by
  top-k × chunk fan-out. Security property is structural, not conventional.
- Status: proposed.

## ADR-18 — Version lifecycle: draft → published → archived with parent pointer (PROPOSED)

- Context: "immutable" needs a precise meaning: drafts must be editable, published rows frozen,
  rollback must not rewrite history, and callers need a stable "current" reference.
- Decision (PROPOSED): version rows immutable from `published_at` on (service guard 422 +
  regression tests); exactly one open draft per parent; publish validates + moves
  `agents.active_version_id` / `prompt_templates.current_version_id` (pointer invariant:
  same-parent + `published` only); rollback = publish an older row; archive is terminal
  (`published→archived`, new runs blocked, history kept); all FKs into versions `RESTRICT`.
- Alternatives: (a) fully immutable from insert — rejected: no draft editing, poor UX;
  (b) status-only with no pointer — rejected: callers pin stale versions, rollback ambiguous.
- Consequences: pointer moves are the only mutation; audit shows full version lineage. Draft
  cap (one open draft) keeps the state machine trivially testable.
- Status: proposed.

## ADR-19 — Durable budget holds mirror ephemeral reservations (PROPOSED)

- Context: Valkey reservations (EXISTS `limits.check_request/record_usage`) are ephemeral and
  fail-open; agent runs outlive requests and restarts.
- Decision (PROPOSED): `budget_holds` (held→settled/refunded/expired) written exactly for work
  that outlives its request (agent steps, approved tool calls, retries); single-request calls use
  the existing Valkey path unchanged. Reconciler refunds expired holds; invariant
  settled + held ≤ cap is tested, including kill-mid-request chaos.
- Alternatives: (a) hold rows for every call — rejected: write amplification on the hot path for
  zero durability gain; (b) no holds (Valkey only) — rejected: restart leaks reservations against
  caps, run-level caps unenforceable.
- Consequences: minimal extra writes (long-lived work only); money-path stays single-gated.
- Status: proposed.

## Consistency note — exact contract names introduced (PROPOSED)

Tables: `key_routing_configs`, `routing_decisions`, `prompt_templates`,
`prompt_versions`, `prompt_associations`, `knowledge_bases`, `kb_documents`,
`kb_chunks`, `kb_chunk_embeddings`, `kb_embedding_migrations`, `kb_ingest_jobs`,
`embedding_models`, `agents`, `agent_versions`,
`agent_tool_bindings`, `agent_kb_bindings`, `agent_guardrail_bindings`,
`agent_runs`, `agent_steps`, `agent_approvals`, `agent_grants`, `tools`,
`mcp_servers`, `tool_credentials`, `secrets`, `secret_versions`,
`secret_access_events`, `tool_invocations`, `memory_facts`, `memory_fact_embeddings`,
`traces`, `spans`, `eval_datasets`, `eval_items`, `eval_runs`, `budget_pools`,
`budget_events`, `budget_holds`.
Qdrant: `kb_chunks__<model>`, `memory_facts__<model>`.
embd service: `EMDB_URL=http://embd:8002`, `POST /v1/embed`,
`GET /v1/models`, `GET /health`, `GET /ready`.
Phases: P0, P1, P2, P3, P4, P5 + deferred (GraphRAG, semantic cache, billing,
durable workers).
