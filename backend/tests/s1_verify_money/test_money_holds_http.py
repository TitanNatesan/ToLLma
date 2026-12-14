"""Money cell: HTTP-level budget-hold seam (W2-04 GAP-1/2/3).

Covers the internal HTTP cut over ``api/budgets/internal.py`` at the S3 seam
(``services/budgets/holds.py`` engine):

* GAP-1 — POST /internal/v1/budget-reserve (201 + row), /budget-settle and
  /budget-refund (200 + outbox rows). No HTTP coverage existed before
  (service-level only: ``test_money_holds_race.py``, ``test_money_outbox.py``).
* GAP-2 — settle/refund ``append_best_effort`` fallback branch
  (``internal.py:216-224`` / ``255-261``): the primary ``settle_hold`` commit
  already stages the event; the fallback adopts it. Forced here by stubbing
  the primary to skip its event so the fallback must emit the single row.
* GAP-3 — engine-unavailable on the hold seam maps to 503 DATABASE_ERROR
  with no partial state (failover polarity: ``test_failover_polarity.py:87-158``;
  mocked ``ServiceUnavailableError`` only — a real ``OperationalError``
  socket-kill still 500s via ``_unhandled``; no wrapper in ``internal.py``/``holds.py``).

Baseline (pre-existing hold-suite files, isolated TEST DB via ``tests/conftest.py:56-67``):
``test_money_decimal.py``, ``test_money_holds_race.py``,
``test_money_outbox.py``, ``test_money_reconcile.py``.

Auth pattern mirrors ``tests/boundary/test_s3_internal.py:30-38`` and
``tests/s1_verify_contracts/conftest.py:31-47`` (bare app + ``get_db``
override + ``register_handlers`` so 404/422/503 envelopes match prod).
Test-only token, never a secret.
"""

from __future__ import annotations

import uuid
from unittest import mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tollms.api.budgets.internal import internal_router as budgets_router
from tollms.core.deps import get_db
from tollms.core.exceptions import ErrorCode, ServiceUnavailableError, register_handlers
from tollms.models.budgets import BudgetHold
from tollms.models.outbox import OutboxEvent

TEST_TOKEN = "w204b-holds-http-token"


def _auth(headers: dict | None = None) -> dict:
    base = dict(headers or {})
    base.setdefault("Authorization", f"Bearer {TEST_TOKEN}")
    return base


@pytest.fixture()
def hclient(db: Session, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """Bare app with the budgets internal router only (same object prod serves)."""
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TEST_TOKEN)
    app = FastAPI()
    register_handlers(app)
    app.include_router(budgets_router)

    def _override():
        yield db

    app.dependency_overrides[get_db] = _override
    try:
        with TestClient(app) as client:
            yield client
    finally:
        app.dependency_overrides.clear()


# Absolute counts below are safe: conftest hard-deletes every table between
# tests (``tests/conftest.py:64-67``), so each test starts from an empty hold/outbox baseline.
def _hold_count(db: Session, **kw) -> int:
    q = select(func.count()).select_from(BudgetHold)
    if "request_id" in kw:
        q = q.where(BudgetHold.request_id == kw["request_id"])
    return int(db.scalar(q) or 0)


def _event_count(db: Session, type: str, request_id: str | None = None) -> int:
    q = select(func.count()).select_from(OutboxEvent).where(OutboxEvent.type == type)
    if request_id is not None:
        q = q.where(OutboxEvent.request_id == request_id)
    return int(db.scalar(q) or 0)


def _reserve(
    hclient: TestClient, scope_id: str, request_id: str, amount_micros: int = 1_000_000,
) -> dict:
    r = hclient.post(
        "/internal/v1/budget-reserve",
        json={
            "scope_type": "user",
            "scope_id": scope_id,
            "amount_micros": amount_micros,
            "request_id": request_id,
        },
        headers=_auth(),
    )
    assert r.status_code == 201, r.text
    return r.json()


# (1) HTTP reserve -> 201 + row created ---------------------------------------


def test_http_reserve_creates_held_row(hclient: TestClient, db: Session) -> None:
    scope_id = str(uuid.uuid4())
    rid = f"w204b-res-{uuid.uuid4().hex[:8]}"
    body = _reserve(hclient, scope_id, rid, amount_micros=250_000)
    assert body["status"] == "held"
    assert body["amount_micros"] == 250_000
    assert body["scope_id"] == scope_id
    hold_id = uuid.UUID(body["hold_id"])
    db.expire_all()
    row = db.get(BudgetHold, hold_id)
    assert row is not None and row.status == "held"
    assert row.amount_micros == 250_000
    assert row.request_id == rid


# (2) HTTP reserve -> settle -> 200 + ledger/outbox rows ----------------------


def test_http_reserve_settle_emits_single_settled_event(
    hclient: TestClient, db: Session
) -> None:
    scope_id = str(uuid.uuid4())
    rid_settle = f"w204b-set-{uuid.uuid4().hex[:8]}"
    # Actuals (0.10) deliberately differ from the 1.00 reservation.
    hold = _reserve(hclient, scope_id, f"w204b-res-{uuid.uuid4().hex[:8]}")
    r = hclient.post(
        "/internal/v1/budget-settle",
        json={
            "hold_id": hold["hold_id"],
            "tokens": 100,
            "actual_cost_usd": "0.10",
            "request_id": rid_settle,
        },
        headers=_auth(),
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "settled"
    db.expire_all()
    row = db.get(BudgetHold, uuid.UUID(hold["hold_id"]))
    assert row is not None and row.status == "settled"
    # Ledger = durable hold row above; outbox = single money event.
    assert _event_count(db, "hold.settled", rid_settle) == 1
    assert _event_count(db, "hold.settled") == 1
    assert _event_count(db, "hold.refunded") == 0
    evt = db.scalar(
        select(OutboxEvent).where(
            OutboxEvent.request_id == rid_settle, OutboxEvent.type == "hold.settled"
        )
    )
    assert evt is not None and evt.payload["hold_id"] == hold["hold_id"]
    assert evt.payload["actual_cost_usd"] == "0.10"


# (3) HTTP reserve -> refund -> 200 -------------------------------------------


def test_http_reserve_refund_emits_single_refunded_event(
    hclient: TestClient, db: Session
) -> None:
    scope_id = str(uuid.uuid4())
    rid = f"w204b-ref-{uuid.uuid4().hex[:8]}"
    hold = _reserve(hclient, scope_id, f"w204b-res-{uuid.uuid4().hex[:8]}")
    r = hclient.post(
        "/internal/v1/budget-refund",
        json={"hold_id": hold["hold_id"], "request_id": rid, "reason": "cancel"},
        headers=_auth(),
    )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "refunded"
    db.expire_all()
    row = db.get(BudgetHold, uuid.UUID(hold["hold_id"]))
    assert row is not None and row.status == "refunded"
    assert _event_count(db, "hold.refunded", rid) == 1
    assert _event_count(db, "hold.refunded") == 1
    assert _event_count(db, "hold.settled") == 0


# (4) HTTP double-settle -> single transition + single event ------------------


def test_http_double_settle_single_transition_single_event(
    hclient: TestClient, db: Session
) -> None:
    scope_id = str(uuid.uuid4())
    hold = _reserve(hclient, scope_id, f"w204b-res-{uuid.uuid4().hex[:8]}")
    first = hclient.post(
        "/internal/v1/budget-settle",
        json={
            "hold_id": hold["hold_id"],
            "tokens": 5,
            "actual_cost_usd": "0.10",
            "request_id": f"w204b-ds1-{uuid.uuid4().hex[:8]}",
        },
        headers=_auth(),
    )
    second = hclient.post(
        "/internal/v1/budget-settle",
        json={
            "hold_id": hold["hold_id"],
            "tokens": 5,
            "actual_cost_usd": "0.10",
            "request_id": f"w204b-ds2-{uuid.uuid4().hex[:8]}",
        },
        headers=_auth(),
    )
    assert first.status_code == 200 and second.status_code == 200
    assert first.json()["status"] == "settled"
    assert second.json()["status"] == "settled"
    db.expire_all()
    assert db.get(BudgetHold, uuid.UUID(hold["hold_id"])).status == "settled"
    # Replay returns the row; never a second money event.
    assert _event_count(db, "hold.settled") == 1
    assert _event_count(db, "hold.refunded") == 0
    # First request owns the single event; the replay minted nothing.
    first_rid = db.scalar(
        select(OutboxEvent.request_id).where(OutboxEvent.type == "hold.settled")
    )
    assert first_rid is not None and "w204b-ds1-" in first_rid


# (5) HTTP duplicate-reserve same request_id -> adopt, 1 row ------------------


def test_http_duplicate_reserve_same_request_id_adopts_single_row(
    hclient: TestClient, db: Session
) -> None:
    scope_id = str(uuid.uuid4())
    rid = f"w204b-dup-{uuid.uuid4().hex[:8]}"
    first = _reserve(hclient, scope_id, rid, amount_micros=1_000_000)
    # Same request_id, different amount: loser adopts the winner's row.
    r = hclient.post(
        "/internal/v1/budget-reserve",
        json={
            "scope_type": "user",
            "scope_id": scope_id,
            "amount_micros": 2_000_000,
            "request_id": rid,
        },
        headers=_auth(),
    )
    assert r.status_code == 201, r.text
    assert r.json()["hold_id"] == first["hold_id"]
    assert r.json()["amount_micros"] == 1_000_000  # winner preserved, loser amount ignored
    assert _hold_count(db, request_id=rid) == 1


# (6) HTTP invalid inputs ------------------------------------------------------


def test_http_invalid_inputs(hclient: TestClient, db: Session) -> None:
    scope_id = str(uuid.uuid4())
    # Bad scope -> 422 (service ValidationError).
    r = hclient.post(
        "/internal/v1/budget-reserve",
        json={
            "scope_type": "nope",
            "scope_id": scope_id,
            "amount_micros": 100,
            "request_id": "w204b-bad-scope",
        },
        headers=_auth(),
    )
    assert r.status_code == 422, r.text
    # Zero amount -> 422 (pydantic gt=0).
    r = hclient.post(
        "/internal/v1/budget-reserve",
        json={
            "scope_type": "user",
            "scope_id": scope_id,
            "amount_micros": 0,
            "request_id": "w204b-zero",
        },
        headers=_auth(),
    )
    assert r.status_code == 422, r.text
    assert _hold_count(db) == 0
    # Unknown hold -> 404 oracle on both mutating seams.
    unknown = str(uuid.uuid4())
    r = hclient.post(
        "/internal/v1/budget-settle",
        json={
            "hold_id": unknown,
            "tokens": 0,
            "actual_cost_usd": "0",
            "request_id": "w204b-unk-s",
        },
        headers=_auth(),
    )
    assert r.status_code == 404, r.text
    r = hclient.post(
        "/internal/v1/budget-refund",
        json={"hold_id": unknown, "request_id": "w204b-unk-r", "reason": "cancel"},
        headers=_auth(),
    )
    assert r.status_code == 404, r.text
    # Bad refund reason -> 422 (pattern cancel|fail|timeout|duplicate).
    hold = _reserve(hclient, scope_id, f"w204b-res-{uuid.uuid4().hex[:8]}")
    r = hclient.post(
        "/internal/v1/budget-refund",
        json={"hold_id": hold["hold_id"], "request_id": "w204b-bad-r", "reason": "whatever"},
        headers=_auth(),
    )
    assert r.status_code == 422, r.text


# (7) Fallback branches: primary skipped -> HTTP seam still emits exactly one -


def test_http_settle_fallback_emits_when_primary_skipped(
    hclient: TestClient, db: Session
) -> None:
    """Pin ``internal.py:216-224`` fallback (synthetic fault-injection).

    Prod primary always stages its event; no actuals-branch exists. Here the
    primary is forced to skip its event, proving the fallback emits the single
    row (not that prod takes this branch).
    """
    from tollms.models.budgets import BudgetHold as _Hold
    from tollms.services.budgets import holds as hold_service

    scope_id = str(uuid.uuid4())
    hold = _reserve(hclient, scope_id, f"w204b-res-{uuid.uuid4().hex[:8]}")
    rid_settle = f"w204b-fb-{uuid.uuid4().hex[:8]}"

    def _skip_primary_event(db_sess, hold_id, **kw):
        row = db_sess.get(_Hold, hold_id)
        assert row is not None and row.status == "held"
        row.status = "settled"
        db_sess.commit()
        db_sess.refresh(row)
        return row

    with mock.patch.object(hold_service, "settle_hold", _skip_primary_event):
        r = hclient.post(
            "/internal/v1/budget-settle",
            json={
                "hold_id": hold["hold_id"],
                # 1.00 reservation vs 0.33 actuals: proves the fallback carries
                # differing actuals (shape only — prod never branches on actuals).
                "tokens": 42,
                "actual_cost_usd": "0.33",
                "request_id": rid_settle,
            },
            headers=_auth(),
        )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "settled"
    # The single event must have come from the fallback append.
    assert _event_count(db, "hold.settled", rid_settle) == 1
    assert _event_count(db, "hold.settled") == 1
    evt = db.scalar(
        select(OutboxEvent).where(
            OutboxEvent.request_id == rid_settle, OutboxEvent.type == "hold.settled"
        )
    )
    assert evt.payload["tokens"] == 42
    assert evt.payload["actual_cost_usd"] == "0.33"


def test_http_refund_fallback_emits_when_primary_skipped(
    hclient: TestClient, db: Session
) -> None:
    """Pin ``internal.py:255-261`` refund fallback (synthetic fault-injection).

    Mirror of the settle variant: prod ``refund_hold`` always stages its
    event; here the primary is forced to skip it, proving the fallback emits
    the single ``hold.refunded`` row (not that prod takes this branch).
    """
    from tollms.models.budgets import BudgetHold as _Hold
    from tollms.services.budgets import holds as hold_service

    scope_id = str(uuid.uuid4())
    hold = _reserve(hclient, scope_id, f"w204b-res-{uuid.uuid4().hex[:8]}")
    rid_refund = f"w204b-fbr-{uuid.uuid4().hex[:8]}"

    def _skip_primary_event(db_sess, hold_id, **kw):
        row = db_sess.get(_Hold, hold_id)
        assert row is not None and row.status == "held"
        row.status = "refunded"
        db_sess.commit()
        db_sess.refresh(row)
        return row

    with mock.patch.object(hold_service, "refund_hold", _skip_primary_event):
        r = hclient.post(
            "/internal/v1/budget-refund",
            json={
                "hold_id": hold["hold_id"],
                "request_id": rid_refund,
                "reason": "cancel",
            },
            headers=_auth(),
        )
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "refunded"
    # The single event must have come from the fallback append.
    assert _event_count(db, "hold.refunded", rid_refund) == 1
    assert _event_count(db, "hold.refunded") == 1
    assert _event_count(db, "hold.settled") == 0


# (8) Engine-unavailable on the hold seam -> 503 DATABASE_ERROR, no partial --


def test_http_engine_unavailable_maps_to_503_without_partial_state(
    hclient: TestClient, db: Session
) -> None:
    """Failover polarity: engine-unavailable denies with 503, never half-written.

    Mocked ``ServiceUnavailableError`` only; a real ``OperationalError``
    socket-kill still 500s via ``_unhandled`` — no wrapper in
    ``internal.py``/``holds.py``.
    """
    from tollms.services.budgets import holds as hold_service

    def _down(*a, **k):
        raise ServiceUnavailableError(
            "billing ledger unavailable", code=ErrorCode.DATABASE_ERROR
        )

    holds_before = _hold_count(db)
    events_before = int(db.scalar(select(func.count()).select_from(OutboxEvent)) or 0)

    # Reserve during outage -> 503, no row.
    with mock.patch.object(hold_service, "create_hold", _down):
        r = hclient.post(
            "/internal/v1/budget-reserve",
            json={
                "scope_type": "user",
                "scope_id": str(uuid.uuid4()),
                "amount_micros": 100,
                "request_id": f"w204b-down-{uuid.uuid4().hex[:8]}",
            },
            headers=_auth(),
        )
    assert r.status_code == 503, r.text
    assert r.json()["error"]["code"] == ErrorCode.DATABASE_ERROR.value
    assert _hold_count(db) == holds_before

    # Settle during outage -> 503, row stays held, no event.
    scope_id = str(uuid.uuid4())
    hold = _reserve(hclient, scope_id, f"w204b-res-{uuid.uuid4().hex[:8]}")
    with mock.patch.object(hold_service, "settle_hold", _down):
        r = hclient.post(
            "/internal/v1/budget-settle",
            json={
                "hold_id": hold["hold_id"],
                "tokens": 1,
                "actual_cost_usd": "0.01",
                "request_id": f"w204b-down-{uuid.uuid4().hex[:8]}",
            },
            headers=_auth(),
        )
    assert r.status_code == 503, r.text
    assert r.json()["error"]["code"] == ErrorCode.DATABASE_ERROR.value
    db.expire_all()
    assert db.get(BudgetHold, uuid.UUID(hold["hold_id"])).status == "held"

    # Refund during outage -> 503, row stays held, no event.
    with mock.patch.object(hold_service, "refund_hold", _down):
        r = hclient.post(
            "/internal/v1/budget-refund",
            json={
                "hold_id": hold["hold_id"],
                "request_id": f"w204b-down-{uuid.uuid4().hex[:8]}",
                "reason": "cancel",
            },
            headers=_auth(),
        )
    assert r.status_code == 503, r.text
    assert r.json()["error"]["code"] == ErrorCode.DATABASE_ERROR.value
    db.expire_all()
    assert db.get(BudgetHold, uuid.UUID(hold["hold_id"])).status == "held"
    # Outage added no rows: total outbox count unchanged from pre-outage baseline.
    assert int(db.scalar(select(func.count()).select_from(OutboxEvent)) or 0) == events_before
    assert _event_count(db, "hold.settled") == 0
    assert _event_count(db, "hold.refunded") == 0
