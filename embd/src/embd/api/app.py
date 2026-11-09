"""Mountable embd FastAPI sub-app (single-process-first: no sidecar needed).

Mount with ``app.mount("/embd", create_embd_app())`` or serve standalone::

    uvicorn embd.api.app:app --port 8002

Internal Bearer auth (``INTERNAL_EMBED_TOKEN``); never included in the
public backend app. ``rows`` seeds the registry (dicts in the
``embedding_models`` §10 contract); ``platform_default`` names the default key.
"""

from __future__ import annotations

import os

from fastapi import FastAPI

from embd.api import service as embd_service
from embd.api.router import router
from embd.core.exceptions import register_handlers


def _seed_rows() -> list[dict] | None:
    """Operator seed for standalone deployment (env-only, no hardcoded model).

    ``EMBD_SEED_MODEL_KEY`` + ``EMBD_SEED_DIMENSIONS`` (+ optional provider)
    register exactly one row so ``/ready`` can go servable without a database.
    Unset (default) = empty registry = ``/ready`` 503 fail-closed.
    """
    key = os.environ.get("EMBD_SEED_MODEL_KEY", "")
    if not key:
        return None
    try:
        dims = int(os.environ.get("EMBD_SEED_DIMENSIONS", ""))
    except ValueError:
        dims = None
    if not dims:
        return None
    return [{
        "model_key": key,
        "provider": os.environ.get("EMBD_SEED_PROVIDER", "external"),
        "dimensions": dims,
        "metric": os.environ.get("EMBD_SEED_METRIC", "cosine"),
        "modalities": ["text"],
        "version": os.environ.get("EMBD_SEED_VERSION", "1"),
        "is_active": True,
    }]


def create_embd_app(rows: list[dict] | None = None, token: str | None = None,
                    platform_default: str | None = None,
                    adapter_factory=None) -> FastAPI:
    if rows is None:
        rows = _seed_rows()
    # Fail-closed default: no hardcoded model fallback (the old qwen literal
    # silently served whatever the registry happened to hold). An explicit
    # ``EMBD_PLATFORM_DEFAULT`` is required; None fails closed in resolution
    # ("no servable model") instead of guessing.
    if platform_default is None:
        platform_default = os.environ.get("EMBD_PLATFORM_DEFAULT")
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
