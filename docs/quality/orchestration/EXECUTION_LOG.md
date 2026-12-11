# EXECUTION_LOG.md — append-only

## 2026-11-27 — Mission resume (continuity + test-fix-retest + acceptance)
- Recovered state: branch `rust-dev` @ `d554d53`; `org` @ `54956e3` untouched (read-only).
- Stack verified Up: postgres, valkey, platform-py (:8000), gateway-py (:8101), runtime-py (:8102), embd/ocr/laya, qdrant; frontend `next dev` running (pid 1149880).
- Alembic: head `1cc5e1d21232`, `alembic check` green (no new ops).
- Prior evidence indexed: /tmp/pw-finalcheck.log (EXIT:0, 4 passed), /tmp/pw-114 (.last-run.json passed — predates apiBase cleanup), /tmp/pw-manage1 (manage:38 FAIL — 30s apiRequestContext.get timeout, shell Loading…), /tmp/pw-final2.log, /tmp/pw-history*.log.
- Untracked preserved: backend apps/internal duplicates + docs/quality discovery/specifications/test-catalog (NOT deleted).
- Checkpoints created: CONTINUATION_STATE.md, EXECUTION_LOG.md (this file), TEST_EVIDENCE_INDEX.md; FINAL_ACCEPTANCE_REPORT.md placeholder.
- Cells dispatched: cell-fe-e2e (trio + intelligence), cell-backend-sweep, cell-rust-sweep, cell-contracts-db-sidecars. Serial e2e enforced; isolated TEST DB/Valkey for backend sweep.

## 2026-11-27 — Cells dispatched (resume)
- cell-fe-e2e (tester, ses_de24b925cffe5t5Lburk7256fQ): trio serial + intelligence full, /tmp/pw-fe-verify-*.
- cell-backend-sweep (tester, ses_de24b9255ffe0LG9lOsXEJPUt3): inventory + alembic + full pytest, /tmp/be-sweep-*.
- cell-rust-sweep (rust, ses_de24b924dffe4gfNqYjK04uygX): cargo test/clippy/fmt + RUST-001..007 vector coverage, /tmp/rust-sweep-*.
- cell-contracts-db-sidecars (db, ses_de24b9245ffe7V27JhNgZx1IFM): contracts inventory+run, single-head/check, outbox chain, sidecar smoke, /tmp/contracts-db-*.
- Ownership enforced: tester e2e owns frontend/e2e only; sweeps read-only; no commits/pushes/container ops; serial e2e; isolated TEST DB/Valkey.

## 2026-11-27 — cell-rust-sweep COMPLETE (ses_de24b924dffe4gfNqYjK04uygX, all green, read-only)
- SHA `d554d53`; toolchain cargo/rustc 1.100.0 via ~/.cargo/bin.
- `cargo test --locked --offline` EXIT 0: 87 passed (lib 47 + bin 4 + api 21 + costing_oracle 2 + differential 9 + sse_bytes 1 + sse_formats 3), 0 failed → /tmp/rust-sweep-test.log.
- `cargo clippy --all-targets --locked --offline` EXIT 0, 0 warnings → /tmp/rust-sweep-clippy.log.
- `cargo fmt --check` EXIT 0, clean → /tmp/rust-sweep-fmt.log.
- Vector coverage RUST-001..007: 001 full, 004 full (contract fixture), 003 partial, 007 shape-only; 002/005/006 inline-assert covered, no standalone vectors. No REQUEST needed.
- Still pending: cell-fe-e2e, cell-backend-sweep, cell-contracts-db-sidecars.

## 2026-11-27 — cell-fe-e2e COMPLETE (ses_de24b925cffe5t5Lburk7256fQ, 4/4 green, read-only, no diffs)
- Gate: platform-py Up 4h healthy; next dev pid 1149880, :3000 307 in 0.19s.
- conv-intel:37 PASS 36.2s → /tmp/pw-fe-verify-37.log (user edit + regen assistant + v1/v2 dialog).
- manage:38 PASS 32.8s → /tmp/pw-fe-verify-38.log (pre-forensics: :3000 55ms, /health 3ms, no competing npx; prior 30s GET timeout NOT reproduced → transient infra, not app defect).
- generation:114 PASS 38.2s → /tmp/pw-fe-verify-114.log (same-tick [200,200], UI 1+1, DB exactly 2 rows, winner completed + slow-word-20 + 1 generation).
- intelligence full PASS 1.7m (5 passed) → /tmp/pw-fe-verify-intel.log.
- Still pending: cell-backend-sweep, cell-contracts-db-sidecars. Next: independent review of E2E-APP-002/003/005 fixes, then acceptance.

## 2026-11-27 — DEFECT_REGISTER updated + reviewer dispatched
- E2E-APP-002/003/005 → VERIFIED 2026-11-27 e2e (evidence /tmp/pw-fe-verify-37/38.log).
- Reviewer cell (ses_de2467fe2ffeXEw0FJ4rhgTrdv): independent review of 22449c4 + de49a1d + f59ad56 + 566236d. Awaiting verdict before final VERIFIED stamp.
- Still running: cell-backend-sweep, cell-contracts-db-sidecars.

## 2026-11-27 — Independent review COMPLETE (ses_de2467fe2ffeXEw0FJ4rhgTrdv, 3/3 APPROVED, read-only)
- E2E-APP-005 backend (22449c4): APPROVED. Notes (non-blocking): (a) post-sibling policy gate can orphan sibling on 403/429 spend denials — frontend "no rows" comment false for that path (pre-existing window widened by one commit); follow-up move _estimate_and_gate before sibling creation or document orphan + cleanup. (b) two-commit sibling+versions, no compensation on versions-commit IntegrityError (~nil probability). (c) edits lack client_key dedup (double-click Save can mint duplicates; pre-existing). Info: lineage lives on sibling, original history empty by design.
- E2E-APP-002/003 frontend (de49a1d + f59ad56): APPROVED. Notes: regenerate/activate attach path lacks post-settle message-history refresh that edit gained (pre-existing; e2e green); delete eviction subset (tree/path/branches/logs/shares not evicted — benign, router.replace + 404-nulling covers; residual cache only).
- E2E-APP-001 test (566236d + apiBase): APPROVED. Same-tick Promise.all genuine overlap; bounded expect.poll; assertions intact; statuses [200,200] pins adopt-instead-of-409.
- Orchestrator decision: E2E-APP-002/003/005 hold VERIFIED (regression e2e + independent approval). Follow-ups logged as non-blocking future improvements, NOT new fix cycles.
- Still pending: cell-backend-sweep, cell-contracts-db-sidecars.

## 2026-11-27 — cell-contracts-db-sidecars COMPLETE (ses_de24b9245ffe7V27JhNgZx1IFM, read-only)
- CONTRACTS: actual inventory 19 files / 183 tests (15 schemas + 10 fixtures verified). Authoritative run (host venv, POSTGRES_HOST/VALKEY_HOST=localhost, TOLLMS_TEST_DB=tollms_test_contracts_host, VALKEY_DB=15): 180 passed, 3 skipped, EXIT 0 → /tmp/contracts-db-2026-11-27.log (attempt4). Container run: 12 path-FAILs (FileNotFoundError /docs/migration/... — Path.parents[3] resolves to / under /app mount; env portability, NOT contract logic). No contract-logic failure. Cleanup dropped only own DBs.
- DB: single head 1cc5e1d21232, `alembic check` green, live version matches head. S1-06 outbox verified (table + 3 indexes exact match; downgrade order correct; no destructive DDL). Metadata 100 tables vs live 101 (diff = alembic_version only) — zero drift. FKs/indexes verified, 0 uncovered.
- SIDECARS: embd/ocr/laya all Up+healthy, smokes PASS (embd 384-dim embeddings, ocr pp-ocrv5-mobile verified, laya laya-td-1.0.0 loaded). Live probes skip-with-evidence on host DNS, PASS in compose net.
- DEVOPS spot: all tollms services healthy, no port remaps, no second tollms stack (nexus-* on separate ports/nets). backend/frontend containers not running by design (cutover pending).
- Decision: 12 container-path FAILs documented as test-env portability note (future: make schema-path resolution mount-agnostic); NOT a new fix cycle — authoritative run green.
- Still pending: cell-backend-sweep.

## 2026-11-27 — cell-backend-sweep IN PROGRESS (ses_de24b9255ffe0LG9lOsXEJPUt3)
- Full suite collected 2720 tests (actual inventory, not historical 2200+ assumption).
- Running via platform-py, TOLLMS_TEST_DB=tollms_test_sweep_20261127, VALKEY_DB=11, log /tmp/be-sweep-<date>.log.
- Alembic already verified by cell: single head 1cc5e1d21232, check green.
- Exceeded 30-min foreground bound → background completion pending; cleanup scoped to own TEST DB + VALKEY_DB 11 only.
- All other cells COMPLETE: rust (87 green), fe-e2e (4/4 green + review 3/3 approved), contracts/db/sidecars (180+3 green).

## 2026-11-27 — cell-backend-sweep COMPLETE (ses_de24b9255ffe0LG9lOsXEJPUt3, EXIT 1)
- SHA d554d53; platform-py; TOLLMS_TEST_DB=tollms_test_sweep_20261127 (dropped, verified 0); VALKEY_DB=11 (flushed, verified 0); shared DB0/DB15 untouched.
- Inventory: 167 top-level + 245 total test files; --collect-only 2720.
- Command: `docker compose -p tollms exec -T -e TOLLMS_TEST_DB=... -e VALKEY_DB=11 platform-py python -m pytest -q -rf` → /tmp/be-sweep-20261127-2123.log, 1979s (0:32:59).
- Counts: 2610 passed, 14 failed, 98 skipped, 0 errors (2722 executed vs 2720 collected — delta 2 unexplained, noted).
- Alembic: single head 1cc5e1d21232, check green (cell-verified).
- Failures: #1–7 + #9–13 = 12× FileNotFoundError /docs/migration/... (container /app mount; same portability note as contracts cell); #8 gateway lifespan asserts /backend/apps/... (container is /app); #14 test_infra_e2e.py:725 expects 502, got 503 EmbeddingModelUnavailableError on timeout path.
- Next: debugger triages #14 (503-vs-502, org compare vs EMBD-TAX-001 taxonomy); tester fixes mount-agnostic path resolution (#1–13 incl. gateway path).

## 2026-11-27 — Fix-loop dispatched (2 cells, parallel, non-overlapping files)
- debugger cell (ses_de228d74dffeXkLtlaoqFi4SpP): triage #14 502-vs-503 (test_infra_e2e.py:725 vs EMBD-TAX-001 taxonomy, org compare) — read-only, proposal only.
- tester cell (ses_de228d697ffeWze2z5sWXGywzc): mount-agnostic path resolution for contract loaders + gateway lifespan path (backend/tests only) — container + host verification, own DBs + VALKEY_DB 12 only.

## 2026-11-27 — Debugger triage COMPLETE for #14 (ses_de228d74dffeXkLtlaoqFi4SpP, read-only)
- test_infra_e2e.py:725 expects 502; app returns 503 EmbeddingModelUnavailableError via errors.py:91-94 connect branch — BY DESIGN per EMBD-TAX-001 (failover-matrix pins :101-110, :131-143 green).
- org compare: org normalizer lacks the branch (org 502 = buggy pre-fix); org test byte-identical (stale, incl. contradictory "dead-port 503" print :735); taxonomy commit 8132c85 never updated this assertion.
- Classification: STALE TEST EXPECTATION (not app defect / regression / env). Minimal fix: test-side one-liner 502→503 at :725; app code must NOT change. Routed to tester cell (ses_de228d697...) as sequenced follow-up.

## 2026-11-27 — Tester path-fix COMPLETE (ses_de228d697..., 4 files, no commits)
- Changed: schemas + invoke loaders gain mount-agnostic _contracts_dir() (env → ascend → legacy fallback); gateway lifespan via find_spec; C5 :725 502→503 (app untouched).
- Evidence: host 3-file 32 passed (/tmp/be-paths-host-20261127-2201.log); container 3-file 20 passed + 12 FileNotFoundError /docs (docs/ absent in platform-py: compose mounts ./backend:/app only, image never COPYs docs — INFRA, not test-fixable); container C5 + failover matrix 33 passed (/tmp/be-c5-20261127_2203.log). No assertion weakened.
- Decision: NO compose/image change now (keep running stack stable through acceptance); 12 container docs-fails documented as staged test-env improvement (mount ./docs:/docs:ro into py services or COPY docs/ into image; tests go green unmodified). Authoritative for docs-dependent suites = host run (green).
- Reviewer dispatched (ses_de22376ddffeccFPC5bj5zzpha) on the 4 test files.

## 2026-11-27 — Review APPROVED + acceptance written
- Reviewer (ses_de22376ddffeccFPC5bj5zzpha): 4/4 test files APPROVED, no rework (one optional comment nit at test_infra_e2e.py:411, logged as future nit, no behavior impact).
- Committed test fixes + tracker + register + discovery/spec/catalog + checkpoints as 7bdff4d (tracked tree clean).
- REQUIREMENT_TRACKER.md closed: all 12 module rows VERIFIED with evidence.
- FINAL_ACCEPTANCE_REPORT.md written → decision VERIFIED WITH ACCEPTED LIMITATIONS.

## 2026-11-27 — Naming mission START (resume from 08b271f, HEAD now ea0dd40 user commit, preserved)
- Prior: SERVICE_NAMING_AUDIT.md (Part 4, audit-only) + ADR-14 amendment ACCEPTED (canonical: gateway / gateway-python-legacy / provider-runtime / platform-workspace; Waves 1-3 deferred until module testing done → now unblocked by acceptance 08b271f).
- This mission: full-repo audit (services + Python + Rust + frontend + DB + env + tests + docs + CI + agents) → NAMING_AUDIT.md → implement LOW-risk + wave-gated renames → verify → NAMING_FINAL_REPORT.md.
- Audit cells dispatched (all read-only, no commits/pushes/container ops): explore inventory, backend Python, rust, frontend, db objects, general infra + gateway-ownership §4.

## 2026-11-27 — Naming Wave 1 dispatched (general ses_de1fec766ffe7hAg2BPzcDOulg + tester ses_de1fec75affen4qPv2fu6t9KWd)
- Scope: compose service renames + env values + old-DNS aliases + Dockerfile comments + runbook (general); e2e exec refs (tester, edits only, no runs during recreate).
- Audit doc NAMING_AUDIT.md written; RENAME_TRACKER waves APPROVED (1 in progress, 2/3 pending, 4 SKIP, 5 DEFERRED; L1–L17 APPROVED post-Wave-3).

## 2026-11-27 — Naming Wave 1 VERIFIED + committed
- General: compose renames + canonical DNS values + old-DNS aliases + env.example + Dockerfile comments + runbook. `compose config` exit 0; 3 services recreated healthy (8101/8102/8000); DNS new+old resolve same IP; residual hits = intentional aliases only.
- Tester: 3 e2e exec refs → platform-workspace; grep-after zero old refs; logic untouched.
- Note: `up -d` materialized 3 new image names (cache-reused layers, no Dockerfile content change).

## 2026-11-27 — Naming Wave 2 dispatched (backend + tester + general, parallel file ownership)
- backend: W2.1–W2.4 code (SERVICE_NAME/bodies/titles, base.py + s2.py sender flip, gateway_app wording, auth.py dual-accept).
- tester: test literals → gateway + dual-accept test extension (edits only; joint suite run after all land).
- general: contracts schemas/fixtures + INTER_SERVICE_CONTRACTS identity values only.

## 2026-11-27 — Naming Wave 2 VERIFIED + committed
- Joint run: 68 passed + 5 env-docs fails (pre-existing container-missing-docs, green on host); identity tests green, dual-accept proven both prefixes, evil rejected; no schema-pattern hit in tests.
- Schema pattern widened to dual-accept (behavior-verified: gateway/legacy match, evil/versionless reject).

## 2026-11-27 — Naming Wave 3 dispatched (rust ses_de1f4d45effe1VTNEgqdUVqkBE + general ses_de1f4d453ffeHD1e43aR5NGzE0)
- rust: dir+crate rename, identity flip, health dual-publish, upstream/type renames, 2 unwrap hardenings, vectors if identity-bound; gates cargo test/clippy/fmt.
- general: rules path + runnable cargo commands in runbook/final report only (prose history untouched).

## 2026-11-27 — Naming Wave 3 VERIFIED + committed
- Rust: dir+crate → gateway (git-mv, all R), identity flip, health dual-publish, upstream/type renames, 2 unwrap hardenings; 87/87, clippy 0, fmt clean; 1 pre-existing Wave-2-induced failure fixed in-wave; 1 intentional residual (log alias, one release).
- General: rules path + runnable cargo command; prose history untouched.

## 2026-11-27 — Naming L-series dispatched (backend + frontend + tester, parallel ownership)
- backend L1–L5 (init files, duplicate delete w/ import-gate, orgs shim, deps merge, version centralize).
- frontend L6–L11, L15–L16 + Shell/AppShell comment (no renames of Shell itself).
- tester L12–L14, L17 (spec renames/moves/titles only, no suite runs).

## 2026-11-27 — Naming L-series VERIFIED (pre-commit) + committed
- backend L1–L5 all DONE (incl. L3 repoint-to-two-targets + facade delete; zero dangling refs; container import checks ok).
- frontend L6–L11, L15–L16 all DONE (542 vitest, tsc + lint clean); Shell/AppShell split documented.
- tester L12–L14, L17 DONE (renames as R, discovery intact, titles split bodies-verbatim); L8/L10 unblocked via test updates, landed + fully green; useIntelligenceMutations export name KEPT.

## 2026-11-27 — Naming mission CLOSED
- Waves 1+2+3 + L-series all VERIFIED (implementation + gates + independent review 4/4 APPROVED + e2e live proof green).
- Leftovers closed: stale test-name, schema wording, report command line, rust stale comment (all verified).
- Final sweep: zero unexplained stale refs (compat/history/by-design classified in NAMING_FINAL_REPORT).
- Tracker: all waves + L-series VERIFIED (Wave 4 SKIP, Wave 5 DEFERRED). Report: docs/quality/naming/NAMING_FINAL_REPORT.md.

## 2026-11-29 — Structure+Orchestrator mission START (resume from c44b79f, clean tree)
- Prior naming mission complete (waves 1-3 + L-series, report docs/quality/naming/NAMING_FINAL_REPORT.md).
- This mission: (A) delta naming/structure audit (no redo of verified renames) + remaining renames; (B) orchestrator-first AGENTS.md, fastapi-backend.md + axum-backend.md rule migration/expansion, Graphify-as-preferred-tool, agent responsibility matrix.
- Graphify MCP configured (local, graphify-out/graph.json). Phase 1-2 audit cells dispatched (read-only).

## 2026-11-29 — Structure mission Phase 1-2 complete; implementation dispatched
- 5 audit cells green. Delta: 10/10 prior renames hold; new items B1-B6, N2-N4/N6 (N1/N5/N7/N8 doc-only).
- Rules prep: backend.md S1-S11 (package lists 4x stale, facade gone, trio exceptions, auth ladder, uniqueness); rust.md S1-S9 (count 85→91, dual vector dirs, 2 OnceLock exceptions); actual deps captured (thiserror/SQLx DO-NOT-ADD).
- Graphify index STALE (Nov 9, no rust_*/apps nodes, watcher broken) → refresh prerequisite.
- 10 orchestrator-implementation conflicts catalogued for AGENTS.md rewrite.
- Cells: backend B1-B3+B6, frontend N2-N4, tester B4+N6, general-A orchestrator architecture, general-B rules migration (parallel, disjoint files).

## 2026-11-29 — Structure mission verification complete
- 5 audit cells green; delta: 10/10 prior renames hold; new items B1-B6, N2-N4/N6 implemented; N1/N5/N7/N8 + B5 documented.
- Validation: backend compileall + container import ok; frontend tsc/lint clean + 542 vitest; backend delta pytest 20 passed; e2e naming proof green; cargo unchanged since 87/87 gate; Graphify refreshed to HEAD (30704 nodes, rust_* 630).
- Review R-FINAL: 6/6 APPROVED, 3 minors (AGENTS chain range, superseded-doc banner, GRAPHIFY generic wording) in fix.

## 2026-11-29 — Structure mission implementation complete, under review/commit
- Delta renames (B1-B6, B4, N2-N4, N6) implemented + validated (backend import ok, tsc/lint clean, 542 vitest, 20 pytest).
- AGENTS.md strict-orchestrator rewrite + workflow/commands scoping + 3 agents docs written.
- fastapi-backend.md (247) + axum-backend.md (181) migrated with staleness fixes + evidenced expansion; 10 doc references updated.
- Graphify refreshed to HEAD (30704 nodes, rust_* 630); watch-mode BLOCKED (watchdog missing) documented.
- Review R-FINAL: 6/6 APPROVED, 3 minors closed. Structure docs written (audit, mapping, tracker, final report).

## 2026-11-29 — Variable-filename mission (s2/s3/s4/base) complete
- Inventory: trio are the only variable-named files; zero dynamic imports/patch strings; c/kb/mcp/dsr/v1/e2e/db legitimately kept.
- Renamed (git mv): s2→provider_runtime, s3→platform, s4→workspace, base→transport + all src importers/aliases, seams test, rust comments, docs addendum recording the F3/ADR-14 exception (env keys + base_url keys intentionally kept).
- Validation: compileall + container import ok; seams suite 49 passed (isolated DB dropped); rust fmt clean; repo-wide stale-ref grep clean; review APPROVED (1 medium process note → addendum; 2 low closed).

## 2026-11-29 — B132 post-rebuild recovery (user ran up -d --build; orchestrator dispatched OPS-RECOVER)
- backend monolith stopped (left in place); platform-workspace/provider-runtime/gateway-python-legacy up healthy (:8000/:8102/:8101 all 200); DNS resolves; host next dev already running (:3000 → 307 /login redirect, correct).
- Compose frontend stays stopped by design (depends on retired monolith; UI served from host).

## 2026-11-29 — B132 profile-gating landed (OPS-PROFILE + reviewer minor fix)
- B132 profile-gating landed: backend+frontend profiles monolith; bare up -d green; reviewer APPROVED with minor fixed.

## 2026-11-29 — Lifespan schema guards landed
- Lifespan schema guards landed: sweep + sync skip cleanly on empty DB; 31/31 green; review APPROVED; wipe-rebuild loop LOOP-GREEN (0 tracebacks fresh boot, catalog 10132 post-recovery)

## 2026-12-08 — Production-readiness transformation mission (PR-2026-12-08) started
- Repo state re-verified: branch rust-dev @ f15414f, clean tree (checkpoint's dirty-tree state was stale); 10-service stack running; .venv/.env absent.
- DISCOVER: 7 read-only lanes dispatched in parallel (backend inventory, frontend inventory, Rust gateway inventory, DB inventory via postgres MCP SELECT-only, infra/CI inventory, inference/workers inventory, existing-docs synthesis). All completed 2026-12-08.
- Requirement inventory recorded in docs/quality/REQUIREMENT_TRACKER.md Part 9 (~80 rows across W1 Rust parity, W2 backend, W3 DB, W4 infra, W5 frontend, W6 inference, W7 docs, W8 perf/testing, WX external blockers).
- Batch 1 dispatched (2026-12-08): BE-01 serialized full pytest money gate (tester); RW-05/06/07/08/11/12 Rust parity batch 1 (rust); FE-01 logout query-cache leak (frontend); DC-01/DC-02 architecture audit + target docs (general scribe); DC-02 ownership trio SERVICE_OWNERSHIP/DATA_OWNERSHIP/API_CONTRACTS (general scribe).
