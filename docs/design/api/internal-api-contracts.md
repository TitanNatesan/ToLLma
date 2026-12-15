# Internal API Contracts

## Authentication and common headers

All `/internal/v1/*` routes require `Authorization: Bearer <INTERNAL_SERVICE_TOKEN>` (or a valid short-lived service JWT on the Rust edge) plus service identity validation. Python internal routes require `X-Request-ID` (platform-workspace returns 422 without it); the Rust edge sends `X-Request-ID`, split `X-Service-Name`/`X-Service-Version`, `X-Deadline-Ms` (when known), and the bearer. Internal callers use canonical identities (`gateway/<version>`, `provider-runtime/<version>`); compatibility `s1-*` identities remain accepted by callee dual-accept gates. Missing/unconfigured token returns 503 per request; malformed configured token refuses boot (fail-closed).

| Header | Required | Semantics |
|---|---|---|
| `X-Request-ID` | yes | Correlation id propagated on every hop; platform workspace 422 if missing |
| `X-Deadline-Ms` | when deadline known | Remaining budget in ms; each hop decrements and uses `min(remaining, local timeout)` |
| `X-Service-Name` / `X-Service-Version` | yes | Caller identity; callee rejects unknown callers |
| `Authorization` | yes | Shared internal token or short-lived service JWT |
| `Idempotency-Key` | optional (public edge) | ≤128 chars shape-checked; fingerprint-bound claims |
| `X-Tollma-Session-Key` | optional (public edge) | Opaque grouping key; never auth |

## Internal seam inventory

Schemas and fixtures: `docs/migration/contracts/*.schema.json` and `fixtures/*.json` (draft 2020-12; fixtures exercised by backend runtime/contract tests and Rust differential tests). Field-level design rationale is in `docs/migration/architecture/INTER_SERVICE_CONTRACTS.md`; implementation notes below reflect current code.

| Route | Handler | Contract schema | Producer → consumer | Current implementation notes |
|---|---|---|---|---|
| `GET /internal/v1/key-context` | `api/keys/internal.py` | `key_context.schema.json` | S1 → platform-workspace | Key auth/policy context; global lookup variant retained; key row authoritative for org provenance |
| `POST /internal/v1/key-context` | `api/keys/internal.py` | `key_context.schema.json` | S1 → platform-workspace | By raw-key hash (sha256 hex on wire; raw key never sent) |
| `POST /internal/v1/credential-mint` | `api/keys/internal.py` | `credential_mint.schema.json` | S1 → platform-workspace | Mints single-use `vault:s3-cred:*` ref, 60s TTL; audit purpose-only |
| `POST /internal/v1/credential/redeem` | `api/keys/internal.py` | `credential_redeem.schema.json` | provider-runtime → platform-workspace | Atomic single-use consume + request binding; returns provider material server-side; 404/410 unknown/expired/already redeemed, 403 binding denial |
| `POST /internal/v1/credential/resolve` | `api/keys/internal.py` | `credential_resolve.schema.json` | provider-runtime → platform-workspace | `provider:<uuid>` local ref resolution; platform-side provider row read/decrypt |
| `GET /internal/v1/spend-snapshot` | `api/budgets/internal.py` | `spend_snapshot.schema.json` | Rust edge → platform-workspace | Returns `spent_usd` string; 200 zero is valid zero; error paths surface 503; fail-open zero shape retained in schema |
| `POST /internal/v1/budget-reserve` | `api/budgets/internal.py` | `budget_reservation.schema.json` | S1 → platform-workspace | Durable `BudgetHold` mirror + Valkey reservation; idempotent on `request_id` |
| `POST /internal/v1/budget-settle` | `api/budgets/internal.py` | `budget_settlement.schema.json` | S1 → platform-workspace | `held→settled`; reconciles Valkey delta; stages `hold.settled` outbox |
| `POST /internal/v1/budget-refund` | `api/budgets/internal.py` | `budget_refund.schema.json` | S1 → platform-workspace | `held→refunded`; releases reservation (0/0); stages `hold.refunded` outbox |
| `POST /internal/v1/pool-check` | `api/budgets/internal.py` | `pool_check.schema.json` | S1 → platform-workspace | Budget pool cap check (window spend = ledger actuals + open holds) |
| `GET /internal/v1/provider-entry` | `api/providers/internal.py` | none | S1 → platform-workspace | Provider metadata/entry lookup; no schema yet (gap) |
| `GET/POST /internal/v1/model-entry` | `api/repository/internal.py` | `model_entry.schema.json` (GET byte-exact) + `model_entry_post.schema.json` (POST canonical) | S1 → platform-workspace | POST supports owner scope `user_id`/`org_ids` (`org_ids` without `user_id` → 422; scoped miss → 404; response adds `model_row_id`, `owner_scope`, pricing fields). Caller rule: org-scoped keys send exactly `[key.org_id]`, personal keys omit scope |
| `GET /internal/v1/pricing-snapshot` | `api/repository/internal.py` | `pricing_snapshot.schema.json` | S1 → platform-workspace | Per-1M decimal strings + `pricing_pin` + `priced`; `null`/zero pricing means unpriced |
| `POST /internal/v1/model-list` | `api/repository/internal.py` | `model_list.schema.json` | S1 → platform-workspace | Owner-scoped allowed model list |
| `POST /internal/v1/ledger-append` | `api/request_logs/internal.py` | `ledger_append.schema.json` | S1 → platform-workspace | Targets `api_request_logs`, `request_logs`, `messages`; rows must not send undeclared fields; append failures fail closed |
| `POST /internal/v1/prompt-log-append` | `api/request_logs/internal.py` | `prompt_log_append.schema.json` | S1 → platform-workspace | Prompt-log capture append |
| `POST /internal/v1/guardrail-eval` | `api/evals/internal.py` | `guardrail_verdict.schema.json` | S1 → platform-workspace | Policy resolution + evaluation; verdict carries categories/reason redacted/action floor |
| `POST /internal/v1/summarize` | `api/conversations/internal.py` | none | S1 → platform-workspace | Compaction/summarize seam; no schema yet (gap) |
| `POST /internal/v1/invoke` | `apps/runtime_app/routers/invoke.py` | `unified_provider_request.schema.json` → `provider_response` / `provider_stream_chunk` / `provider_error` | S1 → provider-runtime | Non-stream JSON or SSE `data:` chunks; credential_ref only; no retries after client-visible bytes |
| `POST /internal/v1/probe` | `apps/runtime_app/routers/probe.py` | `probe.schema.json` | S1 → provider-runtime | Inline credentials or credential_ref; sanitized results cached in Valkey; no persistence |

Additional schemas: `request_context.schema.json` (headers/envelope), `provider_stream_chunk.schema.json`, `provider_response.schema.json`, `provider_error.schema.json`, `generation_lifecycle.schema.json`, `usage_record.schema.json`, `provider_entry.schema.json` (schema exists but route documented without schema in old inventory — verify route/schema alignment before extending).

## Credential delivery status (ADR-11)

The historical ADR-11/INTER_SERVICE_CONTRACTS §17 text described credential broker delivery as "PROPOSED, NOT IMPLEMENTED". It is now **implemented**:
- `POST /internal/v1/credential-mint` (S1 → platform) mints `{ref: "vault:s3-cred:<rand>", expires_at}`; TTL 60s.
- `POST /internal/v1/credential/redeem` (provider-runtime → platform) consumes single-use ref; `POST /internal/v1/credential/resolve` handles `provider:<uuid>` refs.
- `CredentialProviderRouter` in `backend/apps/runtime_app/credentials.py` dispatches by ref prefix (`vault:s3-cred:` → broker, else local). Compose pins `PLATFORM_BASE_URL` for provider-runtime. The raw secret never travels on the edge→runtime wire; provider-runtime holds it in memory only for the adapter call and logs purpose-only audit events.
- Accepted risk: redeem is callable by any holder of `INTERNAL_SERVICE_TOKEN`; mTLS/caller tightening is required before external exposure.

## Wire rules

- **Versioning**: `/internal/v1/*`; breaking change → `/internal/v2/*` with v1 retained until callers migrate; additive-only within v1.
- **Enums**: open — unknown values coerce to safe defaults and are audit-logged, never crash.
- **Money**: decimal strings per-1M; micro-USD integers remain Valkey-internal; `null` = unknown/unpriced, never zero.
- **Errors**: canonical envelope (`success:false`, error `{code, message, retryable, timestamp}`); 429/503 include `Retry-After`; validation 422. Internal 503 for unconfigured token, dependency outages; 401/403/404 per auth/bind rules.
- **Idempotency**: winner executes; fingerprint mismatch → 422; in-flight duplicate waits ≤30s then 409; completed duplicate replays with zero provider I/O and zero accounting touch. Generation lifecycle/client_key adoption is separate from request idempotency.
- **Timeouts**: Python internal transport default 50s (`services/clients/transport.py`), clamped by deadline; provider family timeouts 120s/120s/180s/300s; guardrail eval default 5000ms behind 12s sync bridge; Rust internal timeout default 50s clamped by deadline.
- **Cancellation**: stream connection close propagates; generation cancel flag persisted in Valkey; no retry after bytes.

## Scoped `model-entry` caller rule (security)

`org_ids` MUST equal the key's own org (`[key.org_id]`) for org-scoped keys and be empty/omitted for personal keys — never the assignee's other active orgs. Public edge pins this; scoped lookup never falls back to global and returns 404 for invisible/unknown models.

## Contract tests and validation

- `backend/tests/runtime_contract/` validates wire schemas/fixtures and credential dispatch (`test_credential_dispatch.py`).
- `backend/tests/s1_verify_contracts/` + `tests/gateway_seams/` exercise internal route contracts/auth gates.
- `rust/gateway/tests/differential.rs` reads `docs/migration/contracts/fixtures/` first (falls back to vendored vectors) to prove parity.
- Contract fixtures are JSON Schema draft 2020-12; no index file existed historically — this document is the current index.
