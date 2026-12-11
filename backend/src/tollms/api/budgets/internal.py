"""platform internal seam: spend snapshot + budget holds for gateway (same-process).

Contracts: INTER_SERVICE_CONTRACTS §11 (BudgetReservation / Settlement /
Refund via `services.budgets.holds`; spend = ledger actuals in-window + OPEN
holds only; settled rows audit-only). No new logic: every endpoint delegates
to the existing holds/pools functions with `ctx=None` (Valkey untouched,
TTL-heal), which is the documented seam for context-free callers.

# SEAM: same-process callers only. Policy gating (`enforce_chat_policy`
ordering owner->enabled/expired->IP->allow-list->spend->pools->Valkey) stays
gateway-side before POSTing reserve; the HTTP cut (S1-06+) adds
X-Service-Name/Version caller checks per §3.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.api.internal_auth import require_internal_auth
from tollms.core.deps import get_db
from tollms.core.exceptions import NotFoundError, ValidationError
from tollms.models.budgets import SCOPES, BudgetHold
from tollms.services.budgets import holds as hold_service
from tollms.services.budgets import pools as pool_service
from tollms.services.outbox import append as _outbox

internal_router = APIRouter(prefix="/internal/v1", tags=["internal"])

_MICROS_PER_USD = Decimal(1_000_000)


class SpendSnapshotOut(BaseModel):
    scope_type: str
    scope_id: uuid.UUID
    spent_micros: int
    spent_usd: str
    ledger_micros: int
    open_holds_micros: int


class BudgetReservationIn(BaseModel):
    scope_type: str
    scope_id: uuid.UUID
    amount_micros: int = Field(gt=0)
    request_id: str
    api_key_id: uuid.UUID | None = None
    run_id: uuid.UUID | None = None
    ttl_seconds: int = Field(default=300, ge=1)


class BudgetSettlementIn(BaseModel):
    hold_id: uuid.UUID
    tokens: int = Field(ge=0)
    actual_cost_usd: str
    request_id: str


class BudgetRefundIn(BaseModel):
    hold_id: uuid.UUID
    request_id: str
    reason: str = Field(pattern="^(cancel|fail|timeout|duplicate)$")


class PoolCheckIn(BaseModel):
    key_id: uuid.UUID
    user_id: uuid.UUID
    org_id: uuid.UUID | None = None
    estimated_cost_usd: Decimal = Field(ge=0)


class PoolCheckOut(BaseModel):
    """Pool gate verdict for one request.

    Polarity: FAIL-OPEN, matching the live gateway gate
    (``key_policy.enforce_chat_policy`` -> ``_deny_over_pools`` -> ``check_pools``):
    an unreadable pool position reports ``breached=False`` because the Valkey
    rate/spend limits remain the live gate downstream. ``check_pools_closed``
    (fail-closed) is reserved for NEW session-billed paths, not this one.
    ``reason`` is ``pool_limit_exceeded:<scope_type>`` on a breach and
    ``pool_id`` is the breached pool.
    """

    breached: bool
    reason: str | None = None
    pool_id: uuid.UUID | None = None


class BudgetHoldOut(BaseModel):
    hold_id: uuid.UUID
    scope_type: str | None = None
    scope_id: uuid.UUID | None = None
    amount_micros: int | None = None
    status: str
    expires_at: datetime | None = None


def _hold_out(hold: BudgetHold) -> BudgetHoldOut:
    return BudgetHoldOut(
        hold_id=hold.id,
        scope_type=hold.scope_type,
        scope_id=hold.scope_id,
        amount_micros=hold.amount_micros,
        status=hold.status,
        expires_at=hold.expires_at,
    )


@internal_router.get("/spend-snapshot", response_model=SpendSnapshotOut)
def read_spend_snapshot(
    _: None = Depends(require_internal_auth),
    scope_type: str = Query(),
    scope_id: uuid.UUID = Query(),
    db: Session = Depends(get_db),
) -> SpendSnapshotOut:
    """Dual-ledger SUM + OPEN holds for one scope, fail-open 0 (§11)."""
    if scope_type not in SCOPES:
        raise ValidationError(f"unknown scope_type: {scope_type!r}")
    ledger_micros, holds_micros = pool_service.spend_snapshot_micros(
        db, scope_type=scope_type, scope_id=scope_id
    )
    total = ledger_micros + holds_micros
    return SpendSnapshotOut(
        scope_type=scope_type,
        scope_id=scope_id,
        spent_micros=total,
        spent_usd=str(Decimal(total) / _MICROS_PER_USD),
        ledger_micros=ledger_micros,
        open_holds_micros=holds_micros,
    )


@internal_router.post("/budget-reserve", response_model=BudgetHoldOut, status_code=201)
def reserve_budget(
    body: BudgetReservationIn,
    db: Session = Depends(get_db),
    _: None = Depends(require_internal_auth),
) -> BudgetHoldOut:
    """Insert a `held` reservation mirror (`create_hold`: 422 on bad scope/amount).

    Idempotent on `request_id`: a retried reserve adopts the existing hold
    row (same `request_id` never mints a second held row).
    """
    hold = hold_service.create_hold(
        db,
        scope_type=body.scope_type,
        scope_id=body.scope_id,
        amount_usd=Decimal(body.amount_micros) / _MICROS_PER_USD,
        api_key_id=body.api_key_id,
        run_id=body.run_id,
        ttl_seconds=body.ttl_seconds,
        request_id=body.request_id,
    )
    return _hold_out(hold)


def _locked_hold(db: Session, hold_id: uuid.UUID) -> BudgetHold | None:
    """Row-lock the hold: concurrent duplicates serialize here, then the
    state-machine guard below (only held -> settled/refunded) makes the
    replay return the current row instead of double-moving."""
    return db.scalar(
        select(BudgetHold).where(BudgetHold.id == hold_id).with_for_update()
    )


def _hold_payload(hold: BudgetHold, request_id: str, extra: dict | None = None) -> dict:
    payload: dict = {
        "hold_id": str(hold.id),
        "scope_type": hold.scope_type,
        "scope_id": str(hold.scope_id),
        "amount_micros": hold.amount_micros,
        "status": hold.status,
        "request_id": request_id,
    }
    if extra:
        payload.update(extra)
    return payload


@internal_router.post("/budget-settle", response_model=BudgetHoldOut)
def settle_budget(
    body: BudgetSettlementIn,
    db: Session = Depends(get_db),
    _: None = Depends(require_internal_auth),
) -> BudgetHoldOut:
    """held -> settled (row guard `status == 'held'`; replay returns current row)."""
    try:
        actual_cost = Decimal(body.actual_cost_usd)
    except Exception:
        raise ValidationError("actual_cost_usd must be a decimal string") from None
    if actual_cost < 0:
        raise ValidationError("actual_cost_usd must be >= 0")
    hold = _locked_hold(db, body.hold_id)
    if hold is None:
        raise NotFoundError(f"hold {body.hold_id} not found")
    if hold.status != "held":
        # Replay or cross-transition (e.g. refund-after-settle): return the
        # current row, never double-move, never emit a second event.
        return _hold_out(hold)
    hold = hold_service.settle_hold(
        db, body.hold_id, tokens=body.tokens,
        actual_cost=actual_cost, request_id=body.request_id,
    )
    if hold is None:  # pragma: no cover - locked above, cannot vanish
        raise NotFoundError(f"hold {body.hold_id} not found")
    # Fallback only: the `hold.settled` row already staged in the settle_hold
    # commit above (single transaction). This adopts that row (same
    # (request_id, type)) and emits only when the primary was skipped.
    # Emitted only on transition.
    _outbox.append_best_effort(db, [{
        "aggregate": "hold",
        "aggregate_id": str(hold.id),
        "type": "hold.settled",
        "payload": _hold_payload(hold, body.request_id, {
            "tokens": body.tokens, "actual_cost_usd": str(actual_cost),
        }),
        "request_id": body.request_id,
    }])
    return _hold_out(hold)


@internal_router.post("/budget-refund", response_model=BudgetHoldOut)
def refund_budget(
    body: BudgetRefundIn,
    db: Session = Depends(get_db),
    _: None = Depends(require_internal_auth),
) -> BudgetHoldOut:
    """held -> refunded, 0/0 reservation release (row guard; replay is idempotent).

    `reason` rides the `hold.refunded` outbox payload for gateway-side audit (the
    hold row itself carries no reason column).
    """
    hold = _locked_hold(db, body.hold_id)
    if hold is None:
        raise NotFoundError(f"hold {body.hold_id} not found")
    if hold.status != "held":
        # Replay or cross-transition (e.g. settle-after-refund): return the
        # current row, never double-move, never emit a second event.
        return _hold_out(hold)
    hold = hold_service.refund_hold(
        db, body.hold_id, request_id=body.request_id, reason=body.reason,
    )
    if hold is None:  # pragma: no cover - locked above, cannot vanish
        raise NotFoundError(f"hold {body.hold_id} not found")
    # Fallback only: the `hold.refunded` row already staged in the refund_hold
    # commit above (single transaction). This adopts that row (same
    # (request_id, type)) and emits only when the primary was skipped.
    # Emitted only on transition.
    _outbox.append_best_effort(db, [{
        "aggregate": "hold",
        "aggregate_id": str(hold.id),
        "type": "hold.refunded",
        "payload": _hold_payload(hold, body.request_id, {"reason": body.reason}),
        "request_id": body.request_id,
    }])
    return _hold_out(hold)


@internal_router.post("/pool-check", response_model=PoolCheckOut)
def check_pool(
    body: PoolCheckIn,
    db: Session = Depends(get_db),
    _: None = Depends(require_internal_auth),
) -> PoolCheckOut:
    """Pool gate verdict for one request (delegates to the pools engine).

    Breach appends one ``threshold_exceeded`` event (existing engine behavior).
    """
    hit = pool_service.check_pools_for_request(
        db,
        key_id=body.key_id,
        user_id=body.user_id,
        org_id=body.org_id,
        estimated_cost=body.estimated_cost_usd,
    )
    if hit is None:
        return PoolCheckOut(breached=False)
    reason, pool_id = hit
    return PoolCheckOut(breached=True, reason=reason, pool_id=pool_id)
