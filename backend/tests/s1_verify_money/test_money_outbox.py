"""Money cell: outbox relay properties + money-event exactly-once.

Covers INT-SVC-004 / TC-SVC-004-01 at ``services/outbox/*``:

* relay publishes in causal order (``occurred_at``, ``id``);
* a poison row never blocks later rows and is never lost (retried next pass);
* concurrent money-type double-append adopts a single row (partial-UQ
  savepoint path as well as the pre-check path);
* ``relay_forever`` publishes then stops on ``stop_after``;
* ``append_best_effort`` never raises (returns 0 on failure).
"""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

import fakeredis
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from tollms.api.budgets.internal import refund_budget, settle_budget
from tollms.api.budgets.internal import BudgetRefundIn, BudgetSettlementIn
from tollms.api.request_logs.internal import ledger_append
from tollms.models.outbox import OutboxEvent
from tollms.services.budgets import holds as hold_service
from tollms.services.outbox import append as outbox_append
from tollms.services.outbox.relay import STREAM, relay_batch, relay_forever


def _unpublished(db) -> list:
    return db.scalars(select(OutboxEvent)
                      .where(OutboxEvent.published_at.is_(None))).all()


def test_relay_publishes_in_causal_order(db):
    client = fakeredis.FakeRedis(decode_responses=True)
    for i in range(3):
        ledger_append(db, target="api_request_logs",
                      request_id=f"money-order-{i}", row={})
    rows_before = db.scalars(select(OutboxEvent)
                             .order_by(OutboxEvent.occurred_at, OutboxEvent.id)).all()
    assert relay_batch(db, client) == 3
    assert _unpublished(db) == []
    streamed = [fields["event_id"] for _, entries in client.xread({STREAM: "0"})
                for _, fields in entries]
    assert streamed == [str(row.id) for row in rows_before]


def test_poison_row_never_blocks_or_loses(db):
    ledger_append(db, target="api_request_logs",
                  request_id="money-poison-1", row={})
    ledger_append(db, target="api_request_logs",
                  request_id="money-poison-2", row={})
    calls = {"n": 0}

    class _Flaky:
        def xadd(self, *args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                raise ConnectionError("poison row")
            return b"ok"

    assert relay_batch(db, _Flaky()) == 1  # healthy row delivered past the poison
    pending = _unpublished(db)
    assert len(pending) == 1
    assert pending[0].request_id == "money-poison-1"
    # Next pass retries the survivor: relay never loses rows silently.
    assert relay_batch(db, fakeredis.FakeRedis(decode_responses=True)) == 1
    assert _unpublished(db) == []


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


def test_relay_forever_publishes_then_stops(db):
    ledger_append(db, target="api_request_logs",
                  request_id="money-forever-1", row={})
    client = fakeredis.FakeRedis(decode_responses=True)
    maker = sessionmaker(bind=db.get_bind())
    total = relay_forever(lambda: maker(), lambda: client,
                          batch=100, idle_seconds=0.01,
                          backoff_seconds=0.5, stop_after=2)
    assert total == 1
    assert _unpublished(db) == []
    assert client.xlen(STREAM) == 1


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
        request_id="money-evt-1"), db)
    assert out1.status == "settled"
    out2 = settle_budget(BudgetSettlementIn(
        hold_id=hold.id, tokens=5, actual_cost_usd="0.10",
        request_id="money-evt-2"), db)
    assert out2.status == "settled"
    settled = db.scalar(select(func.count()).select_from(OutboxEvent).where(
        OutboxEvent.type == "hold.settled"))
    assert settled == 1
    refunded = db.scalar(select(func.count()).select_from(OutboxEvent).where(
        OutboxEvent.type == "hold.refunded"))
    assert refunded == 0
    # Cross-transition after settle: refund replays, still no second event.
    out3 = refund_budget(BudgetRefundIn(
        hold_id=hold.id, request_id="money-evt-3", reason="fail"), db)
    assert out3.status == "settled"
    assert db.scalar(select(func.count()).select_from(OutboxEvent).where(
        OutboxEvent.type == "hold.refunded")) == 0
