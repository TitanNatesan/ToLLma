"""Gateway cell: generation restart sweep (FUN-GEN-003 / TC-SM2-06).

Phase 1 deleted ``apps/gateway_app``; the platform-workspace lifespan now
runs the stale-generation sweep on boot (and the drain path on shutdown):
anything left QUEUED/RUNNING is dead work — mark it FAILED with the reason,
never resurrect it. Terminal rows are untouched, existing error text is
preserved, and the sweep is safe to run repeatedly.
"""

from sqlalchemy.orm import Session

from tollms.api.conversations.schemas import ConversationCreate
from tollms.api.conversations.service import (
    add_message,
    create_conversation,
    get_message,
)
from tollms.models.message import MessageStatus, Role
from tollms.services import generation as generation_engine


def _seed(db: Session, status: MessageStatus, content: str = "partial",
          error: str | None = None):
    conv = create_conversation(db, ConversationCreate(title="sweep"))
    row = add_message(db, conv.id, Role.ASSISTANT, content, status=status)
    if error is not None:
        row.error = error
        db.commit()
    return row


def test_sweep_marks_queued_and_running_failed(db: Session) -> None:
    running = _seed(db, MessageStatus.RUNNING)
    queued = _seed(db, MessageStatus.QUEUED, content="")
    done = _seed(db, MessageStatus.COMPLETED)
    failed = _seed(db, MessageStatus.FAILED)

    marked = generation_engine.sweep_stale_running(db, reason="gateway restarted")
    assert marked == 2
    assert get_message(db, running.id).status == MessageStatus.FAILED
    assert get_message(db, queued.id).status == MessageStatus.FAILED
    assert get_message(db, running.id).error == "gateway restarted"
    assert get_message(db, done.id).status == MessageStatus.COMPLETED
    assert get_message(db, failed.id).status == MessageStatus.FAILED


def test_sweep_preserves_existing_error(db: Session) -> None:
    row = _seed(db, MessageStatus.RUNNING, error="original cause")
    assert generation_engine.sweep_stale_running(db, reason="restart") == 1
    assert get_message(db, row.id).error == "original cause"


def test_sweep_idempotent_and_empty_safe(db: Session) -> None:
    assert generation_engine.sweep_stale_running(db, reason="boot") == 0
    row = _seed(db, MessageStatus.RUNNING)
    assert generation_engine.sweep_stale_running(db, reason="boot") == 1
    assert generation_engine.sweep_stale_running(db, reason="boot") == 0
    assert get_message(db, row.id).status == MessageStatus.FAILED


def test_platform_lifespan_helpers_exist() -> None:
    """The platform deployable owns the sweep + cache-clear at boot/shutdown,
    and the deleted Python gateway app stays deleted (Phase 1)."""
    import importlib.util
    import inspect
    from pathlib import Path

    assert importlib.util.find_spec("apps.gateway_app") is None
    assert not (Path(__file__).resolve().parents[2] / "apps" / "gateway_app").exists()

    # Resolve via the installed package (PYTHONPATH /app in containers,
    # backend/ on host) instead of a hardcoded checkout-absolute path.
    spec = importlib.util.find_spec("apps.platform_app.main")
    assert spec is not None and spec.origin, "platform app missing: apps.platform_app.main"
    path = Path(spec.origin)
    assert path.exists(), f"platform app missing: {path}"
    spec = importlib.util.spec_from_file_location("platform_app_main", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert callable(module._sweep_stale_generations)
    assert callable(module._shutdown_generations)
    assert "_sweep_stale_generations" in inspect.getsource(module.lifespan)
    assert "_sweep_stale_generations" in inspect.getsource(module._shutdown_generations)
