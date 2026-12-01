# Quality Requirement Tracker — Part 8 Module Loop

Statuses: NOT_STARTED | DISCOVERED | SPECIFIED | IN_PROGRESS | TESTING | FAILED | BLOCKED | FIXING | REVIEWING | VERIFIED.
Only the orchestrator marks VERIFIED. Defects live in `docs/quality/defects/DEFECT_REGISTER.md` (orchestrator-maintained from cell reports).

| Module | REQ range | Owner cell | Status | Evidence |
|---|---|---|---|---|
| MONEY (costing/limits/key-policy/budgets/ledger/outbox/reliability) | FUN/DB/ERR money + INT ledger | cell-money | VERIFIED 2026-11-26 | 346 green; MONEY-001 fixed+proven; MONEY-002 accepted-limitation; MONEY-003/004 open P3 |
| AUTHZ (sessions/JWT/rate-limit/keys/org-guards/404-oracle) | SEC auth/isolation | cell-authz | VERIFIED 2026-11-26 | 513 green; D1 XFF-bypass P2 fixed+proven; D2/D3 open (register) |
| GUARDRAIL (deterministic + AI evaluators + failure-action) | guardrail REQs | cell-guard | VERIFIED 2026-11-26 | 243 pass/4 skip/1 env (laya DNS); D-1 fixed+proven; mount observation stale (router IS mounted) |
| GATEWAY (planes/SSE/generation/idempotency/breaker) | API/gateway + INT | cell-gateway + resume-sweep | VERIFIED 2026-11-27 | E2E-APP-001 single-flight adopt proven (hermetic + same-tick e2e, adopt +54ms, exactly 2 rows); gateway sweep + lifespan green; backend sweep 2610 passed (14 triaged, all closed) |
| PROVIDERS (adapters/factory/dispatch/probe/health) | PRV + adapter REQs | cell-providers + resume-sweep | VERIFIED 2026-11-27 | PRV-DEF-001 sanitize fix proven; probe/credential-broker/no-tables suites green (contracts run 180 passed); backend sweep regression green |
| PLATFORM (auth/orgs/keys/providers-mgmt/admin/analytics/compliance) | platform REQs | cell-platform-gaps + resume-sweep | VERIFIED 2026-11-27 | PLAT2-001 tombstone fix proven; AUTHZ-002 getdel single-winner proven; credref atomic-consume 6/6; backend sweep regression green |
| WORKSPACE (conversations/KB/agents/tools/memory/prompts/traces/evals) | workspace REQs | cell-workspace + resume e2e | VERIFIED 2026-11-27 | WS-MEM-001/MONEY-004 fixes proven; Rule B version snapshots + conv-intel:37 e2e green (v1/v2 dialog); manage:38 delete green; intelligence full 5/5 |
| RUST (gateway parity, HttpPorts, SSE bytes) | rust REQs | resume cell-rust-sweep | VERIFIED 2026-11-27 | cargo test 87/87, clippy 0 warnings, fmt clean; RUST-001..007 parity fixes covered (vectors + inline asserts); /tmp/rust-sweep-test.log |
| FRONTEND (screens/flows/a11y, Playwright) | UI REQs | resume cell-fe-e2e + review | VERIFIED 2026-11-27 | conv-intel:37 + manage:38 + generation:114 + intelligence-full all green on current code; E2E-APP-002/003/005 fixes independently reviewed 3/3 APPROVED; 538 vitest + tsc/eslint clean |
| CONTRACTS (schemas/fixtures/internal APIs) | INT contract | resume cell-contracts | VERIFIED 2026-11-27 | 19 files / 183 tests inventoried; authoritative host run 180 passed + 3 env-skips EXIT 0; CTR-D1/D2/D4 drift fixes proven; 12 container docs-path fails = staged test-env mount note (green on host) |
| SIDECARS (embd/ocr/laya) | sidecar REQs | resume cell-sidecars | VERIFIED 2026-11-27 | embd/ocr/laya Up+healthy, smokes pass (384-dim embeddings, pp-ocrv5-mobile, laya-td-1.0.0); failover matrix 31+3 green; EMBD-TAX-001 taxonomy pinned (C5 503 correct) |
| DEVOPS (compose health/DNS/env/ports) | deploy REQs | resume cell-devops-spot | VERIFIED 2026-11-27 | All tollms services healthy, no port remaps, no second stack; single alembic head 1cc5e1d21232 + check green, zero schema drift |

---
# Audit Remediation Tracker — TOLLMA_COMPREHENSIVE_CODEBASE_AUDIT.md (116 findings)
Source: `docs/quality/audit/TOLLMA_COMPREHENSIVE_CODEBASE_AUDIT.md` @ `f4e7deb`. Statuses: NOT_STARTED | INVESTIGATING | CONFIRMED | INVALIDATED | SPECIFIED | BLOCKED | IN_PROGRESS | IMPLEMENTED | TESTING | FAILED | FIXING | REVIEWING | VERIFIED | ACCEPTED_LIMITATION | DEFERRED_WITH_REASON. Only orchestrator marks VERIFIED. No commits authorized; staged changes only after verification.

## WORKSTREAM 0 — Baseline (2026-11-29)
- Git: HEAD `f4e7deb` == audit baseline; tree clean except staged audit report (570 lines). Status: VERIFIED (explore evidence).
- Infra: compose valid, 9/9 Up healthy (qdrant no-healthcheck by design), ports 8000/8101/8102/5432/6379 OK, profile gating as designed, `.env` drifts 26 names (latent). Status: VERIFIED (general evidence).
- DB: chain 15 files single head `1cc5e1d21232` (static); live `alembic current` (empty) + `alembic check` FAILED-as-expected-on-empty via `platform-workspace` (correct vehicle; monolith `backend` down by design); SELECT-count 0 tables / no version / no model_repository on `postgres:5432/tollms`. EMPTY CONFIRMED, no wipe issued. Worktree chain now 19 revisions single head `db02_db11_missing_fk_indexes` (4 additive migrations landed post-audit: sec04/db03/db05/db02_db11). Shared dev DB migrated 2026-11-30 (backup 3.6M pre-upgrade; upgrade heads clean; `alembic check` green; catalog 10132 + users 104 + tables 101 preserved; scheduler request_id errors resolved). DB-04 gate remains standing policy for future destructive work. Status: VERIFIED (re-verified post-migration).

## WORKSTREAM 1 — P0 security/credentials
| ID | Status | Owner | Evidence/Next |
|---|---|---|---|
| SEC-12 accepted risks | RECORDED (2 pending sign-off) | orchestrator | docs/quality/security/ACCEPTED_RISKS.md: 12a DNS-TOCTOU + 12c breaker-state flagged ACCEPTED-PENDING-OWNER-CONFIRMATION; 12b narrowed by DUP-02 fail-closed; 12d accepted. |
| SEC-05 CORS env widening | ACCEPTED (no fix) | explore | Origins env-listed, no "*" wildcard; methods/headers "*" with explicit-origin requirement satisfied. No code change. |
| SEC-06 transcription error-log reflection | ACCEPTED (watch) | explore | No key material in logs/responses (Bearer header only, bodies truncated [:200/:500]); optional hardening: route ProviderError message through existing PII scrubber. No defect. |
| SEC-11 share-link design | ACCEPTED (by design) | explore | Unguessable 24B token, fail-closed revoke/expiry, no user/credential data in public route. Intentional. No change. |
| PY-03 module layout | ACCEPTED (mostly) | explore | Uniform router/service/schemas per domain; gap lists remain; compat-sensitive prefixes + health/org-router exceptions documented as intentional. No broad rename. |
| PY-05 testability | ACCEPTED (convention) | explore | Global patch surface small (unittest.mock); monkeypatch/setattr dominant; DI pattern established (runtime_app create_app injectables) for new/touched code; no repo-wide rewrite. |
| SEC-07 keys rate limiting | VERIFIED | backend + tester + reviewer | Churn+heavy only (create/delete/rotate/analytics/routing/decisions + auth restore); reads/logout/me untouched; windows inherit auth 60/60; tests 7/7 (429+Retry-After + legit-burst green); reviewer APPROVED |
| SEC-02 dead model seam | VERIFIED | backend | Standalone internal_router + GET /model-entry with zero importers/mounts deleted (grep-zero proven); S4-owned repository entries unaffected; sanity green. |
| SEC-01 internal auth (13/14 routes open on :8000) | VERIFIED | backend (src) + tester (tests) | Gate IMPLEMENTED + reviewer APPROVED; suites green: new gates 6/6, authz 42/42, contract internal-routes 10/10, s2 44/44 |
| ENV-04 e2e credential defaults (8 files) | VERIFIED | tester | Purge-to-placeholder PASS (33 replacements, zero residues); tsc EXIT 0; reviewer APPROVED (no Blocker/Major); rotation BLOCKED (owner-authorized out-of-band, unclaimed); secret-scanning CI gap open |
| ENV-05 INTERNAL_SERVICE_TOKEN (empty default, no boot gate, transport never sends) | VERIFIED | backend + general + tester | Settings 32-hex field + 3-app lifespan gate + merged-source wired check; docs/example narrowed; reviewer APPROVED (re-review); suites green: boot-matrix 19/19, post-hex regression 102 (s1 10 + s2 44 + gates/authz 48) |
| SEC-03 authz ladder matrix | VERIFIED | backend + tester + reviewer | Matrix mapped; repo sync/map tightened to A; decisions recorded (reads browsable C, legal reachable C, admin V chain); tests green; reviewer APPROVED |
| SEC-04 credential rotation versioning | VERIFIED | backend + tester + db + general + reviewer | Envelope {kid,ct} + registry + kid columns + additive migration (db APPROVED) + runbook (approval-gated); 3 write-path stamps confirmed; tests 49+10+20 green; reviewer APPROVED; KEY FROZEN (no prod rotation); Low-1/Low-2 hardening logged as follow-ups |
| SEC-08 archive extraction bounds | VERIFIED | backend + tester + reviewer | Pre-read caps (1024/20MB/50MB/100:1/nested reject) + capped post-read + defusedxml-or-reject + fail-closed re-raise; tests 17 new + 19 regression green; reviewer APPROVED (7 non-blocking hardening notes logged) |
| SEC-09 catalog read permissions | ACCEPTED_LIMITATION | explore | Confirm-or-close: authenticated-only by design, no secret material (names/flags only); global-read intentional. No change. |
| REL-02 branch-copy fork bounds | VERIFIED | backend + tester + reviewer | Fork caps 500/200 (422+guidance, COUNT-before-load, no orphan), flush-index-commit single window, per-user 30/min throttle (429/503); tests 17 new + regression green; reviewer APPROVED |

## WORKSTREAMS 2–9 — queued (dependency order)
| ENV-11 port semantics | VERIFIED | general + reviewer | Host-publish framing + reserved marks + sync notes (comments only, rename deferred as contract risk); reviewer APPROVED |
| ENV-13 KB/PDF tunables | VERIFIED | backend + tester + reviewer + general | 6 Settings fields + validators (boot ConfigurationError) + reader replacement + example docs; tests 45 + 76 + 4 green; reviewer APPROVED (Low raster-fallback note logged) |
| ENV-12 unused frontend vars | VERIFIED (docs) | general | NEXT_PUBLIC_APP_NAME/DESCRIPTION annotated reserved (kept — deletion needs full-tree search); reviewer scope covered by batch |
| ENV-14 commented-but-live | INVALIDATED | explore | No commented line is live (dotenv/compose ignore #; liveness from code/compose defaults by design); no change. |
| ENV-15 bool parsing | VERIFIED (docs) | general | Bools correctly typed (no code defect); casing unified + CACHE/DEBUG splits documented |
| ENV-09/10 undocumented knobs | VERIFIED | general + explore + reviewer | Full inventory (Python 58 fields vs example, Rust 5-only + S2/S3/S4 divergence); 7 entries documented with code defaults + parity note (additive only); reviewer APPROVED |
| ENV-06 Laya vars | VERIFIED | backend + tester + reviewer | Validators (range + URL, visible ConfigurationError, defaults unchanged); reviewer APPROVED |
| ENV-07 embed/OCR URL slots | VERIFIED | backend + tester + reviewer + general | Settings canonical-first aliases + client Settings routing + example demote + compose comment; tests 8/8; reviewer APPROVED |
| ENV-08 env source of truth | VERIFIED | general + reviewer | Option A: 11 vars added with live defaults + alias docs + extra=ignore note; reviewer APPROVED (values match code) |
| ENV-16 stage naming | INVALIDATED | explore | No STAGE leakage in env (S2/S3/S4 intentional + documented). No change. |
| ENV-17 DEBUG default | VERIFIED (docs) | general + reviewer | Prod-guard note added (default untouched — code fix needs approval); reviewer APPROVED |
| ENV-18 enums | VERIFIED (docs) | general + reviewer | Allowed-values documented; reviewer APPROVED |
| ENV-19 env_file breadth | ACCEPTED_LIMITATION | explore | Broad shared env_file documented as deferred tech-debt; per-service scoping future work. |
| ENV-20 frontend build vars | ACCEPTED_LIMITATION | explore | Dual-var server/client split sound; manual-sync notes present. No change. |
| ENV-21 model cache docs | VERIFIED (docs) | general + reviewer | Offline/model-cache subsection added; reviewer APPROVED |
- WS2 env integrity: COMPLETE (all ENV-01–21 dispositioned).
| DB-03 hold-run FK | VERIFIED | backend + tester + db + reviewer | Zero orphans; nullable SET NULL FK + index (CONCURRENTLY correctly avoided); migration single head db03; tests 5/5; db + reviewer APPROVED |
| DB-05 transaction consistency | VERIFIED | backend + tester + db + reviewer | Reserve idempotency + settle/refund single-txn + run_chat single commit + conversations commit=False staging; migrations db03+db05 (db APPROVED); tests 7/7 + 4/4; reviewer APPROVED x2; TTL-heal + prompt-log fail-open kept by design |
| DB-02 agent-runs index + DB-11 missing FK indexes | VERIFIED | backend + tester + db + reviewer | 15 plain btree indexes (models + migration, parent db05 sole head); isolated upgrade/downgrade clean + check green; tests 3/3; db + reviewer APPROVED |
| DB-08 export N+1 (=PERF-01) | VERIFIED | backend + tester + reviewer | Single IN query helper + both call sites; prompt-logs already clean; query-count tests 4/4 (constant 1 IN); reviewer APPROVED |
| DB-09 retention ownership | VERIFIED | backend + tester + reviewer | 11 planes added to _purge_user_data (children-first, Qdrant/object cleanup, counts/audit); legal-hold deferral + org transfer-or-block carve-outs; Blocker NameError fixed + re-confirmed; tests 4/4 on final code; reviewer APPROVED (live vector round-trip = NEEDS-LIVE follow-up) |
| SEC-10 purge bytes | VERIFIED | backend + tester + reviewer | Same evidence as DB-09 (PG zero rows + audit ok; Qdrant/objects via monkeypatched seams + no-raise checks; live round-trip NEEDS-LIVE follow-up) |
| DB-10 registry ownership | VERIFIED | explore + reviewer (+ orchestrator doc) | 9-table matrix mapped, all joins safe-by-design; ownership record written; reviewer APPROVED; RESTRICT codification deferred as optional |
| DB-06 downgrade behavior + DB-07 heavy policy | VERIFIED | orchestrator + reviewer | MIGRATION_SAFETY.md: irreversible table (16 rows, recovery per row) + 5 heavy-migration controls + lock inventory; reviewer APPROVED + 4 advisory touch-ups applied (deduped, pinned refs, per-revision rows) |
| DUP-05 pricing/costing | VERIFIED | backend + tester + reviewer | Single finalize + dead calc_cost + orphan _estimate_tokens deleted + estimator boundaries; golden fixtures 27/27 green (parity YES); reviewer APPROVED (conditional satisfied) |
| DUP-04 organization membership | VERIFIED | backend + tester + reviewer | Public facade (5 fns) + L4-L7 delegation; three-semantics decision recorded; matrix tests 6/6 (404-oracle preserved); reviewer APPROVED |
| DUP-06 analytics | VERIFIED | backend + tester + reviewer | Option-A internal dedup (per-family flags, wire frozen); golden fixtures 24/24 byte-identity; reviewer APPROVED |
| DUP-07 gateway pair | VERIFIED | explore + reviewer | Keep-separate APPROVED (costing merge done; per-plane builders differ by design); reviewer confirmed, no code change |
| DUP-02 failover polarity | VERIFIED | backend + tester + reviewer | Owner-approved fail-closed: spend-snapshot raise/deny + billing-ledger 503+refund (promptlog fail-open + Valkey fail-open + guardrail conditional preserved); injection tests 6/6; reviewer APPROVED |
| DUP-08 model registries | VERIFIED | explore + reviewer | Keep-separate APPROVED (ownership doc stands; provenance preserved; RESTRICT codification deferred); no code change |
| DUP-01 monolith + platform duplication | DEFERRED_WITH_JUSTIFICATION | orchestrator | Retired monolith retained for rollback + test importers; removal requires cutover authorization + entrypoint/test migration + rollback procedure. Do NOT remove (same gate as traffic cutover). |
| DUP-03 token estimation | VERIFIED | backend + tester + reviewer | Single canonical services/tokens.py (codepoint, None-safe, never-billed); re-export + delegations + inline replacements; vectors 30/30 (ASCII/CJK/emoji/empty/None); reviewer APPROVED |
| S2/S3/S4 → domain base URLs (user-requested) | VERIFIED | backend + tester + general + reviewer | Fields renamed (AliasChoices canonical+shared+legacy) + transport map + call sites + broker kwarg + private attr; compose/example canonical+legacy; docs + ADR-15; tests 59+14+62 green; reviewer APPROVED full eradication (no live S2/S3/S4/stage refs anywhere incl. comments; canonical-first; values/DNS unchanged; history + vault:s3-cred: wire exempt); 30-file comment sweep zero-logic (safety net 62/62 green) |
- WS4 remaining: none open.
| A-01 provider-runtime DB reads | PROVEN-HARNESS (removal DEFERRED to cutover) | backend + tester + reviewer | Direct reads inventoried (Local + Broker same-process); redeem endpoint added + harness-proven (mint→redeem→invoke, single-use, expiry, fail-closed, no material in logs; 10/10) + reviewer APPROVED. Removal (Local + same-process Broker, DB session from runtime) requires C-02 gateway mint+forward wiring + cutover authorization; rollback = revert default + unset base URL. |
| A-03 generation sweeper | VERIFIED | backend + tester + reviewer | Single-owner rule (gateway canonical, platform duplicate removed); tests 5/5 (stale→FAILED, platform zero-ref, gateway wiring); reviewer APPROVED |
| A-04 scheduler duplication | VERIFIED | backend + tester + reviewer | Explicit misfire/coalesce/max-instances per job; repo-sync on dedicated LOCK_REPO_SYNC; replica policy + startup naming; tests 9/9; reviewer APPROVED |
| A-05 seam fallback visibility | VERIFIED | backend + tester + reviewer | Startup effective-mode log per service + credential_ref note + CUTOVER-only warnings; docstring caveats; tests 9/9 (shared suite); reviewer APPROVED |
| A-07 ledger ownership | VERIFIED (record) | orchestrator | Ownership record written (no merge); split-commit + prompt-target + S1-06 double-append tracked as follow-ups, not schema changes. |
- WS5 remaining: A-02 (dual mounts documented, removal traffic-gated); A-06 DEFERRED (Rust cutover-gaps checklist — guardrail wiring, spend-snapshot, readiness, service-auth, ledger-failure; gates traffic cutover, no separate implementation). |
| PY-01 dependency direction | VERIFIED | backend + tester + reviewer | Boundary 3/3 + pins maintained; orgs.common→services.orgs, cycles 5+6+7, auth/session 8+11, helpers 3-4, ranges + model-helper + router-fronting items 10/12/13, _shared extraction + single-binding moved (reviewer APPROVED x8); ACTIVE-literal bug + 7-site sweep fixed (tests 31/31, reviewer APPROVED); red-fix deltas green (167 + boundary); item 9 accepted (no services equivalents). God splits 1-8 + KB done (splits 9-10 STOP as churn); core→services direction restored (PY-04); pin/originator hygiene intentionally kept (re-export stability + pin conservatism, zero behavior value). |
| PY-01 item 9 (prompts lateral) | ACCEPTED_LIMITATION | backend (investigation) | prompts→gateway/keys/models kept: no services equivalents (8-function gateway chain, scoped get_model, ensure_primary_key); moving duplicates ~400 lines. Prompt-test is gateway-gated by design. Revisit only with gateway-enforcement breakout. |
| PY-02 split 1 (generation driver+finalize) | VERIFIED | backend + tester + reviewer | Mixin move, AST-identical 57 symbols, facade preserves paths; 138 regression green; reviewer APPROVED (lint noqa follow-up applied separately) |
| PY-02 split 2 (gateway stream_service + _shared) | VERIFIED | backend + tester + reviewer | Single binding, no bidirectional private imports; reviewer APPROVED x2; boundary 17/17 + suites green |
| PY-02 split 3 (public execution + _shared seam) | VERIFIED | backend + tester + reviewer | Verbatim move + same-object delegates; 184/184 isolated green; boundary on sanctioned _shared pattern; reviewer APPROVED |
| PY-02 split 5 (gateway chat_service + tree_service) | VERIFIED | backend + tester + reviewer | Verbatim move + single binding (_shared) + async-delegate fix; 173+17 green; reviewer APPROVED x2 |
| PY-02 split 6 (public idem.py + accounting.py + _shared) | VERIFIED | backend + tester + reviewer | Verbatim idem/accounting homes; same-object re-exports + patch surfaces; 184 + 71 green; reviewer APPROVED x2 |
| PY-02 split 7 (gateway policy_service) | VERIFIED | backend + tester + reviewer | Verbatim move + same-object delegates + _shared seam; 60/60 green (incl. pin/retarget follow-ups); reviewer APPROVED |
| PY-02 split 8 (gateway media_service + attachments.py facades) | VERIFIED | backend + tester + reviewer | Pure re-export facades of _shared canonicals; 50/50 green; reviewer APPROVED |
| PY-02 split 4 (KB clusters + facade) | VERIFIED | backend + tester + reviewer | 6 cluster modules + 90-line alias facade; 70/70 green; reviewer APPROVED |
| PY-02 splits 9-10 | NOT REQUIRED (STOP) | explore (inventory) | Remaining surface is facades + intentional seam + 5 small fns; further splits = churn. Functionally complete. |
| PY-04 core→services decoupling | VERIFIED | backend + tester + reviewer | No tollms.services imports in core (AST check); injected ports + dual wiring (lifespan + create_app); wire formats preserved; fail-closed writes / safe reads; tests 28/28 (patch retargets + boundary + wiring assertion); reviewer APPROVED |
- WS6 CLOSED. PY-02 splits 1-8 VERIFIED; split 4 KB VERIFIED; splits 9-10 NOT REQUIRED (STOP — facades + seam). PY-01 VERIFIED. PY-04 VERIFIED. PY-06 VERIFIED. PY-03 mostly acceptable. PY-05 narrow (DI in new/touched code — adopted as convention, no repo-wide rewrite). Pin/originator hygiene intentionally kept (non-blocking, zero behavior value).
| PERF-02 hot decrypt cache | VERIFIED | backend + tester + reviewer | 120s TTL keyed (id, sha256) + deepcopy-on-hit + after-commit invalidation at 5 write sites (incl. delete); tests 10/10; reviewer APPROVED + 2 nits applied |
| T-01 live-only skips | ACCEPTED | explore | Env-gated skips verified clean; conftest isolates DB + Valkey. No fix. |
| T-02 S2 HTTP paths | ACCEPTED | explore | runtime_contract covers invoke/probe/broker/redeem hermetically. No fix. |
| T-03 flake protocol | ACCEPTED (practiced) | explore | Serial isolated DB+Valkey per suite practiced; conftest per-suite DB + hard-clean. Recorded here (no central doc). |
| REL-03 branch-copy storage | ACCEPTED (documented) | explore | No row/byte duplication — tree via parent_message_id; attachments share single row/storage_path (retain-until-purge, no refcount — over-build rejected); purge covers cleanup. |
| REL-04 retention confirms | ACCEPTED | explore + DB-09 | KB sweeper tombstone→Qdrant→objects→rows; 30d terminal-job purge; conversational soft-delete + hard account-purge. No gap. |
| PERF-04 serialization | INVALIDATED | explore | Costing pure Decimal, no model_dump; single cached aggregate. No fix. |
| PY-06 entrypoint helpers | VERIFIED | backend + tester + reviewer | Shared middleware + lifespan helpers (variants preserved, A-03 intact, gateway pins intact); tests 53+4 green; reviewer APPROVED |
| RS-01..04 reliability batch | VERIFIED | rust + reviewer | chars count, instant expiry compare, shared probe client + join, SSE caps + semaphore + deadline + redaction; cargo 93 + clippy 0 + fmt clean; reviewer APPROVED |
| RS-05 live-in-lib + RS-06 bundle + RS-08 dead-param + RS-09 aliases + RS-10 fill-site/LedgerTarget + RS-11 silent-warns | VERIFIED | rust + reviewer | lib-owned live ports, bundle rationale, since deleted (oracle-checked), aliases freed, history filled in enforce + exhaustive LedgerTarget, 2 warn!; cargo 93 + clippy 0 + fmt clean; reviewer APPROVED |
| REL-01 SSE no-timeout | VERIFIED | rust (RS-04) | Deadline-bounded read loop (timeout_at → TIMEOUT Err) covers it; unbounded-stream companion fixed in same diff. |
| RS-07 OnceLock regex | ACCEPTED (info) | — | Negligible (literal regexes, unit-tested); same-file justify-or-harden note stands, no code change required. |
| T-04 cutover authorization bundle | PREPARED (BLOCKED on auth) | orchestrator + reviewer | docs/quality/CUTOVER_CHECKLIST.md: parity evidence table green + 6 missing gates explicit (rollback rehearsal, readiness gate, checklist execution, load harness, relay/redeem/deploy); 5 non-authorizations stated; reviewer APPROVED |
| SEC-12 accepted risks | RECORDED | orchestrator + reviewer | docs/quality/security/ACCEPTED_RISKS.md: SEC-12a/d pending owner sign-off (flagged), 12b narrowed by DUP-02, 12c needs owner file:line; reviewer APPROVED |
| FE-01 charts + FE-02 cards + FE-03 refresh | VERIFIED | frontend + tester + reviewer | Shell + shared cards + withRefresh (variants preserved); tsc/lint/vitest green; review APPROVED (consolidated verdict of record: batches A+B APPROVED, retry() valid per installed next/dist contract, 2 Lows logged); browser FE-core 19/19 PASS. Broad-run 3 reds classified by debugger (1 harness mint_verify.py missing = BLOCKED env; 2 trust-legal empty-registry = PRE-EXISTING backend data gap, seed-vs-expectation owner decision) — unrelated to consolidation. |
| FE-04 formatters + FE-05 stores + FE-06 state + FE-07 dead cards + FE-08 boundaries + FE-09 use-client + FE-11 pickers + FE-14 labels | VERIFIED | frontend + tester + reviewer | Pass-throughs, token injection, single shape + narrow persist + onError, dead cards deleted, 6-route boundaries, docs static, props/labels, aria-labels; tsc/lint/vitest green; reviewer APPROVED consolidated (same verdict of record; error-prop Blocker refuted with installed-framework evidence — retry() is passed by runtime and docs-recommended; rename would regress refetch); browser 15/19 PASS (4 pre-existing skips). FE-10/13 correctly none. |
- WS8 remaining: none open (FE-12 covered in batch). Follow-ups BLOCKED: org-validation harness script + legal registry seed-vs-expectation (owner decision). |
| INF-02 stale URL + INF-03 loopback + INF-04 sidecar gates | VERIFIED | general + backend + tester | URL pairing comment, 127.0.0.1 binds live (recreate proven), embd/ocr service_healthy gates live; coordinated restart green (all healthy, readiness ok); retry proof justified gates; reviewer APPROVED |
| INF-01/05/06/07/08 | ACCEPTED (no change) | explore | Rollback profile-gating, Qdrant NONE-healthcheck, ephemeral laya, internal-only exposure, Rust out-of-traffic-path — all by design with evidence. |
| NM-01–04 doc-only naming | VERIFIED | general | Mechanical seds (28+1+2+3): s1-gateway→gateway, ctx.rs→request_context.rs, platform-py→platform-workspace, rust/live.rs→rust/gateway/src/live.rs; grep-zero proof; tests/s1_* suite dirs intentionally kept (staging vocabulary, not internal names) |
- Full 116-ID disposition table: COMPLETE except 15 reconciliation gaps (below) + final report `docs/quality/FINAL_RELEASE_READINESS_REPORT.md` (no competing tracker).

## Final verification mission — gap closure + new findings (2026-11-30)

Independent re-verification (fresh runs, no trust in prior claims). Reconciliation proved the "all 116
dispositioned" claim FALSE: 15 audit IDs had no tracker row. Closed below.

| ID | Status | Owner | Evidence/Next |
|---|---|---|---|
| ENV-01 STORAGE_DIR dead | VERIFIED | explore + reviewer | `config.py:170-174` `AliasChoices("STORAGE_DIR","LOCAL_STORAGE_PATH")` — dead name aliased; reviewer CONFIRMED |
| ENV-02 SERVICE_JWT_SECRET nowhere | VERIFIED | explore + reviewer | `.env.example:188-194` documents cutover-only var (citation corrected after review); `main.rs:24-27` fail-closed CONFIRMED; intentionally unwired pre-cutover per audit |
| ENV-03 OCR_MODEL double-read | VERIFIED | explore + reviewer | `defaults.py:20` single reader + `adapters.py:300` pinned value CONFIRMED; backend-zero-readers per explore grep |
| PERF-03 agent_runs index | VERIFIED (narrow) | explore | `models/agents.py:268` single-column index; composite variant deferred (see ACCEPTED_RISKS) |
| PERF-06 pinned-DNS lock | INVALIDATED_WITH_EVIDENCE | explore | INFORMATIONAL tradeoff, self-documented (`tools/security.py:12-19,85-96`); no defect |
| REL-03 health-always-200 | INVALIDATED_WITH_EVIDENCE | explore + rust | By design, documented in code (`routes.rs:202-203`); Python PG-gate differs intentionally |
| A-06 Rust staged gaps | INVALIDATED_WITH_EVIDENCE | explore + rust | Informational staged gaps, all present-by-design until cutover (`live.rs:437-443`) |
| START-01 migration gate | VERIFIED | general + backend + reviewer + tester(loop) | Self-healing: `migrate` init service (`docker-compose.yml:67-78`, `alembic upgrade heads`) + `service_completed_successfully` gates (`:102,:173`); reviewer APPROVED; PROVEN by owner-prescribed down-v loop (fresh volume → migrate exit 0 to db02_db11 head → gateway/platform 200, zero manual alembic, 503 pattern absent) |
| START-02/DB-01 readiness gate | VERIFIED | backend + tester + reviewer | `health/router.py:18-57,66-111` version==head else 503 + `catalog_seeded` reported-never-gating; tests 3/3; reviewer APPROVED; live 200 both apps |
| DB-04 data-loss surface | VERIFIED (policy) | orchestrator + reviewer | Forward-destructive rule in `MIGRATION_SAFETY.md:46-58` (count-and-log + backup + never-edit-applied-DDL); reviewer APPROVED; historical DELETEs already executed, disclosed |
| REL-04 shutdown sweep | VERIFIED | general + reviewer | `stop_grace_period: 30s` on embd/ocr/qdrant (`docker-compose.yml:174,194,235`); reviewer APPROVED |
| A-02 dual mounts | DEFERRED_WITH_JUSTIFICATION | explore | Temporary gateway-owned mounts labeled in code (`platform_app/main.py:13-16,45-46`); removal needs cutover (same gate as DUP-01) |
| FE-10 ai-elements dup | DEFERRED_WITH_JUSTIFICATION | explore | See ACCEPTED_RISKS; no user-facing defect |
| FE-12 silent catch | VERIFIED | frontend + tester + reviewer | User mutations routed through `toastApiError`; background paths commented-silent; tsc 0 + eslint 0 + vitest 542/542; reviewer APPROVED |
| FE-13 toast inconsistency | VERIFIED | frontend + tester + reviewer | Raw toasts → `toastApiError`, copy preserved; same suites green; reviewer APPROVED |
| M1 0.0.0.0 API ports | VERIFIED | general + reviewer | All five pinned `127.0.0.1:` (`docker-compose.yml:29,74,107,140,301`); reviewer APPROVED; live bring-up healthy |
| M2 JWT/SECRET_KEY no gate | VERIFIED | backend + tester + reviewer | `ensure_prod_secrets` prod-only (`config.py:357-407`), wired in monolith + 3 split apps; tests 19/19; reviewer APPROVED; dev boots unchanged |
| M3 split gates | VERIFIED | general + reviewer | embd/ocr/qdrant gates on all three split services (`:83-88,116-121,153-158`); live healthy |
| m1/m2/m3/m4/I4 compose-example | VERIFIED | general + reviewer | Logging limits 11/11, laya volume, CREDENTIAL_* + GEOIP comments; render exit 0; reviewer APPROVED |
| m4 purge Valkey residue | VERIFIED | backend + tester + reviewer | `_purge_user_valkey` best-effort scoped delete (`scheduler.py:271,401,682`); tests 11/11; reviewer APPROVED |
| m3 docstring drift | VERIFIED | backend + reviewer | Sites corrected (67/227/245/578 + org 102); reviewer APPROVED |
| m2-media double-bill | ACCEPTED (design decision needed) | backend + reviewer | STOP-AGREED (no safe smaller change); see ACCEPTED_RISKS; log-disclosed |
| F2/F3/F9 batch fallout | VERIFIED | backend + tester + reviewer | Depends reorder (root-cause), same-object re-exports; single-test + scope green; reviewer APPROVED |
| F4/F5 batch fallout | VERIFIED | tester + reviewer | Token fixtures mirror contracts conftest; re-export-resolving assertions (stronger); reviewer APPROVED |
| F1/F7/F8 DNS egress | BLOCKED_INFRASTRUCTURE | tester | Tests attempt real external HTTP; sandbox has no external DNS — env-blocked, not code defects |
| Flake/order-dependence | RECORDED (limitation) | tester | Batch-fail/isolated-pass signature (shared-process pollution); `retries: 0` kept; hermeticity investigation recommended, not started |
| E2E browser stack | PRIOR-EVIDENCE ONLY | tester | Not re-run (no servers started by tester); FE-core 19/19 + batch 15/19 + 4 legitimate skips stand |
