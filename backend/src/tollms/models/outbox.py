"""Transactional outbox (S1-06): durable same-tx event append table.

Every canonical accounting mutation stages its event row in the owner's
transaction; ``outbox_events`` in PostgreSQL is the durable audit/idempotency
record (the Valkey stream relay is retired and there is no consumer). Money
events (``usage.recorded``, ``hold.settled``, ``hold.refunded``) carry a
partial unique key on ``(request_id, type)`` — a double-append with the same
``request_id`` adopts the existing row instead of inserting a second one.
``ledger.persisted`` rows are informational (one per owner commit) and are
not unique-constrained. The daily retention sweep hard-purges rows older than
``services.outbox.append.OUTBOX_RETENTION_DAYS`` (180 days).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Index, Integer, String, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from tollms.db.base import TimestampedModel

#: Event types that carry money authority implications. Only these get the
#: partial (request_id, type) uniqueness — informational events may repeat.
MONEY_TYPES = ("usage.recorded", "hold.settled", "hold.refunded")

#: All event types this outbox emits (catalog in
#: docs/migration/stage-1/OUTBOX_DESIGN.md).
EVENT_TYPES = (
    "usage.recorded",
    "ledger.persisted",
    "hold.settled",
    "hold.refunded",
)


class OutboxEvent(TimestampedModel):
    """One staged durable domain event (append-only PG outbox)."""

    __tablename__ = "outbox_events"
    __table_args__ = (
        # Money-events exactly-once: same request_id + type adopts, never dupes.
        Index(
            "uq_outbox_events_request_type",
            "request_id",
            "type",
            unique=True,
            postgresql_where=text(
                "request_id IS NOT NULL AND type IN "
                "('usage.recorded', 'hold.settled', 'hold.refunded')"
            ),
        ),
        # Causal-order lookup index retained for reader/audit consumers.
        Index("ix_outbox_events_unpublished", "published_at", "occurred_at"),
        Index("ix_outbox_events_aggregate", "aggregate", "aggregate_id"),
    )

    aggregate: Mapped[str] = mapped_column(String(64), nullable=False)
    aggregate_id: Mapped[str] = mapped_column(String(128), nullable=False)
    type: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    request_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
