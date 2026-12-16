"""Phase 4a async runtime: durable agent/eval/tool/kb worker state.

Revision ID: p4a_async_runtime
Revises: acct_p3_canonical_ledger
Create Date: 2026-12-16

Additive only:
* ``agent_runs`` gains encrypted ``input_cipher``, claim/recovery columns
  (``attempts``, ``heartbeat_at``, ``last_error``) and a status/heartbeat
  index for stale-run reclaim.
* ``tools`` gains nullable ``endpoint`` for stored HTTP targets.
* ``eval_runs`` gains nullable ``model_id`` (FK to models) and
  ``finished_at``.
* ``kb_ingest_jobs`` gains nullable ``next_attempt_at`` for bounded retry
  backoff.

Downgrade drops the added indexes/constraints/columns.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = 'p4a_async_runtime'
down_revision: str | None = 'acct_p3_canonical_ledger'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agent_runs", sa.Column("input_cipher", sa.Text(), nullable=True))
    op.add_column("agent_runs", sa.Column(
        "attempts", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("agent_runs", sa.Column(
        "heartbeat_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("agent_runs", sa.Column("last_error", sa.Text(), nullable=True))
    op.create_index(
        "ix_agent_runs_status_heartbeat", "agent_runs",
        ["status", "heartbeat_at"], unique=False)

    op.add_column("tools", sa.Column("endpoint", sa.Text(), nullable=True))

    op.add_column("eval_runs", sa.Column(
        "model_id", sa.UUID(), nullable=True))
    op.add_column("eval_runs", sa.Column(
        "finished_at", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key(
        "fk_eval_runs_model_id_models", "eval_runs", "models",
        ["model_id"], ["id"], ondelete="SET NULL")
    op.create_index(
        "ix_eval_runs_model_id", "eval_runs", ["model_id"], unique=False)

    op.add_column("kb_ingest_jobs", sa.Column(
        "next_attempt_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("kb_ingest_jobs", "next_attempt_at")

    op.drop_index("ix_eval_runs_model_id", table_name="eval_runs")
    op.drop_constraint(
        "fk_eval_runs_model_id_models", "eval_runs", type_="foreignkey")
    op.drop_column("eval_runs", "finished_at")
    op.drop_column("eval_runs", "model_id")

    op.drop_column("tools", "endpoint")

    op.drop_index("ix_agent_runs_status_heartbeat", table_name="agent_runs")
    op.drop_column("agent_runs", "last_error")
    op.drop_column("agent_runs", "heartbeat_at")
    op.drop_column("agent_runs", "attempts")
    op.drop_column("agent_runs", "input_cipher")
