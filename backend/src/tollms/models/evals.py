"""Eval harness tables (V2 Phase 6, 6.3): datasets + items + run headers.

ERD §§27-29 exact: datasets are soft-deletable with XOR owner scope and
per-scope unique names; items CASCADE with their dataset; runs are
append-only headers (``ON DELETE RESTRICT`` keeps history) whose per-item
scores sink into the EXISTS ``scores`` table (sibling eval engine owns
the run lifecycle — no UPDATE/DELETE routes here).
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
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tollms.db.base import SoftDeleteMixin, TimestampedModel

TARGET_TYPES = (
    "prompt_version", "agent_version", "retrieval_config",
    "model_behavior", "tool_execution", "ocr_quality",
    "retrieval_quality", "embedding_quality", "guardrail",
)
RUN_STATUSES = ("queued", "running", "succeeded", "failed", "partial")


class EvalDataset(SoftDeleteMixin, TimestampedModel):
    """Named eval set, personal or org-owned (exactly one)."""

    __tablename__ = "eval_datasets"
    __table_args__ = (
        CheckConstraint(
            "(owner_user_id IS NULL) <> (owner_org_id IS NULL)",
            name="ck_eval_datasets_owner_xor",
        ),
        Index(
            "uq_eval_datasets_user_name", "owner_user_id", "name", unique=True,
            postgresql_where=text(
                "owner_user_id IS NOT NULL AND is_deleted = false"),
        ),
        Index(
            "uq_eval_datasets_org_name", "owner_org_id", "name", unique=True,
            postgresql_where=text(
                "owner_org_id IS NOT NULL AND is_deleted = false"),
        ),
        Index("ix_eval_datasets_user", "owner_user_id"),
        Index("ix_eval_datasets_org", "owner_org_id"),
        Index("ix_eval_datasets_created", "created_at"),
    )

    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    owner_org_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=True
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)

    items: Mapped[list["EvalItem"]] = relationship(
        back_populates="dataset", cascade="all, delete-orphan",
        passive_deletes=True,
    )
    runs: Mapped[list["EvalRun"]] = relationship(back_populates="dataset")


class EvalItem(TimestampedModel):
    """One eval case: input pointer (never blobs) + expected assertions."""

    __tablename__ = "eval_items"
    __table_args__ = (
        Index("ix_eval_items_dataset", "dataset_id"),
    )

    dataset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("eval_datasets.id", ondelete="CASCADE"),
        nullable=False,
    )
    input_ref: Mapped[str] = mapped_column(Text, nullable=False)
    expected: Mapped[dict] = mapped_column(JSONB, nullable=False)

    dataset: Mapped["EvalDataset"] = relationship(back_populates="items")


class EvalRun(TimestampedModel):
    """Run header; per-item scores sink into EXISTS ``scores``."""

    __tablename__ = "eval_runs"
    __table_args__ = (
        CheckConstraint(
            "target_type IN "
            "('prompt_version', 'agent_version', 'retrieval_config', "
            "'model_behavior', 'tool_execution', 'ocr_quality', "
            "'retrieval_quality', 'embedding_quality', 'guardrail')",
            name="ck_eval_runs_target_type",
        ),
        CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'partial')",
            name="ck_eval_runs_status",
        ),
        Index("ix_eval_runs_dataset_created", "dataset_id", "created_at"),
        Index("ix_eval_runs_target", "target_type", "target_id"),
        Index("ix_eval_runs_model_id", "model_id"),
    )

    dataset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("eval_datasets.id", ondelete="RESTRICT"),
        nullable=False,
    )
    target_type: Mapped[str] = mapped_column(Text, nullable=False)
    target_id: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, default="queued", nullable=False)
    aggregate: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    model_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("models.id", ondelete="SET NULL",
                   name="fk_eval_runs_model_id_models"),
        nullable=True,
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    dataset: Mapped["EvalDataset"] = relationship(back_populates="runs")
