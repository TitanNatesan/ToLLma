"""Distributed-trace ledger (V2 Phase 6, 6.2): read-only roots + span ledger.

ERD §§25-26 exact: ``trace_id`` is the external join key (TEXT PK, no
 surrogate id); spans carry timing/cost attribution, NEVER bodies (bodies
live in PromptLog). Retention purge deletes traces (+spans via CASCADE);
no user DELETE — privacy erasure fans out here (sibling tracing engine).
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
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tollms.db.base import Base

ROOT_KINDS = ("chat", "agent_run", "tool_invoke", "retrieval")
TRACE_STATUSES = ("running", "succeeded", "failed")
SPAN_KINDS = (
    "request", "agent", "step", "model", "tool", "ocr", "embedding",
    "retrieval", "guardrail", "usage", "cost", "latency", "error",
)


class Trace(Base):
    """Trace root. No updated_at: ``finished_at`` covers closure."""

    __tablename__ = "traces"
    __table_args__ = (
        CheckConstraint(
            "scope_type IN ('user', 'org', 'agent')",
            name="ck_traces_scope_type",
        ),
        CheckConstraint(
            "root_kind IN ('chat', 'agent_run', 'tool_invoke', 'retrieval')",
            name="ck_traces_root_kind",
        ),
        CheckConstraint(
            "status IN ('running', 'succeeded', 'failed')",
            name="ck_traces_status",
        ),
        Index("ix_traces_scope_started", "scope_type", "scope_id", "started_at"),
        Index("ix_traces_status", "status"),
    )

    trace_id: Mapped[str] = mapped_column(Text, primary_key=True)
    scope_type: Mapped[str] = mapped_column(Text, nullable=False)
    scope_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    root_kind: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    spans: Mapped[list["Span"]] = relationship(
        back_populates="trace", cascade="all, delete-orphan",
        passive_deletes=True,
    )


class Span(Base):
    """Per-stage timing/cost ledger row. No bodies, no timestamps."""

    __tablename__ = "spans"
    __table_args__ = (
        UniqueConstraint("span_id", name="uq_spans_span_id"),
        CheckConstraint(
            "kind IN ('request', 'agent', 'step', 'model', 'tool', 'ocr', "
            "'embedding', 'retrieval', 'guardrail', 'usage', 'cost', "
            "'latency', 'error')",
            name="ck_spans_kind",
        ),
        Index("ix_spans_trace", "trace_id"),
        Index("ix_spans_parent", "parent_span_id"),
        Index("ix_spans_kind", "kind"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    span_id: Mapped[str] = mapped_column(Text, nullable=False)
    trace_id: Mapped[str] = mapped_column(
        Text, ForeignKey("traces.trace_id", ondelete="CASCADE"), nullable=False
    )
    parent_span_id: Mapped[str | None] = mapped_column(
        Text, ForeignKey("spans.span_id", ondelete="SET NULL"), nullable=True
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    tokens: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    cost_usd: Mapped[float | None] = mapped_column(Numeric(12, 6), nullable=True)
    error_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    trace: Mapped["Trace"] = relationship(back_populates="spans")
