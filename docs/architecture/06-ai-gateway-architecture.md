# 06 — AI Gateway Architecture (Rust Edge)

## Scope and responsibility

The Rust edge gateway is the untrusted ingress for the **authoritative public LLM chat edge** (`/v1/chat/completions`, `/v1/responses`, `/v1/messages`, `/v1/models`, `/v1/me`) and exposes a minimal API-key non-stream in-app chat route (`POST /api/v1/gateway/chat`). It enforces API-key identity/policy, operational rate limits, idempotency, guardrail evaluation, model resolution/pricing, credential ref minting, canonical accounting reserve/finalize/refund, provider invocation through `provider-runtime`, SSE framing, and costing. It holds **no database engine** and no durable state; all persistence, canonical accounting, and credential authority is delegated to `platform-workspace` HTTP seams and provider bytes to `provider-runtime`.

ToLLma currently runs **two authoritative public API edges** (intentional cutover split):

| Public edge | Service/port | Status | Surface |
|---|---|---|---|
| **Public LLM chat edge** | Rust `gateway` `:8101` | Live authoritative public LLM chat ingress | `GET /health`, `/health/live`, `/health/ready`, `/health/cache`; `POST /v1/chat/completions` (+SSE), `/v1/responses`, `/v1/messages`, `GET /v1/me`, `GET /v1/models`, `POST /api/v1/gateway/chat` (non-stream JSON); media endpoints return 422 `not_implemented` |
| **Public media API edge** | `platform-workspace` `:8000` (`api/public_gateway`) | Live authoritative public media API | `POST /v1/images/generations`, `/v1/images/edits`, `/v1/videos/generations` with direct-PostgreSQL API-key auth, own key-policy/guardrail/idempotency/accounting pipeline, canonical provider-runtime invoke |

Platform `:8000` also serves all in-app streaming/reattach/cancel/status/attachments/chat pickers and public agent invoke (`POST /v1/agents/{id}/invoke`, platform-origin-only and intentionally absent on Rust). The retired `gateway-python-legacy` edge (`:8103`) is removed; no Python public LLM chat gateway exists. Both public edges converge on canonical `provider-runtime` execution and canonical PostgreSQL accounting, but their admission/policy/guardrail/idempotency implementations are separate (Rust vs Python). **Policy-drift risk and cross-edge parity contract-test ownership** are tracked architectural limitations/roadmap items (see [`TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md`](TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md) §13.3/§14.1 and [`../reference/roadmap.md`](../reference/roadmap.md)); changes to key policy, guardrail hooks, idempotency, or error shapes must update both edges and both test surfaces.

## Boot, startup readiness, and shutdown

- **Configuration (`rust/gateway/src/config.rs`)**: `ENVIRONMENT` must be a known value (`local`, `dev`, `test`, `staging`, `prod`, `production`, or `prod*`); unknown values refuse boot. `SERVICE_JWT_SECRET` is required at boot (empty/missing bails before bind). In `prod*`, placeholder/blank `SERVICE_JWT_SECRET` and `INTERNAL_SERVICE_TOKEN` also refuse boot (fail-closed). Malformed `INTERNAL_SERVICE_TOKEN` refuses boot in every environment; blank off-prod is allowed but internal calls fail with 503.
- **Startup readiness gate (`main.rs`)**: before binding, the gateway probes Valkey PING plus one GET per required downstream (`invoke` → provider-runtime, `broker`/`catalog` → platform-workspace) with 2 s timeout. Unreachable required downstream exits non-zero — the gateway never serves degraded from boot. Disabled cache (`CACHE_ENABLED=false`) counts as satisfied. Steady-state degradation is per-request.
- **Health endpoints (`routes.rs`)**: `/health` and `/health/live` always 200; `/health/cache` reports Valkey reachable/degraded (still 200); `/health/ready` returns 503 unless Valkey (when cache enabled) and the invoke/broker/catalog probes are reachable.
- **Graceful shutdown**: serve future and OS signal (SIGTERM/Ctrl-C) raced; after signal, graceful trigger fires and drains in-flight connections within a 25 s budget (below compose 30 s `stop_grace_period`). Timed-out in-flight SSE streams cancel; no settle-after-shutdown.
- **Legacy config setting**: `SPEND_SNAPSHOT_URL` is still accepted/validated for compatibility (compose pins the legacy URL), but spend reads now use canonical `POST /internal/v1/accounting/snapshot` on the platform base. The legacy `GET /internal/v1/spend-snapshot` endpoint has no production caller (compatibility shim).

## Request pipeline

```text
request_context middleware (X-Request-ID, deadline)
  → ingress translator (OpenAI Chat / Responses / Anthropic Messages)
  → key auth (Authorization Bearer or x-api-key; hash-only wire)
  → idempotency claim (optional Idempotency-Key)
  → gate (ordered):
      key policy (owner status, enabled/expiry, IP rules)
      → owner-scoped POST /internal/v1/model-entry (scoped 404 deny; fallback registered pricing)
      → model allow-list by canonical row UUIDs
      → canonical accounting reserve POST /internal/v1/accounting/reserve
      → operational Valkey rate limits (tollma:apilim:*; denial releases hold)
      → credential-mint (vault:s3-cred:* single-use 60s ref; failure releases hold)
  → guardrail pre (POST /internal/v1/guardrail-eval; block releases hold)
  → provider-runtime POST /internal/v1/invoke (single logical invoke; JSON or SSE)
  → costing + canonical finalize POST /internal/v1/accounting/finalize
      (transactional usage_ledger + hold terminal + outbox + legacy projections)
  → guardrail post (non-stream may withhold; stream audit-only)
  → prompt-log append (POST /internal/v1/prompt-log-append, fail-open)
  → response (JSON or SSE close)
```

### Key authentication and policies

- `routes.rs` accepts `Authorization: Bearer <raw-key>` or `x-api-key`; a non-blank `x-api-key` wins, matching Python precedence. Raw keys are hashed with SHA-256 and sent to `POST /internal/v1/key-context`; raw key material is never stored/logged/cached.
- Live key contexts are cached in-process (`HttpPorts` local cache keyed `tollma:gateway:keyctx:<sha256>`, cap `KEY_CACHE_CAP=10_000`, TTL 30 s). **Before serving any cached hit the gateway checks Valkey revocation tombstone (`tollma:keytomb:<hash>`) and platform context invalidation/version (`tollma:apikey:<hash>`); if the store check is unavailable it fails closed 503.** Revocation and policy invalidation take effect immediately on cached hits (non-revoked valid entries still served locally for ≤30 s). Cold misses/dependency errors map to 401 only for genuinely invalid credentials; transport/5xx errors map to 503 `DATABASE_ERROR`.
- IP allow/deny rules: deny wins; if rules exist and client IP is missing/unparseable, request is denied. On the Rust edge, forwarding headers (`X-Forwarded-For` leftmost, else `X-Real-IP`) are honored **only** when the direct socket peer is explicitly listed in `TRUSTED_PROXIES` (exact IP or CIDR, comma-separated, read live); unset means no peer is trusted, including loopback/private Compose bridge peers (deliberate no implicit private trust). Otherwise the direct socket peer IP is used. Missing peer never elects forwarding headers. (Python platform proxy trust is separate and documented in [`../security/security-controls.md`](../security/security-controls.md).)
- Org-scoped keys resolve only their own org (`org_ids=[key.org_id]` for model-entry; personal keys omit scope); cross-org visibility returns scoped 404 at platform seams.

### Operational limits (`limits.rs`, `services/gateway/limits.py`)

Valkey keys (prefix `tollma:apilim:`) are **operational only**: fixed epoch-aligned rate windows (`rpm/rph/rph/rpd/tpm/tpd`) per key with optional per-model scope; `Retry-After` computed to window edge. Money limits, budget caps, and pools are NOT enforced by Valkey counters anymore — they are enforced atomically by canonical PostgreSQL accounting reserve. Denials return 403/429 via the backend taxonomy; a rate denial releases the already-reserved hold. Unreadable rate windows fail open per operating policy; accounting remains fail-closed.

### Canonical accounting integration

- `HttpPorts` implements the `Accounting` port over `POST /internal/v1/accounting/{reserve,finalize,refund,snapshot}` with service auth and `X-Request-ID`/body request-id binding.
- **Reserve** is transactional/idempotent and checks key lifetime/daily/monthly/reset-window caps and org/model/user/key pools against `usage_ledger` + open holds; inserts a durable `budget_holds` row with TTL/default 300 s. DB/accounting failure → 503 fail-closed before provider I/O.
- **Finalize** is transactional/idempotent: locks the hold, validates request_id/fingerprint/status, writes one `usage_ledger` row (unknown pricing → cost NULL), transitions hold to terminal status (including zero-usage refund semantics), stages same-transaction `outbox_events`, and writes legacy projections (`api_request_logs`/`request_logs`). Success is never returned unless finalize committed.
- **Refund** releases a held reservation with the canonical zero-usage ledger/projection outcome for failed/cancelled paths. **Snapshot** backs `/v1/me` and any spend display (ledger actuals + open holds).
- Legacy endpoints (`/internal/v1/spend-snapshot`, `/budget-reserve`, `/budget-settle`, `/budget-refund`, `/pool-check`, `/ledger-append`) remain compatibility shims with no Rust production caller (see service connection architecture §8.6).

### Idempotency (`idempotency.rs`, `services/reliability/idempotency.py`)

`Idempotency-Key` optional; shape `^[A-Za-z0-9:_\-.]{1,128}$` (bad shape → 422). Claims are fingerprint-bound per key scope in Valkey. Winner executes; mismatched fingerprint → 422; in-flight duplicate waits (up to 30 s) then 409 `Conflict`; completed duplicate replays stored outcome with zero provider I/O and zero accounting touch. Media outcomes >256 KiB are not replayable and are documented in accepted risks (same-key retry can re-execute/re-bill; public media idempotency lives on platform). On Valkey outage claims fail open (accepted risk) while cached key-context revocation/invalidation checks fail closed.

### Guardrails

Deterministic scans are ported into the edge (`guardrails.rs`) with compiled-once regexes; policy resolution/evaluation live behind `POST /internal/v1/guardrail-eval` because local `PolicySource::policies()` is staged empty. Remote evaluator failures stay fail-open unless an applied blocking pre policy has `failure_action == block`. Platform evaluation parses LLM-judge output strictly: invalid/unparseable/malformed judge output raises `GuardrailEvaluationError`, so policy `failure_action` (allow fallback vs fail-closed block) and `failure_kind` decide rather than a fabricated allow. Pre blocks return 403 category-only and release the canonical hold; non-stream post can withhold a blocked `buffer_then_inspect` result; stream post is audit-only. See [`../design/guardrails/README.md`](../design/guardrails/README.md).

### Credentials

The edge never decrypts or persists provider secrets. It requests a short-lived `credential_ref` from platform (`POST /internal/v1/credential-mint`, TTL 60 s) after the canonical hold exists and passes only that ref in `POST /internal/v1/invoke` (minted once per logical invoke; `provider-runtime` owns provider retries so the single-use ref is not refreshed/retried by the edge). `provider-runtime` redeems the ref via `POST /internal/v1/credential/redeem`; raw credentials stay server-side. If credential mint fails, the hold is refunded and the request fails closed 503. Invalid credentials map to 401 `UNAUTHENTICATED` (no 502-on-invalid-credential path).

### Provider invocation and retries

- The edge makes **exactly one logical invoke** to `provider-runtime` per request (`/internal/v1/invoke` JSON non-stream or SSE stream). `ReqwestUpstream` performs no retries; provider retries/circuit breaker are owned by the runtime's canonical execution core. The Rust breaker remains fast-fail/record only (`guarded_call(..., 1, false, ...)`), so duplicate provider attempts are never made at the edge.
- Timeouts: provider family timeout from catalog provider type or identifier hint (`OPENAI`/`CUSTOM` 120 s, `ANTHROPIC` 120 s, `GEMINI`/`VERTEX` 180 s, `BEDROCK` 300 s); explicit inbound `X-Deadline-Ms` clamps, otherwise the family timeout governs and the request budget extends to it for downstream accounting/ledger calls. Internal timeout default 50 s, clamped by remaining deadline.
- Provider errors are classified by runtime with typed `ProviderHTTPError` mapping (401/403→`INVALID_CREDENTIALS`, 404→`MODEL_NOT_FOUND`, 402→`PROVIDER_ERROR` non-retryable with fixed sanitized message `provider payment required`, 429→`RATE_LIMITED`, timeout→`TIMEOUT`, 5xx→`MODEL_UNAVAILABLE`) preserving additive `provider_status`/`provider_code`; raw provider bodies/messages never reach clients verbatim.

### Costing (`costing.rs`, `services/gateway/costing.py`)

- Prices are per-1M tokens as Decimal strings on the wire; `rust_decimal` is used for all money math in Rust (never `f64`). Wire decimal strings carry cost into canonical accounting; PostgreSQL `usage_ledger` stores authoritative money; legacy projections keep legacy column shapes.
- `calculate(tokens, prices)`: prompt totals are inclusive of cache/reasoning tokens; input cost bills uncached prompt remainder; cache read/write bill explicit discounted rates; reasoning bills explicit reasoning rate or output rate; output bills non-reasoning completion portion. `priced=false` (all rates zero) → money fields `NULL` downstream, never `$0`.
- Pricing pin: `models.dev:<updated_at>` when repository-priced, `registered-model` when only provider-model price applied, null unknown; history never re-prices.
- Missing provider token counters trigger text-based estimation and `usage_estimated=true`; identical inputs produce identical output (differential parity via `rust/gateway/tests/costing_oracle.rs` and `differential.rs`).

### Wire/SSE contracts (`sse.rs`, `translate.rs`, `error.rs`)

- SSE framing is byte-compatible with Python for OpenAI Chat (`data: {...}\n\n` + `[DONE]`), Anthropic Messages events, and OpenAI Responses events. Vectors prove compatibility. **Rust OpenAI Chat streaming always emits a terminal finish chunk with non-null `finish_reason` before the usage chunk and `[DONE]`:** provider-supplied reason preserved; text-only fallback `stop`, tool calls `tool_calls`, Anthropic `tool_use` normalized to `tool_calls`; `sse_formats` vectors updated.
- Error envelope matches Python exactly; `ErrorCode` is screaming-snake; retryable codes are timeouts/rate-limit/unavailable/stream-interrupt/database/cache/unknown; 429/503 include `Retry-After`; provider raw status/code are preserved additively as `provider_status`/`provider_code` for diagnostics only. Unknown model returns HTTP 404 `MODEL_NOT_FOUND` (generic unmatched routes remain `NOT_FOUND`). Provider 402 maps to non-retryable `PROVIDER_ERROR` with fixed sanitized message `provider payment required` (raw body dropped). Error messages are sanitized (secret shapes redacted/truncated) in Rust and provider error classification.
- Request-id/error/health sanitization is implemented in Rust (`error.rs`, `request_context.rs`, `routes.rs`) to prevent secret/URL/credential leakage.

### Service identity and internal calls (`service_auth.rs`, `live.rs`)

Every internal call sends `X-Request-ID`, split `X-Service-Name`/`X-Service-Version`, and `Authorization: Bearer <INTERNAL_SERVICE_TOKEN>` or a short-lived HS256 service JWT (`SERVICE_JWT_SECRET`, 60 s TTL; cached ≤30 s **keyed by service identity (`sub`)** so one token source can present distinct identities without cross-identity reuse). Platform seams enforce exact `gateway` identity allowlist; runtime invoke/probe enforce exact `gateway`/`platform-workspace` allowlist with header/body/JWT/request-id binding. `DEBUG`/secrets never appear in Debug output (`<redacted>`, URL host scrubbed).

### Deterministic routing configuration

Key routing config (`key_routing_configs`, `routing_decisions`, API `/api/v1/keys/{id}/routing`) uses `services/routing/selector.py`: allow-list → capability filter → strategy (`cost` = price then context, `quality` = context window, `latency` = smaller window static proxy) → explicit override (override wins over strategy/capabilities but never outside allow-list; rejected override returns no selection with recorded reason). Decisions are append-only (`routing_decisions`). Rust gateway production path resolves the explicit model named by the request; selector integration remains part of the Python gateway/public gateway routing flow.

## Rust module map and tests

Modules: `main.rs`, `config.rs`, `routes.rs`, `request_context.rs`, `translate.rs`, `limits.rs`, `costing.rs`, `idempotency.rs`, `store.rs`, `live.rs`, `upstream.rs`, `providers.rs`, `guardrails.rs`, `breaker.rs`, `sse.rs`, `service_auth.rs`, `error.rs`, `lib.rs`.

Tests: unit tests across modules; integration suites `rust/gateway/tests/api.rs` (ingress/auth/policy/idempotency/SSE/guardrail/broker), `differential.rs` (contract fixtures + guardrails + fingerprint + SSE), `costing_oracle.rs`, `sse_bytes.rs`, `sse_formats.rs`, `hold_lifecycle.rs`, `valkey_faults.rs`, `prod_config.rs`; vectors under `rust/gateway/tests/vectors/`; contract fixtures under `docs/migration/contracts/fixtures/`.

## Known limitations

- Rust edge is chat-first: images/video 422 by design; public media API (`/v1/images/*`, `/v1/videos/generations`) is the authoritative `platform-workspace :8000` edge (`api/public_gateway`) with its own API-key policy/guardrail/idempotency/accounting pipeline; in-app streaming/cancel/reattach and attachments are also platform-owned.
- **Dual-edge policy-drift limitation:** Rust LLM chat edge and platform public media edge implement policy, guardrails, idempotency, operational limits, prompt-log capture, and error normalization separately; they share canonical provider-runtime execution and canonical PostgreSQL accounting, but no shared cross-edge policy engine. Cross-edge parity contract-test ownership is a roadmap follow-up (see [`TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md`](TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md) §13.3/§14.1).
- Guardrail policy resolution in Rust is staged (`policies()` empty); live policy evaluation goes through the platform seam.
- Local key-context cache (30 s TTL) checks Valkey revocation tombstone `tollma:keytomb:*` and platform context invalidation/version `tollma:apikey:*` on every cached hit and fails closed if the store is unavailable; revocation/policy invalidation is immediate, while valid non-revoked entries remain cached locally.
- Pre-auth `/v1/*` flood guard proposed in old security materials is not implemented in Rust; rate limiting begins after key authentication.
- Operational Valkey rate windows fail open on outage (accounting/money enforcement stays fail-closed in PostgreSQL); no mTLS (shared token + service JWT trust boundary).
- Legacy `SPEND_SNAPSHOT_URL` setting/compatibility seams remain for cutover compatibility but have no production caller.
- See [`../security/security-limitations.md`](../security/security-limitations.md) and [`../design/usage-and-billing/README.md`](../design/usage-and-billing/README.md) for detailed risk decisions.
