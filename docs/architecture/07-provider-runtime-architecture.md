# 07 — Provider Runtime Architecture

## Responsibility

`provider-runtime` (`backend/apps/runtime_app/`, compose `:8102`) is the internal execution engine that turns normalized internal requests into provider-specific HTTP calls and normalized results back to callers. It serves only two internal routes (plus health):

| Route | Contract | Caller |
|---|---|---|
| `POST /internal/v1/invoke` | `docs/migration/contracts/unified_provider_request.schema.json` → `provider_response` / `provider_stream_chunk` / `provider_error` | gateways + platform fallback |
| `POST /internal/v1/probe` | `docs/migration/contracts/probe.schema.json` | provider validation/discovery paths |
| `GET /health/live`, `GET /health/ready` | inline; ready reports `valkey: reachable|bypass` and never 503s on Valkey | compose probes/operators |

Auth: `require_internal_auth` shared Bearer (`INTERNAL_SERVICE_TOKEN`) + service identity validation (`require_service_identity`, accepts canonical callers and the documented compatibility prefix). Requests require `X-Request-ID`.

## Lifespan and data ownership

- Lifespan is Valkey-only: connect for probe-result caching, disconnect on exit. Fail-closed boot gates mirror other Python deployables (`ensure_prod_secrets`, `ensure_internal_service_token`, `ensure_prod_debug_off`).
- **No database engine, no table ownership, no schedulers, no generation state.** Credential resolution/redeem is HTTP-only against `platform-workspace` (`PLATFORM_BASE_URL` or `PLATFORM_WORKSPACE_BASE_URL`; compose defaults to `http://platform-workspace:8000`). `LocalCredentialProvider` retains constructor-compatible test seams but performs no DB reads.
- Probe results are cached in Valkey keyed by a sha256 fingerprint; successful and failed probes both cache; only validity + discovered metadata are stored, never secret material.

## Request execution

### Non-streaming `POST /internal/v1/invoke`

1. Validate body (`UnifiedProviderRequest` mirror of schema), `service_identity`, endpoint allowed (`check_endpoint`), and `stream` only on chat endpoints.
2. Resolve credentials via `CredentialProviderRouter.resolve(credential_ref, request_id, purpose="invoke")`. Expired refs → 404; malformed/unsupported → 422; seam failures → 503.
3. Build adapter via `default_adapter_factory(provider_type, endpoint, model_identifier, credentials)`, apply request tuning (temperature/top_p/max_tokens/reasoning/etc.).
4. For chat endpoints call `dispatch.call_endpoint(adapter, endpoint, provider_key, messages=...)` (which wraps `guarded_call` = circuit breaker + bounded retries); embeddings call `adapter.embed(inputs)`; other endpoint mappings dispatch to dedicated adapter methods.
5. Return `ProviderResponseBody` (text, token counters, images, normalized tool_calls, finish_reason) with `X-Request-ID`. Provider exceptions are classified into canonical error payload via `provider_error_payload`, never raw provider responses.

### Streaming `POST /internal/v1/invoke` (`stream: true`)

- `adapter.chat_stream` chunks are forwarded chunk-for-chunk as SSE `data:` JSON matching `StreamChunk` fields (`delta`, prompt/completion/total/cache_read/cache_write/reasoning tokens, images, tool_call_delta, finish_reason).
- Breaker `allow(provider_key)` checked before stream starts; open breaker returns normalized `MODEL_UNAVAILABLE` JSON.
- Mid-stream exception (except `CancelledError` on client disconnect, which propagates unwrapped) records breaker failure, logs a warning, and yields a canonical `interrupted` event (`STREAM_INTERRUPTED`, retryable=true, request id). No retry after bytes may have been delivered.
- Terminal usage finalization belongs to the caller/gateway; runtime adds nothing.

### Probe `POST /internal/v1/probe`

- Validates provider credentials and discovers models without persisting anything (`draft_validate` semantics).
- Accepts either inline `credentials` (used in memory, dropped) or a `credential_ref` resolved via the same `CredentialProvider` seam with purpose `probe`; mismatched provider type between ref and requested provider → 422.
- Probe errors are sanitized (`sanitize_validation_message`) so secret material never reaches responses/logs. Results cached in Valkey under a hashed key with TTL constants from `services/cache/constants.py`.

## Credential router and broker (DEF-QA-01 fix)

`backend/apps/runtime_app/credentials.py` defines the protocol and three implementations:

| Component | Ref form | Path |
|---|---|---|
| `CredentialProviderRouter` (default in `create_app`) | Dispatches by prefix: `vault:s3-cred:*` → `BrokerCredentialProvider`; everything else → `LocalCredentialProvider` | Injected via `app.state.credential_provider`; constructor seams preserved for tests |
| `BrokerCredentialProvider` | `vault:s3-cred:<rand>` | `POST {platform}/internal/v1/credential/redeem` with `{credential_ref, request_id, purpose}`; local expiry check before HTTP; 404/410 → NotFound; 403 → Forbidden; other non-200 → 503 |
| `LocalCredentialProvider` | `provider:<uuid>` | `POST {platform}/internal/v1/credential/resolve` with `{provider_id, request_id, purpose}`; same status mapping; HTTP-only |

Every resolution logs a purpose-only audit line (`credential.access request_id=… purpose=… provider_type=… source=…`), never material, args, or full ref. Single-use/binding enforcement lives platform-side (`GETDEL` consume + request binding in the credential seam). `INTERNAL_SERVICE_TOKEN` must be set for inter-service calls; missing token returns 503 per request.

## Providers and adapter dispatch

Six provider families (`backend/src/tollms/models/provider.py` `ProviderType`): `OPENAI`, `ANTHROPIC_MESSAGES`, `GEMINI`, `VERTEX_AI`, `BEDROCK_CONVERSE`, `CUSTOM`. Adapter resolution (`services/adapters/factory.py`):

- Provider family selects adapter family; the model's `primary_endpoint` (wire path) selects the adapter class; provider default applies when no model endpoint is available.
- OpenAI and CUSTOM implement all OpenAI endpoints: `responses`, `chat_completions`, `embeddings`, `images/generations`, `audio/transcriptions`, `audio/speech`, `video/generations`.
- Fixed-endpoint families: `ANTHROPIC_MESSAGES` → `messages`; `GEMINI`/`VERTEX_AI` → chat (Gemini adapter with Vertex variant); `BEDROCK_CONVERSE` → `converse`.
- `build_adapter` sets provider-family timeout from `services/reliability/breaker.provider_timeout`: OPENAI/CUSTOM 120s, ANTHROPIC 120s, GEMINI/VERTEX 180s, BEDROCK 300s.
- Adapters: `BaseProviderAdapter` (shared chat collect/stream/usage/tool-call accumulation, media), `openai.py`, `anthropic.py`, `gemini.py` (Gemini + Vertex), `bedrock.py`, `caching.py` (provider-aware prompt cache plans), `translators.py` (wire/UnifiedRequest translation), `unified.py` (`UnifiedRequest` internal shape).
- Egress validation: provider base URLs are validated by `core/egress.py::assert_safe_url` before persisting/probing (http(s) only, no userinfo, no private/loopback/link-local/metadata resolution; DNS pinned for request; redirects re-validated via `safe_join`). Non-prod dev exception: exact hostname `host.docker.internal` allowed only outside `prod`.

## Reliability

- `services/reliability/breaker.py`: per-provider circuit breaker (closed/open/half-open), `allow`, `on_success`, `on_failure`, `guarded_call` wrapping bounded retries (3 attempts, safe error codes only). Retries never occur after a client-visible byte.
- Idempotency (`services/reliability/idempotency.py`) is enforced at edge/gateway level, not provider-runtime; gateway handles replay/409/422 before invoking runtime.
- Streaming disconnect: adapter stream cancellation propagates; `CancelledError` not converted into error events.
- Provider health: `services/provider_health.py` supports daily validation and throttled failure-triggered revalidation; results feed `GET /api/v1/providers/{id}/reliability`.

## Internal dependencies

- `platform-workspace` — credential resolve/redeem, key/provider metadata (platform-owned reads), guardrail eval fallback.
- Valkey — probe-result cache only (bypass on outage, readiness reports `bypass`).
- Provider APIs — outbound HTTPS only (verified + SSRF guard).
- No Postgres connection at runtime; compose `depends_on` postgres/qdrant/embd/ocr/migrate reflects stack boot ordering rather than runtime data access.

## Tests

`backend/tests/runtime_contract/` (invoke/probe wire contracts, credential dispatch including `test_credential_dispatch.py` for router prefix dispatch), `backend/tests/boundary/`, adapter/validation/discovery suites, and gateway seam tests. See [`../design/providers-and-models/README.md`](../design/providers-and-models/README.md) for provider management and model routing details.
