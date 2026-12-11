# FINAL PRODUCTION READINESS REPORT

Mission: complete production architecture transformation, microservices migration,
codebase cleanup and autonomous requirement completion.
Branch: `rust-dev`. Date: 2026-12-09. Orchestrated, delegate-with-gates.
All work is UNCOMMITTED (no commit/push authorized).

---

## 1. Initial architecture

A polyglot AI gateway on Docker Compose: a Python monolith (`tollms.main`) plus a
staged split into three Python deployables (`gateway-python-legacy`,
`provider-runtime`, `platform-workspace`), five sidecars (`embd`, `tei`, `ocr`,
`laya`, `qdrant`) and `postgres`/`valkey`. A Rust Axum gateway (`rust/gateway`)
existed as a compiling shadow with no image, no compose service and no traffic.
One shared Postgres schema, one linear Alembic chain. Documented detail:
`docs/architecture/FINAL_CODEBASE_ARCHITECTURE_AUDIT.md` §1-3.

## 2. Final architecture

Unchanged service boundaries, hardened and better evidenced (strangler pattern):

```
browser -> Next.js (host dev/server) -> gateway-python-legacy (:8101, serving edge)
                                     -> provider-runtime (:8102, invoke/probe)
                                     -> platform-workspace (:8000, control + content)
gateway-rs (Rust, SHADOW :8103, profile "rust-gateway") -> same internal APIs
sidecars: embd(+tei text engine), ocr, laya; data: postgres, valkey, qdrant
rollback-only: monolith backend + compose frontend (profile "monolith")
```

Decisions are the confirmed ADR set (`docs/migration/architecture/ADR/`), not
re-made here. Target and rationale: `docs/architecture/TOLLMA_TARGET_ARCHITECTURE.md`.

## 3. Service inventory

| Service | Technology | Status |
|---|---|---|
| gateway-python-legacy | Python/FastAPI (S1 edge) | serving; Rust replacement in shadow |
| gateway-rs | Rust/Axum | shadow only, profile-gated, never served traffic |
| provider-runtime | Python/FastAPI (S2) | serving invoke/probe |
| platform-workspace | Python/FastAPI (S3+S4) | serving; owns schedulers, internal seams |
| embd (+tei) | Python + TEI CPU | serving embeddings; TEI digest-pinned |
| ocr | Python + PaddleOCR | serving; threads=2 |
| laya | Python + laya model | serving guardrail evaluator |
| postgres / valkey / qdrant | infra | serving |
| migrate | one-shot Alembic | head `db12_index_debt_close` |
| backend / frontend | monolith | profile-gated rollback only |

Justification per service and explicit not-split rationale (S3+S4 together, one
Postgres, sidecars, no K8s/NATS/Kafka/Triton): `TOLLMA_TARGET_ARCHITECTURE.md` §4.

## 4. Technology stack

Python 3.12, FastAPI, SQLAlchemy 2.x, Alembic, PostgreSQL 17, Valkey 8, Qdrant
v1.12.4, Next.js 16 (App Router), React 19, TanStack Query v5, Zustand 5,
Rust (Axum/Tokio, locked deps), TEI cpu-1.10.1 (digest-pinned), PaddleOCR 3.7.0.

## 5. Service responsibilities

Recorded with a 17-capability matrix in `docs/architecture/SERVICE_OWNERSHIP.md`.
Single authoritative implementation per capability, except the classified
duplications below.

## 6. Data ownership

`docs/architecture/DATA_OWNERSHIP.md`: 100 model tables, per-deployable ownership,
cross-domain writers listed, ADR-03 split plan + `SCHEMA_SPLIT_PLAN.md`. Identity
is shared (`users` 59 FKs/50 tables, `organizations` 28 FKs/28 tables). Physical
schema split DEFERRED (see §22).

## 7. Rust Gateway migration results

Ten reviewed batches landed (all `cargo test` + clippy `-D warnings` + fmt clean;
last approved count 172 tests):

1. idempotency claim-first ordering, cache pricing billing, media bytes, 50 ms→50 s
   internal timeout, readiness gating, 503/401 masking.
2. `request_logs` ledger target with contract-shaped rows; video path parity.
3. org spend cap consumption; budget-pool enforcement over `/internal/v1/pool-check`.
4. guardrail pre/post enforcement over `/internal/v1/guardrail-eval`.
5. owner-scoped model resolve; UUID authorization identity; provider-hint mapping.
6. prompt-log append (fail-open, partial/cancelled semantics, failed rows).
7. x-api-key auth, `/v1/me`, `/v1/models` (scoped listing).
8. service-JWT sender (cached mint, redacted), model-list consumption.
9. atomic reservation/counter operations (`GETDEL` pop, `MULTI/EXEC` batched reconciliation, `MGET`, zero-clamp; 179 tests, reviewer APPROVED).

Still open: in-app generation surface (RW-10), prod env config (RW-16),
differential/rollback harness (RW-17), non-atomic residuals. The Rust gateway has
NOT received traffic and is NOT authorized for cutover.

## 8. Python service consolidation

- Internal service auth consolidated onto one canonical verifier; runtime stub
  re-exports it (`backend/apps/runtime_app/auth.py:10`).
- Monolith remains a rollback vehicle; no consolidation executed without cutover.
- provider-runtime still reads the `providers` table directly (BE-09 open).

## 9. Duplicate implementation removal

Classified register in `SERVICE_OWNERSHIP.md`. Removed/consolidated this mission:
runtime auth duplicate; frontend dead components/deps. Still classified open:
two API-key auth implementations, three per-key analytics implementations (one
dead), monolith vs platform app factories, leave-behind delegates (staged).

## 10. Dead-code cleanup

Frontend: 8 dead analytics components, `ProviderSelector`, ai-elements barrel,
5 starter SVGs, 2 unused npm deps, committed Playwright artifacts - all deleted
with zero-reference proofs; lockfile regenerated (reviewed APPROVED).
Backend dead/test-only modules are identified (kb rag/eval, eval embedding/OCR
engines, api_logs.key_analytics, two shims) but NOT deleted (removal needs
tester-owned test retargeting; tracked as BE-08).

## 11. Database changes

- New head `db12_index_debt_close` (20 revisions): 31 indexes created (29 missing
  FK supports incl. 2 partial-index-only cases, plus `security_audit.actor_org_id`
  and `actor_key_id`), 1 redundant `key_routing_configs` index dropped after proof.
- Catalog re-query after upgrade: 0 unindexed FKs. Round-trip upgrade/downgrade
  verified; `alembic check` clean; models metadata parity.
- Lock risk documented (plain CREATE INDEX under the transactional env.py).
- Schema-per-service: analyzed, planned, DEFERRED (§22).

## 12. Inter-service communication

`docs/quality/performance/MICROSERVICE_PERFORMANCE_REPORT.md`: code-derived call
matrix + measured p50/p95 on read-only seams. Top cost (per-call HTTP client) was
FIXED in the Python transport (shared per-loop pooled client, one bridge loop;
guardrail-eval p50 21.1→13.4 ms, reviewer APPROVED). Open: model-entry resolved
2-3x per request, serial ledger append, streaming client `timeout=None`.

## 13. Frontend integration

No obsolete internal service names in `src/`. Verified: cross-user query-cache
clearing on identity change, root error boundaries, all 27 route segments have
error/loading boundaries, render-perf fixes (selectors, markdown memo, hoisted
key-model query), shared public-path module with a consistent cookie rule,
ES2021 target, `/trust/security` public with an auth-gated registry card.
Open: token in localStorage (FE-02), no CSRF token (BE-17), list virtualization,
DOM tests, stale e2e spec (FE-18).

## 14. Security assessment

`docs/quality/SECURITY_ACCEPTANCE_REPORT.md` - **CONDITIONAL**. Verified this
mission: internal service-JWT verification (alg pinned, exp+leeway, no
fall-through, distinct-secrets guard), owner-scoped model resolution with
cross-org 404, Rust secret/text redaction, exactly-once reservation refund,
frontend identity cache clearing, x-api-key indistinguishability. Open:
localStorage token, CSRF posture, single docker network + broad `.env`
injection, internal transport without TLS/mTLS, 120 s service-JWT replay window,
Valkey without `maxmemory`, and owner sign-offs (EX-03).

## 15. Performance results

`docs/quality/performance/FINAL_PERFORMANCE_REPORT.md`. MEASURED: TEI ~8x/4x/15x
vs torch with identical vectors; OCR threads=2 37-49% lower p50; transport
21.1→13.4 ms. UNVERIFIED (session-only evidence): sync seam 24.6→14.4 ms,
repository lookup 159→28 ms. IMPLEMENTED-NOT-MEASURED: money-path batching.

## 16. Load and stress results

`docs/quality/performance/STRESS_TEST_RESULTS.md`: 370 bounded requests,
0 errors/timeouts/non-200 at every level; worst p95 150 ms; saturation at
concurrency 8 (single event loop); flat memory; no held DB connections.
Endurance 120 requests with no upward drift. Not a production load test.

## 17. Test coverage

- Backend pytest: **2930 passed / 98 skipped / 0 failed** (23m08s), alembic clean.
- Rust: **172 passed** at the last approved batch (3j pending), clippy 0, fmt clean.
- Frontend vitest: **66 files / 542 passed**; Playwright 68 specs (not re-run this
  mission - prior evidence only; authed UI testing blocked by EX-05).
- Contract tests: 16 schemas / 11 fixtures green (incl. new pool_check, model_list,
  prompt_log_append).
- Every implemented diff was independently reviewed; CHANGES_REQUIRED verdicts
  were fixed and re-checked (Rust 3d/3e/3f/3h/3i, frontend FE-01/FE-17, workers,
  transport, internal auth).

## 18. Deployment validation

Dev deployment validated: `docker compose config` clean; 10-service stack healthy;
shadow Rust gateway healthy on all 4 health endpoints. Production deployment:
**NOT validated** - no production target exists (EX-06), TLS termination absent,
images are dev-mode for backend/frontend, and `docs/deployment/` documents the
required work. CI pipeline `.github/workflows/ci.yml` written (compose-config,
Rust, frontend, backend jobs); not yet executed on a runner.

## 19. Rollback validation

Rust: rollback = keep `gateway-python-legacy` serving (no cutover has happened).
Monolith: profile-gated rollback documented. Migrations: downgrade round-trip
verified for `db12_index_debt_close`; older downgrades are lossy in documented
cases. No rollback rehearsal under load was performed (RW-17 open).

## 20. Remaining external authorizations

| ID | Authorization | Owner |
|---|---|---|
| EX-01 | Production traffic cutover | Owner |
| EX-02 | Production credential rotation / KEK | Owner |
| EX-03 | Sign-offs SEC-12a/c, M3, i3, m2-media | Owner |
| EX-04 | Broker flip / Rust cutover | Owner |
| EX-05 | Authed UI test credential (`TOLLMA_TEST_PASSWORD`) | User |
| EX-06 | Production deployment target | Owner |

## 21. Accepted risks

Token in localStorage (FE-02); no CSRF token (SameSite-only, BE-17); single
default Docker network with broad `.env` injection (IN-08); internal transport
uses a shared secret without TLS/mTLS; service-JWT replay window ≈120 s; Valkey
lacks `maxmemory` (bounded OOM); Python sync DB sessions inside async handlers
(BE-05); prior accepted risks in `docs/quality/security/ACCEPTED_RISKS.md`.

## 22. Deferred requirements (with justification)

- **DB schema-per-service split** (DB-05/06): ADR-02 split trigger not met, no
  functional gain now, physical move needs a maintenance window; plan at
  `docs/architecture/SCHEMA_SPLIT_PLAN.md`.
- **Eval executor** (BE-04): product semantics undefined (`input_ref`, executing
  model) - owner decision required; stays fail-closed.
- **In-app Rust surface / prod env / cutover harness** (RW-10/16/17): cutover is
  unauthorized; listed with the cutover gates.
- **BE-05 sync-in-async refactor, IN-08 network isolation, IN-09 metrics/tracing,
  FE-02/13/16, DB-07/08**: tracked open in `REQUIREMENT_TRACKER.md` Part 9 with
  priorities; each needs a dedicated lane and, for some, owner decisions.

## 23. Independent reviewer verdict

Across this mission: Rust batches 1-3i APPROVED; backend B1/B2, model-list,
workers (after fixes), internal auth, transport (after fixes), compose hardening,
and frontend lanes APPROVED; final architecture verification
(`FINAL_ARCHITECTURE_VERIFICATION.md`): architecture coherent as a strangler
target with documented exceptions, **cutover not authorized**; security
acceptance CONDITIONAL.

## 24. Final production-readiness decision

**Repository transformation: SUBSTANTIALLY COMPLETE, CONDITIONAL.**
**Production cutover: NO-GO (not authorized).**

The repository is materially cleaner, safer, faster and better evidenced than at
mission start: green full suite, reviewed parity batches, bounded workers,
indexed database, hardened compose, measured performance, and a documented
architecture. It is not production-ready until the external authorizations
(§20), the security acceptance conditions (§14) and the cutover gates are closed.
No commit, push, cutover or irreversible operation was performed.
