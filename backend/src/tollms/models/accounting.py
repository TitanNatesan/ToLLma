"""Canonical usage ledger (PostgreSQL financial authority).

One row per billable/terminal request. ``request_id`` is the idempotency key
(unique NOT NULL): duplicate finalize replays return the existing row and
reject conflicting payloads. Costs are nullable: NULL means unknown/unpriced
and is never fabricated as zero. Legacy ``api_request_logs`` / ``request_logs``
rows are compatibility projections written in the same transaction.

Deliberate accounting exemptions/choices:

* Immutable financial ledger — intentionally does not inherit
  ``SoftDeleteMixin`` and has no soft-delete/delete API; rows are appended and
  terminal-state-updated only so audit/billing history is never hidden.
* Reference columns (``user_id``, ``organization_id``, ``api_key_id``,
  ``provider_id``, ``model_id``, ``conversation_id``, ``message_id``,
  ``agent_run_id``, ``hold_id``) intentionally carry no foreign keys: financial
  history must survive tenant/key/provider hard deletes and isolated-test
  synthetic ids.
* Historical backfill attribution approximations: legacy ``api_request_logs``
  rows lack provider/model UUIDs and only get deterministic IDs when a unique
  registry model match (``model_id``/``name``) or unique provider match exists;
  otherwise ``provider_id``/``model_id`` stay NULL while ``provider_label`` /
  ``model_label`` preserve the historical strings. ``request_logs`` backfill
  keeps its original UUIDs; labels resolve from live registry rows and stay
  NULL if those rows were hard-deleted.
"""

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, synonym

from tollms.db.base import TimestampedModel


class UsageLedger(TimestampedModel):
    __tablename__ = "usage_ledger"
    __table_args__ = (
        UniqueConstraint("request_id", name="uq_usage_ledger_request_id"),
        Index("ix_usage_ledger_org_created", "organization_id", "created_at"),
        Index("ix_usage_ledger_created", "created_at"),
        Index("ix_usage_ledger_status", "status"),
        Index("ix_usage_ledger_key_created", "api_key_id", "created_at"),
        Index("ix_usage_ledger_user_created", "user_id", "created_at"),
        Index("ix_usage_ledger_provider_model_created", "provider_id", "model_id", "created_at"),
        Index("ix_usage_ledger_hold", "hold_id"),
        Index("ix_usage_ledger_agent_run_id", "agent_run_id"),
        Index("ix_usage_ledger_conversation_id", "conversation_id"),
        Index("ix_usage_ledger_error_code", "error_code"),
        Index("ix_usage_ledger_model_id", "model_id"),
    )

    request_id: Mapped[str] = mapped_column(String(128), nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="success")
    # Scope/reference ids intentionally have NO foreign keys: this immutable
    # ledger must survive tenant/key/provider hard deletes, and holds may carry
    # synthetic reference ids in isolated tests. Backfill leaves provider/model
    # IDs NULL when historical attribution cannot be determined deterministically.
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    organization_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    api_key_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    provider_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    model_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    conversation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    message_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    agent_run_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    endpoint: Mapped[str | None] = mapped_column(String(64), nullable=True)

    prompt_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    cache_read_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    cache_write_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    reasoning_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    total_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    input_cost: Mapped[Decimal | None] = mapped_column(Numeric(20, 12), nullable=True)
    output_cost: Mapped[Decimal | None] = mapped_column(Numeric(20, 12), nullable=True)
    total_cost: Mapped[Decimal | None] = mapped_column(Numeric(20, 12), nullable=True)
    # Optional breakdown projection metadata for admin compatibility.
    cache_read_cost: Mapped[Decimal | None] = mapped_column(Numeric(20, 12), nullable=True)
    cache_write_cost: Mapped[Decimal | None] = mapped_column(Numeric(20, 12), nullable=True)
    reasoning_cost: Mapped[Decimal | None] = mapped_column(Numeric(20, 12), nullable=True)
    currency: Mapped[str] = mapped_column(String(8), nullable=False, default="USD")
    usage_estimated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    pricing_version: Mapped[str | None] = mapped_column(String(128), nullable=True)
    latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    request_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    request_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(48), nullable=True)
    hold_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)

    # Projection metadata (legacy api_request_logs / request_logs fields).
    provider_label: Mapped[str | None] = mapped_column(String(128), nullable=True)
    model_label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_streaming: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    is_regeneration: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(Text, nullable=True)
    device_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    platform: Mapped[str | None] = mapped_column(String(32), nullable=True)
    browser: Mapped[str | None] = mapped_column(String(32), nullable=True)
    country: Mapped[str | None] = mapped_column(String(64), nullable=True)
    city: Mapped[str | None] = mapped_column(String(128), nullable=True)
    region: Mapped[str | None] = mapped_column(String(128), nullable=True)

    # Read-compatibility synonyms (SQLAlchemy synonyms over canonical columns)
    # so analytics engines can read one fact table with legacy column names.
    cost = synonym("total_cost")
    org_id = synonym("organization_id")
    input_tokens = synonym("prompt_tokens")
    output_tokens = synonym("completion_tokens")
    provider = synonym("provider_label")
    model = synonym("model_label")
