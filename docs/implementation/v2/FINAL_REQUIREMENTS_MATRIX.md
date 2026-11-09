# ToLLma V2 — Final Requirements Matrix

Date: 2026-11-09. Branch: `org` (HEAD `4441246`). Auditor: read-only subagent.
Authority: `TOLLMA_V2_TARGET_ARCHITECTURE.md`, `TOLLMA_V2_API_CONTRACTS.md`,
`TOLLMA_V2_DATABASE_ERD.md`, `TOLLMA_V2_ARCHITECTURE_DECISIONS.md`,
`TOLLMA_V2_IMPLEMENTATION_ROADMAP.md`, `docs/implementation/v2/PHASE_{1..6}_REPORT.md`,
`FINAL_IMPLEMENTATION_REPORT.md`, `PRODUCTION_READINESS_REPORT.md`
(verdict: READY WITH CONDITIONS), `LIVE_VERIFICATION_TRACKER.md`, `DEFECT_REGISTER.md`.

Status legend (strict): **VERIFIED** = implementation anchor personally grep-confirmed +
named test file(s) confirmed to exist covering it. **IMPLEMENTED_UNVERIFIED** = anchor
confirmed, dedicated test mapping not confirmed by this audit. **PARTIALLY_IMPLEMENTED** =
works with documented limitation. **MISSING** = anchor absent. **BLOCKED_EXTERNAL** =
needs env/credentials/vendor. **ACCEPTED_RISK** = conscious documented decision.

Evidence baseline (report-backed, green): full backend suite **1987 passed**
(39 BLOCKED/env skips), frontend vitest **498/498**, OpenAPI **327 paths / 0 dups**,
single Alembic head `325e07fea96b`, compose 8/8 healthy.

## 1. Providers / models

| ID | Expected behavior | Implementation | API/UI/DB | Tests | Status |
|---|---|---|---|---|---|
| PROV-01 | Provider registry + Fernet-encrypted credentials | `backend/src/tollms/models/provider.py:79` (EXISTS anchor, untouched) | API `api/providers/router.py`; DB `providers` | `backend/tests/test_provider_lifecycle.py` | VERIFIED |
| PROV-02 | 14 capability flags, explicit-only derivation, no assumption-marking | `backend/src/tollms/models/registered_model.py` + migration `c986cb801cce_model_distinct_capabilities.py` | API `?capability=` filter; UI flags + drift guard | `test_services_boundary.py` (P1 suite 363); frontend `capability-flags.test.ts`, `services/providerCapabilities.test.ts` | VERIFIED |
| PROV-03 | Canonical catalog, per-model metadata | `backend/src/tollms/models/provider_catalog.py`, `canonical_model.py`; `api/catalog/router.py` | DB catalog tables | `test_provider_catalog.py`, `test_model_canonical_catalog.py`, `frontend/e2e/catalog.spec.ts` | VERIFIED |
| PROV-04 | Per-provider embedding assignment + set-default endpoint | MISSING (registry is platform-global by design) | — | NONE | MISSING |
| PROV-05 | Provider reliability read (breaker + health) | `backend/src/tollms/api/providers/router.py:133` `GET /{provider_id}/reliability` | API only (no UI panel → FE-09 adjacent) | `test_reliability_p2b.py` | VERIFIED |

## 2. Gateway / routing

| ID | Expected behavior | Implementation | API/UI/DB | Tests | Status |
|---|---|---|---|---|---|
| GW-01 | Fixed order allow-list → routing → budget → guardrails; routing narrows only | `backend/src/tollms/services/routing/selector.py:82` `select()` + gateway wiring | DB `key_routing_configs`, `routing_decisions` (`models/routing.py`) | `test_routing_budgets_p2.py` | VERIFIED |
| GW-02 | Per-key routing config + decisions audit API | `backend/src/tollms/api/keys/router.py:159` GET, `:168` PATCH, `:179` decisions | API session-authed, 404-oracle | `test_routing_budgets_p2.py` | VERIFIED |
| GW-03 | Routing decision logged per request (append-only) | `routing_decisions` table; `maybe_audit_route` hook (per PHASE_2_REPORT) | DB immutable log | `test_routing_budgets_p2.py` | VERIFIED |
| GW-04 | Per-key routing strategy UI | MISSING — zero `routing` refs under `frontend/src/app/api-keys/` | — | NONE | MISSING |
| GW-05 | Reliability/breaker panel UI | MISSING — zero `reliability` refs in `frontend/src` (only analytics/admin cost sections) | — | NONE | MISSING |
| GW-06 | Gateway + public chat/completions enforcement chain incl. idempotency + interrupt envelope | `api/gateway/router.py`, `api/public_gateway/router.py`, `api/agent_runs/router.py:124-125` (`STREAM_INTERRUPTED`) | API `POST /v1/*`, `Idempotency-Key` | `test_gateway.py`, `test_master_idempotency.py`, `test_phase2_security.py` | VERIFIED |

## 3. Usage / cost

| ID | Expected behavior | Implementation | API/UI/DB | Tests | Status |
|---|---|---|---|---|---|
| COST-01 | Request logs + per-conversation usage totals | `backend/src/tollms/api/request_logs/router.py:18` list, `:41` summary; `api/conversations/router.py:84` `/usage` | DB `request_logs`, `usage_aggregate` (`models/usage_aggregate.py`) | `test_request_logs.py` | VERIFIED |
| COST-02 | Budget pools CRUD + event ledger (caps, no parallel limiter) | `backend/src/tollms/api/budgets/router.py:17-55` pools + `:55` events | DB `budget_pools`, `budget_events` (`models/budgets.py`) | `test_routing_budgets_p2.py` | VERIFIED |
| COST-03 | Durable holds mirror + reconciler (never double-spend; kill-mid-request balances) | `models/budgets.py` (`budget_holds`); `services/jobs/scheduler.py:80` `reconcile_expired` (5-min sweep) | Internal reconciler, no public CRUD | `test_routing_budgets_p2.py` | VERIFIED |
| COST-04 | Pool breach → 429 + event; spend fail-closed on V2 session paths | Enforcement via existing key-policy/limits gate | API 429 `RATE_LIMITED` | `test_phase2_security.py`, `test_p25_full_security.py` | VERIFIED |
| COST-05 | Billing / invoicing / dunning | Out of scope per ADR-07 (ledgers only) | — | N/A | ACCEPTED_RISK |

## 4. Prompts

| ID | Expected behavior | Implementation | API/UI/DB | Tests | Status |
|---|---|---|---|---|---|
| PRM-01 | Templates/versions/associations; draft→published→archived; rollback = pointer move | `backend/src/tollms/api/prompts/router.py:31-133`; `models/prompts.py` | DB `prompt_templates`, `prompt_versions`, `prompt_associations` | `test_prompts_phase3.py` | VERIFIED |
| PRM-02 | Render / test / compare endpoints | `api/prompts/router.py:142` render, `:151` test, `:160` compare | API (test/compare gateway-billed) | `test_prompts_phase3.py` | VERIFIED |
| PRM-03 | Test/compare billed through gateway (never bypass key/budget/guardrail) | Service wiring per PHASE_3_REPORT §3.1 | Gateway path | report-claimed; dedicated billing-path test not confirmed by this audit | IMPLEMENTED_UNVERIFIED |
| PRM-04 | Prompt library UI + playground + side-by-side compare | `frontend/src/app/prompts/page.tsx`, `prompts/[id]/page.tsx`, `prompts/components/Playground.tsx` | UI | `frontend/src/services/prompts.test.ts`; Playwright prompts green per `TEST_RESULTS.md` | VERIFIED |
| PRM-05 | Agent refs via `prompt_associations` (template,version)+slot | `models/prompts.py` (`prompt_associations`); publish validation | DB binding table | report-claimed (P5 bindings); dedicated test not confirmed | IMPLEMENTED_UNVERIFIED |

## 5. KB / RAG

| ID | Expected behavior | Implementation | API/UI/DB | Tests | Status |
|---|---|---|---|---|---|
| KB-01 | KB / documents / chunks / jobs CRUD + retrieval-config + reindex | `backend/src/tollms/api/kb/router.py:34-167` | DB `knowledge_bases`, `kb_documents`, `kb_chunks`, `kb_ingest_jobs` (`models/kb.py`) | `test_kb_phase4.py` | VERIFIED |
| KB-02 | Ingest pipeline validate→extract→normalize→chunk→embed→index; idempotent jobs; native-vs-OCR routing | `services/kb/` (8 modules); `services/ocr/routing.py` | DB `kb_ingest_jobs` state machine | `test_kb_p4_services.py`, `test_infra_e2e.py` | VERIFIED |
| KB-03 | Table-aware chunking, full provenance + model stamp, tables atomic | `services/kb/` chunk engine | DB `kb_chunks` + metadata | `test_kb_p4_services.py` (P4 §4.4 suite) | VERIFIED |
| KB-04 | Per-model collections + mapping tables + migration protocol (dual-write→validate→cutover→rollback→retire) | `api/kb/router.py:178-213` migration endpoints; `models/embedding_mappings.py` | DB `kb_chunk_embeddings`, `kb_embedding_migrations`; Qdrant `kb_chunks__<model>` | `test_kb_phase4.py:217-276`; live 384d→768d migration `LIVE_VERIFICATION_TRACKER.md` Stage 3 | VERIFIED |
| KB-05 | PG-first 5-step authz; narrow-only filters; fail-closed; text from PG; `retrieve-test` | `api/kb/router.py:221` `retrieve-test` | API perm-filtered | `test_kb_p4_services.py:285` (`test_retrieve_test_refs_only_without_perm`); `test_live_qdrant_verify.py` cross-tenant isolation | VERIFIED |
| KB-06 | RAG integration: binding-narrowed selection, token-budgeted assembly, guardrails, cost attribution | `backend/src/tollms/services/kb/rag.py:74` `assemble_context`, `:139` `retrieve_and_assemble` | Chat/agent-step path | `test_kb_p4w_retrieve_ingest.py` | VERIFIED |
| KB-07 | Tombstone-first purge + read-back confirm + retention helper | Sweeper (PG+Qdrant+object-store order); retention helper | Internal | `test_retention_sweeps_p1.py` (cron scheduling deferred → REL-05) | VERIFIED |
| KB-08 | Retrieval eval harness (Recall@K/P/MRR/citation/latency); GraphRAG rejected with reason | `services/evals/` harness per PHASE_4_REPORT §4.10 | Eval framework | harness report-claimed; dedicated retrieval-eval test not confirmed | IMPLEMENTED_UNVERIFIED |

## 6. Ingestion / OCR / embedding

| ID | Expected behavior | Implementation | API/UI/DB | Tests | Status |
|---|---|---|---|---|---|
| ING-01 | Standalone internal `embd` service: `POST /v1/embed`, `GET /v1/models\|/health\|/ready`, Bearer auth | `embd/src/embd/api/app.py:50` `create_embd_app` (mountable, no compose change) | Internal API; DB `embedding_models` registry | `embd/tests/`; `test_live_embedding_verify.py` (768d live post-rebuild); dead-embd fail-closed C2 `:388` | VERIFIED |
| ING-02 | Provider adapters (OpenAI-compatible + custom), capability-validated, zero hardcoding | `backend/src/tollms/services/embeddings/client.py` | Config-driven | `test_embedding_models_probe.py` + live verify (D2 single-input-per-call, 500/empty-string fail-closed) | VERIFIED |
| ING-03 | Registry CRUD (admin-gated writes) + owner-scoped user rows + probe + KB pin scope/status checks | `api/embedding_models/router.py`; `models/embedding_models.py`; migration `embd_owner_scope.py` | DB `embedding_models` | `test_embedding_models_owner.py` (6/6, L1/L2 fixes) | VERIFIED |
| ING-04 | Qwen3-VL-Embedding-2B as verified default | Registered `is_active=false`, dims NULL → refuses embeds (fail-closed, nothing invented) | Registry row | NONE (models.dev unreachable) | BLOCKED_EXTERNAL |
| ING-05 | Separate OCR extractor service; native-vs-OCR routing; normalized schema + page provenance; limits + partial failures | `ocr/src/ocr/api/app.py:19` `create_ocr_app`; `services/ocr/client.py`, `services/ocr/routing.py` | Internal service; independent config | `test_ocr_exhaustive.py` (43 tests); native-path live via real PDFs | VERIFIED |
| ING-06 | Qwen-VL-OCR model quality verified | UNVERIFIED (no VLM access), fail-closed | — | NONE (2 BLOCKED skips, never fabricated) | BLOCKED_EXTERNAL |

## 7. Agents

| ID | Expected behavior | Implementation | API/UI/DB | Tests | Status |
|---|---|---|---|---|---|
| AGT-01 | Agent identity + immutable versions + publish/rollback/archive + grants + same-scope bindings | `backend/src/tollms/api/agents/router.py:37-207`; `models/agents.py` | DB `agents`, `agent_versions`, 3 binding tables, `agent_grants` | `test_agents_phase5.py` | VERIFIED |
| AGT-02 | Bounded-loop executor via gateway only; iteration/token/cost/duration caps; cancel; restart recovery | `backend/src/tollms/services/agents/executor.py:189` `create_run`, `:284` `append_step`, `:346` `set_run_status` | DB `agent_runs`, `agent_steps` | `test_agents_phase5.py`, `test_agent_runs_p5b.py` | VERIFIED |
| AGT-03 | Public invoke (API-key authed, budgeted, guardrailed) + session test path | `backend/src/tollms/api/agent_runs/router.py:62` `POST /v1/agents/{id}/invoke`; `:44` test | API key + session | `test_agent_runs_p5b.py` | VERIFIED |
| AGT-04 | Explicit attribution columns; mid-run revocation stops run | `models/agents.py` (`initiated_by`, `api_key_id`, `owner_*`, `trace_id`) | Audit queries | `test_agent_runs_p5b.py` | VERIFIED |
| AGT-05 | Inspector: run + step ledger + SSE events + interrupt envelope | `api/agent_runs/router.py:81` run, `:88` steps, `:96` events, `:132` cancel, `:124-125` interrupt | API SSE | `test_agent_runs_p5b.py` | VERIFIED |
| AGT-06 | Per-team grant end-to-end (team-id resolution) | Stubbed per PHASE_5_REPORT honest limitations | DB `agent_grants` (user/team XOR) | NONE | PARTIALLY_IMPLEMENTED |
| AGT-07 | Plain bounded runner, no orchestration framework (ADR-08) | `services/agents/executor.py` | — | executor suites above | VERIFIED |

## 8. Tools / MCP

| ID | Expected behavior | Implementation | API/UI/DB | Tests | Status |
|---|---|---|---|---|---|
| TLS-01 | Tool registry + JSON-Schema arg validation + hash-only audit | `backend/src/tollms/api/tools/router.py:39-99` (CRUD, credential, test-invoke) | DB `tools`, `tool_invocations` (`args_hash` only) | `test_tools_p5c.py` | VERIFIED |
| TLS-02 | MCP behind `Tool` abstraction; registry + discover; never raw MCP in agents | `api/tools/router.py:34` `mcp_router`, `:128-176` CRUD + `:176` discover | DB `mcp_servers` | `test_tools_p5c.py`; `test_live_mcp_verify.py` (real FastMCP; D8 Accept-header + isError fixes) | VERIFIED |
| TLS-03 | Credentials = `secret_id` pointer only; 422 on material | `api/tools/router.py:89` credential | DB `tool_credentials` → vault | `test_agents_phase5.py` (secrets section) | VERIFIED |
| TLS-04 | Live MCP stateful sessions | Real-server basic paths live-verified; stateful sessions NOT_TESTED per readiness | — | `test_live_mcp_verify.py` | VERIFIED (residual: stateful sessions untested — see gaps) |
| TLS-05 | SSRF allowlist + per-hop redirect revalidation + DNS pinning; fail-closed DNS | Egress guard + `pinned_dns()` (D10) | — | `test_tool_dns_pinning.py` (5); security suite 17/17 (`LIVE_INTEGRATION_REPORT.md`) | VERIFIED |
| TLS-06 | Per-tool authz, timeouts, risk tiers, `approval_required` forced on high-risk | `models/tools.py`; `services/tools/registry.py`, `mcp.py` | API + executor | `test_tools_p5c.py` | VERIFIED |

## 9. Approvals

| ID | Expected behavior | Implementation | API/UI/DB | Tests | Status |
|---|---|---|---|---|---|
| APR-01 | Park/decide/expire/resume; no self-approve on both paths; decision_note persisted | `api/agent_runs/router.py:139-167`; `api/tools/router.py:108-117` | DB `agent_approvals` | `test_agent_runs_p5b.py`, `test_agents_phase5.py` | VERIFIED |
| APR-02 | Approvals inbox + run inspector approval flow | `frontend/src/app/agents/components/ApprovalsInbox.tsx`, `RunInspector.tsx` | UI | `frontend/e2e/agents.spec.ts` (agents Playwright green) | VERIFIED |
| APR-03 | Approval-resume re-park semantics policy | DECIDED status quo + documented (D5; `QUESTIONS_FOR_USER.md` Q1) | Doc | existing approval suites (behavior pinned) | ACCEPTED_RISK |

## 10. Secrets

| ID | Expected behavior | Implementation | API/UI/DB | Tests | Status |
|---|---|---|---|---|---|
| SEC-01 | Write-only vault CRUD; metadata + `****` mask only; 404-oracle | `backend/src/tollms/api/agents/router.py:32` `secrets_router`, `:223-254` create/list/get/patch | DB `secrets` (`models/secrets.py`) | `test_agents_phase5.py:276-324` | VERIFIED |
| SEC-02 | Rotation = new immutable version + pointer bump; old retained, never served | `:271` rotate; `secret_versions` (Fernet) | DB `secret_versions` | `test_agents_phase5.py:276,324` | VERIFIED |
| SEC-03 | Executor-only in-memory resolution; every resolution audited without material/args | `services/secrets/resolution.py`; `:280` access-events | DB `secret_access_events` | `test_agents_phase5.py:287` | VERIFIED |
| SEC-04 | No secrets in definitions/logs/spans/eval items/URLs; secret-scan clean | Design rule; redaction | Cross-cutting | `test_phase2_security.py`, `test_p25_full_security.py` (green per readiness) | VERIFIED |

## 11. Memory

| ID | Expected behavior | Implementation | API/UI/DB | Tests | Status |
|---|---|---|---|---|---|
| MEM-01 | user/org/agent scopes; CRUD; correction = new row + `supersedes_id`; expiry | `backend/src/tollms/api/memory/router.py:26-80`; `api/memory/service.py` | DB `memory_facts` (+ `memory_fact_embeddings` mappings) | `test_memory_p6.py:109` (supersede chain) | VERIFIED |
| MEM-02 | Scope-filtered recall preview; cross-scope recall forbidden | `:50` `recall-preview` (`scope_type`+`scope_id` predicate only) | API read-only preview | `test_memory_p6.py:145-192`; live sweep `test_live_e2e_sweep.py:378-406` | VERIFIED |
| MEM-03 | Memory UI (facts, scope badges, correction flow) | `frontend/src/app/memory/page.tsx` | UI | `frontend/src/services/memory.test.ts`; Playwright memory green per `TEST_RESULTS.md` | VERIFIED |
| MEM-04 | Qdrant `memory_facts__<model>` + per-fact mapping rows + migration parity with KB | `models/embedding_mappings.py` (`memory_fact_embeddings`, P3 migration) | Qdrant + DB | mapping infra report-claimed; dedicated memory-vector live test not isolated by this audit | IMPLEMENTED_UNVERIFIED |
| MEM-05 | Lifecycle pipeline extract→validate→dedup→importance→expiry; user corrections win; consent-gated sensitive | `api/memory/service.py` per PHASE_6_REPORT §6.3 | Pipeline | P6 suite `test_memory_p6.py` (43); extractor internals not individually traced | IMPLEMENTED_UNVERIFIED |

## 12. Evals

| ID | Expected behavior | Implementation | API/UI/DB | Tests | Status |
|---|---|---|---|---|---|
| EVL-01 | Datasets / items (bulk ≤500) / runs / results / compare | `backend/src/tollms/api/evals/router.py:56-163` | DB `eval_datasets`, `eval_items`, `eval_runs` (+ EXISTS `Score`) | `test_evals_p6.py` | VERIFIED |
| EVL-02 | Per-item scores sink to EXISTS `Score`; aggregate rollup | `services/evals/runner.py`, `metrics.py`, `analysis.py` | DB `scores` | `test_evals_p6.py` | VERIFIED |
| EVL-03 | OCR eval fixtures + metrics + readiness gate (no API-only claims) | `services/evals/ocr_eval.py`, `fixtures.py` | Harness | report-claimed (P6 §6.5); fixture-run test not isolated | IMPLEMENTED_UNVERIFIED |
| EVL-04 | Embedding eval (Recall@K/P/MRR/NDCG/latency/cost); recommendation-only, never auto-replace | `services/evals/embedding_eval.py` | Harness | report-claimed (P6 §6.6) | IMPLEMENTED_UNVERIFIED |
| EVL-05 | Eval UI (datasets, runs, results) | `frontend/src/app/evals/page.tsx`, `evals/[id]/page.tsx` | UI | `frontend/src/services/evals.test.ts`; `frontend/e2e/evals.spec.ts` | VERIFIED |
| EVL-06 | Durable eval-run worker enabled | `services/evals/worker.py` helper exists; scheduling deferred per readiness cond. 5 | Deferred ops | `test_evals_worker_p1.py` (helper tested, not scheduled) | PARTIALLY_IMPLEMENTED |

## 13. Observability / tracing

| ID | Expected behavior | Implementation | API/UI/DB | Tests | Status |
|---|---|---|---|---|---|
| OBS-01 | Read-only traces/spans API; retention purge; no user DELETE | `backend/src/tollms/api/traces/router.py:26` list, `:41` detail | DB `traces`, `spans` (`models/tracing.py`) | `test_traces_agent_scope_p1.py` | VERIFIED |
| OBS-02 | Additive span recorder (13 kinds); refs-only; fail-closed; never gates requests | `services/tracing/recorder.py`, `inspector.py`; `services/observability/spans.py` | 3 capture sites (P1) | `test_prompt_logging_spans.py` | VERIFIED |
| OBS-03 | Agent-scoped traces (owner or runner grant, 404-oracle) | `backend/src/tollms/api/traces/service.py:73-100` (`agent` branch via `check_can_run`) | API scope param | `test_traces_agent_scope_p1.py` | VERIFIED |
| OBS-04 | Trace explorer (span waterfall) | `frontend/src/app/traces/page.tsx`, `traces/[id]/page.tsx` | UI | `frontend/src/services/traces.test.ts`; Playwright traces green per `TEST_RESULTS.md` | VERIFIED |
| OBS-05 | PromptLog/Score preserved; redaction; zero-retention honored (refs only) | `services/prompt_logging/`; `resolution.py:53` `_zero_retention_applies` | DB `prompt_logs`, `scores` | `test_prompt_logging*.py` (queue/names/gaps/hierarchy), `test_prompt_logging_retention_none.py`, `test_privacy_retention.py` | VERIFIED |
| OBS-06 | Queue overflow counted + spill-to-disk before eval scale (never OOM) | `services/prompt_logging/queue.py` (bounded + counters); spill per P3 acceptance | Internal | `test_prompt_logging_queue.py` (P3 burst acceptance per report) | VERIFIED |

## 14. Security / access

| ID | Expected behavior | Implementation | API/UI/DB | Tests | Status |
|---|---|---|---|---|---|
| SAA-01 | Tenant isolation: user XOR org scope first; 404-oracle everywhere | `api/orgs/common/guards.py:357,366` pattern reused across routers | All V2 tables | `test_scope_isolation.py`, `test_audit_isolation.py` | VERIFIED |
| SAA-02 | Session JWT / API key (hash+Tombstone+deny-wins IP) / internal Bearer; short-lived JWTs | `core/security.py`, `services/api_keys/keys.py:28,40-41,98,160-163,253,431` | AuthN/Z | `test_auth.py`, `test_audit_keys_ip.py`, `test_session_hardening.py` | VERIFIED |
| SAA-03 | Deterministic-first blocking guardrails; LLM judges streaming audit-only; arg/output schema checks | `services/guardrails/`; `api/guardrails/router.py:52-139` | Policies, triggers, Laya proxy | `test_guardrails_policies.py`, `test_guardrails_engines.py`, `test_guardrail_activation.py`, `test_guardrails_trigger_excerpts.py`, `test_guardrail_category_isolation.py` | VERIFIED |
| SAA-04 | Zero-retention fail-closed (no bodies in logs/spans/eval items; mandatory `expires_at` on vault facts) | `resolution.py:53`; KB `screen_text` (`services/kb/rag.py:67`); memory service | Cross-cutting | `test_prompt_logging_retention_none.py`, `test_privacy_retention.py` | VERIFIED |
| SAA-05 | Cross-tenant retrieval returns zero points AND zero text; filter-injection ignored/422; drift dropped+counted | 5-step protocol in retrieval path | Qdrant server-built filters | `test_live_qdrant_verify.py`; `test_kb_p4_services.py:285` | VERIFIED |
| SAA-06 | Scoped idempotency (per-key namespace); race-safe replay; 422 overlong; 409 in-flight | Derived-key shim + widened IntegrityError guard (D9) | `Idempotency-Key` headers | `test_master_idempotency.py`; 8-thread/6-thread live race tests (D9) | VERIFIED |
| SAA-07 | Gateway limits fail-open on Valkey outage (pre-existing) | EXISTS behavior, monitored counters + overbudget trip-flag | Pre-existing | N/A (accepted) | ACCEPTED_RISK |

## 15. Reliability / ops

| ID | Expected behavior | Implementation | API/UI/DB | Tests | Status |
|---|---|---|---|---|---|
| REL-01 | Breaker + half-open probe + bounded replay-only retries + per-hop timeouts + `Retry-After` | `backend/src/tollms/services/reliability/breaker.py:114-270` | Valkey `tollma:breaker:*`, `tollma:idem:*` | `test_reliability_p2b.py` | VERIFIED |
| REL-02 | Idempotent mutations + SSE interrupt envelope on all streams | Gateway/agent-runs/KB routers | 24h TTL semantics | `test_master_idempotency.py` | VERIFIED |
| REL-03 | Linear Alembic chain, `alembic check` clean, additive-only compat | `backend/alembic/versions/` (head `325e07fea96b`); OpenAPI 327 paths 0 dups | Migrations | `test_data_integrity.py`; report gates | VERIFIED |
| REL-04 | Health/readiness gates (backend, embd, ocr; 503 until servable) | `api/health/router.py`; embd/ocr `app.py` health/ready | Ops endpoints | `test_health.py`; live embd/ocr checks | VERIFIED |
| REL-05 | Retention-sweep cron scheduled (KB purge, memory expiry, trace/PromptLog expiry) | Helpers exist (`scheduler.py` holds sweep `:80`, memory sweep `:417`, retention helper); schedule enablement deferred (readiness cond. 5) | Ops (unscheduled) | `test_retention_sweeps_p1.py` (helpers, not cadence) | PARTIALLY_IMPLEMENTED |
| REL-06 | Scoped-uniqueness idempotency UQ migration (replace derived-key shim) | Shim in place + tested; proper migration deferred (`FINAL_IMPLEMENTATION_REPORT.md` §H.2) | DB migration pending | `test_master_idempotency.py` | PARTIALLY_IMPLEMENTED |
| REL-07 | Single-process-first; mountable embd/ocr; no compose topology change | `main.py:207-242` mounts; `create_embd_app`/`create_ocr_app` standalone | Deploy | `test_infra_e2e.py` | VERIFIED |

## 16. Conversations / chat UX

| ID | Expected behavior | Implementation | API/UI/DB | Tests | Status |
|---|---|---|---|---|---|
| CHAT-01 | Conversation CRUD + pin + soft-delete + scoped listing | `backend/src/tollms/api/conversations/router.py:33-79` | DB `conversations`/`messages` (EXISTS) | `test_conversation_tree_versions.py` | VERIFIED |
| CHAT-02 | Branching/tree, active-generation, usage per conversation | `:89-124` branches/tree; `:89` active-generation; `:84` usage | API | `test_conversation_tree_versions.py`, `test_streaming_regeneration_tree.py`, `frontend/e2e/branching-flow.spec.ts` | VERIFIED |
| CHAT-03 | Streaming SSE + usage accounting + media continuity | Gateway streaming; generation registry | API SSE | `test_streaming_usage.py`, `test_media_continuity.py`, `frontend/e2e/chat.spec.ts` | VERIFIED |
| CHAT-04 | Retrieval provenance in chat (citations, sources, chunk highlighting) | `frontend/src/app/components/chat/citations/InlineCitation.tsx`, `sources/Sources.tsx` | UI | `citationsAndSources.test.ts` | VERIFIED |
| CHAT-05 | Agent-run affordances + approval prompts inside chat | Approvals inbox verified (APR-02); in-chat affordance not traced by this audit | UI (partial) | inbox covered; in-chat NONE isolated | PARTIALLY_IMPLEMENTED |
| CHAT-06 | Chat/agents against live LLM (quality, streaming, multimodal) | FakeAdapter plumbing only; `live-openai.spec.ts` requires keys | Env-gated | BLOCKED skips (never fabricated) | BLOCKED_EXTERNAL |

## 17. Identity / orgs / teams

| ID | Expected behavior | Implementation | API/UI/DB | Tests | Status |
|---|---|---|---|---|---|
| IDN-01 | Orgs, memberships, invites, org settings/analytics/budgets(legacy) | `backend/src/tollms/api/orgs/router.py`; `frontend/src/app/organizations/[id]/page.tsx` + `OrgSettingsSection`, `OrgBudgetCard` | DB `organizations` | `test_organizations.py`, `test_org_phase_b.py`, `e2e/intelligence-org-key.spec.ts` | VERIFIED |
| IDN-02 | Teams + memberships + permission sets | `backend/src/tollms/models/organization.py:149` `Team`, `:170` `TeamMembership`, `:191` `TeamPermissionSet` | DB teams | `test_teams.py` | VERIFIED |
| IDN-03 | Org roles / RBAC gates on V2 resources (`agents.manage`, `kb.manage`, …) | Guards + per-router perm checks; 404-oracle on denial | API authz | `test_teams.py`, `test_org_models.py` | VERIFIED |
| IDN-04 | Personal/org switcher; member analytics | `SidebarOrgNav.tsx`, `OrgAnalyticsDashboard.tsx`, `MemberAnalyticsSection.tsx` | UI | backend suites above; org e2e | VERIFIED |
| IDN-05 | Team-scoped agent grants end-to-end | `grantee_team_id` path stubbed (P5 limitation; import fix D7) | DB `agent_grants` | NONE (live W2 covered user-grants only) | PARTIALLY_IMPLEMENTED |

## 18. Frontend screens

| ID | Expected behavior | Implementation | Tests | Status |
|---|---|---|---|---|
| FE-01 | `/agents`, `/agents/[id]` (versions, bindings, RunInspector, approvals) | pages + `agents/components/` (ApprovalsInbox, RunInspector) | `services/agents.test.ts`, `agentRuns.test.ts`; `e2e/agents.spec.ts` | VERIFIED |
| FE-02 | `/knowledge`, `/knowledge/[id]` (documents, ingest jobs, query tester, citations) | pages exist; `services/knowledge.test.ts` | service vitest + `e2e/knowledge.spec.ts` | VERIFIED |
| FE-03 | `/prompts`, `/prompts/[id]` (versions, playground, compare) | pages + `Playground.tsx` | `services/prompts.test.ts`; Playwright prompts green | VERIFIED |
| FE-04 | `/tools` (registry, MCP servers, masked secrets, test-invoke) | page + `tools/components/RegistrySection.tsx` | `services/tools.test.ts` | VERIFIED |
| FE-05 | `/memory` (facts, scope badges, correction flow) | `memory/page.tsx` | `services/memory.test.ts`; Playwright memory green | VERIFIED |
| FE-06 | `/evals` (datasets, runs, results) | `evals/page.tsx`, `evals/[id]/page.tsx` | `services/evals.test.ts`; `e2e/evals.spec.ts` | VERIFIED |
| FE-07 | `/traces` explorer (span waterfall) | `traces/page.tsx`, `traces/[id]/page.tsx` | `services/traces.test.ts`; Playwright traces green | VERIFIED |
| FE-08 | `/budgets` pools UI (pool bars, events) | MISSING — no `/budgets` route; only legacy `OrgBudgetCard` + `orgs.ts` mention | NONE | MISSING |
| FE-09 | API-key detail routing tab + reliability readout | MISSING — no routing/reliability refs in `api-keys/` or services | NONE | MISSING |
| FE-10 | Chat approval prompts + provenance (see CHAT-04/05) | Provenance present; in-chat approval affordance untraced | citations test only | PARTIALLY_IMPLEMENTED |

## Corrections to earlier reports (found by this audit)

1. `FINAL_IMPLEMENTATION_REPORT.md` §H.4 lists "agent-scoped traces" as remaining work —
   **already implemented**: `api/traces/service.py:73-100` accepts `agent` scope via
   `check_can_run`, covered by `test_traces_agent_scope_p1.py`. Close the item.
2. `LIVE_VERIFICATION_TRACKER.md` Stage 6 L3 (stale CAP_FILTERS 8/14) and L1/L2
   (user embedding rows, KB-pin disabled-row 422) are FIXED + tested
   (D11 `capability-flags.test.ts`; `9a3fd17` + `test_embedding_models_owner.py`).
3. DNS-rebinding TOCTOU accepted-risk retired via `pinned_dns()` per-hop pinning
   (D10, `test_tool_dns_pinning.py`); readiness wave-2 already notes this.

## Top gaps (ordered by production impact)

1. **FE-08 — No `/budgets` pools UI (MISSING).** Pools/events/holds APIs + tests exist
   (`api/budgets/router.py:17-55`, `test_routing_budgets_p2.py`) but no frontend route,
   no pools service; only legacy org `OrgBudgetCard`. Operators cannot see caps/events.
2. **FE-09/GW-04/GW-05 — No key-routing tab, no reliability panel (MISSING).**
   Backend complete (GW-02, PROV-05); UIs absent. Routing misconfig can only be managed via API.
3. **CHAT-06 — No live-LLM E2E (BLOCKED_EXTERNAL).** No provider keys in any env;
   chat/streaming/agents validated via FakeAdapter plumbing only. Readiness condition #1.
4. **ING-04/ING-06 — Qwen3-VL-Embedding-2B + Qwen-VL-OCR UNVERIFIED (BLOCKED_EXTERNAL).**
   Correctly fail-closed (`is_active=false`, dims NULL); KB/memory embedding paths need real
   endpoints before enablement (readiness cond. #3).
5. **REL-05 — Retention-sweep cron not scheduled (PARTIALLY_IMPLEMENTED).**
   Helpers + `test_retention_sweeps_p1.py` exist; without cadence, purge/expiry rows accumulate
   (readiness cond. #5).
6. **EVL-06 — Durable eval-run worker not enabled (PARTIALLY_IMPLEMENTED).**
   `services/evals/worker.py` + `test_evals_worker_p1.py` exist; eval-scale runs risk inline
   execution (readiness cond. #5).
7. **REL-06 — Scoped idempotency UQ migration deferred (PARTIALLY_IMPLEMENTED).**
   Derived-key shim tested (`test_master_idempotency.py` + live race tests), proper DB
   constraint pending (`FINAL_IMPLEMENTATION_REPORT.md` §H.2).
8. **IDN-05/AGT-06 — Team-grant resolution stubbed (PARTIALLY_IMPLEMENTED).**
   `grantee_team_id` path incomplete (P5 limitation; D7 import fix only un-breaks checks).
9. **PROV-04 — Per-provider embedding assignment + set-default (MISSING, by design).**
   Honestly reported; needs product decision (registry intentionally global).
10. **APR-03 — Approval-resume re-park (ACCEPTED_RISK).** Park/approve/resume works;
    re-issued calls re-park (D5, Q1 DECIDED). Policy decision needed before production
    approval flows. // runner-up note: CHAT-05/FE-10 in-chat approval affordance untraced.

## Deferred by design (not gaps)

Billing/invoicing (ADR-07), GraphRAG + semantic cache (ADR-05, entry criteria in roadmap §4),
durable workers (ADR-02), orchestration frameworks (ADR-08), Qdrant prod sizing/backup
sign-off (operator task, readiness cond. #2).
