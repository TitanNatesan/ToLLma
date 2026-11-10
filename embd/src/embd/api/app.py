"""Mountable embd FastAPI sub-app (single-process: no sidecar needed).

Mount with ``app.mount("/embd", create_embd_app())`` or serve standalone::

    uvicorn embd.api.app:app --port 8002

Model selection is env-only (``EMBD_MODEL_ID`` + ``EMBD_MODEL_REVISION``,
validated at startup against the verified catalog); the manager owns the
single-active-model lifecycle. Internal Bearer auth (``INTERNAL_EMBED_TOKEN``)
gates every ``/v1`` data/admin route; ``/health`` + ``/ready`` stay open.
"""

from __future__ import annotations

import os

from fastapi import FastAPI

from embd.api.router import router
from embd.core.exceptions import register_handlers
from embd.engine.config import EmbdConfig, load_config
from embd.engine.manager import ModelManager


def create_embd_app(config: EmbdConfig | None = None,
                    token: str | None = None,
                    manager: ModelManager | None = None,
                    **_ignored) -> FastAPI:
    """Extra kwargs (rows/platform_default/adapter_factory) are accepted and
    ignored for backward compatibility with the pre-refactor factory."""
    if config is None:
        config = load_config()  # validates; raises fail-closed on bad env
    if manager is None:
        manager = ModelManager(config)
    from contextlib import asynccontextmanager as _lifespan_ctx

    @_lifespan_ctx
    async def _lifespan(_: FastAPI):
        import logging as _logging

        _root = _logging.getLogger()
        if not _root.handlers:  # uvicorn leaves root handlerless: our
            # per-request info lines (latency/dims/errors, never content)
            # would be swallowed — attach stderr at LOG_LEVEL.
            _logging.basicConfig(
                level=os.environ.get("LOG_LEVEL", "INFO").upper())
        _log = _logging.getLogger(__name__)
        try:
            await manager.startup()  # download+load; never crashes boot
            _log.info("embd boot: lifecycle=%s", manager.lifecycle)
        except Exception as exc:  # /ready reports 503; boot stays up
            _log.warning("embd boot load failed: %s", exc)
        yield

    app = FastAPI(title="embd", lifespan=_lifespan)
    register_handlers(app)
    app.state.manager = manager
    app.state.config = config
    app.state.internal_token = token
    app.include_router(router)
    return app


app = create_embd_app()
