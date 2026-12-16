"""Agents (V2 Phase 5, 5.1): identity + immutable versions + bindings + runs.

Lifecycle (ERD §§11-19, ADR-18 pointer moves): ``Agent`` is the soft-deletable
identity; ``active_version_id`` points at the live row (same-agent,
``status='published'`` only). ``AgentVersion`` rows freeze at ``published_at``
(service guard 422 + regression tests); exactly one open ``draft`` per agent;
publish moves the pointer, rollback re-points at an older ``published`` row,
archive is terminal (new runs blocked 409, history kept).

Attribution (ERD §16): ``AgentRun`` carries explicit columns — ``agent_id``,
owner XOR, ``initiated_by_user_id NOT NULL``, ``api_key_id``,
``conversation_id``, ``trace_id`` — no polymorphic ownership. Steps reference
bodies only (``prompt_log_id``/``trace_id``), never inline text.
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
    Numeric,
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

RUN_STATUSES = (
    "queued", "running", "awaiting_approval",
    "cancelled", "succeeded", "failed",
)
STEP_KINDS = ("llm", "tool", "retrieval", "memory", "approval")
STEP_STATUSES = ("queued", "running", "succeeded", "failed", "skipped")
APPROVAL_STATUSES = ("pending", "approved", "rejected", "expired")
GRANT_ROLES = ("viewer", "editor", "runner")


class Agent(SoftDeleteMixin, TimestampedModel):
    """Agent identity; versions hold the behavior. Soft-delete keeps history."""

    __tablename__ = "agents"
    __table_args__ = (
        CheckConstraint(
            "(owner_user_id IS NULL) <> (owner_org_id IS NULL)",
            name="ck_agents_owner_xor",
        ),
        CheckConstraint(
            "visibility IN ('private', 'org')",
            name="ck_agents_visibility",
        ),
        Index(
            "uq_agents_user_name", "owner_user_id", "name", unique=True,
            postgresql_where=text("owner_user_id IS NOT NULL AND is_deleted = false"),
        ),
        Index(
            "uq_agents_org_name", "owner_org_id", "name", unique=True,
            postgresql_where=text("owner_org_id IS NOT NULL AND is_deleted = false"),
        ),
        Index("ix_agents_user", "owner_user_id"),
        Index("ix_agents_org", "owner_org_id"),
        Index("ix_agents_created", "created_at"),
        Index("ix_agents_active_version_id", "active_version_id"),
    )

    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    owner_org_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=True
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    visibility: Mapped[str] = mapped_column(Text, default="private", nullable=False)
    # use_alter: breaks the metadata sort cycle with versions.agent_id
    # (both constraints still enforced in PG; migration orders DDL by hand).
    active_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_versions.id", ondelete="SET NULL", use_alter=True),
        nullable=True,
    )

    versions: Mapped[list["AgentVersion"]] = relationship(
        back_populates="agent", cascade="all, delete-orphan",
        passive_deletes=True, foreign_keys="AgentVersion.agent_id",
    )
    active_version: Mapped["AgentVersion | None"] = relationship(
        foreign_keys=[active_version_id]
    )
    grants: Mapped[list["AgentGrant"]] = relationship(
        back_populates="agent", cascade="all, delete-orphan",
        passive_deletes=True,
    )


class AgentVersion(Base):
    """Immutable behavior snapshot. No updated_at / soft-delete (ERD §12)."""

    __tablename__ = "agent_versions"
    __table_args__ = (
        UniqueConstraint("agent_id", "version_no", name="uq_agent_versions_no"),
        Index(
            "uq_agent_versions_open_draft", "agent_id", unique=True,
            postgresql_where=text("status = 'draft'"),
        ),
        CheckConstraint(
            "status IN ('draft', 'published', 'archived')",
            name="ck_agent_versions_status",
        ),
        Index("ix_agent_versions_agent_status", "agent_id", "status"),
        Index("ix_agent_versions_created_by", "created_by"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    agent_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agents.id", ondelete="CASCADE"),
        nullable=False,
    )
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    instructions: Mapped[str] = mapped_column(Text, nullable=False)
    model_config: Mapped[dict] = mapped_column(JSONB, nullable=False)
    memory_config: Mapped[dict] = mapped_column(
        JSONB, default=dict, nullable=False)
    execution_limits: Mapped[dict] = mapped_column(JSONB, nullable=False)
    status: Mapped[str] = mapped_column(Text, default=DRAFT, nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )

    agent: Mapped["Agent"] = relationship(
        back_populates="versions", foreign_keys=[agent_id]
    )
    tool_bindings: Mapped[list["AgentToolBinding"]] = relationship(
        back_populates="agent_version", cascade="all, delete-orphan",
        passive_deletes=True,
    )
    kb_bindings: Mapped[list["AgentKbBinding"]] = relationship(
        back_populates="agent_version", cascade="all, delete-orphan",
        passive_deletes=True,
    )
    guardrail_bindings: Mapped[list["AgentGuardrailBinding"]] = relationship(
        back_populates="agent_version", cascade="all, delete-orphan",
        passive_deletes=True,
    )
    runs: Mapped[list["AgentRun"]] = relationship(back_populates="agent_version")


class AgentToolBinding(TimestampedModel):
    """Agent-version -> tool. No soft-delete (binding ledger)."""

    __tablename__ = "agent_tool_bindings"
    __table_args__ = (
        UniqueConstraint("agent_version_id", "tool_id",
                         name="uq_agent_tool_bindings"),
        Index("ix_agent_tool_bindings_tool", "tool_id"),
    )

    agent_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_versions.id", ondelete="CASCADE"),
        nullable=False,
    )
    tool_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tools.id", ondelete="RESTRICT"),
        nullable=False,
    )
    config: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)

    agent_version: Mapped["AgentVersion"] = relationship(
        back_populates="tool_bindings")


class AgentKbBinding(TimestampedModel):
    """Agent-version -> knowledge base. No soft-delete (binding ledger)."""

    __tablename__ = "agent_kb_bindings"
    __table_args__ = (
        UniqueConstraint("agent_version_id", "kb_id",
                         name="uq_agent_kb_bindings"),
        Index("ix_agent_kb_bindings_kb", "kb_id"),
    )

    agent_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_versions.id", ondelete="CASCADE"),
        nullable=False,
    )
    kb_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("knowledge_bases.id", ondelete="RESTRICT"),
        nullable=False,
    )
    retrieval_override: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    agent_version: Mapped["AgentVersion"] = relationship(
        back_populates="kb_bindings")


class AgentGuardrailBinding(TimestampedModel):
    """Agent-version -> guardrail policy. No soft-delete (binding ledger)."""

    __tablename__ = "agent_guardrail_bindings"
    __table_args__ = (
        UniqueConstraint("agent_version_id", "policy_id",
                         name="uq_agent_guardrail_bindings"),
        Index("ix_agent_guardrail_bindings_policy", "policy_id"),
    )

    agent_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_versions.id", ondelete="CASCADE"),
        nullable=False,
    )
    policy_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("guardrail_policies.id", ondelete="RESTRICT"),
        nullable=False,
    )

    agent_version: Mapped["AgentVersion"] = relationship(
        back_populates="guardrail_bindings")


class AgentRun(TimestampedModel):
    """One execution of an agent version. No soft-delete (run history)."""

    __tablename__ = "agent_runs"
    __table_args__ = (
        CheckConstraint(
            "(owner_user_id IS NULL) <> (owner_org_id IS NULL)",
            name="ck_agent_runs_owner_xor",
        ),
        CheckConstraint(
            "status IN ('queued', 'running', 'awaiting_approval', "
            "'cancelled', 'succeeded', 'failed')",
            name="ck_agent_runs_status",
        ),
        UniqueConstraint(
            "agent_id", "idempotency_key", name="uq_agent_runs_agent_key"
        ),
        Index("ix_agent_runs_version_created", "agent_version_id", "created_at"),
        Index("ix_agent_runs_conversation", "conversation_id"),
        Index("ix_agent_runs_status_created", "status", "created_at"),
        Index("ix_agent_runs_status_heartbeat", "status", "heartbeat_at"),
        Index("ix_agent_runs_org_created", "owner_org_id", "created_at"),
        Index("ix_agent_runs_user_created", "owner_user_id", "created_at"),
        Index("ix_agent_runs_key_created", "api_key_id", "created_at"),
        Index("ix_agent_runs_agent_id", "agent_id"),
        Index("ix_agent_runs_initiated_by_user_id", "initiated_by_user_id"),
        Index("ix_agent_runs_cancelled_by", "cancelled_by"),
    )

    agent_version_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("agent_versions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    agent_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agents.id", ondelete="CASCADE"),
        nullable=False,
    )
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    owner_org_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=True
    )
    initiated_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=False
    )
    api_key_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("api_keys.id", ondelete="SET NULL"),
        nullable=True,
    )
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("conversations.id", ondelete="SET NULL"),
        nullable=True,
    )
    trace_id: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, default="queued", nullable=False)
    idempotency_key: Mapped[str] = mapped_column(Text, nullable=False)
    # Input is encrypted at rest and scrubbed on terminal transition; never
    # logged or exposed by any read surface (zero-retention safe).
    input_cipher: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    heartbeat_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_cost_usd: Mapped[float] = mapped_column(
        Numeric(12, 6), default=0, nullable=False)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    cancelled_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )

    agent_version: Mapped["AgentVersion"] = relationship(back_populates="runs")
    steps: Mapped[list["AgentStep"]] = relationship(
        back_populates="run", cascade="all, delete-orphan",
        passive_deletes=True,
    )
    approvals: Mapped[list["AgentApproval"]] = relationship(
        back_populates="run", cascade="all, delete-orphan",
        passive_deletes=True,
    )


class AgentStep(TimestampedModel):
    """Step ledger. Bodies live in PromptLog/traces — refs only (ERD §17)."""

    __tablename__ = "agent_steps"
    __table_args__ = (
        UniqueConstraint("run_id", "seq", name="uq_agent_steps_seq"),
        CheckConstraint(
            "kind IN ('llm', 'tool', 'retrieval', 'memory', 'approval')",
            name="ck_agent_steps_kind",
        ),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'skipped')",
            name="ck_agent_steps_status",
        ),
        Index("ix_agent_steps_log", "prompt_log_id"),
    )

    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    prompt_log_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("prompt_logs.id", ondelete="SET NULL"),
        nullable=True,
    )
    trace_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tokens: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    cost_usd: Mapped[float | None] = mapped_column(Numeric(12, 6), nullable=True)
    error_code: Mapped[str | None] = mapped_column(Text, nullable=True)

    run: Mapped["AgentRun"] = relationship(back_populates="steps")


class AgentApproval(TimestampedModel):
    """Human-in-the-loop gate for high-risk steps. Runtime fills/decides."""

    __tablename__ = "agent_approvals"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'expired')",
            name="ck_agent_approvals_status",
        ),
        Index("ix_agent_approvals_run_status", "run_id", "status"),
        Index("ix_agent_approvals_expiry", "status", "expires_at"),
        Index("ix_agent_approvals_step_id", "step_id"),
        Index("ix_agent_approvals_decided_by", "decided_by"),
    )

    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_runs.id", ondelete="CASCADE"),
        nullable=False,
    )
    step_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_steps.id", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(Text, default="pending", nullable=False)
    # Bare UUID: the requester may be a user or a system identity.
    requested_by: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    run: Mapped["AgentRun"] = relationship(back_populates="approvals")


class AgentGrant(TimestampedModel):
    """Share an agent with a user or a team (EXISTS Team). Exactly one."""

    __tablename__ = "agent_grants"
    __table_args__ = (
        CheckConstraint(
            "(grantee_user_id IS NULL) <> (grantee_team_id IS NULL)",
            name="ck_agent_grants_grantee_xor",
        ),
        CheckConstraint(
            "role IN ('viewer', 'editor', 'runner')",
            name="ck_agent_grants_role",
        ),
        Index(
            "uq_agent_grants_user", "agent_id", "grantee_user_id", unique=True,
            postgresql_where=text("grantee_user_id IS NOT NULL"),
        ),
        Index(
            "uq_agent_grants_team", "agent_id", "grantee_team_id", unique=True,
            postgresql_where=text("grantee_team_id IS NOT NULL"),
        ),
        Index("ix_agent_grants_agent_id", "agent_id"),
        Index("ix_agent_grants_grantee_team_id", "grantee_team_id"),
        Index("ix_agent_grants_grantee_user_id", "grantee_user_id"),
    )

    agent_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agents.id", ondelete="CASCADE"),
        nullable=False,
    )
    grantee_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    grantee_team_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("teams.id"), nullable=True
    )
    role: Mapped[str] = mapped_column(Text, nullable=False)

    agent: Mapped["Agent"] = relationship(back_populates="grants")
