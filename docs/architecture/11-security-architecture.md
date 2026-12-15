# 11 — Security Architecture

## Trust boundaries and access matrix

- External clients reach edge services (`gateway`, `gateway-python-legacy`) or platform-workspace endpoints (`:8000`). Internal seams `/internal/v1/*` require `INTERNAL_SERVICE_TOKEN` and service identity headers (`X-Request-ID`, `X-Service-Name`/`X-Service-Version`); the Rust edge may send a short-lived HS256 service JWT (`SERVICE_JWT_SECRET`, 60s TTL) instead of the shared token, and all internal calls carry both.
- `platform-workspace` is the trusted core and sole Postgres writer; `provider-runtime` is semi-trusted (executes provider calls, redeems single-use credential refs, owns no tables); ML sidecars are internal-network only (`embd`/`ocr` Bearer-gated, `tei` reachable only from `embd`, `laya` loopback debug port); data stores have no host exposure except loopback Postgres/Valkey.
- All published compose ports bind to `127.0.0.1`; production TLS/reverse proxy does not exist in-repo (deployment readiness gap).

## Authentication

- **User sessions**: email/password (argon2), Google OAuth (PKCE + state, verified-email link), mandatory email verification gate (`403 EMAIL_VERIFICATION_REQUIRED`), age confirmation, account deletion gates, access JWT (HS256, 15m default) + rotating refresh tokens (reuse detection revokes family), HTTP-only cookies or Bearer access tokens. Sessions live in Valkey (`tollma:session:{sid}` + per-user set) with absolute lifetime (90d), idle timeout (8h), per-user cap (10); logout deletes session; restart/logout invalidates both cookies/tokens. `JWT_SECRET` and `SECRET_KEY` are independent required settings; prod boot gates reject blank/placeholder secrets and require `DEBUG=false`; Rust gateway refuses boot without `SERVICE_JWT_SECRET` and prod placeholders.
- **API keys**: `tma_sk_live_*`, shown once, stored as SHA-256 hash; auth accepts `Authorization: Bearer` or `x-api-key` (non-blank `x-api-key` wins in both Python and Rust), raw keys never logged/cached. Authentication compiles `KeyContext` with owner status (active/deleted/pending deletion), org membership (active assignee for org keys), enabled/expiry, model permissions, IP rules, limits; revocation writes a tombstone (`tollma:keytomb:*`) checked before cached context so revoked hashes stay dead across cache races. Cross-owner/org reads return 404 (no existence oracle); invalid credentials return 401 on fresh miss and cached hit alike (no 502 masking).
- **Internal service auth**: shared token format 32-byte hex (`INTERNAL_SERVICE_TOKEN`) validated at boot when configured; empty is local-dev only with no split base URLs set, and internal routes return 503 per-request when unconfigured. Rust gateway services: HS256 JWT mint/verify via `SERVICE_JWT_SECRET`. Every internal handler verifies token + service identity + `X-Request-ID`.

## Authorization and tenancy

- **Platform roles**: `platform_role = PLATFORM_ADMIN` gates `/api/admin/*` and some compliance/admin routes (`platform_admin_required` wraps verified-user dependency); org/team roles never widen it. Admin sees aggregate metadata only — never message/prompt/conversation content, attachment bytes, provider credentials, or API keys (static scans + runtime marker tests in `backend/tests/admin/`).
- **Organizations/teams/permissions**: allow-only permission codes bundled in permission sets; effective = union of direct + team sets for ACTIVE memberships; users/teams hold sets only; system sets immutable/clone-only; grant ≤ granter's effective set; no cross-org evaluation; suspended/removed members evaluate empty and their org keys are revoked; org keys bound to one org and active assignee; usage org attribution server-derived from the key. Conversation ownership is always the user; org visibility policies (`metadata_only` / `full_conversation_access`) are audited on content views; personal provider credentials never visible to orgs.
- **Tenant isolation**: every owned-query filters by `user_id` and/or `org_id`; cross-workspace misses return 404; cache keys include scope/owner; Qdrant search uses server-built tenant + PG-authorized chunk allow-list with post-result validation; workspace-independent services resolve personal vs org settings from the key row, never caller hints.
- **Destructive actions**: `require_fresh_confirmation` (password or recent ≤15m Google session) for delete-request/restore; org holder/legal-hold safeguards; last-root and root-transfer invariants.

## Secrets and credential protection

- Provider credentials and prompt-log bodies encrypted at rest using Fernet with versioned KEK envelope `{"kid": "...", "ct": "..."}` (`core/crypto.py`). Default KEK `v1` is SHA-256(`SECRET_KEY`); additional KEKs from `CREDENTIAL_KEKS` JSON, current/previous selection via `CREDENTIAL_KEK_CURRENT`/`CREDENTIAL_KEK_PREVIOUS`, legacy unprefixed blobs decrypted as `v1`. Rotation runbook (`docs/development/CREDENTIAL_ROTATION.md`) remains frozen/no production rotation performed; approval gates unsigned.
- Credentials masked in every API response (`mask()` shows last 4 chars; provider listing masks values); decryption cache invalidated after commit; probe errors sanitized; secrets never logged or placed in events/spans/traces/outbox payloads. Context/request headers/key material scrubbed by observability `_SECRET_MARKERS`.
- Credential broker flow: Rust edge mints single-use 60s `vault:s3-cred:*` refs (`POST /internal/v1/credential-mint`); provider-runtime redeems them via `CredentialProviderRouter` (`vault:s3-cred:` → redeem, else local `provider:<uuid>` resolve). Raw material travels only platform→runtime over the internal network; accepted risk: any holder of `INTERNAL_SERVICE_TOKEN` can call redeem (requires mTLS/caller checks before external exposure).
- `SERVICE_JWT_SECRET` is separate from `JWT_SECRET`; `INTERNAL_EMBED_TOKEN`/`INTERNAL_OCR_TOKEN` shared secrets for sidecars; missing sidecar token → data routes 401.

## Egress, SSRF, and tool security

- Provider `base_url` create/update/draft-validate paths call `core/egress.assert_safe_url`: http(s) only, max URL length 2048, no embedded userinfo, reject localhost/`.local`/`.internal`/`.lan`/etc., resolve DNS and reject any private/loopback/link-local/multicast/reserved/unspecified A/AAAA record (DNS rebinding guard), re-validate redirect hops via `safe_join`; non-prod exact `host.docker.internal` exception for local mock LLM only (never prod).
- Agent/tool/MCP endpoints: `services/tools/security.py` validates public http(s) destinations, pins validated DNS answers per request under a process lock (rejecting rebinding), manually validates up to 3 redirects, rejects metadata IPs, supports optional host allowlist; tool outputs truncated/redacted (`sanitize_output` 4000 chars, secret shapes scrubbed).
- Guardrails on tool actions: pre/post guardrail hooks around tool invocations, action-corpus scanning (`tool_action` category), no self-approve on approval workflows.

## Browser and HTTP hardening

- Middleware (`api/middleware.py`): `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, CSP `default-src 'none'; frame-ancestors 'none'` on `/api/` and `/v1/`, HSTS in `prod` (`environment == "prod"`); Rust edge carries equivalent headers with slightly different Permissions-Policy/HSTS spelling.
- CSRF: state-changing cookie-authenticated requests require allowed Origin (or Referer origin) matching `effective_allowed_origins`; pure Bearer requests exempt; public auth signup/login/forgot/reset exempt; no-Origin non-browser clients allowed (browser CSRF always sends Origin). `BACKEND_CORS_ORIGINS` normalized, localhost dev extras only when `environment == "local"`.
- Rate limits: auth fixed-window + login lockout fail-closed when Valkey down; public gateway per-key rate windows fail-open on Valkey outage by design, budgets hard while readable, ledger fail-closed. A pre-auth `/v1/*` IP limiter remains a proposal (not implemented).
- Proxy trust: `X-Forwarded-For` honored only from loopback/private peers or `TRUSTED_PROXIES`; policy-grade client IP via `gateway_client_ip`; Rust mirror `client_ip`/`peer_trusted`.

## Audit and observability privacy

- `security_audit` append-only table (F6 field contract: actor types, event types, severity, outcome, hashed IP/UA, metadata scrubbed/truncated, 400d hot retention), written fail-open via `api/security/service.py::record_event`, readable only by platform admins (`GET /api/v1/security/audit`). Org governance actions write `audit_logs` (`api/orgs/audit`); content views write `prompt_logs.content_viewed` org audit rows (no bodies).
- Structured events (`services/observability/events.py::emit`) write JSON lines on `tollms.events` with secret-field blocklist (never passwords/tokens/credentials/content/PII) and fail-open counters. Spans (`services/tracing/recorder.py`) store refs only; forbidden content keys are rejected fail-closed. Prompt logs default off; content encrypted; exports metadata-only; purge/erasure honors zero-retention/legal hold.

## Fail polarity summary

| Control | Valkey/DB/seam outage behavior |
|---|---|
| Auth sessions, auth abuse limits | Fail closed (503) |
| Public gateway rate windows / unreadable spend counters | Fail open (documented availability trade-off; Postgres cap backstop for capped keys; Rust spend snapshot/fallback outage = 503 fail-closed) |
| Budget hard caps while readable | Deny 403 on estimate over cap; rollback reservation; overbudget flag post-call |
| Ledger append / spend snapshot broker failure | Fail closed (503, refund reservation) |
| Idempotency claim store | Fail open on Valkey outage (accepted risk; duplicates can re-execute/re-bill; clients should retry only after 409/422 semantics) |
| Guardrail evaluator outage | Per-policy `failure_action` (`allow` default or `block`); bridge death fail-closed only when blocking pre policy demands block; streaming post can't withhold output |
| Prompt capture zero-retention check | Fail closed suppress capture (counter `promptlog.zero_check_failed`) |
| Tool/provider egress validation | Fail closed (422/403) |
| Admin/security audit write | Fail open (log + rollback, never breaks request) |

See [`../security/threat-model.md`](../security/threat-model.md), [`../security/security-controls.md`](../security/security-controls.md), [`../security/security-limitations.md`](../security/security-limitations.md), and [`../design/authentication-and-authorization/README.md`](../design/authentication-and-authorization/README.md).
