# Internal API Contracts

## Authentication and common headers

All `/internal/v1/*` routes require a valid credential: shared `INTERNAL_SERVICE_TOKEN` (`Authorization: Bearer` or `X-Internal-Token`, constant-time compare) or a short-lived HS256 service JWT (`SERVICE_JWT_SECRET`, 60 s TTL, `sub` = caller service identity). Missing/unconfigured credentials return 503 per request; invalid presented JWT returns 401 (never falls back to shared token); malformed boot config fails closed. No mTLS is implemented (shared-token trust boundary is a documented residual; service JWTs cryptographically bind identity).

Route-group authentication additionally enforces **compile-time exact service-name allowlists** (`api/internal_auth.py::authorize_service`); environment variables (`INTERNAL_ALLOWED_SERVICES`, `PROVIDER_RUNTIME_ALLOWED_IDENTITIES`) never widen or replace them:
- **gateway-only**: key-context, credential-mint, model-entry, model-list, guardrail-eval, accounting reserve/finalize/refund/snapshot, legacy budget/spend/pool/ledger shims.
- **provider-runtime-only**: credential redeem/resolve.
- **runtime app endpoints**: `/internal/v1/invoke` and `/internal/v1/probe` accept exact names `gateway` and `platform-workspace` (`RUNTIME_INVOKE_ALLOWED`/`RUNTIME_PROBE_ALLOWED`).

Identity binding rules:
- `X-Service-Name` (and optional `X-Service-Version`, or combined `service/version`) is required; prefix lookalikes (`gateway-evil`) never match.
- When a service JWT is used, its `sub` name (and version when present) must match the claimed headers. Rust sender mints short-lived HS256 tokens cached ≤30 s keyed by service identity (`sub`) so one token source can present distinct identities without cross-identity reuse.
- Runtime invoke/probe additionally require body `service_identity` agreeing with the header name/version.
- `X-Request-ID` is validated/normalized with exact charset parity (`1..128` ASCII `[A-Za-z0-9._:-]`) and required only on routes that demand it; where present/required it is bound to body `request_id` (accounting, ledger-append, runtime invoke). Python `normalize_request_id` fails closed 422 when required and invalid/missing (otherwise generates a fresh UUID-v4 hex id); Rust ingress replaces missing/invalid/overlong inbound ids with a fresh UUID-v4 hex id so logs/echoed headers never carry injected or unbounded text; Python outbound transport also normalizes invalid ids to a fresh UUID.

| Header | Required | Semantics |
|---|---|---|
| `X-Request-ID` | route-specific (required on model-entry/model-list/guardrail-eval/ledger-append; validated/bound on accounting and runtime invoke/probe when present) | Correlation id propagated on hops; body `request_id` must agree where binding applies |
| `X-Deadline-Ms` | when deadline known | Remaining budget in ms; each hop clamps local timeouts |
| `X-Service-Name` / `X-Service-Version` | yes on internal seams | Exact caller identity allowlisted per route; JWT `sub`/body must agree |
| `Authorization` / `X-Internal-Token` | yes | Shared internal token or short-lived service JWT |
| `Idempotency-Key` | optional (public edge/ledger) | ≤128 chars shape-checked; fingerprint-bound claims |
| `X-Tollma-Session-Key` | optional (public edge) | Opaque grouping key; never auth |

## Internal seam inventory

Schemas and fixtures: `docs/migration/contracts/*.schema.json` and `fixtures/*.json` (draft 2020-12; fixtures exercised by backend runtime/contract tests and Rust differential tests). Field-level design rationale is in `docs/migration/architecture/INTER_SERVICE_CONTRACTS.md`; implementation notes below reflect current code. Removed JSON schemas/fixtures for deprecated seams remain test-pinned follow-ups (see `docs/architecture/TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md` §16.2).

### Active canonical seams

| Route | Handler | Contract schema | Producer → consumer | Current implementation notes |
|---|---|---|---|---|
| `POST /internal/v1/accounting/reserve` | `api/accounting/router.py` | accounting schemas in `api/accounting/schemas.py` | gateway → platform | Transactional/idempotent reserve: atomic caps/pools against `usage_ledger` actuals + open holds (key lifetime/daily/monthly/reset windows, org/model/user/key pools); inserts durable held `budget_holds`; DB failure fail-closed; `X-Request-ID` binding; exact `gateway` |
| `POST /internal/v1/accounting/finalize` | `api/accounting/router.py` | accounting schemas | gateway → platform | Transactional/idempotent finalize: locks hold, validates request_id/fingerprint/status, writes `usage_ledger` (unknown pricing → NULL), transitions hold terminal, stages same-transaction outbox events + legacy projections; success/failed/cancel/partial semantics |
| `POST /internal/v1/accounting/refund` | `api/accounting/router.py` | accounting schemas | gateway → platform | Zero-usage refund/finalize failed/cancelled hold with ledger/projection outcome |
| `POST /internal/v1/accounting/snapshot` | `api/accounting/router.py` | accounting schemas | gateway → platform | Authoritative `usage_ledger` actuals + open holds snapshot for `/v1/me` and spend display |
| `POST /internal/v1/key-context` | `api/keys/internal.py` | `key_context.schema.json` | gateway → platform | By raw-key SHA-256 hash (raw key never sent); no route X-Request-ID requirement; key row authoritative for org provenance; cached gateway hits check Valkey `tollma:keytomb:*`/`tollma:apikey:*` per hit and fail closed if store unavailable (revocation immediate) |
| `POST /internal/v1/credential-mint` | `api/keys/internal.py` | `credential_mint.schema.json` | gateway → platform | Mints single-use `vault:s3-cred:*` ref 60 s TTL; audit purpose-only |
| `POST /internal/v1/credential/redeem` | `api/keys/internal.py` | `credential_redeem.schema.json` | provider-runtime → platform | Atomic GETDEL consume + request binding; returns provider material server-side; 404/410 unknown/expired/already redeemed, 403 binding denial |
| `POST /internal/v1/credential/resolve` | `api/keys/internal.py` | `credential_resolve.schema.json` | provider-runtime → platform | `provider:<uuid>` local ref resolution; platform-side provider row read/decrypt (path selected for non-vault refs) |
| `POST /internal/v1/model-entry` | `api/repository/internal.py` | `model_entry_post.schema.json` | gateway → platform | Owner-scoped (`user_id`/`org_ids`) catalog/pricing lookup; `org_ids` must equal key org; scoped miss → 404; requires `X-Request-ID`; response adds `model_row_id`, `owner_scope`, pricing fields |
| `POST /internal/v1/model-list` | `api/repository/internal.py` | `model_list.schema.json` | gateway → platform | Owner-scoped allowed active model list; requires `X-Request-ID` |
| `POST /internal/v1/guardrail-eval` | `api/evals/internal.py` | `guardrail_verdict.schema.json` | gateway → platform | Policy resolution + evaluation for stage pre/post; verdict carries categories/reason redacted/action floor; requires `X-Request-ID` |
| `POST /internal/v1/prompt-log-append` | `api/request_logs/internal.py` | `prompt_log_append.schema.json` | gateway → platform | Synchronous fail-open prompt-log capture; body carries `request_id`; policy-disabled returns `stored=false` 200; dedupe `(request_id, generation_id)` |
| `POST /internal/v1/invoke` | `apps/runtime_app/routers/invoke.py` | `unified_provider_request.schema.json` → `provider_response` / `provider_stream_chunk` / `provider_error` (plus additive fields) | gateway/platform → provider-runtime | All 10 adapter endpoints; JSON non-stream or SSE chat stream; credential_ref required; exact allowlist `gateway`/`platform-workspace`; request-id binding; runtime owns bounded retries/circuit breaker; no retry after bytes |
| `POST /internal/v1/probe` | `apps/runtime_app/routers/probe.py` | `probe.schema.json` | gateway/platform → provider-runtime | Inline credentials or credential_ref (exactly one); adapter validation/discovery; sanitized results cached in Valkey 300 s; exact allowlist; request id propagated/validated |

### Legacy compatibility shims (implemented, no production caller — service connection architecture §8F)

| Route | Handler | Notes |
|---|---|---|
| `GET /internal/v1/spend-snapshot` | `api/budgets/internal.py` | Legacy wire shape over canonical `accounting.snapshot`; Rust gateway uses `/accounting/snapshot` |
| `POST /internal/v1/budget-reserve` | `api/budgets/internal.py` | Legacy shape over canonical `accounting.reserve` with adopt-by-request-id semantics |
| `POST /internal/v1/budget-settle` | `api/budgets/internal.py` | Legacy shape over canonical `accounting.finalize` |
| `POST /internal/v1/budget-refund` | `api/budgets/internal.py` | Legacy shape over canonical `accounting.refund` |
| `POST /internal/v1/pool-check` | `api/budgets/internal.py` | Legacy budget pool verdict shim |
| `POST /internal/v1/ledger-append` | `api/request_logs/internal.py` | Legacy ledger projection seam; targets `api_request_logs`/`request_logs`; `X-Request-ID` must match envelope; canonical accounting finalize owns production ledger writes |

### Removed seams (no longer implemented)

`GET /internal/v1/key-context`, `GET /internal/v1/model-entry`, `GET /internal/v1/pricing-snapshot`, `GET /internal/v1/provider-entry`, `POST /internal/v1/summarize`, and the `messages` target of `/ledger-append` were removed. `provider-runtime` no longer accepts `s1-*`/prefix identities; exact `gateway`/`platform-workspace` allowlist applies.

Additional schemas: `request_context.schema.json` (headers/envelope), `provider_stream_chunk.schema.json`, `provider_response.schema.json`, `provider_error.schema.json`, `generation_lifecycle.schema.json`, `usage_record.schema.json`, plus legacy `pricing_snapshot.schema.json`/`provider_entry.schema.json`/`summarize.schema.json` retained in the test-pinned contract directory (cleanup follow-up).

## Credential delivery status (ADR-11)

Implemented:
- `POST /internal/v1/credential-mint` (gateway-only identity) mints `{ref: "vault:s3-cred:<rand>", expires_at}` with 60 s TTL; Python platform canonical client mints via the same local `services/ledger/seams.py` store.
- `POST /internal/v1/credential/redeem` (provider-runtime-only identity) consumes single-use ref atomically (GETDEL) with request binding; `POST /internal/v1/credential/resolve` handles `provider:<uuid>` refs for non-vault ref types.
- `CredentialProviderRouter` in `backend/apps/runtime_app/credentials.py` dispatches by ref prefix (`vault:s3-cred:` → broker, else local). Compose pins `PLATFORM_BASE_URL` for provider-runtime. Raw secrets never travel on the edge→runtime wire; provider-runtime holds them in memory only for the adapter call and logs purpose-only audit events.
- Accepted residual: a shared `INTERNAL_SERVICE_TOKEN` holder can present the `provider-runtime` identity to redeem/resolve; exact allowlists + service JWT binding narrow but do not eliminate this until mTLS/caller-certificate hardening.

## Wire rules

- **Versioning**: `/internal/v1/*`; breaking change → `/internal/v2/*` with v1 retained until callers migrate; additive-only within v1.
- **Enums**: open — unknown values coerce to safe defaults and are audit-logged, never crash (where documented).
- **Money**: canonical authority is PostgreSQL `usage_ledger` + durable `budget_holds`; wire prices are decimal strings per-1M and cost fields decimal strings; `null` = unknown/unpriced, never zero. Valkey operational counters are micro-USD only where legacy-compatible helpers exist and are not money authority.
- **Errors**: canonical envelope (`success:false`, error `{code, message, retryable, timestamp}`); 429/503 include `Retry-After`; validation 422; provider failures carry additive `provider_status`/`provider_code` with sanitized messages (provider 402 → non-retryable `PROVIDER_ERROR` fixed message `provider payment required`, raw body dropped); unknown model at public edge → HTTP 404 `MODEL_NOT_FOUND` (generic unmatched routes remain `NOT_FOUND`); internal 503 for unconfigured token/dependency outages; 401/403/404 per auth/bind rules.
- **Idempotency**: winner executes; fingerprint mismatch → 422; in-flight duplicate waits ≤30 s then 409; completed duplicate replays with zero provider I/O and zero accounting touch. Generation lifecycle/client_key adoption is separate from request idempotency. Canonical accounting reserve/finalize are idempotent by `request_id` (+fingerprint/status conflict checks).
- **Timeouts**: Python internal transport default 50 s (`services/clients/transport.py`), clamped by deadline; provider family timeouts 120/120/180/300 s (explicit header clamps); guardrail precedence per-evaluator > policy > Laya default behind 12 s sync bridge; Rust internal timeout default 50 s clamped by deadline/family timeout.
- **Cancellation**: stream connection close propagates; generation cancel flag persisted in Valkey; no retry after bytes; Rust disconnect finalizes observed partial usage or refunds zero usage.

## Scoped `model-entry` caller rule (security)

`org_ids` MUST equal the key's own org (`[key.org_id]`) for org-scoped keys and be empty/omitted for personal keys — never the assignee's other active orgs. Public edge pins this; scoped lookup never falls back to global and returns 404 for invisible/unknown models (gateway treats scoped 404 as deny and surfaces unknown model as HTTP 404 `MODEL_NOT_FOUND`, while generic unmatched routes remain `NOT_FOUND`).

## Contract tests and validation

- `backend/tests/runtime_contract/` validates wire schemas/fixtures and credential dispatch (`test_credential_dispatch.py`).
- `backend/tests/s1_verify_contracts/` + `tests/gateway_seams/` exercise internal route contracts/auth gates and removed-seam assertions.
- `rust/gateway/tests/differential.rs` reads `docs/migration/contracts/fixtures/` first (falls back to vendored vectors) to prove parity.
- Contract fixtures are JSON Schema draft 2020-12; deprecated endpoint schemas/fixtures still present require coordinated cleanup with tests.
