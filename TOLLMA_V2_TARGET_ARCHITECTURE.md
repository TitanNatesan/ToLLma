> **SUPERSEDED / HISTORICAL as of 2026-12-08.**
>
> Stale: states "Nothing here is implemented" and treats vector storage and embeddings as design-only, but Qdrant, `embd/`, `ocr/`, agents and knowledge bases have since shipped.
>
> Current canonical docs: `docs/architecture/FINAL_CODEBASE_ARCHITECTURE_AUDIT.md`, `docs/architecture/TOLLMA_TARGET_ARCHITECTURE.md`, `docs/quality/FINAL_RELEASE_READINESS_REPORT.md`; inference: `docs/architecture/inference/`.

# ToLLma V2 Target Architecture

> Status: DESIGN-ONLY (PROPOSED). Nothing here is implemented.
> Convention: **EXISTS** = current behavior with a `path:line` anchor (spot-checked
> Nov 2026). **PROPOSED** = new design. No code, no migrations, no endpoint changes
> follow from this document alone.

---

## 4.1 Executive Architecture

### Current state (EXISTS)

- Single FastAPI app factory — EXISTS `backend/src/tollms/main.py:118` (`create_app`),
  routers composed in EXISTS `backend/src/tollms/main.py:192-210` (one
  `include_router` per package; brief cited 192-223, actual file ends the block at 210).
- Thin-router convention is documented in `.opencode/rules/fastapi-backend.md` but has known
  violations: `services/generation.py` lazily imports `tollms.api.attachments`
  (EXISTS `backend/src/tollms/services/generation.py:617-618`) and
  `services/guardrails/llm.py` lazily imports `tollms.api.models/pro superiors`
  (EXISTS `backend/src/tollms/services/guardrails/llm.py:36-37`). Both are
  services→api layer inversions (must-fix, see §4.5).
- Single-process in-memory execution state: generation registry
  (EXISTS `backend/src/tollms/services/generation.py:184` `self._active` dict,
  read at `:194`, written at `:303`, cleared at `:386`) and prompt-log queue
  (EXISTS `backend/src/tollms/services/prompt_logging/queue.py:30` `MAXSIZE = 1000`,
  drop-on-full via EXISTS `:236` `put_nowait`). In-memory tasks are not durable —
  a restart loses them (constraint carried into target).
- API keys: hash column EXISTS `backend/src/tollms/models/api_key.py:107`
  (`key_hash`), reserved-but-unwired routing fields EXISTS
  `backend/src/tollms/models/api_key.py:124-128` (`parent_key_id`,
  `routing_strategy`). Credentials encrypted with Fernet —
  EXISTS `backend/src/tollms/core/crypto.py:12-14`.
- What does NOT exist (verified zero hits for `qdrant|pgvector|EMDB_URL|/v1/embed`,
  `embedding_models|agent_runs|memory_facts` as tables, and no `workspaces` table):
  no vector store, no embedding service, no Agent/Tool/Memory/PromptTemplate tables,
  no workspaces table. Only "workspace" hits are docstring metaphors
  (`services/prompt_logging/retention.py:7`, `api/prompt_logging/records.py:44-45`).

### Target state (PROPOSED)

```
Clients (web UI, API keys, MCP)
  |
  v
FastAPI gateway (authN -> allow-list -> routing -> budgets -> guardrails -> provider)
  |                    |                |           |           |
  v                    v                v           v           v
Postgres (system of     Qdrant           embd        Valkey      Object storage
record: keys, prompts,  (vectors only:   service     (breakers,  (KB originals,
agents, tools, memory   kb_chunks,       :8002       idempotency, exports)
metadata, runs, traces, memory_facts)    internal)   ephemeral)
budgets, evals)
```

- Gateway stays the single policy enforcement point. Agents, tools, retrieval,
  and embeddings never bypass gateway restrictions / allow-lists / budgets /
  guardrails (product-owner hard constraint).
- Postgres remains the system of record (metadata, state machines, ledger).
  Qdrant holds vectors only, always behind an authz filter resolved from Postgres.
  embd is a separate internal embedding service (`EMDB_URL=http://embd:8002`).
- Single-process-first execution is kept; every new stateful flow gets a
  persist-state interface (DB-backed state + idempotent restart-aware job rows)
  so a durable worker can be added later without redesign.
- API compatibility is preserved: existing routes, status codes, error bodies
  (404-oracle), and per-endpoint auth stay byte-identical unless a phased
  migration note says otherwise.

### Unchanged / Introduced / Refactored

| Area | Verdict |
|---|---|
| App factory + thin routers, 404-oracle, Fernet crypto, user/org scoping | UNCHANGED (keep, extend) |
| Layer inversions (`services/generation.py:617-618`, `services/guardrails/llm.py:36-37`) | REFACTORED (P0: move attachment/model lookups behind `api/*/service.py` feature services or a `services/` engine; direction routers→services→engines only) |
| Prompt-log queue drop-on-full (`prompt_logging/queue.py:236`) | REFACTORED (P0/P1: fix first — overflow counter + span, then durable outbox; see module I) |
| In-memory generation registry (`services/generation.py:184`) | REFACTORED into persist-state run/step tables for agents; chat keeps in-memory fast path behind the same interface |
| Routing fields (`models/api_key.py:124-128`), key/tool/agent/run/budget model | INTRODUCED: `key_routing_configs`, `routing_decisions`, `agents`, `agent_versions`, bindings, `agent_runs`, `agent_steps`, `agent_approvals`, `agent_grants`, `tools`, `mcp_servers`, `tool_credentials`, `tool_invocations`, `budget_pools`, `budget_events` |
| Prompts | INTRODUCED: `prompt_templates`, `prompt_versions` (immutable), `prompt_associations`, playground/compare flows |
| KB + RAG | INTRODUCED: `knowledge_bases`, `kb_documents`, `kb_chunks`, `kb_ingest_jobs`; Qdrant collections `kb_chunks__<model>`; extraction reuses attachment pipeline decoupled from chat lifecycle |
| Embeddings | INTRODUCED: standalone embd service + `embedding_models` registry table |
| Memory | INTRODUCED: `memory_facts` (+ Qdrant `memory_facts__<model>`); 5 tiers; extraction/validation/dedup/expiry/corrections/provenance/deletion |
| Observability/eval | INTRODUCED: `traces`, `spans`, `eval_datasets`, `eval_items`, `eval_runs`; trace explorer; PromptLog/Score/ledger integration |
| Multimodal | VERIFY-THEN-EXTEND (K): audit current image/audio/video + structured-output support first, then extend |

### Trade-offs (PROPOSED)

1. **Single-process-first vs durable workers.** Keeps ops cost near zero and
   matches current deployment; costs durability. Mitigation: every job row is
   restart-aware/idempotent, so adding a worker later is additive.
2. **Qdrant (external) vs pgvector (in-DB).** Qdrant is the product-owner
   decision: better ANN ops at scale and clean per-model collections
   (`kb_chunks__<model>`), at the cost of a second store to operate and
   keep consistent with Postgres (outbox + reconciler).
3. **Independent embd service vs in-process embeddings.** Independent scaling,
   multi-model registry, and self-hosted+external coexistence; costs a network
   hop and version/space discipline (never mix embedding spaces — model id +
   dims + metric verified on every read/write).
4. **Deterministic-first guardrails + streaming audit-only.** Deterministic
   checks stay blocking; LLM judges stay advisory/audit during streaming
   (no stream blocking on non-deterministic verdicts). Costs recall on novel
   attacks; buys latency and no mid-stream retro-cancellations.
5. **Defer GraphRAG + semantic cache.** Ship lexical/vector hybrid first; graph
   and cache layers are designed-for (schema carries provenance/edge slots)
   but not built. Costs some answer quality on multi-hop queries; buys focus.

---

## 4.2 Diagrams

> All diagrams PROPOSED except where they depict EXISTS paths.

### Overall system

```mermaid
flowchart LR
    client[Clients] --> api[FastAPI gateway]
    api --> pg[(Postgres)]
    api --> qdrant[(Qdrant)]
    api --> embd[embd service :8002]
    api --> valkey[(Valkey)]
    api --> obj[(Object storage)]
    api --> providers[LLM providers]
```

### Gateway lifecycle

```mermaid
sequenceDiagram
    participant C as Client
    participant G as Gateway
    participant P as Provider
    C->>G: Request + key
    G->>G: Auth + allow-list
    G->>G: Route + budget reserve
    G->>G: Guardrails in
    G->>P: Provider call
    G->>G: Guardrails out + settle
    G->>C: Response or SSE stream
```

### Agent lifecycle

```mermaid
flowchart TD
    draft[Draft version] --> publish[Publish immutable version]
    publish --> run[Create run]
    run --> step[Steps: think act observe]
    step --> approval[Approval if needed]
    approval --> step
    step --> done[Done cancelled or failed]
```

### Tool lifecycle

```mermaid
flowchart LR
    reg[Registry entry] --> bind[Agent binding]
    bind --> authz[Per-tool authz]
    authz --> exec[Execute with caps]
    exec --> audit[Audit invocation]
```

### Ingestion (KB documents)

```mermaid
flowchart LR
    up[Upload] --> job[Ingest job row]
    job --> extract[Extract text]
    extract --> chunk[Chunk]
    chunk --> embed[embd batch]
    embed --> store[PG chunks + Qdrant]
```

### Retrieval (chat / agent step)

```mermaid
sequenceDiagram
    participant U as Caller
    participant R as Retrieval
    participant E as embd
    participant Q as Qdrant
    U->>R: Query + KB scope
    R->>E: POST /v1/embed query
    E-->>R: Query vector
    R->>Q: ANN + PG authz filter
    Q-->>R: Ranked chunks
    R-->>U: Context with provenance
```

### Embedding interaction

```mermaid
sequenceDiagram
    participant S as Backend
    participant M as embd /v1/embed
    participant G as Registry embedding_models
    S->>G: Resolve model + dims + metric
    S->>M: Batch texts + model id
    M-->>S: Vectors + model version
    S->>S: Verify space matches collection
```

### Memory lifecycle

```mermaid
flowchart LR
    cap[Capture candidate] --> val[Validate]
    val --> dedup[Dedup]
    dedup --> store[PG + Qdrant]
    store --> exp[Expiry or correction]
    exp --> del[Scoped deletion]
```

### Observability / eval

```mermaid
flowchart LR
    req[Request] --> spans[Spans: gateway agent model tool retrieval embedding]
    spans --> logs[PromptLog + Score + ledger]
    logs --> eval[Eval datasets and runs]
    eval --> explorer[Trace explorer]
```

### Deployment topology

```mermaid
flowchart TD
    lb[Ingress] --> be[backend single process]
    be --> pg[(Postgres)]
    be --> qd[(Qdrant)]
    be --> em[embd :8002]
    be --> va[(Valkey)]
    be --> ob[(Object storage)]
    fe[frontend] --> be
```

---

## 4.5 Backend Module / File Structure (PROPOSED)

Dependency direction (EXISTS rule, kept): `api/*/router.py` → `api/*/service.py`
→ `services/*` engines → `models/*` + `db/*`; `core/*` importable anywhere.
No cycles. P0 fix: remove the two services→api inversions
(EXISTS `services/generation.py:617-618`, `services/guardrails/llm.py:36-37`)
by moving the needed lookups into the owning `api/attachments`,
`api/models`, `api/providers` feature services (or a neutral
`services/attachments_extract` engine) and injecting results as arguments.

PROPOSED new feature packages (each: `router.py` + `service.py` + `schemas.py`;
`health`-style router-only where noted; no placeholder `utils.py`):

```text
backend/src/tollms/
  api/
    routing/        key_routing_configs + routing_decisions (module A)
    prompts/        prompt_templates, prompt_versions, prompt_associations (C)
    kb/             knowledge_bases, kb_documents, kb_chunks, kb_chunk_embeddings,
                    kb_embedding_migrations, kb_ingest_jobs (D)
    agents/         agents, agent_versions, bindings, runs, steps, approvals, grants (F)
    tools/          tools, mcp_servers, tool_credentials, secrets, secret_versions,
                    secret_access_events, tool_invocations (G)
    memory/         memory_facts, memory_fact_embeddings (H)
    observe/        traces, spans, eval_datasets, eval_items, eval_runs (I)
    budgets/        budget_pools, budget_events, budget_holds (J; extends existing org budgets, no rebuild)
    multimodal/     extends attachments + gateway (K; verify-then-extend)
  services/
    routing/        strategy engine (seeded-random, fallback chains, weights)
    reliability/    timeouts, retry budget, breaker client, idempotency (B)
    prompts/        render + typed-var validation engine (C)
    kb/             chunk + ingest engine; extraction decoupled from chat (D)
    embeddings/     embd HTTP client, space verification, health/ready (E)
    agents/         bounded-loop runner behind persist-state interface (F)
    tools/          HTTP+MCP executors behind common Tool abstraction (G)
    memory/         extract/validate/dedup/score/expire engine (H)
    observe/        span writer (additive), taxonomy, retention (I)
    budgets/        reservation + reconcile engine (J; wraps existing enforcement)
  models/           one module per table group; aggregate import in models/__init__.py (EXISTS rule)
```

Rules carried over (EXISTS, from `.opencode/rules/fastapi-backend.md` + `database.md`):
UUID PKs; `created_at/updated_at` on all tables; business tables get
`is_deleted/deleted_at/deleted_by`; explicit FK + `relationship` +
`back_populates`; indexes on `organization_id`, `created_at`, `status`, FKs;
Fernet for secrets, SHA-256 hashes for lookups; Alembic migrations keep
`alembic check` green.

Module responsibilities (A–K, PROPOSED):

- **A routing:** per-key strategy config (`key_routing_configs`), per-request
  decision log (`routing_decisions`). Ordering: allow-list → routing → budget
  → guardrails. Strategies: pinned, fallback-chain, weighted (seeded).
- **B reliability:** timeouts per hop; retries replayable-only with bounded
  budget; `Retry-After` passthrough; Valkey breakers + half-open probes;
  reservation-safe reconcile (reserve → settle/refund, never double-spend);
  interrupt envelope for cancel; request IDs + `Idempotency-Key` on mutations.
- **C prompts:** libraries (org + personal), immutable versions, draft →
  publish → rollback/archive, typed variables, safe render (no code exec),
  playground + side-by-side compare, agent refs by (template, version),
  traceability (every render logs template+version).
- **D KB+RAG:** PG metadata + Qdrant vectors + embd + object storage.
  Ingest jobs persist-state (upload → extract → chunk → embed → index).
  Per-model points in `kb_chunk_embeddings` (+ `kb_embedding_migrations` protocol:
  dual-write → validate → cutover → rollback → retire). Attachment extraction
  reused but decoupled from the chat lifecycle.
- **E embd:** internal API only (`POST /v1/embed`, `GET /v1/models|/health|/ready`);
  multi-model registry (`embedding_models`); text-first, modality-aware later;
  batch; dims/metric metadata on every vector; query vs doc encoding flags;
  timeouts; versioning/migration plan; self-hosted + external coexistence.
- **F agents:** owned agents are NOT conversations. Immutable `agent_versions`
  (`published_at` anchor, `agents.active_version_id` pointer); tool/KB/guardrail bindings
  (same-scope rule); limits; perms; `agent_runs` with explicit attribution
  (`initiated_by`, owner scope, `agent_id`, `api_key_id`, `trace_id`, lifecycle timestamps)
  + `agent_steps` state; cancel; approvals (`agent_approvals`); inspector reads runs+steps+spans;
  `agent_grants` for scoped invocation rights.
- **G tools+MCP:** registry (`tools`, `mcp_servers` with `secret_id`), `HTTP` + `MCP` behind one
  `Tool` abstraction (never raw MCP in agents); `tools.mcp_server_id` required iff `kind='mcp'`
  (same owner scope, service CHECK); JSON-schema arg validation;
  generic secrets vault (`secrets` + immutable `secret_versions`, write-only material, `secret_access_events`
  audit; resolution is executor-only, in-memory, never logged); SSRF/egress allow-list;
  per-tool authz; timeouts; arg/output guardrails; approvals; full audit
  (`tool_invocations` with `args_hash` only); iteration/token/cost/duration caps; cancel; partial-failure
  semantics.
- **H memory:** 5 tiers (working, short-term, long-term facts, semantic,
  ephemeral) — history/compaction NOT rebuilt. Pipeline:
  extract → validate → dedup → retrieve → importance → expiry; corrections and
  provenance; user/org/agent scopes; PG metadata + Qdrant vectors + Valkey
  ephemeral tier.
- **I observability/eval:** spans for gateway/agent/model/tool/retrieval/
  embedding; attribution (user/org/key/agent/run/tool); error taxonomy;
  datasets/runs/results for prompt, retrieval, and agent eval;
  PromptLog/Score/ledger integration; retention incl. zero-retention orgs;
  no bodies when capture off; trace explorer. FIX queue drop-on-full first
  (EXISTS `prompt_logging/queue.py:236`): overflow counter + span + durable outbox.
- **J budgets:** pools (`budget_pools`) + events (`budget_events`) + durable holds
  (`budget_holds`: restart-aware mirror of outstanding Valkey reservations; hold → settle/refund/expire
  via reconciler); limits at user/org/key/agent grain; attribution via ledgers + run rollups;
  reservation integration (agent/tool steps reuse the existing gated path, never a parallel limiter);
  threshold notifications later. Extends existing org-budget enforcement — no rebuild.
- **K multimodal:** verify current image/audio/video in+out, docs, structured
  outputs, and multimodal retrieval support first; then extend providers,
  gateway, attachments, and eval coverage.

Phasing (PROPOSED — authoritative order in `TOLLMA_V2_IMPLEMENTATION_ROADMAP.md` §3/§5):
P0 foundations (no schema); P1 routing + reliability (`budget_holds` included);
P2 prompts + KB + embedding service (`kb_chunk_embeddings`, `kb_embedding_migrations` included);
P3 observability spans/evals + budget pools; P4 agents + tools/MCP (+ `secrets` vault);
P5 memory (`memory_fact_embeddings` included) + multimodal render.
Deferred: GraphRAG, semantic cache, billing, durable workers, LangGraph/CrewAI (needs justification).

---

## 4.6 Frontend (PROPOSED)

### Navigation (extends existing shell)

Sidebar sections: Chat (keep), Agents (new), Knowledge (new), Prompts (new),
Tools (new), Memory (new), Evaluations (new), Observability/Traces (new),
Budgets (extend org budgets), API Keys → add Routing tab (extend), Settings (keep).

### Pages

- New: `/agents`, `/agents/[id]` (versions, bindings, inspector: runs/steps/
  approvals), `/knowledge`, `/knowledge/[id]` (documents, ingest jobs, embedding migrations),
  `/prompts`, `/prompts/[id]` (versions, playground, compare),
  `/tools` (registry + MCP servers + secrets), `/memory` (facts, scopes, corrections),
  `/evals` (datasets, runs, results), `/traces` (explorer), `/budgets` (pools, events).
- Extended: API key detail (+ routing strategy UI backed by
  `key_routing_configs`), org budgets (+ pools), chat (retrieval provenance,
  agent-run affordances, approval prompts), attachments (KB-ingest entry point).

### Components (PROPOSED, shadcn/ui)

`AgentCard`, `AgentVersionTimeline`, `RunInspector` (steps + spans +
approvals), `ApprovalDialog`, `PromptEditor` (typed-var form + safe preview),
`VersionCompare` (diff view), `KbUploader` (job progress), `ChunkViewer`
(provenance highlight), `ToolRegistryTable`, `McpServerForm` (no secret echo),
`MemoryFactList` (scope badges, correction flow), `EvalRunTable`,
`TraceExplorer` (span waterfall), `BudgetPoolBar`, `RoutingStrategyPicker`,
`EmptyState`, `ErrorState` (with retry), `ProvenanceChip`.

### State: zustand + React Query

- zustand (client/ui state only): `useAgentInspectorStore` (selected run/step),
  `usePromptPlaygroundStore` (draft vars, compare selection), `useTraceStore`
  (selected trace/span), `useApprovalStore` (pending approvals). No server data
  in zustand.
- React Query (all server state): `useQuery` per resource, `useMutation` +
  `queryClient.invalidateQueries` on write; optimistic updates only for
  memory corrections and prompt drafts.
- Query keys (exact): `['agents']`, `['agents', id]`, `['agents', 'runs', agentId]`,
  `['agent-steps', runId]`, `['prompts']`, `['prompts', id]`,
  `['kb']`, `['kb', id]`, `['kb-jobs', kbId]`, `['tools']`, `['mcp-servers']`,
  `['memory-facts', scope]`, `['eval-datasets']`, `['eval-runs', datasetId]`,
  `['traces']`, `['traces', id]`, `['budget-pools']`, `['routing-configs', keyId]`.

### Cross-cutting UI rules

- Permissions: org-role + per-agent grant checks gate every action; denied →
  same 404-oracle copy as backend (no existence leak).
- Empty states: every new list page ships an `EmptyState` with a create CTA.
- Error states: `ErrorState` with request ID + retry; mutation errors surfaced
  via toast with request ID.
- Loading: skeleton per list/detail; streaming chat/agent output renders
  incrementally; approval dialogs block the run, not the page.
- Secrets: credential fields write-only (never echoed); definitions/logs views
  redact.

---

## 4.7 Security Architecture (PROPOSED)

Threat model: multi-tenant SaaS, untrusted user content, third-party MCP/tool
servers. Attacker goals — cross-tenant read/write, credential theft,
SSRF/egress abuse, prompt/tool injection causing unauthorized actions,
budget bypass, log/secret leakage, trace/body retention violations.

| # | Area | Threats | Mitigations | Acceptance criteria |
|---|---|---|---|---|
| 1 | Tenant isolation | Cross-org read/write; 404-oracle leaks | user_id XOR org_id scoping on every query (EXISTS pattern `orgs/common/guards.py`); deny-by-default; 404 never 403 | Automated tests: cross-org access returns 404 for every new resource; no `org_id` accepted from client without membership check |
| 2 | AuthN/Z + API keys | Key theft, replay, privilege escalation | SHA-256 hash lookup (EXISTS `models/api_key.py:107`), Fernet secrets (EXISTS `core/crypto.py:12-14`); short-lived JWTs; per-tool authz; `agent_grants` for invocation | Stolen-DB dump yields no usable keys/credentials; unauthorized tool/agent calls denied and audited |
| 3 | Routing-after-allowlist | Premium-model theft via routing override | Ordering fixed: allow-list → routing → budget → guardrails; routing can only narrow, never widen | Test: routing config requesting a disallowed model is rejected before any provider call |
| 4 | Budgets / spend safety | Double-spend on retry; breaker hides spend; restart orphans holds | Reserve → settle/refund with durable `budget_holds` mirror; retry/breaker paths go through the same reservation; reconciler closes orphans | Chaos test: kill mid-request; ledger balances; no negative pools; `budget_events` complete; `held` rows expire to `refunded` |
| 5 | Guardrails | Injection, PII/secret egress, unsafe tool args | Deterministic-first blocking checks; arg/output schema validation; streaming LLM judges audit-only | Injection suites blocked pre-tool-call; streaming never blocked on advisory verdicts; all verdicts logged |
| 6 | Tools + MCP + SSRF | SSRF, egress exfil, malicious schema | Common Tool abstraction; egress allow-list; per-tool authz; schema validation; timeouts; credential refs only | SSRF probe suite (169.254, metadata endpoints, private nets) all denied; no secret material in `tools`/`mcp_servers` rows or logs |
| 7 | Prompts | Prompt injection via variables; version confusion | Typed vars + safe render (no exec); immutable versions; agent refs pin (template, version) | Render fuzz: no code execution; published versions byte-immutable; audit shows template+version per render |
| 8 | KB + retrieval | Poisoned docs; similarity leaks across tenants; client-filter forgery; orphan points | Ingest provenance per chunk; authz resolved in PG FIRST (authorized ID set → server-built Qdrant filter → result validation); client filters narrow-only; orphan points fail-closed at read time; purge sweeper with read-back | Cross-tenant chunk query returns zero rows AND zero text even with identical vectors; filter-injection ignored/422; drift dropped + counted; purge verified by read-back |
| 9 | Embeddings | Space mixup (wrong model dims) corrupts retrieval | Registry pins (model, dims, metric); per-collection `__<model>` suffix; verify-on-read/write | Mixed-space write rejected; readiness gates block unmigrated collections |
| 10 | Memory | Cross-scope recall; undeletable facts | user/org/agent scope tiers; scoped deletion cascades PG+Qdrant; corrections keep provenance | Delete scope X removes X facts from PG and Qdrant; recall tests never cross scopes |
| 11 | Agents | Runaway loops; unauthorized tool use; approval bypass | Bounded loops (iteration/token/cost/duration caps); approvals block side-effecting steps; cancel + partial-failure; agents never bypass gateway policy | Loop-cap tests terminate; approval-gated tool never executes without approval id; cancel stops spend |
| 12 | Observability data | Bodies/secrets in traces; retention violation | Capture flags; zero-retention honored; no bodies when capture off; redaction before write | With capture off, `spans` rows contain no bodies; zero-retention orgs leave no trace/log bodies |
| 13 | Secrets handling | Secrets in definitions/logs/URLs; stale creds; silent resolution | Generic `secrets` vault: write-only material, immutable versions, rotation, executor-only in-memory resolution, `secret_access_events` audit; refs only in `tools`/`mcp_servers`/`tool_credentials`; no secrets in URLs, logs, spans, eval items | Secret-scan CI passes on new tables/endpoints; log sample contains zero secrets; unbound resolution attempt denied + audited |
| 14 | Multimodal | Malformed media DoS; exfil via media; unsafe structured output | Size/type validation; decoupled async processing; schema-validated structured outputs | Oversize/corrupt media rejected pre-inference; outputs validate against schema |

---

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
