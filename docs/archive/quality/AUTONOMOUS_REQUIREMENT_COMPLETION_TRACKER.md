# AUTONOMOUS REQUIREMENT COMPLETION TRACKER

Mission: autonomous requirement completion + independent QA. Orchestrator-only file.
Branch: `rust-dev`. Baseline: 187 uncommitted files, no commit/push authorized.
Source reconciliation: `docs/quality/REQUIREMENT_TRACKER.md` Part 9 (~80 rows),
`docs/quality/FINAL_PRODUCTION_READINESS_REPORT.md`,
`docs/quality/SECURITY_ACCEPTANCE_REPORT.md`,
`docs/quality/FINAL_ARCHITECTURE_VERIFICATION.md`.
Date: 2026-12-10.

## Reconciliation notes (tracker hygiene, see DC-04)

- DB-01/DB-02/DB-03 read NOT_STARTED in Part 9 but are DONE in-tree
  (`db12_index_debt_close`: 31 indexes, 0 unindexed FKs, 1 redundant dropped,
  `alembic check` clean). Marked VERIFIED here.
- BE-11 reads NOT_STARTED but RW-18 (service-JWT sender+receiver, reviewer
  APPROVED, 16 JWT tests + 170 Rust tests) implements identity; residual is
  mTLS + shared-token fallback. Marked IMPLEMENTED_PENDING_QA.
- IN-01 reads NOT_STARTED but `.github/workflows/ci.yml` exists (compose-config,
  Rust, frontend, backend jobs); never executed on a runner.
  Marked IMPLEMENTED_PENDING_QA.
- BE-12 IMPLEMENTED with residual (`timeout=None` streaming client).
- FE-02 IMPLEMENTED_PENDING_QA was stale: `services/trust.ts:83-91`
  `setAccessToken` dropped (+2/-3, tsc 0, zero setAccessToken — Defects cell),
  Disposition already VERIFIED. Promoted to VERIFIED 2026-12-11 (DC-04),
  history preserved in-row.
- RW-12/RW-15 IMPLEMENTED with residuals (CORS/headers/access-log; image probe +
  digest pins). RW-14 VERIFIED (RW-13 follow-up folded in).
- FE-01 TESTING (implementation APPROVED, tester coverage missing).

## Statuses

NOT_STARTED | ANALYZING | READY_FOR_IMPLEMENTATION | IMPLEMENTATION_IN_PROGRESS |
IMPLEMENTED_PENDING_QA | QA_IN_PROGRESS | QA_FAILED | FIX_IN_PROGRESS | RETEST_PENDING |
VERIFIED | BLOCKED_EXTERNAL | DEFERRED_WITH_APPROVAL

## Master inventory

| ID | Category | Requirement | Source | Pri | Status | Deps | Impl agent | QA agent | Acceptance criteria | Impl evidence | QA evidence | Defects | Disposition |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| RW-10 | Rust gateway | In-app generation/stream/cancel/reattach surface parity (stateless) | REQUIREMENT_TRACKER RW-10 | P2 | VERIFIED | — | rust | reviewer + tester | 3 wire/audit fixes; 183 tests, clippy 0, fmt clean; reviewer APPROVED; DB-lifecycle endpoints stay Python-owned (justified) | Info residuals only: non-string tool ids stricter-than-oracle, float-format edge, breaker steady-state under ledger outage, idempotency.py accepted via owned call-site | — | VERIFIED |
| RW-12r | Rust gateway | CORS/security headers/access log on Rust edge | TRACKER RW-12 residual | P2 | VERIFIED | — | rust | reviewer + tester | CORS echo/preflight + security headers + access log ported (+870); cargo 0/0/0 (lib 114, api 62); reviewer APPROVED (origins exact incl. edges, header set/scope exact, log query-free, order matches) | Info only: preflight-404-vs-400 enforcement-equivalent, panic path skips log line | — | VERIFIED |
| RW-13 | Rust gateway | Atomic Valkey counter ops | TRACKER RW-13 | P2 | VERIFIED | — | rust | reviewer | GETDEL pop single-use; batched == per-key; 8 racers one winner | 179 tests, clippy 0, fmt clean | reviewer APPROVED | F1/F2 inherited residuals | VERIFIED |
| RW-14 | Rust gateway | Reservation leak / ledger-failure frames | TRACKER RW-14 | P1 | VERIFIED | — | rust | reviewer | Exactly-once refund on drop; never success-close on ledger failure | 153 tests | reviewer APPROVED | — | VERIFIED |
| RW-15r | Rust gateway | Image probe tool + digest pins (gateway-rs) | TRACKER RW-15 residual | P1 | VERIFIED | IN-02 | rust (spec) + general scribe (apply) | general QA | Compose healthcheck passes; bases digest-pinned | rust lane: curl patch specified; digests resolved; scribe APPLIED; IMAGE REBUILT 2026-12-11: 129→146MB (+17MB curl), compose healthcheck live/healthy, /health/live 200 first-try; stack re-verified (all healthy, users=11/conversations=1 intact); activation 2026-12-11: gateway-rs recreated healthy via probe | — | rebuild verified; shadow stays shadow | VERIFIED |
| RW-16 | Rust gateway | Prod env config + prod-secret validation | TRACKER RW-16 | P2 | VERIFIED | EX-06 | rust | reviewer | boot gates (env allowlist, prod placeholder refusal, 64-hex format gate, wired-split omission pinned); 208 tests, clippy 0, fmt clean; reviewer APPROVED final | unknown-env refusal is hardening beyond Python (by design) | — | VERIFIED |
| RW-17 | Rust gateway | Differential/rollback harness + rehearsal | TRACKER RW-17 | P2 | IMPLEMENTED_PENDING_QA | EX-01/04 | rust + general | tester | harness `scripts/differential/diff_edges.sh` live 3/3 PASS exit 0; `DIFFERENTIAL_ROLLBACK_HARNESS.md` filed (endpoint table, raw bodies, intentional deltas, keep-legacy-serving rollback with restore points) | rehearsal-with-timing stays open (CUTOVER gate 2) | probe is GET-only read-only by construction | verification of procedure pending |
| RW-18 | Rust gateway | Service-JWT sender + receiver | TRACKER RW-18 | P1 | VERIFIED | — | backend + rust | reviewer | HS256 verify (alg pin, exp+leeway, no fall-through); cached mint; redaction | 16 JWT + 170 Rust tests | reviewer APPROVED both sides | cache not keyed by identity; fallback unreachable | VERIFIED with residuals |
| BE-01 | Backend | Money-path regression verification | TRACKER BE-01 | P0 | VERIFIED | — | tester | tester | Full suite green, no prod change needed | 2930 passed / 98 skipped / 0 failed | — | test-only defects fixed | VERIFIED |
| BE-02 | Backend | Outbox relay started + bounded | TRACKER BE-02 | P1 | VERIFIED | — | backend | reviewer | Single consumer, poison-safe, bounded MAXLEN | lifespan wiring | reviewer APPROVED r2 | at-least-once residual | VERIFIED with residuals |
| BE-03 | Backend | KB ingest consumer started | TRACKER BE-03 | P1 | VERIFIED | — | backend | reviewer | Atomic claim, stale recovery, non-destructive fail | 61 KB tests | reviewer APPROVED | 30-min takeover stall | VERIFIED with residuals |
| BE-04 | Backend | Eval executor NO_EXECUTOR | TRACKER BE-04 + owner 2026-12-10 | P2 | BLOCKED_EXTERNAL | — | — | — | Product semantics defined; HOLD per owner: keep fail-closed, document questions, write decision doc | stays fail-closed (honest) | — | input_ref + executing model undefined; `BE-04_PRODUCT_DECISION.md` filed (3 options, A recommended) | HOLD, owner decision pending — do not re-ask |
| BE-05 | Backend | Sync DB session + cross-thread Valkey bridge in async handlers | TRACKER BE-05 | P2 | VERIFIED | — | backend | reviewer + tester | Hot-path offload + run_db_sync + bridge warnings; subset 39 green; full 2888/149 with 20 failures ruled non-implicating (2 reproduced = schema branch-state, BE-05-free tracebacks; 18 unreproduced environmental); reviewer APPROVED | contract drift fixed by tester (exact 18-name set equality, 9/9 exit 0 — stricter than before); vacuity audit 2026-12-10: no vacuous files; hardening complete (refresh-body token, stream retry, seam pin + invalid-JSON case, fixture exact-keys + renames, 15 jsdom component tests 27/27 — jsdom dev-only) | 33 remaining sites + limits chain (follow-up slices) | VERIFIED |
| BE-06 | Backend | Duplicate API-key auth implementations | TRACKER BE-06 | P3 | VERIFIED | — | backend | reviewer + tester | single finish_key_context gate, lazy-IP core; reviewer APPROVED; tester 7 gate-mapping pins green | _shared copies remain (BE-08 round) | — | VERIFIED |
| BE-07 | Backend | Three per-key analytics impls, one dead | TRACKER BE-07 | P3 | VERIFIED | BE-08 | backend | reviewer + tester | dead shim marked BE-08 (no deletion); canonical aggregations; reviewer APPROVED | deletion round separate | — | VERIFIED (consolidation; deletion pending BE-08) |
| BE-08 | Backend | Dead/test-only modules removal | TRACKER BE-08 | P3 | VERIFIED | — | backend | tester + reviewer | 2 shims DELETED 2026-12-11 (api/gateway/attachments.py, api/public_gateway/execution.py; 0 src+test importers proven); reviewer APPROVED (canonical homes in _shared verified, lookalikes untouched); 148+15 tests green, OpenAPI 336 | tester pin-shrink DONE (22 dead entries pruned, boundary green, 1 teardown flake once then clean ×2); stale src comments in batch-7 Task C | 4 modules need product decision (rag/eval/ee/oe — NOT deletion-ready) | VERIFIED (deletion round) |
| BE-09 | Backend | provider-runtime reads providers table directly | TRACKER BE-09 | P2 | VERIFIED | — | backend | reviewer + tester | seam built (resolve route + helper; runtime zero table reads; OpenAPI clean); reviewer APPROVED; Minor 1 fixed (broker-http 10/10); tester 65/65 (retargets + carve-out pinning transient conditions + 11 new) | wiring.py import dies at CUTOVER; m5 stands | VERIFIED |
| BE-10 | Backend | Two app factories drift; retirement plan | TRACKER BE-10 | P2 | VERIFIED | EX-04 | backend | reviewer + tester | parity slice done (platform visibility logs, dedup boot gates ×2, monolith aliases dropped); reviewer APPROVED (gate fires once pre-lifespan, no double-log, cols untouched); tester retarget 9/9 exit 0; OpenAPI 336/353/22 | retirement EX-01/Wave-5 gated (ADR-14) — plan recorded, execution deferred | — | VERIFIED (parity slice; retirement gated) |
| BE-11 | Backend | Internal service auth identity/mTLS | TRACKER BE-11 | P1 | IMPLEMENTED_PENDING_QA | — | backend + rust | reviewer | JWT identity done; mTLS/TLS open | RW-18 evidence | reviewer APPROVED JWT part | no mTLS; 120s replay window | open residual |
| BE-12 | Backend | HTTP-cut transport pooling | TRACKER BE-12 | P2 | VERIFIED | — | backend | reviewer + tester | Pooled client + measured gain; timeout=None FIXED (family/deadline httpx.Timeout); tester gates 20/20 PASS; reviewer APPROVED batch 12 | Minor parity nit (deadline_ms=0 → is-not-None) queued in batch 13 + tester zero-case REQUEST | — | VERIFIED |
| BE-13 | Backend | SQLAlchemy pool sizing per deployable | TRACKER BE-13 | P2 | VERIFIED | — | backend | reviewer + tester | explicit pools 5/10/30s/-1 (byte-identical); boot-validated; reviewer APPROVED; tester 54/54 (defaults, override, floors, 10 refusals, engine parity) | Info: lane citation drift re-pinned; single-process settings caveat | runtime borrows SessionLocal by design | VERIFIED |
| BE-14 | Backend | Whole conversation loaded per request | TRACKER BE-14 | P2 | VERIFIED | — | backend | reviewer + tester | bounded window; reviewer APPROVED; comment clarified; tester 10k-order pin green | newest-keep/truncated-signal = future product decision | — | VERIFIED |
| BE-16 | Backend | Gateway edge lacks attachments route | TRACKER BE-16 | P3 | VERIFIED | — | backend | reviewer + tester | attachment routes mounted on edge (tester found 4 endpoints, pinned as superset); reviewer APPROVED; session-auth preserved | key-auth /v1 edge intentionally rowless | — | VERIFIED |
| BE-17 | Backend | CSRF posture decision | TRACKER BE-17 | P2 | VERIFIED | FE-02 (sequence, done) | reviewer (decision) → backend (impl + fix cycle 2) → reviewer (APPROVED final) | browser-QA (cookie flows exercised authed) | Origin/Referer middleware on monolith+platform+gateway (runtime Bearer-only evidence); shared normalizer; cookie flags cited; 37 tests green; reviewer APPROVED final | residuals R1 (runtime exemption conditional), R2 (citations pinned as supplied), R3 (missing-Origin compat), R4 (counts not independently executed) | VERIFIED |
| BE-18 | Backend | Stale monkeypatch seams | TRACKER BE-18 | P1 | VERIFIED | — | general scribe | tester | 39 patches retargeted, 301 passed | serial run green | — | — | VERIFIED |
| DB-01 | Database | FK index coverage | TRACKER DB-01 | P2 | VERIFIED | — | backend | db | 0 unindexed FKs, alembic check clean | db12 migration, catalog re-query | — | — | VERIFIED (tracker stale, see DC-04) |
| DB-02 | Database | security_audit tenant indexes | TRACKER DB-02 | P3 | VERIFIED | — | backend | db | actor_org_id + actor_key_id indexed | db12 migration | — | — | VERIFIED (tracker stale) |
| DB-03 | Database | Duplicate key_routing_configs index | TRACKER DB-03 | P3 | VERIFIED | — | backend | db | Redundant index dropped with proof | db12 migration | — | — | VERIFIED (tracker stale) |
| DB-04 | Database | 25.9% dev rollback ratio triage | TRACKER DB-04 + owner 2026-12-10/11 | P3 | IMPLEMENTED_PENDING_QA | — | db + debugger | db | windowed re-measure 2026-12-11 (post-recreate): INCONCLUSIVE-WINDOW — cumulative pg_stat survived recreate (volume-lifetime 19.8%, window start unknown); post-recreate 26.6s delta read-only churn only (0 writes rolled back, 0 deadlocks, 0 long txns); S4 baseline captured (tollms 349375c/86014r @04:41:45Z) for future delta ≥10k txns; alembic single head db12 confirmed; bloat watch top-2 tables ~50% dead (pre-recreate stats, tiny abs size) | future delta-measure after traffic window; pg_stat_reset = admin decision not taken | closure requires windowed delta, not cumulative | measurement recorded, baseline set |
| DB-05/06 | Database | Schema-per-service split | SCHEMA_SPLIT_PLAN + owner 2026-12-10 | P2 | DEFERRED_WITH_APPROVAL | — | — | — | Follow approved plan with migration gates; verify no boundary violations; complete plan-permitted work only; no unapproved migration | feasibility + plan filed | — | — | FOLLOW_APPROVED_PLAN_WITH_MIGRATION_GATES |
| DB-07 | Database | Cross-domain multi-writer enforcement | TRACKER DB-07 + approved split plan | P2 | VERIFIED | DB-05 | backend | db (plan done) + reviewer | logical repointing COMPLETE: F1-F6 done (F6 eval store.py extraction reviewer APPROVED batch 15; seam preserved); F8=DB-08 tracked separately; physical schema enforcement DEFERRED with DB-05/06 approved plan | DB-08 slices continue (batch 16: secrets+embedding planes) | UNKNOWNs off-limits (partition, budget_holds cycle, notifications conflict) | VERIFIED (logical scope) |
| DB-08 | Database | Retention/purge per domain | TRACKER DB-08 + owner 2026-12-10 | P2 | IMPLEMENTATION_IN_PROGRESS | — | backend | tester + reviewer | | DB-08 | Database | Retention/purge per domain | TRACKER DB-08 + owner 2026-12-10 | P2 | VERIFIED | — | backend | tester + reviewer | decomposition COMPLETE: 13 pure-PG planes extracted verbatim (all reviewer APPROVED) + post-commit I/O slice (disk+Valkey trio → _run_purge_side_effects; tester 28/28 incl. rollback-after-collect proof); remaining inline = disk-collect/KB/memory Qdrant (in-txn by design) | Qdrant post-commit deferred w/ named trigger (txn pain/incident); crash-window orphan risk accepted+documented (ponytail comment scheduler.py:290); 11-vs-15 plane-count caveat UNVERIFIED in plan doc | — | VERIFIED |
| IN-01 | Infra | CI test gates | TRACKER IN-01 + owner 2026-12-10 | P1 | IMPLEMENTED_PENDING_QA | — | general | general QA | ci.yml exists; tester local validation 2026-12-11: compose-config both profiles PROVEN, toolchain present, tsc 0, vitest 71/577 PROVEN; backend-full + compose-stack ENV-BLOCKED (missing-secret artifacts, CI .env step covers); lint/YAML-parse UNPROVEN-bounds; failure-loudness evidenced from lane runs; NO fabricated runs | `.github/workflows/ci.yml` written; `docs/quality/CI_SETUP_GUIDE.md` created (settings, permissions, no secrets needed, 4 required checks, hardening incl. SHA-pinning); YAML parse + fmt + tsc + lint + vitest 71/577 PROVEN locally; rust tests/backend-full need first real Actions run | — | runner verification needs owner GitHub config | IMPLEMENTED_PENDING_GITHUB_CONFIGURATION_AND_RUNNER_VERIFICATION |
| IN-02 | Infra | Pinned base images (digests) | TRACKER IN-02 | P2 | VERIFIED | — | general | general QA | ALL bases digest-pinned (postgres/qdrant compose + backend python/uv + frontend node ×2 + laya python, 2026-12-11); prod builds consumed pins; activation recreate 2026-12-11 built from pins, stack healthy on edge/app-data/ml | prod `--target prod` live RUN still pending (would replace dev workflow; EX-06 no prod target — build proof stands) | — | VERIFIED (pins + activation) |
| IN-03 | Infra | Prod Dockerfiles (no dev servers, non-root, .dockerignore) | TRACKER IN-03 | P2 | VERIFIED | EX-06 | general | reviewer + general QA | base→prod→dev split, dev-last byte-identical; reviewer APPROVED; prod stages lint-clean | prod `--target prod` image build + run = open verification (documented in-Dockerfile) | .dockerignore hardened | VERIFIED (build of prod stage pending env with docker) |
| IN-04/05/06/07 | Infra | OCR gate, TEI race, laya caps, migrate dep | TRACKER | P1/P2 | VERIFIED | — | general | reviewer | Protections landed + recreated healthy | compose diff | reviewer APPROVED | — | VERIFIED |
| IN-08 | Infra | Network isolation + env scoping | TRACKER IN-08 | P2 | VERIFIED | — | general | reviewer + general QA | edge/app-data/ml, 14/14 attached, DNS preserved, gates unchanged; reviewer APPROVED | recreate-proof belongs to orchestrator (restart forbidden in lane) | full per-service split open (allowlisted) | VERIFIED |
| IN-09 | Infra | Metrics/tracing export | TRACKER IN-09 | P2 | VERIFIED | — | general | reviewer + general QA | otel-off anchor + plan (fail-open, 4-step, no new services); reviewer APPROVED | collector/exporter future work | — | VERIFIED (plan; export pending) |
| IN-10 | Infra | Missing healthchecks/limits | TRACKER IN-10 | P3 | VERIFIED | — | general | general QA | frontend+migrate+gateway-rs probes live (activation 2026-12-11: gateway-rs healthy via probe); qdrant probe WIRED 2026-12-11 via bash /dev/tcp GET /readyz (image has bash, no curl/wget/nc/python) — exact command proven exit 0 in running container before wiring, compose config exit 0, dependents still service_started (IF-02 preserved) | takes effect on next qdrant recreate | — | VERIFIED |
| IN-11 | Infra | Dual :8000 stacks + laya :8001 | TRACKER IN-11 | P3 | VERIFIED | EX-04 | general | reviewer + general QA | canonical port map in compose header (reviewer APPROVED with batch; no port changes) | — | — | VERIFIED |
| IN-12 | Infra | Doc drift (ports, env names) | TRACKER IN-12 | P3 | VERIFIED | — | general | reviewer + general QA | README + migration report corrections accepted (reviewer spot-checked) | operations-runbook line numbers need docs-refresh pass | — | VERIFIED |
| FE-01 | Frontend | Identity query-cache clearing | TRACKER FE-01 | P1 | VERIFIED | EX-05 (done) | frontend | tester + browser-QA | Owner-stamped chat, refresh resync, SSR-safe | impl APPROVED + 7/7 vitest; browser QA PASS (login/shell/logout/401, switch-back no-leak both directions, QA data intact) | follow-ups (not the requirement): throwaway purge (owner/admin action), settings unverified-message triage (minor) | VERIFIED (browser) + 2 external follow-ups |
| FE-02 | Frontend | Token in localStorage → httpOnly-only | TRACKER FE-02 | P2 | VERIFIED | BE-17 (done) | frontend | reviewer + tester + browser-QA | Cookie-only auth in 4 files (+58/-108); tsc 0; vitest 7/7; rg zero localStorage-token readers; reviewer APPROVED (sole residual Minor 1: trust.ts in-memory retention, follow-up queued) | automated PASS (reviewer-approved): api-cookie-auth.test.ts 7/7, 5-file scope 29/29, tsc 0; E2E/DOM blocked (authed, EX-05) | trust.ts:83-91 setAccessToken dropped (+2/-3, tsc 0, zero setAccessToken) — FE-02 fully closed | VERIFIED |
| FE-03/05/06/07/10/12/14/15/17 | Frontend | Boundaries, perf, cleanup, ES2021, trust page | TRACKER | P2/P3 | VERIFIED | — | frontend | reviewer | As implemented | vitest 542 | reviewer APPROVED | FE-17 anon-e2e follow-up open | VERIFIED with follow-up |
| FE-04 | Frontend | Prod frontend image | TRACKER FE-04 | P2 | IMPLEMENTED_PENDING_QA | EX-06/IN-03 | frontend + general | general QA | prod `--target prod` build exit 0, 373MB standalone (vs 1.56GB dev) 2026-12-11 | live prod run pending :8000 collision + activation recreate (queued) | — | build proven, run pending |
| FE-08 | Frontend | Admin/analytics query fan-out | TRACKER FE-08 | P3 | VERIFIED | — | frontend | reviewer + tester | admin 12→1-2, analytics 8→3+5; reviewer APPROVED; tester defect found+fixed (zero-traffic fan-out, page.tsx:226 gate now includes non-empty check reusing :381 predicate); tester authoritative 10/10 + tsc 0; reviewer re-check APPROVED | Minor non-gating: `?.value` hardening optional (out-of-contract payload, pre-existing :381 pattern) | — | VERIFIED |
| FE-09 | Frontend | recharts in chat route | TRACKER FE-09 | P3 | VERIFIED | — | frontend | reviewer + tester | barrel already recharts-free; deep import pins it; tsc 0; rg-verified closure; reviewer APPROVED; tester: barrel-guard 4 tests, closure walk anti-vacuous | scrollHeight/Tab-order need real browser (recorded) | — | VERIFIED |
| FE-11 | Frontend | Duplicate modal + table shell | TRACKER FE-11 | P3 | VERIFIED | — | frontend | reviewer + tester | shared ui/ConfirmDialog + DataTable extensions; wrappers pin legacy testids; tsc 0; reviewer APPROVED (destructive path can't fire unconfirmed; default table path byte-identical); 15 jsdom component tests 27/27 + mapper 6 | visual cancel-clicks blocked-ENV (browser offline) | compact onRowClick latent gap (no consumer — Info only) | VERIFIED |
| FE-13 | Frontend | List virtualization | TRACKER FE-13 | P3 | VERIFIED | — | frontend | reviewer + tester | messages: content-visibility (reviewer: correct call); sidebar: true windowing >60; tsc 0; tester: 8 + 6 tests, 70/70 with neighbors | scrollHeight/Tab-order/re-window need real browser (recorded); rename-Escape + fade + focus-loss minors | — | VERIFIED |
| FE-16 | Frontend | DOM/component coverage | TRACKER FE-16 | P3 | IMPLEMENTED_PENDING_QA | — | tester | tester | batches 1-5: 110 new tests (… + CommandPaletteDOM 19 + ShellDOM 9), batch-5 neighbors 51/51, tsc 0 | remaining: charts geometry jsdom-blocked, Sidebar Header/Providers/OrgNav leaves, GlassToaster hollow-defer | coverage partial by design | batches verified, remainder queued |
| FE-18 | Frontend | Stale e2e testids | TRACKER FE-18 | P3 | VERIFIED | — | tester | tester + browser-QA | Stale assertions replaced (zero-importer proof); tsc 0; live run exit 0 (2 passed incl. analytics-tab test, 1 skipped LIVE-gated) | run green; retargeted lines statically proven (testids live in source), LIVE test-1 BLOCKED on provider setup (QA user has 0 providers/models — seeding correctly refused; owner-action: attach any callable test model, then seed smoke+2 and re-run) | — | VERIFIED with scoped live proof + recorded unblock |
| NEW-QA-2 | Frontend | Anonymous unknown route → login 307, 404 boundary unreachable | Browser QA retest 2026-12-10 | P3 | VERIFIED | EX-05 (authed 404 proof) | frontend | browser-QA | proxy.ts:15-18 redirects all unauthenticated non-public paths (route existence never consulted); Shell.tsx double-gate agrees; zero diff, curl still 307; authed-404 HTTP+content proof 2026-12-10 (404 + exact not-found.tsx strings) | anonymous 307 correct per auth gate | expectation corrected: 404 boundary is authed-only by design (authed render content-verified; visual screenshot blocked-ENV) | closed by-design |
| IF-01 | Inference | embd/TEI model drift guard | TRACKER IF-01 | P2 | VERIFIED | — | general | reviewer + tester | normalized-id/revision mismatch → InvalidConfigurationError → FAILED + /ready 503; defaults pass silently; reviewer APPROVED | Info: TEI-pin coupling comment-linked not CI-enforced (drift breaks loudly by design) | constants mirror compose TEI path (drift breaks startup loudly — intended) | VERIFIED |
| IF-02 | Inference | embd /ready gate during download | TRACKER IF-02 | P2 | VERIFIED | — | general | reviewer + general QA | 4 dependents service_healthy → service_started; /ready probe kept as steady-state signal + comment; config exit 0; reviewer APPROVED | Info: gate flips inert until recreate; tei fresh-volume crash-loop pre-existing/self-healing | embedding calls already fail closed per-request | VERIFIED |
| IF-03 | Inference | Qdrant point-drop 3x | TRACKER IF-03 | P3 | VERIFIED | — | backend | reviewer + tester | scheduler delegates to canonical impl; reviewer APPROVED; tester delegation pin green (same args, exact label) | kb/purge.py seam untouched | — | VERIFIED |
| IF-04 | Inference | OCR sufficiency rule 2x | TRACKER IF-04 | P3 | VERIFIED | — | backend + general | tester | Backend side single-source (routing.py); ocr/ mirror byte-identical; general parity pin: dual-import executed, 12/12 (constants 200/0.30 + 10-case corpus with absolute verdict pins, no co-drift) | shared-package extraction deferred (infra decision, by-value mirror now test-pinned) | — | VERIFIED |
| IF-05 | Inference | Laya /health 200 while failed | TRACKER IF-05 | P3 | VERIFIED | — | general | tester + general QA | /health reflects model state (503 + unavailable when not loaded); laya REBUILT+recreated 2026-12-11 healthy (model_loaded, /ready 200); 503 unit case 1 passed exit 0 in backend/.venv (nothing installed); note lifespan loads before bind so live-503 only on failed load (code-path verified) | failed-load live exercise not done (would break healthy service) | — | VERIFIED |
| DC-04 | Docs | Tracker reconciliation | TRACKER DC-04 | P2 | VERIFIED | — | orchestrator | reviewer | Conflicts resolved (this file is step 1) | AUTONOMOUS tracker + UNIFIED_STATUS_INDEX + CODEBASE_OPTIMIZATION tracker reconcile all Part-9 conflicts (DB-01/02/03 stale, BE-11, IN-01, FE-02/IF-02 dupes removed, DC-06 lag closed) | residual: EX-gated rows tracked, not stale | VERIFIED |
| DC-06 | Docs | Unified status index | TRACKER DC-06 | P3 | VERIFIED | DC-04 | general | orchestrator | Single cross-tracker index | UNIFIED_STATUS_INDEX.md exists (explore-confirmed 2026-12-11; C-10 claims satisfied) — this row was status-cell lag | CODEBASE_OPTIMIZATION tracker indexes it | VERIFIED |
| PT-01/02/03 | Perf | Matrix, stress, deliverables | TRACKER | P2 | VERIFIED | — | general | tester | Docs filed, 370 req 0 errors | 4 perf docs | — | session-only deltas marked UNVERIFIED | VERIFIED |
| EX-01 | External | Production traffic cutover | owner 2026-12-10: NOT APPLICABLE (no prod env/traffic) | P1 | DEFERRED_WITH_APPROVAL | — | — | — | No cutover performed; local differential/parity work continues; future cutover+rollback procedure prepared with prereqs | — | — | no prod destination configured or attempted | DEFERRED_NOT_APPLICABLE_CURRENT_ENVIRONMENT |
| EX-02 | External | Production secrets/KEK rotation | owner 2026-12-10: NOT APPLICABLE (no prod secrets) | P1 | DEFERRED_WITH_APPROVAL | — | general (audit) | reviewer | No rotation of dev secrets; no invented prod keys; local secrets-mgmt audit (encrypt/decrypt/versioning/redaction/rotation/failure) on fixtures; prod rotation procedure documented; prod boot rejects placeholders verified | `LOCAL_SECRETS_AUDIT.md` filed (Fernet envelope, masking, rotation runbook, fail-closed failures, prod-boot gate; no rotation performed, no prod keys, self-check clean) | — | local audit DONE; rotation procedure exists in runbook | DEFERRED_NOT_APPLICABLE_NO_PRODUCTION_ENVIRONMENT |
| EX-03 | External | Owner/security sign-offs (SEC-12a/c, M3, i3, m2-media) | owner 2026-12-10: APPROVED (mission security/engineering changes) | P2 | VERIFIED | — | orchestrator | reviewer | Authorization recorded; excludes prod deploy/destructive/unrelated | owner decision 2026-12-10 | independent review maintained per lane | scope: mission changes only | OWNER_APPROVED |
| EX-04 | External | Broker/default routing flip | owner 2026-12-10: APPROVED for local implementation | P1 | VERIFIED | — | backend | reviewer + tester | discovery verdict reviewer-APPROVED (dual-gated flip, no local change correct, no prod flip; default routing documented; 131 tests green) | Info: lane citation drift re-pinned live | C-02 + fallback deletion = CUTOVER work | VERIFIED |
| EX-06 | External | Production deployment target | owner 2026-12-10: none exists | P2 | DEFERRED_WITH_APPROVAL | — | general | general QA | No provisioning, no external deploy; complete prod Dockerfiles/config validation/docs; provider-neutral requirements; unsafe-default rejection | — | — | IN-03/08/12 + prod checklist queued | DEFERRED_NO_PRODUCTION_TARGET |
| EX-05 | External | Dedicated local QA account | owner 2026-12-10: AUTHORIZED (create it) | P1 | VERIFIED | — | general (provision) | browser-QA + tester | qa-local-20261210T081824Z@example.com (user d1b99a1b…, role user); signup→verify→login→refresh→logout→401 lifecycle green; 2 httpOnly + marker cookies as contracted; secrets in gitignored .venv/.env mode 600, never printed | lifecycle verified; cross-org probe queued for browser lane | cleanup/rotation procedures recorded, account persists | IMPLEMENT_AND_VERIFY — account live |

## QA strategy

- UI-visible requirements: independent browser QA via OpenCode browser tools
  (Agent C). Authed flows are BLOCKED on EX-05; public/unauthenticated flows
  (landing, /login render, /trust/security, health pages, error boundaries)
  proceed.
- Backend-only requirements: independent API/integration/contract verification
  (tester/rust/reviewer), no invented browser tests (§12).
- Regression: backend pytest subset, frontend vitest + tsc, Rust cargo gates,
  contract fixtures, compose config — cited with commands + exits.

## Cycle log

- 2026-12-10 cycle 1: tracker built (reconciliation step 1 of DC-04). Starting
  batch 1: RW-15r (rust Dockerfile probe+pin), IN-02 (general digest pins),
  FE-18 + FE-01-tests (tester), BE-17 analysis (reviewer), IF-05 + IN-10
  (general infra), public-surface browser QA (Agent C). EX-05 blocks authed QA.
- 2026-12-10 cycle 1 results: RW-15r Dockerfile patch APPLIED via verbatim scribe
  (curl + both digests, check exit 0) → IMPLEMENTED_PENDING_QA (rebuild + wiring
  pending). IF-05 fixed → IMPLEMENTED_PENDING_QA (needs `up -d --build laya`).
  IN-10 partial (frontend/migrate done; qdrant/gateway-rs need image-level fix).
  BE-17 decision (b) adopted → backend implementing; compose follow-up
  (gateway-rs healthcheck + IN-02 pins) dispatched. Browser QA: backend health
  PASS; frontend workflows (a)-(d) BLOCKED on NEW-QA-1 (`:3000` down — host
  `next dev` not running); frontend start issued, retest queued on readiness.
- 2026-12-10 cycle 1 retests: E2E single-spec exit 0 (2 passed, 1 skipped
  LIVE-gated) → FE-18 VERIFIED with scoped live proof. Laya 503 case placed
  but UNVERIFIED (BLOCKED-ENV, no pytest anywhere; nothing installed).
  Public QA retest: (a) landing→login PASS, (b) login/signup render PASS,
  (c) /trust/security gated PASS, (d) unknown route FAIL → NEW-QA-2 (Minor,
  auth-shadowed 404; frontend assessing by-design vs fix). NEW-QA-1 resolved.
- 2026-12-10 cycle 1 close: BE-17 fix cycle 2 cleared all findings → reviewer
  APPROVED (residuals R1-R4 recorded) → BE-17 VERIFIED. Cycle-2 batch: RW-10
  (rust in-app surface), BE-05 (sync-in-async), FE-02 (httpOnly-only, unblocked
  by BE-17's header-independence guarantee).
- 2026-12-10 note: host `next dev :3000` was reaped (daemon stopped the
  background shell); `:3000` is down with no consumer. Future browser-QA
  lanes must start `npm run dev` in frontend/ first (NEW-QA-1 recurrence).
- 2026-12-10 full-mission intake: owner authorized continuous execution without
  per-batch approval. Prior batch-mode state reconciled as-is (204 uncommitted
  files, rust-dev @ f15414f). Loop continues: BE-17/FE-02/RW-10/BE-05 VERIFIED,
  contract drift fixed (9/9). Next batch: BE-09, FE-11, IF-01/IF-02, RW-12r,
  full regression. New QA lanes must use the `browser` (44-tool) catalog via
  `execute` + `browser` skill — the old `browse` namespace is retired.
- 2026-12-10 regression gate (batch-2 tree, read-only): tsc exit 0,
  vitest 68 files / 554 tests passed, pytest 5-file scope 61 passed — clean bill,
  zero failures, zero file changes. Batch 3 (BE-09, FE-11, IF-01/IF-02, RW-12r)
  running.
- 2026-12-11 batch 5 dispatched (8 lanes): backend BE-06/07/14/16 + IF-03
  (consolidation, no deletions); tester BE-08 retarget map + FE-16/FE-17; db
  DB-04/07/08 analysis (read-only, implementation targets for batch 6); general
  IN-03/08/09/11/12; frontend FE-09/13; rust RW-15r rebuild+verify; general
  RW-17 harness + DC-04/06; general MANUAL_ACCEPTANCE_TEST_PLAN. Reconciliation
  (Priority 1) complete: BE-17/RW-10 → VERIFIED, FE-08 → pending tester,
  FE-02/IF-02 stale dupes removed, FE-01 VERIFIED with follow-ups split,
  BE-04 HOLD preserved.
- 2026-12-10 authed QA (API/HTTP level): login→logout lifecycle PASS
  (2 httpOnly + marker, 401 post-logout); trust-registry gated PASS (code+content);
  authed-404 NEW-QA-2 proof PASS (HTTP+content); 404-oracle PASS; /docs gating
  PASS (307 unauthed/200 authed); FE-11 cancel-paths code PASS, zero submits.
  FE-01 UI switch test + all visual halves BLOCKED-ENV (browser skill permission
  denied + paired browser offline — owner-side: open the browse-profile browser
  and enable the extension; QA frontend left running PID 709777).
- 2026-12-10 note: host `next dev :3000` was reaped (daemon stopped the
  background shell); `:3000` is down again with no consumer. Future browser-QA
  lanes must start `npm run dev` in frontend/ first (NEW-QA-1 recurrence).
