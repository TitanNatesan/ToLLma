# Embedding Production Configuration (verified live 2026-11-09, branch `org`)

The `embd` service (`embd/src/embd`) serves text embeddings behind internal
Bearer auth. Standalone deploys seed the registry from env (no database);
the backend pins collections to registry rows. Current state: **one live
seed model**, verified end-to-end (embed → Qdrant → retrieve).

## Current seed (live, VERIFIED)

| Variable | Value |
|---|---|
| `EMBD_SEED_MODEL_KEY` | `nomic-embed-text:latest` (exact id **with `:latest`** — the gateway 500s on the bare id) |
| `EMBD_SEED_DIMENSIONS` | `768` |
| `EMBD_SEED_PROVIDER` | `external` |
| `EMBD_SEED_METRIC` | `cosine` (default) |
| `EMBD_SEED_VERSION` | `1` (default) |
| `EMBD_PLATFORM_DEFAULT` | `nomic-embed-text:latest` (required — no hardcoded fallback; unset fails closed "no servable model") |

Seed row shape (`embd/api/app.py::_seed_rows`): single active row,
`modalities: ["text"]`, `normalize: True` via engine default. `/ready`
is 200 iff ≥ 1 active row has verified (non-null) dimensions.

## Adapter (how the seed model is served)

| Variable | Value |
|---|---|
| `EMBD_ADAPTER_KIND` | `openai-compatible` (`POST {base}/embeddings`, `{model, input}` shape) |
| `EMBD_ADAPTER_URL` | `<OPENWEBUI_BASE_URL>/v1` (live: `<OPENWEBUI_HOST>/api/v1` — host redacted, see OCR_PRODUCTION_CONFIGURATION.md Key handling) |
| `EMBD_ADAPTER_KEY` | OpenWebUI API key (gitignored `.env` only — never committed, never printed) |
| `EMBD_ADAPTER_KIND=custom` alt | `CustomEndpointEmbeddingAdapter` (`{model, inputs, kind}` body, `/embed` path) for TEI/vLLM/custom shapes; override `payload_builder`/`response_parser` for exotic deployments |

Guards: returned vector count must equal input count; vector dims must equal
the registry pin or `EmbeddingDimensionError` (no silent space mixing);
malformed payloads → 503, never 500. Engine L2-normalizes when
`row.normalize` is set (seed default True).

## Resolution precedence (no silent substitution)

`resource_pin` (collection pin, e.g. `knowledge_bases.embedding_model_id`) →
`user_override` → `org_default` → `platform_default`. A named-but-missing
key → 404; inactive/unverified-dims row → 503; wrong modality → 422.
Any explicit selection never falls back to another space.

## Wiring

- Backend → embd: `EMBD_URL=http://embd:8002` (compose DNS) +
  `INTERNAL_EMBED_TOKEN` Bearer (`tollms/services/embeddings/client.py`).
  Data routes 401 without the token; `/health` stays open for probes.
- Backend registry mirror: user/org embedding-model rows
  (`owner-scoped`, 404-oracle, KB pin 422-guarded) resolve to platform rows
  for inference; collection names embed the model key
  (`qdrant_store.collection_name`), so a model change is a new collection,
  never mixed dims (dual-write/backfill/cutover/rollback covered in
  `EMBD_OCR_E2E_REPORT.md` workflow E).

## How to swap models

1. Confirm the candidate on the deployment: `GET {EMBD_ADAPTER_URL}/models`
   lists the exact id (copy verbatim, tag included) + a single-embed probe
   returns the expected dims.
2. Standalone: set `EMBD_SEED_MODEL_KEY` / `EMBD_SEED_DIMENSIONS`
   (+ `EMBD_PLATFORM_DEFAULT` = same key), `docker compose up -d embd`,
   then `GET /ready` must be 200 and a single embed must return finite
   vectors of the pinned dims.
3. Backend-registered alternatives: add an `embedding-models` row with the
   new key + dims (admin/platform), pin a KB to it, backfill into the new
   collection, cut over, retire the old (mechanics already live-tested
   384d↔768d).
4. Known provider quirk: bulk `N>1` inputs fail at this OpenWebUI deployment
   (fail-closed, defect D2) — bulk callers must send one input per request
   until the provider is fixed. `embed_batch` chunking covers this when
   `max_batch=1`.

## Verification evidence (2026-11-09)

- `/ready` 200 `{"ready": true}`; live single-embed 768d finite vectors.
- E2E B–F + A–E live suites green against this seed (see
  `LIVE_INTEGRATION_REPORT.md`, wave-2 update).
- Bulk N>1 fails closed at provider (D2, documented, not retried blindly).

## Relation to the catalog policy

`embd/engine/defaults.py` still carries the Qwen3-VL-Embedding-2B
UNVERIFIED placeholder (`VERIFIED=False`, dims None) as the aspirational
platform default. It is NOT seeded and serves NOTHING until an operator
confirms it via models.dev + deployment `/v1/models` per that module's
runbook. The live seed above is env config, not a catalog claim.
