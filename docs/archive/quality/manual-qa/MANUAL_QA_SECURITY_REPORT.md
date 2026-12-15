# ToLLma — Manual QA Security Report

Scope: local-stack security behavior verified through the browser MCP (session-authenticated probes), supplementary curl, and read-only DB inspection. No destructive exploitation, DoS, or production testing. Local environment only — **no production system exists**; production-only controls are listed separately.

## Summary

| Area | Result | Evidence |
|---|---|---|
| Authentication (login/logout/session/replay) | PASS | B01–B11; logout → /login, protected route redirect, back-after-logout shows no content; verify replay idempotent |
| Auth-before-validation (Rust edge) | PASS | live: no-auth / garbage-key / no-body on `:8101/v1/chat/completions` → 401/401/401; malformed JSON / missing messages → 422 |
| Invalid/revoked API key | PASS | bad key 401; revoked key 401 on `/v1/models` and `/v1/me`; soft-deleted tombstone honored immediately |
| Authorization enforcement server-side | PASS | plain org member: 8 protected org ops → 404 oracle; admin/platform endpoints → 403 FORBIDDEN for non-admin (T02) |
| Tenant isolation (personal resources) | PASS | second user probes against first user's conversation/branch/provider/key/key-analytics/export/insights/agent/KB → all 404 (14 endpoints, T02) |
| Org member lifecycle | PASS | suspend → org GET 404, org list empty, UI "Organization not found"; reactivate restores; removed member same |
| Root protection | PASS | leave/remove/suspend root → 409 CONFLICT; team member removal of root blocked |
| Permission grants | PASS | team permission set grant immediately effective; Teams still forbidden without grant; budgets gated with explicit message |
| Guardrail enforcement | PASS | Prompt Injection Guard (HIGH/block/pre) → Chat blocked pre-provider: `/api/v1/gateway/stream` 403, UI "guardrail_blocked: Prompt Injection Guard: prompt_injection"; trigger recorded |
| Secret masking | PASS | API key raw shown once only; list/details show prefix; provider credentials display `base_url` only, no secret in DOM/console/network; audit inspect states "Sensitive values (••••••) are never displayed." |
| Error message leakage | PASS (minor gap) | generic "Invalid email or password." for unknown user and wrong password for existing account; no stack traces in API errors; **signup reveals "email already registered"** (DEF-QA-07, P3) |
| Audit attribution/redaction | PASS | org audit: 11 lifecycle events with actor/action/resource; inspect payload redacted; action filter works |
| Admin console separation | PASS | non-admin: UI denial + 403 APIs; promoted admin: /admin loads 13 telemetry + 6 compliance sections; promotion reverted after test |
| Signup/session hygiene | PASS | age confirmation required; weak password blocked; session survives reload; refresh cookie flow works silently |

## Findings

- **DEF-QA-07 (P3)** — account enumeration at signup (`email already registered`). Login and password reset are generic. Recommend generic signup response.
- No cross-tenant data exposure, no authorization bypass, no credential exposure, no P0/P1 security defects found in the manual pass.
- Auto-generated console errors from `GET /active-generation` 404 (DEF-QA-08) are functional noise, not a leak.

## Production-only checks NOT performed (no production environment exists)

TLS termination, HSTS on the canonical prod hostname, `Secure` cookie enforcement in prod, mTLS/service-identity hardening for internal seams, per-service secret scoping, secret-strength/distinctness boot gates, proxy-aware XFF trust, SSRF DNS pinning, KEK rotation, rate-limit tuning under real traffic, WAF/CSP/COOP/CORP headers at the edge, container hardening. These remain unverified and must not be claimed from this local evidence.

## Local-stack security defects outside manual UI scope (from the earlier architecture/security review)

Not re-tested here; recorded for completeness: `ENVIRONMENT=production` vs `prod*` semantic drift, internal caller identity asserted by header, forged XFF trust behind loopback proxy, SSRF DNS-rebind TOCTOU, broad `env_file` secret distribution, KEK rotation unwired. All require a production deployment decision.
