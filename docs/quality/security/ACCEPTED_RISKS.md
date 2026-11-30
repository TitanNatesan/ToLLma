# Accepted Security Risks (SEC-12 live record)

Source: `docs/quality/audit/TOLLMA_COMPREHENSIVE_CODEBASE_AUDIT.md:437-438` (INFORMATIONAL, no sub-IDs in audit).
IDs below (`SEC-12a`–`d`) are live-record labels only, not audit IDs.
Rule: acceptance expires on architecture change in the affected area — re-confirm then.

| ID | Risk | Audit rationale | Residual exposure | Status |
|---|---|---|---|---|
| SEC-12a | DNS-rebinding TOCTOU — provider path lacks DNS pin | Accepted / documented (thin: one clause, no threat model; §24 implies the SSRF egress engine stays as-is) | Attacker-influenced DNS re-resolution on provider egress; check-to-connect window unquantified | ACCEPTED-PENDING-OWNER-CONFIRMATION — SSRF egress owner to supply residual statement |
| SEC-12b | Valkey-down fail-open idempotency (Python best-effort usage) | Deliberate hardening contrast with Rust fail-closed; documented accepted polarity (DUP-02, now fail-closed for money paths per owner decision; residual is non-money paths) | Duplicate side effects on Valkey outage; runbooks assuming "Valkey down = degrade" break silently at cutover | ACCEPTED (narrowed by DUP-02 fail-closed enforcement on spend/ledger) |
| SEC-12c | Breaker per-process state | Accepted / documented (no owning file:line, no rationale, no reviewer in audit) | Inconsistent tripping under multi-process deploy; scope unquantified | ACCEPTED-PENDING-OWNER-CONFIRMATION — reliability owner to supply breaker file:lines + sign-off |
| SEC-12d | Scheduler `wait=False` drops (shutdown can drop in-flight jobs) | Accepted, documented; shutdown drain otherwise correct; 10s stop budget tight but workable | In-flight scheduled jobs lost on shutdown/restart within budget | ACCEPTED |

## Adjacent accepted designs (separate findings, not SEC-12 — pointers only)

- SEC-11 share-link unthrottled views — ACCEPTED_DESIGN ("Intentional; unguessable 24B token"). Audit §17.
- SEC-07 provider flood guard spend-bounded not rate-bounded — under verification (see tracker).
- PERF-06 pinned-DNS global lock — INFORMATIONAL documented tradeoff; likely counterpart to SEC-12a (audit does not link them explicitly).
