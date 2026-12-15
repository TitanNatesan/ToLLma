# API Contracts

Status: production-readiness inventory (branch `rust-dev`, 2026-12-08).
Sources: route tables in code, `docs/migration/architecture/INTER_SERVICE_CONTRACTS.md`
(216 lines), `docs/migration/contracts/*.schema.json` + `fixtures/`.
No graph index (stale); routes were read directly.

Two contract families exist:

- **Edge (external)**: OpenAI/Anthropic-compatible `/v1/*` plus the in-app
  `/api/v1/*` session surface.
- **Internal (service-to-service)**: `/internal/v1/*` REST+JSON
  (`ADR-05.md:5`), versioned by path (`INTER_SERVICE_CONTRACTS.md:13`).

## 1. Public edge surface and Rust/Python parity

Python edge = `gateway-python-legacy`; Rust edge = `rust/gateway`.
Rust route table: `rust/gateway/src/routes.rs:1545-1554`.

| Route | Python | Rust | Parity | Gap |
|---|---|---|---|---|
| `POST /v1/chat/completions` | `api/public_gateway/router.py:216` | `routes.rs:1548` | yes | none in routing |
| `POST /v1/responses` | `:233` | `:1549` | yes | none in routing |
| `POST /v1/messages` | `:250` | `:1550` | yes | shape enforced by each side's schemas |
| `POST /api/v1/gateway/chat` | `api/gateway/router.py:68` | `routes.rs:1551` | **partial** | Python body is `ChatRequest` (provider_id/model_id UUIDs, attachments, client_key; `api/gateway/schemas.py:12-27`); Rust reads `model`/`message` strings and rebuilds a pseudo OpenAI payload (`routes.rs:1514-1532`) |
| `GET /v1/me` | `:269` | absent | **no** | Rust route table has no `/v1/me` |
| `GET /v1/models` | `:278` | absent | **no** | Rust route table has no `/v1/models` |
| `POST /v1/images/generations` | `:299` | `:1552` | **no** | Rust returns 422 `not_implemented` (`routes.rs:1534-1538`) |
| `POST /v1/images/edits` | `:314` | `:1553` | **no** | same |
| `POST /v1/videos/generations` | `:329` | `POST /v1/videos` `:1554` | **no** | path mismatch and Rust `not_implemented` |
| `POST /api/v1/gateway/stream` | `api/gateway/router.py:81` | absent | **no** | in-app streaming surface missing in Rust |
| `GET /api/v1/gateway/stream/{generation_id}` | `:100` | absent | **no** | reattach missing |
| `POST /api/v1/gateway/generations/{id}/cancel` | `:111` | absent | **no** | cancel missing |
| `GET /api/v1/gateway/generations/by-client/{client_key}` | `:118` | absent | **no** | by-client lookup missing |
| `GET /api/v1/gateway/generations/{generation_id}` | `:125` | absent | **no** | status missing |
| `GET /api/v1/chat/keys` | `:30` | absent | **no** | chat key picker missing |
| `GET /api/v1/chat/models` | `:38` | absent | **no** | chat model picker missing |
| `/api/v1/chat/attachments` | `api/attachments/router.py:16` | absent | **no** | attachment upload/serve missing |
| Health | `/health` `api/health/router.py:60`, `/health/ready` `:65`, `/health/cache` `:113` | `/health/live` `routes.rs:1546`, `/health/ready` `:1547` | **partial** | `/health/live` is Rust-only; `/health` and `/health/cache` are Python-only |

**Auth header divergence**: Python accepts `Authorization: Bearer` **or**
`x-api-key` (`services/api_keys/keys.py:44-53`); Rust reads only
`authorization` (`routes.rs:699-707`; no `x-api-key` anywhere in
`rust/gateway/src`).

**Media bytes divergence**: Python returns base64 payloads
(`api/public_gateway/router.py:191-213`); Rust has no media implementation
(`routes.rs:1534-1538,1552-1554`).

**Edge route ownership:** The Rust edge (`gateway` `:8101`,
`routes.rs::app()` at `routes.rs:3473-3491`) is authoritative for
`/v1/chat/completions`, `/v1/responses`, `/v1/messages`, `/v1/models` and
`/v1/me`. `POST /v1/agents/{agent_id}/invoke` is platform-origin-only
(`api/agent_runs/router.py:62`, mounted on `platform_app` `:8000` per
`platform_app/main.py:216`): Rust returns 404, no duplicate Rust
implementation exists or is planned, and supported agent invoke is served
from the platform origin because agent execution/approvals remain on the
Python platform/workspace plane. Media routes on the Rust edge are 422 by
design while Python handlers stay mounted.

## 2. Internal seams (`/internal/v1/*`)

All routes in `platform-workspace` except `invoke`/`probe` (provider-runtime).
Internal auth: shared token dependency (`api/internal_auth.py:28-37`;
`apps/runtime_app/auth.py:27-36`).

| Route | Handler | Contract schema | Producer → consumer |
|---|---|---|---|
| `GET /internal/v1/key-context` | `api/keys/internal.py:127` | `key_context.schema.json` | S1 → S3 |
| `POST /internal/v1/key-context` (by hash) | `api/keys/internal.py:151` | `key_context.schema.json` | S1 → S3 |
| `POST /internal/v1/credential-mint` | `api/keys/internal.py:279` | `credential_mint.schema.json` | S1 → S3 |
| `POST /internal/v1/credential/redeem` | `api/keys/internal.py:295` | `credential_redeem.schema.json` | S2 → S3 |
| `POST /internal/v1/credential/resolve` | `api/keys/internal.py:357` | `credential_resolve.schema.json` | S2 → S3 |
| `GET /internal/v1/spend-snapshot` | `api/budgets/internal.py:91` | `spend_snapshot.schema.json` | S1 → S3 |
| `POST /internal/v1/budget-reserve` | `api/budgets/internal.py:115` | `budget_reservation.schema.json` | S1 → S3 |
| `POST /internal/v1/budget-settle` | `api/budgets/internal.py:162` | `budget_settlement.schema.json` | S1 → S3 |
| `POST /internal/v1/budget-refund` | `api/budgets/internal.py:204` | `budget_refund.schema.json` | S1 → S3 |
| `POST /internal/v1/pool-check` | `api/budgets/internal.py:265` | `pool_check.schema.json` | S1 → S3 |
| `GET /internal/v1/provider-entry` | `api/providers/internal.py:34` | **none** | S1 → S3 |
| `GET/POST /internal/v1/model-entry` | `api/repository/internal.py:226,248` | `model_entry.schema.json` (GET alias, byte-exact) + `model_entry_post.schema.json` (POST canonical) | S1 → S4 |
| `GET /internal/v1/pricing-snapshot` | `api/repository/internal.py:278` | `pricing_snapshot.schema.json` | S1 → S4 |
| `POST /internal/v1/model-list` | `api/repository/internal.py:414` | `model_list.schema.json` | S1 → S4 |
| `POST /internal/v1/ledger-append` | `api/request_logs/internal.py:361` | `ledger_append.schema.json` | S1 → S3 (`api_request_logs`) / S4 (`request_logs`, `messages`) |
| `POST /internal/v1/prompt-log-append` | `api/request_logs/internal.py:508` | `prompt_log_append.schema.json` | S1 → S3 (`prompt_logs`) |
| `POST /internal/v1/guardrail-eval` | `api/evals/internal.py:155` | `guardrail_verdict.schema.json` | S1 → S4 |
| `POST /internal/v1/summarize` | `api/conversations/internal.py:84` | **none** | S1 → S4 |
| `POST /internal/v1/invoke` | `apps/runtime_app/routers/invoke.py:47` | `unified_provider_request.schema.json` | S1 → S2 |
| `POST /internal/v1/probe` | `apps/runtime_app/routers/probe.py:37` | `probe.schema.json` | S1 → S2 |

`provider_response`, `provider_stream_chunk` and `provider_error` are S2→S1
response shapes, not routes (see §3).

### Scoped `model-entry` POST

`GET /internal/v1/model-entry` stays byte-exact to
`model_entry.schema.json` (`api/repository/internal.py:309-319`); the POST
(`internal.py:336-371`) is additive and returns the flat entry plus the
nested `pricing`/`pricing_pin`/`priced`/`supports_prompt_caching` envelope
the gateway client reads.

- Request (`ModelEntryPostRequest`, `internal.py:322-333`):
  `provider_type`, a `model`/`model_id` label, plus optional owner scope
  `user_id` (uuid) and `org_ids` (`array<uuid>`). Scope absent -> the
  historical global lookup, byte-identical. `org_ids` without `user_id`
  -> 422 `VALIDATION_ERROR` (`internal.py:348-349`).
- Response additions (POST only): `model_row_id` uuid-string|null - null
  only on the repository-only fallback, unreachable when scoped
  (`internal.py:210,238`); `owner_scope` is `user:<uuid>`, `org:<uuid>`
  or `system` (`internal.py:93-102`).
- Scoped errors: an invisible or unknown model -> 404 `NOT_FOUND`
  (standard envelope), never a global fallback
  (`internal.py:130-137,193-196`).

**CALLER RULE (security):** `org_ids` MUST be exactly the key's own org
(`[key.org_id]`) for org-scoped keys, and empty/omitted for personal keys -
never the assignee's other active orgs. The public edge pins this at
`api/public_gateway/_shared.py:425-435,449-453`.

## 3. Contract schema index

Location `docs/migration/contracts/`; draft 2020-12
(`INTER_SERVICE_CONTRACTS.md:4-5`). There is **no index file** in that
directory — this table is the index.

| Schema file | Purpose | Producer | Consumer |
|---|---|---|---|
| `request_context.schema.json` | End-to-end headers/envelope (ADR-06) | every hop | every hop |
| `unified_provider_request.schema.json` | `POST /internal/v1/invoke` body | S1 | S2 |
| `provider_stream_chunk.schema.json` | SSE chunk payload | S2 | S1 |
| `provider_response.schema.json` | Non-streaming result | S2 | S1 |
| `provider_error.schema.json` | Normalized provider error | S2 | S1 |
| `key_context.schema.json` | Key auth/policy context | S3 | S1 |
| `spend_snapshot.schema.json` | Spend snapshot 200 (`SpendSnapshotOut`; fail-open 200-zeros, string-only `spent_usd`) | S3 | S1 |
| `probe.schema.json` | Probe request (exactly-one-carrier; response + status mapping in description) | S2 | S1 |
| `credential_mint.schema.json` | Credential broker mint 200 (`credential_ref` + REQUIRED `expires_at`; 60s TTL) | S3 | S1/S2 |
| `credential_redeem.schema.json` | Credential broker redeem 200 (material + `provider_type`; 404 pinned, 410 reserved) | S3 | S2 |
| `credential_resolve.schema.json` | Credential broker resolve 200 (material + `provider_type`; 404 pinned, 410 reserved) | S3 | S2 |
| `model_entry.schema.json` | Model catalog entry (GET alias, byte-exact) | S4 | S1 |
| `model_entry_post.schema.json` | Model catalog entry + POST-only envelope (`pricing`, `pricing_pin`, `supports_prompt_caching`, `model_row_id`, `owner_scope`; scoped 404 vs unscoped 422 in description) | S4 | S1 |
| `pricing_snapshot.schema.json` | Per-1M prices + pin + priced | S4 | S1 |
| `model_list.schema.json` | Owner-scoped model list 200 response (request documented in the schema) | S4 | S1 |
| `budget_reservation.schema.json` | Hold create | S1 | S3 |
| `budget_settlement.schema.json` | Hold settle | S1 | S3 |
| `budget_refund.schema.json` | Hold refund | S1 | S3 |
| `pool_check.schema.json` | Pool gate check request (200 `PoolCheckOut` verdict documented in the schema) | S1 | S3 |
| `guardrail_verdict.schema.json` | Guardrail evaluation result | S4 | S1 |
| `ledger_append.schema.json` | Ledger row wrapper (`target`, `row`) | S1 | S3/S4 |
| `prompt_log_append.schema.json` | Prompt-log capture append request (response documented in the schema) | S1 | S3 |
| `generation_lifecycle.schema.json` | Generation created/terminal events | S1 | S4 (proposal, `ADR-12.md:1`) |
| `usage_record.schema.json` | `usage.recorded` outbox payload | S3/S4 writer | derived-view consumers |

Fixtures: `docs/migration/contracts/fixtures/` holds 20 files: valid + edge for
`key_context`, `ledger_append`, `pricing_snapshot`, `stream_chunk_sequence`,
`unified_provider_request`, `probe`, `spend_snapshot` (edge vectors carry
expected-code annotations), plus valid-only `pool_check`, `prompt_log_append`,
`model_list`, `credential_mint`, `credential_redeem`, `credential_resolve`.
Validation result recorded 2026-11-25:
10/10 schema PASS, 7/7 live-model PASS (`INTER_SERVICE_CONTRACTS.md:192`).
2026-12-08 addition: `prompt_log_append.schema.json` +
`fixtures/prompt_log_append.valid.json` (fixture validates against the schema).
2026-12-08 addition: `model_list.schema.json` +
`fixtures/model_list.valid.json` (fixture validates against the schema).
2026-12-12 Wave 0 freeze: +6 schemas (`model_entry_post`, `probe`,
`spend_snapshot`, `credential_mint`, `credential_redeem`,
`credential_resolve`) and +7 fixtures (`probe` valid/edge, `spend_snapshot`
valid/edge, `credential_mint`/`credential_redeem`/`credential_resolve` valid);
contract-harness FIXMAP extended to 13 (the two 2026-12-08 fixtures), count
assertions updated to 24 schemas / 13 mapped fixtures.

## 4. Wire rules (INTER_SERVICE_CONTRACTS §1-§3)

**Versioning** (`:13-16`): paths are versioned `/internal/v1/...`; breaking
change requires a new major and v1 stays until all callers migrate. Within v1,
additive only — never rename, remove or retype. `ledger_append` rows must not
send undeclared fields (schema-enforced); every other consumer ignores unknown
fields (`:15-16`).

**Backward compatibility** (`:20-23`):

- Enums are open: unknown variants coerce to the safe default and are
  audit-logged (precedent: unknown evaluator verdict → `allow`,
  `services/guardrails/evaluation.py:171-176`).
- Money is Decimal-as-string per-1M on the wire; micro-USD integers stay
  Valkey-internal (`services/gateway/limits.py:17-19`).
- `null` means unknown/unpriced, never zero (`services/gateway/costing.py:37-46`).

**Headers** (`:27-33`):

| Header | Required | Semantics |
|---|---|---|
| `X-Request-ID` | yes | Opaque correlation id, propagated every hop |
| `X-Deadline-Ms` | yes | Remaining budget at send time; each hop decrements and takes `min(remaining, local timeout)` |
| `X-Service-Name` / `X-Service-Version` | yes | e.g. `gateway/0.1.0`; callee rejects unknown callers |
| `Idempotency-Key` | no | ≤128 chars, `^[A-Za-z0-9:_\-.]{1,128}$`; bad shape ⇒ 422 |
| `X-Tollma-Session-Key` | no | ≤128 chars cross-plane grouping, never auth |

**Timeouts** (`:35`): S1→S2 invoke = `min(X-Deadline-Ms, provider family)` —
OpenAI/CUSTOM 120s, Anthropic 120s, Gemini/Vertex 180s, Bedrock 300s
(`services/reliability/breaker.py:101-109`); S1→S3/S4 reads/appends 50ms SLO;
guardrail eval 5000ms default behind a 12s sync bridge
(`services/guardrails/enforcement.py:333`).

**Error envelope** (`:79-83`): `{success:false, error:{code, message,
retryable, timestamp}}` from `ApplicationException.to_payload`
(`core/exceptions.py:84-92`). `retryable` never true for auth/not-found/
validation/local-deny; 429/503 carry `Retry-After`; validation failures are 422.

**Retry** (`:62,75`): bounded 3 attempts, safe codes only, never after
client-visible bytes. Idempotency: winner executes; fingerprint mismatch ⇒ 422;
in-flight duplicate waits 30s then 409; completed duplicate replays with zero
provider I/O and zero accounting touch (`services/reliability/idempotency.py:1-18`).

## 5. Known contract gaps

1. **`x-api-key` unsupported in Rust** — Python `services/api_keys/keys.py:44-53`; Rust
   `routes.rs:699-707`.
2. **Missing Rust routes** — `/v1/me`, `/v1/models`, the in-app stream/cancel/
   status/by-client surface, chat key/model pickers and attachments
   (§1 table; `api/gateway/router.py:30-129`, `api/attachments/router.py:16`).
3. **Media bytes** — Rust images/video are 422 stubs
   (`routes.rs:1534-1538,1552-1554`); Python returns base64
   (`api/public_gateway/router.py:191-213`).
4. **Video path mismatch** — `/v1/videos/generations` (Python `api/public_gateway/router.py:329`) vs
   `/v1/videos` (Rust `:1554`).
5. **In-app chat body mismatch** — Rust `internal_chat` reads `model`/`message`
   strings (`routes.rs:1514-1532`); Python `ChatRequest` requires
   `provider_id`/`model_id` UUIDs (`api/gateway/schemas.py:12-27`).
6. **Contracts without an index file** — `docs/migration/contracts/` contains
   24 schemas and `fixtures/`, no index/README. Endpoints still without any schema:
   `provider-entry`, `summarize` (§2).
7. **Proposal-only contracts** — credential delivery (§17) and generation
   lifecycle (§18) are explicitly NOT implemented
   (`INTER_SERVICE_CONTRACTS.md:194,210`; `ADR-11.md:1`, `ADR-12.md:1`).

## 6. UNKNOWNs

- Whether Rust will ever serve the in-app session surface or only the public
  `/v1` edge: the docs say "chat first per invoke scope"
  (`routes.rs:1535-1536`) with no further scope.
- The canonical video path (`/v1/videos` vs `/v1/videos/generations`): both
  exist, no ADR chooses one.
- Whether `x-api-key` is a supported public contract or a Python convenience:
  no schema or ADR names it; only the Python parser accepts it.
