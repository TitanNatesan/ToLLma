"""A-03 single-owner sweep: platform-workspace owns the stale-generation sweep.

Phase 1 deleted ``apps/gateway_app`` (Python legacy gateway); the platform
deployable is now the single owner. Proves (isolated TEST DB via the ``db``
fixture + AST/grep pins):
- a stale RUNNING row -> FAILED after ``sweep_stale_running``
- a QUEUED row -> FAILED
- already-FAILED / COMPLETED rows untouched
- ``platform_app/main.py`` wires the sweep on startup (before cache clear)
  AND shutdown
- ``apps/gateway_app`` no longer exists
"""

import ast
import pathlib

from sqlalchemy import select

from tollms.models.conversation import Conversation
from tollms.models.message import Message, MessageStatus, Role
from tollms.services.generation import sweep_stale_running

_APPS = pathlib.Path(__file__).resolve().parent.parent / "apps"


def _conv(db) -> Conversation:
    conv = Conversation(title="sweep-ownership")
    db.add(conv)
    db.flush()
    return conv


def _msg(db, conv_id, status: MessageStatus, *, error: str | None = None) -> Message:
    row = Message(
        conversation_id=conv_id,
        role=Role.ASSISTANT,
        content="",
        status=status,
        error=error,
    )
    db.add(row)
    db.flush()
    return row


def _get(db, row_id):
    return db.scalars(select(Message).where(Message.id == row_id)).one()


def test_sweep_marks_stale_running_failed(db) -> None:
    conv = _conv(db)
    row = _msg(db, conv.id, MessageStatus.RUNNING)
    db.commit()

    assert sweep_stale_running(db, reason="gateway restarted") == 1

    fresh = _get(db, row.id)
    assert fresh.status == MessageStatus.FAILED
    assert fresh.completed_at is not None
    assert fresh.error == "gateway restarted"


def test_sweep_marks_queued_failed(db) -> None:
    conv = _conv(db)
    row = _msg(db, conv.id, MessageStatus.QUEUED)
    db.commit()

    assert sweep_stale_running(db, reason="gateway restarted") == 1

    fresh = _get(db, row.id)
    assert fresh.status == MessageStatus.FAILED
    assert fresh.completed_at is not None


def test_sweep_leaves_terminal_rows_untouched(db) -> None:
    conv = _conv(db)
    failed = _msg(db, conv.id, MessageStatus.FAILED, error="original")
    completed = _msg(db, conv.id, MessageStatus.COMPLETED)
    db.commit()

    assert sweep_stale_running(db, reason="gateway restarted") == 0

    assert _get(db, failed.id).status == MessageStatus.FAILED
    assert _get(db, failed.id).error == "original"
    assert _get(db, completed.id).status == MessageStatus.COMPLETED


def test_platform_app_wires_startup_and_shutdown_sweep() -> None:
    src = (_APPS / "platform_app" / "main.py").read_text()
    assert "sweep_stale_running" in src
    tree = ast.parse(src)
    funcs = {n.name: n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}

    # Helper exists and calls the engine sweep.
    assert "_sweep_stale_generations" in funcs
    helper_src = ast.dump(funcs["_sweep_stale_generations"])
    assert "sweep_stale_running" in helper_src

    # Startup (lifespan) + shutdown both route through the helper, and the
    # startup sweep runs BEFORE the non-durable cache is cleared.
    assert "lifespan" in funcs
    lifespan_dump = ast.dump(funcs["lifespan"])
    assert "_sweep_stale_generations" in lifespan_dump
    assert src.index("_sweep_stale_generations(") < src.index("clear_all_cached_state")
    assert "_shutdown_generations" in funcs
    assert "_sweep_stale_generations" in ast.dump(funcs["_shutdown_generations"])


def test_gateway_app_absent() -> None:
    """Phase 1: the Python legacy gateway deployable is deleted."""
    assert not (_APPS / "gateway_app").exists()
