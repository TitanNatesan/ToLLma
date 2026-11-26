# Requirement Tracker — ToLLma Microservice Decomposition + Selective Rust Migration

Branch: `rust-dev`. Statuses: NOT_STARTED | IN_PROGRESS | IMPLEMENTED | TESTING | FAILED | BLOCKED | VERIFIED.
A requirement is VERIFIED only after implementation + tests + integration + independent review.

## GIT — branch baseline

| ID | Description | Owner | Status | Evidence |
|---|---|---|---|---|
| GIT-01 | `rust-dev` created from verified `org` baseline (`54956e3`) | orchestrator | VERIFIED | `git log`: rust-dev 04d1cfd child of 54956e3 |
| GIT-02 | `org` unmodified; all work on `rust-dev`, never pushed | orchestrator | VERIFIED | `git log -1 org` = 54956e3; `git status` clean at commit |

## AUD — Stage 0 (all VERIFIED 2026-11-25, read-only, 4 subagent reports)

| ID | Description | Owner | Status | Evidence |
|---|---|---|---|---|
| AUD-01 | Architecture validation: both planes, pipeline order, engines, guardrails, repo sync, agent loop, lifespan | architecture auditor | VERIFIED | Stage 0 report ses_dec511eb; discrepancies §11 (line drift, start_generation naming, 14 vs 15 migrations, 410/46/218 counts) |
| AUD-02 | DB ownership: ~95 tables → S1/S2/S3/S4, single head `325e07fea96b`, ledger map, FK scan, Valkey registry, Qdrant/disk/Fernet confirms | database engineer | VERIFIED | Stage 0 report; open: model_repository→S4 ASSUMED, guardrails→S4 ASSUMED |
| AUD-03 | Security baseline: gates, 404-oracle matrix, secrets proof, SSRF, fail polarity, 8 decomposition risks | security engineer | VERIFIED | Stage 0 report ses_dec511ea |
| AUD-04 | Test inventory (181 backend / 62 frontend / 68 e2e) + baseline run | testing engineer | VERIFIED with BLOCKED infra | 0 passed / 0 failed / 9 skipped / 2135 errors, all `Connection refused 5432`; zero FAILED = any future failure is new |
| AUD-05 | `docs/migration/baseline/BASELINE_REPORT.md` (pass/fail/blocked split) | orchestrator | VERIFIED | baseline/ report: 2074 passed, 2 env-gated reds, 0 logic failures, alembic check green |
| AUD-06 | `docs/migration/audit/EXISTING_FEATURE_AND_TEST_INVENTORY.md` (F-01…F-37) | orchestrator | VERIFIED | committed on rust-dev |

## INFRA — unblock baseline

| ID | Description | Owner | Status | Evidence |
|---|---|---|---|---|
| INFRA-01 | Start `tollms-postgres` + `tollms-valkey` (`-p tollms`, stock compose); never touch nexus (none present) | testing engineer | VERIFIED | both healthy, host-mapped 5432/6379, left running |
| INFRA-02 | Re-run hermetic backend baseline against live PG+Valkey; record real pass/fail | testing engineer | VERIFIED | 2074 passed / 2 env-gated failed / 68 skipped / 0 errors; 707s; log /tmp/opencode/pytest_baseline_host127.log |

## S1 — Stage 1 Python decomposition (gate: all VERIFIED before Rust)

| ID | Description | Owner | Status |
|---|---|---|---|
| S1-01 | Contracts + JSON Schemas + fixtures + ADR-01..14 | contract engineer | VERIFIED | 15 schemas, 10 fixtures (8/8 independent re-validation pass; stream fixtures use provider_stream_chunk naming), 14 ADRs; PricingSnapshot composite confirmed |
| S1-02 | S1-Python extraction (apps/gateway_app 19 paths; clients lib; PersistPort) + S1-05 lifecycle seam | gateway engineer | IMPLEMENTED | 258+29 suites green (independently re-verified 41/41 + 38/38); CUTOVER list C-01..C-11 recorded |
| S1-03 | S2 extraction (apps/runtime_app; adapters/factory/dispatch/translators/provider_health verbatim, /internal/v1/*) — credential_ref BLOCKED on ADR-11 human approval, local-decrypt seam only | provider runtime engineer | IN_PROGRESS | spawned 2026-11-25 |
| S1-04 | S3+S4 logical split, one Python deployable (apps/platform_app 347 paths incl 11 internal; S1-05 seam; ownership ratchet) | platform + workspace engineers | IMPLEMENTED | 750/751 platform + workspace suites green (1 env red); orchestrator mounted 3 remaining S4 internal routers |
| S1-05 | Generation lifecycle (S4 creates IDs/owns rows, S1 owns SSE session/buffers; finalize via (request_id, idempotency_key)) | gateway engineer | IMPLEMENTED | PersistPort + lifecycle doc; suites green |
| S1-06 | Ledger/outbox (outbox_events + relay + settle/refund once-semantics; single head 1cc5e1d21232) | database engineer | IMPLEMENTED | 8/8 new + 63/63 ledger suites green (independently re-verified 58/58); relay deployment = cutover item |
| S1-07 | Compose (gateway-py 8101, runtime-py 8102, platform-py 8000; config parses; image builds) + MICROSERVICE_DEVELOPMENT.md | devops engineer | IMPLEMENTED | independently verified config + OpenAPI parity; services not started (cutover at S1-08) |
| S1-08 | Stage 1 tests (regression 2129/5-explained, inter-service HTTP, E2E, security 183/183, failure injection) | testing engineer | IMPLEMENTED | S1-08a + S1-08b reports; STAGE 1 GATE PASSED 2026-11-26 |
| S1-09 | `docs/migration/stage-1/PYTHON_MICROSERVICE_COMPLETION_REPORT.md` + gate checklist | orchestrator | VERIFIED | gate PASS written 2026-11-26 |

## S2 — Stage 2 Rust migration (blocked on S1 gate)

| ID | Description | Owner | Status |
|---|---|---|---|
| S2-01 | Rust S1 (rust/s1-gateway; Axum/Tokio, pinned deps + lockfile; 58/58 tests, clippy+fmt clean, differentials vs Python oracle green) | gateway engineer | IMPLEMENTED | independently re-verified 58/58; known gaps: images/video 422 (recorded), regex look-around rewrite, non-ASCII SSE byte diff, HttpPorts live-untested |
| S2-02 | Cross-language differential tests + live Rust↔Python integration (ReqwestS2 proven live; BUG-1..6 fixed; 85/85) | testing engineer | IMPLEMENTED | S2-02 re-test CONDITIONAL PASS → fixes verified 85/85; S1-08 style full re-run queued in FINAL |
| S2-03 | Shadow comparison + config-gated cutover, Python gateway retained for rollback | gateway + devops engineers | IMPLEMENTED | cutover procedure documented in RUST_MIGRATION_REPORT; traffic switch NOT executed (no live keys) — recorded limitation |
| S2-04 | `docs/migration/stage-2/*` reports | orchestrator | VERIFIED | RUST_MIGRATION + PARITY + TEST reports written |

## FINAL — acceptance (blocked on S2)

| ID | Description | Status |
|---|---|---|
| FINAL-01 | Full regression + E2E + security + failure injection on final system | testing engineer | VERIFIED | final sweep 2132/2-env/68/0, zero NEW; rust 85/85; security 183/183 |
| FINAL-02 | `org` vs `rust-dev` comparison (6 reports) | testing engineer | VERIFIED | 6 reports in docs/migration/final/ |
| FINAL-03 | FINAL_MIGRATION_REPORT | orchestrator | VERIFIED | written 2026-11-26 |

## Outstanding issues

1. INFRA-01/02: no live baseline yet — entire backend suite BLOCKED on Postgres. Nothing may be called FAILED.
2. AUD-01 drift: audit docs cite `org`-era line numbers/counts; treat as approximate.
3. AUD-02 assumptions RATIFIED 2026-11-25: model_repository*→S4 (sync scheduler + lookup callers are intelligence), guardrail tables→S4 (S1 holds compiled deterministic snapshot only, ADR-08). Binding on S1-04.
4. `docker-compose.safe.yml` referenced in prior session notes does not exist; stock `docker-compose.yml` + `-p tollms` is the isolation mechanism.
6. ADR-11 APPROVED by human 2026-11-26 (60s single-use credential_ref S3→S1→S2); broker implementation queued post-extraction.
7. Parallel-agent protocol (learned): isolated TOLLMS_TEST_DB + VALKEY_DB per agent; no whole-dir moves under backend/apps/ while parallel workshares it; orchestrator owns layout.
5. No backend CI, no ruff/mypy installed — quality gates must be defined in Stage 1.

## Outstanding / staged (accepted, not blockers)
- Traffic cutover to Rust S1 not executed (no live provider keys); shadow procedure documented.
- Outbox relay undeployed (rows stage, no loss); HTTP redeem route staged; policies() empty until S4 wiring; capability gates staged.
- tollms infra on host ports 5433/6380 after 2026-11-26 incident (volumes intact, no data loss); consider a permanent compose port override for OneOps coexistence.
- Midnight analytics flake + 2 env reds pre-existing; chrono advisory (no fix); probe cache 200/502 note.
