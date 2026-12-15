# Models.dev Source Schema

Models.dev is the sole external source of ToLLma model-catalog metadata. Runtime inference adapters (OpenAI, Anthropic, Gemini, Vertex, Bedrock, CUSTOM) are a separate concern. Verified against live `?type=all` responses; sanitized examples below.

## Endpoints and responsibilities

| Endpoint | Top level | Entries | Contributes |
|---|---|---|---|
| `GET https://models.dev/api.json?type=all` | object keyed by provider slug | provider objects with nested `models` dict | Provider-scoped offerings: provider model ids, pricing, limits, modalities, capabilities, reasoning options |
| `GET https://models.dev/models.json?type=all` | object keyed by canonical full id | canonical model objects, no cost | Provider-agnostic canonical metadata: identity, family, capabilities, limits, dates |
| `GET https://models.dev/catalog.json?type=all` | `{providers, models}` | byte-identical to api.json + models.json | Redundant combination; fetched only as consistency check (counts); payload discarded with logged warning on mismatch |
| `GET https://models.dev/logos/{provider-id}.svg` | SVG | — | Provider logo; `{provider-id}` exact api.json provider slug |

`?type=all` includes specialized model types omitted by default.

## Provider entry (`api.json`, abridged)

```json
{
  "id": "anthropic",
  "env": ["ANTHROPIC_API_KEY"],
  "npm": "@ai-sdk/anthropic",
  "name": "Anthropic",
  "doc": "https://docs.anthropic.com/",
  "models": {
    "claude-haiku-4-5": {
      "id": "claude-haiku-4-5",
      "name": "Claude Haiku 4.5 (latest)",
      "description": "...",
      "family": "claude-haiku",
      "attachment": true,
      "reasoning": true,
      "reasoning_options": [{ "type": "budget_tokens", "min": 1024 }],
      "tool_call": true,
      "structured_output": true,
      "temperature": true,
      "knowledge": "2025-02-28",
      "release_date": "2025-10-15",
      "last_updated": "2025-10-15",
      "modalities": { "input": ["text", "image", "pdf"], "output": ["text"] },
      "open_weights": false,
      "limit": { "context": 200000, "output": 64000 },
      "cost": { "input": 1, "output": 5, "cache_read": 0.1, "cache_write": 1.25 },
      "canonical_model_id": "anthropic/claude-haiku-4-5"
    }
  }
}
```

- Model dict keys are provider-scoped ids, not full ids; nested gateway providers may carry third-party ids verbatim.
- `canonical_model_id` is present on a subset of entries and resolves into models.json when present; absent entries keep `canonical_id NULL` (identity never guessed from display names).
- `cost` is `$/1M tokens` (stored per-token, scaled on ingest); observed dimensions: `input`, `output` (always together when present), `cache_read`, `cache_write`, `reasoning`, `input_audio`, `output_audio`, `tiers`, `context_over_200k`. First six map to columns; rest stored verbatim in `extra_cost` JSONB. Missing cost = unavailable (`NULL`), never zero-filled.
- `limit` is `{context, output}` or `{context, input, output}`; `max_input_tokens = limit.input` when present else `limit.context`.
- `reasoning_options` is polymorphic (`effort` values, `budget_tokens` min/max, `toggle` default), stored verbatim as JSONB and rendered dynamically by frontend.
- `modalities.input/output` string lists (`text`, `image`, `pdf`, `video`, `audio` observed).

## Canonical entry (`models.json`, abridged)

Same model fields minus `cost` and `canonical_model_id`, keyed by full id (e.g. `bytedance-seed/seed-2.0-pro`). Every api.json `canonical_model_id` observed resolves here.

## Reconciliation rules

- `model_repository` rows are provider-model associations keyed `model_key = {provider-slug}/{provider-scoped-id}` (canonicalized separators/case; never rewritten — registered models link via this string).
- `canonical_model` rows come from models.json keyed by entry id.
- Association → canonical link set only when `canonical_model_id` resolves into synced canonical set, else NULL; canonical disappearance never deletes associations and never deactivates repository rows (FK `ON DELETE SET NULL`; sync never deletes canonicals).
- Empty merge (all endpoints failed/anomalous) changes nothing except sync bookkeeping — last-known-good catalog stays servable.
- Failed/partial syncs are fail-closed for data (only bookkeeping changes).
- Provider catalog rows (`provider_catalog`) are upserted by stable provider slug with logo/doc/api/npm metadata, gateway-family mapping, capability flags; vanished providers deactivate (never delete). Catalog metadata never holds credentials and never overrides ToLLma operational state (adapters, credential schemas, enabled flags).
- Policy: new catalog metadata requirements must first be evaluated against this schema; do not introduce other external catalog sources. Missing upstream fields are never fabricated.
