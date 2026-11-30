"""DB-02/DB-11 missing FK indexes (15 plain btree indexes).

Revision ID: db02_db11_missing_fk_indexes
Revises: db05_budget_hold_request_id

Adds the deferred FK-supporting indexes found missing by the DB-02/DB-11
audit. All 15 are plain btree indexes on UUID FK columns, convention
``ix_<table>_<column>``. No data changes, no FK changes, no nullability
changes — indexes only:

- mcp_servers.secret_id, tools.mcp_server_id, tool_credentials.secret_id
- agents.active_version_id
- agent_runs.agent_id (dedicated index despite the leading-column coverage
  of uq_agent_runs_agent_key — DB-02), initiated_by_user_id, cancelled_by
- prompt_versions.agent_version_id, created_by
- knowledge_bases.dual_write_model_id
- kb_embedding_migrations.from_model_id, to_model_id
- memory_facts.supersedes_id
- agent_approvals.step_id, decided_by

budget_holds.run_id is intentionally excluded: its index+FK are owned and
applied by ancestor db03_budget_hold_run_fk (unconditional DDL, verified
live). This migration adds only the 15 listed indexes and performs no
budget_holds work.

Index note: plain CREATE INDEX (not CONCURRENTLY) because env.py runs
migrations inside `context.begin_transaction()`
(backend/alembic/env.py), which forbids CONCURRENTLY. Same pattern as
db03_budget_hold_run_fk / db05_budget_hold_request_id. Safe: the
affected tables are small dimension tables plus the (empty) agent-run
ledger, so the scans are instant and the share-lock is negligible.

Downgrade drops the indexes in reverse order.
"""
from collections.abc import Sequence

from alembic import op

revision: str = 'db02_db11_missing_fk_indexes'
down_revision: str | None = 'db05_budget_hold_request_id'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEXES: tuple[tuple[str, str, list[str]], ...] = (
    ("ix_mcp_servers_secret_id", "mcp_servers", ["secret_id"]),
    ("ix_tools_mcp_server_id", "tools", ["mcp_server_id"]),
    ("ix_tool_credentials_secret_id", "tool_credentials", ["secret_id"]),
    ("ix_agents_active_version_id", "agents", ["active_version_id"]),
    ("ix_agent_runs_agent_id", "agent_runs", ["agent_id"]),
    ("ix_agent_runs_initiated_by_user_id", "agent_runs", ["initiated_by_user_id"]),
    ("ix_agent_runs_cancelled_by", "agent_runs", ["cancelled_by"]),
    ("ix_agent_approvals_step_id", "agent_approvals", ["step_id"]),
    ("ix_agent_approvals_decided_by", "agent_approvals", ["decided_by"]),
    ("ix_prompt_versions_agent_version_id", "prompt_versions", ["agent_version_id"]),
    ("ix_prompt_versions_created_by", "prompt_versions", ["created_by"]),
    ("ix_knowledge_bases_dual_write_model_id", "knowledge_bases", ["dual_write_model_id"]),
    ("ix_kb_embedding_migrations_from_model_id", "kb_embedding_migrations", ["from_model_id"]),
    ("ix_kb_embedding_migrations_to_model_id", "kb_embedding_migrations", ["to_model_id"]),
    ("ix_memory_facts_supersedes_id", "memory_facts", ["supersedes_id"]),
)


def upgrade() -> None:
    for name, table, columns in _INDEXES:
        op.create_index(name, table, columns)


def downgrade() -> None:
    for name, table, _columns in reversed(_INDEXES):
        op.drop_index(name, table_name=table)
