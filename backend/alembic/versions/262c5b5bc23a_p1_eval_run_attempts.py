"""P1.2 durable eval worker: attempt tracking on ``eval_runs``.

Revision ID: 262c5b5bc23a
Revises: embd_owner_scope

Additive only: ``attempts`` (worker claim counter, server default 0 for
existing queued rows) + ``last_error`` (truncated failure note for the next
retry / ops). The scheduler worker increments ``attempts`` on claim and
parks runs back to ``queued`` below MAX attempts, ``failed`` at/above it —
restart recovery replays the same counter, never a second ledger.

Downgrade drops both columns.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '262c5b5bc23a'
down_revision: str | None = 'embd_owner_scope'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("eval_runs", sa.Column(
        "attempts", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("eval_runs", sa.Column(
        "last_error", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("eval_runs", "last_error")
    op.drop_column("eval_runs", "attempts")
