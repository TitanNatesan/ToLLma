# 07 — Provider Runtime Architecture

## Responsibility

`provider-runtime` (`backend/apps/runtime_app/`, compose `:8102`) is the internal canonical provider execution boundary that turns normalized internal requests into provider-specific HTTP calls and normalized results back to callers. It serves two internal routes (plus health):

| Route | Contract | Caller |
|---|---|---|
| `POST /internal/v1/invoke` | `docs/migration/contracts/unified_provider_request.schema.json` → `provider_response` / `provider_stream_chunk` / `provider_error` (with additive endpoint/provider fields) | Rust `gateway` and `platform-workspace` (exact allowlist) |
| `POST /internal/v1/probe` | `docs/migration/contracts/probe.schema.json` | `gateway` and `platform-workspace` (validation/discovery/health) |
| `GET /health/live`, `GET /health/ready` | inline; ready reports `valkey: reachable|bypass` and never 503s on Valkey | compose probes/operators |

Auth: `require_internal_auth` shared Bearer (`INTERNAL_SERVICE_TOKEN`) or short-lived service JWT + exact service identity allowlist (`RUNTIME_INVOKE_ALLOWED`/`RUNTIME_PROBE_ALLOWED` = `gateway`, `platform-workspace`), with header `X-Service-Name`/`X-Service-Version` required, JWT `sub` bound to headers, body `service_identity` required/agreeing with headers and version, and `X-Request-ID` validated/normalized and bound to body `request_id` when a header is supplied (probe requires/validates a valid header if present and forwards request id through adapter probe). Legacy `s1-*`/prefix identities are not accepted.

## Lifespan and data ownership

- Lifespan is Valkey-only: connect for probe-result caching, disconnect on exit. Fail-closed boot gates mirror other Python deployables (`ensure_prod_secrets`, `ensure_internal_service_token`, `ensure_prod_debug_off`).
- **No database engine, no table ownership, no schedulers, no generation state, no sidecar/Qdrant/Postgres clients.** Credential resolution/redeem is HTTP-only against `platform-workspace` (`PLATFORM_BASE_URL` or `PLATFORM_WORKSPACE_BASE_URL`; compose defaults to `http://platform-workspace:8000`). Compose depends only on Valkey healthy.
- **Caller wiring contract:** Python callers of the canonical `provider_runtime` client require `PROVIDER_RUNTIME_BASE_URL`; embedded in-process canonical execution is allowed only with explicit `PROVIDER_RUNTIME_ALLOW_EMBEDDED=true` (tests/offline only). Missing URL without the opt-in fails closed: `platform-workspace` boot refuses (`ensure_provider_runtime_configured`) and the client raises `ConfigurationError`.
- Probe results are cached in Valkey keyed by a sha256 fingerprint (`tollma:s2:probe:<sha256>`); successful and failed probes both cache; only validity + discovered metadata are stored, never secret material.

## Request execution

### Non-streaming `POST /internal/v1/invoke`

1. Validate body (`UnifiedProviderRequest` schema with additive `provider_type`, `model_metadata`, `prompt_cache`), exact caller identity/request-id binding, endpoint allowed via `execution.check_endpoint` (all 10 endpoints: `chat_completions`, `responses`, `messages`, `converse`, `embeddings`, `images/generations`, `images/edits`, `audio/transcriptions`, `audio/speech`, `video/generations`), and `stream` only on chat endpoints.
2. Resolve credentials via `CredentialProviderRouter.resolve(credential_ref, request_id, purpose="invoke")`. Expired refs → 404; malformed/unsupported → 422; seam failures → 503.
3. Build adapter via `default_adapter_factory(provider_type, endpoint, model_identifier, credentials)`, apply request tuning (temperature/top_p/max_tokens/reasoning/prompt cache).
4. Execute through canonical `services/adapters/execution.py` (`run_unary` → `dispatch.call_endpoint`), which owns bounded provider retries and circuit-breaker outcomes for chat/embeddings/images/audio/video. Sampling params, tools, and tool_choice are forwarded unary and stream. Typed media results use `media`/`media_usage`; embeddings return typed `embeddings`.
5. Return `ProviderResponseBody` including type fields: `text`, `prompt_tokens`, `completion_tokens`, `total_tokens`, `cache_read_tokens`, `cache_write_tokens`, `reasoning_tokens`, `images`, `tool_calls`, `finish_reason`, plus additive `embeddings`/`media`/`media_usage`, with `X-Request-ID`. Provider exceptions are classified into canonical error payloads via `provider_error_payload` (typed `ProviderHTTPError` mapping 401/403→`INVALID_CREDENTIALS`, 404→`MODEL_NOT_FOUND`, 402→`PROVIDER_ERROR` non-retryable fixed sanitized message `provider payment required`, 429→`RATE_LIMITED`, 5xx→`MODEL_UNAVAILABLE`; `provider_status`/`provider_code` preserved, raw provider body dropped), never raw provider responses.

### Streaming `POST /internal/v1/invoke` (`stream: true`)

- `adapter.chat_stream` chunks are forwarded chunk-for-chunk as SSE `data:` JSON matching `StreamChunk` fields (`delta`, prompt/completion/total/cache_read/cache_write/reasoning tokens, images, tool_call_delta, finish_reason). Runtime applies no public dialect translation — the caller/gateway owns translation/finalization, including Rust OpenAI Chat's always-emitted terminal finish chunk (non-null `finish_reason`: provider reason preserved; text-only `stop`, tools `tool_calls`, `tool_use` normalized) before usage chunk and `[DONE]`.
- Breaker `allow(provider_key)` checked before stream starts; open breaker returns normalized `MODEL_UNAVAILABLE` JSON.
- Mid-stream exception (except `CancelledError` on client disconnect, which propagates unwrapped) records breaker failure, logs a warning, and yields a canonical `interrupted` event (`STREAM_INTERRUPTED`, retryable=true, request id). No retry after bytes; runtime owns provider retry policy for pre-byte failures, caller makes one logical invoke.
- Terminal usage finalization belongs to the caller; runtime adds nothing.

### Probe `POST /internal/v1/probe`

- Validates provider credentials and discovers models without persisting anything (`services.adapters.execution.run_probe` semantics).
- Accepts exactly one of inline `credentials` (used in memory, dropped) or a `credential_ref` resolved via the same `CredentialProvider` seam with purpose `probe`; mismatched provider type between ref and requested provider → 422.
- Requires authenticated `gateway` or `platform-workspace` identity (same exact allowlist/binding as invoke), propagates/validates request id, sanitizes validation messages (`sanitize_validation_message`) so secret material never reaches responses/logs; results cached in Valkey under a hashed key TTL 300 s. Provider validation/discovery/health in platform use this canonical runtime probe.

## Credential router and broker

`backend/apps/runtime_app/credentials.py` defines the protocol and three implementations:

| Component | Ref form | Path |
|---|---|---|
| `CredentialProviderRouter` (default in `create_app`) | Dispatches by prefix: `vault:s3-cred:*` → `BrokerCredentialProvider`; everything else → `LocalCredentialProvider` | Injected via `app.state.credential_provider`; constructor seams preserved for tests |
| `BrokerCredentialProvider` | `vault:s3-cred:<rand>` | `POST {platform}/internal/v1/credential/redeem` with `{credential_ref, request_id, purpose}`; local expiry check before HTTP; 404/410 → NotFound; 403 → Forbidden; other non-200 → 503 |
| `LocalCredentialProvider` | `provider:<uuid>` | `POST {platform}/internal/v1/credential/resolve` with `{provider_id, request_id, purpose}`; same status mapping; HTTP-only |

Every resolution logs a purpose-only audit line (`credential.access request_id=… purpose=… provider_type=… source=…`), never material, args, or full ref. Single-use/binding enforcement lives platform-side (`GETDEL` consume + request binding in the credential seam). Credential seams require exact `provider-runtime` caller identity; shared token or service JWT. `INTERNAL_SERVICE_TOKEN` must be set for inter-service calls; missing token returns 503 per request.

## Providers and adapter dispatch

Six provider families (`backend/src/tollms/models/provider.py` `ProviderType`): `OPENAI`, `ANTHROPIC_MESSAGES`, `GEMINI`, `VERTEX_AI`, `BEDROCK_CONVERSE`, `CUSTOM`. Adapter resolution (`services/adapters/factory.py`):

- Provider family selects adapter family; the model's `primary_endpoint` (wire path) selects the adapter class; provider default applies when no model endpoint is available.
- All 10 canonical endpoints per runtime `execution.SUPPORTED_ENDPOINTS`: `chat_completions`, `responses`, `messages`, `converse`, `embeddings`, `images/generations`, `images/edits`, `audio/transcriptions`, `audio/speech`, `video/generations`.
- OpenAI and CUSTOM implement OpenAI endpoints (`responses`, `chat_completions`, `embeddings`, `images/generations`, `audio/transcriptions`, `audio/speech`, `video/generations`); fixed-endpoint families: `ANTHROPIC_MESSAGES` → `messages`; `GEMINI`/`VERTEX_AI` → chat; `BEDROCK_CONVERSE` → `converse`.
- `build_adapter` sets provider-family timeout from `services/reliability/breaker.provider_timeout`: OPENAI/CUSTOM 120 s, ANTHROPIC 120 s, GEMINI/VERTEX 180 s, BEDROCK 300 s, clamped by explicit request deadline.
- Adapters: `BaseProviderAdapter` (shared chat collect/stream/usage/tool-call accumulation, media), `openai.py`, `anthropic.py`, `gemini.py` (Gemini + Vertex), `bedrock.py`, `caching.py`, `translators.py`, `unified.py`, `execution.py` (canonical request/envelope mapping, unary/stream/probe), `dispatch.py` (breaker + bounded retry).
- Egress validation: provider base URLs are validated by `core/egress.py::assert_safe_url` before persisting/probing (http(s) only, no userinfo, no private/loopback/link-local/CGNAT/metadata resolution; NAT64 well-known prefix `64:ff9b::/96` and IPv4-mapped IPv6 unwrapped/validated by embedded IPv4; redirects re-validated via `safe_join`). Provider-returned image URLs are fetched with SSRF validation and manual redirect containment (max 3 hops revalidated, no auth leak). Non-prod dev exception: exact hostname `host.docker.internal` allowed only outside `prod`. Residual: general provider dials do not pin DNS per request (DNS TOCTOU accepted limitation; tools/MCP pin DNS and use the same embedded-IPv4 validation).
- Specialized boundaries remain explicit and are NOT routed through provider-runtime adapters: `embd` internal embeddings, `ocr`, and `laya`/`jev`/`openai_moderation` safety evaluators. External BYOK embedding models do execute through the canonical runtime `embeddings` endpoint via `services/embeddings/executor.py`.

## Reliability

- `services/reliability/breaker.py`: per-provider circuit breaker (closed/open/half-open), `allow`, `on_success`, `on_failure`, `guarded_call` wrapping bounded retries (safe error codes only). Runtime is the single owner of provider retries in Compose (Rust edge performs one logical invoke per request; Python canonical client sends one request). Retries never occur after a client-visible byte.
- Idempotency (`services/reliability/idempotency.py`) is enforced at edge/platform request level, not provider-runtime; gateway handles replay/409/422 before invoking runtime.
- Streaming disconnect: adapter stream cancellation propagates; `CancelledError` not converted into error events.
- Provider health: `services/provider_health.py` validates active providers via runtime `/probe`; daily sweep + throttled failure-triggered revalidation; results feed `GET /api/v1/providers/{id}/reliability`.

## Internal dependencies

- `platform-workspace` — credential resolve/redeem HTTP only (plus health readiness).
- Valkey — probe-result cache only (bypass on outage, readiness reports `bypass`).
- Provider APIs — outbound HTTPS only (validated + SSRF guard).
- No Postgres connection/Qdrant/sidecar dependency at runtime; compose `depends_on` is `valkey` healthy only.

## Tests

`backend/tests/runtime_contract/` (invoke/probe wire contracts, credential dispatch including `test_credential_dispatch.py` for router prefix dispatch), `backend/tests/boundary/`, adapter/validation/discovery suites, gateway seam tests. See [`../design/providers-and-models/README.md`](../design/providers-and-models/README.md) for provider management and model routing details.
