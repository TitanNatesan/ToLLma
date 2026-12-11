"""Generic secrets vault (V2 Phase 5, 5.4; ADR-16).

``Secret`` is the tenant-scoped reference; ``SecretVersion`` rows are
IMMUTABLE Fernet blobs (rotation = insert + pointer bump); every resolution
appends a ``SecretAccessEvent`` (no material, no args). Write-only material
semantics are service-enforced: plaintext is accepted once (create/rotate)
and never returned, logged, or embedded — reads expose ``masked_hint`` only.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tollms.db.base import Base, SoftDeleteMixin, TimestampedModel

SECRET_KINDS = ("provider", "tool", "mcp", "integration")


class Secret(SoftDeleteMixin, TimestampedModel):
    """Vault-backed secret reference. Material lives in secret_versions."""

    __tablename__ = "secrets"
    __table_args__ = (
        CheckConstraint(
            "(owner_user_id IS NULL) <> (owner_org_id IS NULL)",
            name="ck_secrets_owner_xor",
        ),
        CheckConstraint(
            "kind IN ('provider', 'tool', 'mcp', 'integration')",
            name="ck_secrets_kind",
        ),
        Index(
            "uq_secrets_user_name", "owner_user_id", "name", unique=True,
            postgresql_where=text("owner_user_id IS NOT NULL AND is_deleted = false"),
        ),
        Index(
            "uq_secrets_org_name", "owner_org_id", "name", unique=True,
            postgresql_where=text("owner_org_id IS NOT NULL AND is_deleted = false"),
        ),
        Index("ix_secrets_user", "owner_user_id"),
        Index("ix_secrets_org", "owner_org_id"),
        Index("ix_secrets_created", "created_at"),
        Index("ix_secrets_created_by", "created_by"),
    )

    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    owner_org_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=True
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    current_version_no: Mapped[int] = mapped_column(
        Integer, default=1, nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    rotated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )

    versions: Mapped[list["SecretVersion"]] = relationship(
        back_populates="secret", cascade="all, delete-orphan",
        passive_deletes=True,
    )
    access_events: Mapped[list["SecretAccessEvent"]] = relationship(
        back_populates="secret")


class SecretVersion(Base):
    """Immutable encrypted snapshot. No UPDATE/DELETE path (ERD §22c)."""

    __tablename__ = "secret_versions"
    __table_args__ = (
        UniqueConstraint("secret_id", "version_no",
                         name="uq_secret_versions_no"),
        Index("ix_secret_versions_secret", "secret_id"),
        Index("ix_secret_versions_created_by", "created_by"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    secret_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("secrets.id", ondelete="CASCADE"),
        nullable=False,
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    # Fernet JSON {"material": "..."} — decrypted in memory only, never logged.
    encrypted_blob: Mapped[str] = mapped_column(Text, nullable=False)
    # KEK id that sealed encrypted_blob (crypto.DEFAULT_KID; legacy rows
    # backfilled 'v1'). version_no stays the material version, NOT the KEK.
    kek_id: Mapped[str] = mapped_column(
        String(32), default="v1", server_default="v1", nullable=False
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )

    secret: Mapped["Secret"] = relationship(back_populates="versions")


class SecretAccessEvent(Base):
    """Append-only resolution audit. No material, no args (ERD §22d)."""

    __tablename__ = "secret_access_events"
    __table_args__ = (
        Index("ix_secret_access_events_secret_created",
              "secret_id", "created_at"),
        Index("ix_secret_access_events_actor_user_id", "actor_user_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    secret_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("secrets.id", ondelete="RESTRICT"),
        nullable=False,
    )
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    # {run_id?, tool_id?, mcp_server_id?, action: tool_call|test_invoke|
    #  mcp_discover|rotate} — no material, no args, ever.
    purpose: Mapped[dict] = mapped_column(JSONB, nullable=False)

    secret: Mapped["Secret"] = relationship(back_populates="access_events")
