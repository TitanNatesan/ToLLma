# EMBD API Contract (canonical, 2026-11-10)

Authority order: live `app.openapi()` > this doc > any brief. Drift is
caught by `backend/tests/test_embd_contract_drift.py` (payload key sets)
and the mgmt/embd suites.

## embd (`http://embd:8002`, Bearer `INTERNAL_EMBED_TOKEN` except noted)

| Method + path | Auth | Body | Success | Errors |
|---|---|---|---|---|
| `GET /health` | open | — | 200 `{status}` | — |
| `GET /ready` | open | — | 200 `{ready,lifecycle,last_validate_ts}` | 503 when not READY |
| `GET /v1/status` | Bearer | — | 200 serving model + runtime + caps + counters | 401 |
| `GET /v1/models` | Bearer | — | 200 catalog [{model_id,revision,dims\|hint,downloaded,capabilities}] | 401 |
| `POST /v1/embeddings` | Bearer | `{model?,input[1..128],kind?}` (`input` SINGULAR, `kind`: `query`\|`document`) | 200 `{model,revision,dimensions,embeddings,usage?,request_id,took_ms}` | 401/404 unknown model/422 guards/503 not ready |
| `POST /v1/embed` | Bearer | legacy `{model_key,inputs,kind}` | 200 same engine | 404 retired key + hint (only `platform-default` aliases) |
| `POST /v1/embed-image` | Bearer | `{model?,images_b64[1..32],instruction?}` | 200 joint-space vectors | 422 unless active model multimodal |
| `POST /v1/admin/download` | Bearer | `{model_id,revision?}` (pattern `^[A-Za-z0-9._-]{1,64}$`) | 200/202 accepted | 422 allowlist/revision/disk |
| `GET /v1/admin/downloads` | Bearer | — | 200 list (honest progress; indeterminate when unknown) | 401 |
| `POST /v1/admin/switch` | Bearer | `{model_id,revision?}` | 200 previous+active+dims+`memory_warning?` | 422/502 (active preserved), never partial |
| `POST /v1/admin/benchmark` | Bearer | `{texts[]}` + byte guard | 200 per-input/batch timings | 422 |

Guards (pre-inference): per-item 15k chars, 4MiB total body, batch ≤128,
image 10MB/6000px, 50 images/doc (OCR side), revision allowlist, abspath
containment, disk preflight, concurrency semaphore.

## Backend mgmt (`/api/v1/embedding-service/*`, platform-admin JWT)

`GET status` → `{embd,active_model,platform_default,kb_pins,…}`;
`PUT config` → flat plan `{…,dimensions,dimensions_source catalog|live|hint,
dimensions_changed,re_embedding_needed,affected_collections[],applied:false}`;
`POST switch` → `SwitchRead{model_id,revision,dimensions,registry_model_key,…}`;
`POST download` / `GET downloads` → `{result}` wrappers;
`POST benchmark {model_id?,inputs[]}` → `{result}` (backend translates to
embd `{texts}`); `GET models` → catalog proxy. No tokens ever leave the server
(asserted). `affected_collections` includes the space being moved away from
plus all pinned KB collections.

## Identity rules (P-02 resolution — read twice)

- Wire (backend→embd): RAW HuggingFace id (`BAAI/bge-small-en-v1.5`) from
  registry `deployment_ref`.
- DB/Qdrant/registry key: sanitized canonical (`baai-bge-small-en-v1.5`,
  dots kept) via the single idempotent `_resolve_target`.
- embd status/caps: lists (`capabilities: ["text_embedding"]`), dims live.
- Frontend normalizes both shapes; backend consumes lists natively.
