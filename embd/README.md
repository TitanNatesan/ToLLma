# embd — independent internal embedding service

Stable embedding execution interface. Resolves the configured
provider/model and serves query/document embeddings over HTTP.

## Run

```bash
uvicorn embd.api.app:app --port 8002   # PYTHONPATH=src
```

## API

- `POST /v1/embed` — Bearer `INTERNAL_EMBED_TOKEN`
- `GET /v1/models` — Bearer required
- `GET /health` — open liveness
- `GET /ready` — open minimal; Bearer for full inventory

## Configure

- `EMBD_ADAPTER_KIND`: `openai-compatible` | `custom`
- `EMBD_ADAPTER_URL` / `EMBD_ADAPTER_KEY`: deployment connection
- `INTERNAL_EMBED_TOKEN`: shared secret with the backend

Layout: `src/embd/{api,engine,core}` — no imports from backend.
`core/exceptions.py` is a copy of the backend error envelope kept in sync
by hand; the wire contract (error shape, status codes) is the source of truth.
