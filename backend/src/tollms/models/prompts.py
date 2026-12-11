"""Prompt library (V2 Phase 3, 3.1): templates + immutable versions + associations.

Lifecycle (ERD §4/§5/§12, ADR-18 pointer moves):
- ``PromptTemplate`` is the soft-deletable identity; ``current_version_id``
  points at the live row (same-template, ``status='published'`` only).
- ``PromptVersion`` rows are IMMUTABLE snapshots: no UPDATE/DELETE API.
  Exactly one open ``draft`` per template (partial UQ backstop); ``publish``
  flips ``draft->published`` and moves the pointer; ``rollback`` re-points at
  an older ``published`` row; ``archive`` is terminal (``published->archived``).
- ``PromptAssociation`` binds an agent version slot to a prompt version.
  ``agent_version_id`` FKs to ``agent_versions.id`` (tightened in P5);
  ``prompt_version_id`` is RESTRICT (never orphan a referenced prompt).
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tollms.db.base import Base, SoftDeleteMixin, TimestampedModel

DRAFT = "draft"
PUBLISHED = "published"
ARCHIVED = "archived"
VERSION_STATUSES = (DRAFT, PUBLISHED, ARCHIVED)


class PromptTemplate(SoftDeleteMixin, TimestampedModel):
    """Named prompt; versions hold the content. Soft-delete keeps history."""

    __tablename__ = "prompt_templates"
    __table_args__ = (
        CheckConstraint(
            "(owner_user_id IS NULL) <> (owner_org_id IS NULL)",
            name="ck_prompt_templates_owner_xor",
        ),
        Index(
            "uq_prompt_templates_user_name", "owner_user_id", "name", unique=True,
            postgresql_where=text("owner_user_id IS NOT NULL AND is_deleted = false"),
        ),
        Index(
            "uq_prompt_templates_org_name", "owner_org_id", "name", unique=True,
            postgresql_where=text("owner_org_id IS NOT NULL AND is_deleted = false"),
        ),
        Index("ix_prompt_templates_user", "owner_user_id"),
        Index("ix_prompt_templates_org", "owner_org_id"),
        Index("ix_prompt_templates_created", "created_at"),
        Index("ix_prompt_templates_current_version_id", "current_version_id"),
    )

    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    owner_org_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=True
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    variable_schema: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    # use_alter: breaks the metadata sort cycle with versions.template_id
    # (both constraints still enforced in PG; migration orders DDL by hand).
    current_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("prompt_versions.id", ondelete="SET NULL", use_alter=True),
        nullable=True,
    )
    is_archived: Mapped[bool] = mapped_column(default=False, nullable=False)

    versions: Mapped[list["PromptVersion"]] = relationship(
        back_populates="template", cascade="all, delete-orphan",
        passive_deletes=True, foreign_keys="PromptVersion.template_id",
    )
    current_version: Mapped["PromptVersion | None"] = relationship(
        foreign_keys=[current_version_id]
    )


class PromptVersion(Base):
    """Immutable content snapshot. No updated_at / soft-delete (ERD §4)."""

    __tablename__ = "prompt_versions"
    __table_args__ = (
        UniqueConstraint("template_id", "version_no", name="uq_prompt_versions_no"),
        Index(
            "uq_prompt_versions_open_draft", "template_id", unique=True,
            postgresql_where=text("status = 'draft'"),
        ),
        CheckConstraint(
            "status IN ('draft', 'published', 'archived')",
            name="ck_prompt_versions_status",
        ),
        Index("ix_prompt_versions_template_created", "template_id", "created_at"),
        Index("ix_prompt_versions_sha", "sha256"),
        Index("ix_prompt_versions_agent_version_id", "agent_version_id"),
        Index("ix_prompt_versions_created_by", "created_by"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    template_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prompt_templates.id", ondelete="CASCADE"),
        nullable=False,
    )
    version_no: Mapped[int] = mapped_column(nullable=False)
    system_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    user_template: Mapped[str] = mapped_column(Text, nullable=False)
    params: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    slot: Mapped[str | None] = mapped_column(String(64), nullable=True)
    agent_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_versions.id", ondelete="SET NULL"),
        nullable=True,
    )
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(16), default=DRAFT, nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )

    template: Mapped["PromptTemplate"] = relationship(
        back_populates="versions", foreign_keys=[template_id]
    )


class PromptAssociation(TimestampedModel):
    """Agent-version slot -> prompt version. No soft-delete (binding ledger)."""

    __tablename__ = "prompt_associations"
    __table_args__ = (
        UniqueConstraint(
            "agent_version_id", "prompt_version_id", "slot",
            name="uq_prompt_associations_slot",
        ),
        Index("ix_prompt_associations_agent", "agent_version_id"),
        Index("ix_prompt_associations_version", "prompt_version_id"),
    )

    agent_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_versions.id", ondelete="CASCADE"),
        nullable=False,
    )
    prompt_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("prompt_versions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    slot: Mapped[str] = mapped_column(String(64), default="default", nullable=False)

    prompt_version: Mapped["PromptVersion"] = relationship()
