"""Mountable OCR FastAPI sub-app (own health/readiness, own internal auth).

Mount with ``app.mount("/ocr", create_ocr_app())`` or serve standalone::

    uvicorn ocr.api.app:app --port 8003

``INTERNAL_OCR_TOKEN`` Bearer auth; never included in the public backend app.

Startup runs the local extractor warmup (lifespan): models download on first
run into ``OCR_MODEL_CACHE`` and ``/ready`` stays 503 until warmup succeeds
AND ``OCR_CAPABILITY_CONFIRMED=true``.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI

from ocr.api import service as ocr_service
from ocr.api.router import router
from ocr.core.exceptions import register_handlers


@asynccontextmanager
async def _lifespan(app: FastAPI):
    extractor = getattr(app.state, "extractor", None)
    warmup = getattr(extractor, "warmup", None)
    if callable(warmup):
        await asyncio.to_thread(warmup)
    yield


def create_ocr_app(config: dict | None = None, token: str | None = None,
                   transport=None, max_pages: int | None = None) -> FastAPI:
    app = FastAPI(title="ocr", lifespan=_lifespan)
    register_handlers(app)
    extractor, cfg = ocr_service.build_extractor(config, transport=transport)
    app.state.extractor = extractor
    app.state.ocr_config = cfg
    app.state.internal_token = token
    app.state.engine = ocr_service.build_engine(extractor, cfg, max_pages=max_pages)
    app.include_router(router)
    return app


app = create_ocr_app()
