"""Mountable embd FastAPI sub-app (single-process-first: no sidecar needed).

Mount with ``app.mount("/embd", create_embd_app())`` or serve standalone::

    uvicorn tollms.api.embd.app:app --port 8002

Internal Bearer auth (``INTERNAL_EMBED_TOKEN``); never included in the
public backend app. ``rows`` seeds the registry (dicts in the
``embedding_models`` §10 contract); ``platform_default`` names the default key.
"""

from __future__ import annotations

from fastapi import FastAPI

from tollms.api.embd import service as embd_service
from tollms.api.embd.router import router
from tollms.core.exceptions import register_handlers


def create_embd_app(rows: list[dict] | None = None, token: str | None = None,
                    platform_default: str = "qwen3-vl-embedding-2b",
                    adapter_factory=None) -> FastAPI:
    app = FastAPI(title="embd")
    register_handlers(app)
    registry = embd_service.InMemoryRegistry(rows)
    app.state.registry = registry
    app.state.internal_token = token
    app.state.engine = embd_service.build_engine(
        registry, platform_default, adapter_factory)
    app.include_router(router)
    return app


app = create_embd_app()
