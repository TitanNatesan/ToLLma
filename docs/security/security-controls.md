# Security Controls

Implemented controls with owning code locations. For residual risks see [`security-limitations.md`](security-limitations.md).

## Authentication and session controls

- **Passwords**: argon2 hashing (`core/passwords.py`); strength validation at signup/change; hashed single-use expiring reset/verification tokens.
- **Sessions**: Valkey-backed (`tollma:session:{sid}`, per-user set `tollma:sessions:{user_id}`), absolute lifetime (90d default), idle timeout (8h), max sessions per user (10, oldest evicted), last-seen write-behind; logout deletes session (invalidates both tokens); server checks session existence/bounds on every authenticated request; restart/loss forces re-login.
- **Tokens**: independent `JWT_SECRET` required (`JWT_ALGORITHM=HS256`), short-lived access token + rotating refresh token with `jti` reuse detection revoking session family; HTTP-only cookies or Bearer accepted by `get_current_user`; cookie writes protected by CSRF middleware.
- **Signup enumeration defense (DEF-QA-07)**: validation before duplicate check; generic `200 SignupAccepted` without cookies for duplicate emails and all production signups; non-prod new signups keep `AuthResponse` + debug token; concurrent unique race handled; duplicates no state change/no mail. Frontend displays generic message and routes to `/login`.
- **Verification/account gates**: `require_verified_user` (`403 EMAIL_VERIFICATION_REQUIRED`), `require_active_user` (`403 ACCOUNT_PENDING_DELETION`, age confirmation gate), fresh confirmation for delete/restore (`require_fresh_confirmation`: password or ≤15m Google session).
- **OAuth**: Google PKCE + single-use state in Valkey; missing credentials fail closed/config error; OAuth callback links verified email.
- **Abuse limits**: fixed-window auth rate limits + login lockout keyed by hashed email/IP digest (fail-closed on Valkey outage); resend-verification cooldown; rate-limit guards on public intake routes; shared per-account/per-IP throttles for churn/heavy auth paths.
- **Proxy/IP trust**: `X-Forwarded-For` only honored from loopback/private direct peers or `TRUSTED_PROXIES`; missing peer never elects XFF; policy-grade client IP used for key IP rules and login/rate limiting where wired (`gateway_client_ip`).

## Authorization and tenant isolation

- **Auth ladder**: `get_current_user` (session/auth paths only: auth, settings, catalog, repository, legal, privacy, analytics_api), `require_verified_user`, `require_active_user` (default feature gate), `platform_admin_required`, `require_fresh_confirmation`; every router except health/auth requires authentication.
- **API keys**: SHA-256 hash stored only, raw shown once, prefix/mask UI; `Authorization: Bearer`/`x-api-key`; compiled `KeyContext` includes owner/org state, limits, IP rules, model permissions; revocation tombstones verified before cached contexts (tombstone TTL outlives context TTL); org-key assignee active membership backstop; expiration/owner-inactive 404-oracle; key management scoped owner/org + permissions; invalid creds 401 on fresh/cached alike.
- **Organizations/teams/RBAC**: allow-only permission sets, union of direct+team sets for ACTIVE memberships, grant≤granter, system sets immutable/clone-only, no direct permission assignments, no cross-org evaluation, active membership required, suspended/removed members empty permissions and org keys revoked, single root invariant/root transfer/account deletion protection; 404 oracle for cross-owner/org reads.
- **Admin boundary**: `platform_admin_required` for `/api/admin/*` and compliance admin endpoints; org roles never widen; admin services select aggregate expressions only and static/runtime privacy tests ban content/credentials/attachment fields; no admin route exposes conversation content.
- **Conversation/content ownership**: conversations/messages/attachments always user-owned; org-key usage logs/analytics attributed server-side by key (`org_id` derived, not client-supplied); personal provider credentials never visible to orgs; org content visibility policies audited on content views.
- **Resource scoping**: 404-not-403 across owners; owner-scoped caches/keys; Qdrant tenant filter + PG allow-list; KB prompt-log/score/export/retention workspace pinning; internal scoped model-entry enforces `org_ids == [key.org_id]` for org keys.

## Secrets and credentials

- **Encryption at rest**: Fernet with versioned KEK envelopes (`core/crypto.py`): `encrypt` seals `{"kid","ct"}`, `decrypt` selects KEK by `kid`, legacy unprefixed treated as `v1`, `CREDENTIAL_KEKS` JSON registry, `CREDENTIAL_KEK_CURRENT`/`PREVIOUS`; errors carry kid only; `mask()` shows last 4; `needs_reencrypt`/`kid_of` support rotation; SEC-04 migration added KEK status indexing.
- **Provider credentials**: encrypted at create/update; masked in list/detail; `GET /providers/{id}/security` reports encryption/KEK posture; decryption cache invalidated after commit; credentials never cached/logged/sent to edge — exchanged as single-use 60s `vault:s3-cred:*` refs minted by platform, redeemed by provider-runtime via `CredentialProviderRouter` (broker refs route to redeem, `provider:<uuid>` to resolve); **DEF-QA-01** fixed router defaults and wired compose `SPEND_SNAPSHOT_URL`.
- **Tool/agent secrets**: write-only vault tables with version rows, encrypted values, masked reads, purpose-only access events; resolution limited to executor/tool invocation.
- **Config/boot gates**: Python (`ensure_prod_secrets`, `ensure_internal_service_token`, `ensure_prod_debug_off`) reject blank/placeholder `SECRET_KEY`/`JWT_SECRET` in prod, require 32-byte hex internal token when split URLs set or prod, reject DEBUG in prod; Rust gateway requires `SERVICE_JWT_SECRET` always, rejects unknown environment and prod placeholder secrets, validates internal token format. Missing/unconfigured token returns per-request 503; never unauthenticated internal call.
- **Secret hygiene in logs/events**: `emit` secret-field blocklist; spans reject content keys fail-closed; emails masked; API responses never include stack traces; configuration errors never echo secret values; `.env` ignored by git and workflows assert not tracked.

## Network and egress controls

- **SSRF/egress** (`core/egress.py` provider path; `services/tools/security.py` tools/MCP): http(s) only, no userinfo, host/IP deny for private/loopback/link-local/metadata/multicast/reserved/unspecified, DNS resolution validation (provider), per-request DNS pinning + manual redirect validation (tools), optional host allowlist, output sanitization/truncation; non-prod exact `host.docker.internal` exception only.
- **Compose network isolation**: `edge`/`app-data`/`ml` networks; data stores only on app-data, ML sidecars only on `ml`, all host ports loopback-bound; embd/ocr Bearer-gated; Qdrant/embd/tei/ocr no host ports; Laya loopback debug only.
- **HTTP hardening**: nosniff, X-Frame-Options DENY, Referrer-Policy no-referrer, Permissions-Policy, CSP on API responses, HSTS in production; CORS allowlist normalized, localhost extras local-only; CSRF Origin/Referer validation for cookie-authenticated state-changing requests (public login/signup/forgot/reset exempt; Bearer exempt); request deadline/request-id propagation.
- **Internal plane**: all internal routes require shared bearer/service identity/`X-Request-ID`; Rust service JWT HS256 60s with separate secret; no headerless internal calls.

## Money, rate, and guardrail enforcement

- **Budgets**: hard caps while readable; atomic reserve-and-verify in Valkey micro-USD; rollback own reservation on deny; post-call reconciliation only moves counters and trips overbudget flag (TTL to UTC day end) for subsequent denies; durable holds mirror with idempotent request_id; pools spend = ledger actuals + open holds only; fail-closed `check_pools_closed` for new session-billed paths; ledger append failure fails request closed and refunds.
- **Spend source polarity**: Rust edge uses platform spend-snapshot when `SPEND_SNAPSHOT_URL` configured (200 zero valid; errors 503) or Valkey fallback (missing counter = zero; corrupt/outage = 503, single raw read); misconfigured URL warns and fails closed 503.
- **Rate limits**: public per-key fixed windows fail open on Valkey outage (availability trade-off); auth rate limits/login lockout fail closed; pre-auth `/v1` limiter not implemented.
- **Idempotency**: fingerprint-bound claims; mismatch 422, in-flight 409, completed replay zero provider I/O/billing; media >256 KiB not replayable (logged); fail-open on Valkey outage accepted.
- **Guardrails**: deterministic scans + remote evaluators + policy resolution; blocking pre verdict 403 category-only message; excerpts redacted; org mandatory-wins; streaming post cannot withhold but records blocked audit; evaluator failures follow per-policy failure_action; bridge timeout fail-closed only for blocking pre policy with failure_action=block; zero-retention capture fail-closed.
- **Deleted-code protections**: context guardrails / anti-recursion; self-approval blocked for agent/tool approvals; platform admin cannot self-approve tool actions.

## Audit and privacy controls

- `security_audit` append-only with enums/checks, hashed IP/UA, scrubbed metadata, retained 400d hot (purge-only deletion), fail-open writer, admin-only read API with filters/cursor; org `audit_logs` for governance; content-view audit rows for prompt logs (no bodies); `export_events` for exports; `purge_audit_log` for purge outcomes.
- Prompt logging default off; workspace/key precedence enforced server-side (key row authoritative), zero-retention veto fail-closed, bodies encrypted pre-enqueue, metadata-only exports (formula-guarded CSV), retention body expiry, delete/purge permission gates; no team layer.
- Privacy/legal: consent records with functional-consent withdrawal guard, DSR request/event workflow, retention policies, immutable legal documents/acceptance hashing, public trust/subprocessor pages; account deletion grace + legal-hold global gate.
- Partitioning of admin aggregates vs content domains verified by tests (`backend/tests/admin/test_admin_privacy.py` static + runtime marker seeding).

## Verification assets

- Backend security/authz/tenancy tests: `test_auth.py`, `test_signup_enumeration_fix.py`, `test_sessions*`, `test_security_audit.py`, `test_audit_isolation.py`, `test_audit_trustabuse.py`, `test_ssrf_*`, internal auth gate tests, key policy/org/permission tests, guardrail/tools security tests, admin privacy tests.
- Rust: `api.rs` auth/policy/idempotency/SSE tests, `valkey_faults.rs` spend fallback polarity tests, `tests/runtime_contract/test_credential_dispatch.py`.
- CI: `.github/workflows/trust-security.yml` per policy in `docs/security/devsecops/PIPELINE.md`; release checklist in `docs/security/devsecops/RELEASE_CHECKLIST.md`.
- Manual QA remediation evidence: `docs/archive/quality/manual-qa/` (`DEF-QA-01`…`DEF-QA-11` resolved).
