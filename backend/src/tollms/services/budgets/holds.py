"""Durable spend holds: restart-aware mirror of Valkey reservations (V2 P1).

Lifecycle: held -> settled (actuals known) | refunded (cancel/fail) |
expired (reconciler closed a stale held row). Settle/refund reconcile the
Valkey delta through the EXISTING `record_usage` path — holds never account
on their own. The reconciler needs no request context: it only expires stale
rows, and Valkey counters self-heal by TTL.

Valkey release rules (L1/L2): settle/refund release the reservation through
`reconcile_chat_usage` (0/0 on refund, actuals on settle) whenever a key
context exists. When `ctx` is None (no request context — e.g. the periodic
`reconcile_expired` sweep) nothing touches Valkey: the outstanding
reservation simply heals when its Valkey key expires (same TTL as the hold),
so the sweep only flips stale `held` rows to `expired` and never refunds.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.models.budgets import BudgetHold
from tollms.services.budgets.pools import HELD_STATUSES, usd_to_micros

logger = logging.getLogger(__name__)

DEFAULT_HOLD_TTL_SECONDS = 300


def create_hold(
    db: Session,
    *,
    scope_type: str,
    scope_id: uuid.UUID,
    amount_usd: Decimal | float | int | str,
    api_key_id: uuid.UUID | None = None,
    run_id: uuid.UUID | None = None,
    ttl_seconds: int = DEFAULT_HOLD_TTL_SECONDS,
) -> BudgetHold:
    """Insert a `held` reservation mirror. Raises 422 on bad amount/scope."""
    from tollms.core.exceptions import ValidationError
    from tollms.models.budgets import SCOPES

    if scope_type not in SCOPES:
        raise ValidationError(f"unknown scope_type: {scope_type!r}")
    micros = usd_to_micros(amount_usd)
    if micros <= 0:
        raise ValidationError("hold amount must be > 0")
    hold = BudgetHold(
        scope_type=scope_type,
        scope_id=scope_id,
        api_key_id=api_key_id,
        run_id=run_id,
        amount_micros=micros,
        status="held",
        expires_at=datetime.now(timezone.utc) + timedelta(seconds=max(1, ttl_seconds)),
    )
    db.add(hold)
    db.commit()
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
    """Agent/tool spend entry: gate through `enforce_chat_policy`, then mirror.

    The enforcement order (owner -> enabled/expired -> IP -> allow-list ->
    spend -> pool caps -> limits) is the shared gate's, not a parallel one.
    """
    from tollms.services.gateway import key_policy

    key_policy.enforce_chat_policy(
        db, ctx, provider, model, estimated_tokens, estimated_cost,
        request_id, client_ip, org_cap,
    )
    return create_hold(
        db, scope_type=scope_type, scope_id=scope_id, amount_usd=estimated_cost,
        api_key_id=ctx.key_id, run_id=run_id, ttl_seconds=ttl_seconds,
    )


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
    """Flip held -> settled, reconciling the Valkey delta (existing path).

    With `ctx` the reservation swaps to actuals via `reconcile_chat_usage`;
    with `ctx=None` Valkey is untouched (TTL-heal) and only the row flips.
    """
    hold = db.get(BudgetHold, hold_id)
    if hold is None or hold.status != "held":
        return hold
    if ctx is not None:
        from tollms.services.gateway import key_policy

        key_policy.reconcile_chat_usage(
            ctx, provider_id=provider_id, model_id=model_id, tokens=tokens,
            cost=actual_cost, request_id=request_id, org_cap=org_cap,
        )
    hold.status = "settled"
    db.commit()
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
) -> BudgetHold | None:
    """Flip held -> refunded, releasing the Valkey reservation (existing path).

    With `ctx` the reservation releases (0/0) via `reconcile_chat_usage`;
    with `ctx=None` Valkey is untouched (TTL-heal) and only the row flips.
    """
    hold = db.get(BudgetHold, hold_id)
    if hold is None or hold.status != "held":
        return hold
    if ctx is not None:
        from tollms.services.gateway import key_policy

        key_policy.reconcile_chat_usage(
            ctx, provider_id=provider_id, model_id=model_id, tokens=0,
            cost=Decimal("0"), request_id=request_id, org_cap=org_cap,
        )
    hold.status = "refunded"
    db.commit()
    db.refresh(hold)
    return hold


#: Terminal hold rows older than this are hard-purged by the retention
#: sweep (audit ledgers — usage aggregates, prompt logs — carry the history).
HOLD_TERMINAL_RETENTION_DAYS = 90


def purge_terminal(db: Session, *, older_than_days: int = HOLD_TERMINAL_RETENTION_DAYS,
                   now: datetime | None = None) -> int:
    """Hard-purge terminal holds (settled/refunded/expired) past retention.

    Open (held) rows are never touched; the reconciler owns those. Idempotent
    (deleted rows stay deleted), fail-open 0 on error.
    """
    from datetime import timedelta

    from sqlalchemy import delete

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
    """Close orphan holds: stale `held` -> `expired`. Returns rows closed.

    No Valkey touch by design (no request context here): outstanding
    reservations heal when their Valkey keys expire, so this sweep only
    retires the durable mirror rows.
    """
    moment = now or datetime.now(timezone.utc)
    stale = list(
        db.scalars(
            select(BudgetHold).where(
                BudgetHold.status == "held", BudgetHold.expires_at < moment
            )
        )
    )
    for hold in stale:
        hold.status = "expired"
    if stale:
        db.commit()
        logger.info("budgets: reconciler expired %d stale holds", len(stale))
    return len(stale)
