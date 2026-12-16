"""Tools + MCP servers + credentials + invocations (V2 Phase 5, 5.4).

``Tool`` is the uniform abstraction over HTTP and MCP (ADR-11); agents never
touch MCP directly. Secrets are never stored here — ``ToolCredential`` and
``McpServer.secret_id`` hold pointers into the ``secrets`` vault only.
``ToolInvocation`` is a playground audit holding ``args_hash``, never args.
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
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tollms.db.base import Base, SoftDeleteMixin, TimestampedModel

TOOL_KINDS = ("http", "mcp")
TOOL_RISKS = ("low", "high")
MCP_TRANSPORTS = ("sse", "streamable-http")
INVOCATION_STATUSES = ("succeeded", "failed")


class Tool(SoftDeleteMixin, TimestampedModel):
    """HTTP or MCP tool definition. Secret material never lands here."""

    __tablename__ = "tools"
    __table_args__ = (
        CheckConstraint(
            "(owner_user_id IS NULL) <> (owner_org_id IS NULL)",
            name="ck_tools_owner_xor",
        ),
        CheckConstraint("kind IN ('http', 'mcp')", name="ck_tools_kind"),
        # mcp_server_id REQUIRED iff kind='mcp', forbidden iff kind='http'.
        CheckConstraint(
            "((kind = 'mcp') AND (mcp_server_id IS NOT NULL)) OR "
            "((kind = 'http') AND (mcp_server_id IS NULL))",
            name="ck_tools_kind_server",
        ),
        CheckConstraint("timeout_s > 0", name="ck_tools_timeout"),
        CheckConstraint("max_concurrency > 0", name="ck_tools_concurrency"),
        CheckConstraint("risk IN ('low', 'high')", name="ck_tools_risk"),
        Index(
            "uq_tools_user_name", "owner_user_id", "name", unique=True,
            postgresql_where=text("owner_user_id IS NOT NULL AND is_deleted = false"),
        ),
        Index(
            "uq_tools_org_name", "owner_org_id", "name", unique=True,
            postgresql_where=text("owner_org_id IS NOT NULL AND is_deleted = false"),
        ),
        Index("ix_tools_user", "owner_user_id"),
        Index("ix_tools_org", "owner_org_id"),
        Index("ix_tools_kind", "kind"),
        Index("ix_tools_mcp_server_id", "mcp_server_id"),
    )

    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    owner_org_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=True
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    # HTTP tool target URL; validated by the SSRF egress guard on write and
    # every invocation. MCP tools resolve their URL from McpServer.
    endpoint: Mapped[str | None] = mapped_column(Text, nullable=True)
    mcp_server_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("mcp_servers.id", ondelete="RESTRICT"),
        nullable=True,
    )
    schema_: Mapped[dict] = mapped_column(
        "schema_", JSONB, nullable=False)
    timeout_s: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    max_concurrency: Mapped[int] = mapped_column(
        Integer, default=5, nullable=False)
    risk: Mapped[str] = mapped_column(Text, default="low", nullable=False)
    approval_required: Mapped[bool] = mapped_column(
        default=False, nullable=False)

    credential: Mapped["ToolCredential | None"] = relationship(
        back_populates="tool", cascade="all, delete-orphan",
        passive_deletes=True, uselist=False,
    )
    invocations: Mapped[list["ToolInvocation"]] = relationship(
        back_populates="tool")


class McpServer(SoftDeleteMixin, TimestampedModel):
    """MCP endpoint registry; tools of kind=mcp reference these."""

    __tablename__ = "mcp_servers"
    __table_args__ = (
        CheckConstraint(
            "(owner_user_id IS NULL) <> (owner_org_id IS NULL)",
            name="ck_mcp_servers_owner_xor",
        ),
        CheckConstraint(
            "transport IN ('sse', 'streamable-http')",
            name="ck_mcp_servers_transport",
        ),
        CheckConstraint("timeout_s > 0", name="ck_mcp_servers_timeout"),
        Index(
            "uq_mcp_servers_user_name", "owner_user_id", "name", unique=True,
            postgresql_where=text("owner_user_id IS NOT NULL AND is_deleted = false"),
        ),
        Index(
            "uq_mcp_servers_org_name", "owner_org_id", "name", unique=True,
            postgresql_where=text("owner_org_id IS NOT NULL AND is_deleted = false"),
        ),
        Index("ix_mcp_servers_user", "owner_user_id"),
        Index("ix_mcp_servers_org", "owner_org_id"),
        Index("ix_mcp_servers_secret_id", "secret_id"),
    )

    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    owner_org_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=True
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    base_url: Mapped[str] = mapped_column(Text, nullable=False)
    transport: Mapped[str] = mapped_column(Text, nullable=False)
    secret_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("secrets.id", ondelete="RESTRICT"),
        nullable=True,
    )
    timeout_s: Mapped[int] = mapped_column(Integer, default=30, nullable=False)


class ToolCredential(TimestampedModel):
    """Tool -> secret pointer. NEVER secret material."""

    __tablename__ = "tool_credentials"
    __table_args__ = (
        UniqueConstraint("tool_id", name="uq_tool_credentials_tool"),
        Index("ix_tool_credentials_secret_id", "secret_id"),
    )

    tool_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tools.id", ondelete="CASCADE"),
        nullable=False,
    )
    secret_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("secrets.id", ondelete="RESTRICT"),
        nullable=False,
    )

    tool: Mapped["Tool"] = relationship(back_populates="credential")


class ToolInvocation(Base):
    """Playground audit. Stores args_hash, NOT args (ERD §23)."""

    __tablename__ = "tool_invocations"
    __table_args__ = (
        CheckConstraint(
            "status IN ('succeeded', 'failed')",
            name="ck_tool_invocations_status",
        ),
        Index("ix_tool_invocations_tool_created", "tool_id", "created_at"),
        Index("ix_tool_invocations_user_created", "invoked_by", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    tool_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tools.id", ondelete="RESTRICT"),
        nullable=False,
    )
    invoked_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    args_hash: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_code: Mapped[str | None] = mapped_column(Text, nullable=True)

    tool: Mapped["Tool"] = relationship(back_populates="invocations")
