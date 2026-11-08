"""Embedding registry endpoints. Reads are session-gated (deployment_ref is
platform-admin-only); writes are platform-admin only."""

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
from tollms.core.security import platform_admin_required, require_active_user
from tollms.models.user import PlatformRole, User

router = APIRouter(prefix="/api/v1/embedding-models", tags=["embedding-models"])


def _read(row: dict, user: User) -> EmbeddingModelRead:
    """Deployment connection details never leave the platform-admin boundary."""
    if user.platform_role != PlatformRole.PLATFORM_ADMIN:
        row = {**row, "deployment_ref": None}
    return EmbeddingModelRead(**row)


@router.post("", response_model=EmbeddingModelRead, status_code=201)
def create_model(
    data: EmbeddingModelIn, db: Session = Depends(get_db),
    user: User = Depends(platform_admin_required),
) -> EmbeddingModelRead:
    return EmbeddingModelRead(**service.create_model(db, data))


@router.get("", response_model=list[EmbeddingModelRead])
def list_models(
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> list[EmbeddingModelRead]:
    return [_read(row, user) for row in service.list_models(db)]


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
    return _read(service.get_model(db, model_id), user)


@router.patch("/{model_id}", response_model=EmbeddingModelRead)
def patch_model(
    model_id: uuid.UUID, data: EmbeddingModelPatch,
    db: Session = Depends(get_db),
    user: User = Depends(platform_admin_required),
) -> EmbeddingModelRead:
    return EmbeddingModelRead(**service.patch_model(db, model_id, data))


@router.delete("/{model_id}", status_code=204)
def delete_model(
    model_id: uuid.UUID, db: Session = Depends(get_db),
    user: User = Depends(platform_admin_required),
) -> None:
    service.delete_model(db, model_id)
