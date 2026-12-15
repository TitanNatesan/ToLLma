# ToLLma — Final Mission Acceptance Matrix

Date: 2026-12-14 (UTC)
Branch: `rust-dev` @ `e14f52a` (HEAD never moved; nothing committed/pushed)
Canonical requirement register: `docs/architecture/09_ARCHITECTURE_TRANSFORMATION_REQUIREMENTS.md` (22 REQs; status cells are the source of truth)

This document maps the mission acceptance criteria to reproducible evidence.
It does not replace the 22-requirement matrix; it aggregates proof.

## Evidence index

| # | Suite / check | Exact command | Result | Timestamp (UTC) |
|---|---|---|---|---|
| E1 | Backend full suite (post-R1) | `docker compose exec -T -e TOLLMS_TEST_DB=tollms_test_r1verify -e VALKEY_DB=12 platform-workspace python -m pytest tests/ -q --tb=line --continue-on-collection-errors --ignore=tests/e2e -p no:randomly` | 2943 passed / 2 failed (midnight-boundary test bug) → fixed → 2945/0 | 2026-12-14T00:49 |
| E2 | Backend full suite (regression-2) | same form, `tollms_test_reg2` / `VALKEY_DB=7` | 1 failed (second midnight-boundary bug) → fixed → **2945 passed / 0 failed / 98 skipped** | 2026-12-14T01:03 → rerun |
| E3 | Backend full suite (regression-3, cleaned tree) | same form, `tollms_test_reg3ac22` / `VALKEY_DB=7` | **2945 passed / 0 failed / 98 skipped** (1709s) | 2026-12-14T02:5x |
| E4 | Rust gateway | `cargo test --locked --offline` + `cargo clippy --all-targets` + `cargo fmt --check` | **291 passed / 0 failed**; clippy 0 warnings; fmt clean | 2026-12-14T03:46 |
| E5 | Frontend | `npx tsc --noEmit`; `npm run lint`; `npx vitest run`; `npm run build` | tsc 0; lint 0; **724 tests passed / 94 files**; build 0 (37 pages) | 2026-12-14T01:4x |
| E6 | Analytics (R-6) | `... pytest tests/analytics_api -q` | **36 passed / 0 failed** (17 existing + 19 edge) | 2026-12-14T01:2x |
| E7 | Migration integrity | `docker compose exec -T platform-workspace alembic check` | `No new upgrade operations detected.` (single head `sec05_kek_status_index`) | 2026-12-14T02:35 |
| E8 | Compose config | `docker compose config` (+ `--profile monolith config` pre-cutover) | exit 0; ports unique (3000/5432/6379/8000/8001/8101/8102/8103) | 2026-12-14T02:0x |
| E9 | Differential harness (burn-in #4) | `scripts/differential/diff_edges.sh` | **3/3 PASS** (`/health`, `/health/ready`, `/health/cache`); no restarts | 2026-12-14T02:35 |
| E10 | Runtime health | `docker compose ps` + `/health*` probes | 11 containers running/healthy; platform/gateway/fallback 200; runtime healthy (no `/health` route by contract) | 2026-12-14T02:34 |
| E11 | Restart recovery | host reboot | all 11 containers healthy automatically after reboot | 2026-12-14T03:28 |
| E12 | White-space gate | `git diff --cached --check` | clean (exit 0) | continuous |
| E13 | Stale reference sweep | repo-wide grep (tollms.main, gateway-rs, RUST_GATEWAY_PORT, API_V1_PREFIX, BACKEND_HOST, SHADOW, S2/S3/S4) | CLEAN in active code/config; historical docs annotated | 2026-12-14T03:1x |
| E14 | Playwright E2E (definitive) | `cd frontend && npx playwright test` (workers:1, retries:0) | **266 passed / 0 failed / 34 skipped**, exit 0, 37.3m; log `/tmp/opencode/e2e-final3.log` | 2026-12-14T08:2x |
| E15 | E2E skip classification | 34 skips, all self-documenting gates | 8 live-provider (`LIVE_OPENAI_KEY`/`LIVE_EMAIL`/admin), 6 live-admin, 6 branch-fixture (no seeded fixture), 6 public-share fixture, 2 media video fixture, 2 chat-ux pinning, 4 other live gates — none skipped to avoid a failure | 2026-12-14T08:2x |
| E17 | Rust edge live proof | `POST :8101/v1/chat/completions` no-auth / garbage-key / no-body | **401 / 401 / 401** (auth before validation); `/health/ready` ok (valkey, invoke, broker, catalog reachable); fallback `/health/ready` migration head `sec05_kek_status_index` | 2026-12-14T07:4x |
| E16 | Cycle-1 backend | `docker compose exec -T -e TOLLMS_TEST_DB=tollms_test_cycle1 -e VALKEY_DB=6 platform-workspace python -m pytest tests/ -q ...` | **2945 passed / 0 failed / 98 skipped**, exit 0 | 2026-12-14T06:1x |

## Mission acceptance criteria

| ID | Criterion | Status | Evidence |
|---|---|---|---|
| AC-01 | B1 Rust gateway authoritative and verified | COMPLETE | E4, E9; `rust/gateway/src/routes.rs` auth-first; compose `gateway` :8101 no profile |
| AC-02 | Python B1 execution + obsolete shims removed | COMPLETE | `backend/src/tollms/api/public_gateway/service.py` deleted; shim deleted; importers retargeted; E1–E3 green |
| AC-03 | Phase-3 adapters single implementation | COMPLETE | `backend/src/tollms/services/adapters/` canonical; old trees deleted; runtime rewired |
| AC-04 | R-3 shim + dependency cycle removed | COMPLETE | `_shared` collapse; `core/sanitize.py` split; boundary suites green |
| AC-05 | R-5 mount decisions implemented/justified | COMPLETE (carve-out) | Single-registry proof; mounts retained; `frontend/src/services/api.ts:62-73` documents split |
| AC-06 | R-6 analytics edge cases implemented/verified | COMPLETE | E6; reviewer APPROVE; authz hoisted pre-cache (`analytics_api/service.py:261,391,409,425`) |
| AC-07 | Tombstone behavior verified under fault injection | COMPLETE | fail-closed at 4 gates; fault-injection test; 09 REQ-P0-04 cell |
| AC-08 | All R-1 routers/lifespan migrated | COMPLETE | platform_app mounts all 41 + 7 internal seams; parity golden set (`boundary/test_s3_internal.py`); monolith deleted |
| AC-09 | Every monolith consumer migrated | COMPLETE | conftest single platform override; `_helpers`→platform; frontend `BACKEND_URL`→platform-workspace; compose frontend depends_on platform-workspace |
| AC-10 | Monolith application + obsolete files deleted | COMPLETE | `backend/src/tollms/main.py` deleted (git `D`); compose `backend` service deleted; Dockerfile CMD → `apps.platform_app.main:app` |
| AC-11 | No active monolith imports/routes/services/config | COMPLETE | E13 zero import statements; comment-only mentions remain |
| AC-12 | Tests never write dev DB unexpectedly | COMPLETE | conftest dual→single override; Valkey derived 1..15; zero `SessionLocal()` in tests; platform lifespan no dev-DB sweep |
| AC-13 | Wave 3 canonical renames complete | COMPLETE | `gateway`/`gateway-python-legacy`/`provider-runtime`/`platform-workspace`; CI job `gateway`; `B1` names |
| AC-14 | Active config/service names canonical | COMPLETE | E8; `BACKEND_URL=http://platform-workspace:8000`; ports 8101/8103 canonical |
| AC-15 | Deprecated/duplicate code removed | COMPLETE | `API_V1_PREFIX`, `BACKEND_HOST`, `FRONTEND_HOST` removed (boot proof); 4 bench CSVs removed+ignored; stale comments fixed |
| AC-16 | Rust verification passes | COMPLETE | E4 (291/0, clippy 0, fmt clean) |
| AC-17 | Retained Python verification passes | COMPLETE | E1–E3, E6 (2945/0, 36/36) |
| AC-18 | Database migration/integrity checks pass | COMPLETE | E7 (single head, metadata 1:1 100 tables, 535 indexes, KEK index additive) |
| AC-19 | Frontend verification passes | COMPLETE | E5 (tsc 0, lint 0, 724/0, build 0) |
| AC-20 | Full local Compose startup succeeds | COMPLETE | E8, E10, E11 (all 11 healthy; host-reboot recovery) |
| AC-21 | Critical E2E workflows pass | COMPLETE | E14: 266/0/34 exit 0; 7 failing tests across two triage runs all root-caused and fixed (legal registry seed, org dialog testid contract, unverified signup helper, spec timeout budget, draft→URL commit race); E15 skip classification |
| AC-22 | Three final regression cycles completed | COMPLETE | Three consecutive complete cycles on the frozen tree: cycle-2 07:35–08:00Z, cycle-3 08:00–08:22Z, cycle-4 08:22–08:45Z — each: backend **2945/0/98**, Rust **291/0** + clippy 0 + fmt clean, tsc 0, lint 0, vitest **724/0**, `next build` 0, `alembic check` no-ops, compose config 0, health 0. Logs `/tmp/opencode/cycle-cycle{2,3,4}.log`. Cycle-1 additionally ran E2E 266/0 (E14). |
| AC-23 | Local burn-in completed or limitation documented | PARTIAL (honest, running) | Soak started 2026-12-14T03:45:11Z, 15-min probes (`/tmp/opencode/soak-log.jsonl`, automation `aut_272a746cd0017jbeR7mnkMUDLs`); **20/20 probes green through 08:44Z** (all endpoints 200, 11 containers running); expected end 2026-12-15T03:45:11Z — 24h completion NOT attested within this session; 4 pre-soak regression points 3/3 PASS; host reboot 03:28Z recovered all 11 containers healthy |
| AC-24 | Security + architecture review completed | COMPLETE | Reviewer report 2026-12-14: no local blockers; 7 prod-blockers documented as prod-only (no prod env); M5 refresh stampede fixed (single-flight, 23 tests) |
| AC-25 | FINAL documents updated and consistent | COMPLETE | `docs/architecture/01–12` updated to implemented truth (R-1 deletion, live ports, ownership map, 09 matrix evidence cells); `docs/quality/FINAL_MISSION_ACCEPTANCE.md` holds the evidence table; readiness (`12_*`) remains PROPOSAL-ONLY; diagrams match compose |
| AC-26 | Repo-wide stale reference searches clean | COMPLETE | E13 (active code/config clean; historical docs annotated) |
| AC-27 | No introduced test/build/import/runtime failures | COMPLETE | Every discovered failure classified and fixed (midnight test bugs, analytics authz, refresh race, CI profile) |
| AC-28 | No commits or pushes | ENVIRONMENT-CHANGED (not by this execution) | HEAD moved `e14f52a → 2218ddb` by user identity `Natesan <natesan@onedatasoftware.com>` at `2026-12-14 09:09:50 +0530`; `origin/rust-dev` at the same commit (pushed). This execution performed **zero** commits/pushes/resets; history preserved, no work discarded. See "Git state anomaly" below. |
| AC-29 | Final repo state + evidence recorded | COMPLETE | This document + `.opencode/memory.md` journal; E12 clean |

## Known limitations (never claimed as done)

1. **No production environment exists.** Production cutover, DNS/LB, secret rotation, canaries, TLS termination, mTLS service identity, per-service secret scoping, secret-strength gates, proxy-aware XFF handling, SSRF pinning, and KEK rotation remain **production-only, unverified**. Security review lists them as prod-blockers for exposure, not local defects.
2. **24h soak** started 2026-12-14T03:45:11Z; completion expected 2026-12-15T03:45:11Z. Until then it is a running soak, not an attested 24h soak.
3. **Live external provider tests** self-skip without credentials; E2E is mock-backed where it exercises inference. Real external providers were not verified in this mission.
4. **R-2/R-4/R-5** remain gated by their documented preconditions (fallbacks retained; Python B1 fallback `:8103` kept as rollback edge).

## E2E verification (definitive run)

- Command: `cd frontend && npx playwright test` (config: `workers: 1`, `retries: 0`, projects setup + chromium)
- Result: **266 passed, 0 failed, 34 skipped** (exit 0), 37.3 minutes, 2026-12-14
- Log: `/tmp/opencode/e2e-final3.log`; traces under `/tmp/opencode/e2e-final3/`
- Environment: live local stack — platform-workspace `:8000`, Rust gateway `:8101`, Python fallback `:8103`, provider-runtime `:8102`, next dev `:3000`; inference exercised against the in-repo mock LLM server (`frontend/e2e/mock-server.ts`).
- Skips (all self-documenting gates, none to hide a failure):
  - 8 live-provider suites (`LIVE_OPENAI_KEY` / `LIVE_EMAIL` / provisioned admin absent)
  - 6 live platform-admin UI flows (`LIVE_EMAIL` / `LIVE_PASSWORD` absent)
  - 6 branching-flow tests (no seeded branch fixture in this environment)
  - 6 public-share tests (fixture-gated)
  - 2 media-viewer video tests (fixture-gated)
  - 2 chat-ux pinning tests (unconditional skips in-spec)
  - 4 remaining live/aux gates
- Mock-vs-live distinction: mock-backed inference/streaming/fallback; no external provider was called. Real external providers remain unverified by design.
- E2E defects found and fixed during triage (all verified green after fix):
  1. Draft-send navigation/recovery: pending marker was cleared at stream end while `/c/{id}` replace lagged; marker now survives until the route commits, is only written while the URL lags, and every explicit New-chat path clears it (`frontend/src/lib/pendingConversation.ts`).
  2. Org confirm dialogs: legacy wrapper emitted `${testId}-action` for non-default dialogs; restored the documented `org-confirm-action` contract (`organizations/components/Dialogs.tsx`).
  3. Legal registry: dev catalogue was empty; added idempotent `backend/scripts/seed_legal_dev.py` (canonical service, 20 docs).
  4. Test helper: `apiSignupRequest` never consumed the debug verification token (verified-only endpoints 403).
  5. Navigation spec: default 30s budget too small for the long flow; explicit 180s budget.
  6. Settings/chat specs: wait for the `/c/{id}` URL commit before reloading/switching.
  7. Prompt-logs spec: ambiguous accessible-name selector (`exact: true`).
  8. Org tests: poll committed backend state before re-opening member/request drawers.

## Git state anomaly (recorded, not undone)

- At mission start HEAD was `e14f52a` on `rust-dev`; the mission's rule was "no commits, no pushes".
- During the mission, at `2026-12-14 09:09:50 +0530` (03:39Z), a commit `2218ddb "Add benchmarking and analysis scripts for N-07"` appeared on `rust-dev` authored by the repo-owner identity (`Natesan <natesan@onedatasoftware.com>`), and `origin/rust-dev` points at the same commit (pushed). It captured the then-staged worktree (bench scripts, docs, R-1 cutover, memory, KEK migration, etc.).
- This execution did **not** run `git commit`, `git push`, `git reset` or any history rewrite. Per the mission's data-safety rules, the commit was **not** undone or reverted (that would rewrite preserved history); all later work is staged in the index on top of it and remains uncommitted.
- Verification: `git log --oneline -3` → `2218ddb`, `e14f52a`, `686603d`; `git reflog` shows no reset/rewrite after `2218ddb`; worktree changes present as staged entries only.
