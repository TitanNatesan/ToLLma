# Inter-Service Contracts — S1 Python decomposition (S1-01)

> **Status note (current tree):** this file is retained as the active field-level contract design record referenced by project rules and source comments. Several originally proposed elements are now implemented: the credential broker (`POST /internal/v1/credential-mint|resolve|redeem`, `vault:s3-cred:*` confidential refs redeemed by `provider-runtime`) and spend/budget/ledger/model-entry seams are live and exercised by tests; section §17/§18 proposal wording below is historical and superseded by implementation (generation lifecycle remains partially Python-owned). Authoritative schemas/fixtures remain `docs/migration/contracts/*.schema.json`; current implementation/guide is `docs/design/api/internal-api-contracts.md`. Scope/versioning/header rules in §§1–3 remain normative.

Original header (historical): Branch `rust-dev`. Status: contract-first definitions; no code implements them yet.
Schemas: `docs/migration/contracts/*.schema.json` (draft 2020-12), generated from the
existing classes via `TypeAdapter(...).json_schema()` — exact commands in §16.
Fixtures: `docs/migration/contracts/fixtures/*.json` (valid + edge per streaming-relevant contract).

Global rules apply to every contract (§1–§3). Per-contract §4–§18 give fields with
`source file:line`, validation, error, versioning, idempotency, timeout behavior.

## 1. Versioning policy

- Paths are versioned: `/internal/v1/...`. Breaking change ⇒ new major (`/internal/v2/...`); v1 stays until all callers migrate.
- Within v1: **additive only** — new optional fields, new enum variants. Never rename, remove, or retype a field.
- `additionalProperties`: producers MUST NOT send undeclared fields on `ledger_append` rows
  (schema enforces); all other contracts' consumers MUST ignore unknown fields (forward compat for Rust serde: `#[serde(default)]`, no `deny_unknown_fields` except ledger rows).

## 2. Backward-compat rule

- Enums are **open**: unknown variants coerce to the safe default and are audit-logged, never crash.
  Precedent: unknown evaluator verdicts coerce to `allow` (`services/guardrails/evaluation.py:171-176`).
- Money is **Decimal-as-string per-1M** on the wire (`"$12.50"` → `"12.500000"`); micro-USD integers stay Valkey-internal only (`services/gateway/limits.py:17-19`).
- `null` means unknown/unpriced, never zero: H1 NULL-when-unpriced (`services/gateway/costing.py:37-46`).

## 3. RequestContext headers (end-to-end, ADR-06)

| Header | Required | Semantics |
|---|---|---|
| `X-Request-ID` | yes | Opaque correlation id, created at ingress, propagated every hop. NEW as a header; today only a local 8-hex access id (`main.py:182`) and `ClientMeta.request_id = uuid4 hex` (`api/public_gateway/service.py:117`). |
| `X-Deadline-Ms` | yes | **Remaining** budget ms at send time; each hop decrements and takes `min(remaining, local timeout)`. NEW. |
| `X-Service-Name/Version` | yes | e.g. `gateway/0.1.0`. Callee rejects unknown callers. NEW. |
| `Idempotency-Key` | no | Opaque ≤128 chars, shape `^[A-Za-z0-9:_\-.]{1,128}$` (`services/reliability/idempotency.py:59,61-84`); overlong/shape-bad ⇒ 422, never silent truncate/disable. |
| `X-Tollma-Session-Key` | no | Opaque ≤128 cross-plane grouping, never auth (`api/public_gateway/service.py:113`). |

Timeout/deadline defaults by call kind: S1→S2 invoke = `min(X-Deadline-Ms remaining, provider_timeout family)` — OPENAI/CUSTOM 120s, ANTHROPIC 120s, GEMINI/VERTEX 180s, BEDROCK 300s (`services/reliability/breaker.py:101-109`); S1→S3/S4 unary reads/appends ≤50ms SLO then breaker-guarded fail per §5 polarity; guardrail eval ≤ `evaluator_timeout_ms` default 5000ms (`models/guardrail.py`) behind a 12s sync bridge (`services/guardrails/enforcement.py:333`). Cancel propagates as connection close on streams and as `cancel_requested` Valkey flag on generations (`services/generation.py:253-264`).

## 4. UnifiedProviderRequest — S1→S2 `POST /internal/v1/invoke`

Core fields from `UnifiedRequest` (`services/gateway/unified.py:15-36`); envelope (`request_id`, `deadline_ms`, `credential_ref`, `service_identity`, `idempotency_key`) is NEW for the split.

| Field | Type | Req | Source | Validation |
|---|---|---|---|---|
| `endpoint` | string | yes | `unified.py:18` | one of chat/responses/messages/images/edits/videos/models; S2 dispatches (`dispatch.py:19-54`) |
| `model_identifier` | string | yes | `unified.py:19` | `"provider/model"` or short alias |
| `messages` | ChatMessage[] | yes | `unified.py:20` | `role`+`content` (`adapters/base.py:27-29`); `media: MediaPart[]` (`base.py:17-23`); `extra` dict carries wire tool payloads (`base.py:31-36`) |
| `stream` | bool | no (default false) | `unified.py:21` | — |
| `system` | string\|null | no | `unified.py:22` | prepended as system message (`unified.py:38-42`) |
| `max_tokens` | int\|null | no | `unified.py:23` | >0 when set |
| `temperature`/`top_p` | number\|null | no | `unified.py:24-25` | — |
| `stop` | string[]\|null | no | `unified.py:26` | — |
| `tools`/`tool_choice` | array/any\|null | no | `unified.py:27-28` | tool-call fragments accumulate by id/index (`base.py:248-267`) |
| `reasoning_level` | string\|null | no | `unified.py:29` | `none`/`default` = off (`base.py:87`); budgets via `thinking_budget` (`base.py:96`) |
| `prompt`/`media_options` | string/dict | no | `unified.py:31-32` | media endpoints |
| `raw` | dict | no | `unified.py:34` | pass-through, never interpreted |
| `response_format` | string | no (default `openai`) | `unified.py:36` | `openai`\|`anthropic`\|`responses` |
| `request_id` | string | yes (NEW) | §3 | non-empty; end-to-end |
| `deadline_ms` | int ≥1 | yes (NEW) | §3 | remaining ms |
| `credential_ref` | `{ref, expires_at}` | yes (NEW) | ADR-11 | opaque broker ref; raw secrets NEVER on wire |
| `service_identity` | string | yes (NEW) | §3 | S2 accepts S1 only |
| `idempotency_key` | string\|null | no | `idempotency.py:61` | ≤128, shape-checked |

Error: 422 unknown endpoint/model (`dispatch.py:50`, `factory` resolve); downstream provider errors surface as `ProviderError` (§7), never raw. Versioning: additive fields only. Idempotency: winner executes, fingerprint mismatch ⇒ 422, in-flight duplicate waits 30s then 409, completed duplicate replays with zero provider I/O and zero accounting touch (`idempotency.py:1-18,189-206,215-232`). Timeout: §3 family table; no retry after first streamed byte (`breaker.py:121-133`).

## 5. ProviderStreamChunk — S2→S1 SSE event

Verbatim `StreamChunk` (`services/gateway/adapters/base.py:40-53`): `delta` (default `""`); `prompt_tokens`, `completion_tokens`, `total_tokens`, `cache_read_tokens`, `cache_write_tokens`, `reasoning_tokens` (int\|null); `images` array; `tool_call_delta` (`{index,id,name,arguments_delta}`); `finish_reason` (provider-native string\|null).

- Validation: usage fields null until known; terminal condition = `finish_reason` non-null (providers MAY split finish and usage across two consecutive chunks — e.g. OpenAI adapter yields finish-chunk then usage-chunk; consumers must drain to end-of-stream, not stop at the first terminal chunk). S1 runs finalize exactly once at end-of-stream.
- Terminal usage extraction precedent: `BaseProviderAdapter.chat` accumulates last-seen usage (`base.py:218-245`); cache/reasoning shapes normalized by `usage_extras` (`base.py:328-352`, never raises).
- Error: mid-stream failure ⇒ S1 emits `interrupted` envelope `{event, code: STREAM_INTERRUPTED, retryable: true, trace_id}` (`breaker.py:307-313`); no retry after bytes delivered.
- Timeout: provider family timeout; cancel = close + Valkey flag.

## 6. ProviderResponse (non-stream) — S2→S1

Verbatim `ChatResult` (`adapters/base.py:57-70`): `text`; token counters default 0 (`prompt/completion/total/cache_read/cache_write/reasoning`); `images`; normalized `tool_calls [{id,name,arguments}]` (fragment `index` stripped, `base.py:242-243`); `finish_reason`. Retry: bounded 3 attempts, only safe codes, never after client-visible bytes (`breaker.py:62-69,135-163`).

## 7. ProviderError — normalized, provider signal preserved

Envelope from `ApplicationException.to_payload` (`core/exceptions.py:84-92`): `{success: false, error: {code, message, retryable, timestamp}}`. `code` ∈ `ErrorCode` taxonomy (`exceptions.py:22-50`); `retryable` from `RETRYABLE_CODES` (`exceptions.py:53-61`); 429/503 carry `Retry-After` (`exceptions.py:247-248`); 422 shape for validation failures (`exceptions.py:251-258`).

- `retryable` never true for auth/not-found/validation/local-deny (`breaker.py:71-80`).
- Classification preserves provider signal (`classify_provider_failure`, `exceptions.py:207-233`): 401/403→INVALID_CREDENTIALS, 404→MODEL_NOT_FOUND, 429→RATE_LIMITED, timeout shapes→TIMEOUT, 5xx→MODEL_UNAVAILABLE.
- NEW additive fields `provider_status` (int\|null) and `provider_code` (string\|null): today the raw signal survives only inside `message`. `code` stays the taxonomy; nothing downstream may branch on raw fields.

## 8. KeyContext — S3→S1 `GET /internal/v1/key-context` (bulk, cached)

Verbatim `KeyContext` + `KeyPolicy` + `ModelPermission` (`services/api_keys/keys.py:57-105`).

| Field | Source | Validation |
|---|---|---|
| `key_id`, `user_id`, `org_id` (null = personal) | `keys.py:84-94` | UUID; org keys additionally require live ACTIVE membership (`keys.py:353-388`, 404-oracle deny as unknown) |
| `name`, `key_prefix`, `enabled`, `expires_at` | `keys.py:86-89` | expired ⇒ 404-oracle (never 403) |
| `policy.{max_budget_usd, budget_reset_days, expires_at, rpm, rph, rpd, tpm, tpd, daily_spend_limit, monthly_spend_limit}` | `keys.py:67-77` | all nullable; null = uncapped |
| `model_permissions[]` (empty = unrestricted) | `keys.py:96,107-138` | allow-list match on provider+model, enabled only |
| `allow_rules[]`, `deny_rules[]` | `keys.py:97-98` | deny wins; unparseable/missing client IP fails CLOSED when any rules exist (`key_policy.py:66-87`) |
| `owner_is_active`, `owner_is_deleted`, `owner_pending_deletion` | `keys.py:99-105` | snapshot at compile; 403 on inactive/deleted/pending (`key_policy.py:242-249`) |

TTL: compiled contexts cached `CONTEXT_TTL_SECONDS = 30` (`keys.py:27`); tombstones outlive cache at +60s (`keys.py:30`) so revoked hashes stay dead across the recache race (`keys.py:189-207`, fail-closed read). Error: unknown ⇒ null (401 upstream); S3 down ⇒ S1 serves cached ≤30s, spend-gate fail-closed. Idempotency: read-only, none. Timeout: 50ms SLO; on timeout use cache or fail per polarity (§3).

## 9. ModelEntry — S4→S1 `GET /internal/v1/model-entry`

From `AIModel` (`models/registered_model.py:107-141`) merged with repository intelligence (`services/model_repository/lookup.py:203-285 suggest_payload`, per-token→per-1M `per_1m`). Required: `model_id`, `name`, `input_price`, `output_price` (Decimal-as-string per-1M), `priced`. Optional: `provider_id`, `provider_type`, `primary_endpoint`/`supported_endpoints` (wire paths; endpoint fallback `factory` default), `context_window`, `max_output_tokens`, `repository_model_key`, `pricing_pin`, capability flags. Lookup: best-effort match with `REPOSITORY_MODEL = 86400`s cache + sync invalidation (`lookup.py:56-70`, `cache/constants.py:30`); miss ⇒ S1 uses registered-model prices with pin `registered-model`, never blocks. Error: fail-open to registered prices; `priced=false` downstream nulls money.

## 10. PricingSnapshot — per-1M Decimal-as-string + pin + priced

Core `PriceSet` (`services/gateway/costing.py:58-65`, per-1M; zeros = unpriced): `input/output/cache_read/cache_write/reasoning`. Plus `pricing_pin`: `models.dev:<row updated_at iso>` | `registered-model` | null (`costing.py:19-34`); `priced`: `is_priced` — any nonzero rate (`costing.py:37-46`).

- Merge rule: repository wins per-field, model fills gaps; repo per-token scaled ×1M; never raises (`costing.py:106-132`).
- Billing math (pure, `costing.py:82-103`): prompt totals are INCLUSIVE — cache lines bill only discounted rates on uncached remainder; reasoning prices at output rate unless explicit.
- `priced=false` ⇒ money MUST be null downstream (prompt-log capture gates on `priced`, `public_gateway/service.py:861-863`; generation `_promptlog_capture cost=... if priced`, `generation.py:558-562`). History never re-prices: pin travels with the row.

## 11. BudgetReservation / Settlement / Refund — S1→S3 holds API

From `create_hold`/`acquire`/`settle_hold`/`refund_hold` (`services/budgets/holds.py:35-163`) + `BudgetHold` columns (`models/budgets.py:106-...)`, scopes `user|org|key|agent`, statuses `held|settled|refunded|expired` (`models/budgets.py:95-99`), `amount_micros > 0`.

- Reserve: gate passes through `enforce_chat_policy` first (`holds.py:69-99`) — order owner→enabled/expired(404-oracle)→IP→allow-list→PG-spend→pools→Valkey (`key_policy.py:219-285`); then mirror row `held` with `DEFAULT_HOLD_TTL_SECONDS = 300` (`holds.py:32`).
- Settle (`held→settled`): swaps reservation to actuals via `record_usage` path (`holds.py:102-132`).
- Refund (`held→refunded`): 0/0 releases reservation (`holds.py:135-163`); generation driver bills estimated actuals when partial output exists, 0/0 only when nothing billable (`generation.py:739-775`).
- Reconciler closes stale `held→expired` with NO Valkey touch — counters self-heal by TTL (`holds.py:202-221`); terminal rows purged after 90d (`holds.py:166-199`).
- Spend math: ledger actuals in-window + OPEN holds only; settled rows excluded (audit only, else double-bill) (`pools.py:29-34,50-61`). `check_pools` fail-open legacy; `check_pools_closed` fail-closed for new session-billed paths (`pools.py:171-212`).
- Idempotency: `request_id`-scoped reservation keys (`limits.py:144-150`); duplicate delivery settles/refunds once (row guard `status == "held"`, `holds.py:119-121,150-152`).
- Timeout: 50ms SLO; on S3 timeout S1 fails closed for new reservations (no phantom spend), refunds outstanding via TTL-heal.

## 12. GuardrailVerdict — S4→S1 `POST /internal/v1/guardrail-eval`

Verdict keys from `_verdict` (`services/guardrails/evaluation.py:249-261`): `verdict allow|warn|block`, `confidence 0..1`, `categories[]`, `reason` (≤500, centrally redacted), `evaluator_type`, `failure_kind` (null when clean), `latency_ms`, `positive`. Action floor from `effective_action` (`evaluation.py:272-295`): `allowed|warned|blocked|fallback_continued`; evaluator blocks always win; `monitor` is log-only. Policy fields: `policy_id/name`, `enforcement monitor|warn|block`, `stage pre|post|both` (`models/guardrail.py:119-120`), `delivery_mode` (`guardrail.py:121`), `failure_action allow|block` (`guardrail.py:127`, default `allow`).

- Order: deterministic scan first (sync, cheap), then laya/moderation/JEV with policy timeout, then optional LLM escalation (`evaluation.py:26-134`); isolated category allow-lists (`evaluation.py:179-194`).
- Excerpts: redacted only, never raw text — input/output capped 2000 chars (`enforcement.py:33-38`), secret shapes scrubbed (`deterministic.py:190-206`, 500 cap). 403 messages carry category only (`enforcement.py:87-96`).
- Trigger rows written when `log_triggers`; notify on warn/block/failure (`enforcement.py:163-232`).
- Failure behavior: evaluator failure degrades per `failure_action` (`evaluation.py:91-97,124-130`); bridge death fail-closed only when a blocking pre policy has `failure_action == block`, else fail-open + `bridge_timeout` trigger (`enforcement.py:361-412`). Post path never raises, never touches usage counters (`enforcement.py:100-156`); streaming delivery cannot be withheld — blocked post verdicts are recorded as `blocked` audit, never downgraded (`generation.py:564`, `public_gateway/service.py:1275-1279`).
- Timeout: `evaluator_timeout_ms` default 5000; sync bridge 12s.

## 13. LedgerAppend — S1→S3/S4 `POST /internal/v1/ledger-append`

`{target: api_request_logs|request_logs|messages, request_id, idempotency_key?, row}`. Target routes to the owning service (S3 owns `api_request_logs`; S4 owns `request_logs` + `messages`); S1 never opens PG to owner tables.

- Public variant: `ApiLogEntry` (`services/gateway/api_logs.py:214-240`) — metadata only, no payloads ever; `request_id` (indexed, `models/api_key.py:237`); UA parsed by regex, geo NULL without DB / `local` for private (`api_logs.py:62-207`); `total = input+output` derived when absent (`api_logs.py:243-246`); success-only `last_used_at` stamp in same savepoint (`api_logs.py:296-313`); insert never raises, caller-owned commit (`api_logs.py:261-264).
- Internal variant: `RequestLogEntry` (`services/request_logs.py:24-50`) — `status: success|failed|cancelled|regenerated`, `is_regeneration`, `is_streaming`, `usage_estimated`.
- Message variant: `messages` triplet fields (`models/message.py`: `status:134`, `error_code:142`, `usage_estimated:155`, `prompt_tokens:162`, `total_cost:170`, `latency_ms:174`); dedupe via `ix_messages_client_key` unique (`message.py:83-86`) — same-key retries adopt.
- Exactly-once: idempotent replay never appends twice — losers never reserve and replay with zero accounting touch (`idempotency.py:11-17`); generation finalize writes once per terminal path (`generation.py:433-472`).
- Error: append failures are isolated per row (savepoint, never poison caller tx); S3/S4 down ⇒ S1 fails closed on the request (no unlogged success). Timeout: 50ms SLO; ledger is synchronous in owner tx (ADR-04), events are for derived views only.

## 14. GenerationCreated / Completed / Cancelled — S1↔S4 lifecycle events

Created fields from `GenerationSpec` scalars (`services/generation.py:59-110`): `generation_id` (= message id), `conversation_id`, `key_request_id` (the idempotency/client key carried on the spec, surfaced as `request_id` on the wire), `user_id?`, `provider_type`, `model_label`, `provider_id?`, `model_id?`, `org_id?`, `api_key_id?`, `run_id?`, `is_regeneration`, `session_id?`, per-1M price strings ×4. Terminal payload keys from `_terminal_payload` (`generation.py:857-886`): `status COMPLETED|CANCELLED|FAILED`, `usage{prompt,completion,total,cache_read,cache_write,reasoning}`, `cost{input,output,total,cache_read,write,reasoning}` Decimal-as-string, `usage_estimated`, `latency_ms`, `attachments[]`, `error?`, `error_code?`, `finish_reason?`, `pricing_version?`, `priced`.

- Exactly-once finalize: one terminal path per outcome (`_finish_completed/cancelled/failed`); partial content bills estimated actuals; shutdown/interrupt persists FAILED with reason (`generation.py:329-387`).
- Cancel: `cancel_event` + durable Valkey `cancel_requested` flag (`generation.py:253-264`), polled every 25 chunks (`generation.py:55,843-845`); in-flight chunks may persist (documented, `generation.py:796-807`).
- Reattach/buffer: `current_buffer` + subscriber queues (`generation.py:273-297`); startup sweeps `QUEUED/RUNNING→FAILED` (`generation.py:909-934`).
- Idempotency: `client_key` unique per user adopts same-key retries; concurrent same-conversation starts 409 (`api/gateway/service.py:1710-1725`).

## 15. UsageRecord — `usage.recorded` outbox event

From the v1 event set (`DATABASE_AND_EVENT_OWNERSHIP.md §4`): `request_id, key_id?, user_id?, org_id?, provider?, model?, tokens{prompt,completion,total,cache_read,cache_write,reasoning}` (`UsageTokens`, `costing.py:49-54`), `costs_usd{input,output,cache_read,cache_write,reasoning,total}` (`CostBreakdown`, `costing.py:69-75`, Decimal-as-string), `latency_ms?`, `streaming`, `estimated`. At-least-once + idempotent consumers (`request_id`/`event_id` dedupe); per-aggregate causal order only; never carries money authority (ledger-append does).

## 16. Schema export commands (reproducible)

Run from repo root with the backend venv (read-only; writes only `docs/migration/contracts/*.schema.json`):

```bash
backend/.venv/bin/python /tmp/opencode/gen_contracts.py   # full regeneration (script text archived below)
```

Per-file equivalents (each prints that file's schema; redirect to reproduce one file).
Core-class files are pure `TypeAdapter` exports:

```bash
backend/.venv/bin/python -c "from pydantic import TypeAdapter; from tollms.services.gateway.unified import UnifiedRequest; import json; print(json.dumps(TypeAdapter(UnifiedRequest).json_schema(), indent=2))"   # unified_provider_request core
backend/.venv/bin/python -c "from pydantic import TypeAdapter; from tollms.services.gateway.adapters.base import StreamChunk; import json; print(json.dumps(TypeAdapter(StreamChunk).json_schema(), indent=2))"   # provider_stream_chunk
backend/.venv/bin/python -c "from pydantic import TypeAdapter; from tollms.services.gateway.adapters.base import ChatResult; import json; print(json.dumps(TypeAdapter(ChatResult).json_schema(), indent=2))"   # provider_response
backend/.venv/bin/python -c "from pydantic import TypeAdapter; from tollms.services.api_keys.keys import KeyContext; import json; print(json.dumps(TypeAdapter(KeyContext).json_schema(), indent=2))"   # key_context
backend/.venv/bin/python -c "from pydantic import TypeAdapter; from tollms.services.gateway.costing import PriceSet; import json; print(json.dumps(TypeAdapter(PriceSet).json_schema(), indent=2))"   # pricing_snapshot core
backend/.venv/bin/python -c "from pydantic import TypeAdapter; from tollms.services.gateway.api_logs import ApiLogEntry; import json; print(json.dumps(TypeAdapter(ApiLogEntry).json_schema(), indent=2))"   # ledger_append public row
backend/.venv/bin/python -c "from pydantic import TypeAdapter; from tollms.services.request_logs import RequestLogEntry; import json; print(json.dumps(TypeAdapter(RequestLogEntry).json_schema(), indent=2))"   # ledger_append internal row
```

Envelope/composed files (`provider_error`, `model_entry`, `budget_*`, `guardrail_verdict`,
`ledger_append` wrapper, `generation_lifecycle`, `usage_record`, `request_context`) are built in
the same generator run from the live `ErrorCode` enum plus the field sources cited per-section;
re-running the generator reproduces them byte-for-byte.

Validation (throwaway, no repo files added):

```bash
python3 - <<'EOF'   # system python: every fixture vs its schema (jsonschema, draft 2020-12)
EOF
backend/.venv/bin/python - <<'EOF'   # venv python: every fixture vs its live dataclass (+is_priced, model_allowed)
EOF
```

Result 2026-11-25: 10/10 schema PASS; 7/7 live-model PASS (incl. internal `RequestLogEntry` branch proven via derived row).

## 17. Credential delivery — DECISION PROPOSAL (NEEDS HUMAN APPROVAL, not implemented)

Current flow (evidence): providers' credentials are Fernet-encrypted at rest (`core/crypto.py:1`, `ALGORITHM="fernet"`, key from `SECRET_KEY` env); gateway decrypts in-process (`decrypted_credentials`, `api/providers/service.py:46`) and hands the dict to `build_adapter` (`api/gateway/service.py:1528-1529`, also `:1215`, `:2189`).

Proposed mechanism — **short-lived per-request credential pass-through S3→S1→S2**:

1. S1 resolves key/model, calls S3 `GET /internal/v1/credential` with `{provider_id, request_id, service_identity}` (mTLS/service token).
2. S3 decrypts from its own store, mints a **single-use opaque ref** (`vault:s3-cred:<rand>`, TTL **60s**, bound to `request_id` + caller identity), returns `{credential_ref, expires_at}` — never the secret.
3. S1 embeds only `credential_ref` in `UnifiedProviderRequest` (§4) and POSTs to S2.
4. S2 redeems the ref against S3 (`POST /internal/v1/credential/redeem`: one redemption marks consumed; second use ⇒ 403), holds plaintext in memory only for the request, zeroes after adapter teardown.
5. TTLs: ref 60s; S1 must redeem within `deadline_ms`; S3 audit-logs mint+redeem (who/request_id/provider, never secret material).

What S1 may never persist/log: raw secrets, decrypted credential bytes, or refs outside the in-flight request span — no Valkey, no ledger, no access-log field (refs are redacted like key material in `write_tombstone`, `keys.py:166-186`).

Trade-offs: broker-executes (S3 calls provider) was rejected — it puts bulk bytes + SSE fan-out through the control plane and duplicates adapter code. Pass-through keeps bytes S1↔S2↔provider and S3 as pure broker. Cost: one extra S3 round-trip on cache-miss; mitigated by S1 caching only the *ref-binding decision*, never secrets (refs are single-use, so no ref cache — the 60s TTL bounds the window instead).

## 18. Generation lifecycle — PROPOSAL (S1-05 input, not implemented)

- ID creation: S4 (workspace owner of `messages`) creates the assistant row first (`QUEUED`), returns `generation_id`; S1 never invents message ids. (Today `start_generation` creates the row synchronously before spawn, `api/gateway/service.py:1719-1725`.)
- State ownership: S4 owns row status; S1 owns SSE session state + buffers (`GenerationManager` split: registry/subscribers stay S1, `_store_final/_log_request` move behind `ledger-append`). Valkey pointers (`generation:*`, 3600s TTL, `generation.py:52,211-243`) become S1-owned session keys; the durable `cancel_requested` flag stays readable by whoever drives the stream.
- Cancel propagation: client disconnect ⇒ S1 sets cancel flag + closes S2 stream; S2 aborts provider iterator (`_cancellable_stream` pattern, `generation.py:796-845`); partial content finalizes via `ledger-append(target=messages, status=CANCELLED)` with `usage_estimated=true`.
- Reattach: S1 serves `current_buffer` + live deltas by `generation_id`; S4 backfills from the row for refresh-after-terminal.
- Restart: exactly-once finalize is by `(request_id, idempotency_key)` — replays adopt via `client_key` unique index, never create a second row; stale `RUNNING` rows swept to FAILED on startup (`generation.py:909-934`).
