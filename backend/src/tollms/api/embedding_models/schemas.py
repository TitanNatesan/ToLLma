"""Embedding registry DTOs. Rows are created via this API only (no seed)."""

import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field


class EmbeddingModelIn(BaseModel):
    model_key: str = Field(min_length=1, max_length=128)
    provider: str = "local"
    version: str = Field(default="1", max_length=32)
    deployment_ref: str | None = None
    dimensions: int | None = Field(default=None, gt=0)
    modalities: list[str] | None = None
    metric: str = "cosine"
    encoding_format: str = "float"
    query_prefix: str = ""
    doc_prefix: str = ""
    normalize: bool = True
    max_input_chars: int | None = Field(default=None, gt=0)
    max_batch: int | None = Field(default=None, gt=0)
    scope: str = "platform"
    status: str = "disabled"
    price_per_million: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))


class EmbeddingModelPatch(BaseModel):
    deployment_ref: str | None = None
    dimensions: int | None = Field(default=None, gt=0)
    modalities: list[str] | None = None
    metric: str | None = None
    encoding_format: str | None = None
    query_prefix: str | None = None
    doc_prefix: str | None = None
    normalize: bool | None = None
    max_input_chars: int | None = Field(default=None, gt=0)
    max_batch: int | None = Field(default=None, gt=0)
    scope: str | None = None
    status: str | None = None
    price_per_million: Decimal | None = Field(default=None, ge=Decimal("0"))


class EmbeddingModelRead(BaseModel):
    id: uuid.UUID
    model_key: str
    provider: str
    version: str
    deployment_ref: str | None
    dimensions: int | None
    modalities: list[str]
    metric: str
    encoding_format: str
    query_prefix: str
    doc_prefix: str
    normalize: bool
    max_input_chars: int | None
    max_batch: int | None
    scope: str
    status: str
    is_active: bool
    price_per_million: Decimal
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


TEST_TEXT_MAX_CHARS = 2000  # probe cap: one tiny input, abuse-bounded by auth


class EmbeddingTestIn(BaseModel):
    text: str = Field(min_length=1, max_length=TEST_TEXT_MAX_CHARS)


class EmbeddingTestRead(BaseModel):
    dims: int
    latency_ms: float
    model_key: str
