# Providers, Models, and Routing — Low-Level Design

## Provider families and adapters

Provider types (`models/provider.py` `ProviderType`): `OPENAI`, `ANTHROPIC_MESSAGES`, `GEMINI`, `VERTEX_AI`, `BEDROCK_CONVERSE`, `CUSTOM` (OpenAI-compatible). Adapter selection (`services/adapters/factory.py`):

```text
provider family → adapter family
model.primary_endpoint (wire path) → adapter class
provider default endpoint → when model endpoint missing
```

- OpenAI/CUSTOM support endpoints: `responses`, `chat_completions`, `embeddings`, `images/generations`, `audio/transcriptions`, `audio/speech`, `video/generations`.
- Anthropic: `messages`; Gemini/Vertex: chat endpoints; Bedrock: `converse`.
- `resolve_endpoint(provider, model)` uses `primary_endpoint` or legacy `endpoint_type` wire alias else provider default. `adapter_class` rejects unsupported provider/endpoint combinations with `ProviderError`.
- `build_adapter` attaches family timeout (`provider_timeout`: OpenAI/Custom 120s, Anthropic 120s, Gemini/Vertex 180s, Bedrock 300s) and passes credentials + model id + optional test transport.
- Endpoint dispatch (`services/adapters/dispatch.py::call_endpoint`) maps chat → `adapter.chat`, embeddings → `adapter.embed`, images → `generate_image`, audio → `transcribe`/`speak`, video → `generate_video`; every call runs through breaker `guarded_call` (bounded retries only for safe pre-byte errors).
- Wire translators: `services/gateway/unified.py::UnifiedRequest` is the single internal request shape (endpoint, model_identifier, messages/ChatMessage + media, system, max_tokens, temperature/top_p/stop, tools/tool_choice, reasoning_level/thinking_budget, prompt/media_options, raw, response_format); `services/adapters/translators.py` maps OpenAI/Anthropic/Gemini/etc.

Inference sidecars used by KB/memory/guardrails: [`inference-services.md`](inference-services.md).

## Provider management

Modules: `api/providers/{router,service,schemas}.py`, `api/providers/internal.py` (provider-entry seam), `services/provider_credentials.py`, `services/provider_health.py`, `models/provider.py`, `models/registered_model.py`.

- **Scopes**: personal providers (`user_id`, `org_id IS NULL`) and organization providers (`org_id`). Provider names unique per scope among live rows (partial UQs). Org provider mutations require `manage_providers` permission; org credential updates are permission-gated; personal credentials are never visible to orgs.
- **Credentials**: stored encrypted (`core/crypto.py` Fernet KEK envelope); `masked_credentials()` masks every value in responses (last 4 chars); `_guard_base_url()` runs `core/egress.assert_safe_url` before persist/probe (SSRF/DNS validation; `host.docker.internal` allowed non-prod only). `credential_security()` exposes encryption/KEK status; `reencrypt_provider_credentials()` supports rotation batches.
- **Validation & discovery**:
  - `POST /api/v1/providers/draft-validate` — validates supplied credentials against provider API via runtime probe seam without persisting.
  - `POST /api/v1/providers/register` — creates provider + models from wizard in one step.
  - `POST /api/v1/providers/{id}/validate` — live validation persisted status; results cached 300s.
  - `POST /api/v1/providers/{id}/discover` — discovers models and enriches metadata via model repository; results cached 900s; fixed-endpoint families reject non-chat endpoints.
  - `GET /api/v1/providers/{id}/reliability` — breaker/health status.
  - Probe calls route to `provider-runtime` `POST /internal/v1/probe` (or same-process fallback); probe errors sanitized (`sanitize_validation_message`), never include secrets; probe cache keyed by sha256 fingerprint and stores only validity + discovered metadata.
- **Provider health**: daily sweep + failure-triggered throttled revalidation (`services/provider_health.py`); observability events for status changes; admin `/api/admin/providers` aggregates.
- **Governance**: `provider_policies` table via `/api/v1/governance/provider-policies` tracks provider governance/stale state; no credentials there. `services/provider_health`/admin use aggregated data.

## Model registry (`models`)

- Registered model row (`AIModel`): `provider_id`, `model_id` (provider-scoped id), `name`, `primary_endpoint`/`supported_endpoints`, `endpoint_type` legacy mirror, per-1M prices (`input_price`, `output_price`, `cache_read_price`, `cache_write_price`, reasoning), `context_window`, `max_output_tokens`, capability flags (`supports_text/image/audio/video/ocr/text_embedding/multimodal_embedding/reasoning/tool_call/...`), `repository_model_key`, repository snapshot fields, `is_active`.
- CRUD under platform ownership (`/api/v1/models`); model visibility follows provider owner/org scope; 404 cross-owner. `/v1/models` public edge lists models allowed by key/owner scope; `/v1/me` returns key identity/budget summary.
- Costs/pricing resolution: `services/gateway/costing.py::prices_for_model` merges repository entry per-field (per-token scaled ×1M) over registered model prices; null/zero rates mean unpriced → money fields null downstream; pricing pin travels with ledger rows (`models.dev:<updated_at>` / `registered-model` / null).

## Model repository and provider catalog (Models.dev only)

Modules: `services/model_repository/{sources,sync,canonical,mapping,lookup,reading,scheduler}.py`, `api/repository/{router,internal,service}.py`, `api/catalog/`, models `canonical_model.py`, `model_repository.py`, `provider_catalog.py`.

- **Source policy**: Models.dev is the sole external catalog source (`.opencode/rules/fastapi-backend.md`). Do not add LiteLLM/OpenRouter or other external catalog sources; legacy LiteLLM/OpenRouter adapters remain only as provider adapters, not catalog sources. Source schema and field mapping: [`models-dev-source-schema.md`](models-dev-source-schema.md).
- **Tables**: `provider_catalog` (per models.dev provider slug: logo/doc/api/npm metadata, gateway-family mapping, capability flags; vanished providers deactivate never delete); `canonical_model` (models.json entries keyed by canonical id, no cost); `model_repository` (association rows keyed `model_key = {provider-slug}/{provider-scoped-id}` with pricing/caps/limits/modalities/reasoning_options/extra_cost; links `canonical_model_id` only when resolvable); `model_repository_sources` (source definitions); `model_repository_sync_runs` (bookkeeping/errors/snapshots).
- **Sync**: startup + 6h schedule (`scheduler.py`), manual `POST /api/v1/model-repository/sync`; lock `tollma:lock:model_repo_sync` (concurrent → 422). Idempotent upsert; per-record fault isolation; raw payloads preserved per row; empty/failed merge changes only bookkeeping (last-known-good stays); canonical disappearance nulls association link (never deletes rows). `catalog.json` fetched only as consistency check, discarded on mismatch with logged warning.
- **Lookup/mapping**: `lookup.py` best-effort match with 86400s cache (`tollma:repository:*`) and sync invalidation; `POST /api/v1/model-repository/map` maps discovered provider models to repository entries; `api/repository/internal.py` model-entry/match seams are the single gateway match path (owner-scoped POST; `org_ids` must equal key org).
- **Catalog API**: `/api/v1/catalog/providers` (paged search/filter), `/providers/{slug}`, `/providers/{slug}/connection-template` (suggestion only; never holds credentials or implies gateway support), `/stats`.

## Model routing (`services/routing/selector.py`)

Per-key routing configuration (`/api/v1/keys/{id}/routing`, `GET .../routing/decisions`; tables `key_routing_configs`, `routing_decisions`) selects a model deterministically:

1. Allow-list gate: entries `(provider_id?, model_id?)` with wildcard `None`; empty list = unrestricted. Overrides never bypass allow-list — rejected override returns no selection with reason.
2. Capability filter: required capabilities must be subset of model capabilities.
3. Strategy ranking with total tie-break `(model_id, provider_id)`:
   - `cost`: sum input+output price ascending, then context window desc;
   - `quality`: context window desc, then price;
   - `latency`: smaller context window first (static proxy pending reliability stats), then price.
4. Explicit override: if allowed and present in catalog, wins over strategy/capabilities (missing required capabilities recorded as warning); unknown/absent override rejected.

`SelectionResult` carries selected model, candidates with rank/price, excluded entries with reason (not_in_allow_list / missing_capability / override_rejected), and `reasons` for audit. Decisions recorded append-only (`routing_decisions`, request_id unique per key scope); read endpoint exposes decision history. No randomness.

## Validation rules and error behavior

- Provider create/update validates name uniqueness per scope, credentials presence, base URL SSRF check (422), fixed-endpoint constraints. Credentials masked in all reads; `GET /security` never returns material.
- Validation/discovery failures return typed validation results with sanitized messages; provider errors mapped through canonical `ErrorCode` and `provider_status`/`provider_code` preserved on gateway responses.
- Model registration validates provider ownership/org membership, endpoints against provider family support, numeric limits/prices non-negative; unknown future endpoints degrade safely to chat.
- Deleting providers/models respects ownership checks and does not orphan foreign data; API key model permissions reference model ids scoped to key org/owner (404 for invisibles).

## Tests

Backend: provider/validation/discovery tests, `test_pricing_parity.py`, `test_endpoints.py`, `test_validation_matrix.py`, model repository sync/lookup tests, routing tests, `test_ssrf_*` egress tests, runtime probe contract tests. Rust: `costing_oracle.rs`, `differential.rs`, API tests for `/v1/models` and `/v1/me`.

## Known limitations

- Vertex adapter auth parity is a known investigation area in historical audits; treat live GCP flows as requiring credential validation.
- Latency strategy uses static context-window proxy, not measured reliability/latency stats.
- `provider-entry` internal route has no dedicated schema file (documented gap).
- Catalog sync depends on outbound network to models.dev; offline deployments retain last synced data but cannot refresh.
