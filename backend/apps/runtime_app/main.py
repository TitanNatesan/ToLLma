"""provider-runtime app factory. Standalone deployable::

    cd backend && ../.venv/bin/uvicorn apps.runtime_app.main:app --port 8002

Lifespan is Valkey-only (probe-result caching): no schedulers, no DB engine,
no generation state. provider-runtime owns no tables — the only DB touch in same-process is
session plumbing for the platform-owned provider-row read
(``tollms.api.keys.internal.read_provider_material``; BE-09 moved the read
itself platform-side). On CUTOVER the same-process fallbacks are deleted, then
provider-runtime opens no DB connections at all.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from tollms import __version__ as SERVICE_VERSION
from tollms.core.config import (
    ensure_internal_service_token,
    ensure_prod_debug_off,
    ensure_prod_secrets,
    get_settings,
)
from tollms.core.exceptions import register_handlers
from tollms.services import cache as cache_service

from apps.runtime_app.credentials import LocalCredentialProvider
from apps.runtime_app.routers.invoke import router as invoke_router
from apps.runtime_app.routers.probe import router as probe_router
from apps.runtime_app.wiring import default_adapter_factory, default_probe_fn

logger = logging.getLogger(__name__)

SERVICE_NAME = "provider-runtime"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # Fail-closed boot gates (monolith mirror, lifespan is this app's
    # settings-resolving startup path — the factory stays seam-injectable).
    ensure_prod_secrets(get_settings())
    ensure_internal_service_token(get_settings())
    ensure_prod_debug_off(get_settings())
    await cache_service.connect()  # probe caching only; tolerant when down
    yield
    await cache_service.disconnect()


def create_app(
    *,
    credential_provider=None,
    adapter_factory=None,
    probe_fn=None,
) -> FastAPI:
    """Seams are injectable for contract tests; production uses the defaults."""
    app = FastAPI(
        title="ToLLma Provider Runtime",
        description="Versioned internal provider execution: invoke + probe.",
        version=SERVICE_VERSION,
        lifespan=lifespan,
    )
    register_handlers(app)  # canonical envelopes (422/401/403/502/...)
    app.state.credential_provider = credential_provider or LocalCredentialProvider()
    app.state.adapter_factory = adapter_factory or default_adapter_factory
    app.state.probe_fn = probe_fn or default_probe_fn

    @app.get("/health/live")
    def live() -> dict:
        return {"status": "ok", "service": SERVICE_NAME, "version": SERVICE_VERSION}

    @app.get("/health/ready")
    async def ready() -> dict:
        # provider-runtime serves from code+adapters; Valkey is best-effort (bypass on
        # outage), so readiness reports its state instead of 503ing on it.
        reachable = await cache_service.ping()
        return {
            "status": "ok",
            "service": SERVICE_NAME,
            "valkey": "reachable" if reachable else "bypass",
        }

    app.include_router(invoke_router)
    app.include_router(probe_router)
    logger.info("%s %s ready", SERVICE_NAME, SERVICE_VERSION)
    return app


app = create_app()
