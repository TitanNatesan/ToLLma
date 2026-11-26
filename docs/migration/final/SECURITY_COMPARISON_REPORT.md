# Security Comparison Report — FINAL-02

## Gates: UNCHANGED (spot-checks)

`git diff org rust-dev -- backend/src/tollms/core/` → **empty**. `core/` holds sessions, passwords, rate-limit, dependencies — all byte-identical. Public auth/keys/orgs routers untouched (API diff shows only `internal.py` additions + two seam delegations). Evidence the gates still hold: `test_phase2_security`, `test_p25_full_security`, `test_auth`, `test_session_hardening`, `test_audit_*` (guardrails, isolation, keys/IP, promptlog, ratelimit, trustabuse), `test_scope_isolation` — all green in the 2129-pass run; security suites **183/183**.

Spot-checks on the seamed paths (delegation preserves fail polarity):
- Key policy: `s3_client.check_pools` fallback is verbatim `check_pools`, fail-open preserved (`key_policy.py:326-336`); 404-oracle mapping unchanged (unknown/revoked → 404→401 upstream, never 403).
- Guardrail pre/post: fallbacks are verbatim `check_pre_sync`/`record_post_sync`, including 404-oracle and block-before-write ordering.
- Rust B2 fix: 403 key states verbatim; B1 hash-keyed cache (no secret-keyed cache reads); B3 ledger non-2xx fail-closed; `SERVICE_JWT_SECRET` required at startup, empty `INTERNAL_SERVICE_TOKEN` fails each internal call closed 503 (BUG-1, `main.rs`).

## New internal auth (additive, fail-closed)

- `apps/runtime_app/auth.py`: `require_internal_auth` on `POST /internal/v1/invoke` and `/probe` — shared `INTERNAL_SERVICE_TOKEN` bearer; missing/wrong → deny.
- Rust `service_auth.rs`: JWT mint/verify (`mint_service_token`/`verify_service_token`) with round-trip + wrong-secret + garbage unit tests.
- Contract §3 X-Service-Name/Version caller checks + `X-Request-ID` on every internal call (BUG-2 audit) — enforced at the HTTP cut; same-process paths don't cross trust boundaries.

## Credential broker improvement (ADR-11, human-APPROVED 2026-11-26)

Raw provider secrets no longer cross service boundaries in the design: S3 mints single-use 60-second `credential_ref`s (`POST /credential-mint`), S2 redeems once then decrypts via the canonical path with zero temps after use; double-redeem/expired → 404, unreachable → fail-closed 503 (`credentials.py:115-230`). Proven by 13 broker tests. HTTP redeem endpoint is the staged cutover item — same-process redeem covers now, so no secret ever traverses HTTP today.

## B-series fixes (review REJECT → fixed, commit `0305187`)

B1 hash-keyed cache · B2 403 key states verbatim · B3 ledger non-2xx fail-closed · B4 full-shape fingerprint + CPython-canonical idempotency · M1 per-format SSE · M2 timeout parity · M3/M4 guardrail parity · M5 spend source · m1–m12 · live BUG-1…BUG-6 (token+ref attach, X-Request-ID audit, ledger proof, media_options dict, pre-bytes release, full model identifier). `cargo clippy` + `fmt` clean.

## Residual risks

1. Relay undeployed — outbox rows accumulate until the sidecar/job cutover; unpublished == pending by construction (no loss, but no delivery yet).
2. Rust `policies()` empty until S4 `guardrail-eval` wiring (m7) — deterministic evaluation is parity-tested, but live remote verdicts are staged.
3. Images/video 422 on the Rust edge — Python edge remains serving; no exposure until cutover.
4. No new secrets introduced; `.env.example` adds only port vars. Fernet/Valkey/Qdrant handling untouched.

## Verdict

No gate weakened, no trust boundary opened, fail polarities preserved verbatim; internal auth + credential broker strictly improve the posture. Residuals are staged cutover items, all recorded with fail-closed defaults.
