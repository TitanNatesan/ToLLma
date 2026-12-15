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
from decimal import Decimal, ROUND_CEILING

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tollms.models.budgets import BudgetEvent, BudgetHold, BudgetPool

logger = logging.getLogger(__name__)

MICROS_PER_USD = Decimal(1_000_000)
# Spend counts OPEN holds only. Settled rows stay in the table for audit but
# their actuals already live in the ledgers — counting them double-bills.
OPEN_HOLD_STATUSES = ("held",)
#: Back-compat alias (settled excluded from spend since the P2 double-count fix).
HELD_STATUSES = OPEN_HOLD_STATUSES


def usd_to_micros(amount: Decimal | float | int | str) -> int:
    """USD -> integer micro-USD, rounded up so a sub-micro estimate never under-counts.

    Same ceiling polarity as gateway ``limits._to_micros``: the Valkey gate
    reserves ``ceil`` while pools previously truncated (banker's), so a
    fractional-micro estimate reserved 1 micro at the gate but counted 0 in
    pool spend. Exact-micro values are unchanged by the ceiling.
    """
    return int((Decimal(str(amount)) * MICROS_PER_USD).to_integral_value(rounding=ROUND_CEILING))


def window_start(pool: BudgetPool, *, now: datetime | None = None) -> datetime | None:
    """First billable instant for a pool's window (None = all-time rolling)."""
    if pool.window == "calendar_month":
        moment = now or _utcnow()
        return moment.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return None


def pool_spent_micros(db: Session, pool: BudgetPool) -> int:
    """Ledger actuals in-window + OPEN holds, for one pool scope (micro-USD).

    Single chat calls write no hold row, so scope ledgers are included — the
    pool sees every dollar the key/user/org spent, never a parallel truth.
    Settled holds are excluded (audit only): their actuals already live in
    the ledgers.
    """
    since = window_start(pool)
    return holds_spent_micros(db, pool.scope_type, pool.scope_id, since=since) + _ledger_spent_micros(
        db, pool.scope_type, pool.scope_id, since=since
    )


def holds_spent_micros(
    db: Session, scope_type: str, scope_id: uuid.UUID, *, since: datetime | None = None
) -> int:
    """Outstanding (OPEN) hold reservations for one scope (micro-USD).

    Settled/refunded/expired rows are audit history, never spend.
    """
    stmt = select(func.coalesce(func.sum(BudgetHold.amount_micros), 0)).where(
        BudgetHold.scope_type == scope_type,
        BudgetHold.scope_id == scope_id,
        BudgetHold.status.in_(OPEN_HOLD_STATUSES),
    )
    if since is not None:
        stmt = stmt.where(BudgetHold.created_at >= since)
    total = db.scalar(stmt)
    return int(total or 0)


def _ledger_spent_micros(
    db: Session, scope_type: str, scope_id: uuid.UUID, *, since: datetime | None = None
) -> int:
    """Stored ledger spend for one scope in-window (micro-USD). Never raises (0 on error)."""
    try:
        from tollms.models.api_key import ApiRequestLog
        from tollms.models.request_log import RequestLog

        if scope_type == "key":
            api_q = select(func.coalesce(func.sum(ApiRequestLog.cost), 0)).where(
                ApiRequestLog.api_key_id == scope_id
            )
            chat_q = select(func.coalesce(func.sum(RequestLog.total_cost), 0)).where(
                RequestLog.api_key_id == scope_id
            )
        elif scope_type == "user":
            api_q = select(func.coalesce(func.sum(ApiRequestLog.cost), 0)).where(
                ApiRequestLog.user_id == scope_id
            )
            chat_q = select(func.coalesce(func.sum(RequestLog.total_cost), 0)).where(
                RequestLog.user_id == scope_id
            )
        elif scope_type == "org":
            api_q = select(func.coalesce(func.sum(ApiRequestLog.cost), 0)).where(
                ApiRequestLog.org_id == scope_id
            )
            chat_q = select(func.coalesce(func.sum(RequestLog.total_cost), 0)).where(
                RequestLog.org_id == scope_id
            )
        else:  # agent scope: no ledger rows carry this scope; holds only
            return 0
        if since is not None:
            api_q = api_q.where(ApiRequestLog.created_at >= since)
            chat_q = chat_q.where(RequestLog.created_at >= since)
        total = db.execute(select(api_q.scalar_subquery() + chat_q.scalar_subquery())).scalar()
        return usd_to_micros(total or 0)
    except Exception:
        logger.warning("budgets: ledger spend lookup failed", exc_info=True)
        return 0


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
    """(reason, pool_id) when a covering pool is breached, else None.

    Called inside the ordered key-policy gate (spend position, before Valkey
    limits). Writes one `threshold_exceeded` event per breach. Fail-open:
    any DB error returns None — the Valkey limits remain the live gate.
    """
    try:
        pools = matching_pools(
            db, key_id=ctx.key_id, user_id=ctx.user_id, org_id=getattr(ctx, "org_id", None)
        )
    except Exception:
        logger.warning("budgets: pool lookup failed (fail-open)", exc_info=True)
        return None
    estimate = usd_to_micros(estimated_cost or 0)
    for pool in sorted(pools, key=lambda p: (p.scope_type, str(p.scope_id))):
        try:
            spent = pool_spent_micros(db, pool)
            if spent + estimate > usd_to_micros(pool.limit_usd):
                db.add(BudgetEvent(pool_id=pool.id, kind="threshold_exceeded"))
                db.commit()
                logger.info("budgets: pool breached: %s (%s)", pool.id, pool.scope_type)
                return f"pool_limit_exceeded:{pool.scope_type}", pool.id
        except Exception:
            logger.warning("budgets: pool check failed (fail-open)", exc_info=True)
            try:
                db.rollback()
            except Exception:
                pass
    return None


def check_pools_closed(
    db: Session, *, key_id=None, user_id=None, org_id=None,
    estimated_cost: Decimal,
) -> tuple[str, uuid.UUID] | None:
    """Fail-CLOSED pool check for NEW session-billed paths (agent session
    runs, embedding probe). Same breach semantics as :func:`check_pools`, but
    any lookup failure raises 503 instead of allowing unseen spend — a pool
    position that cannot be read must deny, never permit. :func:`check_pools`
    keeps its pre-existing fail-open behavior (gateway legacy); new paths opt
    in here. Breach still appends one ``threshold_exceeded`` event (best
    effort: a failed event write never un-denies the breach).
    """
    from tollms.core.exceptions import ServiceUnavailableError

    try:
        pools = matching_pools(
            db, key_id=key_id, user_id=user_id, org_id=org_id)
    except Exception:
        logger.warning("budgets: pool lookup failed (fail-closed)", exc_info=True)
        raise ServiceUnavailableError("budget pool check unavailable") from None
    estimate = usd_to_micros(estimated_cost or 0)
    for pool in sorted(pools, key=lambda p: (p.scope_type, str(p.scope_id))):
        try:
            spent = pool_spent_micros(db, pool)
        except Exception:
            logger.warning("budgets: pool spend lookup failed (fail-closed)",
                           exc_info=True)
            raise ServiceUnavailableError("budget pool check unavailable") from None
        if spent + estimate > usd_to_micros(pool.limit_usd):
            try:
                db.add(BudgetEvent(pool_id=pool.id, kind="threshold_exceeded"))
                db.commit()
            except Exception:
                logger.warning("budgets: breach event write failed", exc_info=True)
                try:
                    db.rollback()
                except Exception:
                    pass
            logger.info("budgets: pool breached (fail-closed): %s (%s)",
                        pool.id, pool.scope_type)
            return f"pool_limit_exceeded:{pool.scope_type}", pool.id
    return None


def check_pools_for_request(
    db: Session, *, key_id=None, user_id=None, org_id=None,
    estimated_cost: Decimal = Decimal(0),
) -> tuple[str, uuid.UUID] | None:
    """Fail-open pool check by scope ids for context-free callers (internal seam).

    Thin adapter over :func:`check_pools`: builds the same scope view a
    ``KeyContext`` carries (key + user + org), so ``/internal/v1/pool-check``
    reports exactly the gateway gate's verdict. Polarity is unchanged:
    FAIL-OPEN (a DB failure reads as "no breach" because the Valkey limits stay
    the live gate). New session-billed paths use :func:`check_pools_closed`.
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
    since: datetime | None = None,
) -> tuple[int, int]:
    """(ledger_micros, open_holds_micros) for one scope. platform spend seam.

    Same dual-ledger SUM + OPEN-holds math as pool_spent_micros, exposed for
    the internal spend-snapshot endpoint. Fail-open (0, 0): a snapshot read
    never breaks the spend gate (fail polarity lives in the caller).
    """
    try:
        return (
            _ledger_spent_micros(db, scope_type, scope_id, since=since),
            holds_spent_micros(db, scope_type, scope_id, since=since),
        )
    except Exception:
        db.rollback()
        logger.warning("budgets: spend snapshot failed", exc_info=True)
        return 0, 0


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
