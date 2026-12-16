"""Money cell: hold lifecycle races + expiry transitions.

Covers FUN-BUD-002 / TC-SM3-01..05 at the S3 internal seam
(``api/budgets/internal.py`` + ``services/budgets/holds.py``):

* concurrent settle+settle -> exactly one transition, one event;
* concurrent settle+refund -> single terminal state, exactly one event;
* expired holds never settle (refund-wins; no double-spend);
* ``reconcile_expired`` closes only stale held rows;
* ``create_hold`` validation (bad scope / non-positive amount).
"""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from tollms.api.budgets.internal import (
    BudgetRefundIn,
    BudgetSettlementIn,
    refund_budget,
    settle_budget,
)
from tollms.core.exceptions import ValidationError
from tollms.models.budgets import BudgetHold
from tollms.models.outbox import OutboxEvent
from tollms.services.budgets import holds as hold_service


def _maker(db):
    return sessionmaker(bind=db.get_bind())


def _event_count(db, type: str) -> int:
    return int(db.scalar(select(func.count()).select_from(OutboxEvent)
                      .where(OutboxEvent.type == type)) or 0)


def _money_events(db) -> int:
    return _event_count(db, "hold.settled") + _event_count(db, "hold.refunded")


def test_create_hold_rejects_bad_scope_and_amount(db):
    with pytest.raises(ValidationError):
        hold_service.create_hold(db, scope_type="nope", scope_id=uuid.uuid4(),
                                 amount_usd=Decimal("1.00"))
        db.rollback()
    with pytest.raises(ValidationError):
        hold_service.create_hold(db, scope_type="user", scope_id=uuid.uuid4(),
                                 amount_usd=Decimal("0"))
    assert db.scalar(select(func.count()).select_from(BudgetHold)) == 0


def test_concurrent_settle_single_transition_single_event(db):
    hold = hold_service.create_hold(db, scope_type="user", scope_id=uuid.uuid4(),
                                    amount_usd=Decimal("1.00"))
    hold_id = hold.id
    maker = _maker(db)

    def _settle(rid: str):
        session = maker()
        try:
            return settle_budget(BudgetSettlementIn(
                hold_id=hold_id, tokens=10, actual_cost_usd="0.50",
                request_id=rid), session, x_request_id=rid)
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        out_a, out_b = list(pool.map(_settle, ("race-settle-a", "race-settle-b")))
    assert {out_a.status, out_b.status} == {"settled"}
    db.expire_all()
    assert db.get(BudgetHold, hold_id).status == "settled"
    # Exactly one transition -> exactly one money event, never two.
    assert _event_count(db, "hold.settled") == 1
    assert _money_events(db) == 1


def test_concurrent_settle_vs_refund_single_winner(db):
    hold = hold_service.create_hold(db, scope_type="user", scope_id=uuid.uuid4(),
                                    amount_usd=Decimal("2.00"))
    hold_id = hold.id
    maker = _maker(db)

    def _settle():
        session = maker()
        try:
            return settle_budget(BudgetSettlementIn(
                hold_id=hold_id, tokens=1, actual_cost_usd="0.01",
                request_id="race-s"), session, x_request_id="race-s")
        finally:
            session.close()

    def _refund():
        session = maker()
        try:
            return refund_budget(BudgetRefundIn(
                hold_id=hold_id, request_id="race-r", reason="cancel"), session,
                                 x_request_id="race-r")
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        future_settle = pool.submit(_settle)
        future_refund = pool.submit(_refund)
        out_s, out_r = future_settle.result(), future_refund.result()
    # Loser replays the winner's terminal row (never double-moves).
    assert out_s.status == out_r.status
    assert out_s.status in ("settled", "refunded")
    db.expire_all()
    assert db.get(BudgetHold, hold_id).status == out_s.status
    assert _money_events(db) == 1


def test_reconcile_expired_closes_only_stale_held(db):
    scope = uuid.uuid4()
    stale = hold_service.create_hold(db, scope_type="user", scope_id=scope,
                                     amount_usd=Decimal("1.00"), ttl_seconds=60)
    fresh = hold_service.create_hold(db, scope_type="user", scope_id=scope,
                                     amount_usd=Decimal("1.00"), ttl_seconds=3600)
    stale.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    assert hold_service.reconcile_expired(db) == 1
    db.expire_all()
    assert db.get(BudgetHold, stale.id).status == "expired"
    assert db.get(BudgetHold, fresh.id).status == "held"
    # Second sweep is a no-op (idempotent).
    assert hold_service.reconcile_expired(db) == 0


def test_settle_after_expiry_never_moves(db):
    # TC-SM3-05: expired rows are terminal; settle/refund replay, no event.
    hold = hold_service.create_hold(db, scope_type="user", scope_id=uuid.uuid4(),
                                    amount_usd=Decimal("1.00"), ttl_seconds=60)
    hold.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    assert hold_service.reconcile_expired(db) == 1
    out = settle_budget(BudgetSettlementIn(
        hold_id=hold.id, tokens=10, actual_cost_usd="0.50",
        request_id="expired-settle"), db, x_request_id="expired-settle")
    assert out.status == "expired"
    out2 = refund_budget(BudgetRefundIn(
        hold_id=hold.id, request_id="expired-refund", reason="timeout"), db,
                         x_request_id="expired-refund")
    assert out2.status == "expired"
    assert _money_events(db) == 0
