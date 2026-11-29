"""gateway-python-legacy deployable (Python edge; Rust gateway not yet serving).

Standalone FastAPI app serving ONLY the S1 gateway surface:

* ``GET /health*``                         — liveness/readiness
* ``/v1/*`` (``api.public_gateway``)       — key-authenticated provider API
* ``/api/v1/gateway/*`` + ``/api/v1/chat/*`` (``api.gateway``) — in-app chat

Everything else (admin, keys, budgets, agents, kb, ...) stays on the monolith
until its owning service deploys. Run with::

    PYTHONPATH=backend:backend/src uvicorn apps.gateway_app.main:app --port 8000

Lifespan owns exactly the S1 runtime: Valkey connect, the stale-generation
restart sweep (``QUEUED/RUNNING -> FAILED`` — tasks are gone after a restart),
clearing the non-durable active-state cache, and the prompt-log writer. It
deliberately does NOT start the model-repository or jobs schedulers — those
belong to the S4/platform deployable, not the gateway.
"""

import logging
import sys
import time
import uuid
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from tollms.api.gateway.router import chat_router as gateway_chat_router
from tollms.api.gateway.router import router as gateway_router
from tollms.api.health.router import router as health_router
from tollms.api.public_gateway.router import router as public_gateway_router
from tollms.core.config import get_settings
from tollms.core.exceptions import register_handlers
from tollms.services import cache as cache_service
from tollms.services import generation as generation_engine
from tollms.services.prompt_logging import queue as promptlog_queue

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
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
    cors_origins = list(settings.cors_origins)
    if settings.environment == "local":
        for origin in ("http://127.0.0.1:3000", "http://172.17.0.1:3000"):
            if origin not in cors_origins:
                cors_origins.append(origin)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        max_age=86400,
    )
    register_handlers(app)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation()"
        if get_settings().environment == "prod":
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubdomains"
        if request.url.path.startswith("/api/") or request.url.path.startswith("/v1/"):
            response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
        return response

    @app.middleware("http")
    async def access_log(request: Request, call_next):
        request_id = uuid.uuid4().hex[:8]
        start = time.monotonic()
        try:
            response = await call_next(request)
            logger.info(
                "%s %s %s -> %s %.0fms",
                request_id, request.method, request.url.path,
                response.status_code, (time.monotonic() - start) * 1000,
            )
            return response
        except Exception:
            logger.exception("%s %s %s failed", request_id, request.method, request.url.path)
            raise

    app.include_router(health_router)
    app.include_router(public_gateway_router)
    app.include_router(gateway_router)
    app.include_router(gateway_chat_router)
    logger.info("%s gateway starting (env=%s)", settings.project_name, settings.environment)
    return app


app = create_gateway_app()
