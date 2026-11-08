"""Mountable OCR FastAPI sub-app (own health/readiness, own internal auth).

Mount with ``app.mount("/ocr", create_ocr_app())`` or serve standalone::

    uvicorn tollms.api.ocr.app:app --port 8003

``INTERNAL_OCR_TOKEN`` Bearer auth; never included in the public backend app.
"""

from __future__ import annotations

from fastapi import FastAPI

from tollms.api.ocr import service as ocr_service
from tollms.api.ocr.router import router
from tollms.core.exceptions import register_handlers


def create_ocr_app(config: dict | None = None, token: str | None = None,
                   transport=None, max_pages: int | None = None) -> FastAPI:
    app = FastAPI(title="ocr")
    register_handlers(app)
    extractor, cfg = ocr_service.build_extractor(config, transport=transport)
    app.state.extractor = extractor
    app.state.ocr_config = cfg
    app.state.internal_token = token
    app.state.engine = ocr_service.build_engine(extractor, cfg, max_pages=max_pages)
    app.include_router(router)
    return app


app = create_ocr_app()
