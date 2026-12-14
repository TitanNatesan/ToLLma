"""gateway-python-legacy deployable (Python edge; Rust gateway not yet serving).

Standalone FastAPI app serving ONLY the gateway surface:

* ``GET /health*``                         — liveness/readiness
* ``/v1/*`` (``api.public_gateway``)       — key-authenticated provider API
* ``/api/v1/gateway/*`` + ``/api/v1/chat/*`` (``api.gateway``) — in-app chat
* ``/api/v1/chat/attachments`` (``api.attachments``) — session-auth uploads
  (mounted so the edge chat composer can upload where it generates; BE-16)

Everything else (admin, keys, budgets, agents, kb, ...) lives on platform-workspace
(monolith deleted, R-1 cutover). Run with::

    PYTHONPATH=backend:backend/src uvicorn apps.gateway_app.main:app --port 8000

Lifespan owns exactly the gateway runtime: Valkey connect, the stale-generation
restart sweep (``QUEUED/RUNNING -> FAILED`` — tasks are gone after a restart),
clearing the non-durable active-state cache, and the prompt-log writer. It
deliberately does NOT start the model-repository or jobs schedulers — those
belong to the workspace/platform deployable, not the gateway.
"""

import logging
import sys
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from tollms.api.attachments.router import router as attachments_router
from tollms.api.gateway.router import chat_router as gateway_chat_router
from tollms.api.gateway.router import router as gateway_router
from tollms.api.health.router import router as health_router
from tollms.api.public_gateway.router import router as public_gateway_router
from tollms.core.config import (
    effective_allowed_origins,
    ensure_internal_service_token,
    ensure_prod_debug_off,
    ensure_prod_secrets,
    get_settings,
)
from tollms.api.lifespan import configure_core_ports
from tollms.core.exceptions import register_handlers
from tollms.api.middleware import (
    GATEWAY_HSTS_VALUE,
    GATEWAY_PERMISSIONS_POLICY,
    add_access_log,
    add_csrf_protection,
    add_security_headers,
)
from tollms.services import cache as cache_service
from tollms.services import generation as generation_engine
from tollms.services.prompt_logging import queue as promptlog_queue

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    configure_core_ports()
    await cache_service.connect()
    _sweep_stale_generations("gateway restarted")
    await generation_engine.manager.clear_all_cached_state()
    promptlog_queue.start()
    yield
    promptlog_queue.stop()
    await _shutdown_generations()
    await cache_service.disconnect()


def _sweep_stale_generations(reason: str) -> None:
    """Startup/shutdown: tasks are gone, so any RUNNING row is dead — FAILED."""
    from tollms.db.session import SessionLocal
    from tollms.services.generation import sweep_stale_running

    db = SessionLocal()
    try:
        sweep_stale_running(db, reason=reason)
    finally:
        db.close()


async def _shutdown_generations() -> None:
    """Shutdown: stop drivers, persist partial text as FAILED, sweep rows."""
    import asyncio

    from tollms.services.generation import sweep_stale_running
    from tollms.db.session import SessionLocal

    tasks = generation_engine.manager.shutdown_tasks("gateway shutting down")
    if tasks:
        await asyncio.wait(tasks, timeout=10.0)
    _sweep_stale_generations("gateway shutting down")


def create_gateway_app() -> FastAPI:
    settings = get_settings()
    configure_core_ports()
    # Fail-closed boot gates (monolith mirror): prod placeholder secrets
    # (M2) + required internal service token + no debug in prod (L1).
    # Non-prod boots unchanged.
    ensure_prod_secrets(settings)
    ensure_internal_service_token(settings)
    ensure_prod_debug_off(settings)
    logging.basicConfig(
        level=settings.log_level,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        stream=sys.stdout,
    )
    app = FastAPI(
        title=f"{settings.project_name} gateway",
        description="gateway-python-legacy: public provider API + in-app chat (Python edge; Rust gateway not yet serving).",
        debug=settings.debug,
        lifespan=lifespan,
    )
    cors_origins = effective_allowed_origins(settings)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        max_age=86400,
    )
    register_handlers(app)

    # Gateway variants preserved, not unified: Permissions-Policy omits the
    # trailing geolocation=(); HSTS spells includeSubdomains; access_log stays
    # log-only (no admin_activity tracking, no admin.read emit).
    # CSRF first (innermost): gateway chat honors session cookies
    # (require_active_user), so cookie-bearing writes need the Origin check.
    add_csrf_protection(app)
    add_security_headers(
        app,
        permissions_policy=GATEWAY_PERMISSIONS_POLICY,
        hsts_value=GATEWAY_HSTS_VALUE,
    )
    add_access_log(app, logger=logger, emit_admin_events=False)

    app.include_router(health_router)
    app.include_router(public_gateway_router)
    app.include_router(gateway_router)
    app.include_router(gateway_chat_router)
    app.include_router(attachments_router)
    logger.info("%s gateway starting (env=%s)", settings.project_name, settings.environment)
    return app


app = create_gateway_app()
