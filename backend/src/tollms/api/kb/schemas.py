"""KB request/response models. Never ORM classes; no service imports."""

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class KBIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    embedding_model_id: uuid.UUID
    chunking_config: dict = Field(default_factory=dict)
    retrieval_config: dict = Field(default_factory=dict)
    owner_org_id: uuid.UUID | None = None
    retention_days: int | None = Field(default=None, gt=0)


class KBPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    retrieval_config: dict | None = None
    chunking_config: dict | None = None
    retention_days: int | None = Field(default=None, gt=0)


class KBRead(BaseModel):
    id: uuid.UUID
    name: str
    owner_user_id: uuid.UUID | None = None
    owner_org_id: uuid.UUID | None = None
    embedding_model_id: uuid.UUID
    chunking_config: dict = Field(default_factory=dict)
    retrieval_config: dict = Field(default_factory=dict)
    retention_days: int | None = None
    dual_write_model_id: uuid.UUID | None = None
    created_at: datetime
    updated_at: datetime


class RetrievalConfigRead(BaseModel):
    kb_id: uuid.UUID
    retrieval_config: dict = Field(default_factory=dict)


class RetrievalConfigPatch(BaseModel):
    retrieval_config: dict


class DocumentRead(BaseModel):
    id: uuid.UUID
    kb_id: uuid.UUID
    filename: str
    mime: str
    size_bytes: int
    content_hash: str
    version_no: int
    status: str
    error: str | None = None
    provenance: dict | None = None
    created_at: datetime
    updated_at: datetime


class DocumentUploadOut(BaseModel):
    document_id: uuid.UUID
    version_no: int
    job_id: uuid.UUID
    status: str


class ReindexOut(BaseModel):
    document_id: uuid.UUID
    job_id: uuid.UUID
    status: str


class MigrationStartIn(BaseModel):
    to_model_id: uuid.UUID


class MigrationRead(BaseModel):
    id: uuid.UUID
    kb_id: uuid.UUID
    from_model_id: uuid.UUID
    to_model_id: uuid.UUID
    state: str
    total_chunks: int
    indexed_chunks: int
    validation: dict | None = None
    dual_write: bool = False
    cut_over_at: datetime | None = None


class JobRead(BaseModel):
    id: uuid.UUID
    doc_id: uuid.UUID
    stage: str
    state: str
    attempt: int
    error: str | None = None
    last_error: str | None = None
    next_attempt_at: datetime | None = None
    updated_at: datetime


class RetrieveTestIn(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    top_k: int = Field(default=8, ge=1, le=50)
    score_threshold: float | None = Field(default=None, ge=0)
    filters: dict = Field(default_factory=dict)


class CitationOut(BaseModel):
    kb_id: str
    doc_id: str
    chunk_id: str
    chunk_no: int | None = None
    score: float
    page_no: int | None = None
    section: str | None = None
    text: str | None = None


class RetrieveTestOut(BaseModel):
    kb_id: str
    citations: list[CitationOut] = Field(default_factory=list)
    latency_ms: float
    model_key: str
    refs_only: bool = False
