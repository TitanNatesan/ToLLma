"""Knowledge bases + documents + chunks + ingest jobs (V2 Phase 4 KB part).

Revision ID: kb_phase4
Revises: prompts_embd15

New tables (no backfill — all new):
- knowledge_bases (owner XOR, embedding_model_id read pin, chunking/
  retrieval configs, retention_days, dual_write_model_id flag; soft-delete).
- kb_documents (versioned rows; content_hash + (filename, version_no) UQs;
  status incl. purged tombstone; provenance; storage two-phase mark).
- kb_chunks (ERD §8 exact: no point columns; points live in
  kb_chunk_embeddings from P3).
- kb_ingest_jobs (persist-state pipeline stages; idempotency_key UQ).

Tightens two P3 bare-UUID columns into real FKs (their docstring promised
this once the KB tables landed):
- kb_chunk_embeddings.chunk_id -> kb_chunks.id CASCADE
- kb_embedding_migrations.kb_id -> knowledge_bases.id CASCADE

Downgrade drops the two FKs then the four tables.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = 'kb_phase4'
down_revision: str | None = 'prompts_embd15'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "knowledge_bases",
        sa.Column("owner_user_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("owner_org_id", sa.UUID(), sa.ForeignKey("organizations.id"), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("embedding_model_id", sa.UUID(), sa.ForeignKey("embedding_models.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("chunking_config", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("retrieval_config", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("retention_days", sa.Integer(), nullable=True),
        sa.Column("dual_write_model_id", sa.UUID(), sa.ForeignKey("embedding_models.id", ondelete="SET NULL"), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("is_deleted", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("deleted_by", sa.UUID(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("(owner_user_id IS NULL) <> (owner_org_id IS NULL)", name="ck_knowledge_bases_owner_xor"),
        sa.CheckConstraint("retention_days IS NULL OR retention_days > 0", name="ck_knowledge_bases_retention_days"),
    )
    op.create_index("uq_knowledge_bases_user_name", "knowledge_bases", ["owner_user_id", "name"],
                    unique=True, postgresql_where=sa.text("owner_user_id IS NOT NULL AND is_deleted = false"))
    op.create_index("uq_knowledge_bases_org_name", "knowledge_bases", ["owner_org_id", "name"],
                    unique=True, postgresql_where=sa.text("owner_org_id IS NOT NULL AND is_deleted = false"))
    op.create_index("ix_knowledge_bases_user", "knowledge_bases", ["owner_user_id"])
    op.create_index("ix_knowledge_bases_org", "knowledge_bases", ["owner_org_id"])
    op.create_index("ix_knowledge_bases_created", "knowledge_bases", ["created_at"])
    op.create_index("ix_knowledge_bases_model", "knowledge_bases", ["embedding_model_id"])

    op.create_table(
        "kb_documents",
        sa.Column("kb_id", sa.UUID(), sa.ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("mime", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("storage_uri", sa.Text(), nullable=False),
        sa.Column("storage_deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), server_default="uploaded", nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("provenance", postgresql.JSONB(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("kb_id", "content_hash", name="uq_kb_documents_hash"),
        sa.UniqueConstraint("kb_id", "filename", "version_no", name="uq_kb_documents_version"),
        sa.CheckConstraint("status IN ('uploaded', 'extracting', 'chunking', 'embedding', 'ready', 'failed', 'purged')",
                           name="ck_kb_documents_status"),
        sa.CheckConstraint("size_bytes > 0", name="ck_kb_documents_size"),
    )
    op.create_index("ix_kb_documents_kb_status", "kb_documents", ["kb_id", "status"])

    op.create_table(
        "kb_chunks",
        sa.Column("doc_id", sa.UUID(), sa.ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("chunk_no", sa.Integer(), nullable=False),
        sa.Column("chars", sa.Text(), nullable=False),
        sa.Column("token_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("metadata_", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("status", sa.Text(), server_default="pending", nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("doc_id", "chunk_no", name="uq_kb_chunks_no"),
        sa.CheckConstraint("status IN ('pending', 'embedded', 'failed')",
                           name="ck_kb_chunks_status"),
        sa.CheckConstraint("token_count >= 0", name="ck_kb_chunks_tokens"),
    )
    op.create_index("ix_kb_chunks_doc_status", "kb_chunks", ["doc_id", "status"])

    op.create_table(
        "kb_ingest_jobs",
        sa.Column("doc_id", sa.UUID(), sa.ForeignKey("kb_documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("stage", sa.Text(), server_default="queued", nullable=False),
        sa.Column("attempt", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.Text(), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key", name="uq_kb_ingest_jobs_key"),
        sa.CheckConstraint("stage IN ('queued', 'upload', 'extract', 'chunk', 'embed', 'index', 'done', 'failed')",
                           name="ck_kb_ingest_jobs_stage"),
    )
    op.create_index("ix_kb_ingest_jobs_stage_updated", "kb_ingest_jobs", ["stage", "updated_at"])
    op.create_index("ix_kb_ingest_jobs_doc", "kb_ingest_jobs", ["doc_id"])

    # FK guard: P3 mapping tables used bare UUIDs (no KB tables yet), so
    # live rows may dangle. Clean orphans before tightening, or the FK
    # create fails on existing data (fresh tables are empty, so this only
    # drops pre-KB orphans).
    op.execute(sa.text(
        "DELETE FROM kb_chunk_embeddings WHERE chunk_id NOT IN "
        "(SELECT id FROM kb_chunks)"))
    op.execute(sa.text(
        "DELETE FROM kb_embedding_migrations WHERE kb_id NOT IN "
        "(SELECT id FROM knowledge_bases)"))
    op.create_foreign_key("fk_kb_chunk_embeddings_chunk", "kb_chunk_embeddings",
                          "kb_chunks", ["chunk_id"], ["id"], ondelete="CASCADE")
    op.create_foreign_key("fk_kb_embedding_migrations_kb", "kb_embedding_migrations",
                          "knowledge_bases", ["kb_id"], ["id"], ondelete="CASCADE")


def downgrade() -> None:
    op.drop_constraint("fk_kb_embedding_migrations_kb", "kb_embedding_migrations",
                       type_="foreignkey")
    op.drop_constraint("fk_kb_chunk_embeddings_chunk", "kb_chunk_embeddings",
                       type_="foreignkey")
    for table, indexes in (
        ("kb_ingest_jobs", ("ix_kb_ingest_jobs_stage_updated",
                            "ix_kb_ingest_jobs_doc")),
        ("kb_chunks", ("ix_kb_chunks_doc_status",)),
        ("kb_documents", ("ix_kb_documents_kb_status",)),
        ("knowledge_bases", ("uq_knowledge_bases_user_name",
                             "uq_knowledge_bases_org_name",
                             "ix_knowledge_bases_user",
                             "ix_knowledge_bases_org",
                             "ix_knowledge_bases_created",
                             "ix_knowledge_bases_model")),
    ):
        for index in indexes:
            op.drop_index(index, table_name=table)
    for table in ("kb_ingest_jobs", "kb_chunks",
                  "kb_documents", "knowledge_bases"):
        op.drop_table(table)
