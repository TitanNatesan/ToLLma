# AUTONOMOUS REQUIREMENT COMPLETION — EVIDENCE REGISTER

Mission evidence index. Each entry pins the exact artifact that justifies the
tracker disposition. No claim without a pointer. Sorted by requirement.

## Legend

- `diff:` frozen diff file + line count (regenerated, never edited).
- `tests:` command + exit + counts as reported by the executing lane.
- `review:` reviewer verdict + session lineage.
- `qa:` Agent-C browser evidence or BLOCKED reason.

## Closed requirements

### BE-05 — Sync-in-async (VERIFIED)
- diff: /tmp/opencode/be05.diff (113 lines): `db/session.py` run_db_sync,
  `core/dependencies.py:84` await offload, `manager.py` warn-once.
- tests: subset `test_auth.py + test_cache.py` 39 passed exit 0;
  full `2888 passed / 149 skipped / 20 failed` with per-class tester ruling
  (2 reproduced = schema branch-state, fixed; 18 environmental unreproduced).
- review: APPROVED (semantic preservation, offload correctness, pure-observability).
- Follow-ups: 33 remaining sites + gateway limits chain (separate slices).

### BE-17 — CSRF (VERIFIED, residuals R1–R4)
- diff: /tmp/opencode/be17.diff (159) + /tmp/opencode/be17-fix2.diff (307 cumulative).
- tests: `test_auth.py + test_session_hardening.py + test_import_boundaries.py`
  33 → 37 passed exit 0.
- review: decision (b) + mechanism APPROVED + final APPROVED after fix cycle 2.
- Residuals: R1 runtime exemption conditional; R2 citations pinned as supplied;
  R3 missing-Origin compat; R4 counts not independently executed.

### BE-18 — Stale monkeypatch seams (VERIFIED)
- tests: 301 collected/passed serially after 39-patch retarget (test-only change).

### FE-01 — Identity cache clearing (VERIFIED automated; browser blocked EX-05)
- tests: `chat-identity.test.ts` 5 new + `auth.test.ts` 2 = 7/7; FE-02 scope file
  `api-cookie-auth.test.ts` 7/7; 5-file scope 29/29; tsc 0.
- impl: reviewer APPROVED (owner-stamped chat, refresh resync, SSR-safe client).
- qa: authed browser proof blocked EX-05.

### FE-02 — httpOnly-only tokens (VERIFIED; browser blocked EX-05)
- diff: /tmp/opencode/fe02.diff (402 lines, 4 files +58/-108);
  follow-up `services/trust.ts` +2/-3.
- tests: tsc 0; 29/29 scope; rg zero localStorage-token readers.
- review: APPROVED (completeness, correctness, BE-17 interaction, no regression).
- qa: node-scope PASS; E2E/DOM blocked EX-05 class.

### FE-18 — Stale e2e testids (VERIFIED scoped)
- tests: tsc 0; Playwright single-spec exit 0 (2 passed, 1 skipped LIVE-gated).
- Scope: retargeted lines statically proven (zero-importer proof + live testids);
  full live execution needs LIVE creds (EX-05 class).

### RW-10 — In-app surface parity (VERIFIED)
- diff: /tmp/opencode/rust-batch-rw10.diff (563 lines).
- tests: `cargo test` 183 passed; clippy 0; fmt clean.
- review: APPROVED (wire parity, exactly-once disconnect, justified non-ports).

### RW-13 — Atomic counters (VERIFIED, inherited residuals F1/F2)
- tests: 179 passed; clippy 0; fmt clean. review: APPROVED.

### RW-14 — Reservation leak/ledger frames (VERIFIED)
- tests: 153 passed. review: APPROVED.

### RW-15r — Image probe + digests (IMPLEMENTED_PENDING_QA)
- `rust/gateway/Dockerfile`: curl layer + 2 digest pins; `docker build --check` 0.
- compose: gateway-rs healthcheck wired; postgres + qdrant pins; `config` exit 0.
- Pending: image rebuild + recreate (activates curl/healthcheck).

### RW-18 / BE-11 — Service JWT (VERIFIED, residuals)
- tests: 16 JWT + 170 Rust. review: APPROVED both sides.

### IF-05 — Laya /health (fix IMPLEMENTED_PENDING_QA; 503 case UNVERIFIED)
- `laya/app.py:71-95` (503 + unavailable); py_compile 0; config 0.
- 503 unit case placed verbatim in `laya/tests/test_api.py`; verification
  BLOCKED-ENV (no pytest in host shell or laya image; nothing installed).
- Pending: `up -d --build laya` + pytest-capable env.

### NEW-QA-2 — Anonymous 404 (closed by-design)
- Evidence: `proxy.ts:15-18` + `Shell.tsx` double-gate; exempting would leak an
  existence oracle. Authed-404 render reasoned-not-verified (EX-05).

### Browser QA ledger
- Backend health endpoints PASS (platform :8000, legacy :8101, runtime :8102,
  shadow :8103, laya :8001).
- Public surface (a)(b)(c) PASS on host `:3000` (since reaped — restart needed
  for future runs). NEW-QA-1 resolved-then-recurring (see tracker).
- Authed workflows BLOCKED EX-05 throughout (no `.venv/.env`, no password).

## Open verification debts (non-blocking, tracked)
- Contract tests fixed 9/9 (exact 18-name set; stricter than before).
- Tester owns: FE-02 assertions (done 29/29), contract drift (done 9/9).
- 18 remaining full-suite failures: environmental/unreproduced under BE-05 tree.
