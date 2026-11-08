"""V2 Phase 1 (1.3 + 1.4): backpressure accounting + span helper.

1.3: duplicate redelivery counts as duplicate (never error); queue-full
drops are counted individually but the app-log warning is throttled
(drop-not-block, no spam); stats() exposes the depth gauge + drop
accounting. flush() has no backend/src callers (test-only) — verified, so
no unchecked call sites to fix.
1.4: services/observability.spans.new_span log-only correlation;
trace_id == request_id for new code, legacy fallbacks preserved verbatim
(no schema change, PromptLog/Score integration untouched).
"""

import logging
import threading
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from tollms.models.prompt_logging import PromptLog
from tollms.services.observability import spans as spans_mod
from tollms.services.observability import events as events_mod
from tollms.services.prompt_logging import queue as promptlog_queue
from tests.test_prompt_logging import _enable_personal


@pytest.fixture()
def _queue_db(db: Session):
    maker = sessionmaker(bind=db.get_bind())
    promptlog_queue.configure(maker)
    promptlog_queue.reset_stats()
    promptlog_queue.start_for_tests()
    yield db
    promptlog_queue.stop()
    promptlog_queue.configure(None)
    promptlog_queue.reset_stats()


def _uid(user: dict):
    return uuid.UUID(user["id"])


# --- 1.4 span helper (no DB) --------------------------------------------------


def test_new_span_preserves_request_id_convention() -> None:
    span = spans_mod.new_span("req-abc123")
    assert span.trace_id == "req-abc123"  # trace_id == request_id for new code
    assert span.span_id and span.span_id != span.trace_id
    assert span.started_at > 0 and span.elapsed_ms() >= 0.0


def test_new_span_mints_when_missing() -> None:
    first, second = spans_mod.new_span(), spans_mod.new_span(None)
    assert first.trace_id and second.trace_id
    assert first.trace_id != second.trace_id  # fresh hex per request
    assert first.span_id != second.span_id


def test_resolve_trace_id_request_id_first() -> None:
    assert spans_mod.resolve_trace_id("req-1", "conv-2") == "req-1"
    assert spans_mod.resolve_trace_id(None, uuid.uuid4()) is not None
    assert spans_mod.resolve_trace_id(None, "", None) is None


def test_span_fields_emit_safe(caplog: pytest.LogCaptureFixture) -> None:
    span = spans_mod.new_span("req-safe")
    assert not events_mod._is_secret_field("trace_id")  # noqa: SLF001
    assert not events_mod._is_secret_field("span_id")  # noqa: SLF001
    with caplog.at_level(logging.INFO, logger="tollms.events"):
        events_mod.emit("test.span", **span.fields())
    payload = next(
        __import__("json").loads(r.getMessage()) for r in caplog.records
        if r.name == "tollms.events" and "test.span" in r.getMessage())
    assert payload["trace_id"] == "req-safe" and payload["span_id"] == span.span_id


# --- 1.3 backpressure regression ----------------------------------------------


def test_duplicate_delivery_counts_duplicate_not_error(
        client: TestClient, db: Session, user_factory, _queue_db: Session) -> None:
    user = user_factory()
    uid = _uid(user)
    _enable_personal(client)
    gid = uuid.uuid4()
    rid = f"q-{uuid.uuid4().hex[:8]}"
    for _ in range(2):
        assert promptlog_queue.enqueue_post(
            db, input_text="in", output_text="out", user_id=uid,
            request_id=rid, generation_id=gid) == "queued"
    assert promptlog_queue.flush() is True
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(PromptLog)) == 1
    stats = promptlog_queue.stats()
    assert stats["duplicates"] == 1
    assert stats["dropped_error"] == 0 and stats["dropped_total"] == 0
    assert stats["last_error"] is None  # duplicate is not an error


def test_full_drops_counted_warn_throttled(
        client: TestClient, db: Session, user_factory,
        _queue_db: Session, monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture) -> None:
    user = user_factory()
    uid = _uid(user)
    _enable_personal(client)
    gate = threading.Event()
    taken = threading.Event()
    real_insert = promptlog_queue._insert  # noqa: SLF001

    def _blocked(payload):
        taken.set()
        gate.wait(10)
        return real_insert(payload)

    monkeypatch.setattr(promptlog_queue, "_insert", _blocked)
    assert promptlog_queue.enqueue_post(
        db, input_text="a", output_text="b", user_id=uid,
        request_id=f"q-{uuid.uuid4().hex[:8]}") == "queued"
    assert taken.wait(10)
    promptlog_queue._queue.maxsize = 2  # noqa: SLF001
    try:
        assert promptlog_queue.enqueue_post(
            db, input_text="a", output_text="b", user_id=uid,
            request_id=f"q-{uuid.uuid4().hex[:8]}") == "queued"
        assert promptlog_queue.enqueue_post(
            db, input_text="a", output_text="b", user_id=uid,
            request_id=f"q-{uuid.uuid4().hex[:8]}") == "queued"
        with caplog.at_level(logging.WARNING,
                             logger="tollms.services.prompt_logging.queue"):
            for _ in range(3):
                assert promptlog_queue.enqueue_post(
                    db, input_text="a", output_text="b", user_id=uid,
                    request_id=f"q-{uuid.uuid4().hex[:8]}") == "dropped"
    finally:
        promptlog_queue._queue.maxsize = promptlog_queue.MAXSIZE  # noqa: SLF001
        gate.set()
    assert promptlog_queue.flush(15) is True
    stats = promptlog_queue.stats()
    assert stats["dropped_full"] == 3 and stats["dropped_total"] == 3
    assert stats["warn_suppressed"] == 2  # burst beyond the first warn
    warns = [r for r in caplog.records
             if r.name == "tollms.services.prompt_logging.queue"
             and "queue full" in r.getMessage()]
    assert len(warns) == 1  # throttled: not one log per drop


def test_stats_exposes_gauge_and_accounting() -> None:
    stats = promptlog_queue.stats()
    for key in ("queue_depth", "maxsize", "dropped_full", "dropped_error",
                "dropped_total", "duplicates", "warn_suppressed", "running"):
        assert key in stats
