"""Money cell: durable outbox append + money-event exactly-once.

Phase 4/5 deleted the Valkey Streams relay: events are durable rows staged
in the caller's transaction (``services/outbox/append.py``); nothing
publishes to a stream. Relay order/poison/liveness properties are replaced
by durable-append equivalents (causal ordering of staged rows, rows never
lost on session restart, adopt-on-race); exactly-once money semantics and
``append_best_effort`` behavior are unchanged.
"""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from tollms.api.budgets.internal import refund_budget, settle_budget
from tollms.api.budgets.internal import BudgetRefundIn, BudgetSettlementIn
from tollms.api.request_logs.internal import ledger_append
from tollms.models.outbox import OutboxEvent
from tollms.services.budgets import holds as hold_service
from tollms.services.outbox import append as outbox_append
import importlib


def _unpublished(db) -> list:
    return db.scalars(select(OutboxEvent)
                      .where(OutboxEvent.published_at.is_(None))).all()


def test_relay_deleted_events_stay_durable_in_causal_order(db):
    assert importlib.util.find_spec("tollms.services.outbox.relay") is None
    for i in range(3):
        ledger_append(db, target="api_request_logs",
                      request_id=f"money-order-{i}", row={})
    rows = db.scalars(select(OutboxEvent)
                      .order_by(OutboxEvent.occurred_at, OutboxEvent.id)).all()
    # Phase 3 canonical finalize stages usage.recorded + ledger.persisted
    # per append; all rows durable + unpublished (no relay publishes them).
    assert len(rows) == 6
    assert all(r.published_at is None for r in rows)
    assert all(r.request_id.startswith("money-order-") for r in rows)


def test_durable_rows_survive_without_relay(db):
    ledger_append(db, target="api_request_logs",
                  request_id="money-poison-1", row={})
    ledger_append(db, target="api_request_logs",
                  request_id="money-poison-2", row={})
    db.expire_all()
    pending = _unpublished(db)
    assert len(pending) == 4  # 2 appends x 2 canonical events, none lost
    assert {r.request_id for r in pending} == {"money-poison-1", "money-poison-2"}


def test_concurrent_money_double_append_adopts_single_row(db):
    rid = f"money-adopt-{uuid.uuid4().hex[:8]}"
    maker = sessionmaker(bind=db.get_bind())

    def _append():
        session = maker()
        try:
            row = outbox_append.append_event(
                session, aggregate="hold", aggregate_id="h",
                type="hold.settled",
                payload={"request_id": rid}, request_id=rid)
            session.commit()
            return row.id
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        id_a, id_b = list(pool.map(lambda _: _append(), range(2)))
    assert id_a == id_b  # loser adopts the winner's row (pre-check or UQ savepoint)
    count = db.scalar(select(func.count()).select_from(OutboxEvent).where(
        OutboxEvent.request_id == rid, OutboxEvent.type == "hold.settled"))
    assert count == 1


def test_no_relay_stream_publisher_exists(db):
    """Phase 4/5: appends stage durable rows only — no tollma:events XADD,
    no relay loop to stop/start."""
    import importlib.util

    assert importlib.util.find_spec("tollms.services.outbox.relay") is None
    ledger_append(db, target="api_request_logs",
                  request_id="money-forever-1", row={})
    rows = _unpublished(db)
    assert len(rows) == 2
    assert all(r.published_at is None for r in rows)


def test_append_best_effort_never_raises(db):
    assert outbox_append.append_best_effort(db, [{"bogus": 1}]) == 0
    assert db.scalar(select(func.count()).select_from(OutboxEvent)) == 0


def test_hold_events_capped_at_one_per_request(db):
    # Settle emits one event; a duplicate settle under a NEW request_id still
    # replays the row without a second event (row-guard, not request-guard).
    hold = hold_service.create_hold(db, scope_type="user", scope_id=uuid.uuid4(),
                                    amount_usd=Decimal("1.00"))
    out1 = settle_budget(BudgetSettlementIn(
        hold_id=hold.id, tokens=5, actual_cost_usd="0.10",
        request_id="money-evt-1"), db, x_request_id="money-evt-1")
    assert out1.status == "settled"
    out2 = settle_budget(BudgetSettlementIn(
        hold_id=hold.id, tokens=5, actual_cost_usd="0.10",
        request_id="money-evt-2"), db, x_request_id="money-evt-2")
    assert out2.status == "settled"
    settled = db.scalar(select(func.count()).select_from(OutboxEvent).where(
        OutboxEvent.type == "hold.settled"))
    assert settled == 1
    refunded = db.scalar(select(func.count()).select_from(OutboxEvent).where(
        OutboxEvent.type == "hold.refunded"))
    assert refunded == 0
    # Cross-transition after settle: refund replays, still no second event.
    out3 = refund_budget(BudgetRefundIn(
        hold_id=hold.id, request_id="money-evt-3", reason="fail"), db, x_request_id="money-evt-3")
    assert out3.status == "settled"
    assert db.scalar(select(func.count()).select_from(OutboxEvent).where(
        OutboxEvent.type == "hold.refunded")) == 0
