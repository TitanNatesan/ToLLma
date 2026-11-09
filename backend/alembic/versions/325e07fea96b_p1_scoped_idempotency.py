"""P1.4 scoped-uniqueness idempotency: replace the derived-key shim.

Revision ID: 325e07fea96b
Revises: 07b886a5c52f

Global ``idempotency_key`` uniqueness forced cross-tenant collisions, which
the code worked around with derived keys (``key::tenant=...`` /
``key::kb=...`` stored in the same column). This migration replaces the
shim with real scoped uniqueness:

- ``agent_runs``: drop ``uq_agent_runs_key`` (global), add
  ``uq_agent_runs_agent_key`` (agent_id, idempotency_key). No new column:
  every run already carries its agent.
- ``kb_ingest_jobs``: add ``kb_id`` (backfilled from the parent document),
  drop ``uq_kb_ingest_jobs_key`` (global), add ``uq_kb_ingest_jobs_kb_key``
  (kb_id, idempotency_key).

Upgrade safety: the old global UQ guarantees no (scope, key) duplicates can
pre-exist, so the new constraints build cleanly. Legacy derived-key rows
(``::tenant=`` / ``::kb=`` suffixes) stay valid unique strings and keep
replaying — the code simply stops minting them. Orphan jobs (doc gone but
job row surviving — impossible via the CASCADE FK, guarded anyway) are
dropped before the NOT NULL is enforced.

Downgrade restores the global UQs and drops ``kb_id``. It fails loudly
(PG unique violation, no rows touched) when cross-scope key reuse has
happened since the upgrade — resolve by re-scoping those keys first.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '325e07fea96b'
down_revision: str | None = '07b886a5c52f'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # --- agent_runs: global -> (agent_id, key) ---
    op.drop_constraint("uq_agent_runs_key", "agent_runs", type_="unique")
    op.create_unique_constraint(
        "uq_agent_runs_agent_key", "agent_runs", ["agent_id", "idempotency_key"])

    # --- kb_ingest_jobs: stage kb_id, backfill, enforce ---
    op.add_column("kb_ingest_jobs", sa.Column(
        "kb_id", sa.Uuid(), sa.ForeignKey("knowledge_bases.id", ondelete="CASCADE"),
        nullable=True))
    op.execute(sa.text(
        "UPDATE kb_ingest_jobs j SET kb_id = d.kb_id "
        "FROM kb_documents d WHERE d.id = j.doc_id"))
    op.execute(sa.text(
        "DELETE FROM kb_ingest_jobs WHERE kb_id IS NULL"))
    op.alter_column("kb_ingest_jobs", "kb_id", nullable=False)
    op.drop_constraint("uq_kb_ingest_jobs_key", "kb_ingest_jobs", type_="unique")
    op.create_index("ix_kb_ingest_jobs_kb", "kb_ingest_jobs", ["kb_id"])
    op.create_unique_constraint(
        "uq_kb_ingest_jobs_kb_key", "kb_ingest_jobs", ["kb_id", "idempotency_key"])


def downgrade() -> None:
    # LOSSY: dropping ``kb_ingest_jobs.kb_id`` destroys the scope the scoped
    # uniqueness depends on. After downgrade, same-key rows that lived in
    # different KBs collide under the restored global UQ (the create above
    # aborts untouched on violation - resolve by re-scoping those keys
    # first), and per-KB replay attribution is unrecoverable from the DB
    # alone (re-upload to rebuild). No data rows are deleted by this path.
    op.drop_constraint(
        "uq_kb_ingest_jobs_kb_key", "kb_ingest_jobs", type_="unique")
    op.drop_index("ix_kb_ingest_jobs_kb", table_name="kb_ingest_jobs")
    # Restore the global UQ: aborts untouched (PG violation) while
    # cross-scope key reuse from the scoped era still exists.
    op.create_unique_constraint(
        "uq_kb_ingest_jobs_key", "kb_ingest_jobs", ["idempotency_key"])
    op.drop_column("kb_ingest_jobs", "kb_id")
    op.drop_constraint(
        "uq_agent_runs_agent_key", "agent_runs", type_="unique")
    op.create_unique_constraint(
        "uq_agent_runs_key", "agent_runs", ["idempotency_key"])
