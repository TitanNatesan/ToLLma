# Final Architecture Verification

- Date: 2026-12-09 · Branch: `rust-dev` · Lane: final-verification docs (`general`)
- Scope: independent verification of the architecture established by the PR-2026-12-08 production-readiness mission (tracker Part 9, `docs/quality/REQUIREMENT_TRACKER.md:161-281`).
- Method: direct reads of the cited documents only. No shell, no code execution, no writes outside this file in this lane. Every claim carries a `path:line` pointer; **UNKNOWN** marks anything the evidence does not establish.
- Evidence base: `docs/architecture/FINAL_CODEBASE_ARCHITECTURE_AUDIT.md` (current state), `docs/architecture/TOLLMA_TARGET_ARCHITECTURE.md` (target state), `docs/architecture/{SERVICE_OWNERSHIP,DATA_OWNERSHIP,API_CONTRACTS,SCHEMA_SPLIT_PLAN}.md`, `docs/quality/{REQUIREMENT_TRACKER,FINAL_RELEASE_READINESS_REPORT,CUTOVER_CHECKLIST}.md`, `docs/quality/performance/{MICROSERVICE_PERFORMANCE_REPORT,STRESS_TEST_RESULTS}.md`, `docs/architecture/inference/FINAL_INFERENCE_MIGRATION_REPORT.md`.
- Summary verdict: the architecture is **coherent as a strangler target with documented exceptions**; **production cutover is NOT authorized**.

## 1. Verified invariants

### 1.1 One authoritative implementation per capability, or a classified exception

- **S1 edge: two implementations, one serving.** `gateway-python-legacy` is LIVE; the Rust `gateway-rs` is a SHADOW that has never served traffic (`docs/architecture/TOLLMA_TARGET_ARCHITECTURE.md:143-144`; `docs/architecture/FINAL_CODEBASE_ARCHITECTURE_AUDIT.md:20`; `docs/quality/CUTOVER_CHECKLIST.md:3`). The Rust edge has a production image and a profile-gated compose service on loopback `:8103` (`FINAL_CODEBASE_ARCHITECTURE_AUDIT.md:164`).
- **Duplicates are registered, not hidden.** `SERVICE_OWNERSHIP.md:55-159` classifies D-01…D-12: true duplication D-01 (API-key auth), D-02 (analytics, one dead), D-03 (internal-auth stubs), D-08 (inner Qdrant purge), D-09 (OCR routing mirror); compat adapters D-05/D-11/D-12; temporary migration D-04/D-10; unused D-06/D-07; shared library D-08 (outer). Deprecation deadlines are UNKNOWN (`SERVICE_OWNERSHIP.md:163`).
- **Sidecars are authoritative in their own domain.** `embd`(+`tei`), `ocr`, `laya` own compute; the backend keeps thin clients and mirrored routing (`SERVICE_OWNERSHIP.md:48-50`; `FINAL_INFERENCE_MIGRATION_REPORT.md:164-176`).
- **S3+S4 are one deployable by decision, not accident.** The seam is active per request; split only on the ADR-02 trigger (`TOLLMA_TARGET_ARCHITECTURE.md:165`; `SCHEMA_SPLIT_PLAN.md:16-18`).
- **Rate limiting target is Rust S1**; Python keeps generation-path accounting until cutover (`SERVICE_OWNERSHIP.md:42`).

### 1.2 Data ownership model

- One Postgres 17 shared by every service; ownership enforced in the service layer, **not** by RLS, and the single DB role enforces nothing (`FINAL_CODEBASE_ARCHITECTURE_AUDIT.md:120`; `SCHEMA_SPLIT_PLAN.md:24-30,98-99`).
- 100 ORM tables; the readiness report records 101 live tables and the 1-table delta is **UNKNOWN** (`FINAL_CODEBASE_ARCHITECTURE_AUDIT.md:121`; `FINAL_RELEASE_READINESS_REPORT.md:78`).
- Ledger ownership is split and never merged: `api_request_logs` → S3, `request_logs` + `messages` → S4 (`SERVICE_OWNERSHIP.md:44`).
- Target assignment per `ADR-03`: `gateway` 0, `platform` 40, `workspace` 58, identity 2 inside `platform` = 100 (`SCHEMA_SPLIT_PLAN.md:37-44`).
- Qdrant owns vectors, PG keeps the point map; Valkey is shared with key-prefix ownership (`FINAL_CODEBASE_ARCHITECTURE_AUDIT.md:124`).

### 1.3 Layer boundaries

- Layering `api/ → services/ → models/ + db/ + core/` preserved; `core` no longer imports `tollms.services` (PY-04 VERIFIED, `REQUIREMENT_TRACKER.md:102`).
- Four ASGI entrypoints from one backend image: monolith (rollback), Python edge, provider runtime, platform-workspace (`FINAL_CODEBASE_ARCHITECTURE_AUDIT.md:10-17`).
- provider-runtime owns no tables (`DATA_OWNERSHIP.md:27-29`).

### 1.4 API contracts (public edge + internal seams)

- Two families: external `/v1/*` + `/api/v1/*`, internal `/internal/v1/*` REST+JSON, path-versioned, additive-only (`API_CONTRACTS.md:8-13,143-149`).
- Wire headers: `X-Request-ID`, `X-Deadline-Ms`, `X-Service-Name/Version`; deadline clamped per hop (`API_CONTRACTS.md:160-174`).
- Seven `/internal/v1` seams in platform-workspace plus invoke/probe in provider-runtime (`FINAL_CODEBASE_ARCHITECTURE_AUDIT.md:130-131`; `API_CONTRACTS.md:50-77`).
- Rust/Python edge parity is **partial**: 4 functional Rust routes vs Python's 8 public + 6 in-app routes; Rust lacks in-app stream/reattach/cancel/status, `x-api-key`, media generation (422 stubs) (`API_CONTRACTS.md:15-49`; RW-10 NOT_STARTED, `REQUIREMENT_TRACKER.md:188`).
- Contract gaps: endpoints without a schema (`credential-mint`, `credential/redeem`, `spend-snapshot`, `provider-entry`, `summarize`, `probe`), no index file (`API_CONTRACTS.md:186-207`).

### 1.5 Auth planes

- **Session plane**: JWT/cookie for the in-app surface (S3 platform) (`FINAL_CODEBASE_ARCHITECTURE_AUDIT.md:140`).
- **API-key plane**: SHA-256 lookup with 30 s context cache and tombstones (`FINAL_CODEBASE_ARCHITECTURE_AUDIT.md:140`).
- **Internal service identity**: `INTERNAL_SERVICE_TOKEN` or an HS256 service JWT minted by the Rust edge; Python verifies fail-closed (unset ⇒ 503, invalid ⇒ 401); Rust refuses to boot without `SERVICE_JWT_SECRET` (`FINAL_CODEBASE_ARCHITECTURE_AUDIT.md:141`; RW-18, `REQUIREMENT_TRACKER.md:196`). The shared static token remains real auth and no mTLS identity exists (BE-11 NOT_STARTED, `REQUIREMENT_TRACKER.md:209`).

### 1.6 Failure polarity

- Preserved per `ADR-13`, never relaxed during a split (`TOLLMA_TARGET_ARCHITECTURE.md:14`).
- Money is fail-closed (spend-snapshot raise, ledger 503+refund, row-locked settle/refund); reservation, idempotency and guardrails are fail-OPEN by design with Postgres-cap backstop and ledger truth (`FINAL_RELEASE_READINESS_REPORT.md:65-67`; DUP-02 owner-approved, `CUTOVER_CHECKLIST.md:37`).
- Rust parity of polarity is evidenced by review (`FINAL_RELEASE_READINESS_REPORT.md:90-91`); `bridge_fail_closed` is unreachable while `policies()` is empty (RW-01 residual, `REQUIREMENT_TRACKER.md:178`).

### 1.7 No duplicate authoritative gateways claim

- **Honest status**: there are two S1 codebases (`gateway-python-legacy`, `rust/gateway`), one live and one shadow. "One authoritative gateway" holds for **served traffic**, not for code inventory (`TOLLMA_TARGET_ARCHITECTURE.md:143-144`; `SERVICE_OWNERSHIP.md:125-128`). The Rust edge's data path has never carried traffic and its performance is UNMEASURED (`STRESS_TEST_RESULTS.md:175`).

## 2. Requirements verified this mission (tracker Part 9)

| ID group | Status | Evidence pointer |
|---|---|---|
| W0 discovery | W0-01 VERIFIED | `REQUIREMENT_TRACKER.md:176` |
| W1 Rust parity | RW-02,03,04,05,06,07,08,09,11,14,18,19 VERIFIED; RW-01,12,15 IMPLEMENTED; RW-10,13,16,17 NOT_STARTED | `REQUIREMENT_TRACKER.md:177-196` |
| W2 Backend runtime | BE-01,02,03,15,18 VERIFIED; BE-04 BLOCKED_EXTERNAL_AUTHORIZATION; BE-05…14,16,17 NOT_STARTED | `REQUIREMENT_TRACKER.md:197-215` |
| W3 Database | DB-05, DB-06 DEFERRED_WITH_JUSTIFICATION; DB-01…04,07,08 NOT_STARTED | `REQUIREMENT_TRACKER.md:216-224` |
| W4 Infra/DevOps | IN-04,05,06,07 VERIFIED; IN-01,02,03,08…12 NOT_STARTED | `REQUIREMENT_TRACKER.md:225-237` |
| W5 Frontend | FE-01 TESTING; FE-03,05,06,07,10,12,14,15,17 VERIFIED; FE-02,04,08,09,11,13,16,18 NOT_STARTED | `REQUIREMENT_TRACKER.md:238-256` |
| W6 Inference | IF-01…05 NOT_STARTED (TEI/OCR migration itself independently APPROVED) | `REQUIREMENT_TRACKER.md:257-262`; `FINAL_INFERENCE_MIGRATION_REPORT.md:160-176` |
| W7 Docs | DC-01,02 IN_PROGRESS; DC-03 VERIFIED; DC-04…07 NOT_STARTED | `REQUIREMENT_TRACKER.md:263-270` |
| W8 Performance | PT-01, PT-02 VERIFIED; PT-03 NOT_STARTED | `REQUIREMENT_TRACKER.md:271-274` |
| WX External | EX-01…04, EX-05 BLOCKED_EXTERNAL_AUTHORIZATION; EX-06 BLOCKED_INFRASTRUCTURE | `REQUIREMENT_TRACKER.md:275-281` |

Independently re-confirmed at mission level: backend full suite 2930 passed / 98 skipped / 0 failed and `alembic check` clean (BE-01, `REQUIREMENT_TRACKER.md:198`); Rust 93 tests + clippy 0 + fmt clean at the readiness baseline (`FINAL_RELEASE_READINESS_REPORT.md:48`).

## 3. Requirements implemented but with residuals

- **RW-01** (IMPLEMENTED): `policies()` still empty so the local engine is dormant; `bridge_fail_closed` unreachable; pre-eval corpus narrower than Python; model-scoped policies need the model UUID (`REQUIREMENT_TRACKER.md:178`).
- **RW-12** (IMPLEMENTED): CORS, security headers and access log not yet ported (`REQUIREMENT_TRACKER.md:190`).
- **RW-15** (IMPLEMENTED): no compose healthcheck for `gateway-rs` (no curl/wget in the runtime image); base images tag-pinned, not digest-pinned (`REQUIREMENT_TRACKER.md:193`; `FINAL_CODEBASE_ARCHITECTURE_AUDIT.md:164`).
- **RW-03** (VERIFIED with residuals): `messages` ledger target awaits generation lifecycle §18; prompt-log schema description stale on the 128 bound; no in-repo stream consumer to enforce dedupe (`REQUIREMENT_TRACKER.md:181`).
- **RW-14** (VERIFIED with residual): `pop_reservation` GET+DEL is non-atomic, tracked under RW-13 (`REQUIREMENT_TRACKER.md:192`).
- **RW-18** (VERIFIED with residuals): JWT cache not keyed by identity (single identity today); shared-token fallback unreachable in the shipped binary (`REQUIREMENT_TRACKER.md:196`).
- **BE-02/BE-03** (VERIFIED with residuals): outbox is at-least-once with no in-repo consumer and possible TTL-margin duplicates; KB ingest has a 30-min takeover stall after a crash and interrupted jobs need reindex (`REQUIREMENT_TRACKER.md:200-201`).
- **FE-01** (TESTING): round-2 approved but dedicated tests for owner-stamp/identity-reset are still queued (`REQUIREMENT_TRACKER.md:239`).

## 4. Deferred / blocked with justification

- **DB schema split (DB-05/DB-06)** — DEFERRED_WITH_JUSTIFICATION: ADR-02 S3/S4 split trigger not met, no functional gain while co-hosted, physical move needs a maintenance window and owner authorization; phased plan (option b) persisted with validation gates and rollback (`SCHEMA_SPLIT_PLAN.md:173-199`; `REQUIREMENT_TRACKER.md:221-222`).
- **Eval executor (BE-04)** — BLOCKED_EXTERNAL_AUTHORIZATION: no spec defines `input_ref` resolution or the executing/judge model; the worker stays fail-closed `NO_EXECUTOR` rather than fabricate results (`REQUIREMENT_TRACKER.md:202`; `FINAL_CODEBASE_ARCHITECTURE_AUDIT.md:99`).
- **External authorizations (EX-01…EX-06)** — traffic cutover, prod KEK rotation, broker flip/Rust deploy, owner sign-offs (SEC-12a/c, M3, i3, m2-media), UI test credential, production deployment target; plus six open cutover gates (failure injection, rollback rehearsal, readiness-gate definition, checklist execution, load/latency harness, relay/redeem/Rust packaging) (`REQUIREMENT_TRACKER.md:275-281`; `FINAL_RELEASE_READINESS_REPORT.md:126-132`; `CUTOVER_CHECKLIST.md:22-30`).
- **Cutover-gated removals**: monolith/frontend rollback profile (DUP-01), dual gateway mounts (A-02), broker default flip (A-01) (`CUTOVER_CHECKLIST.md:39`).

## 5. Open conflicts or contradictions (not hidden)

- **Alembic head drift across records**: the Part 8 DEVOPS row says head `1cc5e1d21232` (`REQUIREMENT_TRACKER.md:19`) and the readiness report says `db02_db11_missing_fk_indexes` with 19 revisions (`FINAL_RELEASE_READINESS_REPORT.md:76`), while the current chain is 20 revisions with head `db12_index_debt_close` (`FINAL_CODEBASE_ARCHITECTURE_AUDIT.md:122`; `SCHEMA_SPLIT_PLAN.md:20-23`). The later record supersedes; older reports are stale.
- **Rust packaging status**: `CUTOVER_CHECKLIST.md:29` says "Rust not containerized/deployed", but a Dockerfile and the shadow `gateway-rs` compose service exist and are healthy (`FINAL_CODEBASE_ARCHITECTURE_AUDIT.md:164`; RW-15, `REQUIREMENT_TRACKER.md:193`). The checklist predates RW-15 on packaging; its cutover conclusion is unchanged.
- **`SERVICE_OWNERSHIP.md:18`** says the Rust gateway is "not in compose yet", contradicting the compose evidence in the same document set (`FINAL_CODEBASE_ARCHITECTURE_AUDIT.md:20,38`).
- **Tracker "(fixed)" vs report**: PT-01's row claims per-call HTTP clients were fixed (`REQUIREMENT_TRACKER.md:272`), while the performance report's Part D explicitly says proposals are **not implemented** and no code changed (`MICROSERVICE_PERFORMANCE_REPORT.md:256-262`). The report is the primary evidence; treat the tracker cell as overstated.
- **Table count**: 100 ORM vs 101 live tables, delta UNKNOWN (`FINAL_CODEBASE_ARCHITECTURE_AUDIT.md:121`).
- **Ownership of `embedding_models` / `provider_catalog`**: registry semantics say platform, partition mounts say workspace; unresolved in the ADRs (`DATA_OWNERSHIP.md:173-176`; `SERVICE_OWNERSHIP.md:165`).
- **Retirement order** of `gateway-python-legacy` vs the monolith is UNKNOWN (`SERVICE_OWNERSHIP.md:164`).
- **Rust test-count evolution** (93 baseline vs 107-172 in later RW batches, `REQUIREMENT_TRACKER.md:183-196`): per-batch counts, no single consolidated current total in the evidence read. UNKNOWN current exact total.
- Other UNKNOWNs carried: live traffic volume, the 101st table, TEI healthcheck `curl` availability, S3/S4 split trigger metric, compatibility window duration (`TOLLMA_TARGET_ARCHITECTURE.md:215-221`; `SCHEMA_SPLIT_PLAN.md:201-211`).

## 6. Final gate checklist

| Gate | Verdict | Basis |
|---|---|---|
| Architecture | **CONDITIONAL (PASS as target)** | Strangler model coherent and ADR-backed; schema split decided but unexecuted, physical ownership unenforced (`FINAL_CODEBASE_ARCHITECTURE_AUDIT.md:120-123`; `SCHEMA_SPLIT_PLAN.md:28-30`) |
| Functionality | **CONDITIONAL** | 2930 backend / 93 Rust / 542 frontend tests green at baseline (`FINAL_RELEASE_READINESS_REPORT.md:44-52`); FE-01 tests queued, eval executor blocked, e2e prior-evidence only (`REQUIREMENT_TRACKER.md:239`; `FINAL_RELEASE_READINESS_REPORT.md:59`) |
| Security | **CONDITIONAL** | 15/15 internal routes gated, fail-closed money, loopback exposure (`FINAL_RELEASE_READINESS_REPORT.md:62-72`); shared static token (BE-11), SEC-12a/c and M3/i3/m2-media sign-offs pending (`REQUIREMENT_TRACKER.md:278`) |
| Performance | **CONDITIONAL** | PT-02: 370 requests, 0 errors, worst p95 150 ms, flat memory (`STRESS_TEST_RESULTS.md:214-225`); saturation at c=8, single worker, Rust data path UNMEASURED (`STRESS_TEST_RESULTS.md:169-175,201-210`) |
| Deployment | **CONDITIONAL (dev) / FAIL (prod)** | Dev-grade compose hardened and live; no prod overlay, no prod target, backup drills pending (`FINAL_RELEASE_READINESS_REPORT.md:102-106`; `REQUIREMENT_TRACKER.md:281`) |
| Rust cutover | **FAIL (not authorized)** | Parity gaps RW-10/RW-13/RW-16/RW-17 NOT_STARTED; gates 1-6 open; zero traffic switched (`CUTOVER_CHECKLIST.md:3,22-33`; `REQUIREMENT_TRACKER.md:188-195`) |

## 7. Verdict

**Is the repository architecture coherent?** Yes, as a strangler target: one documented owner per domain, explicit classifications for every duplicate, ADR-backed boundaries, and an executed inference sidecar migration. The known exceptions are listed above, not hidden.

**Is production cutover authorized?** **No.** It remains NO-GO pending RW parity completion and the six cutover gates plus owner authorization (`FINAL_RELEASE_READINESS_REPORT.md:148-156`; `CUTOVER_CHECKLIST.md:31-33`).
