# ocr — independent internal document extraction service

Structured OCR / visual document understanding behind a stable HTTP
interface. Keeps OCR configuration independent from embedding configuration.

## Run

```bash
uvicorn ocr.api.app:app --port 8003   # PYTHONPATH=src
```

## API

- `POST /v1/extract` — Bearer `INTERNAL_OCR_TOKEN`
- `GET /v1/models` — Bearer required
- `GET /health` — open liveness
- `GET /ready` — open minimal; Bearer for full inventory

## Configure

- `OCR_API_KEY`, `OCR_MAX_PAGES`, model/provider selection via service config
- `INTERNAL_OCR_TOKEN`: shared secret with the backend

Layout: `src/ocr/{api,engine,core}` — no imports from backend.
`core/exceptions.py` is a copy of the backend error envelope kept in sync
by hand; the wire contract (error shape, status codes) is the source of truth.
