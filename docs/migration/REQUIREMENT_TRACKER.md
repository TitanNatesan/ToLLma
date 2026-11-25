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
| S1-01 | Contracts: UnifiedProviderRequest, StreamChunk, KeyContext, ModelEntry, PricingSnapshot, BudgetReservation/Settlement/Refund, GuardrailVerdict, LedgerAppend, Generation*, UsageRecord, RequestContext (+ X-Request-ID/X-Deadline-Ms) | contract engineer | IN_PROGRESS | spawned 2026-11-25 |
| S1-02 | S1-Python extraction: ingress, UnifiedRequest orchestration, limits, key-policy, costing, deterministic guardrails, streaming lifecycle, breaker/health | python extraction engineer | NOT_STARTED |
| S1-03 | S2 extraction: adapters+factory+dispatch+translators verbatim, `/internal/v1/invoke` + `/probe`, secure credential delivery | provider runtime engineer | NOT_STARTED |
| S1-04 | S3+S4 logical split, one Python deployable: ownership enforced, no cross-service SQL, versioned internal APIs, service auth | platform + workspace engineers | NOT_STARTED |
| S1-05 | Generation lifecycle design (who creates IDs, owns state, buffers, cancel propagation, reattach, restart, exactly-once finalize) | gateway + workspace engineers | NOT_STARTED |
| S1-06 | Ledger/outbox: typed append per owner, idempotent settle/refund, transactional outbox + Valkey Streams | database engineer | NOT_STARTED |
| S1-07 | Compose: gateway-py + runtime-py + platform-workspace-py + postgres + valkey + qdrant + embd + ocr + laya, health/ready each | devops engineer | NOT_STARTED |
| S1-08 | Stage 1 tests: unit + service integration + contracts + E2E flows A–I + security + failure injection | testing engineer | NOT_STARTED |
| S1-09 | `docs/migration/stage-1/PYTHON_MICROSERVICE_COMPLETION_REPORT.md` + gate checklist | orchestrator | NOT_STARTED |

## S2 — Stage 2 Rust migration (blocked on S1 gate)

| ID | Description | Owner | Status |
|---|---|---|---|
| S2-01 | Rust S1: ingress, limits, policy, deterministic guardrails, costing (rust_decimal), orchestration, streaming | gateway engineer | NOT_STARTED (blocked: S1 gate) |
| S2-02 | Cross-language differential tests (fixtures vs Python behavior) | testing engineer | NOT_STARTED |
| S2-03 | Shadow comparison + config-gated cutover, Python gateway retained for rollback | gateway + devops engineers | NOT_STARTED |
| S2-04 | `docs/migration/stage-2/*` reports | orchestrator | NOT_STARTED |

## FINAL — acceptance (blocked on S2)

| ID | Description | Status |
|---|---|---|
| FINAL-01 | Full regression + E2E + security + failure injection on final system | NOT_STARTED |
| FINAL-02 | `org` vs `rust-dev` comparison (6 reports) | NOT_STARTED |
| FINAL-03 | FINAL_MIGRATION_REPORT (26-section per master prompt §26) | NOT_STARTED |

## Outstanding issues

1. INFRA-01/02: no live baseline yet — entire backend suite BLOCKED on Postgres. Nothing may be called FAILED.
2. AUD-01 drift: audit docs cite `org`-era line numbers/counts; treat as approximate.
3. AUD-02 assumptions RATIFIED 2026-11-25: model_repository*→S4 (sync scheduler + lookup callers are intelligence), guardrail tables→S4 (S1 holds compiled deterministic snapshot only, ADR-08). Binding on S1-04.
4. `docker-compose.safe.yml` referenced in prior session notes does not exist; stock `docker-compose.yml` + `-p tollms` is the isolation mechanism.
5. No backend CI, no ruff/mypy installed — quality gates must be defined in Stage 1.
