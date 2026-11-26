"""Stage-1 S3+S4 deployable: one-Python platform app.

Run from ``backend/``::

    ../.venv/bin/uvicorn apps.platform_app.main:app --port 8001

Moved verbatim from `tollms.main` (S1-04): lifespan owns ALL existing
schedulers (jobs + repository + prompt-log queue, plus kb purge backends),
same middleware, same exception handlers, same mount order. No logic changes.

Mount ownership (Stage-1 split; see S1-04 report for the coordinated list):
- `# S3-OWNED` — platform side, owned by this task.
- `# S4-OWNED` — workspace side, mounted here until the workspace sibling
  wires its own mounts (this app stays bootable on its own).
- `# S1-OWNED` — served by gateway_app; temporary mount for bootability.
- `# SHARED` — infra mount (health), no single owner.
- S3 internal seams (`/internal/v1/*`, same-process, `# STAGE1-SEAM`).
"""

import logging
import sys
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from tollms.api.admin.router import router as admin_router  # S3-OWNED
from tollms.api.agent_runs.router import router as agent_runs_router  # S4-OWNED
from tollms.api.agents.router import router as agents_router  # S4-OWNED
from tollms.api.agents.router import secrets_router  # S4-OWNED
from tollms.api.analytics.router import router as analytics_router  # S3-OWNED
from tollms.api.analytics_api.router import router as analytics_api_router  # S3-OWNED
from tollms.api.attachments.router import router as attachments_router  # S4-OWNED
from tollms.api.auth.router import router as auth_router  # S3-OWNED
from tollms.api.benchmarks.router import router as benchmarks_router  # S4-OWNED
from tollms.api.budgets.router import router as budgets_router  # S3-OWNED
from tollms.api.catalog.router import router as catalog_router  # S4-OWNED
from tollms.api.conversations.router import router as conversations_router  # S4-OWNED
from tollms.api.embedding_models.router import router as embedding_models_router  # S4-OWNED
from tollms.api.embedding_service.router import router as embedding_service_router  # S4-OWNED
from tollms.api.evals.router import router as evals_router  # S4-OWNED
from tollms.api.exports.router import router as exports_router  # S4-OWNED
from tollms.api.gateway.router import chat_router as chat_router  # S1-OWNED (gateway_app)
from tollms.api.gateway.router import router as gateway_router  # S1-OWNED (gateway_app)
from tollms.api.governance.router import router as governance_router  # S3-OWNED
from tollms.api.guardrails.router import router as guardrails_router  # S4-OWNED
from tollms.api.health.router import router as health_router  # SHARED
from tollms.api.incidents.router import router as incidents_router  # S3-OWNED
from tollms.api.keys.router import router as keys_router  # S3-OWNED
from tollms.api.kb.router import router as kb_router  # S4-OWNED
from tollms.api.legal.router import router as legal_router  # S3-OWNED
from tollms.api.memory.router import router as memory_router  # S4-OWNED
from tollms.api.messages.router import router as messages_router  # S4-OWNED
from tollms.api.models.router import router as models_router  # S3-OWNED
from tollms.api.notifications.router import router as notifications_router  # S4-OWNED
from tollms.api.orgs.router import router as orgs_router  # S3-OWNED
from tollms.api.privacy.router import router as privacy_router  # S3-OWNED
from tollms.api.prompt_logging.router import router as prompt_logging_router  # S4-OWNED
from tollms.api.prompts.router import router as prompts_router  # S4-OWNED
from tollms.api.providers.router import router as providers_router  # S3-OWNED
from tollms.api.public_gateway.router import router as public_gateway_router  # S1-OWNED (gateway_app)
from tollms.api.repository.router import router as repository_router  # S4-OWNED
from tollms.api.request_logs.router import router as request_logs_router  # S4-OWNED
from tollms.api.scores.router import router as scores_router  # S4-OWNED
from tollms.api.search.router import router as search_router  # S4-OWNED
from tollms.api.security.router import router as security_router  # S3-OWNED
from tollms.api.settings.router import router as settings_router  # S3-OWNED
from tollms.api.shares.router import router as shares_router  # S4-OWNED
from tollms.api.tools.router import mcp_router as mcp_servers_router  # S4-OWNED
from tollms.api.tools.router import router as tools_router  # S4-OWNED
from tollms.api.traces.router import router as traces_router  # S4-OWNED
from tollms.api.keys.internal import internal_router as keys_internal_router  # S3-OWNED
from tollms.api.budgets.internal import internal_router as budgets_internal_router  # S3-OWNED
from tollms.api.providers.internal import internal_router as providers_internal_router  # S3-OWNED
from tollms.api.repository.internal import internal_router as repository_internal_router  # S4-OWNED
from tollms.api.request_logs.internal import internal_router as ledger_internal_router  # S4-OWNED
from tollms.api.evals.internal import internal_router as guardrail_internal_router  # S4-OWNED
from tollms.api.conversations.internal import internal_router as summarize_internal_router  # S4-OWNED
from tollms.core.config import get_settings
from tollms.core.exceptions import register_handlers
from tollms.core.security import ACCESS_COOKIE, decode_token
from tollms.services import cache as cache_service
from tollms.services import generation as generation_engine
from tollms.services.admin import activity as admin_activity
from tollms.services.jobs import scheduler as jobs_scheduler
from tollms.services.model_repository import scheduler as repository_scheduler
from tollms.services.observability.events import emit as emit_event
from tollms.services.prompt_logging import queue as promptlog_queue


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    await cache_service.connect()
    _sweep_stale_generations("backend restarted")
    await generation_engine.manager.clear_all_cached_state()
    repository_scheduler.start()
    jobs_scheduler.start()
    promptlog_queue.start()
    from tollms.api.kb import purge as kb_purge

    kb_purge.register_default_backends()
    yield
    promptlog_queue.stop()
    await _shutdown_generations()
    jobs_scheduler.shutdown()
    repository_scheduler.shutdown()
    await cache_service.disconnect()


def _sweep_stale_generations(reason: str) -> None:
    """Startup: tasks are gone, so any RUNNING row is dead — mark FAILED."""
    from tollms.db.session import SessionLocal
    from tollms.services.generation import sweep_stale_running

    db = SessionLocal()
    try:
        sweep_stale_running(db, reason=reason)
    finally:
        db.close()


async def _shutdown_generations() -> None:
    """Shutdown: stop drivers, persist partial text as FAILED."""
    import asyncio

    from tollms.db.session import SessionLocal
    from tollms.services.generation import sweep_stale_running

    tasks = generation_engine.manager.shutdown_tasks("backend shutting down")
    if tasks:
        await asyncio.wait(tasks, timeout=10.0)
    db = SessionLocal()
    try:
        sweep_stale_running(db, reason="backend shutting down")
    finally:
        db.close()


def _admin_actor(request: Request) -> str:
    """User id behind an admin read, best-effort. Never raises (audit only)."""
    try:
        token: str | None = None
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip() or None
        if token is None:
            token = request.cookies.get(ACCESS_COOKIE)
        payload = decode_token(token) if token else None
        if payload is not None and payload.get("type") == "access":
            return str(payload.get("sub") or "anonymous")
    except Exception:
        logging.getLogger(__name__).warning("admin actor decode failed", exc_info=True)
    return "anonymous"


def create_app() -> FastAPI:
    settings = get_settings()
    logging.basicConfig(
        level=settings.log_level,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
        stream=sys.stdout,
    )
    app = FastAPI(
        title=settings.project_name,
        description=settings.project_description,
        debug=settings.debug,
        lifespan=lifespan,
    )
    logger = logging.getLogger(__name__)
    cors_origins = list(settings.cors_origins)
    if settings.environment == "local":
        for o in ("http://127.0.0.1:3000", "http://172.17.0:3000"):
            if o not in cors_origins:
                cors_origins.append(o)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        # Export downloads read Content-Disposition to name the file; paged
        # lists expose X-Next-Cursor so browser fetch can read the cursor.
        expose_headers=["Content-Disposition", "X-Export-Total-Count", "X-Export-Truncated", "X-Next-Cursor"],
        max_age=86400,
    )
    register_handlers(app)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if get_settings().environment == "prod":
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if request.url.path.startswith("/api/") or request.url.path.startswith("/v1/"):
            response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
        return response

    @app.middleware("http")
    async def access_log(request: Request, call_next):
        request_id = uuid.uuid4().hex[:8]
        start = time.monotonic()
        admin_activity.request_started()
        try:
            response = await call_next(request)
            logger.info(
                "%s %s %s -> %s %.0fms ua=%s",
                request_id, request.method, request.url.path,
                response.status_code, (time.monotonic() - start) * 1000,
                request.headers.get("user-agent", "?")[:80],
            )
            if request.url.path.startswith("/api/admin"):
                emit_event(
                    "admin.read",
                    user_id=_admin_actor(request),
                    method=request.method,
                    path=request.url.path,
                    status=response.status_code,
                )
            return response
        except Exception:
            logger.exception("%s %s %s failed", request_id, request.method, request.url.path)
            raise
        finally:
            admin_activity.request_finished()

    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(catalog_router)
    app.include_router(prompt_logging_router)
    app.include_router(scores_router)
    app.include_router(providers_router)
    app.include_router(models_router)
    app.include_router(repository_router)
    app.include_router(conversations_router)
    app.include_router(attachments_router)
    app.include_router(guardrails_router)
    app.include_router(gateway_router)
    app.include_router(chat_router)
    app.include_router(analytics_router)
    app.include_router(analytics_api_router)
    app.include_router(benchmarks_router)
    app.include_router(settings_router)
    app.include_router(search_router)
    app.include_router(exports_router)
    app.include_router(evals_router)
    app.include_router(traces_router)
    app.include_router(shares_router)
    app.include_router(messages_router)
    app.include_router(memory_router)
    app.include_router(request_logs_router)
    app.include_router(admin_router)
    app.include_router(keys_router)
    app.include_router(budgets_router)
    app.include_router(orgs_router)
    app.include_router(notifications_router)
    app.include_router(public_gateway_router)
    app.include_router(prompts_router)
    app.include_router(embedding_models_router)
    app.include_router(embedding_service_router)
    app.include_router(kb_router)
    app.include_router(agents_router)
    app.include_router(secrets_router)
    app.include_router(privacy_router)
    app.include_router(agent_runs_router)
    app.include_router(tools_router)
    app.include_router(mcp_servers_router)
    app.include_router(legal_router)
    app.include_router(security_router)
    app.include_router(governance_router)
    app.include_router(incidents_router)
    # Internal seams (same-process Stage 1; caller checks per §3 at the cut).
    app.include_router(keys_internal_router)
    app.include_router(budgets_internal_router)
    app.include_router(providers_internal_router)
    app.include_router(repository_internal_router)
    app.include_router(ledger_internal_router)
    app.include_router(guardrail_internal_router)
    app.include_router(summarize_internal_router)
    logger.info("%s starting (env=%s)", settings.project_name, settings.environment)
    return app


app = create_app()
