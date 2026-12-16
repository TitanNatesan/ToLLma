"""S1-06: ledger-append exactly-once + transactional durable outbox.

Phase 4/5 deleted the Valkey Streams relay (module + stream gone); the
outbox table remains the durable record staged in the caller's transaction.
Relay-publish behaviors are replaced by durable-append equivalents below.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import func, select

from tollms.api.budgets.internal import refund_budget, settle_budget
from tollms.api.budgets.internal import BudgetRefundIn, BudgetSettlementIn
from tollms.api.request_logs.internal import ledger_append
from tollms.models.api_key import ApiRequestLog
from tollms.models.conversation import Conversation
from tollms.models.message import Message, MessageStatus, Role
from tollms.models.outbox import OutboxEvent
from tollms.models.request_log import RequestLog
from tollms.core.exceptions import ValidationError
from tollms.services.budgets import holds as hold_service


def _outbox_count(db, type: str | None = None) -> int:
    stmt = select(func.count()).select_from(OutboxEvent)
    if type is not None:
        stmt = stmt.where(OutboxEvent.type == type)
    return int(db.scalar(stmt) or 0)


def test_double_append_api_log_single_row(db):
    rid = "s1-06-api-dedupe-1"
    deduped1, row1 = ledger_append(db, target="api_request_logs", request_id=rid, row={})
    assert deduped1 is False and row1
    deduped2, row2 = ledger_append(db, target="api_request_logs", request_id=rid, row={})
    assert deduped2 is True and row2 == row1
    assert db.scalar(select(func.count()).select_from(ApiRequestLog).where(ApiRequestLog.request_id == rid)) == 1
    # Canonical finalize stages usage.recorded + ledger.persisted; the
    # replay adopts, so exactly one of each (never two money events).
    assert _outbox_count(db, "ledger.persisted") == 1
    assert _outbox_count(db, "usage.recorded") == 1


def test_double_append_request_log_single_row_plus_money_once(db):
    conv = Conversation(title="outbox t")
    db.add(conv)
    db.flush()
    msg = Message(conversation_id=conv.id, role=Role.ASSISTANT, status=MessageStatus.RUNNING)
    db.add(msg)
    db.flush()
    db.commit()
    row = {
        "message_id": str(msg.id),
        "prompt_tokens": 10,
        "completion_tokens": 5,
        "total_tokens": 15,
        "input_cost": "0.000025",
        "output_cost": "0.000050",
        "total_cost": "0.000075",
        "status": "success",
    }
    rid = "s1-06-req-dedupe-1"
    deduped1, id1 = ledger_append(db, target="request_logs", request_id=rid, row=dict(row))
    assert deduped1 is False and id1
    deduped2, id2 = ledger_append(db, target="request_logs", request_id=rid, row=dict(row))
    assert deduped2 is True and id2 == id1
    assert db.scalar(select(func.count()).select_from(RequestLog).where(RequestLog.message_id == msg.id)) == 1
    # Exactly one money event despite two appends.
    assert _outbox_count(db, "usage.recorded") == 1
    assert _outbox_count(db, "ledger.persisted") == 1
    event = db.scalar(select(OutboxEvent).where(OutboxEvent.type == "usage.recorded"))
    assert event is not None and event.request_id == rid and event.published_at is None
    assert event.payload["tokens"]["total"] == 15
    assert event.payload["costs_usd"]["total"] == "0.000075"


def test_messages_target_retired(db):
    """Phase 3/4: ledger-append "messages" target was removed (canonical
    finalize owns message persistence). The shim rejects it (422) and no
    outbox event is staged by the rejected call."""
    conv = Conversation(title="outbox triplet")
    db.add(conv)
    db.flush()
    msg = Message(conversation_id=conv.id, role=Role.ASSISTANT, status=MessageStatus.RUNNING)
    db.add(msg)
    db.commit()
    with pytest.raises(ValidationError):
        ledger_append(db, target="messages", request_id="s1-06-triplet-1", row={
            "generation_id": str(msg.id),
            "conversation_id": str(conv.id),
            "status": "COMPLETED",
            "prompt_tokens": 3,
            "completion_tokens": 7,
        })
    db.rollback()
    assert _outbox_count(db, "ledger.persisted") == 0
    assert _outbox_count(db, "usage.recorded") == 0


def test_settle_refund_replay_single_transition(db):
    import uuid

    scope = uuid.uuid4()
    hold = hold_service.create_hold(
        db, scope_type="user", scope_id=scope, amount_usd=Decimal("1.00"))
    hold_id = hold.id
    rid = "s1-06-settle-1"
    out1 = settle_budget(BudgetSettlementIn(
        hold_id=hold_id, tokens=10, actual_cost_usd="0.50", request_id=rid), db, x_request_id=rid)
    assert out1.status == "settled"
    # Replay same key: same row, no double-move, no second event.
    out2 = settle_budget(BudgetSettlementIn(
        hold_id=hold_id, tokens=10, actual_cost_usd="0.50", request_id=rid), db, x_request_id=rid)
    assert out2.status == "settled" and out2.hold_id == hold_id
    # Cross-transition (refund-after-settle): returns current, never moves.
    out3 = refund_budget(BudgetRefundIn(hold_id=hold_id, request_id="s1-06-refund-1", reason="cancel"), db, x_request_id="s1-06-refund-1")
    assert out3.status == "settled"
    db.refresh(hold)
    assert hold.status == "settled"
    assert _outbox_count(db, "hold.settled") == 1
    assert _outbox_count(db, "hold.refunded") == 0


def test_refund_then_settle_no_double_move(db):
    import uuid

    hold = hold_service.create_hold(
        db, scope_type="user", scope_id=uuid.uuid4(), amount_usd=Decimal("2.00"))
    out1 = refund_budget(BudgetRefundIn(hold_id=hold.id, request_id="s1-06-r1", reason="fail"), db, x_request_id="s1-06-r1")
    assert out1.status == "refunded"
    out2 = settle_budget(BudgetSettlementIn(
        hold_id=hold.id, tokens=1, actual_cost_usd="0.01", request_id="s1-06-s1"), db, x_request_id="s1-06-s1")
    assert out2.status == "refunded"
    assert _outbox_count(db, "hold.refunded") == 1
    assert _outbox_count(db, "hold.settled") == 0


def test_relay_module_deleted_durable_events_remain(db):
    """Phase 4/5: no relay module and no Valkey stream publisher exist;
    staged events stay durable + unpublished in the outbox table."""
    import importlib.util

    assert importlib.util.find_spec("tollms.services.outbox.relay") is None
    ledger_append(db, target="api_request_logs", request_id="s1-06-relay-1", row={})
    ledger_append(db, target="api_request_logs", request_id="s1-06-relay-2", row={})
    rows = list(db.scalars(select(OutboxEvent)
                           .order_by(OutboxEvent.occurred_at, OutboxEvent.id)))
    # 2 appends x (usage.recorded + ledger.persisted), all durable/unpublished.
    assert len(rows) == 4
    assert all(r.published_at is None for r in rows)
    assert len({str(r.id) for r in rows}) == 4


def test_durable_events_survive_session_restart(db):
    ledger_append(db, target="api_request_logs", request_id="s1-06-restart-1", row={})
    db.expire_all()
    pending = db.scalars(select(OutboxEvent)
                         .where(OutboxEvent.published_at.is_(None))).all()
    assert len(pending) == 2  # usage.recorded + ledger.persisted, durable
    assert {r.type for r in pending} == {"usage.recorded", "ledger.persisted"}
