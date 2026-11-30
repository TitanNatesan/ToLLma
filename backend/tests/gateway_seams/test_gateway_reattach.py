"""Gateway cell: reattach semantics (FUN-GEN-002 / API-PUB-007 / TC-GEN-002).

Beyond the happy-path replay: terminal rows replay byte-identical content
via reattach (meta + snapshot + terminal, no live subscription), the live
stream emits no snapshot, unknown generations 404, and a client disconnect
unsubscribes without stopping the background driver (row still completes).
"""

import asyncio
import json
import uuid

import pytest
from sqlalchemy.orm import Session, sessionmaker

from tollms.api.gateway import service as gateway_service
from tollms.api.gateway import stream_service
from tollms.api.gateway.schemas import ChatRequest
from tollms.core.exceptions import NotFoundError
from tollms.models.message import MessageStatus
from tollms.services import generation as generation_engine
from tollms.services.gateway.adapters.base import BaseProviderAdapter, StreamChunk


class SlowAdapter(BaseProviderAdapter):
    def __init__(self, chunks: list[str] | None = None, delay: float = 0.01) -> None:
        super().__init__(credentials={}, model_id="slow-mock")
        self._chunks = chunks or [f"w{i} " for i in range(10)]
        self._delay = delay

    async def chat_stream(self, messages):
        for text in self._chunks:
            if self._delay:
                await asyncio.sleep(self._delay)
            yield StreamChunk(delta=text)


def _req(pid: str, mid: str, **kw) -> ChatRequest:
    return ChatRequest(
        provider_id=uuid.UUID(pid), model_id=uuid.UUID(mid), message="go", **kw
    )


@pytest.fixture()
def slow(monkeypatch) -> SlowAdapter:
    adapter = SlowAdapter()
    monkeypatch.setattr(stream_service, "build_adapter", lambda *a, **k: adapter)
    return adapter


@pytest.fixture()
def maker(db: Session):
    return sessionmaker(bind=db.get_bind())


async def _collect(gen):
    out = []
    async for raw in gen:
        assert raw.startswith("data: ")
        out.append(json.loads(raw[6:]))
        if out[-1].get("done"):
            break
    return out


def _parse(raw: str) -> dict:
    assert raw.startswith("data: ")
    return json.loads(raw[6:])


def test_terminal_reattach_replays_exact_bytes(
    db: Session, provider_factory, model_factory, slow, maker
) -> None:
    p = provider_factory("Mock")
    m = model_factory(p["id"])

    async def _drain(gen):
        return [_parse(raw) async for raw in gen]

    async def _main():
        started = await gateway_service.start_generation(db, _req(p["id"], m["id"]))
        live = await _collect(gateway_service.stream_events(db, started.generation_id))
        full = "".join(e.get("delta", "") for e in live)
        seen = await _drain(gateway_service.reattach_events(db, started.generation_id))
        return started, full, seen

    started, full, seen = asyncio.run(_main())
    assert seen[0]["generation_id"] == str(started.generation_id)
    assert seen[1]["content"] == full
    assert seen[1]["status"] == "completed"
    assert seen[-1]["done"] is True
    assert seen[-1]["status"] == "completed"


def test_live_stream_carries_no_snapshot(
    db: Session, provider_factory, model_factory, slow
) -> None:
    p = provider_factory("Mock")
    m = model_factory(p["id"])

    async def _main():
        started = await gateway_service.start_generation(db, _req(p["id"], m["id"]))
        raws = []
        async for raw in gateway_service.stream_events(db, started.generation_id):
            raws.append(_parse(raw))
            if raws[-1].get("done"):
                break
        return raws

    events = asyncio.run(_main())
    assert "generation_id" in events[0]  # meta first
    assert all("content" not in e or e.get("done") for e in events[1:])


def test_reattach_unknown_404s(db: Session) -> None:
    with pytest.raises(NotFoundError):
        asyncio.run(_collect(gateway_service.reattach_events(db, uuid.uuid4())))
    with pytest.raises(NotFoundError):
        asyncio.run(_collect(gateway_service.stream_events(db, uuid.uuid4())))


def test_disconnect_keeps_driver_running(
    db: Session, provider_factory, model_factory, slow, maker
) -> None:
    """Client goes away mid-stream: unsubscribe only, row still completes."""
    p = provider_factory("Mock")
    m = model_factory(p["id"])

    async def _main():
        started = await gateway_service.start_generation(db, _req(p["id"], m["id"]))
        seen = 0

        async def _gone() -> bool:
            return seen >= 2

        raws = []
        async for raw in gateway_service.stream_events(
            db, started.generation_id, is_disconnected=_gone
        ):
            raws.append(raw)
            seen += 1
        # Driver outlives the disconnect: await terminal via registry.
        active = generation_engine.manager.get(started.generation_id)
        if active is not None and active.task is not None:
            await active.task
        return started, raws

    started, raws = asyncio.run(_main())
    assert len(raws) <= 3  # meta + ≤2 deltas, then disconnect cut it off
    session = maker()
    try:
        from tollms.api.conversations.service import get_message

        row = get_message(session, started.message_id)
        assert row.status == MessageStatus.COMPLETED
        assert row.content.startswith("w0 w1 ")
    finally:
        session.close()
