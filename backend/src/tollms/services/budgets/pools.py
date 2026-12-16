"""Pool caps over the existing enforcement path (V2 2.5).

Pools hold caps only — this module never reserves or limits on its own. The
single gate stays `key_policy.enforce_chat_policy`, which calls
`check_pools` between the Postgres spend fallback and the Valkey limits, so
agent/tool spend flowing through that path is pool-gated identically.

Spend math (P2 fixes): spend = ledger actuals in-window + OPEN holds only.
Settled holds are kept for audit but never counted — their actuals already
land in the ledgers, so counting them would double-bill. Windows: `rolling`
pools sum all-time; `calendar_month` pools sum rows created since the first
of the current UTC month.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tollms.models.budgets import BudgetEvent, BudgetPool
from tollms.services.accounting.money import MICROS_PER_USD as MICROS_PER_USD
from tollms.services.accounting.money import usd_to_micros as usd_to_micros

logger = logging.getLogger(__name__)

# Spend counts OPEN holds only. Settled rows stay in the table for audit but
# their actuals already live in the canonical usage_ledger — counting them double-bills.
OPEN_HOLD_STATUSES = ("held",)
HELD_STATUSES = OPEN_HOLD_STATUSES


def window_start(pool: BudgetPool, *, now: datetime | None = None) -> datetime | None:
    """First billable instant for a pool's window (None = all-time rolling)."""
    if pool.window == "calendar_month":
        moment = now or _utcnow()
        return moment.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return None


def pool_spent_micros(db: Session, pool: BudgetPool) -> int:
    """Canonical spend for one pool scope: usage_ledger actuals + OPEN holds.

    Autoritative sums come from the canonical accounting service; DB errors
    propagate (fail-closed, never a 0 fallback).
    """
    from tollms.services import accounting

    since = window_start(pool)
    ledger = accounting.ledger_spent_micros(
        db, scope_type=pool.scope_type, scope_id=pool.scope_id, since=since
    )
    holds = accounting.open_holds_micros(
        db, scope_type=pool.scope_type, scope_id=pool.scope_id, since=since
    )
    return ledger + holds


def holds_spent_micros(
    db: Session, scope_type: str, scope_id: uuid.UUID, *, since: datetime | None = None
) -> int:
    """Outstanding (OPEN) hold reservations for one scope (canonical holds)."""
    from tollms.services import accounting

    return accounting.open_holds_micros(
        db, scope_type=scope_type, scope_id=scope_id, since=since
    )


def _ledger_spent_micros(
    db: Session, scope_type: str, scope_id: uuid.UUID, *, since: datetime | None = None
) -> int:
    """Canonical usage_ledger actuals for one scope in-window (fail-closed)."""
    from tollms.services import accounting

    return accounting.ledger_spent_micros(
        db, scope_type=scope_type, scope_id=scope_id, since=since
    )


def matching_pools(db: Session, *, key_id=None, user_id=None, org_id=None) -> list[BudgetPool]:
    """Pools covering one request: key + user + org scopes (agent: none yet)."""
    clauses = []
    if key_id is not None:
        clauses.append((BudgetPool.scope_type == "key") & (BudgetPool.scope_id == key_id))
    if user_id is not None:
        clauses.append((BudgetPool.scope_type == "user") & (BudgetPool.scope_id == user_id))
    if org_id is not None:
        clauses.append((BudgetPool.scope_type == "org") & (BudgetPool.scope_id == org_id))
    if not clauses:
        return []
    from sqlalchemy import or_

    return list(db.scalars(select(BudgetPool).where(or_(*clauses))))


def check_pools(db: Session, ctx, estimated_cost: Decimal) -> tuple[str, uuid.UUID] | None:
    """Pure fail-closed pool read; breaches do not commit side effects.

    Canonical writes route through ``accounting.reserve`` (which records the
    threshold event and denies). Any DB error raises 503 instead of allowing.
    """
    from tollms.core.exceptions import ServiceUnavailableError

    try:
        pools = matching_pools(
            db, key_id=ctx.key_id, user_id=ctx.user_id, org_id=getattr(ctx, "org_id", None)
        )
    except Exception:
        logger.warning("budgets: pool lookup failed (fail-closed)", exc_info=True)
        raise ServiceUnavailableError("budget pool check unavailable") from None
    estimate = usd_to_micros(estimated_cost or 0)
    for pool in sorted(pools, key=lambda p: (p.scope_type, str(p.scope_id))):
        try:
            spent = pool_spent_micros(db, pool)
        except Exception:
            logger.warning("budgets: pool spend lookup failed (fail-closed)", exc_info=True)
            raise ServiceUnavailableError("budget pool check unavailable") from None
        if spent + estimate > usd_to_micros(pool.limit_usd):
            return f"pool_limit_exceeded:{pool.scope_type}", pool.id
    return None


def check_pools_closed(
    db: Session, *, key_id=None, user_id=None, org_id=None,
    estimated_cost: Decimal,
) -> tuple[str, uuid.UUID] | None:
    """Fail-CLOSED pure pool read (no side-effect commits)."""
    from types import SimpleNamespace

    ctx = SimpleNamespace(key_id=key_id, user_id=user_id, org_id=org_id)
    return check_pools(db, ctx, estimated_cost)


def check_pools_for_request(
    db: Session, *, key_id=None, user_id=None, org_id=None,
    estimated_cost: Decimal = Decimal(0),
) -> tuple[str, uuid.UUID] | None:
    """Fail-open pool check by scope ids for context-free callers (internal seam).

    Thin adapter over :func:`check_pools` (fail-closed pure read) for the
    legacy ``/internal/v1/pool-check`` shim.
    """
    from types import SimpleNamespace

    ctx = SimpleNamespace(key_id=key_id, user_id=user_id, org_id=org_id)
    return check_pools(db, ctx, estimated_cost)


def record_reset(db: Session, pool_id: uuid.UUID) -> BudgetEvent:
    """Append a `reset` event (window rollover marker)."""
    event = BudgetEvent(pool_id=pool_id, kind="reset")
    db.add(event)
    db.commit()
    return event


def pool_balance_micros(db: Session, pool: BudgetPool) -> int:
    """limit - (ledger actuals + OPEN holds per `pool_spent_micros`).

    Negative means over cap. Settled holds are excluded (audit only).
    """
    return usd_to_micros(pool.limit_usd) - pool_spent_micros(db, pool)


#: Threshold/reset event rows older than this are hard-purged by the
#: retention sweep (pool caps themselves are never touched).
EVENT_RETENTION_DAYS = 180


def purge_old_events(db: Session, *, older_than_days: int = EVENT_RETENTION_DAYS,
                     now: datetime | None = None) -> int:
    """Hard-purge budget events past retention. Idempotent, fail-open 0."""
    from datetime import timedelta

    from sqlalchemy import delete

    moment = now or _utcnow()
    if now is not None and moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    cutoff = moment - timedelta(days=max(1, older_than_days))
    try:
        result = db.execute(
            delete(BudgetEvent).where(BudgetEvent.created_at < cutoff))
        db.commit()
        count = result.rowcount or 0
        if count:
            logger.info("budgets: purged %d old events", count)
        return count
    except Exception:
        db.rollback()
        logger.warning("budgets: event purge failed", exc_info=True)
        return 0


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def spend_snapshot_micros(
    db: Session, *, scope_type: str, scope_id: uuid.UUID,
    since: datetime | None = None, until: datetime | None = None,
) -> tuple[int, int]:
    """(ledger_micros, open_holds_micros) from canonical accounting (fail-closed)."""
    from tollms.services import accounting

    result = accounting.snapshot(
        db, scope_type=scope_type, scope_id=scope_id, since=since, until=until
    )
    return result.ledger_micros, result.open_holds_micros


def allocated_budget(db: Session, org_id: uuid.UUID) -> Decimal:
    """SUM(policy.max_budget_usd) over live org keys (NULL budgets count 0).

    Services home of the org-cap math — moved verbatim from
    ``tollms.api.keys.organization_service._allocated_budget`` so the
    budgets API domain shares one predicate instead of importing a private
    helper across API domains.
    """
    from tollms.models.api_key import ApiKey, ApiKeyPolicy

    total = db.scalar(
        select(func.coalesce(func.sum(ApiKeyPolicy.max_budget_usd), 0))
        .join(ApiKey, ApiKey.id == ApiKeyPolicy.api_key_id)
        .where(
            ApiKey.org_id == org_id, ApiKey.is_deleted.is_(False),
            ApiKey.enabled.is_(True),
        )
    )
    return Decimal(str(total or 0))
