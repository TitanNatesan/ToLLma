"""Prompt-log enqueue (Phase 4/5): synchronous fail-open, no in-memory queue.

The bounded queue + worker thread were deleted. ``enqueue_promptlog``
(services/clients/workspace.py) now runs the prompt-log seam in-process
synchronously: capture/adopt/truncate happen at enqueue time, failures
return "skipped" (fail-open, never raise into generation), and duplicate
(request_id, generation_id) deliveries adopt the existing row. These tests
pin the surviving outcomes of the old queue suite; queue-only mechanics
(backpressure drops, worker restart drain, depth gauges) are genuinely
gone with the mechanism and are not re-asserted.
"""

import importlib.util
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tollms.models.prompt_logging import MAX_BODY_CHARS, PromptLog
from tollms.services.clients.workspace import enqueue_promptlog
from tests.test_prompt_logging import _enable_personal


def _uid(user: dict):
    return uuid.UUID(user["id"])


def test_queue_module_deleted():
    assert importlib.util.find_spec("tollms.services.prompt_logging.queue") is None


def test_enqueue_stores_synchronously(client: TestClient, db: Session, user_factory) -> None:
    from tollms.api.prompt_logging.settings import decrypt_body

    user = user_factory()
    uid = _uid(user)
    _enable_personal(client)
    assert enqueue_promptlog(
        db, input_text="hello in", output_text="hello out", user_id=uid,
        endpoint="chat", source="internal", request_id=f"q-{uuid.uuid4().hex[:8]}",
        status="completed") == "stored"
    # Synchronous: the row is committed before enqueue returns (no flush).
    rows = list(db.scalars(select(PromptLog)))
    assert len(rows) == 1
    assert decrypt_body(rows[0].input_cipher) == "hello in"
    assert decrypt_body(rows[0].output_cipher) == "hello out"


def test_disabled_enqueues_nothing(client: TestClient, db: Session, user_factory) -> None:
    user = user_factory()
    uid = _uid(user)
    assert enqueue_promptlog(
        db, input_text="in", output_text="out", user_id=uid,
        request_id=f"q-{uuid.uuid4().hex[:8]}") == "skipped"
    assert list(db.scalars(select(PromptLog))) == []


def test_oversized_truncated_before_store(client: TestClient, db: Session, user_factory) -> None:
    from tollms.api.prompt_logging.settings import decrypt_body

    user = user_factory()
    uid = _uid(user)
    _enable_personal(client)
    big = "x" * (MAX_BODY_CHARS + 100)
    assert enqueue_promptlog(
        db, input_text=big, output_text="ok", user_id=uid,
        request_id=f"q-{uuid.uuid4().hex[:8]}") == "stored"
    row = db.scalars(select(PromptLog)).one()
    assert row.input_truncated is True and row.input_chars == MAX_BODY_CHARS + 100
    assert decrypt_body(row.input_cipher) == big[:MAX_BODY_CHARS]


def test_duplicate_delivery_suppressed(client: TestClient, db: Session, user_factory) -> None:
    user = user_factory()
    uid = _uid(user)
    _enable_personal(client)
    gid = uuid.uuid4()
    rid = f"q-{uuid.uuid4().hex[:8]}"
    for _ in range(2):
        assert enqueue_promptlog(
            db, input_text="in", output_text="out", user_id=uid,
            request_id=rid, generation_id=gid) == "stored"
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(PromptLog)) == 1


def test_enqueue_fails_open_on_seam_error(client: TestClient, db: Session, user_factory, monkeypatch) -> None:
    """Fail-open polarity: a seam/crypto failure returns "skipped", never
    raises into the generation path, and stores nothing partial."""
    user = user_factory()
    uid = _uid(user)
    _enable_personal(client)

    def _boom(db_, payload):
        raise RuntimeError("seam down")

    monkeypatch.setattr("tollms.services.ledger.seams.prompt_log_append", _boom)
    assert enqueue_promptlog(
        db, input_text="in", output_text="out", user_id=uid,
        request_id=f"q-{uuid.uuid4().hex[:8]}") == "skipped"
    assert list(db.scalars(select(PromptLog))) == []
