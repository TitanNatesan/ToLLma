"""Budget pool endpoints. No business logic; no services.* engine imports."""

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from tollms.api.budgets import service
from tollms.api.budgets.schemas import PoolEventRead, PoolIn, PoolPatch, PoolRead
from tollms.core.deps import get_db
from tollms.core.security import require_active_user
from tollms.models.user import User

router = APIRouter(prefix="/api/v1/budgets", tags=["budgets"])


@router.post("/pools", response_model=PoolRead, status_code=201)
def create_pool(
    data: PoolIn, db: Session = Depends(get_db), user: User = Depends(require_active_user)
) -> PoolRead:
    return PoolRead(**service.create_pool(db, data, user.id))


@router.get("/pools", response_model=list[PoolRead])
def list_pools(
    db: Session = Depends(get_db), user: User = Depends(require_active_user)
) -> list[PoolRead]:
    return [PoolRead(**row) for row in service.list_pools(db, user.id)]


@router.get("/pools/{pool_id}", response_model=PoolRead)
def get_pool(
    pool_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(require_active_user)
) -> PoolRead:
    return PoolRead(**service.get_pool(db, pool_id, user.id))


@router.patch("/pools/{pool_id}", response_model=PoolRead)
def patch_pool(
    pool_id: uuid.UUID,
    data: PoolPatch,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> PoolRead:
    return PoolRead(**service.patch_pool(db, pool_id, data, user.id))


@router.delete("/pools/{pool_id}", status_code=204)
def delete_pool(
    pool_id: uuid.UUID, db: Session = Depends(get_db), user: User = Depends(require_active_user)
) -> None:
    service.delete_pool(db, pool_id, user.id)


@router.get("/pools/{pool_id}/events", response_model=list[PoolEventRead])
def list_events(
    pool_id: uuid.UUID,
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> list[PoolEventRead]:
    return service.list_events(db, pool_id, user.id, limit=limit)
