> **SUPERSEDED / HISTORICAL as of 2026-12-08.**
>
> Stale: plans features that have already shipped (retrospective); the phases and labels no longer track remaining work.
>
> Current canonical docs: `docs/architecture/FINAL_CODEBASE_ARCHITECTURE_AUDIT.md`, `docs/architecture/TOLLMA_TARGET_ARCHITECTURE.md`, `docs/quality/FINAL_RELEASE_READINESS_REPORT.md`; inference: `docs/architecture/inference/`.

# ToLLma V2 Implementation Roadmap (§4.10)

> DESIGN-ONLY. No code changed. Labels: **EXISTS** = verified in tree, **PROPOSED** = to be built.
> Exact names below (tables, endpoints, phases, Valkey keys) are normative for implementers.
> Cross-doc consistency: this doc and `TOLLMA_V2_ARCHITECTURE_SUMMARY.json` use identical
> table/endpoint/phase/key names. JSON is the machine-readable mirror; on conflict the JSON wins for
> names, this doc wins for rationale.

## 0. Hard constraints (non-negotiable, all phases)

- No `workspaces` table. Owner scope is `user_id XOR org_id` (+ team targets where EXISTS).
- No premature distributed workers. Single-process-safe by default; anything needing durability
  is called out per phase (only P2 ingest progression and P4 approval resume need durable state,
  and even those run in-process with DB-backed state machines — no Celery/RQ in V2).
- Qdrant for vectors, never pgvector.
- Billing out of V2 (usage ledgers EXISTS stay as-is; no charges/invoices).
- GraphRAG, semantic cache, billing = Deferred with entry criteria (§7).
- No orchestration frameworks (no LangChain/crew-style runners). Plain executor loop, bounded.
- Agents never bypass gateway → key → budget → guardrail. No exceptions, no "system" bypass.
- No secrets in definitions/logs (Fernet at rest EXISTS, refs-only credentials, redacted excerpts).
- Bounded loops everywhere (iteration/token/cost/duration caps; queue MAXSIZE stays bounded).
- Similarity never replaces authz (retrieval filters by owner scope first, rerank after).
- Never mix embedding spaces (one model per collection; per-collection pin).
- Preserve API compat (additive only; existing routes untouched).

## 1. Verified anchors (EXISTS, grepped before citing)

| Anchor | Location |
|---|---|
| pytest isolated DB + `VALKEY_DB=15` forced in conftest | `backend/tests/conftest.py:11-12` |
| Parallel pytest needs distinct Valkey DBs (shared-15 flakes) | `docs/compliance/implementation/DECISIONS.md:14` |
| Playwright serial `workers: 1` | `frontend/playwright.config.ts:7` |
| Alembic single-head linear chain (`229b12f96076` → `38aa765cebc8` → `c41d7e2a9b03`) | `backend/alembic/versions/` |
| Promptlog queue bounded `MAXSIZE=1000`, `put_nowait` drop + `dropped_full`/`dropped_error`/`duplicates` counters, 1 retry then drop, inline sync fallback | `docs/observability/data-architecture-design.md:72`, `backend/tests/test_prompt_logging_queue.py:111-148` |
| Queue depth/last-error surfaced in `retention_info` (`GET /retention`) | `docs/observability/backend-gap-audit.md:131` |
| Single-process generation + single worker thread (`promptlog-sync` bridge, sessions never cross threads) | `services/prompt_logging/capture.py:203-229` |
| Structured error envelope: `ErrorCode` + `ApplicationException`, `status_code`, 429 + `Retry-After` | `backend/src/tollms/core/exceptions.py:22-176` |
| 404-oracle (cross-owner → 404, never 403/200) | `.opencode/rules/fastapi-backend.md:91`, `services/api_keys/keys.py:431` |
| Fernet at rest (provider creds, prompt bodies) | `backend/src/tollms/core/crypto.py`, `models/prompt_logging.py:203` |
| SHA-256 virtual-key hash (`hash_key`, indexed `key_hash` lookup) | `services/api_keys/keys.py:40-41` |
| Tombstone revoke (outlives context cache) | `services/api_keys/keys.py:28`, `:160-163` |
| Deny-wins IP rules (`deny_rules`, fail-closed) | `services/api_keys/keys.py:98,253` |
| Compaction: 80%-auto / 20%-manual, branch-aware, SUMMARY role + tail | discovery report `:39,139`; `models` SUMMARY role |
| Laya sidecar pattern: `GET /ready`, `POST /evaluate`, config thresholds, `MODEL_VERSION` | `laya/README.md:11-13,41`, `laya/config.py:48-53` |
| `persist_inline_images` layer inversion (api-owned, called from gateway + generation) | `api/attachments/service.py:121`, `api/gateway/service.py:1203`, `services/generation.py:625` |

## 2. Testing strategy (base: existing frameworks only)

- **pytest**: isolated PG DB (`TOLLMS_TEST_DB`) + private `VALKEY_DB` per run (conftest pins 15;
  parallel full-suite runs must override to distinct DBs per DECISIONS.md:14). Serial within file
  where Valkey shared; mocked provider transports only (pattern: `test_audit_ratelimit.py:3`).
- **vitest**: colocated frontend unit tests (`src/**/*.test.ts`).
- **Playwright**: serial (`workers: 1`), per-spec headed comments pattern in `frontend/e2e/*.spec.ts`.
- §4.9 test map reused in every phase: unit / integration / API / E2E / security / perf /
  failure-injection — incl. cross-tenant, perms, idempotency, duplicate-ingest, Qdrant-failure,
  embd-failure, cancel, SSRF, guardrail, reconcile, retention/deletion, multi-model embedding compat.
  Each phase lists which of these it owns; no phase invents a new harness.

---

## 3. Phases

### P0 — Foundations hardening (NO schema changes)

- **Goal:** tenant abstraction `core/tenancy.py` with owner-scope helpers + docs; fix layer
  inversions (move `persist_inline_images` + provider-credential access from `api/` into
  `services/`; routers thin-only); promptlog queue-depth metrics/alert docs + backfill-safe
  retention docs.
- **Dependencies:** none (first).
- **Exact modules:** `backend/src/tollms/core/tenancy.py` (PROPOSED: `owner_scope_filter`,
  `require_owner`, 404-oracle helper reused by all routers); `services/attachments/`
  (PROPOSED move of `persist_inline_images` from `api/attachments/service.py:121`);
  `services/providers/credentials.py` (PROPOSED move of credential decrypt/access out of `api/`);
  `api/gateway/service.py`, `services/generation.py` (call-site updates only);
  `docs/observability/*` (queue-depth alert rule doc: page on `dropped_* > 0`, never grow MAXSIZE).
- **Migrations:** NONE. Alembic head unchanged (acceptance gate).
- **APIs:** none new. `GET /retention` (EXISTS) already exposes `queue_depth/last_error` — document, don't change.
- **Frontend:** none.
- **Infrastructure:** none (no compose changes).
- **Security requirements:** credential access moves without widening scope (same Fernet/masked-read
  discipline); no secret material in new logs; 404-oracle preserved on every touched path.
- **Tests (§4.9):** unit (tenancy helpers: personal/org/team scoping, forged-owner 404s);
  integration (gateway + generation image flows byte-identical post-move); API (no route/shape change);
  failure-injection (queue-full drop counted, worker-down inline fallback — EXISTS tests stay green).
- **Acceptance criteria:** zero `services -> api` imports (`grep -r "from tollms.api" services/`
  clean); inversion grep clean (`persist_inline_images` + credential decrypt live only under
  `services/`); Alembic head unchanged; full pytest + OpenAPI dup check green.
- **Risks:** move breaks call-site (mitigate: pure move, signature-identical, integration tests first).
- **NON-goals:** any new table/endpoint; queue redesign; retention behavior change; MAXSIZE tuning.

### P1 — Routing + reliability

- **Goal:** per-key model routing with capability filtering + reliability (breaker, idempotency,
  bounded retries, reconcile) and per-key routing UI.
- **Dependencies:** P0 (tenancy helpers + thin-router discipline).
- **Exact modules:** `services/routing/selector.py` (PROPOSED: allow-list → capability filter →
  selector); `services/reliability/breaker.py`, `services/reliability/idempotency.py`,
  `services/reliability/reconcile.py` (all PROPOSED); thin additions to `api/keys/` router
  (routing config) and `api/providers/` router (reliability read) — no new top-level router.
- **Migrations:** `routing_rel13` (PROPOSED, 2nd in order): `key_routing_configs`, `routing_decisions`, `budget_holds`.
- **APIs:** `PATCH/GET /api/v1/keys/{id}/routing` (PROPOSED, key-owner scoped); `GET /api/v1/providers/{id}/reliability`
  (PROPOSED breaker + health read); `Idempotency-Key` header on `POST /v1/*` + gateway (PROPOSED, header not route);
  interrupt envelope (PROPOSED: `{"event":"interrupted","code":"STREAM_INTERRUPTED","retryable":true,"trace_id"}` on SSE drop);
  per-endpoint timeouts (config, not route).
- **Frontend:** per-key routing UI (PROPOSED: config list/edit bound to key scope, reliability panel).
- **Infrastructure:** Valkey keys (PROPOSED, implementer task): `tollma:breaker:{provider}:{model}`
  (breaker state), `tollma:idem:{key_hash}:{idem_key}` 24h TTL (idempotency). No compose additions.
- **Single-process note:** single-process-safe. Breaker + idempotency are Valkey-keyed so later
  multi-process is compatible, but V2 runs one process; retries are bounded replayable-only,
  `Retry-After`-aware; half-open probe via `validate_credentials`; reconcile is reservation-safe
  (compare reservations vs provider state, never double-spend).
- **Security requirements:** routing configs owner-scoped (404-oracle cross-owner); idempotency keys
  namespaced by `key_hash` (no cross-key replay); breaker state carries no secrets.
- **Tests (§4.9):** unit (selector ordering, breaker transitions, idem-key TTL); integration
  (retry-then-success, breaker-open fail-fast, reconcile no-double-spend); API (Idempotency-Key
  replay returns original, perms/cross-tenant 404s); E2E (routing UI flow); failure-injection
  (provider 500/429/timeout, half-open recovery); perf (breaker-open short-circuits, no retry storms).
- **Acceptance criteria:** duplicate `POST /v1/*` with same `Idempotency-Key` returns identical
  result, one ledger charge; breaker opens after threshold and half-opens via `validate_credentials`;
  reconcile run is reservation-safe (no negative/double spend); per-endpoint timeouts enforced.
- **Risks:** retry amplification (mitigate: replayable-only + `Retry-After` + caps); idem-key
  collision across keys (mitigate: `key_hash` namespace).
- **NON-goals:** durable workers; multi-model fan-out in one request; cost-based auto-routing
  (selector is rule-based: allow-list → capability → configured preference).

### P2 — Prompts + KB + embedding service

- **Goal:** prompt library (templates/versions/associations) + knowledge bases with ingest pipeline
  and hybrid retrieval, served by a dedicated embedding sidecar + Qdrant.
- **Dependencies:** P0 (tenancy), P1 (Idempotency-Key reused for ingest deduplication UX; timeouts).
- **Exact modules:** `services/prompts/` (PROPOSED: template/version/association CRUD + render);
  `services/kb/ingest.py` (PROPOSED: states + retries + `content_hash` duplicate detection),
  `services/kb/retrieval.py` (PROPOSED: hybrid retrieval + rerank + citations + retrieval perms);
  `embd/` sidecar (PROPOSED, mirrors `laya/` pattern: `app.py` with `GET /health`, `GET /ready`,
  `POST /embed`, `GET /models`; `config.py` thresholds; `MODEL_VERSION`);
  `api/prompts/`, `api/kb/` routers (PROPOSED, thin).
- **Migrations:** `prompts12` (PROPOSED, 1st in order): `prompt_templates`, `prompt_versions`,
  `prompt_associations`; `kb_embd14` (PROPOSED, 3rd): `embedding_models`, `knowledge_bases`,
  `kb_documents`, `kb_chunks`, `kb_chunk_embeddings`, `kb_embedding_migrations`, `kb_ingest_jobs`.
- **APIs:** `CRUD /api/v1/prompts[/versions]` + publish/rollback/archive + `POST /api/v1/prompts/{id}/render|test|compare`
  (PROPOSED; render-only, billed as normal generations through gateway, never bypassing key/budget/guardrail);
  `CRUD /api/v1/kb[/documents]` + reindex + embedding-migration (start/status/cutover/rollback/retire) + jobs status
  (PROPOSED); `POST /api/v1/kb/{id}/retrieve-test` (PROPOSED, perm-filtered, PG-first authz).
- **Frontend:** prompt library UI + playground/compare (PROPOSED); KB UI (PROPOSED: bases, documents,
  job status, query tester with citations).
- **Infrastructure:** `embd` sidecar + Qdrant compose additions (implementer tasks, PROPOSED).
  Qdrant collection pattern: `kb_chunks__<model>` (PROPOSED; see JSON `qdrant_collections`).
  Per-collection embedding-model pin (`embedding_models` registry; never mix spaces).
- **Single-process note:** ingest state machine is DB-backed (`kb_ingest_jobs` states) so it is
  single-process-safe; retries are bounded with backoff; duplicate detection via `content_hash`
  (same bytes → same chunk set, idempotent re-ingest).
- **Security requirements:** retrieval perm check before vector search (owner scope + KB grant;
  similarity never replaces authz); `content_hash` over ciphertext-free normalized text only;
  SSRF guard on URL-ingest sources (allowlist, same discipline as guardrail M4);
  no secrets in job rows/logs.
- **Tests (§4.9):** unit (chunking, `content_hash` stability); integration (ingest states + bounded
  retries); API (perms/cross-tenant, duplicate-ingest returns existing job, not rows);
  failure-injection (Qdrant-failure fail-closed with clear error, embd-failure surfacing);
  multi-model embedding compat (two models → two collections, cross-query refused);
  E2E (KB UI ingest → query with citations); guardrail (ingested content still passes pre-check at use).
- **Acceptance criteria:** re-ingest of identical content is a no-op (duplicate detected, zero new
  chunks); Qdrant down → query fails closed with envelope error, no partial uncited answer;
  cross-tenant KB query → 404; citations resolve to owned chunks only.
- **Risks:** embedding-model upgrade orphans collections (mitigate: per-collection pin + migration
  rule: new model → new collection + re-embed, §JSON `embedding_service.migration_rule`).
- **NON-goals:** GraphRAG (deferred); semantic cache (deferred); auto-reindex tuning UI.

### P3 — Observability spans/evals + budget pools

- **Goal:** request traces/spans, dataset-driven evals reusing `Score` (EXISTS), org budget pools
  with event ledger; queue spill-to-disk BEFORE eval scale; trace explorer + eval UI + pool bars.
- **Dependencies:** P0 (tenancy), P1 (reliability endpoint feeds trace linkage via `request_id`).
- **Exact modules:** `services/traces/` (PROPOSED: span capture, fail-open like promptlog queue);
  `services/evals/` (PROPOSED: dataset/item/run, scoring via EXISTS `Score`);
  `services/budgets/pools.py` (PROPOSED: pool debit/credit events); `api/traces/`, `api/evals/`,
  `api/budget-pools/` routers (PROPOSED, thin).
- **Migrations:** `obs_eval_budget15` (PROPOSED, 4th): `traces`, `spans`, `eval_datasets`,
  `eval_items`, `eval_runs` (reuses EXISTS `Score`), `budget_pools`, `budget_events` (holds live in P1's `routing_rel13`).
- **APIs:** `GET /api/v1/traces`, `GET /api/v1/traces/{id}` (PROPOSED); `CRUD /api/v1/evals/datasets[/items]` + `POST /api/v1/evals/datasets/{id}/runs`
  (PROPOSED); `CRUD /api/v1/budgets/pools`, `GET /api/v1/budgets/pools/{id}/events` (PROPOSED — caps + event ledger; spend moves through holds internally, no debit/credit routes).
- **Frontend:** trace explorer (PROPOSED: span waterfall by `request_id`); eval UI (PROPOSED: datasets,
  runs, score table); pool bars (PROPOSED: pool balance/limits display).
- **Infrastructure:** queue spill-to-disk (PROPOSED implementer task — MUST land before eval-scale
  traffic: bounded in-memory queue + disk overflow so eval bursts never OOM the process).
- **Single-process note:** single-process-safe; eval runs execute in-process with caps (max items/run,
  per-item timeout); spill-to-disk is a local overflow file, not a distributed queue.
- **Security requirements:** traces carry redacted excerpts only (same backstop list as
  `services/observability/events.py`); eval datasets owner-scoped; pool events immutable ledger
  (no update/delete API).
- **Tests (§4.9):** unit (pool event math, span parenting); integration (eval run → scores);
  API (cross-tenant 404s, pool over-debit refused); perf (eval burst with spill, zero drops uncounted);
  retention/deletion (pool ledger survives purge per policy, spans expire per retention);
  E2E (trace explorer + pool bars).
- **Acceptance criteria:** spill-to-disk verified under burst (no OOM, counters reconcile);
  pool balance == sum(events) invariant holds; eval run reproduces scores via `Score`.
- **Risks:** eval bursts OOM (mitigate: spill-to-disk gate — P3 does not start eval-scale until
  spill lands); trace volume (mitigate: sampling config + retention expiry).
- **NON-goals:** billing/charges; alerting infra (docs-only, as P0); log-based analytics.

### P4 — Agents + tools/MCP

- **Goal:** versioned agents with tool/MCP bindings, pausable approval-gated runs, SSE inspector,
  studio UI, and a public invoke route — all through gateway/key/budget/guardrail.
- **Dependencies:** P0–P3 (tenancy; timeouts/idempotency; prompts render for agent instructions;
  traces for run steps).
- **Exact modules:** `services/tools/` (PROPOSED common abstraction: HTTP + MCP backends);
  `services/agents/executor.py` (PROPOSED: sits between `tool_calls` and next model call;
  iteration/token/cost/duration caps); `services/agents/approvals.py` (PROPOSED: pause/resume);
  `services/secrets/` (PROPOSED vault: issue/rotate/resolve-audit); `api/agents/`,
  `api/tools/`, `api/secrets/` routers (PROPOSED, thin).
- **Migrations:** `agents_tools16` (PROPOSED, 5th): `agents`, `agent_versions` (immutable,
  `agents.active_version_id` pointer), the 3 bindings (`agent_tool_bindings`,
  `agent_kb_bindings`, `agent_guardrail_bindings`), `agent_runs` (explicit attribution),
  `agent_steps`, `agent_approvals`, `agent_grants`, `tools` (+`mcp_server_id`), `mcp_servers`
  (+`secret_id`), `tool_credentials` (→ `secret_id`), `secrets`, `secret_versions`,
  `secret_access_events`, `tool_invocations`.
- **APIs:** `CRUD /api/v1/agents[/versions]` + publish/rollback/archive (pointer moves on `active_version_id`) (PROPOSED);
  `POST /api/v1/agents/{id}/test`, `GET /api/v1/agents/runs/{runId}`, `GET /api/v1/agents/runs/{runId}/steps|events` SSE
  (PROPOSED inspector stream); approvals `GET /api/v1/agents/approvals` + `POST /api/v1/agents/approvals/{id}/approve|reject` (PROPOSED);
  `CRUD /api/v1/tools` + discover + test-invoke, `CRUD /api/v1/mcp-servers`, `CRUD /api/v1/secrets` + rotate + access-events (PROPOSED);
  `POST /v1/agents/{id}/invoke` (PROPOSED public route — key-authed, budgeted, guardrailed like any gateway call).
- **Frontend:** studio UI (PROPOSED: agent editor, version pin, bindings, run inspector over SSE).
- **Infrastructure:** none new (MCP servers are remote URLs, not composed; secrets in PROPOSED vault, pointers only).
- **Single-process note:** single-process-safe. Runs are DB-state-machine + in-process executor;
  approvals pause by persisting state (resume continues in-process). Cancel is cooperative with
  interrupt envelope. No worker fleet in V2.
- **Security requirements:** agents never bypass gateway/key/budget/guardrail (executor calls the
  same gated path per step); `tool_credentials` stores a `secret_id` pointer into the PROPOSED vault (resolved
  at call time, never in definitions/logs); SSRF allowlist on HTTP tools + MCP URLs; tool grants
  per-run scoped (least privilege); approvals required for flagged tools (deny-by-default list).
- **Tests (§4.9):** unit (cap enforcement, binding resolution); integration (run → tool → model loop);
  API (perms/cross-tenant, approval pause/resume, cancel → interrupt envelope); security (SSRF
  blocked, credential-ref never leaks plaintext, guardrail blocks tool result injection);
  failure-injection (tool timeout, MCP down → bounded error, run marked failed, no hang).
- **Acceptance criteria:** run with capped loop terminates (caps hit → clean stop + envelope);
  approval-gated tool pauses and resumes with identical state; every model call in a run passes
  key/budget/guardrail (audit test: revoke key mid-run → run stops); SSE stream replays run history.
- **Risks:** runaway loops/cost (mitigate: four caps, default-low); prompt-injection via tool output
  (mitigate: tool results pass guardrail post-check, untrusted-marked).
- **NON-goals:** orchestration frameworks; autonomous multi-agent swarms; cron/scheduled runs.

### P5 — Memory + multimodal render

- **Goal:** long-term memory facts (relational + vector) with correction-aware compaction (L1) and
  provenance-tagged retrieval (L2); frontend render of image/audio/video generations.
- **Dependencies:** P0 (tenancy), P2 (Qdrant + `embd` sidecar patterns), P3 (retention mechanics).
- **Exact modules:** `services/memory/facts.py` (PROPOSED: fact CRUD + correction supersede);
  `services/memory/compaction.py` (PROPOSED L1: correction-aware, extends EXISTS compaction);
  `services/memory/retrieval.py` (PROPOSED L2: `_history_blocks` injection with provenance tags);
  frontend media render (PROPOSED).
- **Migrations:** `memory17` (PROPOSED, 6th/last): `memory_facts`, `memory_fact_embeddings`.
- **APIs:** `CRUD /api/v1/memory` (PROPOSED, owner-scoped; correction = new row superseding, never silent edit; recall via `POST /api/v1/memory/recall-preview` tester);
  retrieval is not a new route (facts flow through existing chat paths via `_history_blocks`).
- **Frontend:** image/audio/video render (PROPOSED) + `dims`/`duration` columns display (metadata
  columns on generation/attachment reads; exact column names fixed at implementation, additive-only).
- **Infrastructure:** Qdrant collection `memory_facts__<model>` (PROPOSED pattern with model pin,
  same embedding-service rules as P2).
- **Single-process note:** single-process-safe (compaction already in-process; L1/L2 reuse it).
- **Security requirements:** facts owner-scoped (retrieval filters scope first); corrections preserve
  history (supersede chain, no silent rewrite — auditability); provenance tags on injected blocks
  (`memory:fact:<id>`) so guardrail/audit can distinguish; retention/deletion cascades to Qdrant
  points (purge removes vectors, verified by test).
- **Tests (§4.9):** unit (supersede chain, provenance tagging); integration (L1 compaction keeps
  corrections, L2 retrieval injects tagged blocks); retention/deletion (fact delete → Qdrant point
  gone); multi-model compat (facts embedded under model A never queried with model B);
  E2E (media render incl. dims/duration).
- **Acceptance criteria:** corrected fact supersedes (old version marked, never served);
  chat context includes provenance-tagged fact blocks; fact purge deletes PG row + Qdrant point;
  media renders with dims/duration metadata.
- **Risks:** stale facts contradict (mitigate: correction-aware L1 + recency/correction ranking);
  embedding-model drift (mitigate: same per-collection pin + migration rule as P2).
- **NON-goals:** GraphRAG (deferred); automatic fact extraction tuning UI; cross-owner shared memory.

## 4. Deferred (with entry criteria)

| Item | Why deferred | Entry criteria (ALL required to promote) |
|---|---|---|
| GraphRAG | Needs measured retrieval quality baseline + entity pipeline nobody has built | KB precision/recall measured on an eval dataset (P3 harness) AND entity/relation extraction design approved AND product decision |
| Semantic cache | Needs query-clustering data to prove hit rate justifies invalidation complexity | Production query logs clustered showing ≥ threshold duplicate-near-duplicate rate AND invalidation policy (per-KB version pins) designed AND product decision |
| Billing | Product/pricing decision, not engineering readiness | Product decision on pricing model AND legal/tax review AND explicit scope (charges, invoices, disputes) — engineering blocked until then |

## 5. Parallelizable vs sequential task graph (ASCII)

```
P0 ──┬── P1 ──┬── P2 ──┬── P3 ──┬── P4 ── P5
     │        │        │        │        (P5 needs P2 vectors + P3 retention)
     │        │        │        └── P4 needs P3 traces (run steps link spans)
     │        │        └── P3 needs P1 request_id linkage (spill-to-disk FIRST inside P3)
     │        └── P2 needs P1 idem/timeouts (ingest dedup UX)
     └── P1 needs P0 tenancy + thin routers

Parallelizable (same owner, no dependency):
  [P1 selector] ∥ [P1 breaker/idem] ∥ [P1 reliability endpoint]   (after P0)
  [P2 prompts lib] ∥ [P2 embd sidecar] ∥ [P2 ingest]               (after P1)
  [P3 traces] ∥ [P3 evals] ∥ [P3 pools] ∥ [P3 spill-to-disk*]      (*spill FIRST)
  [P4 tools-abstraction] ∥ [P4 executor] ∥ [P4 approvals] ∥ [P4 studio]

Sequential gates (Alembic single head — one revision at a time):
  prompts12 → routing_rel13 → kb_embd14 → obs_eval_budget15 → agents_tools16 → memory17
  (P0 ships with NO migration; P1 needs routing_rel13 incl. budget_holds; P2 needs prompts12 + kb_embd14 incl. mapping tables)
```

## 6. Cross-doc consistency note

Table names, endpoint paths, Valkey key patterns, Qdrant collection patterns, phase IDs, and the
Alembic order above are identical in `TOLLMA_V2_ARCHITECTURE_SUMMARY.json`. Any rename must touch
both files in the same change.
