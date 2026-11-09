"""Phase 6 memory/tracing/evals tables (6.1+6.2+6.3).

Revision ID: memory_p6
Revises: agents_p5

New tables (all new, no backfill), created in dependency order:
- memory_facts (scoped vault, correction chain via supersedes_id, status
  state machine; service-validated scope FKs per ERD §24).
- traces (TEXT trace_id PK) + spans (CASCADE with trace, self parent link).
- eval_datasets (XOR owner, per-scope unique names, soft-delete),
  eval_items (CASCADE), eval_runs (RESTRICT keeps history, append-only).

Tightens the P3 bare-UUID column its docstring promised once the memory
table landed:
- memory_fact_embeddings.fact_id -> memory_facts.id CASCADE

Downgrade drops the FK then the six tables.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = 'memory_p6'
down_revision: str | None = 'agents_p5'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "memory_facts",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("scope_type", sa.Text(), nullable=False),
        sa.Column("scope_id", sa.UUID(), nullable=False),
        sa.Column("agent_id", sa.UUID(), sa.ForeignKey("agents.id", ondelete="SET NULL"), nullable=True),
        sa.Column("content_cipher", sa.Text(), nullable=False),
        sa.Column("importance", sa.Float(), server_default="0.5", nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("provenance", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("supersedes_id", sa.UUID(), sa.ForeignKey("memory_facts.id", ondelete="SET NULL"), nullable=True),
        sa.Column("status", sa.Text(), server_default="active", nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("scope_type IN ('user', 'org', 'agent')", name="ck_memory_facts_scope_type"),
        sa.CheckConstraint("importance >= 0 AND importance <= 1", name="ck_memory_facts_importance"),
        sa.CheckConstraint("status IN ('active', 'corrected', 'deleted')", name="ck_memory_facts_status"),
    )
    op.create_index("ix_memory_facts_scope_status", "memory_facts", ["scope_type", "scope_id", "status"])
    op.create_index("ix_memory_facts_agent", "memory_facts", ["agent_id"])
    op.create_index("ix_memory_facts_expires", "memory_facts", ["expires_at"])

    op.create_foreign_key("fk_memory_fact_embeddings_fact",
                          "memory_fact_embeddings", "memory_facts",
                          ["fact_id"], ["id"], ondelete="CASCADE")

    op.create_table(
        "traces",
        sa.Column("trace_id", sa.Text(), nullable=False),
        sa.Column("scope_type", sa.Text(), nullable=False),
        sa.Column("scope_id", sa.UUID(), nullable=False),
        sa.Column("root_kind", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("trace_id"),
        sa.CheckConstraint("scope_type IN ('user', 'org')", name="ck_traces_scope_type"),
        sa.CheckConstraint("root_kind IN ('chat', 'agent_run', 'tool_invoke', 'retrieval')", name="ck_traces_root_kind"),
        sa.CheckConstraint("status IN ('running', 'succeeded', 'failed')", name="ck_traces_status"),
    )
    op.create_index("ix_traces_scope_started", "traces", ["scope_type", "scope_id", "started_at"])
    op.create_index("ix_traces_status", "traces", ["status"])

    op.create_table(
        "spans",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("span_id", sa.Text(), nullable=False),
        sa.Column("trace_id", sa.Text(), sa.ForeignKey("traces.trace_id", ondelete="CASCADE"), nullable=False),
        sa.Column("parent_span_id", sa.Text(), sa.ForeignKey("spans.span_id", ondelete="SET NULL"), nullable=True),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        sa.Column("tokens", postgresql.JSONB(), nullable=True),
        sa.Column("cost_usd", sa.Numeric(12, 6), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("span_id", name="uq_spans_span_id"),
        sa.CheckConstraint(
            "kind IN ('gateway', 'guardrail', 'routing', 'model', "
            "'retrieval', 'embedding', 'tool', 'agent_step', 'memory')",
            name="ck_spans_kind"),
    )
    op.create_index("ix_spans_trace", "spans", ["trace_id"])
    op.create_index("ix_spans_parent", "spans", ["parent_span_id"])
    op.create_index("ix_spans_kind", "spans", ["kind"])

    op.create_table(
        "eval_datasets",
        sa.Column("owner_user_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("owner_org_id", sa.UUID(), sa.ForeignKey("organizations.id"), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("is_deleted", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_by", sa.UUID(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("(owner_user_id IS NULL) <> (owner_org_id IS NULL)", name="ck_eval_datasets_owner_xor"),
    )
    op.create_index("uq_eval_datasets_user_name", "eval_datasets", ["owner_user_id", "name"],
                    unique=True, postgresql_where=sa.text("owner_user_id IS NOT NULL AND is_deleted = false"))
    op.create_index("uq_eval_datasets_org_name", "eval_datasets", ["owner_org_id", "name"],
                    unique=True, postgresql_where=sa.text("owner_org_id IS NOT NULL AND is_deleted = false"))
    op.create_index("ix_eval_datasets_user", "eval_datasets", ["owner_user_id"])
    op.create_index("ix_eval_datasets_org", "eval_datasets", ["owner_org_id"])
    op.create_index("ix_eval_datasets_created", "eval_datasets", ["created_at"])

    op.create_table(
        "eval_items",
        sa.Column("dataset_id", sa.UUID(), sa.ForeignKey("eval_datasets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("input_ref", sa.Text(), nullable=False),
        sa.Column("expected", postgresql.JSONB(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_eval_items_dataset", "eval_items", ["dataset_id"])

    op.create_table(
        "eval_runs",
        sa.Column("dataset_id", sa.UUID(), sa.ForeignKey("eval_datasets.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("target_type", sa.Text(), nullable=False),
        sa.Column("target_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default="queued", nullable=False),
        sa.Column("aggregate", postgresql.JSONB(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "target_type IN ('prompt_version', 'agent_version', 'retrieval_config')",
            name="ck_eval_runs_target_type"),
        sa.CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed')", name="ck_eval_runs_status"),
    )
    op.create_index("ix_eval_runs_dataset_created", "eval_runs", ["dataset_id", "created_at"])
    op.create_index("ix_eval_runs_target", "eval_runs", ["target_type", "target_id"])


def downgrade() -> None:
    op.drop_constraint("fk_memory_fact_embeddings_fact",
                       "memory_fact_embeddings", type_="foreignkey")
    for table, indexes in (
        ("eval_runs", ("ix_eval_runs_dataset_created", "ix_eval_runs_target")),
        ("eval_items", ("ix_eval_items_dataset",)),
        ("eval_datasets", ("uq_eval_datasets_user_name",
                           "uq_eval_datasets_org_name",
                           "ix_eval_datasets_user", "ix_eval_datasets_org",
                           "ix_eval_datasets_created")),
        ("spans", ("ix_spans_trace", "ix_spans_parent", "ix_spans_kind")),
        ("traces", ("ix_traces_scope_started", "ix_traces_status")),
        ("memory_facts", ("ix_memory_facts_scope_status",
                          "ix_memory_facts_agent", "ix_memory_facts_expires")),
    ):
        for index in indexes:
            op.drop_index(index, table_name=table)
    for table in ("eval_runs", "eval_items", "eval_datasets",
                  "spans", "traces", "memory_facts"):
        op.drop_table(table)
