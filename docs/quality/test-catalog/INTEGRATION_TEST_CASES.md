# INTEGRATION TEST CASES (Part 7)

ID `INT-T-xxx` per inter-service path × variant (valid/invalid/auth/timeout/
unavailable/malformed/stream-interrupt/cancel/duplicate/retry/deadline/error-normalization).
R1–R6 are the six end-to-end call-path traces as executable flows.
Conventions as in MASTER catalog. LIVE-ONLY where noted.

## A. Per-path matrix

### P1 key-context seam (S1→S3: `GET|POST /internal/v1/key-context`, `POST /credential-mint`)

| TC ID | Variant | Steps | Expected | Evidence |
|---|---|---|---|---|
| INT-T-101 | valid | 1) S1 presents key material + SVC token → context + mint | context + scoped credential | EXISTING s1_boundary/test_s3_internal.py:75 |
| INT-T-102 | invalid/auth | 1) no token → 401; 2) wrong identity → 403; 3) disabled key visible-but-denied | 401/403; deny | EXISTING s1_boundary/test_s3_internal.py:95 |
| INT-T-103 | unavailable | 1) S3 down → caller 503, never silent/hang | fail-fast | NEW (Part 8; fault-inject S3) |
| INT-T-104 | error-normalization | 1) downstream raw error → classified envelope, never raw traceback | envelope | EXISTING test_services_boundary.py:33 |

### P2 money seams (S1→S3: spend-snapshot/reserve/settle/refund; 50ms SLO)

| TC ID | Variant | Steps | Expected | Evidence |
|---|---|---|---|---|
| INT-T-111 | valid | 1) reserve → settle/refund roundtrip; 2) snapshot reflects | holds mirrored | EXISTING s1_boundary/test_s3_internal.py:122 |
| INT-T-112 | timeout/deadline | 1) S3 slower than 50ms → caller 503/502, never silent | SLO breach mapped | NEW (Part 8; latency-inject) |
| INT-T-113 | duplicate | 1) double settle → single transition | no double-move | EXISTING s1_outbox/test_outbox.py:108 |
| INT-T-114 | auth | 1) bad SVC token → 401 | gate | EXISTING s1_boundary/test_s3_ownership.py:134 |

### P3 resolution seams (S2→S3 provider-entry; S4 model-entry/pricing-snapshot)

| TC ID | Variant | Steps | Expected | Evidence |
|---|---|---|---|---|
| INT-T-121 | valid | 1) provider-entry (no secrets) + model-entry merged + pricing snapshot | entries served | EXISTING s1_boundary/test_s3_internal.py:189; test_invoke_contract.py:33 |
| INT-T-122 | invalid | 1) unknown label → 404 → gateway falls back to estimator | never throws | EXISTING test_model_repository.py:192 |
| INT-T-123 | unavailable | 1) S3/S4 down → seam 503 → caller degrades (estimator / cached) | degraded | NEW (Part 8) |

### P4 ledger seam (S4 `/ledger-append` + outbox relay; poison-park)

| TC ID | Variant | Steps | Expected | Evidence |
|---|---|---|---|---|
| INT-T-131 | valid | 1) append → row; 2) relay delivers exactly-once | durable | EXISTING s1_outbox/test_outbox.py:36; test_outbox.py:146 |
| INT-T-132 | malformed | 1) invalid entry → dropped+logged, caller unaffected | never raises | EXISTING test_observability_ledger.py (matrix) |
| INT-T-133 | unavailable | 1) relay broken → parked + alerted; 2) restore → delivery, rows survive restart | never lost | EXISTING s1_outbox/test_outbox.py:146; test_outbox.py:162 |
| INT-T-134 | duplicate | 1) double append same idempotency → single row | dedup | EXISTING s1_outbox/test_outbox.py:36 |

### P5 guardrail-eval seam (Rust pre/post → S4 `/guardrail-eval`)

| TC ID | Variant | Steps | Expected | Evidence |
|---|---|---|---|---|
| INT-T-141 | valid | 1) pre allow → proceed; 2) pre block → deny mapped; 3) post block recorded, never downgraded | verdicts honored | EXISTING rust differential.rs:174; test_external_gateway_guardrails.py:48 |
| INT-T-142 | timeout | 1) S4 slower than isolate → fail-closed | closed | EXISTING test_guardrails_engines.py:87 |
| INT-T-143 | malformed | 1) bad policy view → 422, caller fails closed | closed on bad shape | NEW (Part 8) |

### P6 summarize seam (compaction → S4 `POST /summarize`)

| TC ID | Variant | Steps | Expected | Evidence |
|---|---|---|---|---|
| INT-T-151 | valid | 1) thread → summary → new root | compact works | EXISTING test_compaction.py (matrix B-summarize) |
| INT-T-152 | unavailable | 1) S4 502 → caller 502 + single retry, no silent truncation | explicit failure | EXISTING test_compaction_gaps.py:166 |

### P7 S2 invoke contract (S1→S2: non-stream verbatim, stream SSE verbatim, interrupted envelope)

| TC ID | Variant | Steps | Expected | Evidence |
|---|---|---|---|---|
| INT-T-161 | valid | 1) non-stream → verbatim `dispatch.call_endpoint`; 2) stream → chunks verbatim; 3) X-Request-ID echoed | verbatim | EXISTING s2_contract/test_invoke_contract.py:84 |
| INT-T-162 | malformed | 1) bad schema / stream=true on non-chat → 422/reject | shape gate | EXISTING s2_contract/test_invoke_contract.py:49; invoke.py:52-54 |
| INT-T-163 | stream-interrupt | 1) mid-stream failure → canonical `interrupted` envelope; 2) NO post-bytes retry | BUG-6 pinned | EXISTING s2_contract/test_invoke_contract.py:120 |
| INT-T-164 | retry | 1) pre-bytes retryable → ×3 backoff then success; 2) unsafe error → no retry | bounded retry | EXISTING test_reliability_p2b.py:138; test_reliability_p2b.py:153 |
| INT-T-165 | error-normalization | 1) provider raw → classified envelope; 2) raw tracebacks never cross SVC boundary | classified | EXISTING s2_contract/test_invoke_contract.py:72; test_services_boundary.py:33 |
| INT-T-166 | deadline | 1) `x-deadline-ms` breach → 504 with context propagated | 504 | EXISTING rust tests/api.rs:291 |

### P8 S2 probe contract (cached incl. failures, secret-free)

| TC ID | Variant | Steps | Expected | Evidence |
|---|---|---|---|---|
| INT-T-171 | valid | 1) valid → models + cached | cache hit skips vendor | EXISTING s2_contract/test_probe_contract.py:24 |
| INT-T-172 | invalid | 1) invalid → 502 JSON envelope (not throw); 2) unknown type → reject | 502 classified | EXISTING s2_contract/test_probe_contract.py:54 |
| INT-T-173 | unavailable | 1) Valkey down → uncached, never 500 | tolerant | EXISTING test_probe_contract (matrix B80) |
| INT-T-174 | auth | 1) needs auth → 401 without token | gate | EXISTING s2_contract/test_probe_contract.py:98 |

### P9 identity JWT mesh (S2↔S3 zero-trust; Rust service_auth)

| TC ID | Variant | Steps | Expected | Evidence |
|---|---|---|---|---|
| INT-T-181 | valid/invalid | 1) correct claims → pass; 2) mismatch/unknown → 401/403; 3) split identity enforced | mesh auth | EXISTING rust service_auth.rs:43; test_s3_ownership.py:134 |

### P10 schedulers/boot/drain (retention, holds, evals, rollup, promptlog, sweeps)

| TC ID | Variant | Steps | Expected | Evidence |
|---|---|---|---|---|
| INT-T-191 | valid | 1) all cadences fire (5m/5m/24h/1h/5 daily); 2) boot sweeps RUNNING→FAILED ×3 apps; 3) 10s drain persists partial | isolated ticks | EXISTING test_retention_sweeps_p1.py:171; test_prompt_logging_queue.py:44 |
| INT-T-192 | failure-isolation | 1) one failing job → siblings + boot unaffected | isolation | NEW (Part 8; TEST-GAP) |

### P11 sidecar orchestration (embd/ocr/laya/qdrant)

| TC ID | Variant | Steps | Expected | Evidence |
|---|---|---|---|---|
| INT-T-201 | valid | 1) text→chunk→embd→Qdrant; 2) scanned→ocr→RAG cites | pipeline | EXISTING test_rag_local_pipeline.py:247; test_ocr_e2e_live_verify.py:257 |
| INT-T-202 | unavailable | 1) each sidecar down → retry/skip/fallback per matrix; 2) blocking path → 502 | degraded | EXISTING test_kb_timeouts.py:23 |
| INT-T-203 | timeout | 1) sidecar stall → bounded, job FAILED + retry | bounded | EXISTING test_kb_timeouts.py:23 |
| INT-T-204 | cancel | 1) job cancel → terminal; 2) no orphan chunks | terminal | EXISTING test_evals_worker_p1.py (pattern) |

### P12 Rust gateway parity (handlers/SSE/fingerprint/costing)

| TC ID | Variant | Steps | Expected | Evidence |
|---|---|---|---|---|
| INT-T-211 | valid | 1) openai/responses/anthropic full pipeline; 2) byte-exact SSE; 3) Py-identical fingerprint + costing | parity | EXISTING rust tests/api.rs:176; sse_bytes.rs:10; differential.rs:207; costing_oracle.rs:15 |
| INT-T-212 | invalid/deny | 1) malformed → 422; 2) deny → mapped + Retry-After; 3) media → 422 | mapped | EXISTING rust tests/api.rs:217; error.rs:246 |
| INT-T-213 | cancel/disconnect | 1) client disconnect → CancelledError unwrapped, partial persists | no error event | EXISTING test_generations.py:187 |

## B. R1–R6 executable end-to-end flows

Conventions: `StubS2` = scripted provider double (never live vendor) unless LIVE-ONLY.

### R1 public chat money path (client → gateway → S3 keyctx → limits → idempotency → guardrail-pre → S2 invoke → adapter → costing → settle → ledger/outbox → SSE)

| TC ID | Steps (executable) | Expected |
|---|---|---|
| INT-T-R1-01 valid | 1) seed K + pool + stub provider; 2) POST /v1/chat/completions stream; 3) assert chunks + terminal usage; 4) assert hold SETTLED, buckets INC, ledger row, promptlog queued, routing_decision row | 200; money exact |
| INT-T-R1-02 invalid | 1) same with unknown model → 404, zero ledger/charge rows; 2) malformed body → 422 pre-hold | deny pre-charge |
| INT-T-R1-03 auth | 1) bad key → 401; 2) out-of-range IP → 403; 3) capability mismatch → 422 | gates order: auth→IP→model→budget |
| INT-T-R1-04 timeout | 1) stub provider stall past timeout → ProviderTimeout → 502/504 mapped; 2) hold refunded, ledger FAILED row | refund on timeout |
| INT-T-R1-05 unavailable | 1) stub 500 ×5 → breaker open → 503; 2) half-open probe; 3) Valkey down → Postgres-spend fallback path | breaker + fallback |
| INT-T-R1-06 stream-interrupt | 1) stub first-bytes then RST → `interrupted` envelope; 2) partial persisted; 3) NO retry; 4) ledger FAILED + usage partial | BUG-6 honored |
| INT-T-R1-07 cancel | 1) client disconnect mid-stream → CancelledError unwrapped; 2) partial persists as CANCELLED; 3) hold settled on actual | cancel path |
| INT-T-R1-08 duplicate | 1) same Idempotency-Key + body ×2 → identical replay, single charge; 2) concurrent → one 409 + Retry-After 5 | exactly-once |
| INT-T-R1-09 retry | 1) pre-bytes 502 twice then success → 200 after ×3 backoff; 2) assert single ledger success row | bounded retry |
| INT-T-R1-10 deadline | 1) `x-deadline-ms: 50` with 200ms stub → 504; 2) hold refunded | deadline mapped |
| INT-T-R1-11 error-normalization | 1) each provider error class → mapped code, envelope shape, no raw body | taxonomy |
| INT-T-R1-12 LIVE-ONLY | 1) real vendor key (env-gated) → one minimal chat; 2) assert usage+cost rows reconcile | live vendor path (read-cost only, <$0.01) |

Evidence base: test_gateway.py:34; test_unified_policy.py:199; test_reliability_p2b.py; test_request_logs.py:10; rust tests/api.rs:176.

### R2 in-app generation (frontend → POST /api/v1/gateway/chat → GenerationManager → adapter stream → SSE/reattach/cancel)

Covered REQs: FUN-GEN-001/002/003, API-GEN-001. Category: INT (HAPPY + 10 variants). Evidence base: `test_generations.py:98,157,241,266`; `test_gateway.py:34`; `test_chat_keys.py:154`. Actual: ____ (Part 8).

INT-T-R2-01 valid: start → RUNNING → chunks → terminal; progress rows; reattach replays missed (test_generations.py:207). -02 invalid: unknown conversation → 404; bad body → 422. -03 auth: other user's conversation → 404; anonymous → 401. -04 timeout: adapter stall → FAILED + partial. -05 unavailable: provider down → FAILED, single retry pre-bytes only. -06 stream-interrupt: RST mid-stream → StreamInterrupted → FAILED (test_generations.py:266). -07 cancel: cancel flag → CANCELLED partial (test_generations.py:157). -08 duplicate: double start → 409; concurrent → single winner (test_generations.py:241). -09 retry: transient pre-bytes → success; post-bytes never. -10 deadline: gateway deadline → 504 mapped. -11 error-normalization: provider classes → taxonomy envelope.

### R3 compaction via summarize seam (conversation → POST /compact → S4 /summarize → new root)

Covered REQs: FUN-GEN-005, INT-SVC-006. Category: INT. Evidence base: `test_compaction.py:174`; `test_compaction_gaps.py:166,381,406`; `test_cross_branch_compact.py:706`; `test_cross_share_usage.py:470`. Actual: ____ (Part 8).

INT-T-R3-01 valid: long thread → 202 → new root; tree/path reflect (test_compaction.py:174). -02 invalid: below threshold → 422; unknown window → 422; foreign → 404. -03 auth: stranger → 404. -04 timeout/unavailable: S4 502 → caller 502 + single retry, no silent truncation (test_compaction_gaps.py:166). -05 duplicate/race: auto vs manual → compacts exactly once (test_compaction_gaps.py:406; test_cross_branch_compact.py:706). -06 cancel: send during compact → uncompacted context path. -07 error-normalization: summarizer failure → FAILED summary run, usage tracked in metadata only (test_cross_share_usage.py:470).

### R4 guardrail seam (Rust pre/post → S4 guardrail-eval; policy enforcement in pipeline)

Covered REQs: FUN-GTW-006, INT-SVC-005. Category: INT/SEC. Evidence base: `test_guardrails_engines.py:87,109`; `rust differential.rs:174`; `test_external_gateway_guardrails.py:48`. Actual: ____ (Part 8).

INT-T-R4-01 valid: pre allow → pipeline proceeds; trigger rows on match (test_guardrails_engines.py:109). -02 invalid: bad policy view → 422, caller fails closed (NEW). -03 auth: seam without SVC identity → 401. -04 timeout: S4 slow → fail-closed block + `bridge_timeout` row (test_guardrails_engines.py:87). -05 unavailable: bridge down → fail-CLOSED, deterministic still enforced (enforcement.py:361). -06 error-normalization: evaluator exception → failure_kind recorded, fallback per policy.

### R5 KB ingest orchestration (upload → validate → extract(ocr/native) → chunk → embd → Qdrant → retrieve/RAG cite)

Covered REQs: FUN-KB-002/003/005, INT-KB-001, INT-SDC-001/004/009. Category: INT. Evidence base: `test_rag_local_pipeline.py:247`; `test_rag_local_verify.py:234`; `test_kb_timeouts.py:23`; `test_kb_phase4.py:359`; `test_live_sec_reliability_org.py:350`; LIVE-ONLY `test_live_bge_rag.py:190`. Actual: ____ (Part 8).

INT-T-R5-01 valid: fixture pdf → 201 job → indexed → retrieve cites (test_rag_local_pipeline.py:247; test_rag_local_verify.py:234). -02 invalid: bad mime → 422; oversize → 413; empty → 422. -03 auth: foreign KB → 404; unauthenticated → 401. -04 timeout: embd stall → job FAILED + bounded retry (test_kb_timeouts.py:23). -05 unavailable: ocr down → scanned pdf FAILED fail-closed; sidecar down → RAG keyword-fallback, chat continues. -06 malformed: corrupt pdf → FAILED never indexed (test_ocr_p05_live.py:264). -07 cancel: job cancel → terminal, no orphans. -08 duplicate: same idempotency key → same job replay (test_kb_phase4.py:359; test_live_sec_reliability_org.py:350). -09 retry: transient sidecar 503 → bounded resume at stage. -10 deadline: retrieve-test probe timeout → 502 path (test_kb_p4w_retrieve_ingest.py:108). -11 error-normalization: each stage failure → typed job error + audit. -12 LIVE-ONLY: BGE/live RAG + migration roundtrip (test_live_bge_rag.py:190).

### R6 agent run loop (invoke → executor → tools/MCP (credential broker, DNS-pinned egress) → approvals → gateway model call → terminal)

Covered REQs: FUN-AGT-003/004/005/006/007/008, INT-MCP-001/002. Category: INT/SEC. Evidence base: `test_agent_runs_p5b.py:175,238,305,323,341`; `test_agents_phase5.py:168`; `test_tools_p5c.py:128,153`; `test_live_sec_reliability_org.py:305`; `test_evals_worker_p1.py:140`. Actual: ____ (Part 8).

INT-T-R6-01 valid: invoke → steps → tool calls → finish SUCCEEDED; attribution complete (test_agent_runs_p5b.py:323). -02 invalid: bad invoke body → 422; unbound tool → 422. -03 auth: ungranted invoke → 403; run reads scoped (test_agents_phase5.py:168). -04 timeout: step past `max_duration_s=300` → stop; tool stall → 502, run continues/fails per policy. -05 unavailable: tool server down → 502, parked or failed per binding. -06 malformed: schema-fail args → 422, no side effects (test_tools_p5c.py:153). -07 stream-interrupt: gateway stream RST mid-run → partial steps persisted, run FAILED. -08 cancel: cancel mid-run → CANCELLED; recover reaps orphans. -09 duplicate: same invoke idem key → same run (test_live_sec_reliability_org.py:305). -10 retry: worker blowup → whole-run retry then fail (test_evals_worker_p1.py:140). -11 deadline: model call deadline → capped, `_over_cost` stop. -12 error-normalization: caps/cost/grant stops → typed terminal codes (`max_tool_calls`, `max_cost_usd`).

## Report (this file)

1. Path cases: **~40** (P1–P12 × variants) + R-flows **~60 with sub-bullets** ≈ 110 executable checks; 52 table rows.
2. Every variant family covered per path where applicable: valid/invalid/auth/timeout/unavailable/malformed/stream-interrupt/cancel/duplicate/retry/deadline/error-normalization.
3. R1–R6 each executable end-to-end with seed → act → assert-money/rows → recover steps.
4. LIVE-ONLY: INT-T-R1-12, INT-T-R5-12 (+ MCP live slice in P-paths); cost-capped, read-mostly, never destructive.
5. New Part 8 needs: INT-T-103/112/123 (seam outage/latency), INT-T-143 (bad policy view), INT-T-192 (scheduler isolation).
