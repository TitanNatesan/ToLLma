"""Per-key routing config + append-only routing decisions (V2 P1).

`KeyRoutingConfig` is the per-key switch (one row per key, follows the key
lifecycle via CASCADE). `RoutingDecision` is the immutable audit ledger: one
row per routing resolution with eligible candidates, excluded reasons, the
selected model, strategy, override details and request/key attribution.
"""

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from tollms.db.base import Base, TimestampedModel

if TYPE_CHECKING:
    from tollms.models.api_key import ApiKey


class KeyRoutingConfig(TimestampedModel):
    """One routing switch per key. No soft-delete: deleted with the key."""

    __tablename__ = "key_routing_configs"
    __table_args__ = (
        UniqueConstraint("api_key_id", name="uq_key_routing_configs_key"),
        Index("ix_key_routing_configs_key", "api_key_id"),
        Index("ix_key_routing_configs_created", "created_at"),
    )

    api_key_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("api_keys.id", ondelete="CASCADE"), nullable=False
    )
    enabled: Mapped[bool] = mapped_column(default=False, nullable=False)
    default_model: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    prefs: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    strategy: Mapped[str] = mapped_column(String(16), default="cost", nullable=False)
    allow_user_override: Mapped[bool] = mapped_column(default=True, nullable=False)

    api_key: Mapped["ApiKey"] = relationship()


class RoutingDecision(TimestampedModel):
    """Immutable per-resolution audit. No UPDATE/DELETE API (service-enforced)."""

    __tablename__ = "routing_decisions"
    __table_args__ = (
        UniqueConstraint("request_id", name="uq_routing_decisions_request"),
        Index("ix_routing_decisions_key_created", "api_key_id", "created_at"),
        Index("ix_routing_decisions_created", "created_at"),
    )

    api_key_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("api_keys.id", ondelete="CASCADE"), nullable=False
    )
    request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    candidates: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    excluded: Mapped[list] = mapped_column(JSONB, default=list, nullable=False)
    selected_model: Mapped[str | None] = mapped_column(Text, nullable=True)
    selected_provider: Mapped[str | None] = mapped_column(Text, nullable=True)
    strategy: Mapped[str] = mapped_column(String(16), nullable=False)
    override: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    reasons: Mapped[dict] = mapped_column(JSONB, default=dict, nullable=False)
    latency_ms: Mapped[int] = mapped_column(default=0, nullable=False)

    api_key: Mapped["ApiKey"] = relationship()
