# Final Migration Report — ToLLma Microservice Decomposition + Selective Rust Migration

## 1. Original architecture
Single Python 3.12 FastAPI monolith (~330 files, 45 routers, ~40 model files, 14-migration chain): session gateway + public `/v1` planes converging on one `UnifiedRequest` pipeline (translators → resolution → key-policy/limits → adapters → costing → dual ledgers), 5 hand-rolled `httpx` adapter families, Models.dev-only sync, Valkey reservations, Qdrant-only vectors, APScheduler jobs, custom bounded agent loop (no LangGraph).

## 2. Final architecture
Three Python deployables + one Rust gateway + three unchanged sidecars: `gateway-py` (19 paths), `runtime-py` (`/internal/v1/invoke`, `/probe`), `platform-py` (348 paths incl. 12 internal routes; hosts logical S3+S4), Rust `s1-gateway` (ports, not clients) shadowing Python S1, sidecars `embd`/`ocr`/`laya` untouched. Compose: `gateway-py` 8101, `runtime-py` 8102, `platform-py` 8000; edge/S2/S3/S4/SSE contracts versioned.

## 3. Service responsibilities
S1 edge+metering (Rust port; Python retained): ingress, auth/key gates, reservation protocol, costing, deterministic guardrails, SSE, idempotency/breaker. S2 provider execution (Python, verbatim adapters + credential broker). S3 identity/control (auth, orgs/RBAC, keys, providers mgmt, budgets, compliance). S4 content/intelligence (conversations, KB/RAG, agents/tools, memory, prompts/traces/evals, model repo, ledger writes, outbox).

## 4. Python modules extracted
`apps/{gateway,runtime,platform}_app`, `api/*/internal.py` (7), `services/clients/*`, S2 `wiring/routers/schemas/auth/credentials`, S4 internal endpoints, `services/outbox/*`, boundary tests (`s1_boundary`, `s2_contract`, `s1_outbox`).

## 5. Rust modules migrated
`config/ctx/error/store/breaker/idempotency/limits/costing/guardrails/providers/sse/s2/service_auth/routes/live/translate` — ingress, reservations, costing, deterministic policy, streaming, dedup. Adapters, AI evaluators, agents, RAG, CRUD deliberately NOT ported.

## 6. Preserved in Python
Adapters/translators/dispatch, Bedrock/Vertex auth, Laya/LLM/moderation/JEV evaluators, OCR/embeddings, KB/agents/tools/memory, control-plane CRUD, jobs, sidecars, frontend (untouched).

## 7. Communication
Edge REST+SSE (unchanged wire); internal HTTP streaming S1→S2; versioned REST unary S1→S3/S4 (X-Request-ID, X-Deadline-Ms, service identity); PG outbox → Valkey Streams (async); Qdrant via S4; providers via httpx/boto3.

## 8. Database
Shared Postgres 17, schema-per-convention; one linear head `1cc5e1d21232`; one additive table (`outbox_events`); zero destructive DDL; ledger-append per owner + settle/refund once-semantics; Valkey prefixes owned per service.

## 9. Security
Gates unchanged (404-oracle matrices intact); service-token internal auth; ADR-11 broker (60s single-use refs, purpose-only audit); B-series fixes (no confused-deputy cache, verbatim 403s, fail-closed ledger); secrets never logged.

## 10. Testing
Backend final: 2132 passed / 2 env reds (laya DNS, bare-`python`) / 68 skipped / 0 errors. New suites 59/59. Security 183/183. Rust 85/85 + clippy/fmt/audit. Contract fixtures 10/10. Failure injection green (S2-down→502 zero-write, Valkey polarity, duplicates deduped, cancel exactly-once). Load/throughput: NOT run (no live providers) — Rust perf UNPROVEN.

## 11. Parity (`org` 54956e3 → `rust-dev`)
Feature 37/37 (5 staged deltas recorded); tests: 181→181+59+85, zero weakened (only migration-intended head-pin update); APIs: 0 removed/changed, 13 additive internal; DB: additive-only; security: improved (broker + fail-closed proofs).

## 12. Git
`rust-dev` from `org` baseline; `org` untouched (verified `git log -1 org` = 54956e3); all work on `rust-dev`, unpushed; logical-unit commits (audit → baseline → contracts → decomposition → outbox/compose → broker → gate → comparison → rust).

## 13. Run the final application
Standard monolith (unchanged): `docker compose -p tollms -f docker-compose.yml up -d` (app at :3100/:8100 per deployment env). Decomposed (cutover, requires INTERNAL_SERVICE_TOKEN + SERVICE_JWT_SECRET + SPEND_SNAPSHOT_URL): `up -d gateway-python-legacy provider-runtime platform-workspace postgres valkey`; Rust: `cargo run --locked -p gateway` (traffic cutover NOT executed — shadow first per stage-2 report).

## 14. Rollback
Every phase: Python S1 edge serves traffic (flag/compose), S2 same-process fallbacks (`STAGE1-SEAM`), direct-SQL ledger flag, single image recombine; no data migration in any phase (schemas additive). Rust rollback = route traffic back; no ledger divergence (fail-closed + idempotent appends).

## 15. Known limitations / risks
No live-provider traffic yet (keys absent); relay undeployed (staging, no loss); `policies()` empty until S4 wiring; capability gates staged; HTTP redeem route staged; probe cache 200/502 note; midnight analytics flake (pre-existing); chrono advisory (no fix); OneOps coexistence: tollms infra on 5433/6380 after incident — record in compose override if permanent.

## 16. Requirement tracker
GIT/AUD/INFRA VERIFIED; S1-01..S1-09 IMPLEMENTED/VERIFIED (gate PASS); S2-01..S2-04 IMPLEMENTED; FINAL-01 PASS (zero NEW), FINAL-02 DONE (6 reports), FINAL-03 this document. Cutover (S2-03 traffic) intentionally unexecuted — procedure documented.
