# Coding Standards

Authoritative project rules remain in the active instruction files; this page summarizes them for contributors without replacing them.

## Rule hierarchy and source files

Priority when rules conflict:

1. `.opencode/rules/workflow.md`
2. `.opencode/rules/database.md`
3. `.opencode/rules/fastapi-backend.md`
4. `.opencode/rules/frontend.md`
5. `.opencode/rules/test.md`
6. `.opencode/rules/docker.md`
7. `.opencode/rules/coding-standards.md`
8. `.opencode/rules/axum-backend.md` (applies to `rust/**` only)

`frontend/AGENTS.md` Next.js auto-generated block is Required Context outside the chain and outranks `frontend.md` on Next version mechanics; never remove it from a diff. Root `AGENTS.md` defines the orchestration/agent workflow and ownership map.

## Engineering principles

- Production-grade code; no hacks, no TODO implementations, no duplicated business logic, no unnecessary abstractions, no untested code.
- Prefer stdlib, platform features, or already-installed dependencies before adding a library; no new dependency without approval.
- One-way dependencies: `api/*` routers → feature services → `services/*` engines → `models/*`/`db/*`; `core/*` importable everywhere; engines never import `api/*` or app mains; no `tollms.modules` package/imports.
- Fail-closed enforcement, fail-open telemetry: policy denials do not retry/leak existence; metrics/logging never raise.
- Contract-first cross-boundary changes: wire shapes/error bodies specified (JSON schemas/fixtures) before either side implements; Python is behavioral oracle for Rust parity unless an approved decision records delta.
- Small functions (~20–50 lines preferred), one responsibility per service, typed functions, every external call catches/logs/returns meaningful errors; never `except Exception: pass`.
- No new top-level feature package without router + service + schemas trio; schemas never import ORM classes; ORM models only in `models/`.
- Database: PostgreSQL/SQLAlchemy 2.x/Alembic; UUID PKs, timestamps, explicit FKs/relationships, indexes on org/created/status/FKs/hot columns, soft-delete on business tables, secrets encrypted, single head + `alembic check` green, metadata declares all migration-created objects including partial indexes.
- Docker: all services via compose on native Linux default context; never remap fixed host ports or run duplicate stacks; container-to-container calls use service names via env; browser values use localhost; healthchecks run inside container; all config from `.env`; no secrets in source.
- Frontend: Next.js App Router; global reusable UI in `src/components/ui`; page-specific components stay near page; Tailwind/component composition; shared logic in hooks/services/lib; keep glass tokens/single blur layer; brand rules in `docs/BRAND.md`.
- Rust gateway: axum/tokio ports infrastructure behavior; never re-implements provider adapters/AI evaluators/workspace logic; wire shapes from contracts; `rust_decimal` for money, no `unsafe`/unwrap/expect on request paths, clippy zero warnings, fmt clean, pinned deps, differential vectors.
- Tests: baseline first, serial isolated runs, no weakened assertions, report evidence; test paths owned by tester/rust agents per AGENTS workflow.

## Repository invariants

- Backend full pytest suite green (zero failures; counts drift).
- Rust `cargo test --locked` green + clippy zero warnings + `cargo fmt --check` clean.
- Frontend `tsc --noEmit`, `npm run lint` (eslint), `npx vitest run` green; Playwright `workers: 1`, `retries: 0`.
- `alembic check` reports no operations; single linear head.
- OpenAPI builds with no duplicate `(path, method)` registrations (`python -c "from tollms.main import ..."` equivalent via app modules).
- Layer boundary scans (no `tollms.api` imports under services, no `tollms.modules` imports) stay green.
- No secrets tracked (`git ls-files | grep -x .env` empty); no destructive DB operations.

## Documentation conventions

- Canonical docs live under `docs/` with one authoritative source per topic (see [`../architecture/README.md`](../architecture/README.md), [`../design/README.md`](../design/README.md), [`../DOCUMENTATION_INDEX.md`](../DOCUMENTATION_INDEX.md)).
- Historical/audit/migration records live under `docs/archive/` (non-authoritative); legal/compliance/opensource remain separately retained.
- Cite repo-relative paths; distinguish implemented vs proposed; validate links/diagrams/source refs before merge.

## Memory/workflow

The orchestrator appends one entry to `.opencode/memory.md` after each completed task (append-only; never edit/delete prior entries). Subagents return structured reports and never touch memory.
