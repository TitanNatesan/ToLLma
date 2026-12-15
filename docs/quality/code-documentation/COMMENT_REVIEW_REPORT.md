# ToLLma — Repository-Wide Source-Code Comment Review Report

Mission date: 2026-12-15 UTC · Repository: `/home/ond/Projects/ToLLms` · Branch `rust-dev` @ `b61d39a`.

This report is the authoritative summary of the comment-quality documentation mission. Per-file outcomes are in `FILE_COVERAGE_MATRIX.md`; detailed original-purpose → new-purpose change records are in `COMMENT_CHANGELOG.md`.

## 1. Model, thinking setting and subagent separation

- **Required and selected model:** **Muse Ember 1.1 Free** — provider `opencode-go`, model ID `muse-ember-1.1-free`, thinking variant **`max`** (`opencode-go/muse-ember-1.1-free#max`).
- **Verification:** `tools.opencode.models` listed active model `opencode-go/muse-ember-1.1-free` (“Muse Ember 1.1 Free”, cost 0 input/output, variants `minimal`, `low`, `medium`, `high`, `xhigh`, `max`). Runtime session metadata (`session_v2` rows for all 16 comment sessions) confirmed `agent` + `model = {"id":"muse-ember-1.1-free","providerID":"opencode-go","variant":"max"}` for every batch. No other model was used for comment review.
- **Agents used:** primary **Backend** (6 dedicated batch sessions) and **Rust** (2 dedicated batch sessions) as requested, plus **Frontend** (6 sessions) and **General** (2 sessions) — all pinned to the same `opencode-go/muse-ember-1.1-free#max` — solely because harness permissions restrict Backend/Rust agents to `backend/**` / `rust/**` while the mission requires every first-party TS/TSX/JS/Python service/script/config file to be reviewed. All 16 were separate subagents dedicated exclusively to comment quality and strictly separated from the documentation-restructuring subagent.
- Subagents did not redesign architecture, rewrite docs, refactor code, change schemas/API contracts/tests, or modify runtime behavior. No commits/pushes/resets were performed.

## 2. Scope, inventory and exclusions

**Eligible first-party source/config files: 1,057** across Rust, Python, TypeScript, TSX, JavaScript/MJS, CSS, SQL (none present), shell, Dockerfiles, TOML/YAML/config with meaningful comments. Every eligible file has a per-file ledger row (see `FILE_COVERAGE_MATRIX.md`).

| Language group | Eligible files | Changed files |
|---|---:|---:|
| Python | 532 | 113 |
| Rust | 18 | 18 |
| TypeScript (`.ts`) | 103 | 22 |
| TypeScript (`.tsx`) | 375 | 111 |
| JavaScript/MJS | 7 | 3 |
| CSS | 3 | 1 |
| Dockerfile | 6 | 2 |
| YAML | 5 | 1 |
| TOML | 2 | 1 |
| Shell | 3 | 0 |
| Config (`.env.example`, ignore files) | 3 | 0 |
| **Total** | **1,057** | **272** |

Excluded from eligible inventory (not modified):

- **414 test-support files** under `backend/tests/`, `frontend/e2e/`, `frontend/tests/`, `rust/gateway/tests/`, `ocr/tests/`, `embd/tests/`, `laya/tests/` — mission rule: do not modify tests (read only where needed to verify comments).
- **21 Alembic migration version files** (`backend/alembic/versions/*.py`) and tool-managed `backend/alembic/env.py` — generated migration artifacts.
- **7 HTML email templates** under `backend/src/tollms/services/email/templates/` — markup with zero HTML comments.
- **Generated TS shims** `frontend/next-env.d.ts`, `landing/next-env.d.ts`; **data/JSON** `landing/src/data/models-dev.json`, `landing/package.json`, `landing/tsconfig.json`; **live probe scripts** `backend/storage/live-test/*.py` (manual probes under runtime storage).
- **Dependency/build/generated trees:** `node_modules`, `.venv`, `.next`, `target`, `dist`, `build`, `out`, `graphify-out`, `test-results*`, `playwright-report`, `.pytest_cache`, `.ruff_cache`, `__pycache__`, lockfiles, `.agents/skills/**` assets.

## 3. Execution method

1. Inventoried all documentation/source files repository-wide, excluding dependencies/generated/vendor/test artifacts.
2. Read repository instructions and coding standards (`.opencode/rules/coding-standards.md`, `frontend/AGENTS.md`, backend/Rust rules); recent architecture facts were verified directly in source.
3. Copied a pre-edit baseline of all 1,057 eligible files to `/tmp/opencode/comment-baseline/` plus SHA-256 manifest so every later change could be compared against exact pre-comment content (including pre-existing uncommitted work).
4. Split eligible files into **16 disjoint batches** (Backend core/api ×3/services ×2; Rust ×2; Frontend ui/core/admin ×2/pages ×2; General platform/landing), each with an explicit file list.
5. Each subagent read every assigned file individually in full, followed calls/models/tests where needed to verify facts, and applied only comment/docstring edits (minimal diffs) or left files unchanged. Nothing was search-and-replaced blindly.
6. Each file received one ledger row (`REVIEWED_NO_CHANGE`, `COMMENTS_REWRITTEN`, `COMMENTS_ADDED`, `COMMENTS_REMOVED`, or `NEEDS_INVESTIGATION`) with comment block counts, plus per-batch changelog/summary.
7. Main agent independently verified ledger completeness, actual changed-file set, comment-only diffs, non-eligible source integrity, sample diffs, tests, and reports.

## 4. Results

- **Total eligible files: 1,057**
- **Files truly read individually: 1,057 / 1,057** (every ledger path matches its batch list exactly; no duplicates/omissions; all 16 batch reports confirm full reads)
- **Files reviewed with no change:** 779
- **Files modified:** 272
  - `COMMENTS_REWRITTEN`: 157
  - `COMMENTS_ADDED`: 80
  - `COMMENTS_REMOVED`: 35
- **Files requiring investigation:** 6 (`NEEDS_INVESTIGATION`, comments preserved unchanged)
- **Comment blocks recorded by batch ledgers:** **174 added · 311 rewritten · 165 removed** (650 comment changes; counting convention: comment blocks/contiguous comment groups, not physical lines).
- **Excluded generated/vendor/test/probe files:** 414 tests + 21 migration versions + 7 HTML templates + 2 generated shims + 3 data/JSON + 3 live probes + dependency/generated trees (see §2).

Language results (comment block counts from ledger numeric fields):

| Language | Files | No change | Changed | Added | Rewritten | Removed | Needs investigation |
|---|---:|---:|---:|---:|---:|---:|---:|
| Python | 532 | 414 | 113 | 85 | 106 | 4 | 5 |
| Rust | 18 | 0 | 18 | 33 | 98 | 5 | 0 |
| TypeScript (`.ts`) | 103 | 81 | 22 | 8 | 22 | 4 | 0 |
| TypeScript (`.tsx`) | 375 | 263 | 111 | 46 | 77 | 147 | 1 |
| JavaScript/MJS | 7 | 4 | 3 | 0 | 3 | 1 | 0 |
| CSS | 3 | 2 | 1 | 0 | 0 | 4 | 0 |
| Dockerfile | 6 | 4 | 2 | 1 | 3 | 0 | 0 |
| YAML | 5 | 4 | 1 | 0 | 2 | 0 | 0 |
| TOML | 2 | 1 | 1 | 1 | 0 | 0 | 0 |
| Shell | 3 | 3 | 0 | 0 | 0 | 0 | 0 |
| Config | 3 | 3 | 0 | 0 | 0 | 0 | 0 |
| **Total** | **1,057** | **779** | **272** | **174** | **311** | **165** | **6** |

## 5. Critical subsystem coverage

All critical areas were included in batch lists and reviewed file-by-file. Representative changes (details in `COMMENT_CHANGELOG.md`):

| Subsystem | Files reviewed / notable comment work |
|---|---|
| Rust gateway ingress & auth-first enforcement | `rust/gateway/src/routes.rs`, `request_context.rs`, `service_auth.rs` — route map, policy gate order, single-use credential ref semantics, service-token cache/poison recovery, fail-closed 401/503 notes |
| Virtual-key validation / tenant resolution | `service_auth.rs`, `providers.rs`, `backend/src/tollms/api/keys/internal.py` (unchanged flagged), `auth/*`, `orgs/**` — auth-first, 404-oracle, owner/org scope comments |
| Spend snapshots / fallback polarity | `rust/gateway/src/live.rs` — broker snapshot 200-zero vs error 503 polarity; fallback raw-read invariants; cache hit/outage behavior |
| Rate limiting / budget reservations / settlement / refunds | `rust/gateway/src/limits.rs`, `backend/src/tollms/services/gateway/limits.py`, `key_policy.py`, `budgets/pools.py` — reservation/zero-clamp, estimate stash, pool balance excluding settled holds, gate ordering |
| Idempotency & concurrency | `rust/gateway/src/idempotency.rs`, `service_auth.rs`, `backend/src/tollms/services/reliability/breaker.py` (flagged), `cache/locks.py` — fingerprint canonicalization, failed-tombstone semantics, lock/cache invariants |
| Streaming lifecycle | `rust/gateway/src/sse.rs`, `upstream.rs`, `backend/src/tollms/api/gateway/stream_service.py`, `services/generation/{driver,finalize}.py` — chunk framing, error/terminal-write ownership, counter semantics |
| Provider runtime / routing / adapters | `backend/apps/runtime_app/credentials.py`, `backend/src/tollms/services/adapters/*`, `routing/selector.py`, `provider_credentials.py`, `rust/gateway/src/providers.rs` — broker/local credential seam, adapter factory, routing selection, stub vs live behavior flagged |
| Legacy gateway boundaries & platform workspace | `backend/apps/gateway_app/main.py`, `platform_app/main.py`, `api/public_gateway/*`, `api/agent_runs/service.py` — route ownership, accounting/idempotency seams, failure transitions |
| Valkey / Qdrant / embedding / OCR / Laya | `rust/gateway/src/store.rs`, `backend/src/tollms/services/cache/*`, `kb/*`, `ocr/src/**`, `embd/src/**`, `laya/*` — cache read/write semantics, KB ingestion/retrieval jobs, embedding catalog defaults, OCR routing, guardrail evaluation |
| Guardrails | `rust/gateway/src/guardrails.rs`, `backend/src/tollms/services/guardrails/{deterministic,enforcement,evaluation,jev,laya,llm,notify,resolution}.py` — mandatory-wins, fail-open/fail-closed policy, trigger persistence, post-audit rules |
| Agents, tools, secrets | `api/agents/**`, `api/agent_runs/**`, `services/agents/*`, `services/tools/*`, `services/secrets/*`, `api/tools/**` — run failure marking, grant/scope checks, secret redaction, tool registry contracts |
| Background jobs / reliability | `services/jobs/scheduler.py`, `services/reliability/breaker.py`, `cache/*`, `api/analytics/service.py` — 9-job inventory, sweeps/cleanup lock, breaker half-open flag |
| Security / authz / audit / redaction | `api/auth/**`, `core/{config,egress,passwords,rate_limit}.py`, `api/orgs/**`, `api/legal/service.py`, `models/{audit,privacy,governance,incidents}.py`, `frontend` auth/settings/types | signup anti-enumeration docstrings, password fail-closed, IP pseudonymization, tenant checks, UI authorization gates |
| Frontend public API/UI contracts | `frontend/src/services/{api,trust,knowledge,prompts}.ts`, `types/*`, `components/**`, `app/**` — nullable active-generation, generic signup acceptance, tenant scoping, UI state contracts |

## 6. Main-agent independent verification

- **Ledger integrity:** 16/16 ledgers; 1,057 JSON rows match the 1,057-file eligible list exactly (0 missing, 0 extra, 0 duplicates); per-file statuses sum correctly.
- **Changed-set integrity:** comparing baseline copies vs working tree found exactly 272 changed files = 80 `COMMENTS_ADDED` + 157 `COMMENTS_REWRITTEN` + 35 `COMMENTS_REMOVED`; all 779 no-change files and 6 investigation files are byte-identical to baseline.
- **Comment-only diff verification:**
  - **Python (113 changed files):** AST with module/class/function docstrings stripped is identical between baseline and current for **113/113** files — no executable tokens changed.
  - **TypeScript/TSX/JS/MJS (136 changed files):** line-diff audit confirmed comment-only changes; 6 continuation/trailing-comment lines from marker heuristic (`layout.tsx`, `Sidebar.tsx`, `api.ts`) were manually inspected and confirmed as JSX/CSS comment continuations or removal of a trailing comment on unchanged code.
  - **Rust (18 changed files):** diff audit confirmed all changes are `//`/`///`/`//!` comment lines except `limits.rs` removal of a trailing inline comment on an unchanged `return None;` statement (verified in diff; executable code identical). `cargo fmt --check`, `cargo clippy --all-targets --locked --offline`, and `cargo test --locked --offline` pass.
  - **Other changed files (5):** `docker-compose.yml`, `landing/src/app/globals.css`, `laya/Dockerfile`, `rust/gateway/Cargo.toml`, `rust/gateway/Dockerfile` — line-diff audit comment-only; `docker compose config -q` exit 0.
- **Non-eligible source/test integrity:** hash comparison of every source/test file outside the eligible list before vs after → **0 changed, 0 missing**; pre-existing uncommitted code hunks (e.g. `live.rs`, `limits.rs`, `store.rs`, `auth/service.py`, `knowledge/page.tsx`, `api.ts`, `trust.ts`, `docker-compose.yml`) preserved.
- **Independent sample review:** representative diffs read in full for Rust (`live.rs`, `service_auth.rs`, `providers.rs`, `idempotency.rs`, `routes.rs` sample, `limits.rs`), Python (`auth/service.py`, `auth/schemas.py`, `agent_runs/service.py`, `budgets/pools.py`, `runtime_app/credentials.py`, `gateway/key_policy.py`, `gateway/limits.py`, `gateway/stream_service.py`, `guardrails/enforcement.py`), and TypeScript (`layout.tsx`, `Sidebar.tsx`, `api.ts`, `trust.ts`, `AuthCard.tsx`, `OrgKeyEditDrawer.tsx`). Comments matched implementation; no invented claims observed.
- **Investigation/accuracy issues flagged by agents** are recorded in §8; no code was modified to address them.

## 7. Validation results

| Validation | Command | Result |
|---|---|---|
| Rust format | `cd rust/gateway && cargo fmt --check` | exit 0 |
| Rust lint | `cargo clippy --all-targets --locked --offline` | exit 0, 0 warnings |
| Rust tests | `cargo test --locked --offline` | **298 passed, 0 failed** (176 unit + 122 integration) |
| Frontend typecheck | `cd frontend && npx tsc --noEmit` | exit 0 |
| Frontend lint | `npm run lint` | exit 0 |
| Frontend unit tests | `npx vitest run` | **100 files / 739 tests passed** |
| Backend full suite | `TOLLMS_TEST_DB=tollms_test_comments VALKEY_DB=14 python -m pytest tests/ -q --tb=line --continue-on-collection-errors --ignore=tests/e2e -p no:randomly` inside `platform-workspace` | **2979 passed, 98 skipped, 0 failed, exit 0** (20:21) |
| Python syntax | AST parse on all 532 batch Python files (agents) + AST docstring-stripped equivalence 113/113 | PASS |
| Compose config | `docker compose config -q` | exit 0 |
| Shell/YAML/JSON syntax | `bash -n` on batch shell scripts; YAML parse of compose/workflows/FUNDING (agents) | PASS |
| Whitespace | `git diff --check` (as part of final checks) | exit 0 (clean) |

## 8. Investigation items (not modified; code owner follow-up)

**Ledger `NEEDS_INVESTIGATION` (6 files, comments preserved unchanged):**

1. `backend/src/tollms/api/keys/internal.py` — module docstring says `credential_ref` is "pending human approval" (ADR-11) while mint/redeem/resolve endpoints are implemented in the same file; ownership/intent requires confirmation.
2. `backend/src/tollms/api/public_gateway/schemas.py` — chat/Responses/Anthropic DTOs exist with no Python caller in `src`/`tests`; router serves media only; purpose unclear.
3. `backend/src/tollms/api/request_logs/internal.py` — module docstring predates `services.ledger.seams` delegation/outbox adopt; rewrite needs owner confirmation.
4. `backend/src/tollms/services/adapters/base.py` — **suspected structural defect:** five non-chat default methods (`embed`, `generate_image`, `transcribe`, `speak`, `generate_video`) are indented inside `_accumulate_tool_call` as dead locals, so `BaseProviderAdapter` lacks the documented `NotImplementedError` defaults. Fix is code (dedent into class), out of comment-only scope.
5. `backend/src/tollms/services/reliability/breaker.py` — **suspected concurrency defect:** docstring/`allow()` claim exactly one half-open probe after TTL, but `allow()` flips state without tracking an in-flight probe, so concurrent callers can all be admitted as probes. Comment preserved; code untouched.
6. `frontend/src/app/organizations/components/OrgMembersTable.tsx` — `isRoot`/`myPermissions` props are accepted then voided unused; no comment edit, intent unclear.

**Additional suspected code issues noted in batch changelogs (not modified):** prod-detection inconsistency (`_non_prod_env`/`_cookie_flags` exact `"prod"` vs `prod*` gates); budgets `list_pools` Python-side visibility filter; dead `_sql_tz_cache`; settings deletion `days_remaining` always 15; prompt/tool editor checks identical to read scope; duplicate ternary branches in analytics costs; cache client global read; dataclass JSON normalization recursion edge; KB `rag.py` excluded-count arithmetic; `StubProviders` unknown-key 404 vs live 401; unused `pricing_pin`/`CacheValue`; hardcoded OpenAI timeout family in `routes.rs`; `ValkeyCache::incr_by` two-round-trip expiry; upstream malformed-frame continuation; duplicate global CSS scrollbar rules; `RegistrySection` schema textarea ignored on edit; `OrgTeamsTable` comparator never returns 0; unused `durationMs`/`_keys` props; AreaChart always-true brush condition; duplicate ConfirmDialog implementations; `reconcile-dashboard.mjs` expects 6 `PAGES` vs 3 in `dashboard.ts`; verbatim-duplicated `core/exceptions.py` in `embd`/`ocr`; `violent` variable name in `laya/eval/sweep.py`; frontend-admin-2's 12 noted items (heatmap month label, endpoint share-sort fallback, fixed-30d vs `budget_reset_days` basis, dead `timeAgo` export, evals cache keys omitting `orgId`, two-phase guardrail create retry duplicate path, etc.). Full details are in `COMMENT_CHANGELOG.md`; none were fixed or used to justify behavior claims beyond verified facts.

## 9. Limitations

- Subagent-reported comment counts are comment blocks/contiguous comment groups (ledger convention), not independently normalized physical lines; counts of files, changed sets, and comment-only diffs were independently verified.
- Reading was performed by the 16 dedicated subagents; the main agent independently verified ledgers, changed sets, comment-only diffs, and sampled many diffs across all three required languages, but did not re-read all 1,057 files line by line in this session.
- Excluded test files, generated migrations, email markup templates, generated TS shims, data/JSON, live probes, and vendor/build trees were not comment-reviewed per mission restrictions.
- Comments intentionally left historical finding codes where locally meaningful; obsolete ticket/roadmap jargon was removed where it obscured accurate explanations.
- No runtime behavior, API, schema, config value, test, or architecture doc was changed by this mission.

## 10. Git and safety state

- Branches/HEAD: `rust-dev` @ `b61d39a` before and after; no commits, pushes, resets, checkouts, stashes, clean, or history rewrites.
- Pre-mission baseline recorded at `/tmp/opencode/docs-mission-prestate.txt` (0 staged, 28 pre-existing modified files, 12 untracked entries including prior remediation tests + QA reports).
- This mission modifies 272 eligible source/config files with comment/docstring-only diffs and adds `docs/quality/code-documentation/{COMMENT_REVIEW_REPORT,FILE_COVERAGE_MATRIX,COMMENT_CHANGELOG}.md`. No tests, migrations, secrets, or non-eligible source files were changed. (A separate concurrent documentation-restructuring mission modifies `docs/**` and root `README.md`; those changes are not part of this comment mission.)
- Final git state recorded after report placement: branch `rust-dev`, HEAD `b61d39a`, staged 0; unstaged modified 291, deleted 284, untracked 430 (`git status --porcelain=v1 -uall`, 2026-12-15). This mixed worktree includes the concurrent documentation-restructuring mission (docs moves/rewrites/deletions and root/component doc updates), the 272 comment-only source/config changes of this mission, and pre-existing remediation/QA work; no commits or staging were performed. This comment mission's own contribution is 272 comment-only source/config files + 3 new report files under `docs/quality/code-documentation/`.

## 11. Artifacts

- `docs/quality/code-documentation/COMMENT_REVIEW_REPORT.md` (this file)
- `docs/quality/code-documentation/FILE_COVERAGE_MATRIX.md` — all 1,057 eligible files with per-file status, counts, notes, batch, language, exclusions
- `docs/quality/code-documentation/COMMENT_CHANGELOG.md` — consolidated 16-batch original→new purpose/reason change log
- Scratch ledgers/summaries: `/tmp/opencode/comment-reviews/` (not committed; source data for the reports)
