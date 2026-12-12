"""Long-term memory facts (V2 Phase 6, 6.1): scoped vault + correction chain.

ERD §24 exact: corrections are NEW rows (``supersedes_id``), never UPDATEs;
vectors live ONLY in Qdrant, per-model points in ``memory_fact_embeddings``
(P3 mapping rows, FK tightened here). ``agent_id`` is provenance only and
MUST NOT widen recall — recall predicate is ``(scope_type, scope_id)``
exclusively (ADR-12/ADR-17). No soft-delete: ``status`` covers state.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import CheckConstraint, DateTime, Float, ForeignKey, Index, Text, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tollms.db.base import Base

if TYPE_CHECKING:
    from tollms.models.embedding_mappings import MemoryFactEmbedding

USER = "user"
ORG = "org"
AGENT = "agent"
SCOPE_TYPES = (USER, ORG, AGENT)

ACTIVE = "active"
CORRECTED = "corrected"
DELETED = "deleted"
STATUSES = (ACTIVE, CORRECTED, DELETED)


class MemoryFact(Base):
    """One encrypted fact in exactly one scope. History, never edited."""

    __tablename__ = "memory_facts"
    __table_args__ = (
        CheckConstraint(
            "scope_type IN ('user', 'org', 'agent')",
            name="ck_memory_facts_scope_type",
        ),
        CheckConstraint(
            "importance >= 0 AND importance <= 1",
            name="ck_memory_facts_importance",
        ),
        CheckConstraint(
            "status IN ('active', 'corrected', 'deleted')",
            name="ck_memory_facts_status",
        ),
        Index("ix_memory_facts_scope_status", "scope_type", "scope_id", "status"),
        Index("ix_memory_facts_agent", "agent_id"),
        Index("ix_memory_facts_expires", "expires_at"),
        Index("ix_memory_facts_supersedes_id", "supersedes_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(),
        nullable=False,
    )
    scope_type: Mapped[str] = mapped_column(Text, nullable=False)
    scope_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    # Provenance only: which agent learned this fact (NOT the recall scope).
    agent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agents.id", ondelete="SET NULL"),
        nullable=True,
    )
    content_cipher: Mapped[str] = mapped_column(Text, nullable=False)
    importance: Mapped[float] = mapped_column(Float, default=0.5, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    provenance: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("memory_facts.id", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(Text, default=ACTIVE, nullable=False)

    supersedes: Mapped["MemoryFact | None"] = relationship(
        remote_side="MemoryFact.id"
    )
    embeddings: Mapped[list["MemoryFactEmbedding"]] = relationship(
        "MemoryFactEmbedding", back_populates="fact",
        cascade="all, delete-orphan", passive_deletes=True,
    )
