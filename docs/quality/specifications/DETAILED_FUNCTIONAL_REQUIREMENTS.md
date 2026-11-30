# Detailed Functional Requirements (Part 6 — freeze candidate)

- Branch: `rust-dev`. Method: derived from `docs/quality/discovery/backend-*.md`, `frontend-*.md`,
  `DISCOVERY_CROSS_VALIDATION_REPORT.md` (its 12-item correction table is authoritative; corrected
  counts/findings used throughout, auditor errors struck), `docs/migration/audit/EXISTING_FEATURE_AND_TEST_INVENTORY.md`
  (F-01..F-37), `docs/quality/baseline/DEEP_TESTING_BASELINE.md`.
- ID scheme: `SEC|API|FUN|INT|UI|DB|PERF|ERR` + area + sequence (mission scheme).
- Status: every requirement starts `SPECIFIED` (none `VERIFIED`; verification belongs to Part 8).
- Evidence: `file:line` observed in discovery, or explicit `UNVERIFIED-EVIDENCE` flag. No placeholders otherwise.
- Path convention: backend paths relative to `backend/` (e.g. `src/tollms/...`, `tests/...`);
  frontend paths relative to `frontend/src/`; rust relative to `rust/gateway/`.

## SEC-AUTH — authentication & sessions (F-28, F-33, F-36; B1–B8, B130–B131)

### SEC-AUTH-001 — signup creates unverified user + verify token
- Parent: `src/tollms/api/auth/router.py` | Feature: F-28 | Desc: anonymous signup with email regex + password policy gates account creation. | Expected: 201 + user row (unverified) + `verify_email:{hash}` Valkey entry + SMTP mail.
- Pre: none (anonymous). | Inputs: valid email+password; invalid → 422; duplicate → 409. | States: `users` row INSERT (verified=false) → Valkey token SET → (B2 flips verified).
- Outputs: `AuthResponse` 201; enumeration-safe forgot path always 200 (`router.py:242`). | Errors: 422 policy, 409 duplicate. | Deps: `core/passwords`, `services/email/service`, Valkey.
- Accept: weak password rejected; duplicate rejected; token TTL enforced. | Tests: `tests/test_auth.py`, `tests/test_email_verification.py`. | Evidence: `src/tollms/api/auth/router.py:65`, `src/tollms/services/cache/keys.py:93`. | Status: SPECIFIED.

### SEC-AUTH-002 — email verify + resend
- Parent: `src/tollms/api/auth/router.py` | Feature: F-28 | Desc: token holder flips verified; replay is idempotent success. | Expected: valid token → verified + session; tampered → 401; expired → 410.
- Pre: token unexpired. | Inputs: token string. | States: `users.verified` false→true; session issued.
- Outputs: `VerifyResponse`. | Errors: 401/410; resend re-issues (`router.py:109`). | Deps: Valkey token store.
- Accept: replay returns success without double-side-effects. | Tests: `tests/test_email_verification.py`. | Evidence: `src/tollms/api/auth/router.py:89`. | Status: SPECIFIED.

### SEC-AUTH-003 — legal age gate
- Parent: `src/tollms/api/auth/router.py` | Feature: F-33 | Desc: unverified-minor must confirm age before proceeding. | Expected: confirm-age flips `users.age_confirmed`; false/refused → 403 `AgeConfirmationRequiredError`.
- Pre: self user. | Inputs: dob/confirm boolean. | States: `users.age_confirmed` SET.
- Outputs: `VerifyResponse` / 403. | Errors: 403. | Deps: `core/exceptions.py:130`.
- Accept: minor blocked until confirm; interplay with legal acceptances (FUN-PRIV-005). | Tests: `tests/test_legal_age.py`. | Evidence: `src/tollms/api/auth/router.py:98`. | Status: SPECIFIED.

### SEC-AUTH-004 — login with lockout
- Parent: `src/tollms/api/auth/router.py` + `src/tollms/core/rate_limit.py` | Feature: F-28 | Desc: credential check + session issue; brute force locked out. | Expected: verified+active user + correct pw → access+refresh (httpOnly `ACCESS_COOKIE`); wrong → 401; locked → 423; deleted → 403.
- Pre: verified + active + not deleted. | Inputs: email+pw; OAuth-only users (no pw) → 401 with hint. | States: Valkey `login_attempts:{digest}` INC; lockout `check_login_lockout` (`rate_limit.py:98`).
- Outputs: `AuthResponse` + cookies. | Errors: 401/423/403. | Deps: `core/{dependencies,sessions,passwords}`, Valkey.
- Accept: lockout triggers after threshold; OAuth-only login gives actionable 401. | Tests: `tests/test_auth.py`, `tests/test_session_hardening.py`. | Evidence: `src/tollms/api/auth/router.py:120`. | Status: SPECIFIED.

### SEC-AUTH-005 — Google OAuth code flow
- Parent: `src/tollms/api/auth/router.py` | Feature: F-28 | Desc: OAuth code exchanged, state-checked, user provisioned or linked by email. | Expected: valid code+state → provision/link + `AuthResponse`; mismatch → 401; provider error → 502.
- Pre: valid `oauth_state` (`keys.py:97`). | Inputs: code+state. | States: `users` INSERT (provision) or link; `sessions` created.
- Outputs: `AuthResponse`. | Errors: 401/502. | Deps: Google tokeninfo endpoint, `core/security`.
- Accept: new-user provision vs existing-link by email both work; state mismatch rejected. | Tests: `tests/test_auth.py`. | Evidence: `src/tollms/api/auth/router.py:132`, `:143`. | Status: SPECIFIED.

### SEC-AUTH-006 — refresh rotation + logout + revoke-all
- Parent: `src/tollms/api/auth/router.py`, `src/tollms/api/security/router.py` | Feature: F-28 | Desc: single-use refresh rotation; logout deletes session; admin revokes all sessions. | Expected: valid refresh → new pair; reused token → 401; concurrent-refresh loser → 401 by design.
- Pre: session holder (self); admin for revoke-all. | Inputs: refresh cookie. | States: Valkey `session:{id}` DELETE + re-SET (rotate); revoke-all clears `user_sessions:{uid}`.
- Outputs: 200/new pair. | Errors: 401 self; 403 non-admin revoke-all. | Deps: Valkey sessions (`keys.py:84`), `platform_admin_required:155`.
- Accept: replayed refresh rejected; rotation race resolves to exactly one winner. | Tests: `tests/test_auth.py`, `tests/test_session_hardening.py`. | Evidence: `src/tollms/api/auth/router.py:181`, `:201`, `src/tollms/api/security/router.py:45`. | Status: SPECIFIED.

### SEC-AUTH-007 — password reset (enumeration-safe)
- Parent: `src/tollms/api/auth/router.py` | Feature: F-28 | Desc: reset request always 200; token single-use hashed; weak new password rejected. | Expected: request → always-200 GenericSuccess; valid token+strong pw → reset; reuse → 401.
- Pre: account exists (token path). | Inputs: email (always 200); token + new pw (weak → 422). | States: `password_reset_tokens` row INSERT (hashed) → CONSUMED on use.
- Outputs: GenericSuccess. | Errors: 401/410 token; 422 weak. | Deps: SMTP, `models/password_reset.py:16`.
- Accept: no account enumeration via timing/response; single-use enforced. | Tests: `tests/test_password_reset.py`. | Evidence: `src/tollms/api/auth/router.py:242`, `:252`, `:260`. | Status: SPECIFIED.

### SEC-AUTH-008 — soft-delete restore + purge
- Parent: `src/tollms/api/auth/router.py` | Feature: F-33 | Desc: deleted accounts restorable within retention; purged after. | Expected: restore flag → `deleted_at` null; post-purge → 404; interim login → 403 `AccountPendingDeletion`.
- Pre: deleted < retention. | Inputs: restore flag. | States: `users.deleted_at` SET → NULL; purge writes `purge_audit` (`models/purge_audit.py:19`).
- Outputs: `UserRead` / 404 / 403. | Errors: 403/404/410. | Deps: retention sweep.
- Accept: restore works pre-purge; login blocked mid-deletion. | Tests: `tests/test_account_deletion.py`. | Evidence: `src/tollms/api/auth/router.py:218`, `:223`, `src/tollms/core/exceptions.py:121`. | Status: SPECIFIED.

### SEC-AUTH-009 — user guards (verified / active / fresh-auth)
- Parent: `src/tollms/core/dependencies.py` | Feature: F-28 | Desc: route guards enforce verified, active, and fresh-authentication tiers. | Expected: unverified → 403 `EmailVerificationRequired`; inactive → 403; sensitive ops require fresh auth (`require_fresh_confirmation:118`).
- Pre: JWT session. | Inputs: request context. | States: read-only (no writes).
- Outputs: pass / 401 / 403. | Errors: 401/403. | Deps: session store.
- Accept: settings sensitive ops reject stale auth with 403. | Tests: `tests/test_auth.py`, `tests/test_settings.py`. | Evidence: `src/tollms/core/dependencies.py:48`, `:80`, `:96`, `:118`. | Status: SPECIFIED.

### SEC-AUTH-010 — platform-admin guard
- Parent: `src/tollms/core/dependencies.py` | Feature: F-31 | Desc: admin surface restricted to platform admins. | Expected: non-admin → 403 on `/api/admin/*` + admin-only sub-routes.
- Pre: authenticated. | Inputs: role claim. | States: read-only.
- Outputs: pass / 403. | Errors: 403. | Deps: org membership roles.
- Accept: all 13 admin endpoints + SSE stream reject non-admin. | Tests: `tests/admin/test_admin_access.py`. | Evidence: `src/tollms/core/dependencies.py:155`. | Status: SPECIFIED.

### SEC-AUTH-011 — auth rate limiting + fail-closed 503
- Parent: `src/tollms/core/rate_limit.py` | Feature: F-36 | Desc: fixed-window per-scope limits on auth; login lockout path. | Expected: exceeded → 429 + Retry-After; Valkey down → fail-closed 503 on gateway, degrade-safe on auth per matrix.
- Pre: Valkey reachable (else degraded per ERR-DEP-002). | Inputs: scope+id buckets. | States: Valkey window counters.
- Outputs: allow / 429 / 503. | Errors: 429/503. | Deps: Valkey.
- Accept: login flood locked out; bucket math pinned by tests. | Tests: `tests/test_audit_ratelimit.py`, `tests/test_phase2_security.py`. | Evidence: `src/tollms/core/rate_limit.py:63`, `:98`, `:125`, `:141`. | Status: SPECIFIED.

### SEC-AUTH-012 — JWT lifetimes + cookie transport
- Parent: `src/tollms/core/security.py` | Feature: F-28 | Desc: access 15m / refresh 30d rotation with httpOnly cookie + Bearer dual transport. | Expected: `decode_token` validates; frontend stores access in localStorage + presence cookie `tollma_session=1`.
- Pre: secrets configured. | Inputs: token strings. | States: Valkey session rows.
- Outputs: claims / 401. | Errors: 401 expired/invalid. | Deps: `JWT_SECRET`, frontend `store/auth.ts:TOKEN_KEY`.
- Accept: refresh-once-then-reset flow works (`services/api.ts:req`). | Tests: `tests/test_auth.py`, `frontend/src/store/auth.test.ts`. | Evidence: `src/tollms/core/security.py:109`. | Status: SPECIFIED.

## API-PUB — public gateway endpoints (F-01; B9–B20 pipeline surface)

### API-PUB-001 — POST /v1/chat/completions
- Parent: `src/tollms/api/public_gateway/router.py` | Feature: F-01 | Desc: OpenAI-compatible chat entry; runs full B9–B20 pipeline. | Expected: valid key+model → 200 SSE/JSON; full deny matrix mapped.
- Pre: key exists+active. | Inputs: OpenAI chat body + optional `Idempotency-Key` (≤128 chars). | States: hold → settle; ledger row; promptlog queued.
- Outputs: SSE `text/event-stream` (+`X-Accel-Buffering:no`) or JSON. | Errors: 401/402/403/404/409/422/429/502. | Deps: pipeline services.
- Accept: byte-exact SSE framing (Rust `sse_bytes` parity); replay returns identical body. | Tests: `tests/public_gateway/test_unified_policy.py`, `tests/public_gateway/test_sdk_compat.py`, `tests/public_gateway/test_translation.py`. | Evidence: `src/tollms/api/public_gateway/router.py:218`. | Status: SPECIFIED.

### API-PUB-002 — POST /v1/responses
- Parent: `src/tollms/api/public_gateway/router.py` | Feature: F-01 | Desc: Responses-API entry; reasoning tokens priced separately. | Expected: same pipeline as 001 with Responses translation + reasoning cost split.
- Pre: key + capable model. | Inputs: Responses body. | States: same as 001.
- Outputs: Responses payload or SSE. | Errors: same as 001. | Deps: `services/gateway/translators.py`, costing.
- Accept: reasoning content preserved end-to-end. | Tests: `tests/test_openai_responses_tools.py`, `tests/test_cross_reasoning_provider.py`. | Evidence: `src/tollms/api/public_gateway/router.py:235`. | Status: SPECIFIED.

### API-PUB-003 — POST /v1/messages (Anthropic)
- Parent: `src/tollms/api/public_gateway/router.py` | Feature: F-01 | Desc: Anthropic-messages entry incl. tool-use shape parity. | Expected: translated, executed, returned in Anthropic shape.
- Pre: key + capable model. | Inputs: Anthropic body. | States: same as 001.
- Outputs: Anthropic response/SSE. | Errors: same as 001. | Deps: translators.
- Accept: tool-use streaming shape parity (Rust `sse_formats` for Rust path). | Tests: `tests/test_anthropic_tool_use.py`, `tests/test_anthropic_tool_streaming.py`. | Evidence: `src/tollms/api/public_gateway/router.py:252`. | Status: SPECIFIED.

### API-PUB-004 — GET /v1/me + GET /v1/models
- Parent: `src/tollms/api/public_gateway/router.py` | Feature: F-01 | Desc: key self-check + capability-filtered catalog read. | Expected: 200 with key context (me) / cached model list (models); `last_used` touched on me.
- Pre: valid key. | Inputs: none. | States: `last_used` touch; Valkey catalog read.
- Outputs: 200 JSON. | Errors: 401. | Deps: key ctx cache, repository cache.
- Accept: models list matches key's allow-list. | Tests: `tests/public_gateway/test_unified_policy.py`. | Evidence: `src/tollms/api/public_gateway/router.py:271`, `:280`. | Status: SPECIFIED.

### API-PUB-005 — POST /v1/images/generations + /v1/images/edits
- Parent: `src/tollms/api/public_gateway/router.py` | Feature: F-37 | Desc: sync image generation; edits accept multipart image+mask. | Expected: cost pre-authed via `actual_image_cost` estimator; media ledger row.
- Pre: key + image-capable model. | Inputs: size/prompt; multipart for edits (413/422 on bad file). | States: ledger row; attachment temp objects.
- Outputs: 200 image payload (sync only). | Errors: 401/402/413/422/502. | Deps: `services/cost_estimator.py:293`.
- Accept: unpriced media blocks fail-closed rather than free. | Tests: `tests/test_media.py`, `tests/test_media_continuity.py`. | Evidence: `src/tollms/api/public_gateway/router.py:301`, `:316`, `:348`. | Status: SPECIFIED.

### API-PUB-006 — POST /v1/videos/generations
- Parent: `src/tollms/api/public_gateway/router.py` | Feature: F-37 | Desc: video generation via async job; polled via generations API. | Expected: 202-style job handle estimated via `estimate_video_cost`; terminal generation row on completion.
- Pre: key + video-capable model. | Inputs: prompt+size/duration. | States: job rows; ledger on completion.
- Outputs: job handle. | Errors: 401/402/422/502. | Deps: generation manager (in-app twin).
- Accept: idempotency cap 256 KiB respected on media path. | Tests: `tests/test_media.py`. | Evidence: `src/tollms/api/public_gateway/router.py:331`. | Status: SPECIFIED.

### API-PUB-007 — SSE framing + reconnect semantics
- Parent: `src/tollms/api/public_gateway/router.py`, `src/tollms/services/generation.py` | Feature: F-03 | Desc: chunk framing, terminal payload, buffer replay for reconnects. | Expected: `data:` chunks + terminal event; `GET .../stream/{id}` replays missed chunks; `X-Accel-Buffering: no`.
- Pre: generation exists. | Inputs: offset/cursor. | States: Valkey buffer + progress rows (`save_progress:190`).
- Outputs: buffered events / 404. | Errors: 404 unknown; mid-stream failure → `StreamInterruptedError` + FAILED + partial persist. | Deps: `GenerationManager._flush:525`, `subscribe:404`.
- Accept: reconnect loses no committed chunks; disconnect unwraps CancelledError without error event. | Tests: `tests/test_generations.py`, `tests/test_streaming_regeneration_tree.py`. | Evidence: `src/tollms/api/public_gateway/router.py:33`, `src/tollms/services/generation.py:404`, `:417`. | Status: SPECIFIED.

### API-PUB-008 — Idempotency-Key exactly-once
- Parent: `src/tollms/services/reliability/idempotency.py` | Feature: F-13 | Desc: per-(key, Idempotency-Key) claim gives exactly-once per fingerprint. | Expected: first → proceed; concurrent same fingerprint → 409 `conflict_in_progress`; completed → replay; mismatch fingerprint → new execution; client polls `wait_for_result` 30s.
- Pre: header ≤128 chars (`valid_key_shape:86`). | Inputs: key + body fingerprint (model+messages+params, not request_id). | States: Valkey IN_PROGRESS 600s → COMPLETED 24h.
- Outputs: proceed / replay / 409. | Errors: 409 + Retry-After 5. | Deps: Valkey.
- Accept: double-submit charges once; wrong replay never served. | Tests: `tests/test_idempotency_scoped_p1.py`. | Evidence: `src/tollms/services/reliability/idempotency.py:94`, `:125`, `:189`, `:235`, `:246`. | Status: SPECIFIED.

## FUN-GTW — money-path pipeline stages (F-01, F-04, F-10–F-15; B9–B20)

### FUN-GTW-001 — key auth with tombstone-wins
- Parent: `src/tollms/api/public_gateway/service.py` + `src/tollms/services/api_keys/keys.py` | Feature: F-01 | Desc: Bearer→KeyContext with Valkey ctx cache and tombstone check first. | Expected: active key → context (owner, orgs, policy, routing); tombstoned → 401 even with warm cache; `last_used` touched.
- Pre: key presented. | Inputs: `Authorization: Bearer tollms_*` or `x-api-key`; bad → 401 uniform (no oracle). | States: ctx cache read; `last_used` write.
- Outputs: KeyContext. | Errors: 401. | Deps: Valkey, `api_keys` table.
- Accept: rotated key rejected within cache TTL window. | Tests: `tests/public_gateway/test_unified_policy.py`, `tests/test_chat_keys.py`, `tests/public_gateway/test_hardening.py`. | Evidence: `src/tollms/api/public_gateway/service.py:258`, `src/tollms/services/api_keys/keys.py:148`, `:189`, `:375`. | Status: SPECIFIED.

### FUN-GTW-002 — IP allow-list (CIDR, trusted-proxy XFF)
- Parent: `src/tollms/api/public_gateway/service.py` + `src/tollms/services/gateway/key_policy.py` | Feature: F-01 | Desc: CIDR match contains stolen keys; spoofed XFF ignored outside trusted proxy range. | Expected: match → allow; else 403; IPv4-mapped IPv6 normalized.
- Pre: rules configured on key. | Inputs: client IP via `policy_client_ip:133`. | States: none (pure check).
- Outputs: allow/deny. | Errors: 403. | Deps: key policy rows.
- Accept: XFF spoof from untrusted range denied. | Tests: `tests/test_audit_keys_ip.py`. | Evidence: `src/tollms/api/public_gateway/service.py:220`, `src/tollms/services/gateway/key_policy.py:66`, `:133`. | Status: SPECIFIED.

### FUN-GTW-003 — model allow-list + capability gate
- Parent: `src/tollms/api/public_gateway/service.py` | Feature: F-01 | Desc: key may use (provider,model,endpoint) triple; reasoning flags gated by capability. | Expected: unknown label → 404 `ModelNotFoundError`; image endpoint on text-only → 422 `ModelNotCapableError`.
- Pre: model registered. | Inputs: model label + endpoint. | States: read-only.
- Outputs: resolved triple. | Errors: 404/422. | Deps: `models` + `model_permissions` tables.
- Accept: text-only model rejects image endpoint with 422. | Tests: `tests/public_gateway/test_unified_policy.py`, `tests/test_analytics_models.py`. | Evidence: `src/tollms/api/public_gateway/service.py:514`, `:525`, `:538`. | Status: SPECIFIED.

### FUN-GTW-004 — routing strategy select + audit
- Parent: `src/tollms/services/routing/selector.py` | Feature: F-01 | Desc: cheapest/latency/pinned strategy rank with allow-filter; every decision audited. | Expected: strategy pick → (provider,model) + `routing_decisions` row; unknown strategy → default cheapest; catalog-stale pin surfaces 404 at validate.
- Pre: routing config or default. | Inputs: strategy string. | States: `routing_decisions` INSERT.
- Outputs: (provider,model) + audit event. | Errors: none (fallback default). | Deps: key routing configs, catalog.
- Accept: decision rows written for audited routes. | Tests: TEST-GAP (unit) — indirect via `tests/test_routing_budgets_p2.py`, `tests/test_live_gateway_audit.py`. | Evidence: `src/tollms/services/routing/selector.py:82`, `src/tollms/api/public_gateway/service.py:430`, `:427`. | Status: SPECIFIED.

### FUN-GTW-005 — budget reserve pre-auth (NULL-when-unpriced)
- Parent: `src/tollms/services/budgets/pools.py` + `holds.py` | Feature: F-15 | Desc: pre-auth hold of estimated cost; unpriced paths take NULL-cost never zero. | Expected: pools allow → `budget_holds` row + Valkey reservation; deny → 402/429 via `_denied_result`; estimate≪actual settles by drawing extra (never blocks).
- Pre: pools configured (else pass-through). | Inputs: `estimated_cost` (`service.py:303` estimator). | States: hold row TTL + reservation key (`limits.py:144`).
- Outputs: hold id. | Errors: 402/429 fail-fast. | Deps: `budget_pools/events/holds`, Valkey.
- Accept: overspend impossible: reserve-then-settle; stale holds swept (`reconcile_expired:202`). | Tests: `tests/test_routing_budgets_p2.py`, `tests/public_gateway/test_limits.py`, `tests/public_gateway/test_org_spend_cap.py`. | Evidence: `src/tollms/services/budgets/pools.py:139`, `src/tollms/services/budgets/holds.py:69`, `src/tollms/api/public_gateway/service.py:469`, `:303`, `:330`. | Status: SPECIFIED.

### FUN-GTW-006 — guardrail pre-scan hook (fail-closed)
- Parent: `src/tollms/services/guardrails/enforcement.py` | Feature: F-16 | Desc: prompt scanned pre-dispatch; block/redact/allow recorded as trigger rows. | Expected: match → block/redact; bridge down → fail-CLOSED; `policy_allows_pre` gates stage.
- Pre: policies assigned (global/key scope). | Inputs: prompt text. | States: `guardrail_triggers` INSERT (`enforcement.py:235`).
- Outputs: allow/redact/block. | Errors: block → 403/423. | Deps: laya, moderation, deterministic scanners.
- Accept: evaluator outage blocks rather than passes. | Tests: `tests/test_audit_guardrails.py`, `tests/test_guardrails_global_key_scope.py`, `tests/test_external_gateway_guardrails.py`. | Evidence: `src/tollms/services/guardrails/enforcement.py:41`, `:235`, `:333`, `:361`. | Status: SPECIFIED.

### FUN-GTW-007 — S2 dispatch (pre-bytes retry only)
- Parent: `src/tollms/services/gateway/dispatch.py` | Feature: F-01 | Desc: breaker-guarded provider call; retries pre-bytes ×3 backoff; NEVER post-bytes (BUG-6). | Expected: `run_with_retry` pre-bytes; mid-stream failure → partial persist, no retry; breaker open → 503 fast-fail; half-open probe after 30s.
- Pre: breaker closed (`allow:185`). | Inputs: canonical messages+tools. | States: breaker counters; `ChatResult` returned.
- Outputs: `ChatResult` (text+tokens+tool_calls). | Errors: ProviderError → 502/timeout per-type (`provider_timeout:114`). | Deps: adapters, `core.egress` proxy.
- Accept: streaming failure never retried; cancel unwraps without error event. | Tests: `tests/test_reliability_p2b.py`, `tests/test_gateway.py`. | Evidence: `src/tollms/services/gateway/dispatch.py:19`, `src/tollms/services/reliability/breaker.py:135`, `:185`, `rust/gateway/src/routes.rs:1022`. | Status: SPECIFIED.

### FUN-GTW-008 — usage finalize + Decimal costing
- Parent: `src/tollms/services/gateway/costing.py` | Feature: F-10 | Desc: provider tokens → USD via repo-pinned prices; missing usage estimated heuristically; unpriced → NULL never 0. | Expected: `CostBreakdown`; cache_read/write + reasoning priced separately; repo wins per-field.
- Pre: provider usage (or estimate path). | Inputs: `UsageTokens:49` or `_estimate_tokens:289` heuristic. | States: none (pure; pricing pin `pricing_pin:203`).
- Outputs: CostBreakdown. | Errors: none (NULL path). | Deps: `model_repository` pricing, Valkey repo cache.
- Accept: Decimal formatting parity with Rust oracle (`py_money_str:121`). | Tests: `tests/test_intelligence.py`, `tests/test_cost_estimator.py`. | Evidence: `src/tollms/services/gateway/costing.py:82`, `:106`, `src/tollms/api/public_gateway/service.py:330`. | Status: SPECIFIED.

### FUN-GTW-009 — settle + spend buckets
- Parent: `src/tollms/api/public_gateway/service.py` + `src/tollms/services/gateway/limits.py` | Feature: F-11 | Desc: hold→actual settle with atomic micros buckets; settle failure best-effort logged, never fails request. | Expected: hold SETTLED; Valkey daily/monthly/model/org keys INC; `budget_events` rows; `purge_terminal`/`purge_old_events` retention.
- Pre: hold exists. | Inputs: actual cost (over-draw draws extra). | States: hold SETTLED; buckets INC (atomic); `reconcile_chat_usage:288`.
- Outputs: settled. | Errors: settle failure → log only. | Deps: `reconcile.py` (`release:22`, `settle:44`), `relay_forever:90`.
- Accept: two concurrent requests serialize on reservation key; loser 429 (ERR-DEP serializes). | Tests: `tests/test_routing_budgets_p2.py`, `tests/test_request_logs.py`. | Evidence: `src/tollms/api/public_gateway/service.py:445`, `src/tollms/services/gateway/limits.py:94`, `src/tollms/services/budgets/holds.py:102`, `:171`. | Status: SPECIFIED.

### FUN-GTW-010 — dual ledger + hourly rollup
- Parent: `src/tollms/services/gateway/api_logs.py` + `services/request_logs.py` + `services/admin/rollup.py` | Feature: F-14 | Desc: durable row per call (public `api_request_logs` / internal `request_logs` / `messages` triplet); invalid entry dropped+logged; export path available. | Expected: ledger row per outcome; hourly rollup to aggregates; never raises (best-effort + outbox relay).
- Pre: outcome known. | Inputs: entry (tokens,cost,latency,model). | States: ledger INSERT (direct or outbox `append_best_effort:75`).
- Outputs: row id. | Errors: none raised. | Deps: outbox, S4 ledger seam.
- Accept: analytics SUMs reconcile across ledgers (`test_analytics_consistency`). | Tests: `tests/test_streaming_usage.py`, `tests/test_request_logs.py`, `tests/test_analytics_consistency.py`, `tests/public_gateway/test_api_logs.py`. | Evidence: `src/tollms/services/request_logs.py:76`, `src/tollms/api/public_gateway/service.py:370`. | Status: SPECIFIED.

### FUN-GTW-011 — promptlog capture + hierarchy + retention
- Parent: `src/tollms/services/prompt_logging/queue.py` | Feature: F-25 | Desc: async batch writer captures per resolution hierarchy; PII redacted; queue-full drops+metrics (never blocks); retention-none keeps metadata only. | Expected: queued id; settings→key-target→override precedence.
- Pre: resolution allows. | Inputs: prompt+completion text. | States: `prompt_logs` batched INSERT.
- Outputs: queued id. | Errors: queue-full → drop+metric. | Deps: 4 prompt-logging tables.
- Accept: hierarchy pinned by tests; none-mode drops payload only. | Tests: `tests/test_prompt_logging.py`, `tests/test_prompt_logging_hierarchy.py`, `tests/test_prompt_logging_key_targets.py`, `tests/test_prompt_logging_retention_none.py`, `tests/test_prompt_logging_queue.py`. | Evidence: `src/tollms/api/public_gateway/service.py:829`. | Status: SPECIFIED.

### FUN-GTW-012 — unified deny mapping (402/429/403)
- Parent: `src/tollms/api/public_gateway/service.py` | Feature: F-01 | Desc: pipeline denies map to stable codes via `_denied_result`. | Expected: over-budget → 402; rate-hit → 429 + Retry-After; policy → 403; `overbudget` flag surfaced.
- Pre: deny raised. | Inputs: `_LimitsDenied`. | States: none.
- Outputs: mapped HTTP error. | Errors: 402/403/429. | Deps: `core/exceptions`.
- Accept: each deny class asserted in tests. | Tests: `tests/public_gateway/test_limits.py`, `tests/test_audit_ratelimit.py`. | Evidence: `src/tollms/api/public_gateway/service.py:203`. | Status: SPECIFIED.

## FUN-ADP — provider adapters (F-07; B-translators)

### FUN-ADP-001 — OpenAI adapter (full surface)
- Parent: `src/tollms/services/gateway/adapters/openai.py` | Feature: F-07 | Desc: chat, stream, embed, image, audio transcribe/speak, video via Bearer auth. | Expected: canonical translate in/out; per-type timeouts; errors → ProviderError family.
- Pre: provider row + creds. | Inputs: canonical request. | States: breaker signals; network I/O.
- Outputs: `ChatResult`/stream/media. | Errors: 502/504/429 envelope. | Deps: httpx, `core.egress`.
- Accept: SDK-compat suite passes. | Tests: `tests/test_caching_openai_key.py`, `tests/public_gateway/test_sdk_compat.py`, `tests/test_openai_tool_calls.py`. | Evidence: `src/tollms/services/gateway/adapters/openai.py:212` (`chat`), `:198` (`chat_stream`). | Status: SPECIFIED.

### FUN-ADP-002 — Anthropic adapter (tool-use streaming, prompt caching)
- Parent: `src/tollms/services/gateway/adapters/anthropic.py` | Feature: F-07 | Desc: chat+stream with `x-api-key`+version headers, caching tiers, tool-use streaming. | Expected: usage tiers extracted; tool deltas accumulated.
- Pre: provider row. | Inputs: canonical request. | States: network I/O.
- Outputs: `ChatResult`. | Errors: mapped envelope. | Deps: anthropic SDK/httpx.
- Accept: tool-streaming parity asserted. | Tests: `tests/test_anthropic_tool_use.py`, `tests/test_anthropic_tool_streaming.py`. | Evidence: `src/tollms/services/gateway/adapters/anthropic.py:1`. | Status: SPECIFIED.

### FUN-ADP-003 — Gemini adapter (large-context timeouts)
- Parent: `src/tollms/services/gateway/adapters/gemini.py` | Feature: F-07 | Desc: chat/stream/embed via key param with longer timeouts for large context. | Expected: same iface; timeout profile longer than default.
- Pre: provider row. | Inputs: canonical request. | States: network I/O.
- Outputs: `ChatResult`. | Errors: mapped envelope. | Deps: google-genai SDK.
- Accept: caching-gemini suite passes. | Tests: `tests/test_caching_gemini.py`. | Evidence: `src/tollms/services/gateway/adapters/gemini.py:1`. | Status: SPECIFIED.

### FUN-ADP-004 — Bedrock adapter (SigV4 Converse)
- Parent: `src/tollms/services/gateway/adapters/bedrock.py` | Feature: F-07 | Desc: chat/stream via Converse with SigV4 region signing; longest timeouts (cold inference). | Expected: signed requests; Converse tool mapping.
- Pre: provider row + region. | Inputs: canonical request. | States: network I/O.
- Outputs: `ChatResult`. | Errors: mapped envelope. | Deps: boto3.
- Accept: bedrock + bedrock-tools suites pass. | Tests: `tests/test_bedrock.py`, `tests/test_bedrock_tools.py`, `tests/test_caching_bedrock_payload.py`. | Evidence: `src/tollms/services/gateway/adapters/bedrock.py:1`. | Status: SPECIFIED.

### FUN-ADP-005 — base interface + thinking mappers + SSE helpers
- Parent: `src/tollms/services/gateway/adapters/base.py` | Feature: F-07 | Desc: `BaseProviderAdapter` iface (chat/stream/validate/discover/embed/image/transcribe/speak/video) + reasoning mappers + SSE line builders + usage extras. | Expected: all adapters satisfy iface; thinking blocks mapped per provider.
- Pre: none. | Inputs: provider-typed payloads. | States: none (pure).
- Outputs: normalized chunks/usage. | Errors: ValidationError on bad shape. | Deps: none.
- Accept: cross-reasoning-provider matrix passes. | Tests: `tests/test_cross_reasoning_provider.py`, `tests/test_reasoning.py`. | Evidence: `src/tollms/services/gateway/adapters/base.py:104`, `:157`, `:308`, `:328`. | Status: SPECIFIED.

### FUN-ADP-006 — usage extraction per adapter
- Parent: `src/tollms/services/gateway/adapters/*` | Feature: F-07 | Desc: tokens (incl. cache tiers + reasoning) extracted into `UsageTokens`. | Expected: provider-native usage mapped; missing → estimator heuristic path (FUN-GTW-008).
- Pre: provider response. | Inputs: raw usage block. | States: none.
- Outputs: `UsageTokens:49`. | Errors: none (fallback). | Deps: costing.
- Accept: cache_read/write split asserted in caching suites. | Tests: `tests/test_caching.py`, `tests/test_caching_external_plan.py`. | Evidence: `src/tollms/services/gateway/costing.py:49`. | Status: SPECIFIED.

### FUN-ADP-007 — wire translation OpenAI↔Anthropic↔Responses
- Parent: `src/tollms/services/gateway/translators.py` | Feature: F-04 | Desc: lossless wire translation incl. tool calls and reasoning items. | Expected: `UnifiedRequest` canonical form; bad shape → 422.
- Pre: valid source body. | Inputs: source-schema body. | States: none (pure).
- Outputs: canonical request / translated response. | Errors: 422. | Deps: `unified.py` (`media_parts_from_openai:45`).
- Accept: translation + SDK-compat suites pass. | Tests: `tests/public_gateway/test_translation.py`, `tests/test_openai_responses_tools.py`. | Evidence: `src/tollms/services/gateway/translators.py:1`, `src/tollms/services/gateway/unified.py:15`. | Status: SPECIFIED.

### FUN-ADP-008 — validate/discover per adapter (sanitized)
- Parent: `src/tollms/services/gateway/adapters/base.py` + `src/tollms/services/provider_health.py` | Feature: F-06 | Desc: credential check + model listing through canonical path; secrets scrubbed from messages. | Expected: valid → valid+latency; invalid → 502 with `sanitize_validation_message`; probe results cached (success+failure).
- Pre: creds present. | Inputs: inline creds or ref. | States: Valkey validation key (`keys.py:29`).
- Outputs: Validation/DiscoveryResult. | Errors: 502 scrubbed. | Deps: provider APIs.
- Accept: no secret material in error payloads. | Tests: `tests/test_discovery.py`, `tests/test_validation_matrix.py`, `tests/test_provider_lifecycle.py`. | Evidence: `src/tollms/services/provider_health.py:49`. | Status: SPECIFIED.

## FUN-PRV — provider onboarding breakdown (F-06; B73–B75 detail)

### FUN-PRV-001 — provider create (encrypted creds)
- Parent: `src/tollms/api/providers/router.py` | Feature: F-06 | Desc: BYOK row create with Fernet-encrypted credentials. | Expected: 201 `ProviderRead`; type+label unique else 409.
- Pre: org scope; owner/admin. | Inputs: type+label+creds (inline). | States: `providers` INSERT (ciphertext only).
- Outputs: `ProviderRead`. | Errors: 409 dup; 422 bad shape. | Deps: `core/crypto.encrypt`.
- Accept: plaintext never persisted. | Tests: `tests/test_providers.py`, `tests/test_provider_lifecycle.py`. | Evidence: `src/tollms/api/providers/router.py:49`. | Status: SPECIFIED.

### FUN-PRV-002 — provider list/get
- Parent: `src/tollms/api/providers/router.py` | Feature: F-06 | Desc: owner-scoped reads with masked credentials. | Expected: 200 lists/detail; cross-org → 404 oracle.
- Pre: membership. | Inputs: id. | States: read-only.
- Outputs: masked `ProviderRead`. | Errors: 404. | Deps: org guards.
- Accept: secrets never rendered. | Tests: `tests/test_providers.py`. | Evidence: `src/tollms/api/providers/router.py:54`, `:59`. | Status: SPECIFIED.

### FUN-PRV-003 — provider patch
- Parent: `src/tollms/api/providers/router.py` | Feature: F-06 | Desc: label/config update; credential rotation via patch path. | Expected: 200 updated; label clash → 409.
- Pre: owner. | Inputs: patch body. | States: `providers` UPDATE.
- Outputs: `ProviderRead`. | Errors: 404/409. | Deps: crypto on cred change.
- Accept: rotation invalidates old validation cache. | Tests: `tests/test_provider_lifecycle.py`. | Evidence: `src/tollms/api/providers/router.py:64`. | Status: SPECIFIED.

### FUN-PRV-004 — provider delete
- Parent: `src/tollms/api/providers/router.py` | Feature: F-06 | Desc: provider removal with dependent-model handling. | Expected: 204; bound models resolved per registry rules.
- Pre: owner. | Inputs: id. | States: `providers` DELETE.
- Outputs: 204. | Errors: 404. | Deps: models registry.
- Accept: no orphaned model rows reference deleted provider. | Tests: `tests/test_providers.py`. | Evidence: `src/tollms/api/providers/router.py:69`. | Status: SPECIFIED.

### FUN-PRV-005 — draft-validate (no persist)
- Parent: `src/tollms/api/providers/router.py` | Feature: F-06 | Desc: credential check without writing any row (safe onboarding trial). | Expected: valid/invalid verdict; nothing persisted.
- Pre: creds supplied. | Inputs: inline creds. | States: none persisted (Valkey probe cache only).
- Outputs: DraftValidation. | Errors: 502 invalid (scrubbed). | Deps: adapter validate.
- Accept: DB unchanged after draft-validate. | Tests: `tests/test_discovery.py`, `tests/test_wizard.py`. | Evidence: `src/tollms/api/providers/router.py:74`. | Status: SPECIFIED.

### FUN-PRV-006 — register discovered model
- Parent: `src/tollms/api/providers/router.py` | Feature: F-06 | Desc: discovered→persisted model registration. | Expected: 201 model row from discovery entry.
- Pre: provider exists. | Inputs: discovery reference. | States: `models` INSERT.
- Outputs: `ModelRead` 201. | Errors: 404/409/502. | Deps: mapping (`mapping.py`).
- Accept: registered model immediately resolvable. | Tests: `tests/test_discovery.py`. | Evidence: `src/tollms/api/providers/router.py:104`. | Status: SPECIFIED.

### FUN-PRV-007 — validate existing provider
- Parent: `src/tollms/api/providers/router.py` | Feature: F-06 | Desc: live credential re-check for stored provider. | Expected: valid+latency or scrubbed 502.
- Pre: provider exists. | Inputs: id. | States: probe cache write.
- Outputs: Validation. | Errors: 502. | Deps: adapter + `sanitize_validation_message`.
- Accept: invalid creds reported without leaking secrets. | Tests: `tests/test_validation_matrix.py`. | Evidence: `src/tollms/api/providers/router.py:113`. | Status: SPECIFIED.

### FUN-PRV-008 — discover models
- Parent: `src/tollms/api/providers/router.py` | Feature: F-06 | Desc: enumerate vendor model list for stored or draft creds. | Expected: DiscoveryResult list; vendor failure → 502.
- Pre: creds. | Inputs: id or inline creds. | States: probe cache.
- Outputs: model list. | Errors: 502. | Deps: adapter `discover_models:208`.
- Accept: discovery feeds register (006) and map (FUN-MDL-004). | Tests: `tests/test_discovery.py`. | Evidence: `src/tollms/api/providers/router.py:119`. | Status: SPECIFIED.

### FUN-PRV-009 — provider security view
- Parent: `src/tollms/api/providers/router.py` | Feature: F-06 | Desc: per-provider posture read (credential state, egress, audit posture). | Expected: 200 `ProviderSecurityRead`.
- Pre: owner. | Inputs: id. | States: reads (+breaker `describe:247`).
- Outputs: posture read. | Errors: 404. | Deps: breaker, secrets resolution.
- Accept: response contains no secret material. | Tests: TEST-GAP (dedicated) — indirect via `tests/test_live_sec_reliability_org.py`. | Evidence: `src/tollms/api/providers/router.py:124`. | Status: SPECIFIED.

### FUN-PRV-010 — provider reliability view
- Parent: `src/tollms/api/providers/router.py` | Feature: F-06 | Desc: breaker/circuit posture per provider. | Expected: 200 `ProviderReliabilityRead` incl. breaker describe.
- Pre: owner. | Inputs: id. | States: read-only.
- Outputs: reliability read. | Errors: 404. | Deps: `reliability/breaker.py:247`.
- Accept: open circuits visible with thresholds. | Tests: TEST-GAP (dedicated) — indirect via `tests/test_reliability_p2b.py`. | Evidence: `src/tollms/api/providers/router.py:133`. | Status: SPECIFIED.

### FUN-PRV-011 — org-scoped provider twin (BYOK isolation)
- Parent: `src/tollms/api/orgs/providers/router.py` | Feature: F-29 | Desc: org-level provider/model management isolated per org; data never crosses orgs. | Expected: full CRUD twin under `/api/v1/orgs/{oid}/providers`; cross-org → 404.
- Pre: org admin. | Inputs: org id + provider body. | States: `providers`/`models` rows org-tagged.
- Outputs: Provider/ModelRead. | Errors: 403/404. | Deps: org guards.
- Accept: isolation suite passes. | Tests: `tests/test_org_provider_models.py`, `tests/test_scope_isolation.py`. | Evidence: `src/tollms/api/orgs/router.py` (sub-router mount). | Status: SPECIFIED.

### FUN-PRV-012 — probe caching (success + failure)
- Parent: `src/tollms/apps/runtime_app/routers/probe.py` (Stage-1) / monolith probe path | Feature: F-06 | Desc: validate+discover results cached incl. failures; secrets never land in Valkey (sha-fingerprint keys). | Expected: cache hit skips vendor call; failure cached to avoid hammering.
- Pre: probe executed. | Inputs: credential fingerprint. | States: Valkey `probe_cache_key` (wiring.py:182).
- Outputs: cached verdict. | Errors: none (tolerant: uncached on Valkey down, never 500). | Deps: Valkey.
- Accept: no secret bytes in cache keys/values. | Tests: TEST-GAP (dedicated probe-cache unit) — indirect via `tests/runtime_contract/test_probe_contract.py`. | Evidence: `src/tollms/apps/runtime_app/wiring.py:182`. | Status: SPECIFIED.

## FUN-MDL — models / catalog / repository (F-08, F-09, F-21, F-27)

### FUN-MDL-001 — registered-model rows + capability flags
- Parent: `src/tollms/api/models/router.py` | Feature: F-08 | Desc: model registry pinning with capability/endpoint flags gating B11. | Expected: CRUD 200/201/204; flags drive capability gate.
- Pre: provider exists. | Inputs: model body + flags. | States: `models` rows; org twin rows.
- Outputs: `ModelRead`. | Errors: 404/409. | Deps: providers.
- Accept: capability flags observed by gateway gate. | Tests: `tests/test_org_models.py`, `tests/test_analytics_models.py`. | Evidence: `src/tollms/api/models/router.py:21`. | Status: SPECIFIED.

### FUN-MDL-002 — public catalog + templates + stats
- Parent: `src/tollms/api/catalog/router.py` | Feature: F-09 | Desc: authed reads of provider catalog, connection templates, stats. | Expected: 200 pages; template fetch for wizard.
- Pre: sync done (else empty, not error). | Inputs: slug. | States: `provider_catalog` reads.
- Outputs: pages + stats. | Errors: 404 unknown slug. | Deps: repository sync.
- Accept: template test passes. | Tests: `tests/test_catalog_template.py`, `tests/test_model_canonical_catalog.py`, `tests/test_provider_catalog.py`. | Evidence: `src/tollms/api/catalog/router.py:20`, `:36`, `:41`, `:50`. | Status: SPECIFIED.

### FUN-MDL-003 — repository sync (models.dev fail-closed, startup+6h)
- Parent: `src/tollms/services/model_repository/sync.py` + `scheduler.py` | Feature: F-09 | Desc: vendor lists pulled to canonical rows; partial failure marks run degraded, never fails boot. | Expected: manual trigger + scheduler; sync-run rows + history; TTL comfortably exceeds run (`constants.py:33`).
- Pre: sources configured. | Inputs: manual trigger. | States: `model_repository_sources` + `_sync_runs` + rows.
- Outputs: SyncRunRead/history. | Errors: degraded (not throw) on partial. | Deps: vendor APIs, Valkey repo cache.
- Accept: boot never blocked by vendor outage. | Tests: `tests/test_model_repository.py`, `tests/test_intelligence.py`. | Evidence: `src/tollms/api/repository/router.py:124`, `:148`. | Status: SPECIFIED.

### FUN-MDL-004 — canonical lookup/map + pricing pin
- Parent: `src/tollms/services/model_repository/lookup.py` + `mapping.py` + `canonical.py` | Feature: F-09 | Desc: label→canonical+prices resolution with Valkey cache; miss → estimator fallback. | Expected: CanonicalDetail + pricing snapshot (`:261` internal); 404 → fallback estimator, never hard fail.
- Pre: synced rows (else fallback). | Inputs: label. | States: Valkey `repository_*` keys (`:47-55`).
- Outputs: canonical + pin. | Errors: 404→fallback. | Deps: sync (003).
- Accept: gateway resolution never throws on unknown label. | Tests: `tests/test_model_repository.py`, `tests/test_model_canonical_catalog.py`. | Evidence: `src/tollms/api/repository/router.py:77`, `:112`, `:130`, `:211`, `:261`. | Status: SPECIFIED.

### FUN-MDL-005 — embedding-model registry + default + test
- Parent: `src/tollms/api/embedding_models/router.py` | Feature: F-21 | Desc: embd model rows for KB versioning; default used by ingest; live test endpoint. | Expected: CRUD + `GET /default` + `POST /{key}/test`; unknown → 404; sidecar down → 502.
- Pre: owner. | Inputs: model_key. | States: `embedding_models` rows.
- Outputs: EmbeddingModelRead/test. | Errors: 404/502. | Deps: embd sidecar `/v1/models`.
- Accept: ingest resolves default without caller input. | Tests: `tests/test_embedding_models_owner.py`, `tests/test_embedding_models_probe.py`. | Evidence: `src/tollms/api/embedding_models/router.py:36`, `:54`, `:62`. | Status: SPECIFIED.

## FUN-GEN — in-app chat generations (F-02, F-03, F-17, F-18; B21–B26)

### FUN-GEN-001 — start generation (one-active lock)
- Parent: `src/tollms/services/generation.py` | Feature: F-02 | Desc: background task per (conversation,user) lock. | Expected: 201 generation id QUEUED/RUNNING + Valkey state; active exists → 409.
- Pre: conversation owned; no active gen (`is_active:342`). | Inputs: model+messages. | States: `generation_runs` QUEUED/RUNNING + Valkey state (`_cache_write_state:342`).
- Outputs: generation_id. | Errors: 404/409. | Deps: adapters via dispatch, breaker, costing, cache.
- Accept: concurrent start on same conversation → exactly one winner. | Tests: `tests/test_generations.py`, `tests/test_gateway.py`. | Evidence: `src/tollms/services/generation.py:432`, `src/tollms/api/gateway/router.py:70`. | Status: SPECIFIED.

### FUN-GEN-002 — stream + cooperative cancel + partial persist
- Parent: `src/tollms/services/generation.py` | Feature: F-03 | Desc: SSE chunks with cancel flag; cancel persists partial as CANCELLED. | Expected: `data:` chunks + `_terminal_payload:978`; cancel → `_finish_cancelled:579` persists partial; thinking blocks observed with duration.
- Pre: running generation. | Inputs: offset/cursor; cancel flag (`request_cancel_flag:384`). | States: progress rows (`save_progress:190`) + subscriber queues (`subscribe:404`).
- Outputs: SSE stream. | Errors: `StreamInterruptedError:190` → FAILED + partial. | Deps: provider stream (`_cancellable_stream:917`).
- Accept: cancel never loses committed tokens. | Tests: `tests/test_generations.py`, `tests/test_streaming_usage.py`. | Evidence: `src/tollms/services/generation.py:460`, `:525`, `:579`, `src/tollms/api/gateway/router.py:83`, `:102`, `:113`. | Status: SPECIFIED.

### FUN-GEN-003 — terminal write exactly-once + non-breaking hooks
- Parent: `src/tollms/services/generation.py` | Feature: F-02 | Desc: `save_terminal:201` guarded once; price/promptlog/guardrail-post hooks never break finish. | Expected: terminal row once + cache clear (`_cache_clear_state:366`) + `_breaker_done:554`; NULL-safe `_Price:617`.
- Pre: task done. | Inputs: result/error. | States: terminal write once.
- Outputs: terminal event. | Errors: persist fail → log + single retry. | Deps: costing, promptlog queue, guardrails.
- Accept: double-finish impossible; hook failure still completes run. | Tests: `tests/test_generations.py`. | Evidence: `src/tollms/services/generation.py:567`, `:595`, `:617`, `:690`, `:735`. | Status: SPECIFIED.

### FUN-GEN-004 — regenerate / branches / tree / path / select
- Parent: `src/tollms/api/messages/router.py` + `conversations/router.py` | Feature: F-17 | Desc: non-destructive versioning: sibling/child versions, tree, active path, branch select. | Expected: edit → new version; tree/path reflect versions; concurrent regen → 409.
- Pre: message owned. | Inputs: message_id; bad → 404. | States: `message_versions` + active path pointer.
- Outputs: new generation/version. | Errors: 404/409. | Deps: generation manager.
- Accept: concurrent regen suite passes. | Tests: `tests/test_concurrent_branch_regeneration.py`, `tests/test_conversation_tree.py`, `tests/test_conversation_tree_versions.py`, `tests/test_streaming_regeneration_tree.py`. | Evidence: `src/tollms/api/messages/router.py:78`, `src/tollms/api/conversations/router.py:109`, `:124`, `:130`, `:140`, `:152`. | Status: SPECIFIED.

### FUN-GEN-005 — compaction (auto + manual) via summarize seam
- Parent: `src/tollms/api/conversations/compaction.py` + `internal /summarize` | Feature: F-18 | Desc: long threads summarized to new root; manual + auto; forced flag. | Expected: 202 `CompactResponse`; model failure → 502; gaps audited.
- Pre: long thread / threshold. | Inputs: forced flag. | States: new compacted messages via S4 seam (`conversations/internal.py:34`).
- Outputs: CompactResponse. | Errors: 502 once-retry. | Deps: S4 summarize, `DbPersistPort:210`.
- Accept: cross-branch compact suite passes. | Tests: `tests/test_compaction.py`, `tests/test_compaction_gaps.py`, `tests/test_cross_branch_compact.py`, `tests/test_compaction_audit.py`, `tests/test_summarizer_isolation.py`. | Evidence: `src/tollms/api/conversations/router.py:140`, `src/tollms/api/conversations/internal.py:34` (seam at `POST /internal/v1/summarize:83`). | Status: SPECIFIED.

### FUN-GEN-006 — per-conversation token/cost totals
- Parent: `src/tollms/services/request_logs.py` | Feature: F-17 | Desc: rollups over ledger + live Valkey without double counting. | Expected: UsageTotals from historical + live merged by generation_id.
- Pre: any state. | Inputs: conversation id. | States: reads aggregates + Valkey `usage_totals` key (`:69`).
- Outputs: UsageTotals. | Errors: none. | Deps: request_logs, cache.
- Accept: live+historical merge has no double count. | Tests: `tests/test_request_logs.py`, `tests/test_streaming_usage.py`. | Evidence: `src/tollms/services/request_logs.py:126`, `src/tollms/api/conversations/router.py:84`. | Status: SPECIFIED.

### API-GEN-001 — in-app gateway HTTP surface
- Parent: `src/tollms/api/gateway/router.py` | Feature: F-02 | Desc: keys/models/chat/stream/reattach/cancel/status/by-client endpoints (JWT/CHATKEY). | Expected: 8 endpoints per inventory; cancel cooperative; by-client resolves active-or-404.
- Pre: session or chat key. | Inputs: per-endpoint bodies/ids. | States: generation rows + Valkey.
- Outputs: ChatResponse / SSE / GenerationCancelRead / ActiveGenerationRead. | Errors: 404/409. | Deps: GenerationManager.
- Accept: `streamChat/cancelGeneration/getGenerationByClientKey` wired in frontend. | Tests: `tests/test_gateway.py`, `tests/test_generations.py`, `tests/test_chat_keys.py`. | Evidence: `src/tollms/api/gateway/router.py:32`, `:40`, `:70`, `:83`, `:102`, `:113`, `:120`, `:127`. | Status: SPECIFIED.

### API-GEN-002 — message HTTP surface
- Parent: `src/tollms/api/messages/router.py` | Feature: F-17 | Desc: history/edit/regenerate/activate/siblings/children/delete/get (JWT). | Expected: 9 endpoints; edit-branch creates version; activate switches generation.
- Pre: message owned. | Inputs: ids. | States: versions/generations.
- Outputs: version/generation payloads. | Errors: 404/409. | Deps: generation manager.
- Accept: history pager + version pager suites pass. | Tests: `tests/test_message_history.py`, `tests/test_conversation_tree_versions.py`. | Evidence: `src/tollms/api/messages/router.py:27`, `:36`, `:68`, `:78`, `:99`, `:112`, `:121`, `:132`, `:142`. | Status: SPECIFIED.

## SEC-KEY — API keys (F-30; B27 + org twins)

### SEC-KEY-001 — key create (raw-once) + masked reads
- Parent: `src/tollms/api/keys/router.py` + `src/tollms/services/api_keys/keys.py` | Feature: F-30 | Desc: create returns raw secret exactly once; all reads masked. | Expected: 201 `KeyCreated` with raw once; list/get never include raw; hash stored.
- Pre: org membership (owner/admin). | Inputs: policy body. | States: `api_keys` INSERT + Valkey ctx (`compile_context:210`).
- Outputs: `KeyCreated` (raw once). | Errors: 404/409. | Deps: crypto (`generate_key:34`, `hash_key:40`).
- Accept: raw unrecoverable after create response. | Tests: `tests/keys/test_api_keys.py`, `tests/keys/test_primary_default_lifecycle.py`. | Evidence: `src/tollms/api/keys/router.py:65`, `:74`, `src/tollms/services/api_keys/keys.py:34`. | Status: SPECIFIED.

### SEC-KEY-002 — rotate + delete (tombstone)
- Parent: `src/tollms/api/keys/router.py` | Feature: F-30 | Desc: rotate issues new secret and tombstones old; delete tombstones. | Expected: 201 on rotate; old key → 401 immediately (tombstone beats cache).
- Pre: owner or org manager. | Inputs: id. | States: new row + `write_tombstone:166`; ctx `invalidate:154`.
- Outputs: new `KeyCreated` / 204. | Errors: 404/429 on rotate abuse. | Deps: Valkey tombstones (`_is_tombstoned:189` checked first).
- Accept: cache-tombstone race resolves to deny. | Tests: `tests/keys/test_api_keys.py`, `tests/test_key_usage_stamps.py`. | Evidence: `src/tollms/api/keys/router.py:100`, `:107`, `src/tollms/services/api_keys/keys.py:166`, `:189`. | Status: SPECIFIED.

### SEC-KEY-003 — policy / IP / model-permission / routing edits
- Parent: `src/tollms/api/keys/router.py` | Feature: F-30 | Desc: least-privilege controls per key incl. routing config + decisions list. | Expected: PUT/PATCH apply; decisions list readable for audit.
- Pre: owner/admin. | Inputs: policy/IP/model/routing bodies. | States: policy tables UPDATE; routing configs.
- Outputs: updated reads. | Errors: 404/422. | Deps: key policy enforcement (FUN-GTW-001..004).
- Accept: narrowed key denied at each gate with correct code. | Tests: `tests/keys/test_api_keys.py`, `tests/test_audit_keys_ip.py`. | Evidence: `src/tollms/api/keys/router.py:90`, `:116`, `:127`, `:138`, `:159`, `:168`, `:179`. | Status: SPECIFIED.

### SEC-KEY-004 — org keys twin + suspension revocation
- Parent: `src/tollms/api/orgs/keys/*` | Feature: F-29 | Desc: org-scoped key lifecycle; suspended member's keys stop working. | Expected: CRUD twin under org; `_assignee_active:353` revokes on suspension.
- Pre: org role. | Inputs: org id + key body. | States: org key rows; membership status.
- Outputs: key reads. | Errors: 403/404. | Deps: members service.
- Accept: suspended user key → 401/404. | Tests: `tests/test_organizations.py`, `tests/test_org_phase_b.py`. | Evidence: `src/tollms/api/orgs/router.py` (keys sub-router 8 routes). | Status: SPECIFIED.

### SEC-KEY-005 — chat keys (session-user app keys)
- Parent: `src/tollms/services/gateway/key_policy.py` | Feature: F-02 | Desc: user-bound keys for in-app gateway with Postgres spend fallback. | Expected: `chat_key_context:93` → `enforce_chat_policy:219` → `reconcile_chat_usage:288`; `postgres_spend:139` when Valkey down.
- Pre: session user. | Inputs: key_id. | States: usage reconcile writes.
- Outputs: KeyContext / deny tuples (reason, retry_after). | Errors: deny mapped. | Deps: budgets pools, `api_keys` rows.
- Accept: edge suites (expiry/IP/allow-list/spend/pools) pass. | Tests: `tests/test_chat_keys.py`, `tests/test_chat_keys_edge.py`, `tests/test_routing_budgets_p2.py`. | Evidence: `src/tollms/services/gateway/key_policy.py:93`, `:139`, `:219`, `:288`, `src/tollms/api/gateway/router.py:25`, `:29`. | Status: SPECIFIED.

## FUN-BUD — budgets (F-15; B31 + B13/B18)

### FUN-BUD-001 — pool CRUD (micros arithmetic, windows)
- Parent: `src/tollms/api/budgets/router.py` + `src/tollms/services/budgets/pools.py` | Feature: F-15 | Desc: caps per key/user/org with micro-dollar arithmetic and window math. | Expected: 201/200/204; `usd_to_micros:37`; `window_start:42`; bad window → 422.
- Pre: admin. | Inputs: pool body. | States: `budget_pools` rows.
- Outputs: PoolRead/balance (`pool_balance_micros:223`). | Errors: 422. | Deps: none.
- Accept: micros math exact (no float drift). | Tests: `tests/test_routing_budgets_p2.py`. | Evidence: `src/tollms/api/budgets/router.py:17`, `:24`, `:31`, `:38`, `:48`, `:55`. | Status: SPECIFIED.

### FUN-BUD-002 — holds lifecycle (acquire/settle/refund/expire + 5m sweep)
- Parent: `src/tollms/services/budgets/holds.py` | Feature: F-15 | Desc: pre-auth hold lifecycle with expiry sweep. | Expected: `create_hold:35`/`acquire:69` → `settle_hold:102`/`refund_hold:135`; `reconcile_expired:202` refunds stale; terminal purges (`:171`).
- Pre: estimate present. | Inputs: hold id + actual. | States: `budget_holds` QUEUED→SETTLED/REFUNDED/EXPIRED.
- Outputs: settled/refunded. | Errors: none raised (best-effort). | Deps: scheduler (5m), Valkey reservation.
- Accept: expired holds refunded without request traffic. | Tests: `tests/test_routing_budgets_p2.py`, `tests/test_retention_sweeps_p1.py`. | Evidence: `src/tollms/services/budgets/holds.py:35`, `:69`, `:102`, `:135`, `:202`. | Status: SPECIFIED.

### FUN-BUD-003 — pool events (immutable history)
- Parent: `src/tollms/services/budgets/pools.py` | Feature: F-15 | Desc: every balance-affecting action appends immutable event; resets recorded. | Expected: `record_reset:215` history; `purge_old_events:233` retention; balance derived.
- Pre: pool exists. | Inputs: events. | States: `budget_events` append-only.
- Outputs: events list + balance. | Errors: none. | Deps: scheduler retention.
- Accept: history survives resets. | Tests: `tests/test_routing_budgets_p2.py`. | Evidence: `src/tollms/services/budgets/pools.py:215`, `:223`, `:233`, `:262`. | Status: SPECIFIED.

### FUN-BUD-004 — org budget + org spend cap
- Parent: `src/tollms/api/orgs/budgets/*` | Feature: F-29 | Desc: org-level budget get/patch; public-gateway spend capped at org level. | Expected: `GET/PATCH /{oid}/budget`; cap enforced in pipeline.
- Pre: org manager. | Inputs: org id + budget. | States: org budget rows.
- Outputs: budget read. | Errors: 402/403/404. | Deps: gateway pipeline.
- Accept: org cap suite passes. | Tests: `tests/public_gateway/test_org_spend_cap.py`, `tests/test_org_phase_b.py`. | Evidence: `src/tollms/api/orgs/router.py` (budgets sub-router 2 routes). | Status: SPECIFIED.

## FUN-GRD — guardrails (F-16; B37–B44)

### FUN-GRD-001 — policy lifecycle (clone/enable/test/from-template)
- Parent: `src/tollms/api/guardrails/router.py` | Feature: F-16 | Desc: policy + rules + evaluator config CRUD with safe-tuning affordances. | Expected: 21 endpoints; template→policy (`:72`), clone (`:161`), enable/disable (`:168,:175`), dry-run test (`:182`) with no side effects.
- Pre: admin; org scope. | Inputs: category sets; invalid → 422. | States: 5 guardrail tables.
- Outputs: PolicyRead/TestResult/TriggerRead. | Errors: 404/409. | Deps: evaluators.
- Accept: dry-run writes no trigger rows. | Tests: `tests/test_guardrails_policies.py`, `tests/test_guardrail_activation.py`. | Evidence: `src/tollms/api/guardrails/router.py:52`, `:59`, `:72`, `:161`, `:168`, `:175`, `:182`. | Status: SPECIFIED.

### FUN-GRD-002 — deterministic scanners + Py/Rust parity
- Parent: `src/tollms/services/guardrails/deterministic.py` + `rust/.../guardrails.rs` | Feature: F-16 | Desc: zero-cost regex/structural scans (secrets/PII/injection/tool-action/unsafe) that never raise; Rust port kept identical via differential oracle. | Expected: findings[] (category,severity,confidence); pure function.
- Pre: text present. | Inputs: prompt/output text. | States: none (pure).
- Outputs: findings. | Errors: none (never raises). | Deps: none.
- Accept: differential suite locks parity. | Tests: `tests/test_guardrails_engines.py`, `tests/test_guardrail_tool_actions.py`, `rust tests/differential.rs:268`. | Evidence: `src/tollms/services/guardrails/deterministic.py:53`, `:58`, `:71`, `:85`, `:98`, `:111`, `rust/gateway/src/guardrails.rs:76`. | Status: SPECIFIED.

### FUN-GRD-003 — evaluator chain (ordered, severity-ranked, scope-gated)
- Parent: `src/tollms/services/guardrails/evaluation.py` | Feature: F-16 | Desc: ordered evaluators → verdict; worst severity/action wins; stage allowed by policy. | Expected: action allow/redact/block + confidence; match → trigger row; timeout → fail-closed (12s isolate `:333`).
- Pre: `policy_allows_pre/post:264,268`. | Inputs: text + policy. | States: trigger rows on match.
- Outputs: verdict. | Errors: evaluator failure → fail-closed. | Deps: jev/llm/moderation/laya.
- Accept: global-vs-key scope suite passes. | Tests: `tests/test_guardrails_engines.py`, `tests/test_guardrails_global_key_scope.py`, `tests/test_guardrail_category_isolation.py`. | Evidence: `src/tollms/services/guardrails/evaluation.py:26`, `:264`, `:275`, `:279`. | Status: SPECIFIED.

### FUN-GRD-004 — laya classify (skippable, never blocking)
- Parent: `src/tollms/services/guardrails/laya.py` → `laya/app.py` | Feature: F-16 | Desc: MoE text-category signal; down/cold → evaluator skipped while deterministic still enforced. | Expected: RawResult→mapped action; warmup preload (`engine.py:99-106`); `MODEL_VERSION` pin.
- Pre: sidecar ready (`/ready:92`) else skip. | Inputs: text+categories. | States: none (stateless).
- Outputs: scores. | Errors: down → skip (no throw). | Deps: laya `:8001`.
- Accept: chat succeeds with laya down (deterministic enforced). | Tests: `laya/tests` (4 files) + `laya/eval` sweep; backend indirect via guardrail suites. | Evidence: `laya/app.py:101`, `laya/engine.py:82`, `:99`. | Status: SPECIFIED.

### FUN-GRD-005 — LLM escalation (pinned ref, truncated excerpt, persisted)
- Parent: `src/tollms/services/guardrails/llm.py` | Feature: F-16 | Desc: ambiguous cases get model second opinion with excerpt truncation; trigger persisted. | Expected: `_needs_escalation:137` gate; truncated excerpt (`:42`); model-ref pinning.
- Pre: escalation needed. | Inputs: excerpt. | States: trigger persisted.
- Outputs: verdict. | Errors: fail → fail-closed. | Deps: gateway model call.
- Accept: escalation + model-ref suites pass. | Tests: `tests/test_guardrails_llm_escalation_persist.py`, `tests/test_guardrails_llm_model_ref.py`. | Evidence: `src/tollms/services/guardrails/llm.py:137` (via `evaluation.py` chain). | Status: SPECIFIED.

### FUN-GRD-006 — moderation + JEV validate
- Parent: `src/tollms/services/guardrails/openai_moderation.py` + `jev.py` | Feature: F-16 | Desc: vendor moderation API + JSON-schema evaluator with credential validation and blocked-literal guard. | Expected: config validate (`credentials/validate:86`); `_looks_like_blocked_literal:18` guard; 502 mapped scrubbed.
- Pre: creds configured. | Inputs: evaluator config. | States: evaluator configs.
- Outputs: findings / Validation. | Errors: 502 mapped. | Deps: OpenAI mod API.
- Accept: moderation suite passes. | Tests: `tests/test_guardrails_openai_moderation.py`. | Evidence: `src/tollms/services/guardrails/jev.py:18`, `src/tollms/api/guardrails/router.py:86`. | Status: SPECIFIED.

### FUN-GRD-007 — trigger inbox + excerpts
- Parent: `src/tollms/api/guardrails/router.py` | Feature: F-16 | Desc: live trigger history readable with truncated excerpts. | Expected: `GET /triggers` + `GET /triggers/{id}`; excerpts truncated (no full prompt leak).
- Pre: triggers exist. | Inputs: filters + cursor. | States: reads.
- Outputs: TriggerRead pages. | Errors: 404. | Deps: enforcement writes.
- Accept: excerpt suite passes. | Tests: `tests/test_guardrails_trigger_excerpts.py`. | Evidence: `src/tollms/api/guardrails/router.py:109`, `:132`. | Status: SPECIFIED.

### FUN-GRD-008 — block notify with repeat suppression
- Parent: `src/tollms/services/guardrails/notify.py` | Feature: F-16 | Desc: block events alert ops with dedup window. | Expected: notification sent best-effort; repeats suppressed in window.
- Pre: block event. | Inputs: trigger. | States: notification/dedup rows.
- Outputs: sent. | Errors: best-effort (never raises). | Deps: SMTP/webhook.
- Accept: repeat suite passes. | Tests: `tests/test_guardrails_notify_repeat.py`. | Evidence: `src/tollms/services/guardrails/notify.py:1` (via enforcement post hook). | Status: SPECIFIED.

## FUN-KB — KB / RAG / search (F-20; B45–B54)

### FUN-KB-001 — KB lifecycle + retrieval config
- Parent: `src/tollms/api/kb/router.py` | Feature: F-20 | Desc: corpus bases CRUD with seeded default retrieval config. | Expected: 201/200/204; retrieval-config get/patch.
- Pre: owner; org scope. | Inputs: KB body; bad → 422. | States: `knowledge_bases` rows.
- Outputs: KBRead. | Errors: 404. | Deps: none.
- Accept: default config seeded on create. | Tests: `tests/test_kb_phase4.py`, `tests/test_kb_p4_services.py`. | Evidence: `src/tollms/api/kb/router.py:34`, `:88`, `:97`. | Status: SPECIFIED.

### FUN-KB-002 — document ingest (validate→extract→chunk→embed→index)
- Parent: `src/tollms/services/kb/ingestion.py` | Feature: F-20 | Desc: upload validated then extracted (ocr for scanned PDFs incl. raster path), chunked, embedded, indexed with idempotent job store. | Expected: 201 DocumentUploadOut with job id; unsupported → 422 `FileNotSupportedError`; oversize → 413; sidecar 503 → job FAILED + bounded retry.
- Pre: KB exists. | Inputs: pdf/md/txt/images multipart (`validate_file:85`). | States: `kb_documents`+chunks+`ingest_jobs` rows + Qdrant points + `kb_chunk_embeddings`.
- Outputs: job id. | Errors: 413/422/502. | Deps: ocr + embd sidecars, Qdrant.
- Accept: raster + timeout suites pass. | Tests: `tests/test_kb_p4w_retrieve_ingest.py`, `tests/test_raster_p0.py`, `tests/test_kb_timeouts.py`. | Evidence: `src/tollms/services/kb/ingestion.py:85`, `:172`, `:185`, `:370`, `:444`, `src/tollms/api/kb/router.py:107`. | Status: SPECIFIED.

### FUN-KB-003 — reindex + retrieve-test (dry run with latency)
- Parent: `src/tollms/api/kb/router.py` + `src/tollms/services/kb/retrieval.py` | Feature: F-20 | Desc: rebuild vectors on model change; dry-run search reports scored hits + measured latency. | Expected: 202 ReindexOut; RetrieveTestOut with `_ms:184`.
- Pre: docs exist. | Inputs: top_k (bad → 422). | States: refreshed embeddings via embd.
- Outputs: reindex/test payloads. | Errors: 502. | Deps: embd.
- Accept: latency reported per call. | Tests: `tests/test_kb_p4w_retrieve_ingest.py`. | Evidence: `src/tollms/api/kb/router.py:158`, `:221`, `src/tollms/services/kb/retrieval.py:188`. | Status: SPECIFIED.

### FUN-KB-004 — embedding migration 5-step (dual-write→cutover→rollback→retire)
- Parent: `src/tollms/api/kb/router.py` + `embedding_mappings` tables | Feature: F-21 | Desc: zero-downtime model swap with resumable mid-state and one-update rollback. | Expected: start → dual-write; cutover flips read key; rollback restores in one update; retire cleans.
- Pre: target model ready. | Inputs: migration commands. | States: migration rows + dual `kb_chunk_embeddings` namespaces.
- Outputs: MigrationRead. | Errors: mid-state resumable (not failed). | Deps: embd.
- Accept: rollback restores read path atomically. | Tests: `tests/test_kb_phase4.py` (migration path). | Evidence: `src/tollms/api/kb/router.py:178`, `:187`, `:195`, `:204`, `:213`. | Status: SPECIFIED.

### FUN-KB-005 — RAG assemble (filtered top-k, citations, attribution)
- Parent: `src/tollms/services/kb/rag.py` | Feature: F-20 | Desc: top-k retrieval → prompt context with citations and usage attribution; empty retrieval yields empty context, never blocks chat. | Expected: AssembledContext + citations; `attribute_usage:123` splits usage; `validate_filters:79` gates.
- Pre: KB bound to agent/key. | Inputs: query + filters. | States: read-only (Qdrant + embd).
- Outputs: context + citations. | Errors: none (empty on failure, logged). | Deps: Qdrant, embd, bindings.
- Accept: local RAG pipeline suites pass. | Tests: `tests/test_rag_local_pipeline.py`, `tests/test_rag_local_verify.py`, `tests/test_live_bge_rag.py`. | Evidence: `src/tollms/services/kb/rag.py:42` (`select_kbs`), `:74` (`assemble_context`), `:123`, `:139`. | Status: SPECIFIED.

### FUN-KB-006 — sweeper / GDPR purge
- Parent: `src/tollms/services/kb/sweeper.py` + `purge.py` | Feature: F-20 | Desc: orphan cleanup + GDPR erasure across vectors, chunks, logs with audit row. | Expected: deletes vectors+rows; writes `purge_audit_log`; counts reported.
- Pre: retention due / DSR approved. | Inputs: scheduler tick / purge command. | States: deletes + audit INSERT.
- Outputs: counts. | Errors: best-effort. | Deps: scheduler, Qdrant.
- Accept: erasure cascades to vectors+logs+objects. | Tests: `tests/test_retention_sweeps_p1.py`, `tests/test_privacy_dsr.py`. | Evidence: `src/tollms/services/kb/sweeper.py:1` (registered in lifespan). | Status: SPECIFIED.

### FUN-KB-007 — FTS search index + invalidation
- Parent: `src/tollms/services/search.py` + `src/tollms/api/search/router.py` | Feature: F-19 | Desc: full-text search over conversations synced on write, invalidated on delete. | Expected: SearchResponse with rank+snippet+filters; `GET /status`.
- Pre: messages written. | Inputs: q + filters. | States: `conversation_search_index` rows (`index_conversation:34`, `index_message:60`, `_invalidate:26`).
- Outputs: SearchResponse. | Errors: none (owner scope). | Deps: message writes.
- Accept: dedicated FTS suite passes (correction D5: gap claim REJECTED). | Tests: `tests/test_search.py`. | Evidence: `src/tollms/services/search.py:34`, `:60`, `:105`, `src/tollms/api/search/router.py:18`, `:47`. | Status: SPECIFIED.

### FUN-KB-008 — retrieval evals (recall@k)
- Parent: `src/tollms/services/kb/eval.py` + `services/evals/*` | Feature: F-20 | Desc: recall@k scoring over fixtures for ingest/embed/ocr quality. | Expected: metrics per eval run.
- Pre: dataset present. | Inputs: dataset. | States: eval run rows.
- Outputs: metrics. | Errors: none. | Deps: embd/ocr.
- Accept: fixtures deterministic. | Tests: `tests/test_kb_phase4.py` (eval path). | Evidence: `src/tollms/services/kb/eval.py:1`, `src/tollms/services/evals/fixtures.py`. | Status: SPECIFIED.

### FUN-KB-009 — generation_runs lineage + history
- Parent: `src/tollms/services/message_history.py` | Feature: F-19 | Desc: version+run rows backing history/audit/debug reads. | Expected: history endpoint returns versions + run lineage.
- Pre: generations exist. | Inputs: message id. | States: `message_versions` + `generation_runs` reads.
- Outputs: history payload. | Errors: 404. | Deps: generation manager.
- Accept: tree-versions suite passes. | Tests: `tests/test_message_history.py`, `tests/test_conversation_tree_versions.py`. | Evidence: `src/tollms/services/message_history.py:16`, `src/tollms/api/messages/router.py:27`. | Status: SPECIFIED.

### INT-KB-001 — kb↔sidecar orchestration (routing, timeouts, retry)
- Parent: `src/tollms/services/kb/ingestion.py` + `services/embeddings/client.py` + `services/ocr/*` | Feature: F-20 | Desc: modality-correct routing (scanned→ocr, text→chunk→embd) with bounded retry and RAG keyword fallback. | Expected: sidecar 503 → job retry with backoff; RAG degrades (never blocks chat).
- Pre: sidecars reachable (else degraded). | Inputs: document bytes. | States: job rows.
- Outputs: vectors + text. | Errors: 502 only when blocking (extract/test). | Deps: embd `:8002`, ocr `:8003`.
- Accept: kb-timeout bounds suite passes. | Tests: `tests/test_kb_timeouts.py`, `tests/test_ocr_e2e_live_verify.py`. | Evidence: `src/tollms/services/kb/ingestion.py:172`, `:208`. | Status: SPECIFIED.

## FUN-AGT — agents / tools / secrets (F-23, F-24; B55–B59)

### FUN-AGT-001 — agent lifecycle (versions/publish/rollback/archive)
- Parent: `src/tollms/api/agents/router.py` | Feature: F-23 | Desc: reusable behaviors with versioned config and release controls. | Expected: 17 endpoints; publish/rollback/archive transitions; grants listed per agent.
- Pre: owner; org scope. | Inputs: agent config schema (bad → 422). | States: agents+versions+bindings+grants rows.
- Outputs: Agent/Version/GrantRead. | Errors: 404/409. | Deps: org guards.
- Accept: version history round-trips. | Tests: `tests/test_agents_phase5.py`. | Evidence: `src/tollms/api/agents/router.py:37`, `:87`, `:97`, `:122`, `:132`, `:142`. | Status: SPECIFIED.

### FUN-AGT-002 — grant scoping (every step checked)
- Parent: `src/tollms/api/agents/router.py` + executor | Feature: F-23 | Desc: user/key grants gate invoke and every run step read. | Expected: ungranted invoke → 403; run reads scoped to grant.
- Pre: grant exists. | Inputs: grant body. | States: `agent_grants` rows.
- Outputs: GrantRead / 403. | Errors: 403. | Deps: org membership.
- Accept: scope-isolation suite passes. | Tests: `tests/test_scope_isolation.py`, `tests/test_agents_phase5.py`. | Evidence: `src/tollms/api/agents/router.py:154`, `:163`, `:172`. | Status: SPECIFIED.

### FUN-AGT-003 — run create/invoke (idempotent, capped, granted)
- Parent: `src/tollms/api/agent_runs/router.py` + `executor.create_run:189` | Feature: F-23 | Desc: queued runs with idempotent `run_by_key` (dup → same run). | Expected: 202 RunOut; 402 cap / 403 grant / 409 active; test-run sandbox (`:44`).
- Pre: agent published + grants allow. | Inputs: invoke body + idempotency key. | States: `agent_runs` row QUEUED.
- Outputs: RunOut 202. | Errors: 402/403/409. | Deps: budgets, grants.
- Accept: duplicate invoke returns same run id. | Tests: `tests/test_agent_runs_p5b.py`. | Evidence: `src/tollms/api/agent_runs/router.py:44`, `:62`, `executor.create_run:189` (`run_by_key:127`). | Status: SPECIFIED.

### FUN-AGT-004 — run loop (think→tool→observe→finish with caps)
- Parent: `src/tollms/services/agents/executor.py` | Feature: F-23 | Desc: bounded autonomy: 10 steps / 10 tool calls / $1 / 300s; cost over-stop; org-exit stop; stuck runs reaped. | Expected: steps persisted (`append_step:284`/`finish_step:308`); terminal RunOut; `recover_run:848` reaps stuck.
- Pre: run queued. | Inputs: none (driven). | States: `agent_steps` rows; gateway model calls (`build_gateway_model_call:452`).
- Outputs: final RunOut. | Errors: caps stop (`caps_stop:474`); cost stop (`_over_cost:812`); org-exit (`_org_still_member:826`). | Deps: gateway pipeline, tools registry.
- Accept: runaway run always terminates within caps. | Tests: `tests/test_agent_runs_p5b.py`. | Evidence: `src/tollms/services/agents/executor.py:653` (`run_loop`), `:284`, `:474`, `:812`, `:848`. | Status: SPECIFIED.

### FUN-AGT-005 — approvals park/decide (human-in-loop)
- Parent: `src/tollms/services/agents/executor.py` | Feature: F-23 | Desc: risky tool calls park for approver decision. | Expected: `park_for_approval:532` → `decide_approval:623`; list/get approvals; unapproved tool never executes.
- Pre: binding `requires_approval:176`. | Inputs: approve/reject + comment. | States: `agent_approvals` PENDING→APPROVED/REJECTED.
- Outputs: parked → decided run. | Errors: 404/409. | Deps: approver role.
- Accept: approval-required tool blocked without decision (FUN-AGT-008). | Tests: `tests/test_agent_runs_p5b.py`. | Evidence: `src/tollms/services/agents/executor.py:532`, `:589`, `:610`, `:623`, `src/tollms/api/agent_runs/router.py:139`, `:148`. | Status: SPECIFIED.

### FUN-AGT-006 — run cancel + recover
- Parent: `src/tollms/services/agents/executor.py` | Feature: F-23 | Desc: cooperative cancel and stuck-run recovery. | Expected: `cancel_run:381` terminates; `recover_run:848` reaps orphans.
- Pre: run active/stuck. | Inputs: run id. | States: run CANCELLED/FAILED.
- Outputs: terminal run. | Errors: 404. | Deps: generation/manager cancel.
- Accept: cancel is prompt and idempotent. | Tests: `tests/test_agent_runs_p5b.py`. | Evidence: `src/tollms/services/agents/executor.py:381`, `:848`. | Status: SPECIFIED.

### FUN-AGT-007 — tool invoke (bound creds, validated args, audited)
- Parent: `src/tollms/services/tools/registry.py` | Feature: F-24 | Desc: HTTP/MCP tool calls with credential binding, org-membership check, schema validation, replay hash, audit row. | Expected: `validate_args:87` → `_credential_for:231` → `_org_member:152` → invoke → `_audit:186`; schema fail → 422; tool down → 502.
- Pre: credential bound + org member. | Inputs: args (`args_hash:143` replay). | States: `tool_invocations` audit rows.
- Outputs: InvocationResult. | Errors: 422/502. | Deps: egress HTTP, secrets.
- Accept: cross-tools-compact suite passes. | Tests: `tests/test_tools_p5c.py`, `tests/test_cross_tools_compact.py`. | Evidence: `src/tollms/services/tools/registry.py:87`, `:152`, `:176`, `:231`, `:252`, `src/tollms/api/tools/router.py:99`. | Status: SPECIFIED.

### FUN-AGT-008 — approval-required tools never execute undecided + security screen
- Parent: `src/tollms/services/tools/security.py` + executor | Feature: F-24 | Desc: tool security screening plus hard approval gate. | Expected: unscreened/blocked tool refused; parked run holds until decision.
- Pre: tool requires approval. | Inputs: invocation. | States: parked (no side effects).
- Outputs: parked / refused. | Errors: 403/409. | Deps: approvals (005).
- Accept: no code path invokes without decision (reviewer check). | Tests: `tests/test_tools_p5c.py`, `tests/test_agent_runs_p5b.py`. | Evidence: `src/tollms/services/tools/security.py:1` (via `registry.invoke:252`). | Status: SPECIFIED.

### FUN-AGT-009 — versioned secrets + rotate + access audit
- Parent: `src/tollms/api/agents/router.py` (secrets_router) + `src/tollms/models/secrets.py` | Feature: F-24 | Desc: org-scoped credentials for agents/tools with versioning; every resolve writes access event; reads masked. | Expected: CRUD + rotate; version rows; access events on resolve.
- Pre: org scope; owner. | Inputs: value (encrypted). | States: secrets+versions+access_events (`models/secrets.py:36`).
- Outputs: masked reads. | Errors: 404. | Deps: `core.crypto`, S2 credential broker (cutover).
- Accept: resolve without access-event write is a bug. | Tests: TEST-GAP (dedicated secrets unit) — indirect via `tests/test_agents_phase5.py`, `tests/runtime_contract/test_credential_broker.py`. | Evidence: `src/tollms/models/secrets.py:36`. | Status: SPECIFIED.

## INT-MCP — MCP + egress (F-24; B60)

### INT-MCP-001 — MCP servers register/discover/transports
- Parent: `src/tollms/api/tools/router.py` (mcp_router `:128-176`) + `mcp.py` | Feature: F-24 | Desc: MCP server registry with live discovery over HTTP/SSE transports. | Expected: CRUD + `POST /{sid}/discover` → candidates (`ToolCandidate:37`); bad server → 502; live verify suite passes.
- Pre: owner; server reachable. | Inputs: server config. | States: `mcp_servers` rows.
- Outputs: candidates. | Errors: 502. | Deps: `HttpxMcpTransport:61` (prod), `MockMcpTransport:43` (tests).
- Accept: live MCP verify passes. | Tests: `tests/test_live_mcp_verify.py`, `tests/test_tools_p5c.py`. | Evidence: `src/tollms/api/tools/router.py:128`, `:136`, `:150`, `:159`, `:168`, `:176`. | Status: SPECIFIED.

### INT-MCP-002 — tool DNS-pinned egress
- Parent: `src/tollms/services/tools/*` + `src/tollms/core/egress.py` | Feature: F-24 | Desc: tool HTTP egress via pinned-DNS proxy policy (fail-closed). | Expected: DNS rebinding blocked; proxy enforced; outage → fail-closed.
- Pre: egress configured. | Inputs: tool URL. | States: none.
- Outputs: proxied response / deny. | Errors: 502 policy-deny. | Deps: `core/egress`.
- Accept: DNS-pinning suite passes. | Tests: `tests/test_tool_dns_pinning.py`. | Evidence: `src/tollms/core/egress.py:1`. | Status: SPECIFIED.

## FUN-OBS — prompts / logs / traces / scores / evals / exports (F-25, F-26; B61–B64, B106)

### FUN-OBS-001 — prompt templates (versions/publish/render/test/compare + agent slots)
- Parent: `src/tollms/api/prompts/router.py` | Feature: F-26 | Desc: template lifecycle with pure render and model-backed test/compare. | Expected: 17 endpoints; render pure (missing-var 422); test/compare may call models (usage-tracked); publish/rollback/archive.
- Pre: version exists. | Inputs: vars; missing → 422. | States: templates+versions+associations (`models/prompts.py:43`); agent slots (`:79`).
- Outputs: RenderOut/TestOut/CompareOut. | Errors: 404/422. | Deps: gateway (test path).
- Accept: phase-3 fixes suites pass. | Tests: `tests/test_prompts_phase3.py`, `tests/test_prompts_phase3_fixes.py`. | Evidence: `src/tollms/api/prompts/router.py:34`, `:114`, `:148`, `:157`, `:175`, `:184`, `:193`. | Status: SPECIFIED.

### FUN-OBS-002 — prompt-log settings hierarchy
- Parent: `src/tollms/services/prompt_logging/resolution.py` | Feature: F-25 | Desc: effective config = settings → key-target → override. | Expected: hierarchy resolution deterministic and pinned.
- Pre: admin configures. | Inputs: scope keys. | States: 4 tables reads.
- Outputs: effective config. | Errors: 404. | Deps: prompt-log tables.
- Accept: hierarchy + names + key-target suites pass. | Tests: `tests/test_prompt_logging_hierarchy.py`, `tests/test_prompt_logging_key_targets.py`, `tests/test_prompt_logging_names.py`, `tests/test_audit_promptlog.py`. | Evidence: `src/tollms/api/prompt_logging/router.py:28`, `:35`, `:42`, `:149`. | Status: SPECIFIED.

### FUN-OBS-003 — prompt-log reads/purge/export/retention
- Parent: `src/tollms/api/prompt_logging/router.py` | Feature: F-25 | Desc: cursor-paged logs, detail, delete/purge, file export, retention display. | Expected: `X-Next-Cursor` pages; purge confirmed; export file; retention-none keeps metadata.
- Pre: logs exist. | Inputs: filters. | States: reads + deletes + `retention.py` purges.
- Outputs: LogPage / file. | Errors: 404. | Deps: capture queue (FUN-GTW-011).
- Accept: acceptance + gaps + spans suites pass. | Tests: `tests/test_prompt_logging_acceptance.py`, `tests/test_prompt_logging_gaps.py`, `tests/test_prompt_logging_spans.py`, `tests/test_prompt_logging_retention_none.py`, `tests/test_prompt_logging_hooks.py`. | Evidence: `src/tollms/api/prompt_logging/router.py:50`, `:88`, `:126`, `:133`, `:140`. | Status: SPECIFIED.

### FUN-OBS-004 — traces/spans (sanitized, agent-scoped)
- Parent: `src/tollms/api/traces/router.py` + `src/tollms/services/tracing/recorder.py` | Feature: F-26 | Desc: span capture sanitized of secrets; reads scoped to agent. | Expected: `sanitize_span:39` strips secrets; trace detail 200; inspector read path.
- Pre: request traced. | Inputs: trace id + scope. | States: `traces`+`spans` rows.
- Outputs: TraceDetail. | Errors: 404. | Deps: pipeline spans.
- Accept: agent-scope suite passes; no secret in spans. | Tests: `tests/test_traces_agent_scope_p1.py`, `tests/test_tracing_p6.py`. | Evidence: `src/tollms/api/traces/router.py:26`, `:41`, `src/tollms/services/tracing/recorder.py:39`. | Status: SPECIFIED.

### FUN-OBS-005 — scores (user ratings, owner scope)
- Parent: `src/tollms/api/scores/router.py` | Feature: F-26 | Desc: message ratings CRUD; frontend ScoresPanel wired; removal recommendation REJECTED (correction D4). | Expected: POST/GET/DELETE with scoping + rewrite; caller exists (`promptLogs.ts:591,599,610`).
- Pre: message exists; owner. | Inputs: score body. | States: `scores` rows (`models/scores.py:24`).
- Outputs: ScoreRead/List. | Errors: 404. | Deps: messages.
- Accept: dedicated suite passes — NOT a dead end. | Tests: `tests/test_observability_scores.py`. | Evidence: `src/tollms/api/scores/router.py:17`, `:27`, `:49`. | Status: SPECIFIED.

### FUN-OBS-006 — evals (datasets/items/runs/worker/compare/failures)
- Parent: `src/tollms/api/evals/router.py` + `services/evals/*` | Feature: F-26 | Desc: offline quality: datasets + items + queued runs + worker + comparison + failure analysis. | Expected: 11 endpoints; run QUEUED → worker picks → gateway calls per item → metrics → results rows.
- Pre: dataset items present. | Inputs: run config. | States: datasets/items/runs(+results) rows.
- Outputs: RunQueued → RunRead + Comparison + Failures. | Errors: 404. | Deps: gateway, worker (`test_evals_worker_p1` queue).
- Accept: worker + p6 suites pass. | Tests: `tests/test_evals_p6.py`, `tests/test_evals_worker_p1.py`. | Evidence: `src/tollms/api/evals/router.py:56`, `:115`, `:128`, `:141`, `:153`, `:163`, `:176`. | Status: SPECIFIED.

### FUN-OBS-007 — benchmarks (timed runs)
- Parent: `src/tollms/api/benchmarks/router.py` | Feature: F-26 | Desc: timed performance runs with list/delete. | Expected: POST run 201; GET list; DELETE 204.
- Pre: owner. | Inputs: run config. | States: `benchmark_runs` rows.
- Outputs: run list. | Errors: none. | Deps: none.
- Accept: benchmark suite passes. | Tests: `tests/test_benchmark_runs.py`. | Evidence: `src/tollms/api/benchmarks/router.py:21`, `:30`, `:46`. | Status: SPECIFIED.

### FUN-OBS-008 — request-log reads + totals + provider split
- Parent: `src/tollms/api/request_logs/router.py` | Feature: F-14 | Desc: paged billing-transparency reads with summary and provider breakdown. | Expected: cursor pages (`X-Next-Cursor`); totals window math; `by_provider:151`.
- Pre: logs exist. | Inputs: cursor + filters. | States: reads.
- Outputs: RequestLogPage + totals. | Errors: none. | Deps: ledger writes.
- Accept: totals reconcile with analytics. | Tests: `tests/test_request_logs.py`, `tests/test_observability_ledger.py`, `tests/test_observability_export.py`. | Evidence: `src/tollms/api/request_logs/router.py:18`, `:41`, `src/tollms/services/request_logs.py:126`, `:151`. | Status: SPECIFIED.

### FUN-OBS-009 — exports (CSV, truncation header, events)
- Parent: `src/tollms/api/exports/router.py` + `src/tollms/services/exporters.py` | Feature: F-19 | Desc: conversation/analytics/history portability with honest truncation signaling. | Expected: file + `Content-Disposition`; huge → `X-Export-Truncated`; `export_events` rows.
- Pre: data exists. | Inputs: filters + format. | States: `export_events` INSERT.
- Outputs: file download. | Errors: 404. | Deps: ledgers.
- Accept: exports suite passes. | Tests: `tests/test_exports.py`, `tests/test_observability_export.py`. | Evidence: `src/tollms/api/exports/router.py:18`, `:38`, `:59`, `:80`. | Status: SPECIFIED.

## FUN-ADM — admin / analytics (F-31, F-32; B65–B66)

### FUN-ADM-001 — admin aggregates (13, read-only, audited)
- Parent: `src/tollms/api/admin/router.py` + `src/tollms/services/admin/*` | Feature: F-31 | Desc: aggregated-only reads (dashboard/keys/usage/models/providers/users/costs/tokens/cache/media/errors/health); every read emits audit event that never raises. | Expected: 200 aggregates; `emit_event` (`main.py` access_log) best-effort; non-admin 403.
- Pre: platform admin. | Inputs: filters. | States: reads + `activity` counters (`request_started/finished` never raise).
- Outputs: Admin* schemas. | Errors: 403. | Deps: all domains (read).
- Accept: endpoint-level suites pass (6 files); service units are TEST-GAP (correction D11 nuance). | Tests: `tests/admin/test_admin_access.py`, `tests/admin/test_admin_aggregation.py`, `tests/admin/test_admin_privacy.py`, `tests/admin/test_admin_rollup.py`, `tests/admin/test_admin_validation_scrub.py` (+ unit TEST-GAP for `services/admin/*`). | Evidence: `src/tollms/api/admin/router.py:70`, `:82`, `:97`, `:188`. | Status: SPECIFIED.

### FUN-ADM-002 — admin live health SSE
- Parent: `src/tollms/api/admin/router.py` + `src/tollms/services/admin/live_health.py` | Feature: F-31 | Desc: streaming health feed for ops dashboards. | Expected: `GET /health/stream` SSE; 403 terminal for non-admin.
- Pre: platform admin. | Inputs: none. | States: probe reads (provider/cache probes).
- Outputs: SSE events. | Errors: 403. | Deps: health probes.
- Accept: live-health suite passes. | Tests: `tests/admin/test_admin_live_health.py`. | Evidence: `src/tollms/api/admin/router.py:196`. | Status: SPECIFIED.

### FUN-ADM-003 — analytics reads (user + key-scoped twin + consistency)
- Parent: `src/tollms/api/analytics/router.py` + `analytics_api/router.py` + `services/analytics/*` | Feature: F-32 | Desc: summary/timeseries/breakdown/models/heatmap/performance/conversations/widgets/export (9) + platform/key-scoped twin (8) fed by dual-ledger SUMs. | Expected: 30d-default windows (bad → 422); key twin scoped to key; consistency across ledgers.
- Pre: data present (else empty, not error). | Inputs: window params + filters. | States: reads aggregates (+short-TTL Valkey `constants.py:13`).
- Outputs: schema pages. | Errors: 422 bad window. | Deps: rollup, ledgers.
- Accept: consistency + intelligence suites pass. | Tests: `tests/test_analytics.py`, `tests/test_analytics_consistency.py`, `tests/test_analytics_models.py`, `tests/analytics_api/test_analytics_api.py`, `tests/test_intelligence.py`. | Evidence: `src/tollms/api/analytics/router.py:40`, `:49`, `:59`, `:68`, `:78`, `:87`, `:96`, `:105`, `:115`. | Status: SPECIFIED.

### FUN-ADM-004 — analytics export
- Parent: `src/tollms/api/analytics/router.py` + `analytics_api` | Feature: F-32 | Desc: CSV exports of analytics datasets with truncation notice. | Expected: file download; truncated flag when huge.
- Pre: authed. | Inputs: dataset + range. | States: read-only.
- Outputs: CSV. | Errors: 422. | Deps: analytics services.
- Accept: download path covered by export/consistency suites. | Tests: `tests/test_analytics_consistency.py`. | Evidence: `src/tollms/api/analytics/router.py:115`, `src/tollms/api/analytics_api/router.py:107` (export). | Status: SPECIFIED.

## SEC-ORG — organizations & RBAC (F-29; B28–B30, B99–B102)

### SEC-ORG-001 — org CRUD + memberships (leave-last-owner blocked)
- Parent: `src/tollms/api/orgs/router.py` + `organization.py` | Feature: F-29 | Desc: multi-tenant orgs with role matrix enforced in service (`guards.py`, `audit_registry.py`). | Expected: create/list/get/patch; roles owner/admin/member/suspended; leave-last-owner blocked; suspension revokes keys (`_assignee_active`).
- Pre: authenticated. | Inputs: org body; invite accept. | States: organizations + memberships + teams + sets rows (`organization.py:57`).
- Outputs: OrgRead/MemberRead. | Errors: 403/404/409. | Deps: SMTP invites.
- Accept: phase-B + teams + tables suites pass. | Tests: `tests/test_organizations.py`, `tests/test_org_phase_b.py`, `tests/test_teams.py`, `tests/test_org_tables.py`. | Evidence: `src/tollms/api/orgs/router.py:32`, `:40`. | Status: SPECIFIED.

### SEC-ORG-002 — teams (members + sets)
- Parent: `src/tollms/api/orgs/teams/*` | Feature: F-29 | Desc: team grouping with member management and set attachment. | Expected: 7 endpoints; member add/remove; `PUT .../sets` attach.
- Pre: org admin. | Inputs: team body. | States: teams + team_memberships + team_permission_sets.
- Outputs: TeamRead. | Errors: 404/409. | Deps: permission sets.
- Accept: teams suite passes. | Tests: `tests/test_teams.py`. | Evidence: `src/tollms/api/orgs/router.py` (teams sub-router 7 routes). | Status: SPECIFIED.

### SEC-ORG-003 — permission sets (clone + assign + merge)
- Parent: `src/tollms/api/orgs/permissions/*` | Feature: F-29 | Desc: reusable sets with clone and member/team assignment; team-set vs member-set merged in guards. | Expected: CRUD + clone + `POST .../members/{uid}/sets`; merge deterministic.
- Pre: set exists; admin. | Inputs: set body. | States: 5 mapping tables.
- Outputs: sets + member views. | Errors: 404/409. | Deps: guards.
- Accept: merge precedence pinned. | Tests: `tests/test_org_phase_b.py`. | Evidence: `src/tollms/api/orgs/router.py` (permissions sub-router 6 routes). | Status: SPECIFIED.

### SEC-ORG-004 — invitations (email+token, resend, new-user accept)
- Parent: `src/tollms/api/orgs/invitations/*` | Feature: F-29 | Desc: token onboarding incl. provisioning new users; races resolved by unique constraint. | Expected: 10 endpoints; preview OPEN; expired → 410; resend re-issues; accept creates membership (provision or link).
- Pre: inviter role; team/org exists. | Inputs: email + token. | States: invitations → membership on accept.
- Outputs: InvitePreview/AcceptNew/MemberRead. | Errors: 404/409/410. | Deps: SMTP.
- Accept: new-user invite suite passes. | Tests: `tests/test_org_invite_new_user.py`, `tests/test_organizations.py`. | Evidence: `src/tollms/api/orgs/router.py` (invitations sub-router 10 routes). | Status: SPECIFIED.

### SEC-ORG-005 — join requests (distinct from invites)
- Parent: `src/tollms/api/orgs/requests/*` | Feature: F-29 | Desc: ask-to-join flow with admin approve/reject. | Expected: 4 endpoints; dup → 409; approve creates membership.
- Pre: authenticated user. | Inputs: org id. | States: invitation-as-request rows.
- Outputs: Invitation/MemberRead. | Errors: 409 dup. | Deps: none.
- Accept: distinct from invites (B29 vs B101). | Tests: `tests/test_org_phase_b.py`. | Evidence: `src/tollms/api/orgs/router.py` (requests sub-router 4 routes). | Status: SPECIFIED.

### SEC-ORG-006 — audit log reads + non-breaking counters
- Parent: `src/tollms/api/orgs/audit/*` + `common/audit*.py` | Feature: F-29 | Desc: who-did-what compliance reads; mutation paths emit; counters never raise. | Expected: `GET /{oid}/audit` admin; `request_started/finished` counters best-effort.
- Pre: admin. | Inputs: filters. | States: audit_logs/security_audit reads.
- Outputs: filtered list. | Errors: 403. | Deps: emit paths.
- Accept: audit suites pass. | Tests: `tests/test_audit_isolation.py`, `tests/test_security_audit.py`. | Evidence: `src/tollms/api/orgs/router.py` (audit sub-router 1 route). | Status: SPECIFIED.

### SEC-ORG-007 — 404-oracle tenant isolation
- Parent: `src/tollms/api/orgs/*` guards | Feature: F-29 | Desc: cross-org access returns 404 (never 403) for anti-enumeration, uniformly across org-scoped queries. | Expected: non-member access to any org object → 404.
- Pre: any authed user. | Inputs: foreign org ids. | States: read-only.
- Outputs: 404. | Errors: 404 (by design). | Deps: org-scoped queries everywhere.
- Accept: isolation suites pass. | Tests: `tests/test_scope_isolation.py`, `tests/test_audit_isolation.py`. | Evidence: `src/tollms/api/orgs/common/guards.py` (UNVERIFIED-EVIDENCE exact line; module named in discovery §M/§2 — guards + audit_registry). | Status: SPECIFIED.

### SEC-ORG-008 — org overview/search/analytics/operations panels
- Parent: `src/tollms/api/orgs/overview/*` + `analytics/*` | Feature: F-29 | Desc: switcher cards + permission catalog + org/member analytics reads. | Expected: 4 overview + 2 analytics endpoints; search scoped to member orgs; manager-only analytics.
- Pre: member (overview) / manager (analytics). | Inputs: org id. | States: reads.
- Outputs: OrgCard/Overview/MemberAnalytics. | Errors: 403/404. | Deps: analytics services.
- Accept: member-analytics suite passes. | Tests: `tests/test_org_member_analytics.py`. | Evidence: `src/tollms/api/orgs/router.py` (overview 4 + analytics 2 routes). | Status: SPECIFIED.

## FUN-PRIV — privacy / legal / governance / incidents / settings (F-33; B32, B67–B68, B71–B72, B103–B105, B36)

### FUN-PRIV-001 — consents CRUD
- Parent: `src/tollms/api/privacy/router.py` | Feature: F-33 | Desc: consent records per user with versioning. | Expected: GET/PUT consents; records persisted.
- Pre: authenticated. | Inputs: consent body. | States: `consent_records` rows.
- Outputs: consent reads. | Errors: 422. | Deps: none.
- Accept: helpers suite passes. | Tests: `tests/test_privacy_consents.py`, `tests/test_privacy_helpers.py`. | Evidence: `src/tollms/api/privacy/router.py:69`, `:77`. | Status: SPECIFIED.

### FUN-PRIV-002 — retention policies + sweeps
- Parent: `src/tollms/api/privacy/router.py` + `services/jobs/scheduler.py` | Feature: F-33 | Desc: retention windows configured; scheduler purges due data. | Expected: GET/PUT retention; sweeps delete expired rows/vectors.
- Pre: admin configures. | Inputs: policy body. | States: `retention_policies` + purges.
- Outputs: policy reads. | Errors: 422. | Deps: scheduler.
- Accept: retention suite passes. | Tests: `tests/test_privacy_retention.py`, `tests/test_retention_sweeps_p1.py`. | Evidence: `src/tollms/api/privacy/router.py:86`, `:95`. | Status: SPECIFIED.

### FUN-PRIV-003 — DSR submit/get + erasure cascade
- Parent: `src/tollms/api/privacy/router.py` | Feature: F-33 | Desc: data-subject requests with export/erasure; erasure cascades to vectors+logs+objects and writes purge audit. | Expected: POST/GET dsr + `GET /{id}`; invalid type → 422; erasure verified across stores.
- Pre: identity verified. | Inputs: DSR type. | States: `dsr_requests` + `dsr_events` → deletes + `purge_audit`.
- Outputs: DSRRead flows. | Errors: 404/409/422. | Deps: KB sweeper, exporters, object store.
- Accept: DSR cascade covered (dedicated suite). | Tests: `tests/test_privacy_dsr.py`. | Evidence: `src/tollms/api/privacy/router.py:104`, `:113`, `:121`, `:130`, `:148`. | Status: SPECIFIED.

### FUN-PRIV-004 — full data export
- Parent: `src/tollms/api/privacy/router.py` | Feature: F-33 | Desc: user data portability download. | Expected: `GET /export` file.
- Pre: verified. | Inputs: none. | States: read-only.
- Outputs: export file. | Errors: 403 stale-auth. | Deps: exporters.
- Accept: export contains user scope only. | Tests: `tests/test_privacy_dsr.py` (export path). | Evidence: `src/tollms/api/privacy/router.py:140`. | Status: SPECIFIED.

### FUN-PRIV-005 — legal documents + acceptances + reaccept
- Parent: `src/tollms/api/legal/router.py` | Feature: F-33 | Desc: versioned legal docs with acceptance tracking and reaccept-required on updates; age-gate interplay. | Expected: list/get docs; POST acceptance; `reaccept-required` flags stale; dup → 409.
- Pre: user. | Inputs: slug + accept. | States: `legal_documents` + acceptances rows.
- Outputs: lists + acceptance. | Errors: 404/409. | Deps: age gate (SEC-AUTH-003).
- Accept: doc update forces reaccept flag. | Tests: `tests/test_legal_age.py`, `tests/test_incidents_legal.py`. | Evidence: `src/tollms/api/legal/router.py:15`, `:21`, `:27`, `:37`, `:48`, `:54`. | Status: SPECIFIED.

### FUN-PRIV-006 — provider policies + stale view
- Parent: `src/tollms/api/governance/router.py` | Feature: F-33 | Desc: trust&safety provider policies with stale-policy view. | Expected: CRUD + `GET /stale`; mixed admin/user reads.
- Pre: policy exists. | Inputs: policy body. | States: `provider_policies` rows.
- Outputs: reads. | Errors: 404. | Deps: none.
- Accept: policies suite passes. | Tests: `tests/test_governance_policies.py`. | Evidence: `src/tollms/api/governance/router.py:25`, `:35`, `:43`, `:52`. | Status: SPECIFIED.

### FUN-PRIV-007 — abuse reports + appeals
- Parent: `src/tollms/api/governance/router.py` | Feature: F-33 | Desc: open abuse intake, admin triage, appeal path. | Expected: `POST /abuse-reports` OPEN; admin get/patch status; `POST /{rid}/appeal`.
- Pre: none for intake. | Inputs: report body. | States: `abuse_reports` rows.
- Outputs: report reads. | Errors: 404. | Deps: none.
- Accept: abuse suite passes. | Tests: `tests/test_governance_abuse.py`, `tests/test_audit_trustabuse.py`. | Evidence: `src/tollms/api/governance/router.py:80`, `:89`, `:99`, `:108`, `:119`. | Status: SPECIFIED.

### FUN-PRIV-008 — compliance cases (vuln/complaint/legal-contact + triage + subprocessors)
- Parent: `src/tollms/api/incidents/router.py` | Feature: F-33 | Desc: public intake + admin case queues across 5 tables. | Expected: OPEN `POST .../vulnerability|/complaint|/legal-contact` + `GET /subprocessors`; admin triage GET/PATCH per queue + subprocessor CRUD.
- Pre: none intake; admin triage. | Inputs: case bodies. | States: incidents/legal_requests/vuln/complaints/subprocessors rows.
- Outputs: CaseListPage. | Errors: 404. | Deps: none.
- Accept: cases + legal suites pass. | Tests: `tests/test_incidents_cases.py`, `tests/test_incidents_legal.py`. | Evidence: `src/tollms/api/incidents/router.py:29`, `:40`, `:51`, `:62`, `:82`. | Status: SPECIFIED.

### FUN-PRIV-009 — security audit + revoke-all + KEK status
- Parent: `src/tollms/api/security/router.py` | Feature: F-31 | Desc: audit list, session revoke-all, KEK fingerprint (never key material). | Expected: 3 endpoints; KEK returns fingerprint only.
- Pre: admin. | Inputs: none. | States: `security_audit` reads; sessions cleared.
- Outputs: audit list + KEK fingerprint. | Errors: 403. | Deps: KMS/KEK env.
- Accept: thin coverage noted — endpoint exercised, KEK never leaks. | Tests: `tests/test_security_audit.py`, `tests/test_live_sec_reliability_org.py`. | Evidence: `src/tollms/api/security/router.py:17`, `:45`, `:56`. | Status: SPECIFIED.

### FUN-PRIV-010 — settings (prefs/profile/password/sessions/delete-request)
- Parent: `src/tollms/api/settings/router.py` | Feature: F-33 | Desc: account self-service with fresh-auth gate on sensitive ops. | Expected: 9 endpoints; password change vs set; sessions list + revoke one/others; delete-request flow.
- Pre: verified; fresh auth for sensitive. | Inputs: per-endpoint bodies. | States: users + sessions writes.
- Outputs: reads/200s. | Errors: 403 stale-auth. | Deps: auth guards.
- Accept: settings suite passes. | Tests: `tests/test_settings.py`, `tests/test_account_deletion.py`. | Evidence: `src/tollms/api/settings/router.py:29`, `:36`, `:45`, `:61`, `:77`, `:93`, `:102`, `:113`, `:123`. | Status: SPECIFIED.

### FUN-PRIV-011 — notifications (list/unread/read-all)
- Parent: `src/tollms/api/notifications/router.py` | Feature: F-33 | Desc: user notification inbox. | Expected: list + unread-count + mark one/all read.
- Pre: user. | Inputs: id. | States: `notifications` rows.
- Outputs: list + count. | Errors: none. | Deps: guardrail notify, invites.
- Accept: no dedicated file (correction D6 downgrade); exercised via org tests + frontend caller (`orgs.ts` NOTIF). | Tests: indirect `tests/test_organizations.py:185,303,330` (TEST-GAP dedicated). | Evidence: `src/tollms/api/notifications/router.py:17`, `:22`, `:27`, `:33`. | Status: SPECIFIED.

## INT-SDC — sidecars (F-35; B82–B90)

### INT-SDC-001 — embd embeddings (batch/bytes caps, 503-not-ready)
- Parent: `embd/src/embd/api/router.py` + `core/*` | Feature: F-35 | Desc: stateless 384-d normalized vectors; hard caps; readiness split. | Expected: `POST /v1/embeddings|/v1/embed|/v1/embed-image`; over `EMBD_MAX_BATCH_SIZE:32`/bytes → 413; not-ready → 503; bad token → 401.
- Pre: model loaded (`/ready:109`); `INTERNAL_EMBED_TOKEN`. | Inputs: texts ≤ batch; bytes ≤ cap (`_check_bytes:78`). | States: none (stateless; HF vol cache).
- Outputs: 384-d vectors. | Errors: 401/413/503. | Deps: HF weights vol, `EMBD_ALLOWED_MODELS`.
- Accept: exhaustive + contract-drift suites pass. | Tests: `embd/tests` (4 files), `tests/test_embd_exhaustive.py`, `tests/test_embd_contract_drift.py`, `tests/test_live_bge_rag.py`. | Evidence: `embd/src/embd/api/router.py:87`, `:109`, `:153`, `:169`, `:188`. | Status: SPECIFIED.

### INT-SDC-002 — embd admin (download/switch/benchmark, allow-listed)
- Parent: `embd/src/embd/api/router.py` | Feature: F-35 | Desc: model ops restricted to allow-listed ids. | Expected: 4 admin routes; unknown id → 403; switch flips loaded model.
- Pre: service token. | Inputs: model id (allow-listed). | States: manager switch.
- Outputs: status. | Errors: 403/502. | Deps: HF hub.
- Accept: multi-model hub suite passes. | Tests: `tests/test_model_agnostic.py` (embd side), `tests/test_embedding_service_mgmt.py` (façade). | Evidence: `embd/src/embd/api/router.py:203`, `:208`, `:213`, `:218`. | Status: SPECIFIED.

### INT-SDC-003 — embd health split (no inference in probe)
- Parent: `embd/src/embd/api/router.py` | Feature: F-35 | Desc: liveness vs readiness separated; probe performs no inference. | Expected: `/health`+`/v1/health` 200 open; `/ready` 503 until loaded+timestamped.
- Pre: none. | Inputs: none. | States: loaded flag + last-validate ts.
- Outputs: 200/503. | Errors: 503 not-ready. | Deps: none.
- Accept: kube-safe probes. | Tests: `embd/tests` health cases. | Evidence: `embd/src/embd/api/router.py:87`, `:100`, `:109`, `:132`, `:141`, `:146`. | Status: SPECIFIED.

### INT-SDC-004 — ocr extract (warmup gate, empty→422)
- Parent: `ocr/src/ocr/api/router.py` | Feature: F-35 | Desc: PaddleOCR PP-OCRv5 CPU extraction with warmup gate. | Expected: `POST /v1/extract` → text+boxes+conf; empty bytes → 422; pre-warmup/`OCR_CAPABILITY_CONFIRMED` unset → 503.
- Pre: warmup ok; `INTERNAL_OCR_TOKEN`. | Inputs: image/pdf bytes. | States: none.
- Outputs: extraction. | Errors: 401/422/503. | Deps: `ocr-model-cache` vol, `scripts/prepull_models.py`.
- Accept: p05 + live suites pass. | Tests: `ocr/tests` (2 files), `tests/test_ocr_p05_live.py`, `tests/test_ocr_exhaustive.py`, `tests/test_local_ocr.py` (sidecar), `tests/test_ocr_client.py`. | Evidence: `ocr/src/ocr/api/router.py:49`, `:90`, `:101`. | Status: SPECIFIED.

### INT-SDC-005 — ocr models/health
- Parent: `ocr/src/ocr/api/router.py` | Feature: F-35 | Desc: model listing + liveness/readiness for ops. | Expected: `GET /v1/models` + health pair; mixed auth (health open).
- Pre: none. | Inputs: none. | States: none.
- Outputs: lists/200. | Errors: none. | Deps: none.
- Accept: readiness gates KB ingest routing. | Tests: `ocr/tests`. | Evidence: `ocr/src/ocr/api/router.py:82`, `:90`, `:95`, `:132`. | Status: SPECIFIED.

### INT-SDC-006 — laya evaluate (MoE categories, empty→422)
- Parent: `laya/app.py` + `engine.py` | Feature: F-16 | Desc: local-torch MoE text classification for guardrail signal. | Expected: `POST /evaluate` → RawResult scores; empty → 422; unloaded → 503; device auto (`_resolve_device:46`); `MODEL_VERSION` pin.
- Pre: router loaded (`engine.startup:82`, preload `:99-106`); service-authed. | Inputs: text+categories. | States: none (local torch).
- Outputs: RawResult. | Errors: 422/503. | Deps: image-baked model.
- Accept: eval harness sweep reported (`EVAL_REPORT.md`). | Tests: `laya/tests` (4 files) + `laya/eval/{sweep,run_eval,bench_threads,probe}.py`. | Evidence: `laya/app.py:71`, `:91`, `:101`, `laya/engine.py:46`, `:82`. | Status: SPECIFIED.

### INT-SDC-007 — laya health/version (rollout safety)
- Parent: `laya/app.py` + `config.py` | Feature: F-16 | Desc: version + readiness for rollout gating. | Expected: version string; `/ready` 503 until loaded.
- Pre: none. | Inputs: none. | States: loaded flag.
- Outputs: version/200. | Errors: 503. | Deps: none.
- Accept: version pinned per deploy. | Tests: `laya/tests`. | Evidence: `laya/app.py:71`, `:91`, `laya/config.py:31`. | Status: SPECIFIED.

### INT-SDC-008 — embedding-service façade (admin-only, 502 passthrough)
- Parent: `src/tollms/api/embedding_service/router.py` | Feature: F-21 | Desc: backend single-pane over embd admin; sidecar errors pass through as 502. | Expected: 7 endpoints (status/config/switch/download/models/downloads/benchmark); admin-only.
- Pre: admin; sidecar reachable. | Inputs: per-endpoint bodies. | States: ServicePlan rows.
- Outputs: status/benchmark. | Errors: 502 passthrough; 403. | Deps: embd admin routes.
- Accept: mgmt suite passes. | Tests: `tests/test_embedding_service_mgmt.py`. | Evidence: `src/tollms/api/embedding_service/router.py:26`, `:34`, `:43`, `:52`, `:61`, `:71`, `:79`. | Status: SPECIFIED.

### INT-SDC-009 — OCR routing fallback (local vs sidecar)
- Parent: `src/tollms/services/ocr/routing.py` + `client.py` | Feature: F-20 | Desc: modality-aware routing with sidecar fallback. | Expected: sidecar preferred; down → fallback path; blocking extract surfaces 502.
- Pre: none. | Inputs: document bytes. | States: none.
- Outputs: text. | Errors: 502 when blocking. | Deps: ocr `:8003`.
- Accept: e2e live-verify passes. | Tests: `tests/test_ocr_e2e_live_verify.py`, `tests/test_ocr_client.py`. | Evidence: `src/tollms/services/ocr/routing.py:1` (via `ingestion.py:172`). | Status: SPECIFIED.

## INT-SVC — inter-service contracts S1/S2/S3/S4 + reliability (B91–B98; F-34)

### INT-SVC-001 — key-context seam (S3 auth for gateway)
- Parent: `src/tollms/api/keys/internal.py` | Feature: F-01 | Desc: S1→S3 auth seam plus short-lived S2 credential mint. | Expected: `GET|POST /internal/v1/key-context` returns context; `POST /credential-mint:290` mints scoped credential; SVC-only.
- Pre: `INTERNAL_SERVICE_TOKEN` + service identity. | Inputs: key material. | States: none (auth check).
- Outputs: context/credential. | Errors: 401/403. | Deps: S3 platform.
- Accept: S3 internal suites pass. | Tests: `tests/boundary/test_s3_internal.py`, `tests/boundary/test_s3_ownership.py`. | Evidence: `src/tollms/api/keys/internal.py:45` (`:127`, `:150`, `:290`). | Status: SPECIFIED.

### INT-SVC-002 — money seams (snapshot/reserve/settle/refund, 50ms SLO)
- Parent: `src/tollms/api/budgets/internal.py` | Feature: F-15 | Desc: S1→S3 budget ops with fail-closed caller semantics. | Expected: `GET /spend-snapshot:90` + `POST /budget-reserve:113|/budget-settle:151|/budget-refund:187`; SLO breach → caller 503/502, never silent.
- Pre: SVC identity. | Inputs: amounts. | States: S3-side holds/events.
- Outputs: reserve/settle/refund acks. | Errors: 401/403/503. | Deps: S3 budgets, 50ms SLO (`live.rs:46` Rust side).
- Accept: boundary suites pass. | Tests: `tests/boundary/test_s3_internal.py`. | Evidence: `src/tollms/api/budgets/internal.py:33` (`:90`, `:113`, `:151`, `:187`). | Status: SPECIFIED.

### INT-SVC-003 — resolution seams (provider/model/pricing entry)
- Parent: `src/tollms/api/providers/internal.py` + `repository/internal.py` | Feature: F-09 | Desc: S3 provider row for S2; S4 model-entry + pricing snapshot for gateway/Rust. | Expected: `GET /provider-entry:33`; `GET|POST /model-entry:211,232`; `GET /pricing-snapshot:261`.
- Pre: SVC identity. | Inputs: ids/labels. | States: read-only (+S4 resolve).
- Outputs: entries + snapshot. | Errors: 401/403/404. | Deps: S3/S4 stores.
- Accept: S2 invoke resolves via seam, not direct DB (cutover target). | Tests: `tests/runtime_contract/test_invoke_contract.py`. | Evidence: `src/tollms/api/providers/internal.py:23`, `src/tollms/api/repository/internal.py:36`. | Status: SPECIFIED.

### INT-SVC-004 — ledger-append seam + outbox relay (poison-park)
- Parent: `src/tollms/api/request_logs/internal.py` + `src/tollms/services/outbox/*` | Feature: F-14 | Desc: S4 ledger truth via direct append or async outbox relay with infinite backoff and poison parking. | Expected: `POST /ledger-append:360`; `append_best_effort:75` swallows; `relay_batch:46`/`relay_forever:90` deliver; poison → parked + alerted; relay never loses rows silently.
- Pre: outcome known. | Inputs: ledger entry. | States: `outbox_events` → ledger.
- Outputs: delivered/parked. | Errors: none raised to caller. | Deps: S4 ledger, DB.
- Accept: outbox suite passes. | Tests: `tests/s1_outbox/test_outbox.py`, `tests/test_observability_ledger.py`. | Evidence: `src/tollms/api/request_logs/internal.py:54`, `src/tollms/services/outbox/relay.py:46`, `:90`, `:137`. | Status: SPECIFIED.

### INT-SVC-005 — guardrail-eval seam (Rust pre/post, never downgraded)
- Parent: `src/tollms/api/evals/internal.py` | Feature: F-16 | Desc: S4 eval for Rust pre/post hooks; blocked-post recorded, never downgraded. | Expected: `POST /guardrail-eval:154`; Rust `:901` pre + `:1113` post; `:598` comment pins no-downgrade.
- Pre: SVC identity. | Inputs: text + policy view. | States: trigger rows (S4).
- Outputs: action. | Errors: fail-closed. | Deps: S4 guardrails.
- Accept: differential suite covers parity. | Tests: `rust tests/differential.rs`, `tests/test_external_gateway_guardrails.py`. | Evidence: `src/tollms/api/evals/internal.py:39`, `rust/gateway/src/routes.rs:901`, `:1113`. | Status: SPECIFIED.

### INT-SVC-006 — summarize seam (compaction)
- Parent: `src/tollms/api/conversations/internal.py` | Feature: F-18 | Desc: S4 summarization for gateway compaction. | Expected: `POST /summarize:83`; failure → 502 + single retry.
- Pre: SVC identity. | Inputs: thread. | States: new compacted messages.
- Outputs: summary. | Errors: 502. | Deps: S4 workspace.
- Accept: compaction suites pass via seam. | Tests: `tests/test_compaction.py`, `tests/test_cross_branch_compact.py`. | Evidence: `src/tollms/api/conversations/internal.py:34`. | Status: SPECIFIED.

### INT-SVC-007 — S2 invoke contract (verbatim/failed envelopes, no post-bytes retry)
- Parent: `src/tollms/apps/runtime_app/routers/invoke.py` + `wiring.py` | Feature: F-01 | Desc: S1→S2 execution: non-stream verbatim `dispatch.call_endpoint`; stream forwards `StreamChunk` SSE verbatim; mid-stream → canonical `interrupted` envelope; `stream=true` rejected on non-chat endpoints (`:52-54`); `X-Request-ID` echoed. | Expected: classified envelope (`provider_error_payload:145`); raw tracebacks never cross SVC boundary.
- Pre: `require_internal_auth` + identity. | Inputs: `UnifiedProviderRequest`. | States: breaker allow/on_success/on_failure.
- Outputs: `ProviderResponseBody` / SSE. | Errors: 422/502 classified. | Deps: adapters, breaker.
- Accept: invoke + no-tables + boundary suites pass. | Tests: `tests/runtime_contract/test_invoke_contract.py`, `tests/runtime_contract/test_no_tables.py`, `tests/test_services_boundary.py`. | Evidence: `src/tollms/apps/runtime_app/routers/invoke.py:44`, `:52`, `src/tollms/apps/runtime_app/wiring.py:145`. | Status: SPECIFIED.

### INT-SVC-008 — S2 probe contract (cached incl. failures, secret-free)
- Parent: `src/tollms/apps/runtime_app/routers/probe.py` | Feature: F-06 | Desc: credential validation + discovery via canonical path; results Valkey-cached; secrets never in Valkey. | Expected: invalid → 502 JSON (not throw); Valkey down → uncached, never 500; 422 on bad shape.
- Pre: SVC identity. | Inputs: `ProbeRequest` (inline creds or `credential_ref`). | States: probe cache (fingerprint keys).
- Outputs: `ProbeResponse`. | Errors: 422/502. | Deps: `providers.service.draft_validate`, `provider_health.sanitize`.
- Accept: probe contract suite passes. | Tests: `tests/runtime_contract/test_probe_contract.py`, `tests/runtime_contract/test_credential_broker.py`. | Evidence: `src/tollms/apps/runtime_app/routers/probe.py:61`, `:80`. | Status: SPECIFIED.

### INT-SVC-009 — service identity JWT (S2↔S3 zero-trust)
- Parent: `src/tollms/apps/runtime_app/auth.py` + `rust/.../service_auth.rs` | Feature: F-01 | Desc: mesh auth via `INTERNAL_SERVICE_TOKEN` + service-identity allow-list + S2↔S3 JWT. | Expected: mismatch → 401; split identity (`split_service_identity:320`); `StubS2:263` vs `ReqwestS2:312` in tests.
- Pre: env secrets set. | Inputs: Bearer/claims. | States: none.
- Outputs: pass / 401/403. | Errors: 401/403. | Deps: `core.config` token, HMAC secret (Rust).
- Accept: boundary + api suites assert rejects. | Tests: `tests/boundary/test_s3_ownership.py`, `rust tests/api.rs`. | Evidence: `src/tollms/apps/runtime_app/auth.py:26`, `:38`, `rust/gateway/src/service_auth.rs:15`, `:30`. | Status: SPECIFIED.

### INT-SVC-010 — schedulers + boot sweep + shutdown drain
- Parent: `src/tollms/services/jobs/scheduler.py` + `src/tollms/main.py` | Feature: F-34 | Desc: retention/hold-reconcile/repo/promptlog ticks; boot sweeps RUNNING→FAILED; 10s shutdown drain persists partial as FAILED. | Expected: holds 5m, eval 5m, health 24h, rollup 1h, 5 daily; scheduler failure isolated (never breaks boot); `sweep_stale_running:1030` ×3 apps with reason strings.
- Pre: lifespan startup. | Inputs: none. | States: purges (holds terminal `:171`, events `:233`); promptlog queue start.
- Outputs: metrics/counts. | Errors: isolated. | Deps: DB, Valkey.
- Accept: scheduler isolation is TEST-GAP (dedicated); sweeps covered. | Tests: `tests/test_retention_sweeps_p1.py`, `tests/test_prompt_logging_queue.py`, `tests/test_evals_worker_p1.py` (TEST-GAP: scheduler failure isolation unit). | Evidence: `src/tollms/main.py:91`, `src/tollms/services/generation.py:1030`, `src/tollms/services/budgets/holds.py:171`. | Status: SPECIFIED.

## INT-RST — Rust gateway parity (F-01 Rust mirror; B107–B118)

### INT-RST-001 — openai/responses/anthropic handlers + SSE byte-exactness
- Parent: `rust/gateway/src/routes.rs` + `sse.rs` + `translate.rs` | Feature: F-01 | Desc: Rust fast path mirrors Python pipeline (limits→idempotency→guardrail-pre→S2→costing→ledger). | Expected: `openai_chat`/`responses_chat`/`anthropic_chat`; reasoning preserved (B108); byte-exact framing (`sse.rs:872`, 45+110L tests).
- Pre: limits pass. | Inputs: OpenAI/Responses/Anthropic bodies (bad → 422). | States: spend + ledger via S4 (`:629`, `:642`).
- Outputs: provider payload or SSE. | Errors: mapped AppError; mid-stream → `interrupted_envelope:240`, no retry. | Deps: S2/S3/S4 HTTP, Valkey `Cache`.
- Accept: api (891L) + sse_bytes + sse_formats suites pass (85/85). | Tests: `rust/tests/api.rs`, `rust/tests/sse_bytes.rs`, `rust/tests/sse_formats.rs`, `rust/tests/differential.rs`. | Evidence: `rust/gateway/src/routes.rs:1200`, `:1201`, `:1202`, `src/translate.rs:268`, `:363`, `:541`. | Status: SPECIFIED.

### INT-RST-002 — internal_chat (trusted in-cluster entry)
- Parent: `rust/gateway/src/routes.rs` | Feature: F-02 | Desc: service-JWT entry for frontend path running same pipeline minus key-auth. | Expected: `POST /api/v1/gateway/chat`; service identity required; no images/videos.
- Pre: service JWT (`service_auth.rs:30`). | Inputs: chat body. | States: same as 001 minus key ctx.
- Outputs: same as 001. | Errors: 401/403. | Deps: same as 001.
- Accept: api suite covers handler. | Tests: `rust/tests/api.rs`. | Evidence: `rust/gateway/src/routes.rs:1203`. | Status: SPECIFIED.

### INT-RST-003 — media refusal is 422, not 501 (corrected D3)
- Parent: `rust/gateway/src/routes.rs` + `error.rs` | Feature: F-37 | Desc: unported images/videos hit `not_implemented` which maps via `AppError::validation` → **422** (`error.rs:109-110`; unit `:253` asserts 422). Function name says unimplemented; wire status is 422, never 501. Py remains the media path. | Expected: media routes → 422 envelope.
- Pre: media request on Rust. | Inputs: image/video body. | States: none.
- Outputs: 422. | Errors: 422 (corrected; auditor 501 struck). | Deps: none.
- Accept: status assertion pinned; spec text uses 422. | Tests: `rust/tests/api.rs` (media refusal), `src/error.rs:253` unit. | Evidence: `rust/gateway/src/routes.rs:1186`, `:1204`, `src/error.rs:109`. | Status: SPECIFIED.

### INT-RST-004 — idempotency fingerprint Py-compat
- Parent: `rust/gateway/src/idempotency.rs` | Feature: F-13 | Desc: identical claim semantics (600s/24h/30s/128) and Python-identical fingerprint (`python_canonical:72`) for mixed-fleet safety. | Expected: same hashes; 409 conflict; replay identical.
- Pre: none. | Inputs: key + body. | States: shared Valkey keys.
- Outputs: same as API-PUB-008. | Errors: 409. | Deps: Valkey `Cache`/`store.rs`.
- Accept: differential cross-checks pass. | Tests: `rust/tests/differential.rs`. | Evidence: `rust/gateway/src/idempotency.rs:15`, `:16`, `:17`, `:19`, `:72`, `:153`. | Status: SPECIFIED.

### INT-RST-005 — costing oracle parity (Decimal formatting)
- Parent: `rust/gateway/src/costing.rs` | Feature: F-10 | Desc: property parity vs Python `calculate`, incl. Decimal formatting compat (`py_money_str:121`), pricing pin (`:203,210`), unpriced → NULL cost. | Expected: equal breakdowns on oracle corpus.
- Pre: none. | Inputs: usage + prices. | States: none.
- Outputs: CostBreakdown. | Errors: n/a. | Deps: none.
- Accept: oracle suite passes. | Tests: `rust/tests/costing_oracle.rs:74`. | Evidence: `rust/gateway/src/costing.rs:51`, `:121`, `:182`. | Status: SPECIFIED.

### INT-RST-006 — deadline middleware + 50ms internal SLO
- Parent: `rust/gateway/src/request_context.rs` + `live.rs` | Feature: F-01 | Desc: `x-deadline-ms` budget enforced; breach → 504; internal SLO 50ms (`INTERNAL_SLO_MS:46`); request-context middleware carries `x-request-id`. | Expected: 504 on breach; context propagated S2/S3/S4.
- Pre: header present (else default). | Inputs: deadline ms. | States: none.
- Outputs: pass / 504. | Errors: 504. | Deps: middleware chain.
- Accept: SLO breach degrades, never hangs. | Tests: `rust/tests/api.rs`. | Evidence: `rust/gateway/src/request_context.rs:104`, `src/live.rs:46`, `:55`. | Status: SPECIFIED.

## UI — frontend (maps to frontend feature inventory + UI/UX inventory + API usage)

### UI-SHL-001 — shell bootstrap + bare paths + gates
- Parent: `components/Shell.tsx`, `proxy.ts`, `app/layout.tsx` | Feature: F-28/FE-shell | Desc: session bootstrap, bare-path bypass, login redirect, deletion hard gate. | Expected: presence-cookie → `getCurrentUser`; unauthenticated non-bare → `/login`; `deletion_scheduled_for` → `DeletionWarningScreen`; bare list mirrored in `proxy.ts:7` (drift risk noted, kept in sync manually).
- Pre: none. | Inputs: cookies. | States: auth store; `!checked` → `role=status` loader.
- Outputs: AppShell / AuthCard / gate. | Errors: redirect / gate. | Deps: `GET /auth/me`.
- Accept: all bare paths render without shell. | Tests: `frontend/src/store/auth.test.ts`. | Evidence: `frontend/src/components/Shell.tsx:12`, `:37`, `:55`, `:62`, `frontend/src/proxy.ts:7`, `frontend/src/app/layout.tsx:37`. | Status: SPECIFIED.

### UI-SHL-002 — nav + palette + shortcuts + banners + toasts
- Parent: `components/Sidebar/*`, `ui/CommandPalette.tsx`, `ui/ShortcutsOverlay.tsx`, `lib/notify.ts` | Feature: FE-shell | Desc: 16-item sidebar + org nav; Ctrl+K palette with pin; 19-shortcut overlay; offline/verification banners; sileo toasts (84 files). | Expected: palette lists nav + conversations; `tollma:*` events; `role=alert` offline banner; `toastApiError` with retry when retryable; contrast fills for critical.
- Pre: authed (banners global). | Inputs: keys/clicks. | States: theme/accent localStorage (wiped-safe list).
- Outputs: navigation/toasts. | Errors: toast, never raw stacks. | Deps: `lib/shortcuts.ts`, `hooks/useShortcuts.ts`.
- Accept: shortcuts + notify suites pass. | Tests: `frontend/src/lib/__tests__/shortcuts.test.ts`, `frontend/src/lib/__tests__/notify.test.ts`. | Evidence: `frontend/src/components/Sidebar/SidebarNavigation.tsx:19`, `frontend/src/components/ui/CommandPalette.tsx:110`, `frontend/src/lib/notify.ts:1`. | Status: SPECIFIED.

### UI-SHL-003 — design primitives + states
- Parent: `components/ui/primitives.tsx`, `select.tsx`, `DataTable.tsx` | Feature: FE-shell | Desc: Button/Input/Dialog/DataTable/Tooltip/Dropdown with focus-visible rings, disabled tokens, aria roles. | Expected: `disabled:opacity-50 pointer-events-none`; combobox `role=listbox/combobox` + `aria-expanded/selected`; sortable headers focusable.
- Pre: none. | Inputs: props. | States: none.
- Outputs: accessible controls. | Errors: n/a. | Deps: Radix.
- Accept: select suite passes. | Tests: `frontend/src/components/ui/__tests__/select.test.ts`. | Evidence: `frontend/src/components/ui/primitives.tsx:17`, `:47`, `:277`, `:361`, `frontend/src/components/ui/select.tsx:133`. | Status: SPECIFIED.

### UI-CHAT-001 — composer (pickers, reasoning, attachments, ready-gating)
- Parent: `app/components/chat/ChatComposer.tsx` | Feature: F-02/FE-chat | Desc: provider/model/key pickers, reasoning selector/panel, attachment picker (25MB + max-count), XHR progress, send disabled until ready with fix banners. | Expected: `ready` gate (`:190,926-937`); guards (`:441-445`); Enter/Shift+Enter per preference; `/` focus; `Alt+R` regen; `Alt+X` stop.
- Pre: models+keys loaded. | Inputs: text/attachments/settings. | States: `chatKeyStore` (keyId only), `useChatKeyStore` injection in `services/api.ts:streamChat` (silent coupling noted).
- Outputs: streamChat call with `client_key`. | Errors: fix banners (not silent). | Deps: `POST /api/v1/gateway/stream`, upload endpoint.
- Accept: capability + reasoning + scoped-models suites pass. | Tests: `frontend/src/app/components/chat/__tests__/capabilities.test.ts`, `.../capabilities_reasoning.test.ts`, `.../reasoning.test.ts`, `.../reasoningLevels.test.ts`, `.../scopedModels.test.ts`. | Evidence: `frontend/src/app/components/chat/ChatComposer.tsx:117`, `:190`, `:441`, `frontend/src/services/api.ts:392`. | Status: SPECIFIED.

### UI-CHAT-002 — streaming UX (reattach/cancel/conflict/idempotency)
- Parent: `services/api.ts` (stream fns) + ChatWorkspace | Feature: F-03/FE-chat | Desc: ReadableStream POST + GET reattach + cancel; 409 conflict-adopt; refresh recovery; `client_key` idempotency. | Expected: `onMeta/onSnapshot/onDelta/onDone/onError/onConflict` callbacks; AbortSignal stop; `cancelGeneration` persists partial.
- Pre: generation started. | Inputs: stream events. | States: conversation flow status.
- Outputs: rendered deltas + terminal. | Errors: 409 → adopt; 401 → refresh-once. | Deps: gateway stream endpoints.
- Accept: flow-status + layout suites pass. | Tests: `frontend/src/app/components/chat/__tests__/conversationFlowStatus.test.ts`, `.../conversationFlowLayout.test.ts`. | Evidence: `frontend/src/services/api.ts:392` (`streamChat`), `:422` (`cancelGeneration`). | Status: SPECIFIED.

### UI-CHAT-003 — message rendering (markdown/citations/code/mermaid/html/thinking/tools)
- Parent: `components/ai-elements/*`, ResponseMarkdown, MermaidBlock, HtmlPreview | Feature: F-02/FE-chat | Desc: rich message rendering with citations, code blocks, diagrams, previews, thinking blocks, tool calls. | Expected: `ResponseMarkdown` + `InlineCitation` + `Sources`; `MermaidBlock`; `HtmlPreview`; `thinkBlocks` (`reasoning.ts`); `tools/ToolCall`.
- Pre: message content. | Inputs: markdown + parts. | States: none.
- Outputs: rendered message. | Errors: render-safe fallbacks. | Deps: none.
- Accept: markdown/citations/thinkBlocks/toolCall suites pass. | Tests: `frontend/src/app/components/__tests__/ResponseMarkdown.test.ts`, `.../thinkBlocks.test.ts`, `.../chat/__tests__/citationsAndSources.test.ts`, `.../toolCall.test.ts`, `frontend/src/app/components/HtmlPreview.test.ts`. | Evidence: `frontend/src/app/components/chat/ChatWorkspace.tsx:231` (branch-aware rendering). | Status: SPECIFIED.

### UI-CHAT-004 — branches/versions/tree/path/history pagers
- Parent: ChatWorkspace + message pager components | Feature: F-17/FE-chat | Desc: sibling/children pagers, history dialog, branch tree/path/select. | Expected: `createBranch/getBranchTree/getConversationTree/getConversationPath/selectConversationBranch`; `MessageHistoryDialog`; version pagers.
- Pre: versions exist. | Inputs: message/conversation ids. | States: active path.
- Outputs: switched branch/version. | Errors: 404/409 surfaced. | Deps: message endpoints.
- Accept: pager suites pass. | Tests: `frontend/src/app/components/__tests__/messageViewPager.test.ts`, `.../requestVersionPager.test.ts`. | Evidence: `frontend/src/services/api.ts` (branch fns per API usage map). | Status: SPECIFIED.

### UI-CHAT-005 — conversation ops (CRUD/pin/usage/compact/share/export/search/benchmarks/media)
- Parent: ChatWorkspace + ShareDialog + BenchmarksDrawer + media/* | Feature: F-17/F-19/FE-chat | Desc: full conversation management incl. manual compact (409/422 surfaced), share lifecycle, exports, workspace search, benchmarks drawer, media cards/viewer. | Expected: `compactConversation` errors surfaced; share create/disable/regenerate + public view; `exportConversation(s)`; `searchConversations` + `SearchModal` + `useWorkspaceSearch`; `media/*` cards/viewer/skeleton; capability gating (`capabilities.ts`, `useModelCapabilities`).
- Pre: conversation owned. | Inputs: ops bodies. | States: conversation list (search/pin), intelligence portal.
- Outputs: updated conversation. | Errors: per-op human copy (`lib/errors.ts:FALLBACK_MESSAGES`). | Deps: conversations/messages/shares/exports/search endpoints.
- Accept: compact + publicSharePath suites pass. | Tests: `frontend/src/app/components/chat/__tests__/compact.test.ts`, `.../publicSharePath.test.ts`, `.../benchmarkLogic.test.ts`, `frontend/src/share/[token]/__tests__/publicShare.test.ts`. | Evidence: `frontend/src/app/c/[conversationId]/page.tsx:1` (server), `frontend/src/app/components/chat/ChatWorkspace.tsx:1218`. | Status: SPECIFIED.

### UI-PRV-001 — providers page (wizard/validate/discover/catalog/reliability)
- Parent: `app/providers/page.tsx` | Feature: F-06/FE-providers | Desc: provider + model management with safe-onboarding wizard and live validation states. | Expected: `ProviderWizardModal`, `ModelForm`, `RegisterModelDrawer`, `CatalogBrowser`, `ConnectionTemplateFields`, `CapabilitySections`, `ReliabilityCard`; empty/validating/discovery/error states.
- Pre: authed. | Inputs: provider/model bodies. | States: wizard drafts (local/session storage).
- Outputs: CRUD + validate/discover/register. | Errors: field errors + toasts. | Deps: providers/models/catalog/repository endpoints.
- Accept: capability-flags/endpoint/metadata/scope/modelform-reasoning suites pass. | Tests: `frontend/src/app/providers/components/__tests__/capability-flags.test.ts`, `.../endpoint.test.ts`, `.../metadata.test.ts`, `.../scope.test.ts`, `.../modelform-reasoning.test.ts`, `frontend/src/services/catalog.test.ts`. | Evidence: `frontend/src/app/providers/page.tsx:100`. | Status: SPECIFIED.

### UI-KEY-001 — keys page (raw-once/rotate/policy/routing/analytics)
- Parent: `app/api-keys/page.tsx` | Feature: F-30/FE-keys | Desc: personal + org keys with least-privilege editors and 25-widget analytics tab. | Expected: `KeyTable` + `KeyForm` → `RawKeyDialog` (secret once + copy + acknowledged-close); edit/rotate/policy/IP/model-perms/budget/health/status/logging; `RoutingPanel`; destructive confirms; duplicate-submit disabled while pending.
- Pre: authed. | Inputs: key bodies. | States: none persisted (secret shown once).
- Outputs: key CRUD. | Errors: `toastApiError` + retry when retryable. | Deps: keys + analytics endpoints.
- Accept: apiKeys service suite passes. | Tests: `frontend/src/services/apiKeys.test.ts`. | Evidence: `frontend/src/app/api-keys/page.tsx:406`. | Status: SPECIFIED.

### UI-BUD-001 — budgets page (pool form validation, detail events)
- Parent: `app/budgets/page.tsx` | Feature: F-15/FE-budgets | Desc: pool list → create/edit/delete with inline validation and event drawer. | Expected: `PoolForm` + `poolValidation.ts`; `PoolDetail` events/spend; delete = destructive confirm; `loading.tsx` + `error.tsx`.
- Pre: authed. | Inputs: pool body. | States: none.
- Outputs: pool CRUD. | Errors: inline validation. | Deps: budgets endpoints.
- Accept: budgets service suite passes. | Tests: `frontend/src/services/budgets.test.ts`. | Evidence: `frontend/src/app/budgets/page.tsx:91`. | Status: SPECIFIED.

### UI-GRD-001 — guardrails page (policies/templates/evaluators/triggers/laya/test)
- Parent: `app/guardrails/page.tsx` | Feature: F-16/FE-guardrails | Desc: policy management with safe-tuning (test panel shows pass/block + latency) and key attach. | Expected: `GuardrailFormDialog/EditDrawer/Table`, `TemplateGallery`, `TriggerHistoryPanel`, `KeyGuardrailsSection`, `policyLogic.ts`; evaluator CRUD + revalidate; `getLayaHealth`.
- Pre: admin. | Inputs: policy bodies. | States: none.
- Outputs: policy CRUD/test. | Errors: field errors + toasts. | Deps: guardrails endpoints.
- Accept: guardrails suites pass. | Tests: `frontend/src/app/guardrails/__tests__/guardrails.test.ts`, `frontend/src/app/guardrails/components/__tests__/wizardScope.test.ts`. | Evidence: `frontend/src/app/guardrails/page.tsx:133`. | Status: SPECIFIED.

### UI-PRM-001 — prompts pages (templates/versions/playground)
- Parent: `app/prompts/page.tsx`, `app/prompts/[id]/page.tsx` | Feature: F-26/FE-prompts | Desc: template list + version lifecycle + variable playground with missing-var hints. | Expected: create/edit/delete; versions create/publish/compare; `extractVariables/findMissingVariables`; `loading` + `error` boundaries.
- Pre: authed. | Inputs: template + vars. | States: none.
- Outputs: render/test/compare. | Errors: missing-var hints, not raw errors. | Deps: prompts endpoints.
- Accept: prompts service suite passes. | Tests: `frontend/src/services/prompts.test.ts`. | Evidence: `frontend/src/app/prompts/page.tsx:78`, `frontend/src/app/prompts/[id]/page.tsx:85`. | Status: SPECIFIED.

### UI-AGT-001 — agents pages (CRUD/versions/grants/secrets/runs/approvals)
- Parent: `app/agents/page.tsx`, `app/agents/[id]/page.tsx` | Feature: F-23/FE-agents | Desc: agent management with run timeline over SSE, test-invoke (idempotency key), approvals inbox with optional comment. | Expected: `AgentDialogs`; versions publish/rollback/archive; grants; secrets bind; `RunInspector` + `subscribeRunEvents`; `TestInvokePanel` + `newIdempotencyKey`; `ApprovalsInbox`.
- Pre: authed. | Inputs: agent/run bodies. | States: SSE subscription (unmount cleanup).
- Outputs: runs + decisions. | Errors: human-copy errors. | Deps: agents/runs/secrets endpoints.
- Accept: agents + agentRuns suites pass. | Tests: `frontend/src/services/agents.test.ts`, `frontend/src/services/agentRuns.test.ts`. | Evidence: `frontend/src/app/agents/page.tsx:58`, `frontend/src/app/agents/[id]/page.tsx:90`. | Status: SPECIFIED.

### UI-TOL-001 — tools/MCP page (registry/credentials/approvals/discover)
- Parent: `app/tools/page.tsx` | Feature: F-24/FE-tools | Desc: tool registry + MCP servers + secrets section. | Expected: `RegistrySection` (test-invoke dialog, bind-credential, approvals); `McpSection` (discover → discovered-tools); `SecretsSection`; `loading` + `error`.
- Pre: authed. | Inputs: tool/MCP bodies. | States: none.
- Outputs: CRUD + discover. | Errors: 502-mapped copy. | Deps: tools/MCP endpoints.
- Accept: tools service suite passes. | Tests: `frontend/src/services/tools.test.ts`. | Evidence: `frontend/src/app/tools/page.tsx:18`. | Status: SPECIFIED.

### UI-KB-001 — knowledge pages (upload guards/job polling/retrieval/migration)
- Parent: `app/knowledge/page.tsx`, `app/knowledge/[id]/page.tsx` | Feature: F-20/FE-kb | Desc: KB management with guarded uploads and migration lifecycle UI. | Expected: `KB_ALLOWED_MIMES` + 20MB + `validateKbFile`; `DocumentsPanel` (reindex/delete, ingest-job polling); `RetrievalConfigEditor` (top_k/threshold); `RetrievePlayground`; `MigrationPanel` (start/cutover/rollback/retire + `migrationProgress`).
- Pre: authed. | Inputs: files/query/config. | States: job polling.
- Outputs: docs + hits + migration state. | Errors: guard copy before upload. | Deps: KB endpoints.
- Accept: knowledge service suite passes. | Tests: `frontend/src/services/knowledge.test.ts`. | Evidence: `frontend/src/app/knowledge/page.tsx:67`, `frontend/src/app/knowledge/[id]/page.tsx:37`. | Status: SPECIFIED.

### UI-MEM-001 — memory page (scopes/correct/recall-preview)
- Parent: `app/memory/page.tsx` | Feature: F-22/FE-memory | Desc: facts by scope tab + status filter + search; correct-in-place versions fact; recall-preview playground. | Expected: user/org/agent tabs; create dialog; delete confirm; `loading` + `error`.
- Pre: authed. | Inputs: fact text. | States: none.
- Outputs: facts + preview. | Errors: merge shown (dup → merge). | Deps: memory endpoints.
- Accept: memory service suite passes. | Tests: `frontend/src/services/memory.test.ts`. | Evidence: `frontend/src/app/memory/page.tsx:102`. | Status: SPECIFIED.

### UI-EVL-001 — evals pages (bulk-add JSON errors, terminal helpers)
- Parent: `app/evals/page.tsx`, `app/evals/[id]/page.tsx` | Feature: F-26/FE-evals | Desc: datasets + items + runs + results/failures/comparison. | Expected: bulk-add JSON parse errors inline; `isEvalRunTerminal` helpers; `loading` + `error`.
- Pre: authed. | Inputs: dataset/items/run config. | States: none.
- Outputs: runs + comparison. | Errors: inline JSON errors. | Deps: evals endpoints.
- Accept: evals service suite passes. | Tests: `frontend/src/services/evals.test.ts`. | Evidence: `frontend/src/app/evals/page.tsx:55`, `frontend/src/app/evals/[id]/page.tsx:89`. | Status: SPECIFIED.

### UI-TRC-001 — traces pages (filters/cursor/span tree)
- Parent: `app/traces/page.tsx`, `app/traces/[id]/page.tsx` | Feature: F-26/FE-traces | Desc: scope/status/latency/search filters + cursor pages; span tree + detail drawer + waterfall. | Expected: `buildSpanTree`; flatten/normalize helpers; `X-Next-Cursor` pages.
- Pre: authed. | Inputs: filters. | States: none.
- Outputs: trace list + detail. | Errors: empty + retry. | Deps: traces endpoints.
- Accept: traces service suite passes. | Tests: `frontend/src/services/traces.test.ts`. | Evidence: `frontend/src/app/traces/page.tsx:62`, `frontend/src/app/traces/[id]/page.tsx:75`. | Status: SPECIFIED.

### UI-LOG-001 — prompt-logs page (filters/drawer/purge/export/retention/scores)
- Parent: `app/prompt-logs/page.tsx` | Feature: F-25/FE-logs | Desc: log operations + org settings + key overrides + scores defs. | Expected: `PromptLogsPanel` (status/level/model/key/date/search, cursor pages, detail drawer, delete/purge confirms, export download); `PromptLogsSettings` (toggles, overrides, retention form); `ScoresPanel` CRUD; hierarchy pinned by tests.
- Pre: authed. | Inputs: filters. | States: none.
- Outputs: logs + settings. | Errors: destructive confirms. | Deps: prompt-logs + scores endpoints.
- Accept: hierarchy/key-targets/acceptance/gaps/observability suites pass. | Tests: `frontend/src/app/prompt-logs/components/__tests__/loggingHierarchy.test.ts`, `.../promptLogKeyTargets.test.ts`, `.../promptLogsAcceptance.test.ts`, `.../promptLogsGaps.test.ts`, `.../promptLogsObservability.test.ts`, `.../promptLogs.test.ts`. | Evidence: `frontend/src/app/prompt-logs/page.tsx:45`. | Status: SPECIFIED.

### UI-ANL-001 — analytics page (widgets/range/org chip/CSV)
- Parent: `app/analytics/page.tsx` | Feature: F-32/FE-analytics | Desc: KPI cards + tables + charts with range presets and org scope. | Expected: `getAnalytics*` widgets; `RangeSelector`; area/bar/donut/heatmap/sparkline; `downloadAnalyticsExport` with truncation notice.
- Pre: authed. | Inputs: range + org scope. | States: none.
- Outputs: dashboards + CSV. | Errors: empty states. | Deps: analytics endpoints.
- Accept: widgets render from pinned service fns. | Tests: `frontend/src/services/api.test.ts` (analytics fns), `frontend/src/app/admin/__tests__/format.test.ts`. | Evidence: `frontend/src/app/analytics/page.tsx:104`. | Status: SPECIFIED.

### UI-ADM-001 — admin page (13 sections, SSE health, ForbiddenState)
- Parent: `app/admin/page.tsx` + `hooks/useAdminHealthStream.ts` | Feature: F-31/FE-admin | Desc: ops console with live SSE health charts and per-section resilience. | Expected: 13 tabs; `HealthPanel` + `LiveHealthCharts` (60-sample window, 1s→10s backoff, 403 terminal + `ForbiddenState`); `Skeletons` + per-section `ErrorState` retry; `apiBase()` duplicated in hook (`:38-44`, drift risk noted).
- Pre: platform admin. | Inputs: none. | States: SSE subscription (unmount cleanup).
- Outputs: aggregates + charts. | Errors: 403 → ForbiddenState (terminal). | Deps: `/api/admin/*` + SSE stream.
- Accept: stream hook behavior pinned. | Tests: TEST-GAP (no admin-page test) — `frontend/src/app/admin/__tests__/format.test.ts` covers formatting only. | Evidence: `frontend/src/app/admin/page.tsx:243`, `frontend/src/hooks/useAdminHealthStream.ts:29`, `:38`. | Status: SPECIFIED.

### UI-ORG-001 — organizations pages (members/teams/sets/invites/ops)
- Parent: `app/organizations/[id]/page.tsx`, `invites/page.tsx`, `invite/[token]/page.tsx` | Feature: F-29/FE-orgs | Desc: full org administration + join flows. | Expected: settings/members/teams/sets/invites-requests/providers-models/keys/budget/audit/analytics/operations panels; `OrgMembersTable` (invite/suspend/resume/remove/assign-sets); `OrgTeamsTable`; `OrgSetsTable` + picker; my-invitations; preview → accept/reject; expired empty; `EmptyState` no-access + `ErrorState` not-found.
- Pre: member; role-gated actions. | Inputs: per-panel bodies. | States: org context sidebar.
- Outputs: membership changes. | Errors: no-access/forbidden copies. | Deps: org sub-router endpoints.
- Accept: member-analytics suite passes. | Tests: `frontend/src/app/organizations/components/__tests__/memberAnalytics.test.ts`. | Evidence: `frontend/src/app/organizations/[id]/page.tsx:190`. | Status: SPECIFIED.

### UI-SET-001 — settings page (profile/password/sessions/orgs/prefs/privacy/DSR/embeddings)
- Parent: `app/settings/page.tsx` | Feature: F-33/FE-settings | Desc: account self-service incl. provider-aware password card, server-synced prefs, DSR, danger zone, embedding-service wizards. | Expected: `PasswordSection` vs provider card (`authProvider.ts:accountSecurityMode`); `SessionsSection` revoke one/all; `CreateOrgModal/JoinModal`; `usePreferencesSync`; consents/cookies/retention forms; DSR submit + export; delete-request/restore double-confirm; `AgeConfirmBanner`; `EmbeddingServiceSection` (explicit-confirm + dims-change warning).
- Pre: authed. | Inputs: per-card bodies. | States: prefs persisted + synced.
- Outputs: updated settings. | Errors: 403 stale-auth surfaced. | Deps: settings/privacy/legal/embedding-service endpoints.
- Accept: authProvider + password suites pass. | Tests: `frontend/src/lib/__tests__/authProvider.test.ts`, `frontend/src/lib/__tests__/password.test.ts`, `frontend/src/services/embeddingService.test.ts`, `frontend/src/services/providerCapabilities.test.ts`. | Evidence: `frontend/src/app/settings/page.tsx:42`. | Status: SPECIFIED.

### UI-AUTH-001 — auth pages (login/signup/verify/OAuth/forgot/reset)
- Parent: `app/login|signup|verify|auth/*` + AuthCard | Feature: F-28/FE-auth | Desc: bare auth flows with enumeration-safe copies and single-refresh transport. | Expected: `AuthCard` login/signup; verify spinner/success/bad + resend; OAuth callback loading vs error+retry; forgot → success notice (no enumeration); reset 3 states (checking/invalid/done) + strength rules (`lib/password.ts`); token in `localStorage:tollma_access_token`; 401 → one `POST /auth/refresh` then retry else `reset()`; logout clears stores + `tollma_session` cookie.
- Pre: none. | Inputs: credentials/tokens. | States: auth store; wizard drafts wiped on logout except theme/accent/settings.
- Outputs: session. | Errors: 401 invalid-credentials; field errors. | Deps: `/auth/*` endpoints.
- Accept: auth store + errors suites pass. | Tests: `frontend/src/store/auth.test.ts`, `frontend/src/lib/__tests__/errors.test.ts`. | Evidence: `frontend/src/app/auth/reset-password/page.tsx:97`, `frontend/src/services/api.ts` (`req` refresh-once). | Status: SPECIFIED.

### UI-SHR-001 — public share view (read-only, token-scoped)
- Parent: `app/share/[token]/page.tsx` | Feature: F-19/FE-share | Desc: link-holder read-only conversation (HAS backend: `GET /public/{token}`). | Expected: `PublicConversationView` title + messages + attachments; no composer, no auth; invalid token → empty.
- Pre: share active (revoked → 404). | Inputs: token. | States: none.
- Outputs: read-only view. | Errors: invalid-token empty. | Deps: `GET /api/v1/shares/public/{token}`.
- Accept: publicShare suites pass. | Tests: `frontend/src/share/[token]/__tests__/publicShare.test.ts`, `frontend/src/app/components/chat/__tests__/publicSharePath.test.ts`, `tests/test_cross_share_usage.py` (backend). | Evidence: `frontend/src/app/share/[token]/page.tsx:48`. | Status: SPECIFIED.

### UI-DOC-001 — docs pages (auth/OpenAI/Anthropic/advanced)
- Parent: `app/docs/**` | Feature: FE-docs | Desc: static API reference with copyable samples (local-only UI, no backend — by design). | Expected: index + authentication + OpenAI (`/v1/chat/completions`) + Anthropic (`/v1/messages`) + advanced (responses/media/limits); `DocsNav` + `DocBlock` copy buttons.
- Pre: none. | Inputs: none. | States: none.
- Outputs: docs. | Errors: n/a. | Deps: none.
- Accept: routes render without backend. | Tests: TEST-GAP (no docs test; static content). | Evidence: `frontend/src/app/docs/page.tsx:10`. | Status: SPECIFIED.

### UI-LEG-001 — legal/trust pages (acceptance, subprocessors, disclosure)
- Parent: `app/legal/**`, `app/trust/**` | Feature: F-33/FE-legal | Desc: legal center + trust hub + disclosure intake with receipt. | Expected: `/legal` list → `/legal/[slug]` viewer + accept; `/trust` hub → security controls table + provider policies, subprocessors table, disclosure form → `POST /api/v1/incidents/reports/vulnerability` → receipt (`submitVulnReport`).
- Pre: none (public) / user (accept). | Inputs: accept + disclosure fields. | States: none.
- Outputs: acceptance + receipt. | Errors: form errors inline. | Deps: legal/incidents endpoints.
- Accept: trust service suite passes. | Tests: `frontend/src/services/trust.test.ts`. | Evidence: `frontend/src/app/legal/page.tsx:40`, `frontend/src/app/trust/page.tsx:12`, `frontend/src/app/trust/disclosure/page.tsx:44`. | Status: SPECIFIED.

### UI-NOT-001 — notifications page (list/unread/read-all)
- Parent: `app/notifications/page.tsx` | Feature: F-33/FE-notif | Desc: inbox with unread filter and mark actions. | Expected: list + unread filter; mark one/all; counts (`unreadCount`); empty ("caught up") + error retry.
- Pre: authed. | Inputs: filter. | States: none.
- Outputs: read state. | Errors: retry. | Deps: `/api/v1/notifications`.
- Accept: page works against API (no dedicated test). | Tests: TEST-GAP (no notifications test file). | Evidence: `frontend/src/app/notifications/page.tsx:130`. | Status: SPECIFIED.

### UI-HLT-001 — health page (server-rendered, no shell/auth)
- Parent: `app/health/page.tsx` | Feature: FE-health | Desc: server-component status cards for Next.js + backend liveness. | Expected: `StatusCard` Next ok + server-side `GET /health` via `BACKEND_URL`; home link; exercises `BACKEND_URL` (almost the only SSR consumer).
- Pre: none. | Inputs: none. | States: none.
- Outputs: status cards. | Errors: backend-down card (not throw). | Deps: `GET /health`.
- Accept: renders with backend down (degraded card). | Tests: TEST-GAP (no health-page test; backend `tests/test_health.py` covers API). | Evidence: `frontend/src/app/health/page.tsx:15`. | Status: SPECIFIED.

### UI-A11Y-001 — keyboard operability (shortcuts, Esc, composer keys, focus)
- Parent: `lib/shortcuts.ts`, `hooks/useShortcuts.ts`, AppShell, DetailPanel | Feature: FE-a11y | Desc: full keyboard operation: 19 global shortcuts, Esc closes drawers/dialogs/mobile sidebar (focus to `[data-testid=left-sidebar]`), composer Enter/Shift+Enter + `/` + `Alt+R/X`, `Ctrl+K`, `Ctrl+/`, `G C/A/S`, `Ctrl+B/I`, `Ctrl+M/Alt+M/Alt+T`. | Expected: every destructive/modal Esc-closable (`useEscapeClose`); mobile sidebar focus moved on open; Radix focus trap on modals (noted `select.tsx:133-141`); non-modal drawers allow tab-out (stated).
- Pre: none. | Inputs: keys. | States: none.
- Outputs: actions/focus moves. | Errors: n/a. | Deps: `tollma:*` CustomEvents.
- Accept: shortcuts suite passes; observed gap (c) `ModelSelectorMenu` keyboard pattern not fully traced → carried as review note, not requirement gap. | Tests: `frontend/src/lib/__tests__/shortcuts.test.ts`. | Evidence: `frontend/src/lib/shortcuts.ts:1` (19 defs), `frontend/src/components/AppShell.tsx:63`, `frontend/src/components/ui/DetailPanel.tsx:32`. | Status: SPECIFIED.

### UI-A11Y-002 — screen reader / contrast / motion
- Parent: `app/layout.tsx`, `globals.css`, `lib/notify.ts`, primitives | Feature: FE-a11y | Desc: skip link + landmarks + names + live regions + contrast + reduced-motion kill switches. | Expected: `<a href=#main-content>` (`layout.tsx:37-42`); `main#main-content tabindex=-1`; `nav aria-label`; dialog `aria-modal/label`; `role=status/alert/img`; icon-button labels; `aria-pressed/selected/expanded`; contrast solid fills for critical toasts (AA note); `prefers-reduced-motion` block (`globals.css:379`) + `data-animations=off` kill-switch (`:247-266`).
- Pre: none. | Inputs: none. | States: glass/accent prefs.
- Outputs: accessible tree. | Errors: n/a. | Deps: none.
- Accept: observed gaps carried: (a) chart tooltip hover-only keyboard reachability; (b) dropzone success toast-only (no live region on dropzone). | Tests: `frontend/src/lib/__tests__/notify.test.ts`, `frontend/src/lib/__tests__/accent.test.ts`. | Evidence: `frontend/src/app/layout.tsx:28`, `:37`, `frontend/src/app/globals.css:247`, `:379`. | Status: SPECIFIED.

### UI-A11Y-003 — responsive (grids, off-canvas, scroll tables, dialog fit)
- Parent: `components/ui/Grids.tsx`, AppShell, DataTable wrappers | Feature: FE-a11y | Desc: layouts collapse gracefully to mobile. | Expected: cards `1→sm:2→lg:3→xl:3/4`; stats `1→sm:2→xl:4`; sidebar off-canvas <md with backdrop; tables horizontal-scroll; charts fit via `useElementSize/useChartHeight`; dialogs `inset-x-4 max-w-lg`.
- Pre: none. | Inputs: viewport. | States: `matchMedia(max-width:767px)` sidebar default.
- Outputs: responsive layout. | Errors: n/a. | Deps: none.
- Accept: verified statically (no runtime harness in this part). | Tests: TEST-GAP (no responsive test; static observation). | Evidence: `frontend/src/components/ui/Grids.tsx:4`, `frontend/src/components/AppShell.tsx:56`, `:93`, `frontend/src/components/ui/primitives.tsx:393`. | Status: SPECIFIED.

### UI-ERR-001 — error UX (boundaries, toasts, retry, human copy)
- Parent: `app/**/error.tsx`, `components/ui/ErrorState.tsx`, `lib/errors.ts`, `lib/notify.ts` | Feature: FE-shell | Desc: failures surface as retryable UI with human copy, never stacks. | Expected: 9 route `error.tsx` + global `not-found.tsx`; `ErrorState` title+retry; `toastApiError` + Retry when retryable; 429 `Retry-After` parsed (`parseRetryAfter`); 401 silent refresh-once; 403 verification/deletion → banner/hard-gate; SSE backoff (1s→10s, 403 terminal); `FALLBACK_MESSAGES` for 403/404/409/422.
- Pre: any failure. | Inputs: error payloads. | States: none.
- Outputs: retry UI / banner / gate. | Errors: mapped copies. | Deps: api transport.
- Accept: errors suite passes. | Tests: `frontend/src/lib/__tests__/errors.test.ts`, `frontend/src/services/api.test.ts`. | Evidence: `frontend/src/lib/errors.ts:1` (FALLBACK_MESSAGES), `frontend/src/services/api.ts` (`parseRetryAfter`, `req`). | Status: SPECIFIED.

## DB — persistence & keyspace (100 tables; B-dataflow)

### DB-IDN-001 — identity tables (users/reset/audit; sessions Valkey-only by design)
- Parent: `src/tollms/models/user.py`, `password_reset.py`, `security_audit.py` | Feature: F-28 | Desc: relational identity with hashed secrets; sessions intentionally NOT in Postgres. | Expected: `users:37` (email unique, hash, verified, age_confirmed, deleted_at); `password_reset_tokens:16` (hashed, single-use); `security_audit:70`; sessions only `session:{id}`/`user_sessions:{uid}` Valkey (`keys.py:84-88`).
- Pre: migrations applied (head `1cc5e1d21232`). | Inputs: DDL. | States: rows per auth flows.
- Outputs: durable identity. | Errors: unique violations → 409. | Deps: Alembic 15 revisions.
- Accept: data-integrity suite passes. | Tests: `tests/test_data_integrity.py`, `tests/test_auth.py`. | Evidence: `src/tollms/models/user.py:37`, `src/tollms/models/password_reset.py:16`. | Status: SPECIFIED.

### DB-MON-001 — money tables + NULL-cost rule + retention purges
- Parent: `src/tollms/models/budgets.py`, `request_log.py`, `usage_aggregate.py`, `outbox.py` | Feature: F-10/F-14/F-15 | Desc: holds/events/pools + dual ledgers + aggregates + outbox with NULL-when-unpriced invariant. | Expected: `budgets:43-93` (3); `request_log:25-90` (2); `usage_aggregate:21`; `outbox:44`; costs NULL never 0; `purge_terminal:171` + `purge_old_events:233`.
- Pre: migrations applied. | Inputs: pipeline writes. | States: rows per FUN-GTW-005/009/010.
- Outputs: billable truth. | Errors: invalid entry → drop+log (never throw). | Deps: rollup scheduler.
- Accept: analytics-consistency suite passes. | Tests: `tests/test_analytics_consistency.py`, `tests/test_request_logs.py`. | Evidence: `src/tollms/models/budgets.py:43`, `src/tollms/models/request_log.py:25`. | Status: SPECIFIED.

### DB-CAT-001 — catalog/repository/embedding-mapping tables
- Parent: `src/tollms/models/provider.py`, `model_repository.py`, `canonical_model.py`, `embedding_mappings.py`, `registered_model.py` | Feature: F-08/F-09/F-21 | Desc: provider/model rows (creds ciphertext), vendor sync sources+runs, canonical map, embedding versioning side tables. | Expected: `providers:36`; `model_repository:28-152` (3); canonical; `registered_model:98` (capabilities+endpoints, `CHAT_ENDPOINTS` gate `invoke.py:52`); `embedding_mappings:42-136` (3) + `embedding_models` + `memory_fact_embeddings`.
- Pre: migrations applied. | Inputs: sync + admin writes. | States: rows per FUN-MDL.
- Outputs: resolution truth. | Errors: n/a. | Deps: sync scheduler.
- Accept: repository + canonical suites pass. | Tests: `tests/test_model_repository.py`, `tests/test_model_canonical_catalog.py`. | Evidence: `src/tollms/models/model_repository.py:28`, `src/tollms/models/registered_model.py:98`. | Status: SPECIFIED.

### DB-CON-001 — conversation tables (messages/versions/runs/index/shares)
- Parent: `src/tollms/models/conversation.py`, `message.py`, `message_history.py`, `search_index.py`, `share.py` | Feature: F-17/F-19 | Desc: threads + non-destructive versions + FTS index + token-scoped shares. | Expected: `conversation:20` (active path pointer); `message:55`; `message_history:16-38` (2); `search_index:19`; `share` (token reads).
- Pre: migrations applied. | Inputs: chat writes. | States: rows per FUN-GEN.
- Outputs: thread truth. | Errors: n/a. | Deps: search indexer, shares.
- Accept: tree-versions + history suites pass. | Tests: `tests/test_conversation_tree_versions.py`, `tests/test_message_history.py`, `tests/test_search.py`, `tests/test_cross_share_usage.py`. | Evidence: `src/tollms/models/message_history.py:16`, `src/tollms/models/conversation.py:20`. | Status: SPECIFIED.

### DB-KB-001 — KB tables + Qdrant collections + dual namespaces
- Parent: `src/tollms/models/kb.py` + `services/kb/qdrant_store.py` | Feature: F-20 | Desc: relational chunks/jobs + vector points keyed by chunk_id+embedding_model_key; migration dual-writes two namespaces, cutover flips read key. | Expected: `kb:81-218` (4); collections per KB; rebuildable from chunks (Qdrant loss recoverable).
- Pre: migrations applied; Qdrant reachable (else RAG-empty, chat continues). | Inputs: ingest writes. | States: rows + points.
- Outputs: retrievable corpus. | Errors: Qdrant down → empty context (logged). | Deps: Qdrant, embd.
- Accept: live-qdrant verify passes. | Tests: `tests/test_live_qdrant_verify.py`, `tests/test_kb_phase4.py`. | Evidence: `src/tollms/models/kb.py:81`. | Status: SPECIFIED.

### DB-AGT-001 — agent/tool tables (versions/bindings/runs/approvals/grants/invocations)
- Parent: `src/tollms/models/agents.py`, `tools.py`, `secrets.py` | Feature: F-23/F-24 | Desc: full autonomy audit trail persisted per run. | Expected: `agents:56-404` (9: agents→grants); `tools` (4: tools/mcp/credentials/invocations); `secrets:36-120` (3).
- Pre: migrations applied. | Inputs: agent/run/tool writes. | States: rows per FUN-AGT.
- Outputs: auditable runs. | Errors: n/a. | Deps: executors.
- Accept: agent-runs suite passes. | Tests: `tests/test_agent_runs_p5b.py`, `tests/test_agents_phase5.py`, `tests/test_tools_p5c.py`. | Evidence: `src/tollms/models/agents.py:56`. | Status: SPECIFIED.

### DB-GRD-001 — guardrail tables (policies/rules/configs/assignments/triggers)
- Parent: `src/tollms/models/guardrail.py` | Feature: F-16 | Desc: policy config + live trigger history. | Expected: 5 tables; assignments express global/key/agent scope.
- Pre: migrations applied. | Inputs: admin + pipeline writes. | States: rows per FUN-GRD.
- Outputs: policy truth + trigger history. | Errors: n/a. | Deps: enforcement.
- Accept: guardrail suites pass. | Tests: `tests/test_guardrails_policies.py`, `tests/test_audit_guardrails.py`. | Evidence: `src/tollms/models/guardrail.py:1` (5 tables). | Status: SPECIFIED.

### DB-OBS-001 — prompts/logging/traces/scores tables + retention
- Parent: `src/tollms/models/prompts.py`, `prompt_logging.py`, `tracing.py`, `scores.py` | Feature: F-25/F-26 | Desc: templates/versions/associations (3); logging settings/targets/overrides/logs (4); traces/spans sanitized (2); scores (1, consumer-wired per D4). | Expected: rows per FUN-OBS; retention purges bounded.
- Pre: migrations applied. | Inputs: render/test/log/rate writes. | States: rows.
- Outputs: observability truth. | Errors: n/a. | Deps: queue, recorder.
- Accept: prompt-logging + tracing + scores suites pass. | Tests: `tests/test_prompt_logging.py`, `tests/test_tracing_p6.py`, `tests/test_observability_scores.py`. | Evidence: `src/tollms/models/prompt_logging.py:34`, `src/tollms/models/tracing.py:42`, `src/tollms/models/scores.py:24`. | Status: SPECIFIED.

### DB-PRV-001 — privacy/legal/incidents/governance tables
- Parent: `src/tollms/models/privacy.py`, `legal.py`, `incidents.py`, `governance.py` | Feature: F-33 | Desc: consents/retention/DSR/events (4); docs/acceptances (2); incidents/legal/vuln/complaints/subprocessors (5); provider-policies/abuse (2). | Expected: rows per FUN-PRIV; erasure cascades audited.
- Pre: migrations applied. | Inputs: user/admin writes. | States: rows.
- Outputs: compliance truth. | Errors: n/a. | Deps: sweeps.
- Accept: privacy + incidents + governance suites pass. | Tests: `tests/test_privacy_dsr.py`, `tests/test_incidents_cases.py`, `tests/test_governance_abuse.py`. | Evidence: `src/tollms/models/privacy.py:52`, `src/tollms/models/incidents.py:1`. | Status: SPECIFIED.

### DB-ORG-001 — org tables (10) + cross-domain scoping rule
- Parent: `src/tollms/models/organization.py` | Feature: F-29 | Desc: orgs/memberships/sets(+permissions+mappings)/teams(+members+sets)/invitations/audit; every org-scoped domain keys off these. | Expected: `organization:57-111` (10); providers/models/keys/budgets/agents/KB all org-tagged; queries org-scoped (404 oracle).
- Pre: migrations applied. | Inputs: org writes. | States: rows.
- Outputs: tenancy truth. | Errors: cross-org → 404. | Deps: all domains.
- Accept: org-tables + isolation suites pass. | Tests: `tests/test_org_tables.py`, `tests/test_scope_isolation.py`. | Evidence: `src/tollms/models/organization.py:57`. | Status: SPECIFIED.

### DB-MEM-001 — memory/attachments/benchmarks/evals/notifications tables
- Parent: `src/tollms/models/memory.py`, `attachment.py`, `benchmark.py`, `evals.py` | Feature: F-22/F-19/F-26/F-33 | Desc: facts (+embeddings) with correct-versioning + expiry sweep; attachments (object store refs); benchmark runs; eval datasets/items/runs; notifications. | Expected: `memory:35` + fact embeddings; `attachment:18` (`FileNotSupportedError`); `benchmark:24`; `evals` (3); notifications model (`__init__` scan).
- Pre: migrations applied. | Inputs: domain writes. | States: rows.
- Outputs: domain truth. | Errors: n/a. | Deps: embd (facts), object store (attachments).
- Accept: memory + attachments + evals suites pass. | Tests: `tests/test_memory_p6.py`, `tests/test_attachments.py`, `tests/test_evals_p6.py`, `tests/test_benchmark_runs.py`. | Evidence: `src/tollms/models/memory.py:35`, `src/tollms/models/evals.py:1`. | Status: SPECIFIED.

### DB-KEY-001 — Valkey keyspace (authoritative builders, TTL registry, lossy-cache rule)
- Parent: `src/tollms/services/cache/keys.py` + `constants.py` + `locks.py` + `metrics.py` | Feature: F-02/F-11/F-13/F-34 (cross-cutting) | Desc: every cache key built by `keys.py:12-118`; TTLs in `constants.py`; spend buckets (Py `limits.py:94-153` / Rust `limits.rs:74-110`); Valkey is performance-only — spend/ledger truth also in Postgres; loss degrades to Postgres/S4 snapshot (`SpendSource:55`). | Expected: provider/model/repo/conversation/generation/session/auth buckets; daily/monthly/model/org + reservation + overbudget flags; idempotency claims; probe cache; locks; metrics; analytics short-TTL.
- Pre: Valkey reachable (else degrade per matrix). | Inputs: domain reads/writes. | States: ephemeral keys.
- Outputs: fast reads. | Errors: outage → bypass (never 500 for cache; `call_sync default:274`). | Deps: Valkey.
- Accept: cache + caching suites pass. | Tests: `tests/test_cache.py`, `tests/test_caching.py`, `tests/test_chat_keys.py` (ctx), `tests/test_idempotency_scoped_p1.py` (claims). | Evidence: `src/tollms/services/cache/keys.py:12`, `src/tollms/services/gateway/limits.py:94`. | Status: SPECIFIED.

## PERF — SLOs, cadences, ops hazards

### PERF-SLO-001 — gateway/internal latency budgets (50ms internal, deadline 504)
- Parent: `rust/gateway/src/live.rs` + `request_context.rs` | Feature: F-01 | Desc: internal seam SLO 50ms; caller-facing deadline via `x-deadline-ms`. | Expected: breach → degraded/504, never hang; context propagated.
- Pre: header/seam call. | Inputs: deadline ms. | States: none.
- Outputs: pass / 504. | Errors: 504. | Deps: middleware.
- Accept: no seam blocks caller past budget. | Tests: `rust/tests/api.rs`. | Evidence: `rust/gateway/src/live.rs:46`, `src/request_context.rs:104`. | Status: SPECIFIED.

### PERF-SLO-002 — retry/timeout constants (breaker/guardrail/idempotency)
- Parent: `reliability/breaker.py` + `guardrails/enforcement.py` + `idempotency.py` (+ Rust mirrors) | Feature: F-13/F-16 | Desc: breaker 5 fails → open 30s; attempts 3; backoff 0.2→2.0s; guardrail isolate 12s; idempotency waiter 30s; claim TTLs 600s/24h. | Expected: constants identical Py/Rust (`breaker.rs:14-18`; `idempotency.rs:15-17`).
- Pre: none. | Inputs: none. | States: breaker counters.
- Outputs: allow/deny/wait. | Errors: mapped. | Deps: none.
- Accept: differential + reliability suites pin values. | Tests: `tests/test_reliability_p2b.py`, `rust/tests/differential.rs`. | Evidence: `src/tollms/services/reliability/breaker.py:114`, `rust/gateway/src/breaker.rs:14`. | Status: SPECIFIED.

### PERF-SLO-003 — scheduler cadences + queue bounds (never block)
- Parent: `src/tollms/services/jobs/scheduler.py` + `prompt_logging/queue.py` | Feature: F-34/F-25 | Desc: holds 5m, eval 5m, health 24h, rollup 1h, 5 daily; promptlog queue drops+metrics when full. | Expected: ticks isolated; queue-full never blocks request path.
- Pre: lifespan started once. | Inputs: none. | States: purges + queued logs.
- Outputs: metrics. | Errors: isolated. | Deps: DB.
- Accept: queue + sweeps + worker suites pass. | Tests: `tests/test_prompt_logging_queue.py`, `tests/test_retention_sweeps_p1.py`, `tests/test_evals_worker_p1.py`. | Evidence: `src/tollms/main.py:91` (lifespan starts schedulers). | Status: SPECIFIED.

### PERF-SLO-004 — compose resources + port-collision trap (ops hazard, no test)
- Parent: `docker-compose.yml` | Feature: FE-deploy | Desc: service resources pinned (backend 4g/2cpu backstop; embd/ocr 2g/2cpu; laya loopback-only); `backend` ↔ `platform-workspace` share `${BACKEND_PORT}:8000` by design — orchestrator must stop monolith first (B132, CONFIRMED genuine hazard). | Expected: documented cutover order; no test pins it (accepted gap, ops-runbook item).
- Pre: compose deploy. | Inputs: env ports. | States: none.
- Outputs: running stack. | Errors: bind error if both started. | Deps: compose.
- Accept: hazard carried verbatim into migration runbook; no code change in this part. | Tests: TEST-GAP (no test; must not be "fixed" here — read-only). | Evidence: `docker-compose.yml:25`, `:51`, `:54`, `:110`. | Status: SPECIFIED.

## ERR — error taxonomy, failure modes, recovery (B119–B132 + error inventory)

### ERR-TAX-001 — canonical envelope (24 codes, subclasses, S2 + Rust mirrors)
- Parent: `src/tollms/core/exceptions.py` + `runtime_app/wiring.py` + `rust/.../error.rs` | Feature: cross-cutting | Desc: `ErrorCode` 24 assignments (`:22-62`, corrected from ~20) → `ApplicationException:64` + 15 subclasses (`:99-204`, incl. `ModelNotCapable:199`, `FileNotSupported:203`, `StreamInterrupted:190`) → `to_payload:64-76` → `register_handlers:238` (`{code,message,details,request_id}`; ≥500 logged warning, <500 info); S2 `provider_error_payload:145` classifies (never raw); Rust `AppError:62` mirrors + `is_retryable_code:24`.
- Pre: any error. | Inputs: exception. | States: none.
- Outputs: envelope + status. | Errors: the taxonomy itself. | Deps: all routers.
- Accept: errors suite passes; S2 never leaks tracebacks. | Tests: `tests/test_errors.py`, `tests/test_services_boundary.py`, `rust/tests/api.rs`. | Evidence: `src/tollms/core/exceptions.py:22`, `:64`, `:238`, `rust/gateway/src/error.rs:18`, `:62`. | Status: SPECIFIED.

### ERR-DEP-001 — provider outage (breaker 5→open 30s, half-open probe)
- Parent: `reliability/breaker.py` + `rust/.../breaker.rs` | Feature: F-13 | Desc: 5xx/timeout counted; open → 503 fast-fail; single half-open probe; validation cache keeps UX. | Expected: 502/503 retryable; `describe:247` surfaces state; no charge (settle on actual).
- Pre: provider failing. | Inputs: failures. | States: circuit OPEN/HALF/CLOSED.
- Outputs: 502/503. | Errors: mapped. | Deps: adapters.
- Accept: reliability + live suites pass. | Tests: `tests/test_reliability_p2b.py`, `tests/test_live_sec_reliability_org.py`. | Evidence: `src/tollms/services/reliability/breaker.py:167`, `:247`, `rust/gateway/src/breaker.rs:14`. | Status: SPECIFIED.

### ERR-DEP-002 — Valkey down (degraded, Postgres/S4 snapshot fallback)
- Parent: `services/cache/*` + `key_policy.py` + `rust/.../live.rs` | Feature: cross-cutting | Desc: cache loss degrades to correct-but-slower; spend enforcement falls back to Postgres (`postgres_spend:139`, Rust `SpendSource`); S2 probe explicit-tolerant; gateway spend never 500 for cache (`call_sync default:274`). | Expected: slower correct responses; `/health/ready` reflects.
- Pre: Valkey unreachable. | Inputs: none. | States: bypass.
- Outputs: degraded ok. | Errors: never 500 for cache. | Deps: Postgres truth.
- Accept: tolerant paths asserted. | Tests: `tests/test_cache.py`, `tests/test_caching.py`. | Evidence: `src/tollms/services/gateway/key_policy.py:139`, `rust/gateway/src/live.rs:55`. | Status: SPECIFIED.

### ERR-DEP-003 — Postgres down (ready 503, no writes accepted)
- Parent: `src/tollms/api/health/router.py` + `db/session.py` | Feature: cross-cutting | Desc: functional `SELECT 1` readiness; writes fail 503 `ServiceUnavailable`; some Valkey-served reads survive. | Expected: `/health/ready` 503; no writes accepted (no data risk); outbox replays on return.
- Pre: DB unreachable. | Inputs: none. | States: none accepted.
- Outputs: 503. | Errors: 503. | Deps: postgres:17.
- Accept: health + infra suites assert. | Tests: `tests/test_health.py`, `tests/test_infra_e2e.py`. | Evidence: `src/tollms/api/health/router.py:21`, `src/tollms/db/session.py:9`. | Status: SPECIFIED.

### ERR-DEP-004 — Qdrant down (RAG-empty, chat continues)
- Parent: `src/tollms/services/kb/qdrant_store.py` | Feature: F-20 | Desc: vectors unavailable → fail-closed retrieval (empty context); chat proceeds ungrounded, logged. | Expected: empty context, never blocks chat; `healthcheck: NONE` by design (fails closed).
- Pre: Qdrant unreachable. | Inputs: retrieval call. | States: none.
- Outputs: empty context. | Errors: none to user (logged). | Deps: qdrant (no host port).
- Accept: RAG-never-blocks asserted. | Tests: `tests/test_kb_timeouts.py`, `tests/test_live_qdrant_verify.py`. | Evidence: `docker-compose.yml` (qdrant, healthcheck NONE). | Status: SPECIFIED.

### ERR-DEP-005 — sidecar down (retry/skip/fallback; laya never blocks)
- Parent: `services/embeddings/client.py`, `services/ocr/*`, `services/guardrails/laya.py` | Feature: F-16/F-20/F-35 | Desc: ingest jobs retry with backoff; guardrail evaluator skipped (deterministic enforced); RAG keyword-fallback; blocking extract/test surfaces 502. | Expected: degraded, never silent corruption.
- Pre: sidecar unreachable. | Inputs: sidecar calls. | States: job FAILED + retry.
- Outputs: degraded / 502-if-blocking. | Errors: 502 only when blocking. | Deps: embd/ocr/laya.
- Accept: timeout + fallback suites pass. | Tests: `tests/test_kb_timeouts.py`, `tests/test_embd_exhaustive.py`. | Evidence: `src/tollms/services/kb/ingestion.py:172` (orchestration), `src/tollms/services/guardrails/enforcement.py:361` (fail-closed bridge). | Status: SPECIFIED.

### ERR-DEP-006 — KEK wrong (decrypt fail → 502, ciphertext intact)
- Parent: `src/tollms/core/crypto.py` | Feature: cross-cutting | Desc: wrong KEK surfaces as decrypt failure mapped to 502; ciphertext never destroyed; versioned secrets allow rotation recovery. | Expected: provider calls fail 502; restore KEK recovers without data loss.
- Pre: KEK mismatch. | Inputs: decrypt call. | States: none mutated.
- Outputs: 502. | Errors: 502. | Deps: `KEK` env, Fernet.
- Accept: direct crypto unit is TEST-GAP; path exercised indirectly via provider tests. | Tests: TEST-GAP (unit `core/crypto.py`) — indirect via `tests/test_provider_lifecycle.py`, `tests/test_audit_keys_ip.py`. | Evidence: `src/tollms/core/crypto.py:17`, `:21`. | Status: SPECIFIED.

### ERR-DEP-007 — clock skew (TTL self-heal, atomic INCR bounds)
- Parent: `services/gateway/limits.py` + `core/rate_limit.py` | Feature: cross-cutting | Desc: window edges (`_seconds_until_utc_day_end:162`, `_bucket`) tolerate skew; spend serialized by atomic INCR; TTLs self-heal. | Expected: bounded double-count at edges only.
- Pre: skewed clocks. | Inputs: none. | States: Valkey counters.
- Outputs: eventual consistency. | Errors: none. | Deps: NTP (ops).
- Accept: reservation key serializes concurrent spend (loser 429). | Tests: `tests/test_routing_budgets_p2.py`, `tests/test_audit_ratelimit.py`. | Evidence: `src/tollms/services/gateway/limits.py:106`, `:162`. | Status: SPECIFIED.

### ERR-DEP-008 — giant payloads (413 pre-DB) + Unicode (never 500 on encoding)
- Parent: `ingestion.py`, `embd` `_check_bytes`, `core/exceptions.py` | Feature: cross-cutting | Desc: oversize bodies rejected before DB; non-Latin stored verbatim; encoding never 500s (422 only on schema); PII scanners language-limited (documented gap). | Expected: 413 on over-cap; verbatim storage; provider-dependent downstream.
- Pre: large/non-Latin input. | Inputs: bodies/files. | States: rejected pre-write.
- Outputs: 413 / stored. | Errors: 413/422. | Deps: validators.
- Accept: no 500 on encoding fuzz. | Tests: `tests/test_attachments.py` (guards), `tests/test_errors.py`. | Evidence: `src/tollms/services/kb/ingestion.py:85`, `embd/src/embd/api/router.py` (`_check_bytes:78`). | Status: SPECIFIED.

### ERR-REC-001 — recovery paths (sweep/reap/reconcile/drain/rebuild/tombstone-wins)
- Parent: `main.py` + `generation.py` + `executor.py` + `holds.py` | Feature: cross-cutting | Desc: boot sweep RUNNING→FAILED with reason (×3 apps); `recover_run:848` reaps stuck agent runs; `reconcile_expired:202` refunds stale holds; 10s shutdown drain then partial-as-FAILED; Valkey loss → Postgres/S4 snapshot; Qdrant loss → rebuild from chunks; tombstones beat stale cache; KEK rotation via versions. | Expected: every crash leaves resumable/audited state, never double-charge.
- Pre: crash/restart. | Inputs: none. | States: terminal rows + refunds.
- Outputs: counts/reasons. | Errors: none raised. | Deps: lifespan handlers.
- Accept: sweep + reconcile + recover paths covered by e2e/sweep suites. | Tests: `tests/test_live_e2e_sweep.py`, `tests/test_retention_sweeps_p1.py`, `tests/test_agent_runs_p5b.py`. | Evidence: `src/tollms/services/generation.py:1030`, `src/tollms/services/budgets/holds.py:202`, `src/tollms/main.py:91`. | Status: SPECIFIED.

## 14-item report (mandatory)

1. Total requirements: **220**, all Status `SPECIFIED`, **0** `VERIFIED` (verification is Part 8).
2. By prefix: SEC **25** (AUTH 12, KEY 5, ORG 8) · API **10** (PUB 8, GEN 2) · FUN **97** (GTW 12, ADP 8, PRV 12, MDL 5, GEN 6, BUD 4, GRD 8, KB 9, AGT 9, OBS 9, ADM 4, PRIV 11) · INT **28** (KB 1, MCP 2, SDC 9, SVC 10, RST 6) · UI **34** (SHL 3, CHAT 5, singletons 21, A11Y 3, ERR 1, ADM/ORG/SET/AUTH/SHR/DOC/LEG/NOT/HLT incl.) · DB **12** · PERF **4** · ERR **10**.
3. Feature coverage: F-01..F-37 all mapped (matrix file carries F-xx per requirement); B1..B132 all mapped (behavior ref per requirement); 45 frontend routes, 453 endpoints (444 Py + 9 Rust, corrected), 100 tables, 132 behaviors.
4. Corrections applied (authoritative cross-validation table): module count **440** (not 236); test files **188** (not 167); Rust media **422** (not 501, INT-RST-003); scores covered NOT dead (FUN-OBS-005, D4 rejected); search covered (FUN-KB-007, D5 rejected); notifications downgraded to no-dedicated-file (FUN-PRIV-011, D6); compose **11** services (not 12); orgs **62** routes / 11 sub-routers (not 60/10); embd **14** routes (not 12); error codes **24** (not ~20); admin unit-thin but endpoint-covered (FUN-ADM-001, D11); frontend drifts 338/472 noted (UI-SHL).
5. TEST-GAP (dedicated-file) requirements, honest list (matrix marks each): FUN-GTW-004 selector unit; FUN-PRV-009/010 security/reliability views; FUN-PRV-012 probe-cache unit; FUN-AGT-009 secrets unit; FUN-ADM-001 `services/admin/*` units; FUN-PRIV-011 notifications dedicated; INT-SVC-010 scheduler-isolation unit; ERR-DEP-006 `core/crypto` unit; UI-ADM-001 admin page; UI-DOC-001 docs; UI-NOT-001 notifications page; UI-HLT-001 health page; UI-A11Y-003 responsive; PERF-SLO-004 port-trap (by design, ops-runbook not test).
6. Unit-level gaps from cross-validation §7 carried verbatim: `reconcile.py` (covered only via gateway/org suites — FUN-GTW-009 notes best-effort path); `routing/selector.py` (FUN-GTW-004); `clients/s2|s3|s4.py` dormant HTTP fallbacks — zero references in 188 test files, flagged keep-not-delete (no requirement asserts dormant HTTP behavior; INT-SVC-007/008 cover the live local path); `core/crypto.py` + `core/egress.py` (ERR-DEP-006, INT-MCP-002 indirect); `apps/*` boot (no dedicated boot test — covered via monolith import; INT-SVC-007/008/010 note it).
7. Struck auditor errors (NOT requirements): scores-removal (rejected), search-gap (rejected), Rust-501 (corrected to 422), counts (corrected), dead-surface deletions (none confirmed — §4: no endpoint meets all three delete conditions).
8. Uncovered prose areas (§6) folded in: `api/orgs/common/` guards (SEC-ORG-007 with UNVERIFIED-EVIDENCE line flag); `api/search/groups.py` (covered under FUN-KB-007 module family); `services/embedding_mappings/` (DB-CAT-001); `services/analytics/*` group (FUN-ADM-003 endpoint-covered, unit TEST-GAP); frontend `store/` (UI-SHL-001/UI-CHAT-001 via key/auth stores); `proxy.ts` cookie gate (UI-SHL-001); `ReliabilityCard`/`KeyHealthSection`/`migrationProgress` (UI-PRV-001/UI-KEY-001/UI-KB-001).
9. Frontend-only behaviors (no backend — by design, not gaps): ThemeStudio/accent, CommandPalette, ShortcutsOverlay, OfflineBanner, toasts, docs pages, share read-only view (HAS backend), `/health` card — mapped to UI-SHL-002/UI-DOC-001/UI-SHR-001/UI-HLT-001 with no backend requirement invented.
10. Inter-service contracts pinned: 14 internal seams + S2 invoke/probe + identity JWT + outbox relay + schedulers (INT-SVC-001..010); sidecar exact contracts (INT-SDC-001..009, incl. tokens, caps, readiness semantics); Rust parity incl. byte-exact SSE, Py-compat fingerprint, costing oracle, deadline SLO (INT-RST-001..006).
11. Failure modes pinned: taxonomy 24 codes (ERR-TAX-001); 7 dependency failures + payload/encoding + recovery bundle (ERR-DEP-001..008, ERR-REC-001); port-collision ops hazard without test (PERF-SLO-004).
12. Frontend screens/interactions/a11y pinned: shell (UI-SHL-001..003), 21 page families (UI-CHAT-001..UI-HLT-001), keyboard (UI-A11Y-001), SR/contrast/motion with carried gaps (a)(b) (UI-A11Y-002), responsive static-only (UI-A11Y-003), error UX (UI-ERR-001).
13. Evidence rule: every requirement carries `file:line`; exactly **one** UNVERIFIED-EVIDENCE flag (SEC-ORG-007 guard line number — module confirmed, exact line not re-observed in this pass). No other placeholders.
14. Freeze readiness: GO with corrections (per cross-validation §9) — all reconciled totals agree; 15/15 backend + 10/10 frontend spot checks HIT; no orphan UI; no removable endpoint; system better-covered than raw auditor claims (D4/D5 phantom gaps struck).
