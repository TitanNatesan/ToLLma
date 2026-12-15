# Authentication and Authorization — Low-Level Design

## Components and entry points

| Concern | Modules / routes |
|---|---|
| Password hashing | `backend/src/tollms/core/passwords.py` (argon2), `api/auth/service.py` |
| JWT tokens/cookies | `core/passwords.py` (`ACCESS_COOKIE`, `REFRESH_COOKIE`, `decode_token`), `core/config.py` (`JWT_SECRET`, `JWT_ALGORITHM=HS256`, `ACCESS_TOKEN_MINUTES=15`, `REFRESH_TOKEN_DAYS=30`) |
| Sessions | `core/sessions.py` (Valkey store, absolute/idle bounds, per-user set, throttle last-seen, proxy-aware client IP), `services/auth/sessions.py` |
| Auth dependencies | `core/dependencies.py` (`get_current_user`, `require_verified_user`, `require_active_user`, `platform_admin_required`, `require_fresh_confirmation`), alias facade `core/security.py` |
| Auth endpoints | `api/auth/router.py`, `api/auth/schemas.py`, `api/auth/service.py` (`/auth/*`) |
| API keys | `api/keys/router.py`, `api/keys/service.py`, `api/keys/organization_service.py`, `api/keys/routing.py`, `services/api_keys/keys.py`, `services/gateway/key_policy.py` |
| Org/teams/permissions | `api/orgs/**` subrouters, `services/orgs/{guards,audit,lookup,membership,teams}.py` |
| Admin gate | `core/dependencies.py::platform_admin_required`, `api/admin/router.py` |

## User authentication flows

### Session + JWT model

1. `POST /auth/login` verifies email/password (argon2), active/not-deleted state, verification, age confirmation, and pending-deletion gates; increments login-failure counters keyed by `sha256(email|ip)` in Valkey (`tollma:login_attempts:*`) with lockout after `LOGIN_MAX_ATTEMPTS=5` for `LOGIN_LOCKOUT_SECONDS=900`; also fixed-window auth rate limit (`AUTH_RATE_LIMIT_ATTEMPTS=60`/60s). Both fail closed (503) when Valkey is unavailable because sessions require Valkey.
2. Creates a session record in Valkey `tollma:session:{sid}` with `user_id`, `created_at`, `last_seen`, `refresh_jti`, `login_method`; adds sid to `tollma:sessions:{user_id}`; enforces `SESSION_MAX_PER_USER=10` by evicting oldest sessions. Absolute lifetime `SESSION_ABSOLUTE_LIFETIME_DAYS=90` bounds TTL; idle timeout `SESSION_IDLE_TIMEOUT_HOURS=8` checked on access and refresh. Tokens: access JWT short-lived (`ACCESS_TOKEN_MINUTES=15`) with `type=access`, `sub`, `sid`; refresh token long-lived (`REFRESH_TOKEN_DAYS=30`) with `type=refresh`, `jti`; both delivered as HTTP-only cookies and/or response payload (UI uses cookies; clients may use Bearer access token).
3. `get_current_user` accepts `Authorization: Bearer <access>` or `access_token` cookie; validates JWT signature/expiry/type, checks session exists and bounds (`session_bounds_error` checks absolute + idle; violation destroys session and returns 401), loads user from DB (offloaded via `run_db_sync`), rejects deleted/inactive users; updates last-seen throttled (60s write-behind).
4. `require_verified_user` additionally enforces `email_verified` (`403 EMAIL_VERIFICATION_REQUIRED`). `require_active_user` additionally rejects `deletion_scheduled_for` (`403 ACCOUNT_PENDING_DELETION`) and missing `age_confirmed_at` (`AGE_CONFIRMATION_REQUIRED`). Most feature routers depend on `require_active_user`; auth/session/delete/restore endpoints use `get_current_user` so pending accounts can manage their account. `require_fresh_confirmation` requires current password (422 missing, 401 wrong) or a Google-method session created within 15 minutes for destructive account actions.
5. `POST /auth/refresh` rotates refresh token: presented `jti` must match stored session; stale/reused refresh revokes the whole session family; returns new access + refresh and updates session state. `POST /auth/logout` deletes session (invalidating both tokens). `POST /auth/restore` clears pending deletion (fresh confirmation).
6. Google OAuth: `/auth/google/login` builds PKCE/state and stores state in Valkey (`tollma:oauth_state:*`) with single-use consumption; callback validates state, exchanges code, links/creates user with `email_verified=True`, creates session with `login_method=google`; missing OAuth config returns config/503 error.

### Signup (DEF-QA-07)

`POST /auth/signup` validates input (email format/password policy/rate limit) **before** duplicate lookup. Duplicate email and all new signups when `environment` starts with `prod` return generic `200 SignupAccepted` (`accepted: true`, `verification_sent`, `message`) with **no cookies and no session**. Non-production new signups retain `AuthResponse` + debug verification token for local/e2e verification flows. Duplicate emails never mutate state or send mail; concurrent unique-index race rolls back and returns generic result. Frontend shows generic toast and routes to `/login` (no account enumeration). Email verification uses hashed single-use expiring tokens in `password_reset_tokens`-style tables/Valkey; resend cooldown `VERIFICATION_RESEND_COOLDOWN_SECONDS=60`.

### Password reset, sessions management, account deletion

- Forgot password always returns generic success; reset token single-use hashed, TTL `PASSWORD_RESET_TTL_MINUTES=60`; reset optionally invalidates all sessions (`PASSWORD_RESET_INVALIDATE_SESSIONS=true`).
- `/api/v1/settings/sessions` lists sessions from Valkey (UA/IP coarse metadata, never auth-trusted), supports revoke one / revoke others.
- Delete request requires fresh confirmation, is idempotent, schedules deletion 15 days ahead, sends reminder notices (7d/1d) via email router; blocks if user is sole root of an active org (must transfer root first). Scheduler purges due accounts unless any active legal hold exists (global fail-closed gate); purge deletes owned rows, Qdrant points, storage objects, revokes sessions, writes `PurgeAuditLog`.

### CSRF and cookies

- CSRF middleware (`api/middleware.py::add_csrf_protection`) applies to POST/PUT/PATCH/DELETE carrying session cookies; Bearer-only and cookie-less requests exempt; public auth signup/login/forgot/reset exempt; `Origin` or `Referer` origin must be in `effective_allowed_origins` else 403 canonical envelope. SameSite Lax alone is insufficient, hence origin check.
- Cookies are HTTP-only; `BACKEND_CORS_ORIGINS`/`effective_allowed_origins` includes localhost dev extras (`127.0.0.1:3000`, `172.17.0.1:3000`) only when `environment == "local"`, normalized trailing slash/whitespace deduped.

## API key authentication and policy

- Key generation `services/api_keys/keys.py::generate_key` returns `tma_sk_live_*` raw key + SHA-256 hash + prefix; raw key is returned only once at create/rotate (`POST /api/v1/keys`, `POST /api/v1/keys/{id}/rotate`); DB stores hash/mask/prefix only.
- `parse_bearer(authorization, x_api_key)` supports Bearer and `x-api-key` (x-api-key wins if non-blank). `authenticate(db, raw)` hashes raw key, checks `tollma:keytomb:{hash}` tombstone first (revocation survives cache race), then compiled context cache (`tollma:cache?` context keyed by hash; TTL 30s constant `CONTEXT_TTL_SECONDS`, tombstone TTL +60s), then loads key/policy/model permissions/owner/org membership to compile `KeyContext`. Org-key assignee must be ACTIVE member; expired keys/owners return 404-oracle (not 403) upstream meaning 401 to public client; inactive/deleted/pending owner denied.
- `KeyContext`: key_id, user_id, org_id (null personal), name/prefix, enabled, expires_at, policy (`max_budget_usd`, `budget_reset_days`, `rpm/rph/rpd/tpm/tpd`, `daily_spend_limit`, `monthly_spend_limit`), model_permissions (allow-list match provider+model; empty = unrestricted), allow_rules/deny_rules IP/CIDR (deny wins; missing/unparseable IP fails closed when rules exist), owner flags, credential ref info.
- Compile-time policy read paths and invalidation: key create/update/delete/rotate/policy/IP/model-permission writes invalidate context cache and write tombstones; provider/model visibility follows owner/org scope with 404 oracle; `key_policy.enforce_chat_policy` enforces order owner→enabled/expired→IP→allow-list→Postgres spend→pools→Valkey limits (`limits.check_request`), and `reconcile_chat_usage` settles counters.
- Org key issuance (`api/keys/organization_service.py`): requires active org membership + `Keys.Create` permission; assignee active member; budgets allocated within unallocated pool, model scopes pinned to key's org (`require_org_id`); revocation/suspension/removal revokes key (`DELETE /api/v1/keys/{id}` returns remainder to unallocated); org-key auth backstops assignee active membership.
- Key management routes for orgs mirror under `/api/v1/orgs/{org_id}/keys`; personal key routes pin `org_id IS NULL`.

## Organizations, teams, permission sets (implemented)

- Entities: `Organization` (`root_user_id`, name, slug unique, max_spend, visibility/enforcement/retention settings), `Membership` (org_id+user_id unique, state ACTIVE/INVITED/PENDING/SUSPENDED/REMOVED, last_active_context), `Team` (flat, org-scoped unique name, owns nothing), `PermissionSet` (org-scoped custom or system clone-only, name/description immutable-system), `PermissionSetPermission` allow-only codes, assignment tables `MembershipPermissionSet`/`TeamPermissionSet`, `Invitation` (7-day expiry, approval workflow), `AuditLog`, `Notification`.
- `services/orgs/guards.py` centralizes membership/permission checks (`_member_org`, `_require_perm`, effective permission unions, root implicit permissions, no cross-org, 404 on foreign resources, suspended/removed evaluate empty). `effective_permissions` unions direct + team sets for ACTIVE members. Grant ≤ granter's effective permissions; system sets cannot be modified/assigned directly as writable; no direct permission-to-user edges; users may join multiple teams/orgs (grants are org-scoped).
- Subrouters: `api/orgs/{overview,members,teams,permissions,providers,keys,budgets,requests,invitations,analytics,audit}/router.py` each with feature service and schemas; common guards/audit/audit_registry in `api/orgs/common/`.
- Root transfer/ownership protections: exactly one root per active org; root cannot delete account while sole root of active org (scheduler `_ensure_org_transfer` transfers root to another live member or blocks with failed audit); org delete/disable requires zero members; suspended members' sessions/keys revoked immediately; removed members lose access but historical org usage/audit rows retain attribution (badged).
- Conversation visibility/resources: conversations/messages/attachments always user-owned; org-key usage/analytics/request logs visible to org per permissions; personal provider credentials never visible to orgs even with membership; platform admins never see conversation content.

## Admin and internal gates

- `platform_admin_required`: `user.platform_role == PlatformRole.PLATFORM_ADMIN`; wraps `require_verified_user`; org roles never widen. Admin endpoints (`/api/admin/*`, `/api/admin/compliance/*` in incidents router) enforce this; front end `/admin` additionally hides/denies UI based on `/auth/me` but server is authoritative.
- Internal service auth: `api/internal_auth.py` require-internal dependency compares `INTERNAL_SERVICE_TOKEN` constant-time, requires `X-Request-ID`, validates caller identity via `X-Service-Name`/`X-Service-Version` (allow-list canonical callers; s1-* compat on some callees) and rejects missing/unknown; runtime `apps/runtime_app/auth.py` mirrors. Fail-closed 503 on unconfigured token; 401/403 for bad/missing.
- `core/security.py` and `core/deps.py` are thin compatibility facades re-exporting moved names; new code imports owning modules directly.

## Security controls around auth (summary)

- Secrets: `SECRET_KEY` and `JWT_SECRET` are independent required settings; prod boot gates reject blanks/placeholders; the append-only `security_audit` writer scrubs secrets and hashes IPs; login failures counted in Valkey with hashed key (no raw email); `X-Forwarded-For` trusted only behind loopback/private or `TRUSTED_PROXIES`.
- Email verification gate, login lockout, session rotation/reuse detection, OAuth PKCE/state, password reset single-use/invalidate, fresh confirmation for destructive ops; audit events dual-emitted for security-relevant actions.

## Tests

Backend suites: `test_auth.py`, `test_signup_enumeration_fix.py`, `test_sessions*`, `test_session_hardening*`, `test_oauth*`, `test_keys*`, `test_key_policy*`, `test_org*`, `test_teams*`, `test_permissions*`, `test_audit_isolation.py`, `test_audit_trustabuse.py`, boundary/internal auth tests, `test_security_audit.py`. Frontend tests: auth form, signup accepted, sidebar org scope; Playwright auth/org/team/permission specs.

## Known limitations / design notes

- No MFA/TOTP; Google OAuth + email/password only.
- Organization requirements spec (archived) described root transfer/break-glass flows; implemented code covers core org/membership/teams/permissions/keys/budgets, while some governance flows (root transfer UI/approval queue nuances) should be verified against `api/orgs/` before claiming parity with the full spec. Do not assume unimplemented flags exist.
- `X-Forwarded-For` legal-acceptance IP capture and some intake paths historically differed in proxy trust; policy-grade helper exists in sessions; verify per route if hardening.
- Role/permission changes apply to future actions; existing keys/session drains follow documented revocation rules (suspension revokes immediately).
