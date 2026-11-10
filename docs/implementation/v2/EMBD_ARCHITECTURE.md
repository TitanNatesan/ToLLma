# EMBD Architecture (model-agnostic, current)

`embd` is a private FastAPI inference service. It serves ONE active embedding
model selected from a verified catalog, driven by env config, backend admin
API, or its own admin API. No OpenWebUI, no external inference on local paths.

## Components (single manager, no competing lifecycles)

```text
router (HTTP + validation + guards)
  → manager (lifecycle UNCONFIGURED…READY/SWITCHING/FAILED/DEGRADED,
             commit-or-keep switch, test-inference gate, status honesty)
  → downloader (per-model locks, atomic markers, resume, disk preflight,
                gated-model token via call kwarg only)
  → runtime (STTextRuntime: query/doc routing, semaphore MAX_CONCURRENCY,
             internal batching, service-side L2, finite checks, dims from
             LIVE output) | QwenRuntime (wrapped legacy adapter, multimodal)
  → catalog (static specs: id/revision/license/caps/context/hint/min_mem;
             dims NEVER pinned)
```

## API (authoritative: `app.openapi()`; drift-guarded by contract tests)

- `GET /health` (open liveness) · `GET /ready` (open verdict
  `{ready,lifecycle,last_validate_ts}` — loaded flag, no probe inference)
- `GET /v1/status` (Bearer): serving `model_id/revision/dimensions`,
  runtime/device/precision/lifecycle/capabilities/context/last_error/counters
- `GET /v1/models` (Bearer): catalog with `downloaded` + live `dims`/`hint`
- `POST /v1/embeddings {model?,input[1..128],kind?query|document}` →
  `{model,revision,dimensions,embeddings,usage?,request_id,took_ms}`
- `POST /v1/embed` legacy compat (strict identity; retired keys 404+hint;
  only `platform-default` aliases to active)
- `POST /v1/embed-image` (422 unless active model multimodal)
- Admin (same Bearer): `POST /v1/admin/{download,switch,benchmark}`,
  `GET /v1/admin/downloads` (all bounded, revision-allowlisted, path-safe)

## Backend integration

`EmbdClient.embed_texts(model,input,kind)` → `/v1/embeddings` (queries
`kind=query`, chunks `kind=document`); deployment (raw HF) id on the wire;
registry key sanitized (`_resolve_target`, idempotent). Indexing batches 32
texts/request/space. Mgmt API (`/api/v1/embedding-service/*`, platform-admin):
status/config-plan/switch/download/downloads/benchmark/models. No silent
fallback anywhere; third-party adapters retained for explicit selection.

## Deployment

`embd_model_cache` volume (`/models`, markers prevent re-download); 2g/2cpu
for bge (RSS ~0.4–1.1GB); per-spec `min_mem_gb` warnings on switch;
`EMBD_MIN_FREE_GB` disk preflight; no host port; Bearer-gated.
