"""DB-05 budget-hold request_id idempotency (nullable + partial UQ).

Adds BudgetHold.request_id (nullable, no backfill — existing rows keep NULL
and stay exempt from the constraint) plus a partial unique index on
request_id WHERE request_id IS NOT NULL so a retried reserve with the same
request_id adopts instead of inserting a duplicate held row.

Index note: plain CREATE INDEX (not CONCURRENTLY) because env.py runs
migrations inside `context.begin_transaction()` (backend/alembic/env.py),
which forbids CONCURRENTLY. Same zero-downtime pattern as
db03_budget_hold_run_fk (FK NOT VALID + VALIDATE there; here a nullable
column + partial index: no table rewrite, instant scan on a small table).

Downgrade drops the index then the column (reverse order).
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = 'db05_budget_hold_request_id'
down_revision: str | None = 'db03_budget_hold_run_fk'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("budget_holds", sa.Column("request_id", sa.String(128), nullable=True))
    op.create_index(
        "uq_budget_holds_request_id",
        "budget_holds",
        ["request_id"],
        unique=True,
        postgresql_where=sa.text("request_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_budget_holds_request_id", table_name="budget_holds")
    op.drop_column("budget_holds", "request_id")
