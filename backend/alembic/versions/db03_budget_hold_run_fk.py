"""DB-03 budget-hold run FK (nullable SET NULL + run_id index).

Revision ID: db03_budget_hold_run_fk
Revises: sec04_credential_kek

Adds the deferred BudgetHold.run_id -> agent_runs.id FK (nullable,
ON DELETE SET NULL; CASCADE/RESTRICT are forbidden on money rows) plus
the ix_budget_holds_run_id index. No data changes, no nullability change
(run_id was already nullable).

Index note: plain CREATE INDEX (not CONCURRENTLY) because env.py runs
migrations inside `context.begin_transaction()` (backend/alembic/env.py:40),
which forbids CONCURRENTLY. Safe: both tables are empty per the DB-03 audit
(0 orphans), so the scan + VALIDATE CONSTRAINT are instant and the
share-lock is negligible on a small table. FK is added NOT VALID then
VALIDATEd so any future concurrent use follows the zero-downtime pattern.

Downgrade drops the FK constraint then the index (reverse order).
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = 'db03_budget_hold_run_fk'
down_revision: str | None = 'sec04_credential_kek'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index("ix_budget_holds_run_id", "budget_holds", ["run_id"])
    op.execute(sa.text(
        "ALTER TABLE budget_holds ADD CONSTRAINT fk_budget_holds_run_id "
        "FOREIGN KEY (run_id) REFERENCES agent_runs(id) "
        "ON DELETE SET NULL NOT VALID"
    ))
    op.execute(sa.text(
        "ALTER TABLE budget_holds VALIDATE CONSTRAINT fk_budget_holds_run_id"
    ))


def downgrade() -> None:
    op.execute(sa.text(
        "ALTER TABLE budget_holds DROP CONSTRAINT IF EXISTS fk_budget_holds_run_id"
    ))
    op.drop_index("ix_budget_holds_run_id", table_name="budget_holds")
