"""Knowledge bases (V2 Phase 4, KB remainder of roadmap P2): corpora + docs + chunks + jobs.

Canonical names/columns per ERD §§6-9 + API contracts §4:
- ``KnowledgeBase``: owner XOR, ``embedding_model_id`` read pin,
  ``chunking_config``/``retrieval_config`` JSONB, ``retention_days`` (NULL =
  org default; honored by the retention sweep), ``dual_write_model_id``
  (dual-write flag during an embedding migration; NULL otherwise).
  Soft-delete keeps picker history.
- ``KbDocument``: versioned rows — same ``(kb_id, filename)`` re-upload =
  new row, ``version_no`` +1. ``content_hash`` (SHA-256) dedups identical
  bytes: ``UNIQUE(kb_id, content_hash)``. ``provenance`` records the source
  (``{source, url?, actor?}``). No soft-delete: ``status='purged'`` tombstone
  + ``storage_deleted_at`` two-phase object mark instead (ERD purge order).
- ``KbChunk``: EXACT ERD §8 — ``doc_id, chunk_no`` UQ, ``chars`` (PG is the
  text source; vectors live ONLY in Qdrant), ``token_count``, ``metadata_``,
  ``status`` for the CURRENT read model. NO point columns: per-model points
  live in ``kb_chunk_embeddings`` (P3, FKs tightened here).
- ``KbIngestJob``: persist-state pipeline
  ``queued -> upload -> extract -> chunk -> embed -> index -> done``
  (``failed`` terminal). ``idempotency_key`` UQ (replay returns the existing
  job, never new rows). ``attempt`` counts claims for restart reclaim
  (stale ``running``-adjacent stages are reclaimable by ``updated_at``).
  ``state``/``last_error`` are read aliases for ERD-named callers.
"""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tollms.db.base import SoftDeleteMixin, TimestampedModel

if TYPE_CHECKING:
    from tollms.models.embedding_mappings import KbChunkEmbedding, KbEmbeddingMigration

DOC_UPLOADED = "uploaded"
DOC_EXTRACTING = "extracting"
DOC_CHUNKING = "chunking"
DOC_EMBEDDING = "embedding"
DOC_READY = "ready"
DOC_FAILED = "failed"
DOC_PURGED = "purged"
DOC_STATUSES = (
    DOC_UPLOADED, DOC_EXTRACTING, DOC_CHUNKING, DOC_EMBEDDING,
    DOC_READY, DOC_FAILED, DOC_PURGED,
)

CHUNK_PENDING = "pending"
CHUNK_EMBEDDED = "embedded"
CHUNK_FAILED = "failed"
CHUNK_STATUSES = (CHUNK_PENDING, CHUNK_EMBEDDED, CHUNK_FAILED)

JOB_QUEUED = "queued"
JOB_UPLOAD = "upload"
JOB_EXTRACT = "extract"
JOB_CHUNK = "chunk"
JOB_EMBED = "embed"
JOB_INDEX = "index"
JOB_DONE = "done"
JOB_FAILED = "failed"
JOB_STAGES = (
    JOB_QUEUED, JOB_UPLOAD, JOB_EXTRACT, JOB_CHUNK,
    JOB_EMBED, JOB_INDEX, JOB_DONE, JOB_FAILED,
)
JOB_TERMINAL = (JOB_DONE, JOB_FAILED)


class KnowledgeBase(SoftDeleteMixin, TimestampedModel):
    """RAG corpus; retrieval-configured; read pin selects the vector space."""

    __tablename__ = "knowledge_bases"
    __table_args__ = (
        CheckConstraint(
            "(owner_user_id IS NULL) <> (owner_org_id IS NULL)",
            name="ck_knowledge_bases_owner_xor",
        ),
        CheckConstraint(
            "retention_days IS NULL OR retention_days > 0",
            name="ck_knowledge_bases_retention_days",
        ),
        Index(
            "uq_knowledge_bases_user_name", "owner_user_id", "name", unique=True,
            postgresql_where=text("owner_user_id IS NOT NULL AND is_deleted = false"),
        ),
        Index(
            "uq_knowledge_bases_org_name", "owner_org_id", "name", unique=True,
            postgresql_where=text("owner_org_id IS NOT NULL AND is_deleted = false"),
        ),
        Index("ix_knowledge_bases_user", "owner_user_id"),
        Index("ix_knowledge_bases_org", "owner_org_id"),
        Index("ix_knowledge_bases_created", "created_at"),
        Index("ix_knowledge_bases_model", "embedding_model_id"),
        Index("ix_knowledge_bases_dual_write_model_id", "dual_write_model_id"),
    )

    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    owner_org_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=True
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    embedding_model_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("embedding_models.id", ondelete="RESTRICT"),
        nullable=False,
    )
    chunking_config: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    retrieval_config: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    retention_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Dual-write flag: target model while a migration backfills (NULL = none).
    dual_write_model_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("embedding_models.id", ondelete="SET NULL"),
        nullable=True,
    )

    documents: Mapped[list["KbDocument"]] = relationship(
        back_populates="kb", cascade="all, delete-orphan", passive_deletes=True,
    )
    migrations: Mapped[list["KbEmbeddingMigration"]] = relationship(
        "KbEmbeddingMigration", back_populates="kb",
        cascade="all, delete-orphan", passive_deletes=True,
    )


class KbDocument(TimestampedModel):
    """Uploaded file version. New version = new row; purge tombstones."""

    __tablename__ = "kb_documents"
    __table_args__ = (
        CheckConstraint(
            "status IN ('uploaded', 'extracting', 'chunking', 'embedding', "
            "'ready', 'failed', 'purged')",
            name="ck_kb_documents_status",
        ),
        CheckConstraint("size_bytes > 0", name="ck_kb_documents_size"),
        UniqueConstraint("kb_id", "content_hash", name="uq_kb_documents_hash"),
        UniqueConstraint(
            "kb_id", "filename", "version_no", name="uq_kb_documents_version"
        ),
        Index("ix_kb_documents_kb_status", "kb_id", "status"),
    )

    kb_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"),
        nullable=False,
    )
    filename: Mapped[str] = mapped_column(Text, nullable=False)
    mime: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    storage_uri: Mapped[str] = mapped_column(Text, nullable=False)
    storage_deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(Text, default=DOC_UPLOADED, nullable=False)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    provenance: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    kb: Mapped["KnowledgeBase"] = relationship(back_populates="documents")
    chunks: Mapped[list["KbChunk"]] = relationship(
        back_populates="doc", cascade="all, delete-orphan", passive_deletes=True,
    )
    jobs: Mapped[list["KbIngestJob"]] = relationship(
        back_populates="doc", cascade="all, delete-orphan", passive_deletes=True,
    )


class KbChunk(TimestampedModel):
    """Chunk text + display metadata. Vectors ONLY in Qdrant (ERD §8)."""

    __tablename__ = "kb_chunks"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'embedded', 'failed')",
            name="ck_kb_chunks_status",
        ),
        CheckConstraint("token_count >= 0", name="ck_kb_chunks_tokens"),
        UniqueConstraint("doc_id", "chunk_no", name="uq_kb_chunks_no"),
        Index("ix_kb_chunks_doc_status", "doc_id", "status"),
    )

    doc_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("kb_documents.id", ondelete="CASCADE"),
        nullable=False,
    )
    chunk_no: Mapped[int] = mapped_column(Integer, nullable=False)
    chars: Mapped[str] = mapped_column(Text, nullable=False)
    token_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    metadata_: Mapped[dict] = mapped_column(
        "metadata_", JSONB, default=dict, nullable=False
    )
    status: Mapped[str] = mapped_column(Text, default=CHUNK_PENDING, nullable=False)

    doc: Mapped["KbDocument"] = relationship(back_populates="chunks")
    embeddings: Mapped[list["KbChunkEmbedding"]] = relationship(
        "KbChunkEmbedding", back_populates="chunk",
        cascade="all, delete-orphan", passive_deletes=True,
    )


class KbIngestJob(TimestampedModel):
    """Durable ingest pipeline state (ADR-02 persist-state; restart-aware)."""

    __tablename__ = "kb_ingest_jobs"
    __table_args__ = (
        CheckConstraint(
            "stage IN ('queued', 'upload', 'extract', 'chunk', 'embed', "
            "'index', 'done', 'failed')",
            name="ck_kb_ingest_jobs_stage",
        ),
        UniqueConstraint(
            "kb_id", "idempotency_key", name="uq_kb_ingest_jobs_kb_key"
        ),
        Index("ix_kb_ingest_jobs_stage_updated", "stage", "updated_at"),
        Index("ix_kb_ingest_jobs_doc", "doc_id"),
        Index("ix_kb_ingest_jobs_kb", "kb_id"),
    )

    doc_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("kb_documents.id", ondelete="CASCADE"),
        nullable=False,
    )
    kb_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("knowledge_bases.id", ondelete="CASCADE"),
        nullable=False,
    )
    stage: Mapped[str] = mapped_column(Text, default=JOB_QUEUED, nullable=False)
    attempt: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    next_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False)

    doc: Mapped["KbDocument"] = relationship(back_populates="jobs")
    kb: Mapped["KnowledgeBase"] = relationship("KnowledgeBase")

    # ERD-named aliases so ingestion/retrieval callers can use either name.
    @property
    def state(self) -> str:
        """Alias of ``stage`` (ERD §9 / contracts §4 name)."""
        return self.stage

    @property
    def last_error(self) -> str | None:
        """Alias of ``error`` (ERD §9 / contracts §4 name)."""
        return self.error
