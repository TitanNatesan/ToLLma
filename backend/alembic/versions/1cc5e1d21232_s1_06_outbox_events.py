"""s1_06_outbox_events: transactional outbox for ledger-append + hold transitions.

New table (no backfill — all new):
- outbox_events: staged domain events (usage.recorded / ledger.persisted /
  hold.settled / hold.refunded). The relay publishes unpublished rows to the
  `tollma:events` Valkey Stream and marks them published. Money events carry
  a partial unique key on (request_id, type) so double-appends adopt.

Downgrade drops the table (unstaged events are lost; ledgers stay source).
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = '1cc5e1d21232'
down_revision: str | None = '325e07fea96b'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "outbox_events",
        sa.Column("aggregate", sa.String(64), nullable=False),
        sa.Column("aggregate_id", sa.String(128), nullable=False),
        sa.Column("type", sa.String(64), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column("request_id", sa.String(128), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_outbox_events_request_type",
        "outbox_events",
        ["request_id", "type"],
        unique=True,
        postgresql_where=sa.text(
            "request_id IS NOT NULL AND type IN "
            "('usage.recorded', 'hold.settled', 'hold.refunded')"
        ),
    )
    op.create_index("ix_outbox_events_unpublished", "outbox_events", ["published_at", "occurred_at"])
    op.create_index("ix_outbox_events_aggregate", "outbox_events", ["aggregate", "aggregate_id"])


def downgrade() -> None:
    op.drop_index("ix_outbox_events_aggregate", table_name="outbox_events")
    op.drop_index("ix_outbox_events_unpublished", table_name="outbox_events")
    op.drop_index("uq_outbox_events_request_type", table_name="outbox_events")
    op.drop_table("outbox_events")
