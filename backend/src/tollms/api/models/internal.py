"""S3 internal seam: model metadata for S1 (Stage 1, same-process).

Contract: INTER_SERVICE_CONTRACTS §9/§10 (ModelEntry; per-1M Decimal-as-string
+ `pricing_pin` + `priced`). Serves registered-model prices with pin
`registered-model` — the sanctioned fail-open path when repository
intelligence is unavailable (§9: "miss => S1 uses registered-model prices,
never blocks"). Repository merge stays S4-owned per AUD-02; it is NOT
duplicated here.

# STAGE1-SEAM: same-process callers only. The HTTP cut (S1-06+) adds
X-Service-Name/Version caller checks per §3.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.core.deps import get_db
from tollms.core.exceptions import NotFoundError
from tollms.models.provider import Provider
from tollms.models.registered_model import AIModel
from tollms.services.gateway.costing import PriceSet, is_priced, pricing_pin

internal_router = APIRouter(prefix="/internal/v1", tags=["internal"])


class ModelEntryOut(BaseModel):
    model_id: str
    name: str
    provider_id: str | None = None
    provider_type: str | None = None
    primary_endpoint: str | None = None
    supported_endpoints: list[str] = []
    input_price: str
    output_price: str
    cache_read_price: str = "0"
    cache_write_price: str = "0"
    context_window: int | None = None
    max_output_tokens: int | None = None
    repository_model_key: str | None = None
    pricing_pin: str | None = None
    priced: bool = False
    capabilities: dict[str, bool] = {}


_CAPABILITY_ATTRS = (
    "supports_text", "supports_vision", "supports_audio_input",
    "supports_audio_output", "supports_image_generation",
    "supports_video_generation", "supports_tool_calling",
    "supports_reasoning", "supports_embeddings", "supports_streaming",
    "supports_ocr_extraction", "supports_text_embeddings",
    "supports_multimodal_embeddings", "supports_reranking",
)


@internal_router.get("/model-entry", response_model=ModelEntryOut)
def read_model_entry(
    model_id: uuid.UUID = Query(), db: Session = Depends(get_db)
) -> ModelEntryOut:
    """One registered model as a ModelEntry (§9). 404-oracle when unknown."""
    model = db.get(AIModel, model_id)
    if model is None or model.is_deleted:
        raise NotFoundError(f"model {model_id} not found")
    provider = db.scalar(
        select(Provider).where(Provider.id == model.provider_id)
    )
    if provider is None or provider.is_deleted or not provider.is_active:
        raise NotFoundError(f"model {model_id} not found")
    prices = PriceSet(
        input=model.input_price,
        output=model.output_price,
        cache_read=model.cache_read_price,
        cache_write=model.cache_write_price,
    )
    return ModelEntryOut(
        model_id=model.model_id,
        name=model.name,
        provider_id=str(model.provider_id),
        provider_type=provider.provider_type.value,
        primary_endpoint=model.primary_endpoint,
        supported_endpoints=list(model.supported_endpoints or []),
        input_price=str(model.input_price),
        output_price=str(model.output_price),
        cache_read_price=str(model.cache_read_price),
        cache_write_price=str(model.cache_write_price),
        context_window=model.context_window,
        max_output_tokens=model.max_output_tokens,
        repository_model_key=model.repository_model_key,
        pricing_pin=pricing_pin(None),
        priced=is_priced(prices),
        capabilities={attr: bool(getattr(model, attr)) for attr in _CAPABILITY_ATTRS},
    )
