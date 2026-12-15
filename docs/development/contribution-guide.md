# Contribution Guide

> The Open Source AI Gateway for Models and Agents.

## Setup

```bash
cp .env.example .env
# Fill SECRET_KEY, JWT_SECRET, POSTGRES_PASSWORD, INTERNAL_SERVICE_TOKEN,
# SERVICE_JWT_SECRET and optional OAuth/SMTP/provider credentials as needed.
docker compose up -d --build
# UI http://localhost:3000 · platform API http://localhost:8000 · Rust edge http://localhost:8101
```

Backend package name is `tollms` (do not rename). Frontend lives under `frontend/src/`. See [`../operations/local-development.md`](../operations/local-development.md) for detailed local workflow.

## Rules and workflow

1. Read active project instructions first: `AGENTS.md`, `.opencode/rules/*.md` (priority: workflow → database → fastapi-backend → frontend → test → docker → coding-standards → axum-backend for `rust/**`), `frontend/AGENTS.md` (Next.js block preserved), and `.opencode/agents/*.md` if working through agents.
2. Keep layering: thin routers → API feature services → `services/` engines → `models/`; engines never import `api/`; no `tollms.modules`.
3. Never ship TODO implementations, hacks, duplicated business logic, or untested code; minimal targeted diff; no new dependencies without approval; no drive-by refactors.
4. Documentation updates accompany behavior changes: canonical docs under `docs/architecture/`, `docs/design/`, `docs/operations/`, `docs/security/`, `docs/development/`, `docs/reference/`; historical records under `docs/archive/`. Do not reintroduce superseded/duplicated docs; keep one authoritative source per topic.

## Branches, commits, PRs

- Short-lived feature branches off the default branch (`feat/<area>-<slug>`, `fix/<slug>`, `docs/<slug>`); one concern per branch; rebase on latest default before PR.
- Small reviewable commits with imperative subjects (`Add …`, `Fix …`, `Refactor …`); reference requirement IDs in body when applicable.
- PR description: requirement, implementation summary, files changed, architecture notes, verification evidence.
- Schema changes require a single-head Alembic migration and green `alembic check`; never edit applied migrations; never rewrite history/shared branches casually.

## Testing and review expectations

```bash
# backend (compose or local venv)
python -m pytest -q
python -m pytest -q tests/keys tests/public_gateway   # targeted example
alembic check

# frontend
npx tsc --noEmit
npm run lint
npx vitest run
npx playwright test   # live stack + mock server, serial retries:0

# rust gateway
cd rust/gateway && cargo test --locked --offline && cargo clippy --all-targets -- -D warnings && cargo fmt --check
```

- Run affected suites before merge; full backend suite + frontend + Rust gates must be green. Counts are not gates — zero failures is.
- Reviewers check: layering/ownership, no fabricated data ("not tracked"/unknown over fake numbers), secrets hygiene (mask/encrypt/never log), idempotency where retries exist, cache invalidation for cached reads, tests cover edge cases/negative rules, docs updated.
- Pre-existing failures must be proven pre-existing; never weaken assertions to force green.
- Playwright `retries: 0`; flakes re-run once with log evidence; repeated identical failures are real defects.
- Post-task memory: orchestrator appends one entry to `.opencode/memory.md` (never edit/delete prior entries); subagents don't touch memory.

## Security and release

- Report vulnerabilities privately per [`../SECURITY.md`](../SECURITY.md) and `.github/SECURITY.md`; do not open public issues for suspected vulnerabilities.
- Never commit `.env`, credentials, keys, or secrets. Provider credentials are encrypted at rest and masked; API keys are displayed once.
- CI/security gates: `.github/workflows/ci.yml` (compose config, Rust, frontend, backend pytest + alembic check); `.github/workflows/trust-security.yml` (gitleaks, semgrep, OSV, trivy, license policy per [`docs/security/devsecops/PIPELINE.md`](../security/devsecops/PIPELINE.md)).
- License/third-party: Apache-2.0; update `THIRD_PARTY_NOTICES.md`, `docs/opensource/INVENTORY.md`, `SBOM.md` via `docs/opensource/generate-third-party-notices.sh` when dependencies change; comply with `LICENSE_POLICY.md`.

## Brand

Follow [`../BRAND.md`](../BRAND.md): ToLLma capitalization, positioning line, palette, typography, logo usage (square-corner mark), dark-first with light review.

## Documentation pointers

- Central index: [`../DOCUMENTATION_INDEX.md`](../DOCUMENTATION_INDEX.md)
- Architecture/design: [`../architecture/README.md`](../architecture/README.md), [`../design/README.md`](../design/README.md)
- Operations: [`../operations/README.md`](../operations/README.md)
- Security: [`../security/README.md`](../security/README.md)
- Reference: [`../reference/README.md`](../reference/README.md)
