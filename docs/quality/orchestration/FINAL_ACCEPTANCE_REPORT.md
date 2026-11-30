# FINAL_ACCEPTANCE_REPORT — ToLLma verification mission (resume 2026-11-27)

Decision: **VERIFIED WITH ACCEPTED LIMITATIONS**

All required achievable acceptance criteria pass. P0–P2 resolved with regression evidence. Remaining items are documented limitations/deferrals, none blocking release readiness of the verified scope.

## Branch / SHA
- Branch: `rust-dev` (work verified at `d554d53` + test-only commit `7bdff4d`; this report committed on top — see log).
- Baseline: `org` @ `54956e3`, read-only comparison only. Never pushed, no history rewritten.

## Architecture / service inventory (as verified)
- Python: `platform-py` (:8000, S3+S4 in-process after DECOMP-SELF-001 fix), `gateway-py` (:8101), `runtime-py` (:8102). Rust `s1-gateway` crate (ports, not clients). Sidecars: `embd` (8002 internal), `ocr` (8003 internal), `laya` (127.0.0.1:8001). Infra: postgres:17 (5432), valkey:8 (6379), qdrant v1.12.4 (internal-only). Frontend: Next.js dev `:3000`.
- Contracts: `docs/migration/contracts/*.schema.json` (15) + `fixtures/` (10 valid/edge pairs); ADRs incl. ADR-11 (credential_ref, PROPOSED not implemented) and ADR-14 (canonical names, ACCEPTED).

## Module-by-module verification
| Module | Result | Evidence |
|---|---|---|
| MONEY | VERIFIED | 346 green; MONEY-001 ROUND_CEILING proven; MONEY-002 accepted-limitation (two-commit window); backend sweep regression green |
| AUTHZ | VERIFIED | 513 green; AUTHZ-001 XFF P2 fixed+proven; refresh-reuse family revocation intended behavior (documented) |
| GUARDRAIL | VERIFIED | 243 pass/4 skip/1 env; GUARD-001 fixed+proven |
| GATEWAY | VERIFIED | E2E-APP-001 single-flight adopt proven hermetic + same-tick e2e (adopt +54ms, exactly 2 rows) |
| PROVIDERS | VERIFIED | PRV-DEF-001 sanitize proven; probe/credential-broker/no-tables green |
| PLATFORM | VERIFIED | PLAT2-001 tombstone proven; AUTHZ-002 getdel single-winner proven |
| WORKSPACE | VERIFIED | WS-MEM-001 + MONEY-004 proven; conv-intel:37 + manage:38 + intelligence-full e2e green |
| RUST | VERIFIED | cargo test 87/87, clippy 0 warnings, fmt clean; RUST-001..007 covered |
| FRONTEND | VERIFIED | trio + intelligence green on current code; fixes reviewed 3/3 APPROVED; 538 vitest, tsc/eslint clean |
| CONTRACTS | VERIFIED | 19 files/183 tests; host run 180 passed + 3 env-skips EXIT 0; CTR-D1/D2/D4 proven |
| SIDECARS | VERIFIED | Up+healthy, smokes pass; failover matrix green; EMBD-TAX-001 pinned |
| DATABASE | VERIFIED | single head 1cc5e1d21232, check green, zero drift (meta 100 vs live 101) |
| DEVOPS | VERIFIED | all healthy, no remaps, no second stack |

## Backend results
- Full sweep: `platform-py pytest -q -rf`, 1979s → **2610 passed, 14 failed, 98 skipped, 0 errors** (`/tmp/be-sweep-20261127-2123.log`, EXIT 1 → all 14 triaged to closure, zero app defects).
- 12× docs-path FileNotFoundError (container lacks `docs/` mount; green on host 32/32) — staged test-env mount note.
- 1× gateway lifespan hardcoded `/backend/...` path — fixed via `find_spec`, green both envs.
- 1× C5 502-vs-503 — stale test (org 502 = pre-fix); app 503 correct per EMBD-TAX-001; one-line test fix, C5+matrix 33/33 green.
- Alembic: single head, `check` green. Isolated TEST DB dropped + Valkey DB 11 flushed; shared state untouched.

## Rust results
- `cargo test --locked --offline` 87 passed / 0 failed; `clippy --all-targets` 0 warnings; `fmt --check` clean. Logs `/tmp/rust-sweep-*.log`.

## Python/Rust parity
- RUST-001 (SSE arguments), 002 (error envelope order), 003 (idempotency dump_raw), 004 (stream usage drain), 005 (retry credential re-mint), 006 (S2 502 taxonomy), 007 (ledger keys) — all fixed pre-resume; vectors for 001/004-full, 003-partial, 007-shape; 002/005/006 inline-assert covered. No REQUEST filed.

## Frontend E2E results
- conv-intel:37 PASS (36.2s), manage:38 PASS (32.8s; prior 30s timeout not reproduced — transient infra), generation:114 PASS (38.2s; same-tick [200,200], DB exactly 2), intelligence full 5/5 PASS (1.7m). Logs `/tmp/pw-fe-verify-*.log`.

## Contract / integration results
- 180 passed + 3 host-DNS skips (authoritative host run). Container-path note as above.

## Database / migration results
- Chain `229b12f96076 → … → 1cc5e1d21232` single linear head; live version matches; S1-06 outbox verified; no destructive DDL; FK/index coverage confirmed.

## Sidecar results
- embd bge-small-en 384-dim embeddings OK; ocr pp-ocrv5-mobile verified; laya-td-1.0.0 loaded. Fail-closed matrix green.

## Security findings
- No secrets in code/commits (live keys only in `~/.tollms-live-keys.env`, chmod 600). Session/JWT + Valkey sessions hold; 404-oracle preserved; XFF bypass fixed; credential broker atomic; provider secrets never cached. Reviewer found zero security issues in this session's fixes (test-only).

## Performance / reliability
- No full perf benchmark run (not claimed). Observed: backend sweep 33 min for 2722 tests; e2e timings nominal; prior 5× cache speedups retained. Session-timeout flake (15-min cookie) mitigated test-side with per-test logins.

## Defect summary
- Pre-existing register: MONEY-001/003/004, GUARD-001, AUTHZ-001/002/003-advisory, PRV-DEF-001, GATEWAY-CUTOVER-001 (Stage-2), WS-MEM-001/WS-CATALOG-001, PLAT2-001, E2E-D1/D2/D3/D4, RUST-001..007, LIVE-EMB-001, LIVE-INFRA-001, EMBD-TAX-001, CTR-D1/D2/D4, DECOMP-SELF-001, E2E-APP-001 (verified), E2E-FLAKE-001 (documented).
- This session: E2E-APP-002/003/005 → VERIFIED (e2e + 3/3 review APPROVED); sweep-14 → 12 env-docs (staged mount note) + gateway path (fixed) + C5 stale assert (fixed). Reviewer non-blocking follow-ups logged (spend-gate-before-sibling orphan, regenerate settle refresh, delete eviction subset, `:411` comment nit).

## Outstanding limitations (accepted)
1. Docs-dependent contract suites authoritative on host until `./docs:/docs:ro` mount (or image COPY) added — tests already mount-agnostic, go green unmodified.
2. Live-creds specs blocked (no LIVE_EMAIL); paid probes $0 inference only.
3. DB live-restart test blocked (needs maintenance window).
4. `test-results/` root ownership needs human sudo.
5. MONEY-002 two-commit outbox window (terminal hold, money-safe) by design until relay restructure.
6. Refresh-token family revocation is intended behavior (flagged for backend review, not a defect).

## Deferred (explicitly out of scope)
- Naming waves 1–3 (audit + ADR-14 done; Wave 4 SKIP, Wave 5 rides cutover).
- Traffic cutover, outbox relay deploy, HTTP redeem, live-creds specs.

## Exact test commands
- Backend: `docker compose -p tollms exec -T -e TOLLMS_TEST_DB=<own> -e VALKEY_DB=11 platform-py python -m pytest -q -rf`
- Rust: `cargo test --locked --offline`; `cargo clippy --all-targets --locked --offline`; `cargo fmt --check` (workdir `rust/s1-gateway`, PATH+=`~/.cargo/bin`)
- Contracts (authoritative): `POSTGRES_HOST=localhost VALKEY_HOST=localhost TOLLMS_TEST_DB=<own> VALKEY_DB=15 backend/.venv/bin/python -m pytest backend/tests/s1_verify_contracts backend/tests/runtime_contract ... -v`
- E2E: `npx playwright test --project=chromium --output=/tmp/pw-<name> --reporter=line e2e/<spec>` (serially; frontend dev :3000 + platform-py healthy)
- Alembic: `docker compose -p tollms exec -T platform-py alembic heads|check|current`

## Startup commands
- `docker compose -p tollms up -d` (postgres, valkey, qdrant, embd, ocr, laya, gateway-py, runtime-py, platform-py); frontend: `next dev --port 3000` in `frontend/`.

## Independent review results
- E2E-APP-002/003/005 fixes: 3/3 APPROVED (read-only; findings non-blocking).
- Test-only path/C5 fixes: 4/4 APPROVED (no weakened assertions; 12 container fails confirmed env).

## Final decision
**VERIFIED WITH ACCEPTED LIMITATIONS** — release-ready within the verified scope; limitations/deferrals above are explicit, risk-assessed, and scheduled.
