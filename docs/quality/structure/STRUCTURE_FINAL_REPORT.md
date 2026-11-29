# STRUCTURE_FINAL_REPORT — naming/structuring + orchestrator-first architecture (2026-11-29)

Branch `rust-dev`. Baseline `org` read-only, untouched. No pushes, no destructive ops, no history rewrites.

## 1. Repository structure before → after
- Before (c44b79f): service renames + Rust/file renames already canonical (prior mission, verified 10/10 hold, zero regressions).
  `backend.md`/`rust.md` rules present but stale (package lists 4× out of date, count 85 vs 91, facade claim for a deleted file).
  Root AGENTS.md permitted orchestrator implementation (10 conflicts). Graphify index frozen at Nov 9 (no rust/apps nodes).
- After: delta renames landed (B1–B6, N2–N4/N6, B4); `fastapi-backend.md` (247 lines) + `axum-backend.md` (181 lines);
  strict orchestrator-only AGENTS.md (~590 lines); `docs/quality/agents/` (3 docs); Graphify refreshed to HEAD
  (30,704 nodes / 80,970 edges, 630 `rust_*`). No directory moves this mission (structure was already sound).

## 2. Naming convention
Per `docs/quality/naming/NAMING_AUDIT.md` §1 + `docs/quality/structure/STRUCTURE_NAMING_AUDIT.md` §4:
role-based services, frozen contract vocabulary, snake_case/PascalCase/UPPER_SNAKE per language, one `apiBase()`,
`testId` prop vs `data-testid` DOM, kebab e2e specs with per-behavior titles, no new vendor/acronym component names.

## 3. Complete old → new mapping
`docs/quality/structure/RENAME_MAPPING.md` (this mission) + `docs/quality/naming/RENAME_TRACKER.md` (prior waves).
No public routes, DB objects, migrations, secrets, env names, or wire shapes touched by any row.

## 4. Files and directories renamed
Backend: 4× `__init__.py` added, `notifications/schemas.py` extracted, facade deleted (prior, verified).
Frontend: `lib/format.ts` created (admin shim kept), 4 importers rewired. Tests: 6 screenshot paths, helpers comment.
Rules: `backend.md`→`fastapi-backend.md`, `rust.md`→`axum-backend.md` (git mv, history tracked). No dir renames needed.

## 5. Import/reference propagation
Backend: notifications router+service re-import (grep-verified, container import ok). Frontend: 4 format importers,
3 complianceApi/useAdminHealthStream wiring, 7+3 hook/Select importers (prior, tsc-clean). E2E: paths only, never
asserted. Docs: 10 live-doc rule-filename references updated; historical records intentionally retained (reviewer-confirmed).
`grep` sweeps: zero unexplained `s1-gateway`/`s1-stubbed`/old-service refs in code; remaining hits classified
(intentional compat: DNS aliases, log alias, legacy test pin; history: migration docs/memory; by-design: env names, vocab).

## 6–9. Validation results
- Python: `compileall` clean, container `import tollms.main` ok, targeted pytest 20 passed (`/tmp/be-bdelta-20261129.log`, EXIT 0, isolated DB dropped, Valkey 14 flushed).
- Rust: unchanged since 87/87 + clippy 0 + fmt clean gate (no Rust edits this mission except a 1-word comment).
- Frontend: `tsc` clean, `eslint` 0 errors, vitest 66 files / 542 passed, production-behavior notes (fmtNumber "—", analytics UTC) recorded.
- Docker/integration: `compose config` valid (prior), all 9 services Up healthy, DNS new+old resolve same IP, e2e catalog proof 2 passed (`/tmp/pw-naming-proof.log`, EXIT 0) against renamed `platform-workspace`.

## 10. Root AGENTS.md changes
 Strict orchestrator-only: NEVER edit/run/fix; delegate to named owning agents; gate on evidence. All 10 conflicts
 rewritten (file:line in G-ORCH report). Preserved: Required Context (new rule names), priority order, frontend block
 verbatim, engineering principles, memory protocol (orchestrator-appends named), report + DoD (evidence-gated).
 Added: orchestration loop with failure branch, 17-point instruction protocol, agent registry + builtins, unowned-path
 assignments, flake protocol, Rust-change parallel example, memory actor rule.

## 11. Agent configuration changes
No agent allowlists touched (documented only). New: responsibility matrix (12 rows, glob-overlap + unowned-path
resolutions: contracts/compose/env/root/landing → prompt-scoped `general`; `docs/quality/**` → orchestrator direct;
rust tests → `rust` agent; tester sole Python/TS test writer). workflow.md step 4 → delegate. Both commands scoped
by owning agent (3-cycle bound, P0/P1 block, never-weaken-tests preserved). Known limitation: invocation is
convention-only (no config binds names→tool); documented, not solvable in-repo.

## 12–13. Rule summaries
- fastapi-backend.md: verified content kept; S1–S11 staleness fixed (42 pkgs, 25-svc engines, 40 models, facade→deletion,
  2490 tests no-gate, 3-tier auth, dual provider UQs, deps shim); added lifespan/schedulers, S1–S4+apps, resilience,
  SSE, error envelope, Valkey, outbox, session tiers, observability, testing layout, httpx norm; shared principles.
- axum-backend.md: R1–R12 kept; count 91, dual vector dirs, OnceLock exceptions; added ports/state/seams, Axum
  router/middleware/SSE table, tokio primitives, error idioms, networking (credential_ref, ledger polarity, spend),
  security gates, breaker/reservation/stream-failure, testing layout; shared principles. No conflicts between files.
- DO-NOT-ADD honored (grep-verified): no SQLx/thiserror mandates, no invented lint config, no tutorials, no count
  gate, no tenacity mandate, no pool numbers. Versions cited from uv.lock/Cargo.lock.

## 14. Graphify integration
Server `graphify` (local, `python3 -m graphify serve graphify-out/graph.json`), inherited by all subagents (no per-agent
MCP allowlists — convention-gated). `GRAPHIFY_USAGE.md`: query/path/explain + CLI, refresh-before-cite mandate,
grep fallback, never-invent. Index refreshed to HEAD (c44b79f, 630 rust_* nodes, backend/apps covered).
BLOCKED: `graphify watch` (watchdog missing) — one-shot `update` is the supported path.

## 15. Independent review
R-FINAL: 6/6 areas APPROVED (naming, AGENTS.md, fastapi, axum, agents docs, references), 3 minors — all closed
(chain-range wording, superseded banner, generic staleness rule). Reviewer marks nothing VERIFIED (no-shell scope);
evidence taken from session reports for the VERIFY gate below.

## 16. Remaining exceptions
- Accepted: B5/N1/N5/N7/N8 documented-no-change; historical prose retained; `useIntelligenceMutations` export kept;
  non-identical format copies kept with reasons; compat removals scheduled (callee accept → log alias → health keys → DNS aliases).
- Blocked/external: watchdog install (env toolchain), paid/live creds, DB restart test, `test-results/` ownership.
- Standing: single alembic head + check green (untouched); no TODO/FIXME/HACK introduced.

## 17. VERIFY gate (Definition of Done, evidence-linked)
Implementation: owner-agent diffs exist, no ownership violations (reviewer-checked). Architecture: no layer violations
(reviewer-approved). Security: reviewer zero-blockers; auth/ownership rules hold (3-tier ladder documented).
Tests: tester 20/20 + vitest 542 + e2e proof + cargo 87/87 (prior, unchanged) with commands/exit codes cited.
Build: tsc/eslint/cargo gates cited. Memory: appended below. Report: this file.

## Final Git branch and commit SHA
Branch `rust-dev`; SHA recorded in the closing commit (see `git log --oneline -1`).
