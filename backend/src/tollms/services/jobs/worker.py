"""Single platform durable worker loop for request-driven queues.

Services-layer loop started/stopped by the platform lifespan after cache and
KB purge backends are ready. Passes are registered in ``PASS_REGISTRY`` and
run sequentially with per-pass exception isolation; each pass owns its row
claims (``FOR UPDATE SKIP LOCKED``). APScheduler stays clock-maintenance only.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

POLL_SECONDS = 1.0
JOIN_TIMEOUT_S = 30.0


@dataclass(frozen=True)
class WorkerPass:
    name: str
    run: Callable[[Session], Any]
    startup_recover: Callable[[Session], Any] | None = None
    enabled: bool = True


# Temporary seam for the Phase 4b memory-embedding pass migration.
def _default_session_factory() -> Any:
    from tollms.db.session import SessionLocal

    return SessionLocal()


_session_factory: Callable[[], Session] | None = None
_start_lock = threading.Lock()
_stop_event = threading.Event()
_thread: threading.Thread | None = None


def configure(session_factory: Callable[[], Session] | None) -> None:
    """Test seam: override the loop's session factory (None = SessionLocal)."""
    global _session_factory
    _session_factory = session_factory


def _factory() -> Callable[[], Session]:
    return _session_factory or _default_session_factory


def _run_agent_pass(db: Session) -> Any:
    from tollms.services.agents import worker as agent_worker

    return agent_worker.run_pass(db)


def _recover_agent(db: Session) -> Any:
    from tollms.services.agents import worker as agent_worker

    return agent_worker.startup_recover(db)


def _run_eval_pass(db: Session) -> Any:
    from tollms.services.evals import worker as eval_worker

    return eval_worker.run_worker_pass(db)


def _recover_eval(db: Session) -> Any:
    from tollms.services.evals import worker as eval_worker

    return {"reclaimed": eval_worker.reclaim_stalled(db)}


def _run_kb_ingest_pass(db: Session) -> Any:
    from tollms.services.kb import ingest_worker

    return ingest_worker.run_pass(db)


def _recover_kb_ingest(db: Session) -> Any:
    from tollms.services.kb import ingest_worker

    return ingest_worker.startup_recover(db)


def _run_kb_migration_pass(db: Session) -> Any:
    from tollms.services.kb import migration_worker

    return migration_worker.run_pass(db)


def _run_memory_embeddings_pass(db: Session) -> Any:
    from tollms.services.embeddings import worker as memory_worker

    return memory_worker.run_pass(db)


PASS_REGISTRY: dict[str, WorkerPass] = {
    "agent-runs": WorkerPass("agent-runs", _run_agent_pass, _recover_agent),
    "eval-runs": WorkerPass("eval-runs", _run_eval_pass, _recover_eval),
    "kb-ingest": WorkerPass("kb-ingest", _run_kb_ingest_pass, _recover_kb_ingest),
    "kb-embedding-migrations": WorkerPass(
        "kb-embedding-migrations", _run_kb_migration_pass),
    "memory-embeddings": WorkerPass(
        "memory-embeddings", _run_memory_embeddings_pass),
}


def register_pass(
    name: str, run: Callable[[Session], Any], *,
    startup_recover: Callable[[Session], Any] | None = None,
    enabled: bool = True, replace: bool = False,
) -> None:
    if name in PASS_REGISTRY and not replace:
        raise ValueError(f"worker pass already registered: {name!r}")
    PASS_REGISTRY[name] = WorkerPass(
        name, run, startup_recover=startup_recover, enabled=enabled)


def unregister_pass(name: str) -> None:
    PASS_REGISTRY.pop(name, None)


def list_passes(*, enabled_only: bool = False) -> tuple[WorkerPass, ...]:
    return tuple(
        spec for spec in PASS_REGISTRY.values()
        if spec.enabled or not enabled_only
    )


def _did_work(result: Any) -> bool:
    if not isinstance(result, dict):
        return bool(result)
    keys = ("claimed", "succeeded", "failed", "requeued", "partial",
            "processed", "indexed", "validated", "reclaimed",
            "approvals_expired")
    return any(int(result.get(k) or 0) > 0 for k in keys)


def run_once(
    db: Session | None = None, *, session_factory: Callable[[], Session] | None = None,
    passes: list[str] | tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Run every registered pass once with per-pass exception isolation."""
    factory = _factory() if session_factory is None else session_factory
    specs = [PASS_REGISTRY[name] for name in passes
             if name in PASS_REGISTRY] if passes is not None else [
        spec for spec in PASS_REGISTRY.values() if spec.enabled
    ]
    reports: dict[str, Any] = {}
    for spec in specs:
        own_session = db is None
        session = factory() if own_session else db
        try:
            reports[spec.name] = spec.run(session)
        except Exception as exc:
            logger.warning("platform worker pass %s failed: %s",
                           spec.name, type(exc).__name__, exc_info=True)
            try:
                session.rollback()
            except Exception:
                pass
            reports[spec.name] = {"error": type(exc).__name__}
        finally:
            if own_session:
                try:
                    session.close()
                except Exception:
                    pass
    return reports


def recover_on_startup(
    db: Session | None = None, *,
    session_factory: Callable[[], Session] | None = None,
) -> dict[str, Any]:
    """Run startup recovery hooks (stale agent runs/approvals, eval, KB)."""
    factory = _factory() if session_factory is None else session_factory
    reports: dict[str, Any] = {}
    for spec in PASS_REGISTRY.values():
        if not spec.enabled or spec.startup_recover is None:
            continue
        own_session = db is None
        session = factory() if own_session else db
        try:
            reports[spec.name] = spec.startup_recover(session)
        except Exception as exc:
            logger.warning("platform worker startup recovery %s failed: %s",
                           spec.name, type(exc).__name__, exc_info=True)
            try:
                session.rollback()
            except Exception:
                pass
            reports[spec.name] = {"error": type(exc).__name__}
        finally:
            if own_session:
                try:
                    session.close()
                except Exception:
                    pass
    return reports


def _loop() -> None:
    try:
        recover_on_startup()
    except Exception:
        logger.exception("platform worker startup recovery crashed")
    while not _stop_event.is_set():
        worked = False
        try:
            report = run_once()
            worked = any(_did_work(value) for value in report.values())
        except Exception:
            logger.exception("platform worker pass cycle crashed")
        if not worked:
            _stop_event.wait(POLL_SECONDS)
        else:
            time.sleep(0)


def running() -> bool:
    return _thread is not None and _thread.is_alive()


def start(*, force: bool = False) -> None:
    """Start the single platform worker thread. Idempotent."""
    global _thread
    if not force and os.getenv("PYTEST_CURRENT_TEST") and _session_factory is None:
        return
    with _start_lock:
        if _thread is not None and _thread.is_alive():
            return
        _stop_event.clear()
        _thread = threading.Thread(
            target=_loop, name="platform-worker", daemon=True)
        _thread.start()
    logger.info(
        "platform worker started: poll=%ss passes=%s (single active replica)",
        POLL_SECONDS, ",".join(spec.name for spec in list_passes(enabled_only=True)))


def start_for_tests(
    session_factory: Callable[[], Session] | None = None,
) -> None:
    if session_factory is not None:
        configure(session_factory)
    start(force=True)


def stop(timeout_s: float = JOIN_TIMEOUT_S) -> None:
    """Signal stop and bounded-join the worker thread."""
    global _thread
    with _start_lock:
        thread = _thread
    if thread is None:
        return
    _stop_event.set()
    thread.join(timeout_s if timeout_s > 0 else None)
    with _start_lock:
        if not thread.is_alive():
            _thread = None
    if thread.is_alive():
        logger.warning(
            "platform worker still running after %.0fs shutdown wait", timeout_s)
