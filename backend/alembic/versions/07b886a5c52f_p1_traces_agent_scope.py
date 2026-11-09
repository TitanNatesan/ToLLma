"""P1.3 agent-scoped traces: allow ``agent`` scope on ``traces``.

Revision ID: 07b886a5c52f
Revises: 262c5b5bc23a

Widens ``ck_traces_scope_type`` to ('user', 'org', 'agent') so agent runs
can anchor their trace roots to the agent (read-gated by owner-or-runner-
grant in api/traces/service.py, never by scope alone). No data rewrite:
existing 'user'/'org' rows satisfy the new CHECK verbatim.

Downgrade restores the two-scope CHECK and fails loudly when agent rows
exist (delete/re-scope them first — the CHECK violation names the rows).
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '07b886a5c52f'
down_revision: str | None = '262c5b5bc23a'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("ck_traces_scope_type", "traces", type_="check")
    op.create_check_constraint(
        "ck_traces_scope_type", "traces",
        sa.text("scope_type IN ('user', 'org', 'agent')"))


def downgrade() -> None:
    # No data rewrite: PostgreSQL validates existing rows against the
    # restored CHECK and aborts (no rows touched) while agent rows exist.
    op.drop_constraint("ck_traces_scope_type", "traces", type_="check")
    op.create_check_constraint(
        "ck_traces_scope_type", "traces",
        sa.text("scope_type IN ('user', 'org')"))
