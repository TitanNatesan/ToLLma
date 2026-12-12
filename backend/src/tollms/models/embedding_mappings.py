"""Embedding-space mapping tables (V2 Phase 3, 3.7): migration backbone.

Vectors live ONLY in Qdrant; these rows map PG content to per-model points so
embedding upgrades migrate by dual-write + backfill + cutover + retire
(never in-place swaps, never mixed spaces).

``fact_id`` is a CASCADE FK into ``memory_facts`` (tightened in P6).
``chunk_id`` / ``kb_id`` became real FKs (CASCADE) with the KB tables
(Phase 4). ``*_model_id`` refs ARE real FKs (RESTRICT: never delete a
model with live mappings).
"""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tollms.db.base import Base, TimestampedModel

if TYPE_CHECKING:
    from tollms.models.kb import KbChunk, KnowledgeBase
    from tollms.models.memory import MemoryFact

QUEUED = "queued"
INDEXED = "indexed"
FAILED = "failed"
STALE = "stale"
INDEXING_STATUSES = (QUEUED, INDEXED, FAILED, STALE)

_INDEXING_CK = "indexing_status IN ('queued', 'indexed', 'failed', 'stale')"


class KbChunkEmbedding(Base):
    """One point per (chunk, model). No updated_at: status flips via indexed_at."""

    __tablename__ = "kb_chunk_embeddings"
    __table_args__ = (
        UniqueConstraint(
            "chunk_id", "embedding_model_id",
            name="uq_kb_chunk_embeddings_space",
        ),
        UniqueConstraint("point_id", name="uq_kb_chunk_embeddings_point"),
        CheckConstraint(_INDEXING_CK, name="ck_kb_chunk_embeddings_status"),
        Index("ix_kb_chunk_embeddings_chunk", "chunk_id"),
        Index(
            "ix_kb_chunk_embeddings_model_status",
            "embedding_model_id", "indexing_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    chunk_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("kb_chunks.id", name="fk_kb_chunk_embeddings_chunk",
                   ondelete="CASCADE"),
        nullable=False,
    )
    embedding_model_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("embedding_models.id", ondelete="RESTRICT"),
        nullable=False,
    )
    collection_name: Mapped[str] = mapped_column(Text, nullable=False)
    point_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), default=uuid.uuid4, nullable=False
    )
    indexing_status: Mapped[str] = mapped_column(
        Text, default=QUEUED, nullable=False
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    indexed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    chunk: Mapped["KbChunk"] = relationship(back_populates="embeddings")


class KbEmbeddingMigration(TimestampedModel):
    """Backfill/cutover/rollback ledger for one KB model switch."""

    __tablename__ = "kb_embedding_migrations"
    __table_args__ = (
        CheckConstraint("from_model_id <> to_model_id",
                        name="ck_kb_embedding_migrations_models_differ"),
        CheckConstraint(
            "state IN ('in_progress', 'validated', 'cut_over', 'rolled_back', 'retired')",
            name="ck_kb_embedding_migrations_state",
        ),
        UniqueConstraint(
            "kb_id", "to_model_id", name="uq_kb_embedding_migrations_target"
        ),
        Index("ix_kb_embedding_migrations_kb_state", "kb_id", "state"),
        Index("ix_kb_embedding_migrations_from_model_id", "from_model_id"),
        Index("ix_kb_embedding_migrations_to_model_id", "to_model_id"),
    )

    kb_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("knowledge_bases.id", name="fk_kb_embedding_migrations_kb",
                   ondelete="CASCADE"),
        nullable=False,
    )
    from_model_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("embedding_models.id", ondelete="RESTRICT"),
        nullable=False,
    )
    to_model_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("embedding_models.id", ondelete="RESTRICT"),
        nullable=False,
    )
    state: Mapped[str] = mapped_column(Text, default="in_progress", nullable=False)
    total_chunks: Mapped[int] = mapped_column(default=0, nullable=False)
    indexed_chunks: Mapped[int] = mapped_column(default=0, nullable=False)
    validation: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    cut_over_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    kb: Mapped["KnowledgeBase"] = relationship(back_populates="migrations")


class MemoryFactEmbedding(Base):
    """One point per (fact, model). Same protocol as chunks (ERD §24b)."""

    __tablename__ = "memory_fact_embeddings"
    __table_args__ = (
        UniqueConstraint(
            "fact_id", "embedding_model_id",
            name="uq_memory_fact_embeddings_space",
        ),
        UniqueConstraint("point_id", name="uq_memory_fact_embeddings_point"),
        CheckConstraint(_INDEXING_CK, name="ck_memory_fact_embeddings_status"),
        Index("ix_memory_fact_embeddings_fact", "fact_id"),
        Index(
            "ix_memory_fact_embeddings_model_status",
            "embedding_model_id", "indexing_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    fact_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("memory_facts.id", name="fk_memory_fact_embeddings_fact",
                   ondelete="CASCADE"),
        nullable=False,
    )
    embedding_model_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("embedding_models.id", ondelete="RESTRICT"),
        nullable=False,
    )
    collection_name: Mapped[str] = mapped_column(Text, nullable=False)
    point_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), default=uuid.uuid4, nullable=False
    )
    indexing_status: Mapped[str] = mapped_column(
        Text, default=QUEUED, nullable=False
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    indexed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    fact: Mapped["MemoryFact"] = relationship(back_populates="embeddings")
