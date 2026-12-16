"""DB-05 transaction gaps: reserve idempotency + settle/refund single-txn outbox + run_chat single commit.

Source shapes (read-only; never edited by this suite):
- backend/src/tollms/services/budgets/holds.py:36-96 (reserve adopt: pre-check + partial-UQ savepoint)
- backend/src/tollms/services/budgets/holds.py:164-239 (settle/refund single-txn outbox staging)
- backend/src/tollms/api/budgets/internal.py:121-135 (reserve endpoint), :188-239 (settle/refund + fallback)
- backend/src/tollms/api/gateway/service.py:1312-1409 (run_chat single-commit block; commit at :1400)
- backend/alembic/versions/db05_budget_hold_request_id.py (partial UQ shape; validated by db separately)

Isolated TEST DB only via the conftest `db` fixture (Base.metadata.create_all
carries the request_id column + partial UQ; hard-cleaned between tests).
Graphify stale; grep only.
"""

import asyncio
import uuid
from decimal import Decimal

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tollms.api.conversations.service import list_messages
from tollms.api.gateway.schemas import ChatRequest
from tollms.api.gateway.service import run_chat
from tollms.models.budgets import BudgetHold
from tollms.models.message_history import GenerationRun
from tollms.models.outbox import OutboxEvent
from tollms.models.request_log import RequestLog
from tollms.services.budgets import holds as holds_engine

SSE_BODY = (
    'data: {"choices": [{"delta": {"content": "Hello"}}]}\n\n'
    'data: {"choices": [{"delta": {"content": " world"}}]}\n\n'
    'data: {"choices": [{"delta": {}}], "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}\n\n'
    "data: [DONE]\n\n"
)


def _transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/chat/completions"
        return httpx.Response(200, content=SSE_BODY.encode(), headers={"content-type": "text/event-stream"})

    return httpx.MockTransport(handler)


def _outbox_count(db: Session, request_id: str, type: str) -> int:
    return db.scalar(
        select(func.count())
        .select_from(OutboxEvent)
        .where(OutboxEvent.request_id == request_id, OutboxEvent.type == type)
    ) or 0


def _hold_count(db: Session, request_id: str) -> int:
    return db.scalar(
        select(func.count())
        .select_from(BudgetHold)
        .where(BudgetHold.request_id == request_id)
    ) or 0


def test_reserve_duplicate_request_id_adopts(db: Session) -> None:
    # Phase 3 canonical semantics: a true retry (same request_id AND same
    # payload fingerprint) dedupes/adopts; a different payload conflicts
    # (covered in phase3 accounting tests). Same scope here = true retry.
    rid = f"db05-{uuid.uuid4().hex}"
    scope_id = uuid.uuid4()
    first = holds_engine.create_hold(
        db, scope_type="user", scope_id=scope_id,
        amount_usd=Decimal("1.00"), request_id=rid,
    )
    second = holds_engine.create_hold(
        db, scope_type="user", scope_id=scope_id,
        amount_usd=Decimal("1.00"), request_id=rid,
    )
    assert second.id == first.id
    assert _hold_count(db, rid) == 1


def test_reserve_different_request_ids_mint_separately(db: Session) -> None:
    first = holds_engine.create_hold(
        db, scope_type="user", scope_id=uuid.uuid4(),
        amount_usd=Decimal("1.00"), request_id=f"db05-{uuid.uuid4().hex}",
    )
    second = holds_engine.create_hold(
        db, scope_type="user", scope_id=uuid.uuid4(),
        amount_usd=Decimal("1.00"), request_id=f"db05-{uuid.uuid4().hex}",
    )
    assert second.id != first.id
    assert db.get(BudgetHold, first.id) is not None
    assert db.get(BudgetHold, second.id) is not None


def test_settle_flips_and_emits_hold_settled_in_one_commit(db: Session) -> None:
    hold = holds_engine.create_hold(
        db, scope_type="user", scope_id=uuid.uuid4(),
        amount_usd=Decimal("1.00"), request_id=f"db05-{uuid.uuid4().hex}",
    )
    settle_rid = f"db05-settle-{uuid.uuid4().hex}"
    settled = holds_engine.settle_hold(
        db, hold.id, tokens=5, actual_cost=Decimal("0.000075"), request_id=settle_rid,
    )
    assert settled is not None and settled.status == "settled"
    # Primary in-commit staging: the event row is durable with no further commit.
    assert _outbox_count(db, settle_rid, "hold.settled") == 1


def test_refund_flips_and_emits_hold_refunded_in_one_commit(db: Session) -> None:
    hold = holds_engine.create_hold(
        db, scope_type="user", scope_id=uuid.uuid4(),
        amount_usd=Decimal("1.00"), request_id=f"db05-{uuid.uuid4().hex}",
    )
    refund_rid = f"db05-refund-{uuid.uuid4().hex}"
    refunded = holds_engine.refund_hold(
        db, hold.id, request_id=refund_rid, reason="cancel",
    )
    assert refunded is not None and refunded.status == "refunded"
    assert _outbox_count(db, refund_rid, "hold.refunded") == 1


def test_double_settle_idempotent_no_second_event(db: Session) -> None:
    hold = holds_engine.create_hold(
        db, scope_type="user", scope_id=uuid.uuid4(),
        amount_usd=Decimal("1.00"), request_id=f"db05-{uuid.uuid4().hex}",
    )
    settle_rid = f"db05-settle-{uuid.uuid4().hex}"
    first = holds_engine.settle_hold(
        db, hold.id, tokens=5, actual_cost=Decimal("0.000075"), request_id=settle_rid,
    )
    second = holds_engine.settle_hold(
        db, hold.id, tokens=5, actual_cost=Decimal("0.000075"), request_id=settle_rid,
    )
    assert first is not None and second is not None
    assert second.id == first.id and second.status == "settled"
    assert _outbox_count(db, settle_rid, "hold.settled") == 1


def test_double_refund_idempotent_no_second_event(db: Session) -> None:
    hold = holds_engine.create_hold(
        db, scope_type="user", scope_id=uuid.uuid4(),
        amount_usd=Decimal("1.00"), request_id=f"db05-{uuid.uuid4().hex}",
    )
    refund_rid = f"db05-refund-{uuid.uuid4().hex}"
    first = holds_engine.refund_hold(db, hold.id, request_id=refund_rid, reason="fail")
    second = holds_engine.refund_hold(db, hold.id, request_id=refund_rid, reason="fail")
    assert first is not None and second is not None
    assert second.id == first.id and second.status == "refunded"
    assert _outbox_count(db, refund_rid, "hold.refunded") == 1


def test_run_chat_happy_path_persists_messages_run_request_log(
    db: Session, provider_factory, model_factory
) -> None:
    p = provider_factory("Mock")
    m = model_factory(p["id"])
    req = ChatRequest(
        provider_id=uuid.UUID(p["id"]), model_id=uuid.UUID(m["id"]), message="hi",
    )
    result = asyncio.run(run_chat(db, req, _transport()))
    assert result.content == "Hello world"

    messages = list_messages(db, result.conversation_id)
    assert [msg.role.value for msg in messages] == ["user", "assistant"]

    runs = db.scalars(
        select(GenerationRun).where(GenerationRun.message_id == messages[1].id)
    ).all()
    assert len(runs) == 1
    assert runs[0].is_active is True

    logs = db.scalars(
        select(RequestLog).where(RequestLog.conversation_id == result.conversation_id)
    ).all()
    assert len(logs) == 1
    assert logs[0].status == "success"
