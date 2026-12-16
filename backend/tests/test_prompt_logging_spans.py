"""Span helpers + synchronous prompt-log dedupe (Phase 4/5).

The in-memory queue (backpressure drops, throttled warnings, stats gauge)
was deleted with the queue module; duplicate redelivery now adopts the
existing row synchronously and is never an error. Span conventions
(1.4) are unchanged.
"""

import logging
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tollms.models.prompt_logging import PromptLog
from tollms.services.clients.workspace import enqueue_promptlog
from tollms.services.observability import spans as spans_mod
from tollms.services.observability import events as events_mod
from tests.test_prompt_logging import _enable_personal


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


def test_duplicate_delivery_adopts_not_error(
        client: TestClient, db: Session, user_factory) -> None:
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


def test_enqueue_fail_open_counts_nothing(caplog: pytest.LogCaptureFixture) -> None:
    """Seam failure -> "skipped" + one warning, never an exception."""

    from tollms.services.clients import workspace as ws

    class _BoomDB:
        pass

    orig = ws.enqueue_promptlog

    def _boom_seam(db_, payload=None, **kw):
        raise RuntimeError("seam down")

    import tollms.services.ledger.seams as seams

    old = seams.prompt_log_append
    seams.prompt_log_append = _boom_seam  # type: ignore[misc]
    try:
        with caplog.at_level(logging.WARNING, logger="tollms.services.clients.workspace"):
            result = orig(_BoomDB(), user_id=uuid.uuid4(), input_text="a",
                          output_text="b", request_id="q-boom-1")
    finally:
        seams.prompt_log_append = old
    assert result == "skipped"
    assert any("fail-open" in r.getMessage() for r in caplog.records)
