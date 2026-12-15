# Security Limitations and Accepted Risks

This document consolidates active accepted risks, residual exposures, and deferred hardening. Historical accepted-risk rows and audit records are preserved under `docs/archive/quality/security/ACCEPTED_RISKS.md`; re-confirm acceptance on architecture change.

## Accepted / documented risks

| Risk | Status | Rationale / residual exposure | Re-review trigger |
|---|---|---|---|
| Provider DNS-rebinding TOCTOU | Accepted / partially mitigated | Provider base URL is validated in `core/egress.py` (resolution checked) but provider adapter dials resolve via OS; tools pin DNS per request, provider path does not hold a pin. Mitigation exists for SSRF approval (literal/private/resolved rejected); residual check-to-connect window unquantified. | Add DNS pinning to provider dial path or measured incident |
| Valkey-down fail-open idempotency and rate windows | Accepted (narrowed) | Public gateway rate windows and idempotency claims fail open by design (availability); unreadable spend counters fail open in Python edge (Postgres cap backstop before Valkey for capped keys); Rust spend snapshot/fallback failures are fail-closed 503. Ledger writes fail closed. Residual: duplicate side effects/billing on outage; uncapped keys unthrottled. | Production requirement or incident; revisit fail-closed mode |
| Breaker per-process state | Accepted | Circuit breaker state lives in each process; multi-replica deployments may trip inconsistently. Single active replica per deployable currently. | Multi-replica scaling |
| Scheduler `wait=False` drops in-flight jobs on shutdown | Accepted | Bounded shutdown can drop scheduled work; jobs idempotent/retry next sweep; relay/ingest use bounded joins. | Add durable job queue |
| Guardrail pre/post fail-open on workspace/remote outage | Accepted (policy-dependent) | Evaluator/bridge outage follows policy `failure_action` (default allow) or fails closed when blocking pre policy sets block; streaming post blocks recorded audit-only; no alert metric configured. | Add fail-open metric/alert and stricter defaults |
| Oversized media idempotency (>256 KiB) | Accepted | Media outcome not stored for replay; same-key retry may re-execute/re-bill; 409 reuse rejected; log-disclosed. | Durable media outcome state design |
| Internal credential redeem callable by shared token holder | Accepted with cutover expiry | Any `INTERNAL_SERVICE_TOKEN` holder can redeem/resolve provider material (decrypt oracle); purpose-only audit logs; Rust service JWT is alternative but shared token remains valid path. Require mTLS/caller-cert narrowing before exposing internal plane beyond trusted network. | Production cutover / external exposure |
| Repository/catalog reads allow pending accounts | Pending owner intent | `get_current_user` on some read paths (catalog/repository/legal/privacy) permits pending-verification accounts catalog metadata reads (no secrets); key routes use `require_active_user`. Confirm product intent. | Product owner decision |
| ai-elements vs app-local primitive duplication | Deferred with justification | UI duplication only; consolidation touches message/reasoning render paths with regression risk > finding value. | Visual regression harness |
| Composite agent-runs index suggestion | Accepted | Single-column index resolves missing-index finding; no slow-query evidence for composite. | EXPLAIN evidence from populated DB |
| Share-link unthrottled views | Accepted design | Unguessable 24B token; no view rate limit; token revocation/expiry enforced. | Abuse evidence |
| Provider creation flood guard spend-bounded not rate-bounded | Verified/accepted | Churn/heavy limits on provider creation; reads/logout/me untouched; key-context cache bounds. | Abuse evidence |
| Pinned-DNS global lock | Documented tradeoff | Tool `pinned_dns` holds process-global lock while patching `getaddrinfo` for fetch duration; concurrent requests for other hosts fall through; worst case dials validated-public answer; throughput contention possible under heavy tool load. | High tool concurrency or measured latency |
| Platform spend-snapshot endpoint fail-open zero on internal DB failure | Accepted residual | Pre-existing endpoint shape returns zero spend on internal DB error; gateway key resolution normally fails first during outage; Rust broker snapshot treats transport/error as 503 but a fabricated 200 zero could under-enforce. | Harden endpoint to 503 |
| Prompt-log metadata persists after body expiry | Documented / counsel sign-off? | Retention NULLs encrypted bodies/tokens, metadata rows remain forever; privacy policy may require metadata deletion — needs counsel/operator confirmation. | Privacy/legal review |
| Zero-retention check DB error suppress capture counter only | Accepted (fail-closed) | `_zero_retention_applies` fails closed (suppresses capture); emits `promptlog.zero_check_failed` counter; no alert wired. | Observability alerting |
| Admin reads audit is event log only | Accepted | `/api/admin` reads emit JSON event lines (`admin.read`), not persisted to a dedicated admin audit table; security_audit covers security events. | Audit requirements |
| Cross-plane trace stitching absent | Design limitation | Public request ids and internal conversation trace ids are distinct id spaces; prompt logs/ledgers correlate within plane. | Unified trace requirement |
| Legal hold global purge gate | Accepted behavior | Any active legal hold defers all due account purges (fail-closed), potentially delaying unrelated erasures; scoped hold design deferred. | Privacy SLA concern |

## Deferred / not implemented hardening

- **No MFA/TOTP/passkeys**; destructive account actions rely on fresh confirmation (password or recent Google session). No step-up for credential writes/key rotation.
- **Pre-auth `/v1/*` IP flood limiter** remains an unimplemented proposal; unknown-key floods reach auth/DB path before per-key limits.
- **HSTS environment check nuance**: Python middleware sets HSTS only when `environment == "prod"`; `prod*` variants (`production`, `prod-eu`) pass prod secret gates but may not receive HSTS; configure exact `ENVIRONMENT=prod` or align code. Rust uses `prod*` detection.
- **KEK rotation production operation**: code supports envelopes/registry, but key frozen on v1; approval gates unsigned; no production rotation performed/validated.
- **Purge ledger gaps**: historical audit found prompt logs/guardrail triggers/request logs/api_request_logs/export_events surviving account purge via SET NULL FKs; verify current scheduler purge coverage and close if still present (do not assume fixed).
- **Production posture**: no TLS/reverse proxy, dev images/root containers, shared broad `.env`, no external secret store, no automated backups/restore drill, no OTel/collector/alerting; production cutover not authorized.
- **Frontend XSS/CSP**: API responses carry CSP; frontend deployment must add page-level CSP/security headers at reverse proxy. Off-origin API base configurable; production must pin same-origin/proper origin.
- **Supply chain**: base images in some Dockerfiles unpinned; `uv.lock` not audited in main CI; semgrep non-blocking first cycle; SBOM regeneration manual.
- **Guardrails**: prompt injection/unsafe content detection is best-effort, not guaranteed; streaming post output cannot be withheld; Laya accuracy limited; Rust local policy resolution staged.
- **Tool approval resume limitation**: approved call args not persisted; resume re-prompts/re-parks (documented product decision).
- **Tool output truncation 4000 chars** drops longer outputs; no secrets quarantine beyond regex shapes.
- **Admin/security operational access**: operator DB/container access is privileged and not constrained by app controls.

## Accepted residual notes from manual QA (2026-12-15)

- Gateway in-process key-context cache can lag key policy edits up to ~30s (platform cache invalidated immediately; denial verified after TTL).
- Budget admission uses pre-flight reservation estimates; concurrent bursts within reservation headroom can settle above cap before subsequent requests are denied.
- One orphaned queued run remains in local QA database from before DEF-QA-03 fix (historical artifact; no migration).
- External-provider/SMTP/OAuth/production-only paths remain untested live due environment/credential constraints; production signup branch covered by monkeypatched test.
- Accepted non-blocking review nits: UTC label locale hardcoded; toasts under dialog dimmed/unclickable; compose hard-pins `SPEND_SNAPSHOT_URL` overriding `.env`; loading notice aria-live; no retry control on KB embedding load error; swallowed IntegrityError unlogged.
