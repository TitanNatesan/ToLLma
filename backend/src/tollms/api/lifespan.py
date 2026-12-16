"""Shared lifespan block helpers.

Single home for startup/shutdown blocks used by ``apps.platform_app.main``.
The app's ``lifespan`` keeps its own composition (mounts, scheduler set,
sweep call) and delegates the shared blocks here.

A-03 single-owner sweep rule: platform-workspace owns the stale-generation
sweep. The canonical sweep lives in :func:`sweep_stale_generations` and
:func:`shutdown_generations`; the platform app also exposes its own
``_sweep_stale_generations`` / ``_shutdown_generations`` wrappers used by
its lifespan.
"""

import logging


def sweep_stale_generations(reason: str) -> None:
    """Startup: tasks are gone, so any RUNNING row is dead — mark FAILED."""
    from tollms.db.session import SessionLocal
    from tollms.services.generation import sweep_stale_running

    db = SessionLocal()
    try:
        sweep_stale_running(db, reason=reason)
    finally:
        db.close()


async def stop_generation_tasks(reason: str) -> None:
    """Shutdown core shared by every app: stop drivers, wait for drain."""
    import asyncio

    from tollms.services import generation as generation_engine

    tasks = generation_engine.manager.shutdown_tasks(reason)
    if tasks:
        await asyncio.wait(tasks, timeout=10.0)


async def shutdown_generations(reason: str) -> None:
    """Shutdown: stop drivers, persist partial text as FAILED, sweep rows."""
    from tollms.db.session import SessionLocal
    from tollms.services.generation import sweep_stale_running

    await stop_generation_tasks(reason)
    db = SessionLocal()
    try:
        sweep_stale_running(db, reason=reason)
    finally:
        db.close()


def start_schedulers() -> None:
    """Start the model-repository + jobs schedulers (platform-workspace)."""
    from tollms.services.jobs import scheduler as jobs_scheduler
    from tollms.services.model_repository import scheduler as repository_scheduler

    repository_scheduler.start()
    jobs_scheduler.start()


def stop_schedulers() -> None:
    """Shut down the model-repository + jobs schedulers (platform-workspace)."""
    from tollms.services.jobs import scheduler as jobs_scheduler
    from tollms.services.model_repository import scheduler as repository_scheduler

    jobs_scheduler.shutdown()
    repository_scheduler.shutdown()


def start_platform_worker() -> None:
    """Start the single platform durable worker (row-claimed queue passes).

    Single-owner rule: only the platform-workspace deployable starts it;
    runtime_app never does. Passes claim rows with FOR UPDATE SKIP LOCKED, so
    no Valkey lock or extra thread is needed; deploy one active replica.
    """
    from tollms.services.jobs import worker as platform_worker

    platform_worker.start()


def stop_platform_worker() -> None:
    """Stop the platform durable worker (bounded join; in-flight claims
    recover at next startup)."""
    from tollms.services.jobs import worker as platform_worker

    platform_worker.stop()


# Backwards-compatible names (no thread/relay consumers remain).
def start_background_pipelines() -> None:
    start_platform_worker()


def stop_background_pipelines() -> None:
    stop_platform_worker()


def log_scheduler_ownership() -> None:
    """One startup line naming both schedulers plus the replica policy (single active; locks are crash-recovery dedup, not leader election)."""
    logging.getLogger(__name__).info(
        "schedulers started: model-repository-sync (startup + every 6h, tollma:lock:model_repo_sync) + "
        "operations (9 clock-maintenance jobs, per-job tollma:lock:scheduler:<job> locks). "
        "Replica policy: single active replica — a second live scheduler would contend per job "
        "and log skips, never double-run"
    )


def log_seam_visibility() -> None:
    """One startup line resolving same-process vs http-cut per service, plus warnings for set-but-ignored base URLs."""
    from tollms.services.clients.transport import base_url

    logger = logging.getLogger(__name__)
    provider_base = base_url("provider_runtime")
    platform_base = base_url("platform")
    workspace_base = base_url("workspace")
    logger.info(
        "seam effective-mode: provider_runtime=%s (base_url=%s, credential_ref=per-call broker-minted) "
        "platform=%s (base_url=%s) workspace=%s (base_url=%s)",
        "http-cut-armed" if provider_base else "same-process",
        provider_base or "unset",
        "http-cut" if platform_base else "same-process",
        platform_base or "unset",
        "http-cut" if workspace_base else "same-process",
        workspace_base or "unset",
    )
    if platform_base is not None:
        logger.warning("PLATFORM_BASE_URL is set but check_pools is CUTOVER-only and ignores it (same-process engine still authoritative)")
    if workspace_base is not None:
        logger.warning("WORKSPACE_BASE_URL is set but enqueue_promptlog is CUTOVER-only and ignores it (same-process synchronous capture still authoritative)")


def register_kb_purge_backends() -> None:
    """Register the default KB purge backends (platform-workspace startup)."""
    from tollms.api.kb import purge as kb_purge

    kb_purge.register_default_backends()


def configure_core_ports() -> None:
    """Inject services implementations into core ports (PY-04).

    Direction is services->core: core modules (rate_limit, sessions) never
    import tollms.services. Resolves lazily per operation (the provider and
    the store are singletons), so calling before cache connect is fine.
    Idempotent; safe at import and on lifespan startup.
    """
    from tollms.core import rate_limit
    from tollms.core import sessions
    from tollms.services.cache.manager import get_manager
    from tollms.services.observability.events import emit

    rate_limit.configure_rate_limit_client(get_manager().resolved_client)
    sessions.configure_session_store(get_manager())
    sessions.configure_session_emitter(emit)
