"""Embedding endpoints. Reads are session-gated (deployment connection
details stay platform-admin-only); platform writes are platform-admin only,
owned-row writes are owner only (404 oracle cross-owner)."""

import uuid

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from tollms.api.embedding_models import service
from tollms.api.embedding_models.schemas import (
    EmbeddingModelIn,
    EmbeddingModelPatch,
    EmbeddingModelRead,
    EmbeddingTestIn,
    EmbeddingTestRead,
)
from tollms.core.deps import get_db
from tollms.core.security import require_active_user
from tollms.models.user import PlatformRole, User

router = APIRouter(prefix="/api/v1/embedding-models", tags=["embedding-models"])


def _is_admin(user: User) -> bool:
    return user.platform_role == PlatformRole.PLATFORM_ADMIN


def _read(row: dict, user: User) -> EmbeddingModelRead:
    """Deployment connection details never leave the platform-admin boundary."""
    if user.platform_role != PlatformRole.PLATFORM_ADMIN:
        row = {**row, "deployment_ref": None}
    return EmbeddingModelRead(**row)


@router.post("", response_model=EmbeddingModelRead, status_code=201)
def create_model(
    data: EmbeddingModelIn, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> EmbeddingModelRead:
    return EmbeddingModelRead(**service.create_model(
        db, data, user_id=user.id, is_admin=_is_admin(user)))


@router.get("", response_model=list[EmbeddingModelRead])
def list_models(
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> list[EmbeddingModelRead]:
    return [_read(row, user) for row in service.list_models(
        db, user_id=user.id, is_admin=_is_admin(user))]


@router.get("/default", response_model=EmbeddingModelRead)
def get_default(
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> EmbeddingModelRead:
    return _read(service.get_model_by_key(db, service.platform_default_key()), user)


@router.post("/{model_key}/test", response_model=EmbeddingTestRead)
async def test_model(
    model_key: str, data: EmbeddingTestIn, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> EmbeddingTestRead:
    # Session JWT only — the internal Bearer token for POST /v1/embed must
    # never reach browsers; this probe reuses the same engine server-side.
    result = await service.test_embedding(
        db, model_key, data.text, user_id=str(user.id))
    return EmbeddingTestRead(**result)


@router.get("/{model_id}", response_model=EmbeddingModelRead)
def get_model(
    model_id: uuid.UUID, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> EmbeddingModelRead:
    return _read(service.get_model(
        db, model_id, user_id=user.id, is_admin=_is_admin(user)), user)


@router.patch("/{model_id}", response_model=EmbeddingModelRead)
def patch_model(
    model_id: uuid.UUID, data: EmbeddingModelPatch,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> EmbeddingModelRead:
    return EmbeddingModelRead(**service.patch_model(
        db, model_id, data, user_id=user.id, is_admin=_is_admin(user)))


@router.delete("/{model_id}", status_code=204)
def delete_model(
    model_id: uuid.UUID, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> None:
    service.delete_model(db, model_id, user_id=user.id, is_admin=_is_admin(user))
