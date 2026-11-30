# Deep-Testing Baseline (pre-change, Part 2.2)

- **Branch:** `rust-dev` @ `29252b8` (docs-only HEAD; last backend/rust change `0305187`)
- **Date (UTC):** 2026-11-26
- **Mode:** READ-ONLY sweep — no source edits, no commits, no container start/stop/restart/prune.
- **Backend full suite:** NOT re-run (12 min). Cited `/tmp/opencode/final2.log`
  (`2 failed, 2132 passed, 68 skipped`, 716.92 s); tree-unchanged verified via
  `git diff 0305187..HEAD -- backend/ rust/` → empty (intervening `c25a229`, `29252b8` are docs-only).

## Area split (pass / fail / env / blocked)

| Area | Pass | Fail (code) | Fail (env) | Blocked | Evidence |
|---|---|---|---|---|---|
| Backend (full suite, cited) | 2132 | 0 | 2 | — | `/tmp/opencode/final2.log`; tree-unchanged, see §1 |
| Backend new-dirs subset (fresh run) | 58 | 0 | 0 | — | `s2_contract` + `s1_boundary` + `s1_outbox`, 11.92 s, §1 |
| Contract (s2_contract, within subset) | all pass | 0 | 0 | — | §1 |
| Security (within full suite) | pass | 0 | 0 | — | `test_p25_full_security`, `test_phase2_security`, `test_security_audit`, `test_auth` all green in final2.log |
| Rust `s1-gateway` | 85/85 | 0 | 0 | — | `cargo test --locked --offline`, §2 |
| Rust lint/fmt | clean | 0 | 0 | — | clippy no warnings, `fmt --check` exit 0, §2 |
| Migrations (Alembic) | green | 0 | 0 | — | single head `1cc5e1d21232`, `check` clean, §3 |
| Docker / compose | config exit 0; 9/9 Up | 0 | 1 note | — | laya health flaps (unhealthy→healthy), §4 |
| Frontend unit (vitest) | 528 / 62 files | 0 | 0 | — | §5 |
| Frontend typecheck (tsc) | clean, exit 0 | 0 | 0 | — | §5 |
| Frontend e2e (Playwright) | — | — | — | BLOCKED | not run — needs-browser, §5 |
| Lint (ruff/mypy) | — | — | — | BLOCKED | both absent system-wide and in `backend/.venv`, §6 |

## 1. Backend

- `final2.log` (09:46 IST, i.e. after `0305187` 08:26, before docs-only HEAD 09:48):
  `2 failed, 2132 passed, 68 skipped`. Valid for current HEAD (empty diff on `backend/ rust/`).
- Fresh subset run with `POSTGRES_HOST=127.0.0.1 POSTGRES_PORT=5432 VALKEY_HOST=127.0.0.1 VALKEY_PORT=6379`:
  `58 passed` (`tests/runtime_contract`, `tests/boundary`, `tests/s1_outbox`).
- Port note: at final2.log time the stack used remapped ports (test log shows cache `127.0.0.1:6380`);
  the live stack now uses standard ports (`5432`/`6379`). Port values below are the live ones.

## 2. Rust (`rust/s1-gateway`, toolchain `~/.cargo/bin`, `cargo` not on default PATH)

- `cargo test --locked --offline`: **85/85** (46 lib + 4 main + 21 api + 2 costing_oracle + 8 differential + 1 sse_bytes + 3 sse_formats; 0 doc-tests). Matches `0305187` claim.
- `cargo clippy --locked --offline --all-targets`: clean (no warnings).
- `cargo fmt --check`: exit 0.

## 3. Migrations (run from `backend/`, `.venv/bin/alembic`)

- `alembic heads`: single head `1cc5e1d21232` (expected).
- `alembic check` (with `POSTGRES_HOST=127.0.0.1 POSTGRES_PORT=5432`): green —
  `No new upgrade operations detected.`
- (Procedural note: `alembic.ini` uses relative `script_location = alembic`, so the command
  must run with CWD `backend/`; invoking from repo root fails with "Path doesn't exist: alembic".)

## 4. Compose (read-only `ps` / `config` / `inspect` only)

- `docker compose -p tollms -f docker-compose.yml config`: exit 0 (stderr empty).
- 9/9 `tollms-*` containers `Up`: gateway-py, runtime-py, platform-py, postgres, qdrant,
  ocr, embd, laya, valkey. Health: 7 healthy; qdrant `Up` (no healthcheck); **laya flapped**
  `Up … (unhealthy)` in `ps` but `inspect` later showed `healthy`, failing-streak 0, and
  direct `curl 127.0.0.1:8001/health` returns `status ok, model_loaded true`.
- **Discrepancy vs mission brief:** brief states "`tollms-*` AND `nexus-*` both live" —
  **zero `nexus-*` containers exist** (`docker ps | grep -i nexus` empty). Reported, not fixed (read-only).

## 5. Frontend (`frontend/`, `node_modules` present)

- `npx tsc --noEmit`: exit 0.
- `npx vitest run` (v5.0.0): **62 files / 528 tests passed**, 3.58 s.
- Playwright e2e: **BLOCKED / needs-browser** — deliberately not run per brief.
  (`playwright.config.ts` + `e2e/` specs exist: admin, agents, analytics-settings,
  api-keys-*, auth-provider, … — recorded unrun, not missing.)

## 6. Lint

- `ruff`: **absent** (not on PATH, not in `backend/.venv/bin`). Recorded as BLOCKED/unavailable.
- `mypy`: **absent** (same). Recorded as BLOCKED/unavailable.
- `backend/.venv/bin` provides `pytest` and `alembic` only (of the checked tools).

## 14-item report

1. [backend-counts] Full suite cited as 2132 passed / 2 failed / 68 skipped — no re-run; tree-unchanged proof: `git diff 0305187..HEAD -- backend/ rust/` empty.
2. [backend-env-1] `test_laya_health_proxy_and_evaluate` → ENVIRONMENT: `ConnectError`, laya unreachable at 09:40 (remapped-port era); live laya now answers `/health` OK. Not a code failure.
3. [backend-env-2] `test_alembic_upgrade_head_on_fresh_db` → ENVIRONMENT: `FileNotFoundError: 'python'` — test shells out to a `python` binary that does not exist in this environment. Not a code failure.
4. [backend-subset] Fresh run of all three new dirs (`s2_contract`, `s1_boundary`, `s1_outbox`): 58/58 passed on live standard ports.
5. [contract] `s2_contract` green within that subset — no contract drift at baseline.
6. [security] Security test files green inside the full suite (`test_p25_full_security`, `test_phase2_security`, `test_security_audit`, `test_auth` — no failures attributed in final2.log).
7. [rust] `cargo test --locked --offline`: 85/85 — matches the `0305187` gate claim.
8. [rust-lint] Clippy clean + `fmt --check` exit 0.
9. [migrations] Single head `1cc5e1d21232`; `alembic check` green.
10. [docker-config] `compose config` exit 0; 9/9 `tollms-*` Up.
11. [docker-laya] Laya healthcheck flaps (unhealthy→healthy, service itself OK) — environment note, correlates with env failure #2's class; do not "fix" in this read-only part.
12. [docker-nexus] Brief premise wrong: no `nexus-*` containers exist — reported, untouched. Downstream parts must not assume nexus services are live.
13. [frontend] `tsc --noEmit` exit 0; vitest 62 files / 528 tests passed. E2E BLOCKED (needs-browser, not run per brief).
14. [lint-tools] ruff/mypy both absent (system + venv) — Python lint/typecheck BLOCKED until installed; Rust side (clippy/fmt) is the only lint signal available at baseline.
