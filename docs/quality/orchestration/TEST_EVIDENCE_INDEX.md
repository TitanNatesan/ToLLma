# TEST_EVIDENCE_INDEX.md

## Backend
- (pending) full pytest run log → /tmp/be-sweep-<date>.log (commit SHA, counts, duration).

## Rust — COMPLETE 2026-11-27 (SHA d554d53, all green)
- `cargo test --locked --offline` EXIT 0: 87 passed, 0 failed → /tmp/rust-sweep-test.log
- `cargo clippy --all-targets --locked --offline` EXIT 0, 0 warnings → /tmp/rust-sweep-clippy.log
- `cargo fmt --check` EXIT 0 → /tmp/rust-sweep-fmt.log

## Contracts / DB / Sidecars / DevOps — COMPLETE 2026-11-27
- Authoritative: 180 passed, 3 skipped, EXIT 0 → /tmp/contracts-db-2026-11-27.log (attempt4, host venv + localhost routing)
- Container attempt: 12 path-FAILs (env portability, /app mount) — NOT contract logic
- DB: single head 1cc5e1d21232, check green, zero drift (meta 100 vs live 101 = alembic_version)
- Sidecars: embd/ocr/laya Up+healthy, smokes PASS

## Frontend E2E (current code = `d554d53` + untracked e2e only)
- /tmp/pw-finalcheck.log — EXIT:0 (chat-empty-state:80, analytics-settings:237, catalog:17/114, platform-qa:179) — PRE-RESUME, predates final gate.
- /tmp/pw-114/.last-run.json — passed — PRE-RESUME, predates `apiBase` cleanup → MUST RERUN.
- /tmp/pw-manage1/error-context.md — manage:38 FAIL (30s GET timeout, Loading shell) — PRE-RESUME, cause undetermined → MUST RERUN with isolation forensics.
- FE-VERIFY-01 conv-intel:37 PASS 36.2s → /tmp/pw-fe-verify-37.log (2 passed, EXIT 0).
- FE-VERIFY-02 manage:38 PASS 32.8s → /tmp/pw-fe-verify-38.log (2 passed, EXIT 0; pre-forensics :3000 55ms, /health 3ms, no competing runner).
- FE-VERIFY-03 generation:114 PASS 38.2s → /tmp/pw-fe-verify-114.log (2 passed, EXIT 0; same-tick [200,200], DB exactly 2).
- FE-VERIFY-04 intelligence full PASS 1.7m → /tmp/pw-fe-verify-intel.log (5 passed, EXIT 0).

## Live (prior, not to repeat without cause)
- OpenWebUI suites 18/18 green; paid probes $0 inference (keys in ~/.tollms-live-keys.env, never committed).
