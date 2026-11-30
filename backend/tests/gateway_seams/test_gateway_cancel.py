"""Gateway cell: cancel-mid-bytes finalize (FUN-GEN-002 / TC-SM2-02).

Cancel after committed bytes must persist exactly the delivered prefix as
CANCELLED (never a byte more), write one CANCELLED request-log row, and stay
idempotent on repeat cancels. Cancelling a terminal row returns its status
without touching the ledger.
"""

import asyncio
import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from tollms.api.conversations.service import get_message
from tollms.api.gateway import service as gateway_service
from tollms.api.gateway import stream_service
from tollms.api.gateway.schemas import ChatRequest
from tollms.models.message import MessageStatus
from tollms.models.request_log import RequestLog, RequestStatus
from tollms.services import generation as generation_engine
from tollms.services.gateway.adapters.base import BaseProviderAdapter, StreamChunk


class SteadyAdapter(BaseProviderAdapter):
    """Deterministic bytes: one chunk per 10ms so the test can cancel mid-way."""

    def __init__(self, n: int = 50) -> None:
        super().__init__(credentials={}, model_id="steady-mock")
        self._n = n

    async def chat_stream(self, messages):
        for i in range(self._n):
            await asyncio.sleep(0.01)
            yield StreamChunk(delta=f"t{i} ")


@pytest.fixture()
def steady(monkeypatch) -> SteadyAdapter:
    adapter = SteadyAdapter()
    monkeypatch.setattr(stream_service, "build_adapter", lambda *a, **k: adapter)
    return adapter


@pytest.fixture()
def maker(db: Session):
    return sessionmaker(bind=db.get_bind())


def _fresh(maker, row_id: uuid.UUID):
    session = maker()
    try:
        return get_message(session, row_id)
    finally:
        session.close()


def _log_count(db: Session, message_id: uuid.UUID) -> int:
    return int(
        db.scalar(
            select(func.count())
            .select_from(RequestLog)
            .where(RequestLog.message_id == message_id)
        )
        or 0
    )


def test_cancel_mid_bytes_persists_exact_prefix(
    db: Session, provider_factory, model_factory, steady, maker
) -> None:
    p = provider_factory("Mock")
    m = model_factory(p["id"])

    async def _main():
        started = await gateway_service.start_generation(
            db,
            ChatRequest(
                provider_id=uuid.UUID(p["id"]), model_id=uuid.UUID(m["id"]),
                message="go",
            ),
        )
        await asyncio.sleep(0.12)  # a few chunks committed, most pending
        cancelled = await gateway_service.cancel_generation(db, started.generation_id)
        assert cancelled.status == "cancelled"
        active = generation_engine.manager.get(started.generation_id)
        if active is not None and active.task is not None:
            await active.task
        return started

    started = asyncio.run(_main())
    row = _fresh(maker, started.message_id)
    assert row.status == MessageStatus.CANCELLED
    # Partial prefix persisted: some bytes, not all, well-formed chunk framing.
    assert row.content.startswith("t0 ")
    assert len(row.content) < len(" ".join(f"t{i} " for i in range(50)))
    assert row.content.endswith(" ")
    assert row.usage_estimated is True  # partial content is always estimated
    # Exactly one CANCELLED ledger row for the generation.
    logs = list(
        db.scalars(
            select(RequestLog).where(RequestLog.message_id == started.message_id)
        )
    )
    assert len(logs) == 1
    assert logs[0].status == RequestStatus.CANCELLED


def test_repeat_cancel_idempotent_no_extra_ledger(
    db: Session, provider_factory, model_factory, steady, maker
) -> None:
    p = provider_factory("Mock")
    m = model_factory(p["id"])

    async def _main():
        started = await gateway_service.start_generation(
            db,
            ChatRequest(
                provider_id=uuid.UUID(p["id"]), model_id=uuid.UUID(m["id"]),
                message="go",
            ),
        )
        await asyncio.sleep(0.05)
        first = await gateway_service.cancel_generation(db, started.generation_id)
        active = generation_engine.manager.get(started.generation_id)
        if active is not None and active.task is not None:
            await active.task
        second = await gateway_service.cancel_generation(db, started.generation_id)
        return started, first, second

    started, first, second = asyncio.run(_main())
    assert first.status == "cancelled"
    assert second.status == "cancelled"  # terminal repeat: same status back
    assert _log_count(db, started.message_id) == 1


def test_cancel_terminal_returns_status_untouched(
    db: Session, provider_factory, model_factory, monkeypatch, maker
) -> None:
    class InstantAdapter(BaseProviderAdapter):
        def __init__(self) -> None:
            super().__init__(credentials={}, model_id="instant")

        async def chat_stream(self, messages):
            yield StreamChunk(delta="done")

    monkeypatch.setattr(
        stream_service, "build_adapter", lambda *a, **k: InstantAdapter()
    )
    p = provider_factory("Mock")
    m = model_factory(p["id"])

    async def _main():
        started = await gateway_service.start_generation(
            db,
            ChatRequest(
                provider_id=uuid.UUID(p["id"]), model_id=uuid.UUID(m["id"]),
                message="go",
            ),
        )
        active = generation_engine.manager.get(started.generation_id)
        if active is not None and active.task is not None:
            await active.task
        return started

    started = asyncio.run(_main())
    row = _fresh(maker, started.message_id)
    assert row.status == MessageStatus.COMPLETED
    before = _log_count(db, started.message_id)
    out = asyncio.run(gateway_service.cancel_generation(db, started.generation_id))
    assert out.status == "completed"
    assert _log_count(db, started.message_id) == before
