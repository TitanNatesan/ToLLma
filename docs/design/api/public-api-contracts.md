# Public API Contracts

## Surfaces

ToLLma currently exposes **two authoritative public API edges** (intentional dual-edge split during the Python-to-Rust gateway cutover):

1. **Public LLM chat edge API** (`/v1/*` chat/responses/messages/models/me) — API-key authenticated, served by Rust `gateway` (`:8101`). Rust media route stubs return 422; no Python public LLM chat gateway exists (`gateway-python-legacy`/`:8103` removed).
2. **Public media API edge** (`/v1/images/generations`, `/v1/images/edits`, `/v1/videos/generations`) — API-key authenticated, served by `platform-workspace` (`:8000`, `api/public_gateway`); its own API-key authentication/policy/guardrail/idempotency/accounting pipeline shares canonical `provider-runtime` execution and canonical PostgreSQL accounting with the Rust edge.
3. **Platform-origin API + app surface** (`/api/v1/*`, `/auth/*`, `/api/admin/*`, `/api/analytics/*`, `/v1/agents/{id}/invoke`) — served by `platform-workspace` (`:8000`); requires user session or API key depending on route; public agent invoke is platform-origin.
4. **Public share/legal/trust routes** — read-only/intake endpoints on platform-workspace.

**Dual-edge limitation:** the two public edges run separate policy/guardrail/idempotency/accounting orchestration implementations (Rust vs Python) over shared canonical runtime and accounting. Policy-drift risk and cross-edge parity contract-test ownership are documented limitations/roadmap follow-ups (`../../architecture/TOLLMA_SERVICE_CONNECTION_ARCHITECTURE.md` §13.3/§14.1, `../../reference/roadmap.md`).

## Edge route ownership

| Route | Rust `gateway` `:8101` | `platform-workspace` `:8000` | Notes |
|---|---|---|---|
| `POST /v1/chat/completions` | Implemented (`stream:true` SSE OpenAI shape; JSON non-stream) | Absent (404) | Rust authoritative public LLM chat edge; calls `provider-runtime` |
| `POST /v1/responses` | Implemented | Absent (404) | OpenAI Responses shape |
| `POST /v1/messages` | Implemented | Absent (404) | Anthropic Messages shape |
| `GET /v1/models` | Implemented | Absent | Models allowed by the key/owner scope via `POST /internal/v1/model-list` |
| `GET /v1/me` | Implemented | Absent | Key identity + canonical accounting spend snapshot |
| `POST /api/v1/gateway/chat` | Implemented (API-key non-stream JSON; reads `model`/`message` strings and builds a pseudo OpenAI request) | Implemented (session `ChatRequest` with provider_id/model_id/attachments/client_key) | Shapes differ; frontend/in-app use platform |
| `POST /v1/images/generations`, `/v1/images/edits`, `/v1/videos/generations` | **422 `not_implemented` by design** | Implemented (base64 media payloads via provider-runtime) | Platform is the authoritative public media API edge with its own API-key policy/guardrail/idempotency/accounting pipeline; Rust media implementation not planned |
| `POST /api/v1/gateway/stream`, `GET /api/v1/gateway/stream/{id}`, `POST /api/v1/gateway/generations/{id}/cancel`, `GET .../by-client/{client_key}`, `GET .../{generation_id}`, `GET /api/v1/chat/keys`, `GET /api/v1/chat/models`, `/api/v1/chat/attachments` | Absent | Implemented | Platform in-app session surface (frontend `apiBase()` targets `:8000`); not planned for Rust |
| Health | `/health`, `/health/live`, `/health/ready`, `/health/cache` | `/health`, `/health/live` (alias), `/health/ready`, `/health/cache` | Semantic parity with path differences |
| Agent public invoke `POST /v1/agents/{agent_id}/invoke` | Absent (404) | Served on **platform-workspace** (`:8000`), queued 202; worker executes | Platform-origin only; no duplicate Rust route exists or is planned |
| `POST /api/v1/agent-runs/test` | N/A | platform-workspace (202 queued) | Session-authenticated agent test invoke |

Media edge note (DEF-QA-09 + M1 dual-edge correction): route ownership is documented and intentional. Rust is the authoritative public **LLM chat** edge and returns 422 for media routes because media is outside Rust scope; `platform-workspace :8000` is the authoritative public **media API** edge (not merely a platform-origin app endpoint) and returns 404 for `/v1/chat/completions|responses|messages` because there is no Python public LLM chat gateway. In-app `/docs` pages point external SDK chat examples at `:8101/v1` and public media examples at `:8000/v1`. Both public edges share canonical provider-runtime execution and canonical PostgreSQL accounting, but policy/guardrail/idempotency/error parity across the Rust and Python edges is a tracked drift risk; cross-edge parity contract-test ownership is a roadmap follow-up.

### Edge authentication and request headers

- API key sent as `Authorization: Bearer <key>` or `x-api-key: <key>`; non-blank `x-api-key` takes precedence in both implementations. Raw keys are hashed (SHA-256) for lookup; invalid/revoked keys return 401 `UNAUTHENTICATED`. Rust cached key contexts call platform `POST /internal/v1/key-context` on misses and are revalidated per hit against Valkey revocation tombstones (`tollma:keytomb:*`) and platform context invalidation (`tollma:apikey:*`), failing closed 503 if that check is unavailable; revocation/invalidation is immediate, not delayed by the 30 s local cache TTL. The platform public media edge authenticates the API key directly against PostgreSQL (same key hashing/policy semantics, separate admission path); this is part of the dual-edge policy-drift limitation.
- Optional `Idempotency-Key` (shape `^[A-Za-z0-9:_\-.]{1,128}$`, ≤128 chars) — bad shape 422; fingerprint-bound Valkey claims (`tollma:idem:*`) implemented on both public edges (Rust chat and platform media; separate implementations sharing key/anomaly semantics); reuse semantics in [error-and-streaming-contracts.md](error-and-streaming-contracts.md).
- Optional `X-Tollma-Session-Key` (≤128 chars, opaque cross-plane grouping; never auth) recorded on public prompt-log/ledger rows.
- Internal propagated headers: `X-Request-ID`, `X-Deadline-Ms`, `X-Service-Name`/`X-Service-Version` (internal callers only; not trusted from public clients beyond correlation). `X-Request-ID` parity: 1..128 ASCII chars from `[A-Za-z0-9._:-]` accepted on internal seams (Python validates/fails closed 422 where required; Rust ingress replaces missing/invalid/overlong values with a fresh UUID-v4 hex id so logs/echoed headers never carry injected or unbounded text).

### Edge chat request shapes

- OpenAI Chat Completions: `model`, `messages` (role/content/media/tool payloads), `stream`, `max_tokens`, `temperature`, `top_p`, `stop`, `tools`/`tool_choice`, reasoning fields; response OpenAI-shaped JSON or SSE `data:` chunks ending `data: [DONE]`. Rust OpenAI Chat SSE always emits a terminal finish chunk with non-null `finish_reason` (provider reason preserved; text-only fallback `stop`, tools `tool_calls`, `tool_use` normalized to `tool_calls`) before the usage chunk and `[DONE]`.
- OpenAI Responses and Anthropic Messages: translated via `translate.rs`/Python translators to internal `UnifiedRequest`; validation failures preserve 422 messages.
- Model resolution: `provider/model` or unique bare model id within allowed scope; ambiguous model → 422 (`ambiguous_model`); model capability/endpoint gating returns 403 `model_not_allowed` where applicable; unknown/invisible model returns HTTP 404 error code `MODEL_NOT_FOUND` (generic unmatched routes remain `NOT_FOUND`).
- Provider errors normalized: provider HTTP 401/403 → `INVALID_CREDENTIALS`, 404 → `MODEL_NOT_FOUND`, 402 payment required → non-retryable `PROVIDER_ERROR` with fixed message `provider payment required` (raw body dropped), 429 → `RATE_LIMITED`, timeout → `TIMEOUT`, 5xx → `MODEL_UNAVAILABLE`, preserving additive `provider_status`/`provider_code` fields.

## Platform-origin and in-app API (`/api/v1/*`, `/auth/*`, etc.)

Base URLs: platform-workspace host-mapped `http://localhost:8000`; compose browser defaults use this. Auth: session cookie (HTTP-only access/refresh cookies), Bearer access token, or API key where explicitly supported (`/v1/agents/{id}/invoke`); CSRF Origin check applies to cookie-authenticated state-changing requests. All feature routes require active/verified user except documented auth/health/public routes.

| Domain | Prefix / representative endpoints | Notes |
|---|---|---|
| Auth | `/auth` `/signup`, `/verify`, `/confirm-age`, `/resend-verification`, `/login`, `/google/login|callback`, `/refresh`, `/logout`, `/me`, `/restore`, `/forgot-password`, `/reset-password` | Signup returns `AuthResponse | SignupAccepted`; generic accepted response for duplicate/production signups (no cookies) |
| Settings | `/api/v1/settings` preferences, profile, password, password/set, sessions list/revoke/revoke-others, account/delete-request | Fresh confirmation required for destructive account actions |
| Organizations | `/api/v1/orgs` + `/overview`, `/members`, `/permissions`, `/teams`, `/invitations`, `/requests`, `/audit`, `/keys`, `/providers`, `/budgets`, `/analytics` | Org context + permission checks; 404 oracle |
| API keys | `/api/v1/keys` CRUD, rotate, policy, ip-rules, model-permissions, analytics, routing/decisions | Raw key shown once at create/rotate |
| Budgets | `/api/v1/budgets/pools` CRUD, events | Pool caps, calendar/rolling windows; org routes under orgs |
| Providers | `/api/v1/providers` CRUD, draft-validate, register, validate, discover, security, reliability | SSRF-validated base URL (incl NAT64/IPv4-mapped embedded-IPv4 checks); credentials masked/encrypted |
| Models | `/api/v1/models` CRUD | Per-provider registered models |
| Catalog / repository | `/api/v1/catalog/providers`, `/providers/{slug}`, `/connection-template`, `/stats`; `/api/v1/model-repository` stats/models/canonical/lookup/sync/map/sync-history | Models.dev source policy; sync lock-guarded |
| Embedding models/service | `/api/v1/embedding-models` CRUD/default/test; `/api/v1/embedding-service` status/config/switch/download/downloads/benchmark/models | Admin/service-gated mutations; registry rows resolved by KB |
| Chat/gateway | `/api/v1/gateway/chat`, `/stream`, `/stream/{id}`, `/generations/{id}/cancel`, `/generations/by-client/{client_key}`, `/generations/{generation_id}`; `/api/v1/chat/keys`, `/models`, `/attachments/*` | Platform in-app generation surface; attachments under `/api/v1/chat/attachments`; provider calls via canonical runtime client |
| Conversations/messages | `/api/v1/conversations` CRUD/pin/messages/usage/branches/tree/path/select/active-generation/compact; `/api/v1/messages/{id}` history/edit/regenerate/generations/activate/delete/siblings/children | Branching tree semantics; `active-generation` returns `200 null` for none |
| Shares/search/exports | `/api/v1/shares` CRUD/regenerate/public/{token}; `/api/v1/search` + status; `/api/v1/exports` conversation/analytics/history | Public share payload excludes sensitive fields |
| Prompt logging/scores/traces | `/api/v1/prompt-logs` settings/logs/export/retention/purge; `/api/v1/scores`; `/api/v1/traces` list/detail | Permission-gated bodies/export; refs-only spans |
| Analytics | `/api/v1/analytics` summary/timeseries/breakdown/models/heatmap/performance/conversations/widgets/export; `/api/analytics` platform/api-keys | UTC range boundaries/labels; 60s cache |
| Admin | `/api/admin` dashboard/api-keys/usage/models/providers/users/costs/tokens/cache/media/errors/health/health/stream | `platform_admin_required`; aggregates only |
| Guardrails | `/api/v1/guardrails` policies CRUD/clone/enable/disable/test/templates, health/laya, credentials/validate, effective, triggers, evaluators | Policy/evaluator admin and validation |
| Evals/benchmarks | `/api/v1/evals` datasets/items/runs/compare/failures; `/api/v1/benchmarks` runs | Eval workers and metric analysis |
| KB | `/api/v1/kb` CRUD, documents, reindex, jobs, retrieval-config, embedding-migration (create/cutover/rollback/retire), retrieve-test | Native-text/OCR routing; embedding model pin; per-model collections |
| Agents/runs | `/api/v1/agents` CRUD/versions/publish/rollback/archive/grants/runs; `/api/v1/secrets`; `/api/v1/agent-runs` test, get, steps, events, cancel, approvals approve/reject/list/get; `/v1/agents/{id}/invoke` | Platform-origin public invoke; approvals no self-approve |
| Tools/MCP | `/api/v1/tools` CRUD, credential, test-invoke, approvals approve/reject; `/api/v1/mcp-servers` | Registry, schema validation, egress guard, approvals |
| Prompts/memory | `/api/v1/prompts` CRUD/versions/publish/rollback/archive/render/test/compare/associations/agent-slots/render; `/api/v1/memory` CRUD/correct/recall-preview | Template/pin semantics; memory scopes |
| Prompt logs/prompt admin | `/api/v1/prompt-logs`, `/api/v1/request-logs` list/summary | Request ledger exploration |
| Notifications | `/api/v1/notifications` list/unread-count/read/read-all | 404 oracle |
| Governance/incidents/legal/privacy/security | `/api/v1/governance` provider-policies/abuse-reports; `/api/v1/incidents` reports + `/api/admin/compliance/*`; `/api/v1/legal` documents/acceptances/reaccept-required; `/api/v1/privacy` consents/retention/dsr/export/erasure; `/api/v1/security` audit/sessions/revoke-all/kek/status; `/api/v1/subprocessors` | Public intake routes rate-limited; admin compliance gates |
| Health | `/health`, `/health/live` (alias), `/health/ready`, `/health/cache` | Open probes |

The list is a contract summary; per-endpoint request/response models live in each package's `schemas.py` and OpenAPI (`app.openapi()`, route count checked for no duplicate method/path).

## Compatibility and versioning rules

- Public `/v1/*` wire shapes follow the OpenAI/Anthropic/Responses conventions; additive fields only.
- Internal `/internal/v1/*` is versioned by path; breaking change requires `/internal/v2/*`. Within v1 additive fields/enum variants only; unknown enum values coerce to safe defaults and are audited (e.g. unknown evaluator verdict → `allow`).
- Money on the wire is decimal strings per-1M tokens; canonical authority is PostgreSQL `usage_ledger` + durable `budget_holds`; `null` means unknown/unpriced, never zero.
- Backward compatibility gaps/known deltas: dual public edges with separate policy pipelines (Rust LLM chat vs platform public media API; policy-drift risk and cross-edge contract-test ownership tracked); media routes Rust 422 vs platform authoritative media edge; in-app streaming/chat/attachments/pickers absent on Rust; `POST /api/v1/gateway/chat` body shape differs between Rust API-key and platform session routes. Removed internal seams: `GET /internal/v1/provider-entry`, `POST /internal/v1/summarize`, `GET /pricing-snapshot`, `GET key-context`, `GET model-entry`, `messages` ledger target. See current schemas in `docs/migration/contracts/` (legacy schema/fixture cleanup tracked as follow-up).
