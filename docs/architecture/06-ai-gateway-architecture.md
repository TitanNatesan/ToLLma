# 06 — AI Gateway Architecture (Rust Edge + Python Fallback Edge)

## Scope and responsibility

The edge gateway is the untrusted ingress for external `/v1/*` API traffic and exposes a minimal in-app non-stream chat route on the Rust edge. It enforces API-key identity/policy, rate and budget limits, idempotency, deterministic guardrails, model resolution/pricing, credential ref minting, provider invocation, SSE framing, costing, ledger append, and settlement/refund. It holds **no database engine** and no durable state; all persistence and credential authority is delegated to `platform-workspace` HTTP seams and provider bytes to `provider-runtime`.

Two edges exist today:

| Edge | Service/port | Status | Surface |
|---|---|---|---|
| **Rust edge** | `gateway` `:8101` | Live authoritative edge (chat-first) | `GET /health`, `/health/live`, `/health/ready`, `/health/cache`; `POST /v1/chat/completions` (+SSE), `/v1/responses`, `/v1/messages`, `GET /v1/me`, `GET /v1/models`, `POST /api/v1/gateway/chat` (non-stream JSON); media endpoints return 422 `not_implemented` |
| **Python fallback** | `gateway-python-legacy` `:8103` | Retained fallback/burn-in edge | Full `/v1/*` including media, `/api/v1/gateway/*` streaming/cancel/status/reattach, `/api/v1/chat/*`, `/api/v1/chat/attachments`, storage-backed session chat |

The Rust edge is the production edge target for `/v1/chat/completions`, `/v1/responses`, `/v1/messages`, `/v1/models`, `/v1/me`. `POST /v1/agents/{id}/invoke` is platform-origin-only and intentionally absent on Rust. Media route handlers remain on the Python edge until cutover authorization; no Rust media implementation exists.

## Boot, startup readiness, and shutdown

- **Configuration (`rust/gateway/src/config.rs`)**: `ENVIRONMENT` must be a known value (`local`, `dev`, `test`, `staging`, `prod`, `production`, or `prod*`); unknown values refuse boot. `SERVICE_JWT_SECRET` is required at boot (empty/missing bails before bind). In `prod*`, placeholder/blank `SERVICE_JWT_SECRET` and `INTERNAL_SERVICE_TOKEN` also refuse boot (fail-closed). Malformed `INTERNAL_SERVICE_TOKEN` refuses boot in every environment; blank off-prod is allowed but internal calls fail with 503.
- **Startup readiness gate (`main.rs`)**: before binding, the gateway probes Valkey PING plus one GET per required downstream (`invoke` → provider-runtime, `broker`/`catalog` → platform-workspace) with 2s timeout. Unreachable required downstream logs a warning and exits non-zero — the gateway never serves degraded from boot. Disabled cache (`CACHE_ENABLED=false`) counts as satisfied. Steady-state degradation is per-request.
- **Health endpoints (`routes.rs`)**: `/health` and `/health/live` always 200; `/health/cache` reports Valkey reachable/degraded (still 200); `/health/ready` returns 503 unless Valkey (when cache enabled) and all three downstream probes are reachable.
- **Graceful shutdown**: serve future and OS signal (SIGTERM/Ctrl-C) raced; after signal, graceful trigger fires and drains in-flight connections within a 25s budget (below compose 30s `stop_grace_period`). Timed-out in-flight SSE streams cancel; no settle-after-shutdown.

## Request pipeline

```text
request_context middleware (X-Request-ID, deadline)
  → ingress translator (OpenAI Chat / Responses / Anthropic Messages)
  → key auth (Authorization Bearer or x-api-key; hash-only wire)
  → key policy (owner status, enabled/expiry, IP rules, model permissions)
  → spend check (BrokerSnapshot or Valkey fallback) + budget/pool checks
  → limits reservation (fixed windows + micro-USD spend counters)
  → idempotency claim (optional Idempotency-Key)
  → model-entry / pricing-snapshot
  → deterministic guardrails + remote guardrail-eval
  → credential-mint (vault:s3-cred:* single-use 60s ref)
  → provider-runtime POST /internal/v1/invoke
  → SSE framing (OpenAI / Anthropic / Responses) or JSON response
  → costing + ledger-append + prompt-log-append
  → budget-settle or refund (reconcile counters)
```

### Key authentication and policies

- `routes.rs` accepts `Authorization: Bearer <raw-key>` or `x-api-key`; a non-blank `x-api-key` wins, matching Python precedence. Raw keys are hashed with SHA-256 and sent to `GET/POST /internal/v1/key-context`; raw key material is never stored/logged/cached.
- Live key contexts are cached in-process (`HttpPorts.key_cache`, key `tollma:gateway:keyctx:<sha256>`, cap `KEY_CACHE_CAP=10_000`, TTL 30s). Cache hits still reflect valid contexts ≤30s old; platform invalidates its own Valkey context cache immediately. Cold misses / dependency errors map to 401 only for genuinely invalid credentials; transport/5xx errors map to 503 `DATABASE_ERROR`.
- IP allow/deny rules: deny wins; if rules exist and client IP is missing/unparseable, request is denied. Client IP comes from `X-Forwarded-For` only when direct peer is loopback/private or listed in `TRUSTED_PROXIES`; otherwise direct peer IP. Missing peer never elects XFF.
- Org-scoped keys resolve only their own org (`org_ids=[key.org_id]` for model-entry; personal keys omit scope); cross-org visibility returns 404 at platform seams.

### Limits and reservation protocol (`limits.rs`, `services/gateway/limits.py`)

Valkey keys (prefix `tollma:apilim:`):
- Fixed epoch-aligned windows: `rpm`, `rph`, `rpd`, `tpm`, `tpd` per key; optional per-model scope `model:{provider}:{model}`; window lengths 60/3600/86400s; `Retry-After` computed to window edge.
- Spend counters in integer **micro-USD** (1e-6; `to_micros` rounds up via ceiling so estimates never under-reserve): `spend:{period}` (period folds `budget_reset_days`), `spend:d:{YYYY-MM-DD}`, `spend:m:{YYYY-MM}`, per-model spend, org spend.
- Reservation slot `reserve:{provider}:{model}:{request_id}` (fallback legacy key without request_id) TTL 3600s. Check increments token/cost counters by estimate; if readable spend + estimate exceeds cap, deny 403 and roll back own reservation.
- `record_usage` reconciles counters to actuals (INCRBY delta clamped at zero); post-call overage never denies but sets `overbudget` flag (Valkey TTL to next UTC day), which makes subsequent `check_request` deny 403.
- **Fail polarity:** unreadable rate/spend counters fail **open** (log warning; availability over throttling); budgets are hard while readable; Postgres cap backstop (`key_policy.postgres_deny`) runs on capped keys before Valkey limits; ledger writes are always fail-closed. This matches Python `limits.py` and `key_policy.py`.

### Spend source and fallback polarity

`HttpPorts` selects `SpendSource` at boot based on `SPEND_SNAPSHOT_URL` (`live.rs`, `config.rs`):

- **`BrokerSnapshot { url }`** when `SPEND_SNAPSHOT_URL` is a valid `http(s)` URL (compose pins `http://platform-workspace:8000/internal/v1/spend-snapshot`). Spend reads call `GET /internal/v1/spend-snapshot?scope_type=key&scope_id=…` through platform-workspace. A 200 response with `spent_usd: "0"` is a valid zero balance; transport errors, non-2xx, or non-string payloads return 503 (never silent zero).
- **`ValkeyFallback { cache }`** when the URL is unset/blank (pre-cutover fallback; logs a loud warning at startup and per use). It reads the lifetime period counter using a single `MGET` (`Cache::read_many_raw`):
  - missing counter (`None`) = **zero spend** (fresh key is not an outage);
  - corrupt/unparseable counter = **503** (fail closed; never zero, never second read);
  - read failure/outage = **503** (fail closed).
  Fallback conservative semantics over-estimate windowed spend (lifetime counter) so it can only over-deny, never under-deny.
- **`Misconfigured`** when URL is set but malformed: startup warning and spend gate fails closed with 503 until fixed or unset.

### Idempotency (`idempotency.rs`, `services/reliability/idempotency.py`)

`Idempotency-Key` optional; shape `^[A-Za-z0-9:_\-.]{1,128}$` (bad shape → 422). Claims are fingerprint-bound per key scope in Valkey. Winner executes; mismatched fingerprint → 422; in-flight duplicate waits (up to 30s) then 409 `Conflict`; completed duplicate replays stored outcome with zero provider I/O and zero accounting touch. Media outcomes >256 KiB are not replayable and are documented in accepted risks (same-key retry can re-execute/re-bill).

### Guardrails

Deterministic scans are ported into the edge (`guardrails.rs`) with compiled-once regexes (secret patterns, prompt injection, tool risk), resolved per policy with fail-open semantics unless a blocking policy demands `block`. Remote evaluators (Laya, LLM, moderation, JEV) remain remote calls through `POST /internal/v1/guardrail-eval`; remote failures stay fail-open unless an applied blocking pre policy has `failure_action == block`. Guardrail catalog resolution in Rust currently returns no local policies (`policies()` staged), so guardrail evaluation runs via the platform seam. See [`../design/guardrails/README.md`](../design/guardrails/README.md).

### Credentials

The edge never decrypts or persists provider secrets. It requests a short-lived `credential_ref` from platform (`POST /internal/v1/credential-mint`, TTL 60s) and passes only that ref in `POST /internal/v1/invoke`. `provider-runtime` redeems the ref; raw credentials stay server-side. If credentials are invalid/unknown, both fresh miss and cached hit return 401 `UNAUTHENTICATED` (no 502-on-invalid-credential path).

### Costing (`costing.rs`, `services/gateway/costing.py`)

- Prices are per-1M tokens as Decimal strings on the wire; micro-USD only in Valkey counters. `rust_decimal` is used for all money math in Rust (never `f64`).
- `calculate(tokens, prices)`: prompt totals are inclusive of cache/reasoning tokens; input cost bills uncached prompt remainder; cache read/write bill explicit discounted rates; reasoning bills explicit reasoning rate or output rate; output bills non-reasoning completion portion. `priced=false` (all rates zero) → money fields null downstream, never `$0`.
- Pricing pin: `models.dev:<updated_at>` when repository-priced, `registered-model` when only provider-model price applied, null unknown; history never re-prices.
- Missing provider token counters trigger text-based estimation and `usage_estimated=true`; identical inputs produce identical output (differential parity via `rust/gateway/tests/costing_oracle.rs` and `differential.rs`).

### Wire/SSE contracts (`sse.rs`, `translate.rs`, `error.rs`)

- SSE framing is byte-compatible with Python for OpenAI Chat (`data: {...}\n\n` + `[DONE]`), Anthropic Messages events, and OpenAI Responses events. `sse_bytes.rs` / `sse_formats.rs` + vectors prove compatibility.
- Error envelope matches Python exactly; `ErrorCode` is screaming-snake; retryable codes are timeouts/rate-limit/unavailable/stream-interrupt/database/cache/unknown; 429/503 include `Retry-After`; provider raw status/code are preserved additively as `provider_status`/`provider_code` for diagnostics only.
- Retry policy: bounded 3 attempts, safe codes only, never after first client-visible byte; per-family call timeouts clamped by request deadline (`OPENAI/CUSTOM` 120s, `ANTHROPIC` 120s, `GEMINI/VERTEX` 180s, `BEDROCK` 300s). Breaker `guarded_call` records success/failure; stream failure after bytes stops retries.

### Service identity and internal calls (`service_auth.rs`, `live.rs`)

Every internal call sends `X-Request-ID`, split `X-Service-Name`/`X-Service-Version`, and `Authorization: Bearer <INTERNAL_SERVICE_TOKEN>` or a short-lived HS256 service JWT (`SERVICE_JWT_SECRET`, 60s TTL; cached ≤30s). No headerless internal calls exist. `DEBUG`/secrets never appear in Debug output (`<redacted>`, URL host scrubbed).

### Deterministic routing configuration

Key routing config (`key_routing_configs`, `routing_decisions`, API `/api/v1/keys/{id}/routing`) uses `services/routing/selector.py`: allow-list → capability filter → strategy (`cost` = price then context, `quality` = context window, `latency` = smaller window static proxy) → explicit override (override wins over strategy/capabilities but never outside allow-list; rejected override returns no selection with recorded reason). Decisions are append-only (`routing_decisions`). Rust gateway production path currently resolves the explicit model named by the request; selector integration remains part of the Python gateway/public gateway routing flow.

## Rust module map and tests

Modules: `main.rs`, `config.rs`, `routes.rs`, `request_context.rs`, `translate.rs`, `limits.rs`, `costing.rs`, `idempotency.rs`, `store.rs`, `live.rs`, `upstream.rs`, `providers.rs`, `guardrails.rs`, `breaker.rs`, `sse.rs`, `service_auth.rs`, `error.rs`, `lib.rs`.

Tests: unit tests across modules; integration suites `rust/gateway/tests/api.rs` (ingress/auth/policy/idempotency/SSE/guardrail/broker), `differential.rs` (contract fixtures + guardrails + fingerprint + SSE), `costing_oracle.rs`, `sse_bytes.rs`, `sse_formats.rs`, `hold_lifecycle.rs`, `valkey_faults.rs`, `prod_config.rs`; vectors under `rust/gateway/tests/vectors/`; contract fixtures under `docs/migration/contracts/fixtures/`.

## Known limitations

- Rust edge is chat-first: images/video 422 by design; in-app streaming/cancel/reattach and attachments are Python-only.
- Guardrail policy resolution in Rust is staged (`policies()` empty); live policy evaluation goes through the platform seam.
- Key-context cache can lag key policy edits up to ~30s; platform caches invalidate immediately.
- Pre-auth `/v1/*` flood guard proposed in old security materials is not implemented in Rust; rate limiting begins after key authentication.
- Valkey outage makes rate windows and idempotency fail open (accepted design polarity); budgets fail closed only when counters are readable (and spend snapshot/fallback failures are 503).
- See [`../security/security-limitations.md`](../security/security-limitations.md) and [`../design/usage-and-billing/README.md`](../design/usage-and-billing/README.md) for detailed risk decisions.
