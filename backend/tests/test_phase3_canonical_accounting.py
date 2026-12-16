"""Phase 3 canonical accounting regressions (service + HTTP, isolated DB).

Pins the single financial authority: usage_ledger + durable holds in
PostgreSQL. Reserve (caps/pools/advisory locking/idempotency), finalize
(settle/refund/supersede, projections + outbox in the same transaction),
refund, snapshot, legacy shim endpoints, and read surfaces
(analytics/org-key spend/rollup). No mocks for DB correctness: real rows
in the isolated TEST DB; only the transport/cache-outage edges are faked.
"""

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from tollms.core.deps import get_db
from tollms.core.exceptions import (
    ConflictError,
    ErrorCode,
    ForbiddenError,
    NotFoundError,
    ServiceUnavailableError,
    TooManyRequestsError,
)
from tollms.models.accounting import UsageLedger
from tollms.models.api_key import ApiRequestLog
from tollms.models.budgets import BudgetEvent, BudgetHold, BudgetPool
from tollms.models.organization import Organization
from tollms.models.outbox import OutboxEvent
from tollms.models.request_log import RequestLog
from tollms.models.user import PlatformRole, User
from tollms.services import accounting as acct

TOKEN = "phase3-acct-test-token"


def _uid(user: dict) -> uuid.UUID:
    return uuid.UUID(user["id"])


def _make_key(db: Session, user_id: uuid.UUID, *, policy: dict | None = None, org_id=None):
    from tollms.api.keys import service as key_service
    from tollms.api.keys.schemas import ApiKeyCreate

    key, _raw = key_service.create_key(
        db, ApiKeyCreate(name=f"p3-{uuid.uuid4().hex[:8]}", policy=policy), user_id)
    if org_id is not None:
        key.org_id = org_id
        db.commit()
        db.refresh(key)
    return key


def _org(db: Session, root_id: uuid.UUID, *, max_spend: str | None = None) -> Organization:
    org = Organization(
        name=f"P3-{uuid.uuid4().hex[:6]}", slug=f"p3-{uuid.uuid4().hex[:10]}",
        root_user_id=root_id, max_spend=Decimal(max_spend) if max_spend else None)
    db.add(org)
    db.commit()
    db.refresh(org)
    return org


def _reserve(db: Session, rid: str, *, user_id=None, org_id=None, key_id=None,
             micros: int = 100_000, **kw):
    return acct.reserve(
        db, request_id=rid, source=kw.pop("source", "internal_chat"),
        user_id=user_id, organization_id=org_id, api_key_id=key_id,
        estimated_micros=micros, **kw)


def _finalize(db: Session, rid: str, *, hold_id=None, cost: str = "0.10",
              tokens: int = 100, status: str = "success", **kw):
    kw.setdefault("prompt_tokens", tokens // 2)
    kw.setdefault("completion_tokens", tokens - tokens // 2)
    kw.setdefault("total_tokens", tokens)
    return acct.finalize(
        db, request_id=rid, hold_id=hold_id, status=status,
        total_cost=Decimal(cost) if cost is not None else None,
        **kw)


def _ledger_row(db: Session, rid: str, **kw) -> UsageLedger:
    row = UsageLedger(request_id=rid, source=kw.pop("source", "public"),
                      status=kw.pop("status", "success"), **kw)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


# --- reserve -----------------------------------------------------------------


def test_reserve_success_hold_and_snapshot(db, user_factory) -> None:
    user = user_factory(f"p3-u1-{uuid.uuid4().hex[:6]}@tollma.ai")
    res = _reserve(db, "p3-res-1", user_id=_uid(user), micros=250_000)
    assert res.deduped is False and res.status == "held"
    hold = db.get(BudgetHold, res.hold_id)
    assert hold is not None and hold.status == "held"
    assert hold.amount_micros == 250_000
    assert hold.request_fingerprint  # deterministic payload fingerprint stored
    snap = acct.snapshot(db, scope_type="user", scope_id=_uid(user))
    assert snap.ledger_micros == 0
    assert snap.open_holds_micros == 250_000
    assert snap.spent_micros == 250_000


def test_reserve_idempotent_replay_same_payload(db, user_factory) -> None:
    user = user_factory(f"p3-u2-{uuid.uuid4().hex[:6]}@tollma.ai")
    first = _reserve(db, "p3-res-dup", user_id=_uid(user))
    second = _reserve(db, "p3-res-dup", user_id=_uid(user))
    assert second.deduped is True
    assert second.hold_id == first.hold_id
    assert db.scalar(select(func.count()).select_from(BudgetHold)
                     .where(BudgetHold.request_id == "p3-res-dup")) == 1


def test_reserve_conflicting_fingerprint_rejected(db, user_factory) -> None:
    user = user_factory(f"p3-u3-{uuid.uuid4().hex[:6]}@tollma.ai")
    _reserve(db, "p3-res-conflict", user_id=_uid(user), micros=100_000)
    with pytest.raises(ConflictError):
        _reserve(db, "p3-res-conflict", user_id=_uid(user), micros=200_000)


def test_reserve_key_budget_cap_exhaustion(db, user_factory) -> None:
    user = user_factory(f"p3-u4-{uuid.uuid4().hex[:6]}@tollma.ai")
    key = _make_key(db, _uid(user), policy={"max_budget_usd": Decimal("1.00")})
    _finalize(db, "p3-cap-seed", api_key_id=key.id, user_id=_uid(user), cost="0.60")
    with pytest.raises(ForbiddenError) as excinfo:
        _reserve(db, "p3-cap-denied", user_id=_uid(user), key_id=key.id, micros=500_000)
    assert excinfo.value.message == "budget"
    # Under the cap still reserves.
    ok = _reserve(db, "p3-cap-ok", user_id=_uid(user), key_id=key.id, micros=400_000)
    assert ok.status == "held"


def test_reserve_daily_and_monthly_caps(db, user_factory) -> None:
    user = user_factory(f"p3-u5-{uuid.uuid4().hex[:6]}@tollma.ai")
    key = _make_key(db, _uid(user), policy={
        "daily_spend_limit": Decimal("0.50"), "monthly_spend_limit": Decimal("5.00")})
    _finalize(db, "p3-daily-seed", api_key_id=key.id, user_id=_uid(user), cost="0.40")
    with pytest.raises(ForbiddenError) as excinfo:
        _reserve(db, "p3-daily-denied", user_id=_uid(user), key_id=key.id, micros=200_000)
    assert excinfo.value.message == "daily_spend"
    assert excinfo.value.retry_after and excinfo.value.retry_after > 0


def test_reserve_monthly_cap(db, user_factory) -> None:
    user = user_factory(f"p3-u6-{uuid.uuid4().hex[:6]}@tollma.ai")
    key = _make_key(db, _uid(user), policy={"monthly_spend_limit": Decimal("0.50")})
    _finalize(db, "p3-month-seed", api_key_id=key.id, user_id=_uid(user), cost="0.45")
    with pytest.raises(ForbiddenError) as excinfo:
        _reserve(db, "p3-month-denied", user_id=_uid(user), key_id=key.id, micros=100_000)
    assert excinfo.value.message == "monthly_spend"
    assert excinfo.value.retry_after and excinfo.value.retry_after > 0


def test_reserve_budget_reset_window(db, user_factory) -> None:
    user = user_factory(f"p3-u7-{uuid.uuid4().hex[:6]}@tollma.ai")
    old = datetime.now(timezone.utc) - timedelta(days=3)
    # No reset window: 3-day-old spend still counts.
    key_a = _make_key(db, _uid(user), policy={"max_budget_usd": Decimal("1.00")})
    _ledger_row(db, "p3-old-a", api_key_id=key_a.id, user_id=_uid(user),
                total_cost=Decimal("0.90"), total_tokens=10, created_at=old)
    with pytest.raises(ForbiddenError):
        _reserve(db, "p3-reset-a", user_id=_uid(user), key_id=key_a.id, micros=500_000)
    # Daily reset window: spend from a prior epoch day no longer counts.
    key_b = _make_key(db, _uid(user), policy={
        "max_budget_usd": Decimal("1.00"), "budget_reset_days": 1})
    _ledger_row(db, "p3-old-b", api_key_id=key_b.id, user_id=_uid(user),
                total_cost=Decimal("0.90"), total_tokens=10, created_at=old)
    ok = _reserve(db, "p3-reset-b", user_id=_uid(user), key_id=key_b.id, micros=500_000)
    assert ok.status == "held"


def test_reserve_org_cap(db, user_factory) -> None:
    user = user_factory(f"p3-u8-{uuid.uuid4().hex[:6]}@tollma.ai")
    org = _org(db, _uid(user), max_spend="1.00")
    key = _make_key(db, _uid(user), org_id=org.id)
    _finalize(db, "p3-org-seed", api_key_id=key.id, user_id=_uid(user),
              organization_id=org.id, cost="0.80")
    with pytest.raises(ForbiddenError) as excinfo:
        _reserve(db, "p3-org-denied", user_id=_uid(user), org_id=org.id,
                 key_id=key.id, micros=300_000)
    assert excinfo.value.message == "org_budget"
    snap = acct.snapshot(db, scope_type="org", scope_id=org.id)
    assert snap.ledger_micros == 800_000


def test_reserve_pool_enforcement_and_event(db, user_factory) -> None:
    user = user_factory(f"p3-u9-{uuid.uuid4().hex[:6]}@tollma.ai")
    uid = _uid(user)
    db.add(BudgetPool(scope_type="user", scope_id=uid, window="rolling",
                      limit_usd=Decimal("0.50"), notify_at_pct=80))
    db.commit()
    _reserve(db, "p3-pool-1", user_id=uid, micros=400_000)
    with pytest.raises(TooManyRequestsError):
        _reserve(db, "p3-pool-2", user_id=uid, micros=200_000)
    assert db.scalar(select(func.count()).select_from(BudgetEvent)
                     .where(BudgetEvent.kind == "threshold_exceeded")) == 1
    # Public-media source rides the same pool authority.
    with pytest.raises(TooManyRequestsError):
        _reserve(db, "p3-pool-media", user_id=uid, micros=200_000,
                 source="public_media")


def test_reserve_pool_calendar_window_ignores_old_spend(db, user_factory) -> None:
    user = user_factory(f"p3-u10-{uuid.uuid4().hex[:6]}@tollma.ai")
    uid = _uid(user)
    db.add(BudgetPool(scope_type="user", scope_id=uid, window="calendar_month",
                      limit_usd=Decimal("0.50"), notify_at_pct=80))
    db.commit()
    last_month = datetime.now(timezone.utc).replace(day=1) - timedelta(days=1)
    _ledger_row(db, "p3-pool-old", user_id=uid, total_cost=Decimal("0.40"),
                total_tokens=10, created_at=last_month)
    ok = _reserve(db, "p3-pool-cal-ok", user_id=uid, micros=200_000)
    assert ok.status == "held"


def test_concurrent_reservations_no_over_allocation(db, user_factory) -> None:
    user = user_factory(f"p3-u11-{uuid.uuid4().hex[:6]}@tollma.ai")
    uid = _uid(user)
    key = _make_key(db, uid, policy={"max_budget_usd": Decimal("1.00")})
    maker = sessionmaker(bind=db.get_bind())

    def _try(i: int) -> str:
        session = maker()
        try:
            acct.reserve(session, request_id=f"p3-conc-{i}", source="internal_chat",
                         user_id=uid, api_key_id=key.id, estimated_micros=400_000)
            return "held"
        except ForbiddenError:
            return "denied"
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(_try, range(8)))
    # 1.00 cap, 0.40 each: exactly two reservations fit (0.80), never more.
    assert outcomes.count("held") == 2, outcomes
    assert outcomes.count("denied") == 6
    db.expire_all()
    snap = acct.snapshot(db, scope_type="key", scope_id=key.id)
    assert snap.open_holds_micros == 800_000


# --- finalize / refund ---------------------------------------------------------


def test_finalize_success_settles_and_snapshot(db, user_factory) -> None:
    user = user_factory(f"p3-f1-{uuid.uuid4().hex[:6]}@tollma.ai")
    uid = _uid(user)
    res = _reserve(db, "p3-fin-1", user_id=uid, micros=500_000)
    fin = _finalize(db, "p3-fin-1", hold_id=res.hold_id, user_id=uid, cost="0.10")
    assert fin.deduped is False and fin.hold_status == "settled"
    assert fin.cost_micros == 100_000
    hold = db.get(BudgetHold, res.hold_id)
    assert hold.status == "settled"
    assert hold.actual_cost_micros == 100_000
    assert hold.actual_tokens == 100
    ledger = db.scalar(select(UsageLedger).where(UsageLedger.request_id == "p3-fin-1"))
    assert ledger is not None and ledger.hold_id == res.hold_id
    assert ledger.total_cost == Decimal("0.10")
    snap = acct.snapshot(db, scope_type="user", scope_id=uid)
    assert snap.ledger_micros == 100_000 and snap.open_holds_micros == 0


def test_finalize_projections_and_outbox_same_tx(db, user_factory) -> None:
    user = user_factory(f"p3-f2-{uuid.uuid4().hex[:6]}@tollma.ai")
    uid = _uid(user)
    res = _reserve(db, "p3-proj-1", user_id=uid)
    fin = _finalize(db, "p3-proj-1", hold_id=res.hold_id, user_id=uid,
                    source="public", projection="api_request_logs",
                    provider_label="openai", model_label="gpt-test",
                    endpoint="/v1/chat/completions")
    assert fin.projection_target == "api_request_logs"
    assert fin.projection_id
    api_row = db.scalar(select(ApiRequestLog)
                        .where(ApiRequestLog.request_id == "p3-proj-1"))
    assert api_row is not None and api_row.cost == Decimal("0.10")
    assert api_row.user_id == uid
    types = list(db.scalars(select(OutboxEvent.type).where(
        OutboxEvent.request_id == "p3-proj-1").order_by(OutboxEvent.occurred_at,
                                                         OutboxEvent.id)))
    # Same-tx staged set (insertion order within one timestamp is not
    # guaranteed; relay causal ordering is covered in test_money_outbox).
    assert sorted(types) == ["hold.settled", "ledger.persisted", "usage.recorded"]
    # Internal-chat projection lands in request_logs.
    res2 = _reserve(db, "p3-proj-2", user_id=uid)
    fin2 = _finalize(db, "p3-proj-2", hold_id=res2.hold_id, user_id=uid,
                     source="internal_chat", projection="request_logs",
                     prompt_tokens=5, completion_tokens=5, total_tokens=10)
    assert fin2.projection_target == "request_logs"
    assert db.scalar(select(RequestLog).where(
        RequestLog.message_id.is_(None)).order_by(RequestLog.created_at.desc())) is not None


def test_refund_zero_usage(db, user_factory) -> None:
    user = user_factory(f"p3-f3-{uuid.uuid4().hex[:6]}@tollma.ai")
    uid = _uid(user)
    res = _reserve(db, "p3-refund-1", user_id=uid)
    out = acct.refund(db, request_id="p3-refund-1", hold_id=res.hold_id, reason="cancel")
    assert out.hold_status == "refunded"
    assert db.get(BudgetHold, res.hold_id).status == "refunded"
    ledger = db.scalar(select(UsageLedger)
                       .where(UsageLedger.request_id == "p3-refund-1"))
    assert ledger.status == "cancelled" and ledger.total_cost == Decimal(0)
    snap = acct.snapshot(db, scope_type="user", scope_id=uid)
    assert snap.spent_micros == 0


def test_finalize_partial_cancelled_and_failed_usage_settle(db, user_factory) -> None:
    user = user_factory(f"p3-f4-{uuid.uuid4().hex[:6]}@tollma.ai")
    uid = _uid(user)
    cases = [
        ("p3-partial", "partial", "0.05", False),
        ("p3-cancelled-usage", "cancelled", "0.07", False),
        ("p3-failed-usage", "failed", "0.09", True),   # provider failure, usage reported
        ("p3-streaming", "success", "0.03", False),
    ]
    for rid, status, cost, streaming in cases:
        res = _reserve(db, rid, user_id=uid)
        fin = _finalize(db, rid, hold_id=res.hold_id, user_id=uid, status=status,
                        cost=cost, is_streaming=streaming)
        assert fin.hold_status == "settled", (rid, fin)
        ledger = db.scalar(select(UsageLedger)
                           .where(UsageLedger.request_id == rid))
        assert ledger.total_cost == Decimal(cost)
        assert bool(ledger.is_streaming) is streaming
    snap = acct.snapshot(db, scope_type="user", scope_id=uid)
    assert snap.ledger_micros == 50_000 + 70_000 + 90_000 + 30_000


def test_finalize_replay_dedupes_and_conflict_rejected(db, user_factory) -> None:
    user = user_factory(f"p3-f5-{uuid.uuid4().hex[:6]}@tollma.ai")
    uid = _uid(user)
    res = _reserve(db, "p3-replay-1", user_id=uid)
    first = _finalize(db, "p3-replay-1", hold_id=res.hold_id, user_id=uid, cost="0.10")
    again = _finalize(db, "p3-replay-1", hold_id=res.hold_id, user_id=uid, cost="0.10")
    assert again.deduped is True and again.ledger_id == first.ledger_id
    assert db.scalar(select(func.count()).select_from(UsageLedger)
                     .where(UsageLedger.request_id == "p3-replay-1")) == 1
    with pytest.raises(ConflictError):
        _finalize(db, "p3-replay-1", hold_id=res.hold_id, user_id=uid, cost="0.99")


def test_refund_after_settle_never_touches(db, user_factory) -> None:
    user = user_factory(f"p3-f6-{uuid.uuid4().hex[:6]}@tollma.ai")
    uid = _uid(user)
    res = _reserve(db, "p3-rfs-1", user_id=uid)
    _finalize(db, "p3-rfs-1", hold_id=res.hold_id, user_id=uid, cost="0.10")
    out = acct.refund(db, request_id="p3-rfs-1", hold_id=res.hold_id, reason="fail")
    assert out.deduped is True and out.hold_status == "settled"
    ledger = db.scalar(select(UsageLedger)
                       .where(UsageLedger.request_id == "p3-rfs-1"))
    assert ledger.total_cost == Decimal("0.10") and ledger.status == "success"
    assert db.get(BudgetHold, res.hold_id).status == "settled"


def test_billable_finalize_supersedes_zero_refund(db, user_factory) -> None:
    user = user_factory(f"p3-f7-{uuid.uuid4().hex[:6]}@tollma.ai")
    uid = _uid(user)
    res = _reserve(db, "p3-supersede-1", user_id=uid)
    acct.refund(db, request_id="p3-supersede-1", hold_id=res.hold_id, reason="cancel")
    fin = _finalize(db, "p3-supersede-1", hold_id=res.hold_id, user_id=uid, cost="0.12")
    assert fin.hold_status == "settled"
    rows = list(db.scalars(select(UsageLedger)
                           .where(UsageLedger.request_id == "p3-supersede-1")))
    assert len(rows) == 1 and rows[0].total_cost == Decimal("0.12")
    # Unpublished zero-refund money events were replaced, not duplicated.
    usage_events = db.scalar(select(func.count()).select_from(OutboxEvent).where(
        OutboxEvent.request_id == "p3-supersede-1", OutboxEvent.type == "usage.recorded"))
    assert usage_events == 1
    snap = acct.snapshot(db, scope_type="user", scope_id=uid)
    assert snap.ledger_micros == 120_000  # billed once, never double


def test_unknown_pricing_null_cost_never_fabricated(db, user_factory) -> None:
    user = user_factory(f"p3-f8-{uuid.uuid4().hex[:6]}@tollma.ai")
    uid = _uid(user)
    res = _reserve(db, "p3-nullcost-1", user_id=uid)
    fin = acct.finalize(
        db, request_id="p3-nullcost-1", hold_id=res.hold_id, status="success",
        user_id=uid, prompt_tokens=10, completion_tokens=5, total_tokens=15,
        total_cost=None)
    assert fin.cost_micros is None and fin.hold_status == "settled"
    ledger = db.scalar(select(UsageLedger)
                       .where(UsageLedger.request_id == "p3-nullcost-1"))
    assert ledger.total_cost is None  # NULL = unknown, never zero-fabricated
    snap = acct.snapshot(db, scope_type="user", scope_id=uid)
    assert snap.ledger_micros == 0 and snap.request_count == 1


def test_corrupt_ledger_rows_do_not_break_snapshot(db, user_factory) -> None:
    user = user_factory(f"p3-f9-{uuid.uuid4().hex[:6]}@tollma.ai")
    uid = _uid(user)
    # Corrupt/legacy-shaped rows: NULL cost + NULL tokens alongside real spend.
    _ledger_row(db, "p3-corrupt-1", user_id=uid, total_cost=None, total_tokens=None)
    _finalize(db, "p3-corrupt-good", user_id=uid, cost="0.25")
    snap = acct.snapshot(db, scope_type="user", scope_id=uid)
    assert snap.ledger_micros == 250_000
    assert snap.request_count == 2


def test_finalize_binding_errors(db, user_factory) -> None:
    user = user_factory(f"p3-f10-{uuid.uuid4().hex[:6]}@tollma.ai")
    uid = _uid(user)
    with pytest.raises(NotFoundError):
        _finalize(db, "p3-bind-x", hold_id=uuid.uuid4(), user_id=uid)
    res = _reserve(db, "p3-bind-1", user_id=uid)
    with pytest.raises(ConflictError):
        _finalize(db, "p3-bind-other", hold_id=res.hold_id, user_id=uid)


def test_concurrent_finalize_single_ledger_row(db, user_factory) -> None:
    user = user_factory(f"p3-f11-{uuid.uuid4().hex[:6]}@tollma.ai")
    uid = _uid(user)
    res = _reserve(db, "p3-conc-fin", user_id=uid)
    maker = sessionmaker(bind=db.get_bind())

    def _fin() -> bool:
        session = maker()
        try:
            out = acct.finalize(
                session, request_id="p3-conc-fin", hold_id=res.hold_id,
                status="success", user_id=uid, prompt_tokens=50,
                completion_tokens=50, total_tokens=100,
                total_cost=Decimal("0.10"))
            return out.deduped
        finally:
            session.close()

    with ThreadPoolExecutor(max_workers=4) as pool:
        deduped = list(pool.map(lambda _: _fin(), range(4)))
    assert deduped.count(False) == 1  # exactly one writer, three replays
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(UsageLedger)
                     .where(UsageLedger.request_id == "p3-conc-fin")) == 1
    assert db.get(BudgetHold, res.hold_id).status == "settled"


def test_db_failure_fails_closed(db) -> None:
    bad_engine = None
    import sqlalchemy as _sa

    bad_engine = _sa.create_engine(
        "postgresql+psycopg://postgres:x@127.0.0.1:5999/tollms_nope")
    bad = sessionmaker(bind=bad_engine)()
    try:
        with pytest.raises(ServiceUnavailableError) as excinfo:
            acct.reserve(bad, request_id="p3-dbdown", source="internal_chat",
                         user_id=uuid.uuid4(), estimated_micros=1000)
        assert excinfo.value.code == ErrorCode.DATABASE_ERROR
    finally:
        bad.close()
        bad_engine.dispose()


def test_valkey_cache_failure_does_not_corrupt(db, user_factory, monkeypatch) -> None:
    """Derived-cache invalidation is best-effort: Valkey down never blocks
    or rolls back canonical DB money movement."""
    import tollms.services.cache.manager as cache_manager

    def _boom(*a, **k):
        raise RuntimeError("valkey down")

    monkeypatch.setattr(cache_manager, "cache_invalidate_sync", _boom)
    user = user_factory(f"p3-f12-{uuid.uuid4().hex[:6]}@tollma.ai")
    uid = _uid(user)
    res = _reserve(db, "p3-cache-down", user_id=uid)
    fin = _finalize(db, "p3-cache-down", hold_id=res.hold_id, user_id=uid, cost="0.10")
    assert fin.hold_status == "settled"
    assert db.get(BudgetHold, res.hold_id).status == "settled"
    snap = acct.snapshot(db, scope_type="user", scope_id=uid)
    assert snap.ledger_micros == 100_000


# --- HTTP canonical endpoints + legacy shims ------------------------------------


@pytest.fixture()
def acct_client(db: Session, monkeypatch: pytest.MonkeyPatch):
    from tollms.api.accounting.router import internal_router as acct_router
    from tollms.api.budgets.internal import internal_router as budgets_router
    from tollms.core.exceptions import register_handlers

    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TOKEN)
    app = FastAPI()
    register_handlers(app)
    app.include_router(acct_router)
    app.include_router(budgets_router)

    def _override():
        yield db

    app.dependency_overrides[get_db] = _override
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()


def _h():
    # Phase 4/5: exact identity allowlist on internal routes.
    return {"Authorization": f"Bearer {TOKEN}", "X-Service-Name": "gateway"}


def test_http_canonical_lifecycle_and_legacy_shims(acct_client, db, user_factory) -> None:
    user = user_factory(f"p3-http-{uuid.uuid4().hex[:6]}@tollma.ai")
    uid = str(_uid(user))
    r = acct_client.post("/internal/v1/accounting/reserve", json={
        "request_id": "p3-http-1", "source": "internal_chat", "user_id": uid,
        "estimated_micros": 500_000}, headers=_h())
    assert r.status_code == 201, r.text
    hold_id = r.json()["hold_id"]
    assert r.json()["status"] == "held"

    r = acct_client.post("/internal/v1/accounting/finalize", json={
        "request_id": "p3-http-1", "hold_id": hold_id, "status": "success",
        "prompt_tokens": 40, "completion_tokens": 60, "total_tokens": 100,
        "total_cost_usd": "0.10"}, headers=_h())
    assert r.status_code == 200, r.text
    assert r.json()["hold_status"] == "settled"
    assert r.json()["cost_micros"] == 100_000

    r = acct_client.post("/internal/v1/accounting/snapshot", json={
        "scope_type": "user", "scope_id": uid}, headers=_h())
    assert r.status_code == 200, r.text
    assert r.json()["ledger_micros"] == 100_000
    assert r.json()["request_count"] == 1

    # Legacy shim shapes still served over the canonical engine.
    r = acct_client.post("/internal/v1/budget-reserve", json={
        "scope_type": "user", "scope_id": uid, "amount_micros": 200_000,
        "request_id": "p3-legacy-1"}, headers=_h())
    assert r.status_code == 201, r.text
    legacy_hold = r.json()["hold_id"]
    # Legacy adopt semantics: same request_id returns the existing hold.
    r2 = acct_client.post("/internal/v1/budget-reserve", json={
        "scope_type": "user", "scope_id": uid, "amount_micros": 999_999,
        "request_id": "p3-legacy-1"}, headers=_h())
    assert r2.status_code == 201 and r2.json()["hold_id"] == legacy_hold

    r = acct_client.get("/internal/v1/spend-snapshot",
                        params={"scope_type": "user", "scope_id": uid}, headers=_h())
    assert r.status_code == 200, r.text
    # 0.10 settled ledger + 0.20 open legacy hold.
    assert r.json()["ledger_micros"] == 100_000
    assert r.json()["open_holds_micros"] == 200_000
    assert r.json()["spent_micros"] == 300_000

    r = acct_client.post("/internal/v1/budget-settle", json={
        "hold_id": legacy_hold, "tokens": 10, "actual_cost_usd": "0.05",
        "request_id": "p3-legacy-settle-1"}, headers=_h())
    assert r.status_code == 200 and r.json()["status"] == "settled", r.text

    r = acct_client.post("/internal/v1/budget-refund", json={
        "hold_id": legacy_hold, "request_id": "p3-legacy-refund-1",
        "reason": "cancel"}, headers=_h())
    assert r.status_code == 200 and r.json()["status"] == "settled"  # never un-settles


def test_http_canonical_auth_gate(acct_client) -> None:
    assert acct_client.post("/internal/v1/accounting/snapshot", json={
        "scope_type": "user", "scope_id": str(uuid.uuid4())}).status_code == 401


# --- read surfaces ---------------------------------------------------------------


def test_analytics_and_admin_read_canonical_ledger(client, db, user_factory, provider_factory, model_factory) -> None:
    user = user_factory(f"p3-read-{uuid.uuid4().hex[:6]}@tollma.ai")
    uid = _uid(user)
    key = _make_key(db, uid)
    provider = provider_factory("P3 Read Provider")
    model = model_factory(provider["id"], model_id="p3-read-model")
    _finalize(db, "p3-read-1", api_key_id=key.id, user_id=uid,
              provider_id=uuid.UUID(provider["id"]), model_id=uuid.UUID(model["id"]),
              provider_label="openai", model_label="p3-read-model",
              endpoint="/v1/chat/completions", source="public", cost="0.30")

    detail = client.get(f"/api/analytics/api-keys/{key.id}",
                        params={"preset": "7d", "timezone": "UTC"})
    assert detail.status_code == 200, detail.text
    assert detail.json()["requests"]["total"] == 1
    assert Decimal(str(detail.json()["cost"]["total"])) == Decimal("0.30")

    # usage_daily rollup rebuilds from the canonical ledger.
    from tollms.services.admin.rollup import rebuild_day

    day = datetime.now(timezone.utc).date()
    rebuild_day(db, day)
    db.commit()
    from tollms.models.usage_aggregate import UsageDailyAggregate

    agg = db.scalar(select(UsageDailyAggregate).where(
        UsageDailyAggregate.user_id == uid,
        UsageDailyAggregate.model_id == uuid.UUID(model["id"])))
    assert agg is not None and agg.requests == 1
    assert agg.total_cost == Decimal("0.30")

    # Admin usage totals reflect the same canonical row.
    me = db.get(User, uid)
    me.platform_role = PlatformRole.PLATFORM_ADMIN
    db.commit()
    r = client.get("/api/admin/usage", params={"preset": "last_7d", "timezone": "UTC"})
    assert r.status_code == 200, r.text
    assert r.json()["requests"] >= 1
    assert Decimal(str(r.json()["total_cost"])) >= Decimal("0.30")
