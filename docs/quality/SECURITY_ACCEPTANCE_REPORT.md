# Security Acceptance Report

Mission: production-readiness transformation (PR-2026-12-08), security-acceptance lane.
Repo/branch: `rust-dev` at `/home/ond/Projects/ToLLms`. Date: 2026-12-09.
Scope: security controls evidenced in the mission records and cited code locations. No new code review, no test execution, no commits.

Evidence rule: every claim below cites a record or code location. Anything not evidenced in this record is marked **UNKNOWN** rather than assumed. "VERIFIED" means an owner agent ran it and the named reviewer approved the frozen diff; it does not mean this lane re-ran it.

Sources: `docs/quality/REQUIREMENT_TRACKER.md` Part 9 (PR-2026-12-08), `docs/quality/FINAL_RELEASE_READINESS_REPORT.md`, `docs/quality/security/ACCEPTED_RISKS.md`, `docs/security/THREAT_MODEL.md`, `docs/security/AUDIT_LOG.md`, `docs/architecture/SERVICE_OWNERSHIP.md`, `docs/architecture/API_CONTRACTS.md`, `docs/deployment/*`, `docs/development/RUST_CUTOVER.md`.

## 1. Controls verified this mission

| # | Control | Evidence | Verdict |
|---|---|---|---|
| 1.1 | Internal service-identity JWT: alg pinned HS256, `exp`+`sub` required, 60s exp leeway, `iat`/`nbf` not verified, no fall-through to the shared token once a JWT-shaped credential fails | `backend/src/tollms/api/internal_auth.py:31-34,74-92,95-106`; Rust mint `rust/gateway/src/service_auth.rs:12-48`; RW-18 `REQUIREMENT_TRACKER.md:196` (16 JWT tests + 170 Rust tests, both sides reviewer APPROVED) | VERIFIED |
| 1.2 | Distinct-secrets guard: `SERVICE_JWT_SECRET` must differ from session `JWT_SECRET`; prod raises `ConfigurationError`, non-prod warns | `internal_auth.py:47-59` (import-time); documented `docs/development/RUST_CUTOVER.md:5-14` | VERIFIED |
| 1.3 | Owner-scoped model resolution + UUID authorization + cross-org 404 with no global fallback | RW-04 `REQUIREMENT_TRACKER.md:182` (org pin `[org_id]`, personal `[]`, row UUIDs are the sole authorization identity, label display-only, 134 tests, reviewer APPROVED); caller rule `API_CONTRACTS.md:81-105` | VERIFIED |
| 1.4 | Prompt-log/text redaction in Rust: secrets redacted from every `Debug`, media bytes `Debug`-redacted, prompt texts never logged locally | RW-18 `:196`, RW-07 `:185`, RW-03 `:181` ("full attested payload incl. texts never logged locally"; 149 Rust tests, reviewer APPROVED) | VERIFIED for local logging; the payload is still sent in plaintext to `/internal/v1/prompt-log-append` (3.5) |
| 1.5 | Budget/pool fail polarity: money/ledger fail-closed; pool check fail-open at Python parity; reservation/idempotency/guardrail fail-open by design with Postgres cap backstop and ledger truth | RW-19 `:180`, DUP-02 `:79`, M1/M2 `ACCEPTED_RISKS.md:13-14`, `FINAL_RELEASE_READINESS_REPORT.md:64-67` | VERIFIED AS DESIGNED (not uniformly fail-closed) |
| 1.6 | Reservation exactly-once refund on client disconnect / ledger failure | RW-14 `:192` (`ReservationGuard` refunds exactly once on SSE drop, disarmed on settle/refund, key-scoped; 153 tests, reviewer APPROVED); residual: `pop_reservation` GET+DEL non-atomic (RW-13, `:191`) | VERIFIED with concurrency residual |
| 1.7 | Frontend query cache cleared on identity change | FE-01 `:239` (owner-stamped chat persistence, refresh→`/auth/me`→`setUser`, chat-key reset, per-request SSR client, postStream reset; Round 2 reviewer APPROVED, tsc/lint/vitest 542 green); dedicated identity-reset tests queued | VERIFIED (tests queued) |
| 1.8 | `x-api-key` accepted at the Rust edge with verbatim indistinguishable 401s | RW-09 `:187` (precedence, identical 401 body, 172 Rust tests, reviewer APPROVED). Drift: `API_CONTRACTS.md:41-44` still lists `x-api-key` as Rust-unsupported | VERIFIED; contract doc stale (LOW) |
| 1.9 | OCR dependency change rationale | IN-04 `:229`: four dependents changed to `ocr: service_started` because readiness never consults OCR, KB ingest catches OCR failure, and `/ready` needs an operator capability flag; reviewer APPROVED | VERIFIED |
| 1.10 | Compose resource caps and network posture | IN-06 `:231` (Laya 4g/2cpu, peak 1.94GiB, `/ready` healthcheck); logging caps + 30s grace `FINAL_RELEASE_READINESS_REPORT.md:104-106`; loopback binds `PRODUCTION_DEPLOYMENT.md:255-258` and tracker `:148`. Open: single network + broad `.env` injection (IN-08 `:233`), uncapped services (IN-10 `:235`) | PARTIALLY VERIFIED |

## 2. Controls verified previously (cited, not re-run)

| Control | Where verified |
|---|---|
| Authn/authz ladder matrix | SEC-03 `REQUIREMENT_TRACKER.md:44`; AUTHZ module `:9` |
| Tenant isolation (XOR scope + 404-oracle everywhere) | `docs/implementation/v2/FINAL_IMPLEMENTATION_REPORT.md:39`; DUP-04 `REQUIREMENT_TRACKER.md:76` |
| Secrets/KEK envelope, `kid` versioning, 120s decrypt cache | SEC-04 `:45`; PERF-02 `:104`; T2 below |
| Prod boot gates (placeholder `JWT_SECRET`/`SECRET_KEY`; internal token required in prod or with inter-service URLs) | M2 `:149`; ENV-05 `:43`; `docs/deployment/ENVIRONMENT_CONFIGURATION.md:200-218` |
| Internal token gates on `/internal/v1/*` (15/15 routes) | SEC-01 `:41`; ENV-05 `:43`; `FINAL_RELEASE_READINESS_REPORT.md:64` |

These stand as prior evidence; this mission did not re-execute them.

## 3. Open security items

| ID | Item | Severity | Owner | Status |
|---|---|---|---|---|
| FE-02 | Bearer token in localStorage (`frontend/src/store/auth.ts:7-29`) | P2 | frontend | NOT_STARTED (`:240`) |
| BE-17 | No CSRF mechanism; SameSite-only posture undecided | P2 | reviewer + backend | NOT_STARTED (`:215`) |
| IN-08 | Single default Docker network + broad `.env` injection into 9 services | P2 | general | NOT_STARTED (`:233`; `PRODUCTION_DEPLOYMENT.md:275-279`) |
| BE-11 / m5 | Internal shared-secret transport, no TLS/mTLS, no caller identity beyond token possession | P1 | backend | NOT_STARTED (`:209`); m5 accepted with CUTOVER expiry (`ACCEPTED_RISKS.md:17`); TLS is REQUIRED-FOR-PROD (`PRODUCTION_DEPLOYMENT.md:253-271`) |
| 3.5 | Prompt bodies and model IO cross the internal seam in plaintext HTTP | P2 | backend + general | OPEN by design; no transport encryption (`API_CONTRACTS.md:50-76,130`) |
| 3.6 | Service-JWT replay window: 60s TTL + 60s leeway = up to 120s acceptance, claims only `{sub,exp}`, no `jti`/replay cache | P3 | rust + backend | DOCUMENTED residual (`service_auth.rs:12-23`, `internal_auth.py:32-34`) |
| SEC-12a | DNS-rebinding TOCTOU on provider egress | P2 | SSRF egress owner | ACCEPTED-PENDING-OWNER-CONFIRMATION (`ACCEPTED_RISKS.md:9`) |
| SEC-12c | Breaker per-process state | P3 | reliability owner | ACCEPTED-PENDING-OWNER-CONFIRMATION (`:11`) |
| M3 | Guardrail pre/post fail-open on workspace-client outage, no alert metric | P3 | guardrail owner | ACCEPTED-PENDING-OWNER-CONFIRMATION (`:15`) |
| i3 | Repository reads allowed for pending accounts | P3 | product owner | PENDING-OWNER-INTENT (`:18`) |
| m2-media | Oversized billed media outcome not replayable; same-key retry re-bills | P3 | backend + product | ACCEPTED, needs contract-state decision (`:16`) |
| valkey-maxmemory | Valkey runs `--appendonly yes` only, no `--maxmemory`; monitoring assumes a cap | P3 | general | OPEN (`docker-compose.yml:402-409`; IN-10 `:235`) |

Sign-off bundle for the accepted rows is tracked as EX-03 (`REQUIREMENT_TRACKER.md:278`, BLOCKED_EXTERNAL_AUTHORIZATION).

## 4. Independent review verdicts this mission

- **Approved (security-relevant):** RW-02, RW-18, RW-04, RW-09, RW-19, RW-03, RW-14, RW-05 (round 2), RW-06, RW-07, RW-08, RW-11, BE-02 (round 2), BE-03, BE-12, IN-04, IN-05, IN-06, IN-07, FE-01 (round 2), FE-03, FE-05/FE-06/FE-07, FE-10, FE-12/13/14/15/17 (`REQUIREMENT_TRACKER.md` Part 9 rows).
- **Approved with residuals:** RW-01 (local `policies()` still empty), RW-12 (CORS/security headers/access log not ported), RW-15 (no compose healthcheck probe in image).
- **Not yet reviewed because not implemented:** RW-10, RW-13, RW-16, RW-17, BE-11, BE-17, FE-02, IN-08, IN-01 (`:188,191,194-195,209,215,226,233,240`).
- **Testing only:** FE-01 has reviewer approval but its dedicated identity-reset/owner-stamp tests are queued (`:239`).

## 5. Threat-model delta

| Threat | Delta |
|---|---|
| T1 SSRF via CUSTOM `base_url` | PARTIALLY MITIGATED; DNS-rebinding TOCTOU remains accepted-pending (SEC-12a), no new evidence this mission |
| T2 Single-version credential KEK | MITIGATED previously (SEC-04 envelope + registry; prod rotation still blocked EX-02) |
| T3 Gateway fail-open on Valkey outage | PARTIALLY MITIGATED: money/ledger now fail-closed (DUP-02); limits/idempotency/guardrails remain fail-open (M1/M2/M3 accepted); Rust parity RW-19 |
| T4 No centralized security audit log | MITIGATED previously (`docs/security/AUDIT_LOG.md`) |
| T5 No pre-auth flood guard | **UNKNOWN** in this record — not re-verified this mission |
| T6 Missing response hardening | Python: **UNKNOWN** here; Rust CORS/security headers/access log NOT ported (RW-12 residual) |
| T7 Single JWT key / silent fallback | PARTIALLY MITIGATED: prod placeholder gate (M2) + distinct-secrets guard (1.2); session key remains one HS256 secret without `kid` |
| T8 No MFA | UNCHANGED (deferred, P1) |
| T9 Frontend off-origin API / token exposure | PARTIAL: cache-on-identity-change fixed (FE-01); localStorage bearer open (FE-02) |
| T10 Org privilege surface strings | MITIGATED per prior SEC-03 ladder; no new negative-test evidence here |
| NEW: service-JWT replay window | ACCEPTED residual (3.6), should be bounded before external exposure |
| NEW: internal seam plaintext | OPEN (3.5), tied to BE-11 and prod TLS termination |

## 6. Verdict

Evidence supports a conditional acceptance only: no Blocker was found in the reviewed surface, but several P1/P2 items are unimplemented, and five accepted risks still lack owner sign-off.

**SECURITY ACCEPTANCE = CONDITIONAL** — full acceptance requires: (1) owner sign-off on SEC-12a (SSRF egress owner), SEC-12c/M3 (reliability/guardrail owners), i3 (product owner) and m2-media (backend + product), tracked as EX-03; (2) disposition (fix or explicit acceptance) of FE-02, BE-17, IN-08, BE-11 with TLS/mTLS before external exposure, the service-JWT replay window, and Valkey `maxmemory`; (3) TLS termination at a reverse proxy plus a validated prod overlay before any non-loopback deployment; and (4) final sign-off by the security owner of record on the cutover checklist. Until then the stack is dev/shadow-only.
