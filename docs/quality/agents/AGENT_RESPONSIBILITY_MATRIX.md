# AGENT_RESPONSIBILITY_MATRIX — ToLLma ownership (frontmatter-documenting, not changing)

Rule: the mission role (left) is a PROMPT SCOPE; the real agent (middle)
is the only executable identity. File ownership is enforced by
`.opencode/agents/*/permissions` — this doc restates it; it changes
nothing. Graphify? = may the agent be tasked with graph queries
(orchestrator refreshes index first; agents never invent results).

## Full matrix

| # | Mission role | Real agent | Owns (edit) | Read-only | NEVER | Graphify? | Rules per agent |
|---|---|---|---|---|---|---|---|
| 1 | Python implementer | `backend` | `backend/**` (never test files) | `rust/**`, contracts (parity reference) | Touch `frontend/**`, `rust/**`, tests-as-writes, migrations bypass, compose | Yes (refreshed index) | fastapi-backend.md, database.md, test.md, workflow.md |
| 2 | Frontend implementer | `frontend` | `frontend/**` (never test files) | contracts, Next.js docs | Touch `backend/**`, `rust/**`, test files, `window.location` env synthesis | Yes (refreshed index) | frontend.md, frontend/AGENTS.md block, test.md, workflow.md |
| 3 | Rust implementer | `rust` | `rust/**` incl. own tests | `backend/**`, `frontend/**` (Python oracle), contracts | Edit `backend/**`, `frontend/**`, migrations, compose (file REQUEST `file:line` instead) | Yes (refreshed index) | axum-backend.md, test.md, workflow.md |
| 4 | API / integration / security tester (Python/TS) | `tester` | `backend/tests/**`, `frontend/**/*.test.*`, `frontend/tests/**`, `frontend/e2e/**` | everything else | Edit source to force green; weaken/skip tests; touch `rust/**` | No (runs suites) | test.md, workflow.md |
| 5 | Migration safety | `db` | nothing | migrations + live schema (postgres MCP, localhost dev, read-only policy) | Edit anything; issue writes via MCP | Yes (schema graph) | database.md, fastapi-backend.md (invariants) |
| 6 | Independent reviewer | `reviewer` | nothing (no shell — orchestrator supplies frozen diff) | diff scope | Edit, execute, re-bless own prior work (independence = reviewer-never-implements) | No | coding-standards.md, domain rule of reviewed diff |
| 7 | Defect investigator | `debugger` | nothing | logs, containers, DB, browser repro | Edit/apply fix (report root cause + minimal fix `file:line`) | Yes (refreshed index) | docker.md, test.md (failure handling) |
| 8 | Cross-cutting audit / sweep | `general` read-only prompt | nothing | scoped paths named per prompt | Edit, commit | Yes (refreshed index) | scoped rules named per prompt |
| 9 | Contracts/compose/env/root/landing/docs writer | `general` prompt-scoped edit | ONLY paths named in prompt | — | Exceed prompt paths; touch owned stacks in same task | Yes (refreshed index) | scoped rules named per prompt |
| 10 | Architecture auditor | `general` read-only prompt | nothing | cross-cutting scope | Edit, commit | Yes (refreshed index) | fastapi-backend.md, axum-backend.md layer rules |
| 11 | Codebase search | `explore` | nothing | search scope | Edit | Yes (primary consumer) | — |
| 12 | Planning text | `plan` builtin | nothing (planning text only) | scope | Implement | No | — |

## Ownership quick-reference (for prompts)

- `backend` → `backend/**` minus test files. `frontend` → `frontend/**`
  minus test files. `rust` → `rust/**` incl. tests.
- `tester` → Python/TS test paths only (sole writer; primary runner).
  `tester` never touches `rust/**`; `rust` never touches Python/TS tests.
- Glob overlap resolved: `backend/**` technically covers
  `backend/tests/**` and `frontend/**` covers frontend test paths, but
  the orchestrator tasks ALL test-file writes (and authoritative
  Python/TS runs) to `tester` only.
- `db` / `reviewer` / `debugger` / `explore` → read-only, zero edits.
- `general` → whatever the prompt scopes (name paths + read-only-vs-edit
  every time; the ONLY agent for unowned paths).
- `docs/quality/**` mission reports → orchestrator writes directly.

## Unowned-path decisions

| Path | Handler | Why |
|---|---|---|
| `docs/migration/contracts/**` | `general` prompt-scoped (orchestrator-directed) | No agent allow-covers; wire values versioned with code |
| `docker-compose.yml`, `.env*`, repo root, `scripts/**`, `storage/**` | `general` prompt-scoped, orchestrator-approved | Infra; never second stacks / port remaps / `DOCKER_HOST` overrides |
| `landing/**` | `general` prompt-scoped | No owner; design-system skills on trigger |
| `embd/`, `laya/`, `ocr/` sidecars | `general` prompt-scoped (smoke only) | No owner; diagnose via `debugger`, change via `general` |
| `docs/quality/**` trackers/reports | Orchestrator direct-write | Reporting is the orchestrator's owned path |
| `rust/**` tests | `rust` agent owns-and-runs | `tester` stays Python/TS |
| `backend/tests/**`, frontend test paths | `tester` owns (writes + primary runs) | Owner agents verify scope but never write test files |
