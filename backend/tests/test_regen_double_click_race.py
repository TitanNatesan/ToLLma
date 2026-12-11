"""E2E-APP-001: rapid double-regenerate adopts instead of duplicating.

Two threads race ``start_regeneration`` on the same completed assistant
(barrier-aligned, slow fake adapter so the runs overlap). Exactly one
caller creates the new sibling; the loser adopts the in-flight run (same
generation/message ids) instead of inserting a duplicate, 409ing, or
hanging.

Backend guarantee (sibling contract, Rule A, unchanged): 1 user row and
at most 2 assistant rows (original + exactly one winner sibling); the
winner runs to exactly-once terminal COMPLETED with exactly one
GenerationRun; sibling versions stay gapless; the leaf points at the
winner.

Isolation: run with ``TOLLMS_TEST_DB=tollms_test_regen VALKEY_DB=4`` plus
the host overrides (``POSTGRES_HOST/VALKEY_HOST=127.0.0.1``).
"""

import asyncio
import threading
import uuid

from sqlalchemy.orm import sessionmaker

from tollms.api.conversations import service as conv_service
from tollms.api.conversations.schemas import ConversationCreate
from tollms.api.gateway import service as gateway_service
from tollms.api.keys.service import ensure_primary_key
from tollms.core.exceptions import ConflictError
from tollms.models.message import MessageStatus, Role
from tollms.services import generation as generation_engine
from tollms.services.gateway.adapters.base import BaseProviderAdapter, StreamChunk


class _SlowAdapter(BaseProviderAdapter):
    def __init__(self, delay: float = 0.05) -> None:
        super().__init__(credentials={}, model_id="slow-mock")
        self._delay = delay

    async def chat_stream(self, messages):
        for i in range(10):
            await asyncio.sleep(self._delay)
            yield StreamChunk(delta=f"w{i} ")


def _seed(db, user_id, provider_id, model_id):
    conv = conv_service.create_conversation(db, ConversationCreate(title="regen-race"), user_id)
    key_id = ensure_primary_key(db, user_id).id
    prompt = conv_service.add_message(db, conv.id, Role.USER, "race prompt", user_id=user_id)
    first = conv_service.add_message(
        db, conv.id, Role.ASSISTANT, "first answer",
        provider_id=uuid.UUID(provider_id), model_id=uuid.UUID(model_id),
        user_id=user_id, parent_message_id=prompt.id, use_active_leaf=False,
    )
    return conv, key_id, first


def test_concurrent_double_regenerate_single_winner_loser_adopts(
    db, client, user_factory, provider_factory, model_factory, monkeypatch
):
    """Double-clicked regenerate: one sibling wins, the loser adopts its ids."""
    user_factory()
    provider = provider_factory()
    model = model_factory(provider["id"])
    user_id = uuid.UUID(client.get("/auth/me").json()["id"])
    conv, key_id, first = _seed(db, user_id, provider["id"], model["id"])
    from tollms.api.gateway import tree_service

    monkeypatch.setattr(tree_service, "build_adapter", lambda *a, **k: _SlowAdapter())
    maker = sessionmaker(bind=db.get_bind())
    barrier = threading.Barrier(2)
    outcomes: dict = {}

    def _worker(idx: int) -> None:
        session = maker()
        try:
            barrier.wait(timeout=30)

            async def _go():
                started = await gateway_service.start_regeneration(
                    session, first.id, user_id=user_id, key_id=key_id,
                )
                # Only await the driver on the loop that owns it: the winner
                # awaits its own task; the adopter never touches it (its
                # adoption is the returned ids, not task ownership).
                active = generation_engine.manager.get(started.generation_id)
                if active is not None and active.task is not None:
                    try:
                        await active.task
                    except RuntimeError:
                        # Task belongs to the sibling thread's loop: the
                        # winner drives it there; adoption needs no await.
                        pass
                return started

            res = asyncio.run(_go())
            outcomes[idx] = ("ok", str(res.generation_id), str(res.message_id))
        except ConflictError as exc:
            session.rollback()
            outcomes[idx] = ("conflict", str(exc))
        except Exception as exc:  # noqa: BLE001 — surfaced below, never swallowed
            outcomes[idx] = ("error", f"{type(exc).__name__}: {exc}")
        finally:
            session.close()

    threads = [threading.Thread(target=_worker, args=(i,)) for i in (0, 1)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert all(not thread.is_alive() for thread in threads), "regen race hung"
    assert sorted(outcomes) == [0, 1], f"both callers must return: {outcomes}"
    assert not [v for v in outcomes.values() if v[0] in ("conflict", "error")], (
        f"loser must adopt, never 409/500: {outcomes}"
    )

    # Single-flight: both callers name the same in-flight run.
    ids = {v[1] for v in outcomes.values() if v[0] == "ok"}
    assert len(ids) == 1, f"exactly one winner: {outcomes}"
    winner_id = uuid.UUID(next(iter(ids)))
    assert all(v[2] == v[1] for v in outcomes.values() if v[0] == "ok")

    # Cap: 1 user row + original + exactly one winner sibling (never 3).
    db.expire_all()
    rows = conv_service.list_messages(db, conv.id, user_id)
    users = [m for m in rows if m.role == Role.USER]
    assistants = [m for m in rows if m.role == Role.ASSISTANT]
    assert len(users) == 1
    assert len(assistants) == 2, f"original + one winner, no duplicate: {[ (str(m.id)[:8], m.status.value) for m in assistants ]}"
    assert {m.id for m in assistants} == {first.id, winner_id}

    # Exactly-once terminal row: the winner completed with streamed content.
    winner = conv_service.get_message(db, winner_id)
    assert winner.status == MessageStatus.COMPLETED
    assert winner.content == "".join(f"w{i} " for i in range(10))
    assert conv_service.get_message(db, first.id).status == MessageStatus.COMPLETED

    # One run on the winner (adopted, not duplicated); versions gapless.
    from tollms.models.message_history import GenerationRun

    runs = list(
        db.execute(
            __import__("sqlalchemy").select(GenerationRun).where(GenerationRun.message_id == winner_id)
        ).scalars()
    )
    assert len(runs) == 1
    sibs = conv_service.message_siblings(db, winner_id, user_id)
    assert sorted(m.version_number for m in sibs) == [1, 2]
    tree = conv_service.conversation_tree(db, conv.id, user_id)
    assert tree["active_leaf_id"] == winner_id
