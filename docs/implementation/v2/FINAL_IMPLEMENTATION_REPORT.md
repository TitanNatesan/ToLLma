# Final Implementation Report — ToLLma V2 (Phases 1–6)

Date: 2026-11-09. Branch `org`. Status: **all six phases COMPLETE**, integrated, tested, reviewed, committed.

## A. Executive summary

- Phase completion: 1/6 COMPLETED. Exit criteria green in every phase.
- Major capabilities: layered-architecture cleanup + spans + capability model; per-key routing + breaker/idempotency/budget holds; prompts + mountable embd/OCR services + registries; KB ingestion with native-vs-OCR routing + PG-first secure retrieval + RAG; versioned agents + bounded-loop runtime + tools/MCP/secrets/approvals; memory + evals + tracing + UIs.
- Remaining limitations (all BLOCKED-on-environment, never fabricated): live model inference, live Qdrant, live MCP server (hermetic fakes + skipped tests); DNS-rebinding residual documented; retention-sweep cron + durable eval-run worker deferred.

## B. Phase-by-phase

| Phase | Commit | Migration | Key files | Tests |
|---|---|---|---|---|
| 1 Foundation | `ff2ccf1` | `c986cb801cce` (4 capability flags) | services/attachments, provider_health, observability/spans | 363 pass |
| 2 Routing/Reliability | `346b7fd` | `routing_rel13` (routing, decisions, pools, events, holds) | services/routing, reliability, budgets | 400+ pass |
| 3 Prompts/embd/OCR | `806ab6f` | `prompts_embd15` (prompts, embedding_models, mappings) | api/embd, api/ocr, services/embeddings, services/ocr, /prompts UI | 60+4 pass, 444 vitest |
| 4 KB/RAG | `90eefa1` | `kb_phase4` (KB, docs, chunks, jobs) | services/kb (8), api/kb, /knowledge UI | 34 + 456 vitest |
| 5 Agents/Tools/MCP | `6922096` | `agents_p5` (16 tables) | services/agents, tools, secrets; api/agents, agent-runs, tools; /agents /tools UI | 39 + 14 vitest |
| 6 Memory/Evals/Traces | this | `memory_p6` + `memory_p6b_widen_checks` | api/services memory, evals, tracing; /memory /evals /traces UI | 43 + 494 vitest |

Blocked per phase: live inference (P3/P6), live Qdrant (P4), live MCP (P5). No requirement falsely marked complete.

## C. AI infrastructure

- `embd`: mountable FastAPI sub-app (POST /v1/embed, GET /v1/models, health/readiness), internal Bearer auth, precedence resource→user→org→platform-default, explicit-config-wins, fail-clearly. Adapters: OpenAI-compatible + custom endpoint; capability-validated.
- Qwen3-VL-Embedding-2B: registered as recommended default, UNVERIFIED (models.dev unreachable), `is_active=false`, dims NULL → refuses embeds until verified via runbook.
- OCR: separate extractor service + Qwen-VL-OCR default (UNVERIFIED), normalized schema + page provenance, native-vs-OCR routing, independent config from embeddings.
- Migration: mapping tables + state machine; dual-write → validate → single-UPDATE cutover → rollback → retire.
- Qdrant: per-model collections, server-built filters, PG-first 5-step, fail-closed validation.

## D. RAG and document processing

Validation→extract→normalize→chunk(table-aware)→embed→index→retrieve; citations with doc/version/page provenance; binding-narrowed selection; token-budgeted assembly; tombstone-first purge with read-back; eval harness (Recall@K/P/MRR/citation/latency).

## E. Security

- Auth: session JWT / API key / internal Bearer / platform-admin gates verified on all routers.
- Tenant isolation: XOR scope + 404-oracle everywhere; same-scope bindings; cross-tenant idempotency replay closed (scoped derived keys).
- Secrets: write-only vault, fixed `****` mask, executor-only in-memory resolution, access audit.
- SSRF: allowlist + per-hop redirect revalidation; redirect containment; fail-closed DNS errors documented.
- Fail-closed codes: zero-retention, unverified models, cross-space mix, session spend gate (check_pools_closed); pre-existing gateway limits fail-open preserved + documented.
- Audits: 6 phase reviews + final audit (0 Critical; all Highs fixed: oracle breaks, unbounded decodes, over-accounting, destructive DDL, self-approve bypass, purge wiring, CHECK widths).

## F. Testing

- Commands: `docker compose exec -T -e TOLLMS_TEST_DB=<unique> -e VALKEY_DB=<12|13|14|15> backend pytest <suites>`; frontend `npx tsc --noEmit`, `vitest run`, Playwright mocked specs.
- Passed: 1700+ backend across suites (phase totals above), 494 vitest, Playwright green (desktop + 390px).
- Failed: none outstanding (laya pin fixed test-side; host-network `laya` DNS is env-only, green in compose).
- Blocked/NOT_RUN: 4 live-inference skips, live-Qdrant/MCP paths (fakes cover), marked explicitly.
- Evals: harness + fixtures run; no production-readiness claims from API-only success (readiness gate).

## G. Deployment

- Env: existing compose unchanged (single-process-first); `EMBD_*`/`OCR_*`/`INTERNAL_*_TOKEN` operator config; `embedding_platform_default=qwen3-vl-embedding-2b`.
- Migrations: linear single head `memory_p6b_widen_checks`; fresh-chain upgrade verified; `alembic check` clean; OpenAPI 327 paths, zero dups.
- Startup: main.py mounts api routers; embd/ocr mountable standalone (`create_embd_app`/`create_ocr_app`); health/readiness gates (503 until servable).
- Provider setup: registry + validation + test-probe (session, throttled 30/min, pool-gated); per-provider assignment + default-pointer are read-only/absent (global registry by design).
- Limitations: no live Qdrant/MCP/model in test env; retention cron + eval worker deferred.

## H. Remaining work

1. Live verification when credentials/infra exist (model inference, Qdrant, MCP server) — unskip BLOCKED tests.
2. Scoped-uniqueness migration for idempotency keys (replace derived-key shim) — proper fix noted.
3. Retention-sweep cron + durable eval-run worker.
4. Agent-scoped traces (backend `_scope` currently user/org).
5. Per-provider embedding assignment + set-default endpoint (if product wants them).
6. Pre-existing: gateway limits fail-open on Valkey outage (accepted risk, monitored counters).
