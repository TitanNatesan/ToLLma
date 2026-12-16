"""Durable hold compatibility helpers delegating to canonical accounting.

Legacy callers/tests use ``create_hold`` / ``acquire`` / ``settle_hold`` /
``refund_hold`` / ``reconcile_expired``. All lifecycle mutations now route
through ``services.accounting`` (single ledger + durable hold transaction):
no Valkey dual reconciliation, no separate best-effort money-event commit, no
side-effect commits outside the canonical transaction.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import delete
from sqlalchemy.orm import Session

from tollms.models.budgets import BudgetHold
from tollms.services.accounting.money import usd_to_micros

logger = logging.getLogger(__name__)

DEFAULT_HOLD_TTL_SECONDS = 300


def _get_hold(db: Session, hold_id: uuid.UUID) -> BudgetHold | None:
    return db.get(BudgetHold, hold_id)


def create_hold(
    db: Session,
    *,
    scope_type: str,
    scope_id: uuid.UUID,
    amount_usd: Decimal | float | int | str,
    api_key_id: uuid.UUID | None = None,
    run_id: uuid.UUID | None = None,
    ttl_seconds: int = DEFAULT_HOLD_TTL_SECONDS,
    request_id: str | None = None,
) -> BudgetHold:
    """Compatibility hold reservation through canonical ``accounting.reserve``.

    Validates scope/amount (legacy 422 semantics) and enforces caps/pools.
    """
    from tollms.core.exceptions import ValidationError
    from tollms.models.budgets import SCOPES
    from tollms.services import accounting

    if scope_type not in SCOPES:
        raise ValidationError(f"unknown scope_type: {scope_type!r}")
    micros = usd_to_micros(amount_usd)
    if micros <= 0:
        raise ValidationError("hold amount must be > 0")
    rid = request_id or f"legacy-hold:{uuid.uuid4().hex}"
    result = accounting.reserve(
        db,
        request_id=rid,
        source="legacy_hold",
        legacy_scope_type=scope_type,
        legacy_scope_id=scope_id,
        api_key_id=api_key_id,
        run_id=run_id,
        estimated_micros=micros,
        ttl_seconds=ttl_seconds,
    )
    hold = _get_hold(db, result.hold_id) if result.hold_id is not None else None
    if hold is None:
        raise ValidationError("hold could not be reserved")
    db.refresh(hold)
    return hold


def acquire(
    db: Session,
    ctx,
    provider,
    model,
    *,
    scope_type: str,
    scope_id: uuid.UUID,
    estimated_tokens: int,
    estimated_cost: Decimal,
    request_id: str | None,
    client_ip: str | None,
    org_cap: Decimal | None = None,
    ttl_seconds: int = DEFAULT_HOLD_TTL_SECONDS,
    run_id: uuid.UUID | None = None,
) -> BudgetHold:
    """Agent/tool spend entry through canonical reserve (caps enforced there)."""
    from tollms.services import accounting

    del client_ip, org_cap
    rid = request_id or f"legacy-acquire:{uuid.uuid4().hex}"
    result = accounting.reserve(
        db,
        request_id=rid,
        source="agent_step",
        user_id=getattr(ctx, "user_id", None),
        organization_id=getattr(ctx, "org_id", None),
        api_key_id=getattr(ctx, "key_id", None),
        provider_id=getattr(provider, "id", None),
        model_id=getattr(model, "id", None),
        legacy_scope_type=scope_type if not getattr(ctx, "key_id", None) else None,
        legacy_scope_id=scope_id if not getattr(ctx, "key_id", None) else None,
        run_id=run_id,
        estimated_tokens=estimated_tokens,
        estimated_cost=estimated_cost,
        ttl_seconds=ttl_seconds,
        provider_label=getattr(getattr(provider, "provider_type", None), "value", None),
        model_label=getattr(model, "model_id", None),
    )
    hold = _get_hold(db, result.hold_id) if result.hold_id is not None else None
    if hold is None:
        from tollms.core.exceptions import ValidationError

        raise ValidationError("hold could not be reserved")
    db.refresh(hold)
    return hold


def settle_hold(
    db: Session,
    hold_id: uuid.UUID,
    *,
    ctx=None,
    provider_id=None,
    model_id=None,
    tokens: int = 0,
    actual_cost: Decimal = Decimal("0"),
    request_id: str | None = None,
    org_cap: Decimal | None = None,
) -> BudgetHold | None:
    """Legacy settled transition via canonical ``finalize`` (no Valkey reconcile)."""
    from tollms.services import accounting

    del ctx, org_cap
    hold = _get_hold(db, hold_id)
    if hold is None:
        return None
    if hold.status != "held":
        return hold
    rid = request_id or hold.request_id or f"legacy-settle:{hold.id}"
    accounting.finalize(
        db,
        request_id=rid,
        hold_id=hold.id,
        source=hold.source,
        status="success",
        provider_id=provider_id if provider_id is not None else hold.provider_id,
        model_id=model_id if model_id is not None else hold.model_id,
        total_tokens=tokens,
        total_cost=actual_cost,
        allow_request_id_mismatch=True,
        event_request_id=request_id,
    )
    db.refresh(hold)
    return hold


def refund_hold(
    db: Session,
    hold_id: uuid.UUID,
    *,
    ctx=None,
    provider_id=None,
    model_id=None,
    request_id: str | None = None,
    org_cap: Decimal | None = None,
    reason: str | None = None,
) -> BudgetHold | None:
    """Legacy refunded transition via canonical ``refund`` (no Valkey reconcile)."""
    from tollms.services import accounting

    del ctx, provider_id, model_id, org_cap
    hold = _get_hold(db, hold_id)
    if hold is None:
        return None
    if hold.status != "held":
        return hold
    rid = request_id or hold.request_id or f"legacy-refund:{hold.id}"
    accounting.refund(
        db,
        request_id=rid,
        hold_id=hold.id,
        reason=reason or "cancel",
        source=hold.source,
        allow_request_id_mismatch=True,
        event_request_id=request_id,
    )
    db.refresh(hold)
    return hold


HOLD_TERMINAL_RETENTION_DAYS = 90


def purge_terminal(db: Session, *, older_than_days: int = HOLD_TERMINAL_RETENTION_DAYS,
                   now: datetime | None = None) -> int:
    """Hard-purge terminal holds past retention (open rows untouched)."""
    moment = now or datetime.now(timezone.utc)
    cutoff = moment - timedelta(days=max(1, older_than_days))
    try:
        result = db.execute(
            delete(BudgetHold).where(
                BudgetHold.status.in_(("settled", "refunded", "expired")),
                BudgetHold.created_at < cutoff,
            )
        )
        db.commit()
        count = result.rowcount or 0
        if count:
            logger.info("budgets: purged %d terminal holds", count)
        return count
    except Exception:
        db.rollback()
        logger.warning("budgets: terminal hold purge failed", exc_info=True)
        return 0


def reconcile_expired(db: Session, *, now: datetime | None = None) -> int:
    """Row-locked held -> expired sweep through canonical accounting.expire."""
    from tollms.services import accounting

    return accounting.expire(db, now=now).expired
