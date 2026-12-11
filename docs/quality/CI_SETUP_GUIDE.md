# CI Setup Guide (`CI` workflow)

Scope: `.github/workflows/ci.yml` only. Sibling workflows
(`trust-security.yml`, `deploy-pages.yml`) are separate files with distinct
names and concurrency groups — no shared configuration.

Disposition: **IMPLEMENTED_PENDING_GITHUB_CONFIGURATION_AND_RUNNER_VERIFICATION**
(local evidence below; no GitHub runner run is claimed).

## What CI runs (4 jobs, `ubuntu-latest` only)

| Job (status-check name) | Command mirror |
|---|---|
| Compose config | `cp .env.example .env` then `docker compose config`, plus `--profile rust-gateway config` |
| Rust gateway (test, clippy, fmt) | `cargo test --locked`, `cargo clippy --all-targets --locked -- -D warnings`, `cargo fmt --check` in `rust/gateway` |
| Frontend (tsc, lint, vitest) | `npm ci`, `npx tsc --noEmit`, `npm run lint`, `npx vitest run` in `frontend` |
| Backend tests (docker compose) | compose postgres+valkey → `migrate` → build `platform-workspace` → `pytest -q` → `alembic check`; `needs: compose-config`, 60 min timeout |

## Local evidence (this machine, branch `rust-dev`)

| Job | Command | Exit | Verdict |
|---|---|---|---|
| YAML syntax | `python3 -c "import yaml; yaml.safe_load(open('.github/workflows/ci.yml'))"` | 0 | PROVEN-LOCAL |
| Compose config (default) | `cp .env.example .env && docker compose config --quiet` | 0 | PROVEN-LOCAL |
| Compose config (rust-gateway) | `docker compose --profile rust-gateway config --quiet` | 0 | PROVEN-LOCAL |
| Rust fmt | `cargo fmt --check` in `rust/gateway` | 0 | PROVEN-LOCAL |
| Rust lockfile consistency | `cargo metadata --locked --format-version 1` | 0 | PROVEN-LOCAL |
| Rust test / clippy | full compile not attempted in this lane (`rust` agent owns) | — | ENV-BLOCKED (runner verifies) |
| Frontend tsc | `npx tsc --noEmit` | 0 | PROVEN-LOCAL |
| Frontend lint | `npm run lint` (bare `eslint`, flat config present) | 0 | PROVEN-LOCAL |
| Frontend vitest | `npx vitest run` — 71 files / 577 tests passed | 0 | PROVEN-LOCAL |
| Backend pytest + alembic | needs runner docker services + image builds; not attempted locally | — | ENV-BLOCKED (runner verifies) |

## Owner clicks (one-time GitHub configuration)

1. **Actions permissions:** repo → Settings → Actions → General → "Actions
   permissions" → allow actions (organization policy permitting, "Allow all
   actions" is simplest; marketplace-pinned equivalents also work).
2. **Workflow permissions:** same page → "Workflow permissions" → select
   "Read repository contents permission" (matches the workflow's
   `permissions: contents: read`). Save.
3. **Fork PRs (if applicable):** same page → "Fork pull request workflows" →
   default ("Run workflows from fork pull requests") is sufficient; CI uses no
   secrets so there is nothing to leak.
4. **Secrets / variables:** Settings → Secrets and variables → Actions → add
   **nothing**. Verified by full read of `ci.yml`: zero `secrets.*`
   references; the CI `.env` is `cp .env.example .env` (placeholders only).
5. **Branch protection** (repeat for `rust-dev` and `main`): Settings →
   Branches → Add branch protection rule → Branch name pattern `rust-dev`
   (then again `main`) → check "Require a pull request before merging" and
   "Require status checks to pass before merging". First merge one PR (or run
   `workflow_dispatch` on each branch) so the 4 check names exist, then select
   all four as required:
   - `Compose config`
   - `Rust gateway (test, clippy, fmt)`
   - `Frontend (tsc, lint, vitest)`
   - `Backend tests (docker compose)`
   
   (Rulesets alternative: Settings → Rules → Rulesets → New branch ruleset
   with the same required checks.)
6. **Runners / external services:** none to provision. All jobs use
   github-hosted `ubuntu-latest` (Docker preinstalled for the backend job);
   no self-hosted runners, no service containers, no external APIs.

## Verify the first run

Actions tab → select the `CI` run → all 4 jobs green. If a required-check
name is missing from the branch-protection picker, that job has not reported
on the branch yet — merge/run once, then pick it.

## Known hardening items (recorded, not applied)

- Actions are tag-pinned (`actions/checkout@v4`, `actions/setup-node@v4`,
  `actions/cache@v4`, `dtolnay/rust-toolchain@stable` — the last is a mutable
  branch tag). Pin to SHAs only with registry-verified SHAs; none were looked
  up in this lane, so no guessing was applied.
- `timeout-minutes` is set only on the backend job; adding timeouts to the
  other three jobs is optional hardening, not a defect.
- No `next build` or Playwright e2e job; unit/type/lint gates only. Add only
  if the team wants them as merge gates.
