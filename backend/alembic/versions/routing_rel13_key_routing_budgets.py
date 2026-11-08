"""per-key routing + budget pools/holds (V2 P1 2.1/2.2/2.5)

Revision ID: routing_rel13
Revises: c986cb801cce

New tables (no backfill — all new):
- key_routing_configs: one routing switch per key (CASCADE with the key).
- routing_decisions: append-only per-resolution audit (UNIQUE request_id).
- budget_pools: spend caps per scope+window (caps only, no parallel limiter).
- budget_events: append-only threshold/reset ledger (CASCADE with the pool).
- budget_holds: durable mirror of outstanding reservations
  (held -> settled/refunded/expired; run_id has NO FK — agent_runs lands in P4).

Downgrade drops all five tables.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = 'routing_rel13'
down_revision: str | None = 'c986cb801cce'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "key_routing_configs",
        sa.Column("api_key_id", sa.UUID(), sa.ForeignKey("api_keys.id", ondelete="CASCADE"), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("default_model", postgresql.JSONB(), nullable=True),
        sa.Column("prefs", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("strategy", sa.String(16), server_default="cost", nullable=False),
        sa.Column("allow_user_override", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("api_key_id", name="uq_key_routing_configs_key"),
    )
    op.create_index("ix_key_routing_configs_key", "key_routing_configs", ["api_key_id"])
    op.create_index("ix_key_routing_configs_created", "key_routing_configs", ["created_at"])

    op.create_table(
        "routing_decisions",
        sa.Column("api_key_id", sa.UUID(), sa.ForeignKey("api_keys.id", ondelete="CASCADE"), nullable=False),
        sa.Column("request_id", sa.String(64), nullable=False),
        sa.Column("candidates", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("excluded", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("selected_model", sa.Text(), nullable=True),
        sa.Column("selected_provider", sa.Text(), nullable=True),
        sa.Column("strategy", sa.String(16), nullable=False),
        sa.Column("override", postgresql.JSONB(), nullable=True),
        sa.Column("reasons", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("latency_ms", sa.Integer(), server_default="0", nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("request_id", name="uq_routing_decisions_request"),
    )
    op.create_index("ix_routing_decisions_key_created", "routing_decisions", ["api_key_id", "created_at"])
    op.create_index("ix_routing_decisions_created", "routing_decisions", ["created_at"])

    op.create_table(
        "budget_pools",
        sa.Column("scope_type", sa.String(16), nullable=False),
        sa.Column("scope_id", sa.UUID(), nullable=False),
        sa.Column("window", sa.String(16), quote=True, server_default="rolling", nullable=False),
        sa.Column("limit_usd", sa.Numeric(12, 2), nullable=False),
        sa.Column("notify_at_pct", sa.Integer(), server_default="80", nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scope_type", "scope_id", "window", name="uq_budget_pools_scope_window"),
        sa.CheckConstraint("scope_type IN ('user', 'org', 'key', 'agent')", name="ck_budget_pools_scope"),
        sa.CheckConstraint('"window" IN (\'rolling\', \'calendar_month\')', name="ck_budget_pools_window"),
        sa.CheckConstraint("limit_usd > 0", name="ck_budget_pools_limit_positive"),
        sa.CheckConstraint("notify_at_pct BETWEEN 1 AND 100", name="ck_budget_pools_notify_range"),
    )
    op.create_index("ix_budget_pools_scope", "budget_pools", ["scope_type", "scope_id"])
    op.create_index("ix_budget_pools_created", "budget_pools", ["created_at"])

    op.create_table(
        "budget_events",
        sa.Column("pool_id", sa.UUID(), sa.ForeignKey("budget_pools.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(32), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("kind IN ('threshold_exceeded', 'reset')", name="ck_budget_events_kind"),
    )
    op.create_index("ix_budget_events_pool_created", "budget_events", ["pool_id", "created_at"])
    op.create_index("ix_budget_events_created", "budget_events", ["created_at"])

    op.create_table(
        "budget_holds",
        sa.Column("scope_type", sa.String(16), nullable=False),
        sa.Column("scope_id", sa.UUID(), nullable=False),
        sa.Column("api_key_id", sa.UUID(), sa.ForeignKey("api_keys.id", ondelete="SET NULL"), nullable=True),
        sa.Column("run_id", sa.UUID(), nullable=True),
        sa.Column("amount_micros", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(16), server_default="held", nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("scope_type IN ('user', 'org', 'key', 'agent')", name="ck_budget_holds_scope"),
        sa.CheckConstraint(
            "status IN ('held', 'settled', 'refunded', 'expired')", name="ck_budget_holds_status"
        ),
        sa.CheckConstraint("amount_micros > 0", name="ck_budget_holds_amount_positive"),
    )
    op.create_index("ix_budget_holds_scope", "budget_holds", ["scope_type", "scope_id"])
    op.create_index("ix_budget_holds_status", "budget_holds", ["status"])
    op.create_index("ix_budget_holds_key", "budget_holds", ["api_key_id"])
    op.create_index("ix_budget_holds_created", "budget_holds", ["created_at"])


def downgrade() -> None:
    for table, indexes in (
        ("budget_holds", ("ix_budget_holds_scope", "ix_budget_holds_status",
                           "ix_budget_holds_key", "ix_budget_holds_created")),
        ("budget_events", ("ix_budget_events_pool_created", "ix_budget_events_created")),
        ("budget_pools", ("ix_budget_pools_scope", "ix_budget_pools_created")),
        ("routing_decisions", ("ix_routing_decisions_key_created", "ix_routing_decisions_created")),
        ("key_routing_configs", ("ix_key_routing_configs_key", "ix_key_routing_configs_created")),
    ):
        for index in indexes:
            op.drop_index(index, table_name=table)
        op.drop_table(table)
