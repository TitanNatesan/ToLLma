"""Budget pools, threshold events and durable spend holds (V2 P1/P3).

Pools hold caps only — enforcement reuses the existing key-policy/limits
path, never a parallel limiter. Holds are the durable mirror of outstanding
Valkey reservations (hold -> settle/refund/expire via the reconciler).
Events are the append-only threshold/reset ledger (no update/delete API).
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tollms.db.base import TimestampedModel

if TYPE_CHECKING:
    from tollms.models.api_key import ApiKey

SCOPES = ("user", "org", "key", "agent")
WINDOWS = ("rolling", "calendar_month")
HOLD_STATUSES = ("held", "settled", "refunded", "expired")
EVENT_KINDS = ("threshold_exceeded", "reset")


class BudgetPool(TimestampedModel):
    """Spend cap per scope+window. No soft-delete (delete removes the cap)."""

    __tablename__ = "budget_pools"
    __table_args__ = (
        UniqueConstraint("scope_type", "scope_id", "window", name="uq_budget_pools_scope_window"),
        CheckConstraint("scope_type IN ('user', 'org', 'key', 'agent')", name="ck_budget_pools_scope"),
        CheckConstraint('"window" IN (\'rolling\', \'calendar_month\')', name="ck_budget_pools_window"),
        CheckConstraint("limit_usd > 0", name="ck_budget_pools_limit_positive"),
        CheckConstraint("notify_at_pct BETWEEN 1 AND 100", name="ck_budget_pools_notify_range"),
        Index("ix_budget_pools_scope", "scope_type", "scope_id"),
        Index("ix_budget_pools_created", "created_at"),
    )

    scope_type: Mapped[str] = mapped_column(String(16), nullable=False)
    scope_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    window: Mapped[str] = mapped_column("window", String(16), quote=True, default="rolling", nullable=False)
    limit_usd: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    notify_at_pct: Mapped[int] = mapped_column(Integer, default=80, nullable=False)

    events: Mapped[list["BudgetEvent"]] = relationship(
        back_populates="pool", cascade="all, delete-orphan"
    )


class BudgetEvent(TimestampedModel):
    """Append-only threshold/reset ledger. No UPDATE/DELETE API."""

    __tablename__ = "budget_events"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('threshold_exceeded', 'reset')", name="ck_budget_events_kind"
        ),
        Index("ix_budget_events_pool_created", "pool_id", "created_at"),
        Index("ix_budget_events_created", "created_at"),
    )

    pool_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("budget_pools.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)

    pool: Mapped["BudgetPool"] = relationship(back_populates="events")


class BudgetHold(TimestampedModel):
    """Durable mirror of an outstanding spend reservation.

    ``run_id`` references agent_runs.id (nullable, SET NULL on delete; money
    rows are never cascaded). Terminal states: settled (success), refunded
    (cancel/fail), expired (reconciler closed a stale held row; Valkey counters
    self-heal by TTL).

    Deliberate accounting exemptions: holds are immutable audit records (no
    soft-delete/delete API). ``user_id``, ``organization_id``, ``provider_id``
    and ``model_id`` are historical UUID attribution columns with no FKs so
    history survives tenant/provider hard deletes; legacy backfill only copies
    scope ids into non-FK columns and copies ``api_key_id`` only when the
    referenced key row still exists. Attribution that cannot be determined
    deterministically stays NULL. The amount check allows zero-amount canonical
    holds (zero-cost reservations); legacy ``create_hold`` still rejects zero.
    """

    __tablename__ = "budget_holds"
    __table_args__ = (
        CheckConstraint("scope_type IN ('user', 'org', 'key', 'agent')", name="ck_budget_holds_scope"),
        CheckConstraint(
            "status IN ('held', 'settled', 'refunded', 'expired')", name="ck_budget_holds_status"
        ),
        CheckConstraint("amount_micros >= 0", name="ck_budget_holds_amount_positive"),
        Index(
            "uq_budget_holds_request_id",
            "request_id",
            unique=True,
            postgresql_where=text("request_id IS NOT NULL"),
        ),
        Index("ix_budget_holds_scope", "scope_type", "scope_id"),
        Index("ix_budget_holds_status", "status"),
        Index("ix_budget_holds_key", "api_key_id"),
        Index("ix_budget_holds_run_id", "run_id"),
        Index("ix_budget_holds_created", "created_at"),
        Index("ix_budget_holds_org", "organization_id"),
        Index("ix_budget_holds_user", "user_id"),
        Index("ix_budget_holds_provider_id", "provider_id"),
        Index("ix_budget_holds_model_id", "model_id"),
        Index("ix_budget_holds_status_expires_at", "status", "expires_at"),
    )

    scope_type: Mapped[str] = mapped_column(String(16), nullable=False)
    scope_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    api_key_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("api_keys.id", ondelete="SET NULL"), nullable=True
    )
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("agent_runs.id", ondelete="SET NULL"), nullable=True
    )
    amount_micros: Mapped[int] = mapped_column(BigInteger, nullable=False)
    request_id: Mapped[str | None] = mapped_column(String(128), nullable=True, default=None)
    # Canonical lifecycle attribution + actuals (additive; legacy rows NULL).
    request_fingerprint: Mapped[str | None] = mapped_column(String(128), nullable=True)
    source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    organization_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    provider_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    model_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    estimated_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    actual_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    actual_cost_micros: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    terminal_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="held", nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    api_key: Mapped["ApiKey | None"] = relationship()
