"""Memory DTOs. Field names mirror contracts §8."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, model_validator


class MemoryCreate(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    scope_type: str = Field(pattern="^(user|org|agent)$")
    scope_id: uuid.UUID
    content: str = Field(min_length=1)
    importance: float = Field(default=0.5, ge=0, le=1)
    expires_at: datetime | None = None
    provenance: dict = Field(default_factory=dict)
    agent_id: uuid.UUID | None = None
    sensitive: bool = False
    consent: bool = False


class MemoryCorrectIn(BaseModel):
    content: str = Field(min_length=1)
    importance: float | None = Field(default=None, ge=0, le=1)
    consent: bool = False


class MemoryRead(BaseModel):
    id: uuid.UUID
    scope_type: str
    scope_id: uuid.UUID
    agent_id: uuid.UUID | None
    content: str
    importance: float
    expires_at: datetime | None
    provenance: dict
    supersedes_id: uuid.UUID | None
    status: str
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class RecallPreviewIn(BaseModel):
    scope_type: str = Field(pattern="^(user|org|agent)$")
    scope_id: uuid.UUID
    query: str = Field(min_length=1)
    top_k: int = Field(default=8, ge=1, le=50)
    include_sensitive: bool = False
    consent: bool = False


class RecallHit(BaseModel):
    fact_id: uuid.UUID
    score: float
    content: str | None
    importance: float


class RecallPreviewOut(BaseModel):
    hits: list[RecallHit]
    refs_only: bool = False


class MemoryReembedIn(BaseModel):
    to_model_id: uuid.UUID

    @model_validator(mode="before")
    @classmethod
    def _alias_model_field(cls, data):
        if isinstance(data, dict) and "to_model_id" not in data:
            for alt in ("embedding_model_id", "model_id"):
                if data.get(alt) is not None:
                    return {**data, "to_model_id": data[alt]}
        return data


class MemoryRollbackIn(BaseModel):
    to_model_id: uuid.UUID

    @model_validator(mode="before")
    @classmethod
    def _alias_model_field(cls, data):
        if isinstance(data, dict) and "to_model_id" not in data:
            for alt in ("embedding_model_id", "model_id"):
                if data.get(alt) is not None:
                    return {**data, "to_model_id": data[alt]}
        return data


class MemoryReembedRead(BaseModel):
    fact_id: uuid.UUID
    embedding_model_id: uuid.UUID
    collection_name: str
    indexing_status: str


class MemoryRollbackRead(BaseModel):
    fact_id: uuid.UUID
    embedding_model_id: uuid.UUID
    stale_rows: int
