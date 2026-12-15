"""Internal provider-metadata seam for the gateway (internal callers
only, guarded by ``require_internal_auth``).

Exposes only non-secret provider facts (id, name, type, liveness).
Credentials are NEVER included here: ``decrypted_credentials`` stays
platform-internal and no credential material crosses this seam.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from tollms.api.internal_auth import require_internal_auth
from tollms.core.deps import get_db
from tollms.core.exceptions import NotFoundError
from tollms.models.provider import Provider

internal_router = APIRouter(prefix="/internal/v1", tags=["internal"])


class ProviderEntryOut(BaseModel):
    provider_id: str
    name: str
    provider_type: str
    is_active: bool


@internal_router.get("/provider-entry", response_model=ProviderEntryOut)
def read_provider_entry(
    _: None = Depends(require_internal_auth),
    provider_id: uuid.UUID = Query(), db: Session = Depends(get_db)
) -> ProviderEntryOut:
    """One provider's non-secret facts. 404-oracle when unknown/deleted."""
    provider = db.get(Provider, provider_id)
    if provider is None or provider.is_deleted:
        raise NotFoundError(f"provider {provider_id} not found")
    return ProviderEntryOut(
        provider_id=str(provider.id),
        name=provider.name,
        provider_type=provider.provider_type.value,
        is_active=bool(provider.is_active),
    )
