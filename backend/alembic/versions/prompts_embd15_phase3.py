"""prompt library + embedding registry + embedding-space mappings (V2 Phase 3 3.1/3.6/3.7)

Revision ID: prompts_embd15
Revises: routing_rel13

New tables (no backfill — all new):
- prompt_templates (+current_version_id pointer), prompt_versions (immutable),
  prompt_associations (agent slot bindings; agent_version_id is a bare UUID
  until the agents tables land in P4).
- embedding_models: session-API-managed registry (no seed rows).
- kb_chunk_embeddings, kb_embedding_migrations, memory_fact_embeddings:
  per-space mapping rows (UNIQUE per space, queued|indexed|failed|stale).
  chunk_id/kb_id/fact_id stay bare UUIDs until the KB/memory tables land.

Downgrade drops all seven tables.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = 'prompts_embd15'
down_revision: str | None = 'routing_rel13'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "prompt_templates",
        sa.Column("owner_user_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("owner_org_id", sa.UUID(), sa.ForeignKey("organizations.id"), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("variable_schema", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        # current_version_id added AFTER prompt_versions exists (circular FK).
        sa.Column("is_archived", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("is_deleted", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_by", sa.UUID(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("(owner_user_id IS NULL) <> (owner_org_id IS NULL)", name="ck_prompt_templates_owner_xor"),
    )
    op.create_index("uq_prompt_templates_user_name", "prompt_templates", ["owner_user_id", "name"],
                    unique=True, postgresql_where=sa.text("owner_user_id IS NOT NULL AND is_deleted = false"))
    op.create_index("uq_prompt_templates_org_name", "prompt_templates", ["owner_org_id", "name"],
                    unique=True, postgresql_where=sa.text("owner_org_id IS NOT NULL AND is_deleted = false"))
    op.create_index("ix_prompt_templates_user", "prompt_templates", ["owner_user_id"])
    op.create_index("ix_prompt_templates_org", "prompt_templates", ["owner_org_id"])
    op.create_index("ix_prompt_templates_created", "prompt_templates", ["created_at"])

    op.create_table(
        "prompt_versions",
        sa.Column("template_id", sa.UUID(), sa.ForeignKey("prompt_templates.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("system_text", sa.Text(), nullable=True),
        sa.Column("user_template", sa.Text(), nullable=False),
        sa.Column("params", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("slot", sa.String(64), nullable=True),
        sa.Column("agent_version_id", sa.UUID(), nullable=True),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), server_default="draft", nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("template_id", "version_no", name="uq_prompt_versions_no"),
        sa.CheckConstraint("status IN ('draft', 'published', 'archived')", name="ck_prompt_versions_status"),
    )
    op.create_index("uq_prompt_versions_open_draft", "prompt_versions", ["template_id"],
                    unique=True, postgresql_where=sa.text("status = 'draft'"))
    op.add_column("prompt_templates",
                  sa.Column("current_version_id", sa.UUID(), nullable=True))
    op.create_foreign_key("fk_prompt_templates_current_version", "prompt_templates",
                          "prompt_versions", ["current_version_id"], ["id"],
                          ondelete="SET NULL")
    op.create_index("ix_prompt_versions_template_created", "prompt_versions", ["template_id", "created_at"])
    op.create_index("ix_prompt_versions_sha", "prompt_versions", ["sha256"])

    op.create_table(
        "prompt_associations",
        sa.Column("agent_version_id", sa.UUID(), nullable=False),
        sa.Column("prompt_version_id", sa.UUID(), sa.ForeignKey("prompt_versions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("slot", sa.String(64), server_default="default", nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("agent_version_id", "prompt_version_id", "slot", name="uq_prompt_associations_slot"),
    )
    op.create_index("ix_prompt_associations_agent", "prompt_associations", ["agent_version_id"])
    op.create_index("ix_prompt_associations_version", "prompt_associations", ["prompt_version_id"])

    op.create_table(
        "embedding_models",
        sa.Column("model_key", sa.String(128), nullable=False),
        sa.Column("provider", sa.String(16), nullable=False),
        sa.Column("version", sa.String(32), server_default="1", nullable=False),
        sa.Column("deployment_ref", sa.Text(), nullable=True),
        sa.Column("dimensions", sa.Integer(), nullable=True),
        sa.Column("modalities", postgresql.ARRAY(sa.Text()), server_default=sa.text("'{text}'::text[]"), nullable=False),
        sa.Column("metric", sa.String(16), server_default="cosine", nullable=False),
        sa.Column("encoding_format", sa.String(16), server_default="float", nullable=False),
        sa.Column("query_prefix", sa.Text(), server_default="", nullable=False),
        sa.Column("doc_prefix", sa.Text(), server_default="", nullable=False),
        sa.Column("normalize", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.Column("max_input_chars", sa.Integer(), nullable=True),
        sa.Column("max_batch", sa.Integer(), nullable=True),
        sa.Column("scope", sa.String(16), server_default="platform", nullable=False),
        sa.Column("status", sa.String(16), server_default="active", nullable=False),
        sa.Column("price_per_million", sa.Numeric(12, 6), server_default="0", nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("model_key", name="uq_embedding_models_key"),
        sa.CheckConstraint("provider IN ('local', 'external')", name="ck_embedding_models_provider"),
        sa.CheckConstraint("dimensions IS NULL OR dimensions > 0", name="ck_embedding_models_dims"),
        sa.CheckConstraint("metric IN ('cosine', 'dot')", name="ck_embedding_models_metric"),
        sa.CheckConstraint("encoding_format IN ('float', 'base64')", name="ck_embedding_models_encoding"),
        sa.CheckConstraint("scope IN ('platform', 'org')", name="ck_embedding_models_scope"),
        sa.CheckConstraint("status IN ('active', 'deprecated', 'disabled')", name="ck_embedding_models_status"),
        sa.CheckConstraint("max_input_chars IS NULL OR max_input_chars > 0", name="ck_embedding_models_max_chars"),
        sa.CheckConstraint("max_batch IS NULL OR max_batch > 0", name="ck_embedding_models_max_batch"),
    )
    op.create_index("ix_embedding_models_status", "embedding_models", ["status"])

    op.create_table(
        "kb_chunk_embeddings",
        sa.Column("chunk_id", sa.UUID(), nullable=False),
        sa.Column("embedding_model_id", sa.UUID(), sa.ForeignKey("embedding_models.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("collection_name", sa.Text(), nullable=False),
        sa.Column("point_id", sa.UUID(), nullable=False),
        sa.Column("indexing_status", sa.Text(), server_default="queued", nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("indexed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("chunk_id", "embedding_model_id", name="uq_kb_chunk_embeddings_space"),
        sa.UniqueConstraint("point_id", name="uq_kb_chunk_embeddings_point"),
        sa.CheckConstraint("indexing_status IN ('queued', 'indexed', 'failed', 'stale')",
                           name="ck_kb_chunk_embeddings_status"),
    )
    op.create_index("ix_kb_chunk_embeddings_chunk", "kb_chunk_embeddings", ["chunk_id"])
    op.create_index("ix_kb_chunk_embeddings_model_status", "kb_chunk_embeddings",
                    ["embedding_model_id", "indexing_status"])

    op.create_table(
        "kb_embedding_migrations",
        sa.Column("kb_id", sa.UUID(), nullable=False),
        sa.Column("from_model_id", sa.UUID(), sa.ForeignKey("embedding_models.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("to_model_id", sa.UUID(), sa.ForeignKey("embedding_models.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("state", sa.Text(), server_default="in_progress", nullable=False),
        sa.Column("total_chunks", sa.Integer(), server_default="0", nullable=False),
        sa.Column("indexed_chunks", sa.Integer(), server_default="0", nullable=False),
        sa.Column("validation", postgresql.JSONB(), nullable=True),
        sa.Column("cut_over_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("kb_id", "to_model_id", name="uq_kb_embedding_migrations_target"),
        sa.CheckConstraint("from_model_id <> to_model_id", name="ck_kb_embedding_migrations_models_differ"),
        sa.CheckConstraint("state IN ('in_progress', 'validated', 'cut_over', 'rolled_back', 'retired')",
                           name="ck_kb_embedding_migrations_state"),
    )
    op.create_index("ix_kb_embedding_migrations_kb_state", "kb_embedding_migrations", ["kb_id", "state"])

    op.create_table(
        "memory_fact_embeddings",
        sa.Column("fact_id", sa.UUID(), nullable=False),
        sa.Column("embedding_model_id", sa.UUID(), sa.ForeignKey("embedding_models.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("collection_name", sa.Text(), nullable=False),
        sa.Column("point_id", sa.UUID(), nullable=False),
        sa.Column("indexing_status", sa.Text(), server_default="queued", nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("indexed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("fact_id", "embedding_model_id", name="uq_memory_fact_embeddings_space"),
        sa.UniqueConstraint("point_id", name="uq_memory_fact_embeddings_point"),
        sa.CheckConstraint("indexing_status IN ('queued', 'indexed', 'failed', 'stale')",
                           name="ck_memory_fact_embeddings_status"),
    )
    op.create_index("ix_memory_fact_embeddings_fact", "memory_fact_embeddings", ["fact_id"])
    op.create_index("ix_memory_fact_embeddings_model_status", "memory_fact_embeddings",
                    ["embedding_model_id", "indexing_status"])


def downgrade() -> None:
    for table, indexes in (
        ("memory_fact_embeddings", ("ix_memory_fact_embeddings_fact",
                                    "ix_memory_fact_embeddings_model_status")),
        ("kb_embedding_migrations", ("ix_kb_embedding_migrations_kb_state",)),
        ("kb_chunk_embeddings", ("ix_kb_chunk_embeddings_chunk",
                                 "ix_kb_chunk_embeddings_model_status")),
        ("embedding_models", ("ix_embedding_models_status",)),
        ("prompt_associations", ("ix_prompt_associations_agent",
                                "ix_prompt_associations_version")),
        ("prompt_versions", ("uq_prompt_versions_open_draft",
                            "ix_prompt_versions_template_created",
                            "ix_prompt_versions_sha")),
        ("prompt_templates", ("uq_prompt_templates_user_name",
                             "uq_prompt_templates_org_name",
                             "ix_prompt_templates_user",
                             "ix_prompt_templates_org",
                             "ix_prompt_templates_created")),
    ):
        for index in indexes:
            op.drop_index(index, table_name=table)
    op.drop_constraint("fk_prompt_templates_current_version", "prompt_templates",
                       type_="foreignkey")
    op.drop_column("prompt_templates", "current_version_id")
    for table in ("memory_fact_embeddings", "kb_embedding_migrations",
                  "kb_chunk_embeddings", "embedding_models",
                  "prompt_associations", "prompt_versions", "prompt_templates"):
        op.drop_table(table)
