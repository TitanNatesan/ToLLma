"""Budget pool CRUD + event ledger reads (V2 2.5).

Owner scoping: user pools bind to the caller; key pools to the caller's key;
org pools to an org the caller belongs to (404-oracle otherwise); agent scope
is rejected by this API (422) — agent runs gate against user/org pools, not
API-created agent pools. Events are append-only — no update/delete.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.api.budgets.schemas import PoolIn, PoolPatch
from tollms.core.exceptions import NotFoundError, ValidationError
from tollms.models.budgets import BudgetEvent, BudgetPool
from tollms.services.budgets import pools as pool_engine

logger = logging.getLogger(__name__)


def _scope_visible(db: Session, scope_type: str, scope_id: uuid.UUID, caller_id: uuid.UUID) -> None:
    """404-oracle on foreign scopes (no existence leak)."""
    if scope_type == "user":
        if scope_id != caller_id:
            raise NotFoundError(f"budget pool scope {scope_id} not found")
    elif scope_type == "key":
        from tollms.api.keys import service as key_service

        try:
            key_service.get_key(db, scope_id, caller_id)
        except NotFoundError:
            try:
                from tollms.api.keys import organization_service as org_keys

                org_keys.get_org_key(db, caller_id, scope_id)
            except NotFoundError:
                raise NotFoundError(f"budget pool scope {scope_id} not found") from None
    elif scope_type == "org":
        from tollms.api.orgs.common.guards import _member_org

        try:
            _member_org(db, scope_id, caller_id)
        except Exception as exc:
            if isinstance(exc, NotFoundError):
                raise
            raise NotFoundError(f"budget pool scope {scope_id} not found") from exc
    elif scope_type == "agent":
        raise ValidationError("agent pools arrive with agents (P4)")
    else:
        raise ValidationError(f"unknown scope_type: {scope_type!r}")


def _require_pool_write(
    db: Session, scope_type: str, scope_id: uuid.UUID, caller_id: uuid.UUID,
) -> None:
    """Write gate mirroring ``agents._require_role(..., "editor")``: user
    scopes pass only their owner; key scopes pass key visibility; org scopes
    require the ``Budgets.Update`` perm (root included) — mere members stay
    read-only. Denials are the 404-oracle; reads stay member-visible via
    :func:`_scope_visible`."""
    if scope_type == "user":
        if scope_id != caller_id:
            raise NotFoundError(f"budget pool scope {scope_id} not found")
        return
    if scope_type == "org":
        from tollms.api.orgs.common.guards import _member_org, _require_perm

        org, mem = _member_org(db, scope_id, caller_id)
        _require_perm(db, org, mem, caller_id, "Budgets.Update")
        return
    _scope_visible(db, scope_type, scope_id, caller_id)


def _read(db: Session, pool: BudgetPool) -> dict:
    spent = pool_engine.pool_spent_micros(db, pool)
    return {
        "id": pool.id, "scope_type": pool.scope_type, "scope_id": pool.scope_id,
        "window": pool.window, "limit_usd": pool.limit_usd,
        "notify_at_pct": pool.notify_at_pct, "spent_micros": spent,
        "balance_micros": pool_engine.usd_to_micros(pool.limit_usd) - spent,
        "created_at": pool.created_at, "updated_at": pool.updated_at,
    }


def create_pool(db: Session, data: PoolIn, caller_id: uuid.UUID) -> dict:
    _require_pool_write(db, data.scope_type, data.scope_id, caller_id)
    exists = db.scalar(
        select(BudgetPool).where(
            BudgetPool.scope_type == data.scope_type,
            BudgetPool.scope_id == data.scope_id,
            BudgetPool.window == data.window,
        )
    )
    if exists is not None:
        raise ValidationError("a pool already exists for this scope and window")
    pool = BudgetPool(
        scope_type=data.scope_type, scope_id=data.scope_id, window=data.window,
        limit_usd=data.limit_usd, notify_at_pct=data.notify_at_pct,
    )
    db.add(pool)
    db.commit()
    db.refresh(pool)
    logger.info("budget pool created: %s (%s)", pool.id, pool.scope_type)
    return _read(db, pool)


def list_pools(db: Session, caller_id: uuid.UUID) -> list[dict]:
    """Pools visible to the caller (own user/key scopes + ACTIVE-member orgs)."""
    from tollms.models.api_key import ApiKey
    from tollms.models.organization import Membership, MembershipState

    org_ids = set(
        db.scalars(
            select(Membership.org_id).where(
                Membership.user_id == caller_id, Membership.is_deleted.is_(False),
                Membership.state == MembershipState.ACTIVE.value,
            )
        )
    )
    key_ids = set(
        db.scalars(
            select(ApiKey.id).where(
                ApiKey.user_id == caller_id, ApiKey.is_deleted.is_(False)
            )
        )
    )
    pools = list(db.scalars(select(BudgetPool).order_by(BudgetPool.created_at.desc())))
    visible = [
        p for p in pools
        if (p.scope_type == "user" and p.scope_id == caller_id)
        or (p.scope_type == "key" and p.scope_id in key_ids)
        or (p.scope_type == "org" and p.scope_id in org_ids)
    ]
    return [_read(db, p) for p in visible]


def get_pool(db: Session, pool_id: uuid.UUID, caller_id: uuid.UUID) -> dict:
    pool = db.get(BudgetPool, pool_id)
    if pool is None:
        raise NotFoundError(f"budget pool {pool_id} not found")
    _scope_visible(db, pool.scope_type, pool.scope_id, caller_id)
    return _read(db, pool)


def patch_pool(db: Session, pool_id: uuid.UUID, data: PoolPatch, caller_id: uuid.UUID) -> dict:
    pool = db.get(BudgetPool, pool_id)
    if pool is None:
        raise NotFoundError(f"budget pool {pool_id} not found")
    _require_pool_write(db, pool.scope_type, pool.scope_id, caller_id)
    if data.limit_usd is not None:
        pool.limit_usd = data.limit_usd
    if data.notify_at_pct is not None:
        pool.notify_at_pct = data.notify_at_pct
    db.commit()
    db.refresh(pool)
    return _read(db, pool)


def delete_pool(db: Session, pool_id: uuid.UUID, caller_id: uuid.UUID) -> None:
    pool = db.get(BudgetPool, pool_id)
    if pool is None:
        raise NotFoundError(f"budget pool {pool_id} not found")
    _require_pool_write(db, pool.scope_type, pool.scope_id, caller_id)
    db.delete(pool)  # events cascade; settled history lives in the ledgers
    db.commit()
    logger.info("budget pool deleted: %s", pool_id)


def list_events(
    db: Session, pool_id: uuid.UUID, caller_id: uuid.UUID, *, limit: int = 100
) -> list[BudgetEvent]:
    pool = db.get(BudgetPool, pool_id)
    if pool is None:
        raise NotFoundError(f"budget pool {pool_id} not found")
    _scope_visible(db, pool.scope_type, pool.scope_id, caller_id)
    return list(
        db.scalars(
            select(BudgetEvent)
            .where(BudgetEvent.pool_id == pool.id)
            .order_by(BudgetEvent.created_at.desc())
            .limit(max(1, min(limit, 500)))
        )
    )
