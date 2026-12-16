"""Memory routes: CRUD + correction + recall-preview. No business logic."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from tollms.api.memory import service
from tollms.api import rate_limits
from tollms.api.memory.schemas import (
    MemoryCorrectIn,
    MemoryCreate,
    MemoryRead,
    MemoryReembedIn,
    MemoryReembedRead,
    MemoryRollbackIn,
    MemoryRollbackRead,
    RecallHit,
    RecallPreviewIn,
    RecallPreviewOut,
)
from tollms.core.deps import get_db
from tollms.core.security import require_active_user
from tollms.models.user import User

router = APIRouter(prefix="/api/v1/memory", tags=["memory"])


@router.post("", response_model=MemoryRead, status_code=201)
def create_fact(
    data: MemoryCreate, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.mutation("memory:create")),
) -> MemoryRead:
    return MemoryRead(**service.create_memory(db, data, user.id))


@router.get("", response_model=list[MemoryRead])
def list_facts(
    response: Response, scope_type: str, scope_id: uuid.UUID,
    status: str | None = None,
    include_sensitive: bool = False, consent: bool = False,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = None, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> list[MemoryRead]:
    rows, next_cursor = service.list_memories(
        db, user.id, scope_type=scope_type, scope_id=scope_id,
        status=status, limit=limit, cursor=cursor,
        include_sensitive=include_sensitive, consent=consent)
    if next_cursor is not None:
        response.headers["X-Next-Cursor"] = next_cursor
    return [MemoryRead(**row) for row in rows]


@router.post("/recall-preview", response_model=RecallPreviewOut)
def recall_preview(
    data: RecallPreviewIn, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> RecallPreviewOut:
    out = service.recall_preview(db, data, user.id)
    return RecallPreviewOut(
        hits=[h if isinstance(h, RecallHit) else RecallHit(**h)
              for h in out["hits"]],
        refs_only=out.get("refs_only", False),
    )




@router.post("/{fact_id}/reembed", response_model=MemoryReembedRead)
def reembed_fact(
    fact_id: uuid.UUID, data: MemoryReembedIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.high_risk("memory:mutate")),
) -> MemoryReembedRead:
    return MemoryReembedRead(**service.reembed_fact(
        db, fact_id, user.id, data.to_model_id))


@router.post("/{fact_id}/rollback", response_model=MemoryRollbackRead)
def rollback_fact(
    fact_id: uuid.UUID, data: MemoryRollbackIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.high_risk("memory:mutate")),
) -> MemoryRollbackRead:
    return MemoryRollbackRead(**service.rollback_fact(
        db, fact_id, user.id, data.to_model_id))

@router.get("/{fact_id}", response_model=MemoryRead)
def get_fact(
    fact_id: uuid.UUID,
    include_sensitive: bool = False, consent: bool = False,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> MemoryRead:
    return MemoryRead(**service.get_memory(
        db, fact_id, user.id,
        include_sensitive=include_sensitive, consent=consent))


@router.post("/{fact_id}/correct", response_model=MemoryRead, status_code=201)
def correct_fact(
    fact_id: uuid.UUID, data: MemoryCorrectIn,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.high_risk("memory:mutate")),
) -> MemoryRead:
    return MemoryRead(**service.correct_memory(db, fact_id, data, user.id))


@router.delete("/{fact_id}", response_model=MemoryRead)
def delete_fact(
    fact_id: uuid.UUID, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.high_risk("memory:mutate")),
) -> MemoryRead:
    return MemoryRead(**service.delete_memory(db, fact_id, user.id))


