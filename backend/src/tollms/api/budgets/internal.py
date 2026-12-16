"""platform internal seam: legacy budget/spend endpoints as compatibility shims.

All routes delegate to the canonical accounting service
(``services.accounting``): reserve/finalize/refund/snapshot. Legacy wire
shapes are preserved for existing callers until the Rust gateway cutover.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.api.internal_auth import normalize_request_id, require_gateway_service
from tollms.core.deps import get_db
from tollms.core.exceptions import NotFoundError, ValidationError
from tollms.models.budgets import SCOPES, BudgetHold
from tollms.services import accounting as accounting_service
from tollms.services.budgets import pools as pool_service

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


def _fetch_hold(db: Session, hold_id: uuid.UUID | None) -> BudgetHold:
    if hold_id is None:
        raise NotFoundError("hold not found")
    hold = db.get(BudgetHold, hold_id)
    if hold is None:
        raise NotFoundError(f"hold {hold_id} not found")
    db.refresh(hold)
    return hold


@internal_router.get("/spend-snapshot", response_model=SpendSnapshotOut)
def read_spend_snapshot(
    _: None = Depends(require_gateway_service),
    scope_type: str = Query(),
    scope_id: uuid.UUID = Query(),
    since: datetime | None = Query(default=None),
    until: datetime | None = Query(default=None),
    include_holds: bool = Query(default=True),
    db: Session = Depends(get_db),
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> SpendSnapshotOut:
    """Canonical usage_ledger (+ open holds) snapshot; fail-closed (no 0 fallback)."""
    if x_request_id is not None:
        normalize_request_id(x_request_id, required=True)
    if scope_type not in SCOPES:
        raise ValidationError(f"unknown scope_type: {scope_type!r}")
    result = accounting_service.snapshot(
        db,
        scope_type=scope_type,
        scope_id=scope_id,
        since=since,
        until=until,
        include_holds=include_holds,
    )
    return SpendSnapshotOut(
        scope_type=scope_type,
        scope_id=scope_id,
        spent_micros=result.spent_micros,
        spent_usd=result.spent_usd,
        ledger_micros=result.ledger_micros,
        open_holds_micros=result.open_holds_micros,
    )


@internal_router.post("/budget-reserve", response_model=BudgetHoldOut, status_code=201)
def reserve_budget(
    body: BudgetReservationIn,
    db: Session = Depends(get_db),
    _: None = Depends(require_gateway_service),
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> BudgetHoldOut:
    """Compatibility shim over canonical ``reserve`` (caps enforced).

    Legacy reserve adopted an existing hold with the same request_id even if
    the retry payload differed; preserve that adopt semantics here while the
    canonical endpoint keeps strict payload-conflict semantics.
    """
    header_rid = (normalize_request_id(x_request_id, required=True)
                  if x_request_id is not None else None)
    body_rid = normalize_request_id(body.request_id, required=True)
    if header_rid is not None and body_rid != header_rid:
        raise ValidationError("request_id must match X-Request-ID")
    existing = db.scalar(select(BudgetHold).where(BudgetHold.request_id == body_rid))
    if existing is not None:
        return _hold_out(existing)
    result = accounting_service.reserve(
        db,
        request_id=body.request_id,
        source="legacy_budget_reserve",
        legacy_scope_type=body.scope_type,
        legacy_scope_id=body.scope_id,
        api_key_id=body.api_key_id,
        run_id=body.run_id,
        estimated_micros=body.amount_micros,
        ttl_seconds=body.ttl_seconds,
    )
    return _hold_out(_fetch_hold(db, result.hold_id))


@internal_router.post("/budget-settle", response_model=BudgetHoldOut)
def settle_budget(
    body: BudgetSettlementIn,
    db: Session = Depends(get_db),
    _: None = Depends(require_gateway_service),
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> BudgetHoldOut:
    """Compatibility shim over canonical ``finalize`` (ledger + hold)."""
    header_rid = (normalize_request_id(x_request_id, required=True)
                  if x_request_id is not None else None)
    body_rid = normalize_request_id(body.request_id, required=True)
    if header_rid is not None and body_rid != header_rid:
        raise ValidationError("request_id must match X-Request-ID")
    try:
        actual_cost = Decimal(body.actual_cost_usd)
    except Exception:
        raise ValidationError("actual_cost_usd must be a decimal string") from None
    if actual_cost < 0:
        raise ValidationError("actual_cost_usd must be >= 0")
    existing_hold = db.get(BudgetHold, body.hold_id)
    if existing_hold is None:
        raise NotFoundError(f"hold {body.hold_id} not found")
    if existing_hold.status != "held":
        return _hold_out(existing_hold)
    result = accounting_service.finalize(
        db,
        request_id=body_rid,
        hold_id=body.hold_id,
        status="success",
        total_tokens=body.tokens,
        total_cost=actual_cost,
        allow_request_id_mismatch=True,
        event_request_id=body_rid,
    )
    hold = db.get(BudgetHold, body.hold_id)
    if hold is None:
        # Hold existed for finalize but vanished; use ledger-only result.
        raise NotFoundError(f"hold {body.hold_id} not found")
    db.refresh(hold)
    del result
    return _hold_out(hold)


@internal_router.post("/budget-refund", response_model=BudgetHoldOut)
def refund_budget(
    body: BudgetRefundIn,
    db: Session = Depends(get_db),
    _: None = Depends(require_gateway_service),
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> BudgetHoldOut:
    """Compatibility shim over canonical zero-usage finalize/refund."""
    header_rid = (normalize_request_id(x_request_id, required=True)
                  if x_request_id is not None else None)
    body_rid = normalize_request_id(body.request_id, required=True)
    if header_rid is not None and body_rid != header_rid:
        raise ValidationError("request_id must match X-Request-ID")
    existing_hold = db.get(BudgetHold, body.hold_id)
    if existing_hold is None:
        raise NotFoundError(f"hold {body.hold_id} not found")
    if existing_hold.status != "held":
        return _hold_out(existing_hold)
    accounting_service.refund(
        db,
        request_id=body_rid,
        hold_id=body.hold_id,
        reason=body.reason,
        allow_request_id_mismatch=True,
        event_request_id=body_rid,
    )
    return _hold_out(_fetch_hold(db, body.hold_id))


@internal_router.post("/pool-check", response_model=PoolCheckOut)
def check_pool(
    body: PoolCheckIn,
    db: Session = Depends(get_db),
    _: None = Depends(require_gateway_service),
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> PoolCheckOut:
    """Pool verdict delegating to canonical pool sums (fail-closed read)."""
    if x_request_id is not None:
        normalize_request_id(x_request_id, required=True)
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
