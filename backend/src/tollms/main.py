"""FastAPI application factory."""

import logging
import sys
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from tollms.api.analytics.router import router as analytics_router
from tollms.api.analytics_api.router import router as analytics_api_router
from tollms.api.benchmarks.router import router as benchmarks_router
from tollms.api.attachments.router import router as attachments_router
from tollms.api.auth.router import router as auth_router
from tollms.api.catalog.router import router as catalog_router
from tollms.api.conversations.router import router as conversations_router
from tollms.api.guardrails.router import router as guardrails_router
from tollms.api.gateway.router import chat_router as chat_router
from tollms.api.gateway.router import router as gateway_router
from tollms.api.admin.router import router as admin_router
from tollms.api.budgets.router import router as budgets_router
from tollms.api.keys.router import router as keys_router
from tollms.api.public_gateway.router import router as public_gateway_router
from tollms.api.health.router import router as health_router
from tollms.api.models.router import router as models_router
from tollms.api.notifications.router import router as notifications_router
from tollms.api.orgs.router import router as orgs_router
from tollms.api.prompt_logging.router import router as prompt_logging_router
from tollms.api.prompts.router import router as prompts_router
from tollms.api.embedding_models.router import router as embedding_models_router
from tollms.api.embedding_service.router import router as embedding_service_router
from tollms.api.agents.router import router as agents_router
from tollms.api.agents.router import secrets_router
from tollms.api.kb.router import router as kb_router
from tollms.api.scores.router import router as scores_router
from tollms.api.providers.router import router as providers_router
from tollms.api.repository.router import router as repository_router
from tollms.api.settings.router import router as settings_router
from tollms.api.legal.router import router as legal_router
from tollms.api.privacy.router import router as privacy_router
from tollms.api.agent_runs.router import router as agent_runs_router
from tollms.api.tools.router import mcp_router as mcp_servers_router
from tollms.api.tools.router import router as tools_router
from tollms.api.security.router import router as security_router
from tollms.api.governance.router import router as governance_router
from tollms.api.incidents.router import router as incidents_router
from tollms.api.exports.router import router as exports_router
from tollms.api.evals.router import router as evals_router
from tollms.api.traces.router import router as traces_router
from tollms.api.messages.router import router as messages_router
from tollms.api.memory.router import router as memory_router
from tollms.api.request_logs.router import router as request_logs_router
from tollms.api.search.router import router as search_router
from tollms.api.shares.router import router as shares_router
from tollms.core.config import (
    effective_allowed_origins,
    ensure_internal_service_token,
    ensure_prod_secrets,
    get_settings,
)
from tollms.core.exceptions import register_handlers
from tollms.api.lifespan import (
    configure_core_ports,
    log_scheduler_ownership,
    log_scheduler_ownership as _log_scheduler_ownership,
    log_seam_visibility,
    log_seam_visibility as _log_seam_visibility,
    register_kb_purge_backends,
    shutdown_generations,
    start_schedulers,
    stop_schedulers,
    sweep_stale_generations,
)
from tollms.api.middleware import add_access_log, add_csrf_protection, add_security_headers
from tollms.services import cache as cache_service
from tollms.services import generation as generation_engine
from tollms.services.prompt_logging import queue as promptlog_queue


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    configure_core_ports()
    await cache_service.connect()
    sweep_stale_generations("backend restarted")
    await generation_engine.manager.clear_all_cached_state()
    start_schedulers()
    log_scheduler_ownership()
    log_seam_visibility()
    promptlog_queue.start()
    register_kb_purge_backends()
    yield
    promptlog_queue.stop()
    await shutdown_generations("backend shutting down")
    stop_schedulers()
    await cache_service.disconnect()


def create_app() -> FastAPI:
    # Wire services impls into core ports (import-time so non-lifespan
    # entry points — scheduler jobs, tests — get the same wiring).
    configure_core_ports()
    settings = get_settings()
    # Fail-closed boot gates: prod placeholder secrets (M2) + required
    # internal service token when split-service URLs are wired or prod.
    # Non-prod dev boots unchanged (empty JWT + placeholder key allowed).
    ensure_prod_secrets(settings)
    ensure_internal_service_token(settings)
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
    cors_origins = effective_allowed_origins(settings)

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

    # CSRF first (innermost): its 403 denies still pass through the security
    # headers and the access log on the way out.
    add_csrf_protection(app)
    add_security_headers(app)
    add_access_log(app, logger=logger)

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
    logger.info("%s starting (env=%s)", settings.project_name, settings.environment)
    return app


app = create_app()
