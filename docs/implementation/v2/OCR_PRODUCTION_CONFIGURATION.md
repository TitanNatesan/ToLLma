# OCR Production Configuration (verified live 2026-11-09, branch `org`)

The `ocr` service (`ocr/src/ocr`) has **no model of its own**. It is a thin
adapter (`QwenVLOCRExtractor`) over an OpenAI-compatible vision
`chat/completions` endpoint, configured entirely by `OCR_*` env (independent
from `EMBD_*`). This document records the exact production values and how
each was verified. Secrets are never stored here — see "Key handling".

## Exact production values

| Variable | Value | Meaning |
|---|---|---|
| `OCR_BASE_URL` | `<OPENWEBUI_BASE_URL>/v1` (live: `<OPENWEBUI_HOST>/api/v1` — host redacted, see Key handling) | OpenAI-compatible API root. The adapter posts to `{OCR_BASE_URL}/chat/completions` and probes `{OCR_BASE_URL}/models` for health |
| `OCR_MODEL` | `ucx0204/glm-4.6V-Flash-Q8:latest` | Exact model id **including the `:latest` tag**, as listed by `GET /v1/models`. The extractor refuses to substitute any other id (`asked for X, configured for Y` fail-closed) |
| `OCR_API_KEY` | OpenWebUI API key (same credential as `EMBD_ADAPTER_KEY`) | Sent as `Authorization: Bearer` on every vision call. Set from `~/.tollms-live-keys.env` (`OPENWEBUI_API_KEY`), gitignored `.env` only — never committed, never printed |
| `OCR_CAPABILITY_CONFIRMED` | `true` | Flips `supports_ocr_extraction` None → True. The ONLY switch that turns `/ready` from 503 to 200 |
| `OCR_MAX_PAGES` | `50` | Per-document page cap (unchanged default) |
| `OCR_URL` | `http://ocr:8003` | Backend → ocr over compose DNS (unchanged) |
| `INTERNAL_OCR_TOKEN` | shared secret (unchanged) | Backend ↔ ocr Bearer auth (unchanged) |

Why `:latest` matters: the OpenWebUI gateway 500s on bare model ids without
a tag (same root cause as the embd `nomic-embed-text` seed fix). Always copy
the id verbatim from `GET {OPENWEBUI_BASE_URL}/v1/models`.

## How each value was verified (2026-11-09)

1. `GET {OPENWEBUI_BASE_URL}/v1/models` (Bearer) → 200, 15 models. Vision
   candidates: `ucx0204/glm-4.6V-Flash-Q8:latest`, `glm-4.7-flash:latest`.
   Selected the GLM-4.6V-Flash row (the proven vision endpoint); `glm-4.7-flash`
   modality unconfirmed — do not switch without re-probing.
2. Probe extract: rendered PNG (`TOLL BRIDGE ALPHA 42`, PIL default font) →
   `POST /v1/chat/completions` with `OCR_MODEL` → 200,
   `{"text": "TOLL BRIDGE ALPHA 42"}` verbatim. 1 vision call.
3. Wired the four vars into gitignored `.env`, recreated the compose `ocr`
   container (`docker compose up -d ocr`).
4. `GET /v1/models` (internal token) →
   `[{model: ucx0204/glm-4.6V-Flash-Q8:latest, adapter: qwen-vl-ocr,
   supports_ocr_extraction: True, verified: False}]`.
5. `GET /ready` (no auth) → **200 `{"ready": true}`** (was 503 before step 3).

Note on `verified: False`: that field is a static code marker in
`ocr/engine/defaults.py` (`"verified": False`, "UNVERIFIED 2026-11-08"
note) — it does NOT reflect live state and is not the readiness signal.
Readiness = `/ready true` + `supports_ocr_extraction: True`. Updating the
static marker/note is a follow-up, not required for serving.

## Adapter contract (for operators)

- Request: `POST {OCR_BASE_URL}/chat/completions`,
  `{model, messages:[text EXTRACTION_PROMPT + image_url data-URI], temperature: 0}`.
  One HTTP call per page, sequential, 120 s timeout, 1 retry on
  {401, 408, 429, 500, 502, 503, 504} or unparseable output; persistent
  failures raise `ExtractionError`/`ExtractionUnavailableError` (fail-closed,
  per-item `status: failed` — never fabricated text).
- Capability gate: `validate_ocr_capability` rejects anything but explicit
  `True` (None = unknown = fail-closed `MODEL_NOT_CAPABLE`). Without
  `OCR_CAPABILITY_CONFIRMED=true`, all OCR-routed documents fail closed and
  `/ready` stays 503.
- Health: `GET {OCR_BASE_URL}/models`; gateways without `/models` fall back
  to base-URL liveness (`<500` = ok). Never raises, never runs inference.

## Key handling

- `OCR_API_KEY` lives ONLY in gitignored `.env` (local compose) and
  `~/.tollms-live-keys.env` (chmod 600, outside the repo). To rotate:
  update both, `docker compose up -d ocr`, re-run step 4–5 above.
- Host/IP redaction: the live gateway host is intentionally NOT recorded
  here. Operators resolve `<OPENWEBUI_HOST>` from `~/.tollms-live-keys.env`
  (`OPENWEBUI_BASE_URL`); if the host ever leaks into docs/logs, rotate
  `OPENWEBUI_API_KEY` + `OCR_API_KEY` and re-scrub.
- Vision calls cost inference: keep probes minimal (this verification used
  < 10 total). E2E suites must use tiny pages and assert, not chatter.

## Precedent this follows

embd production seed (same gateway): `EMBD_ADAPTER_URL=<OPENWEBUI_BASE_URL>/v1`,
`EMBD_ADAPTER_KIND=openai-compatible`, `EMBD_SEED_MODEL_KEY=nomic-embed-text:latest`
(768d). See `EMBEDDING_PRODUCTION_CONFIGURATION.md`.
