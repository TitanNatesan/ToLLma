"""Gateway cell: client_key races + fingerprint + cross-key rules (FUN-GEN-001).

Covers the gaps beyond sequential adopt: concurrent same-key starts resolve
to exactly one row (unique index + IntegrityError adopt path), same key with
a different body 409s (never silently adopts a stale row), and the same
(user, client_key) under another API key 409s (never cross-adopts).
"""

import asyncio
import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from tollms.api.conversations.schemas import ConversationCreate
from tollms.api.conversations.service import (
    add_message,
    create_conversation,
    find_assistant_by_client_key,
)
from tollms.api.gateway import service as gateway_service
from tollms.api.gateway import stream_service
from tollms.api.gateway.schemas import ChatRequest
from tollms.core.exceptions import ConflictError
from tollms.models.api_key import ApiKey
from tollms.models.message import Message, MessageStatus, Role
from tollms.services import generation as generation_engine
from tollms.services.gateway.adapters.base import BaseProviderAdapter, StreamChunk


class SlowAdapter(BaseProviderAdapter):
    def __init__(self, chunks: list[str] | None = None, delay: float = 0.01) -> None:
        super().__init__(credentials={}, model_id="slow-mock")
        self._chunks = chunks or ["a ", "b ", "c "]
        self._delay = delay

    async def chat_stream(self, messages):
        for text in self._chunks:
            if self._delay:
                await asyncio.sleep(self._delay)
            yield StreamChunk(delta=text)


def _req(pid: str, mid: str, message: str = "go", **kw) -> ChatRequest:
    return ChatRequest(
        provider_id=uuid.UUID(pid), model_id=uuid.UUID(mid),
        message=message, **kw,
    )


@pytest.fixture()
def slow(monkeypatch) -> SlowAdapter:
    adapter = SlowAdapter()
    monkeypatch.setattr(stream_service, "build_adapter", lambda *a, **k: adapter)
    return adapter


@pytest.fixture()
def maker(db: Session):
    return sessionmaker(bind=db.get_bind())


async def _await_task(generation_id: uuid.UUID) -> None:
    active = generation_engine.manager.get(generation_id)
    if active is None or active.task is None:
        return
    await active.task


def test_concurrent_same_key_single_winner(
    db: Session, provider_factory, model_factory, slow, maker
) -> None:
    """Two simultaneous sends, same key+body: one row, loser adopts winner."""
    p = provider_factory("Mock")
    m = model_factory(p["id"])
    key = f"key-{uuid.uuid4().hex}"

    async def _main():
        first, second = await asyncio.gather(
            gateway_service.start_generation(db, _req(p["id"], m["id"], client_key=key)),
            gateway_service.start_generation(db, _req(p["id"], m["id"], client_key=key)),
        )
        assert first.generation_id == second.generation_id
        await _await_task(first.generation_id)
        return first

    started = asyncio.run(_main())
    rows = list(
        db.scalars(
            select(Message).where(
                Message.conversation_id == started.conversation_id,
                Message.role == Role.ASSISTANT,
                Message.is_deleted.is_(False),
            )
        )
    )
    assert len(rows) == 1
    assert rows[0].status == MessageStatus.COMPLETED


def test_same_key_different_body_409s(
    db: Session, provider_factory, model_factory, slow
) -> None:
    p = provider_factory("Mock")
    m = model_factory(p["id"])
    key = f"key-{uuid.uuid4().hex}"

    async def _main():
        started = await gateway_service.start_generation(
            db, _req(p["id"], m["id"], client_key=key)
        )
        with pytest.raises(ConflictError):
            await gateway_service.start_generation(
                db, _req(p["id"], m["id"], client_key=key, message="different body")
            )
        await _await_task(started.generation_id)
        return started

    started = asyncio.run(_main())
    assert started.generation_id is not None


def test_cross_key_clash_never_adopts(db: Session, user_factory) -> None:
    """Same (user, client_key) under another API key: 409, and the unscoped
    lookup still finds the row (no silent adopt across keys)."""
    user = user_factory()
    uid = uuid.UUID(user["id"])
    key_a = ApiKey(
        user_id=uid, name="a", key_prefix=f"pa-{uuid.uuid4().hex[:8]}",
        key_hash=f"ha-{uuid.uuid4().hex}", is_primary=False, is_default=False,
    )
    key_b = ApiKey(
        user_id=uid, name="b", key_prefix=f"pb-{uuid.uuid4().hex[:8]}",
        key_hash=f"hb-{uuid.uuid4().hex}", is_primary=False, is_default=False,
    )
    db.add_all([key_a, key_b])
    db.commit()
    conv = create_conversation(db, ConversationCreate(title="t"), user_id=uid)
    seed = add_message(
        db, conv.id, Role.ASSISTANT, "first", status=MessageStatus.RUNNING,
        user_id=uid, api_key_id=key_a.id, client_key="shared-key",
    )
    seed.metadata_ = {**(seed.metadata_ or {}), "client_fingerprint": "stored-fp"}
    db.commit()
    # Scoped lookup under key B finds nothing (rows never cross-adopt)...
    assert (
        find_assistant_by_client_key(db, uid, "shared-key", api_key_id=key_b.id) is None
    )
    # ...while the same key under key B is a clash, not an adopt.
    data = ChatRequest(
        provider_id=uuid.uuid4(), model_id=uuid.uuid4(), message="go",
        key_id=key_b.id, client_key="shared-key",
    )
    with pytest.raises(ConflictError):
        gateway_service._cross_key_clash(db, uid, data)
    # Fingerprint mismatch on the same key is also a 409.
    prior = find_assistant_by_client_key(db, uid, "shared-key", api_key_id=key_a.id)
    assert prior is not None
    with pytest.raises(ConflictError):
        gateway_service._require_same_fingerprint(prior, "other-fingerprint", "shared-key")
