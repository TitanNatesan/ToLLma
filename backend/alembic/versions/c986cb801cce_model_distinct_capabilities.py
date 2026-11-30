"""model registry distinct capability flags (V2 1.5)

Revision ID: c986cb801cce
Revises: c41d7e2a9b03
Create Date: 2026-11-09

Adds four additive columns to models (AIModel), all NOT NULL DEFAULT FALSE:

- supports_ocr_extraction (OCR / document extraction)
- supports_text_embeddings (text-input-only embeddings)
- supports_multimodal_embeddings (image/audio/video/pdf-input embeddings)
- supports_reranking (models.dev `reranking` type)

Mapping decisions (no duplicates): supports_vision already covers
image-understanding input and supports_text covers text generation, so no
extra columns were added for those; supports_embeddings stays as the legacy
aggregate (True when either embedding flavor holds).

No per-flag indexes: the existing ten capability flags carry none, and a
btree on a near-constant boolean does not serve the `?capability=` equality
filter (the provider/active scoping indexes do the real work).

Backfill marks rows ONLY from explicit repository statements (models.dev
`type` / `modalities` in the persisted raw_source_payload of the linked
model_repository row); everything else stays False. Downgrade drops the
columns (user overrides on them are discarded with the columns) but does
NOT reset supports_embeddings: rows this backfill flipped to TRUE keep
that value after downgrade. Re-upgrade is idempotent — the same explicit
statements re-mark the same rows.

All text comparisons are case-insensitive (lower()) to mirror the runtime
matcher (`lookup._is_ocr_modality` / `_is_text_modality` lowercase before
comparing), so "PDF", "Pdf" and "pdf" backfill identically.
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = 'c986cb801cce'
down_revision: str | None = 'c41d7e2a9b03'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NEW_FLAGS = (
    "supports_ocr_extraction",
    "supports_text_embeddings",
    "supports_multimodal_embeddings",
    "supports_reranking",
)

# Input-modality array of the linked repository row, or [] when absent/not an
# array. raw_source_payload shape: {"modelsdev": {..., "type": ..., "modalities": {"input": [...]}}}.
_INPUTS = """(
    CASE WHEN jsonb_typeof(r.raw_source_payload #> '{modelsdev,modalities,input}') = 'array'
         THEN r.raw_source_payload #> '{modelsdev,modalities,input}'
         ELSE '[]'::jsonb END
)"""

_REPO_JOIN = """FROM model_repository AS r
    WHERE m.repository_model_key IS NOT NULL
      AND r.model_key = m.repository_model_key
      AND r.is_deleted = FALSE"""


def upgrade() -> None:
    for flag in _NEW_FLAGS:
        op.add_column(
            "models",
            sa.Column(flag, sa.Boolean(), nullable=False, server_default=sa.false()),
        )
    # OCR/document extraction: upstream explicitly lists a document modality.
    op.execute(
        f"""UPDATE models AS m SET supports_ocr_extraction = TRUE {_REPO_JOIN}
            AND EXISTS (
                SELECT 1 FROM jsonb_array_elements_text({_INPUTS}) AS mod
                WHERE lower(mod) IN ('pdf', 'document', 'file') OR lower(mod) LIKE '%pdf%'
            )"""
    )
    # Reranking: upstream explicitly types the model as a reranker.
    op.execute(
        f"""UPDATE models AS m SET supports_reranking = TRUE {_REPO_JOIN}
            AND lower(r.raw_source_payload #>> '{{modelsdev,type}}') = 'reranking'"""
    )
    # Text embeddings: explicit embedding type with known, text-only inputs.
    # Empty/unknown input lists stay False (never mark on assumptions).
    op.execute(
        f"""UPDATE models AS m
            SET supports_text_embeddings = TRUE, supports_embeddings = TRUE
            {_REPO_JOIN}
            AND lower(r.raw_source_payload #>> '{{modelsdev,type}}') = 'embedding'
            AND jsonb_array_length({_INPUTS}) > 0
            AND NOT EXISTS (
                SELECT 1 FROM jsonb_array_elements_text({_INPUTS}) AS mod
                WHERE lower(mod) <> 'text' AND lower(mod) NOT LIKE 'text/%%'
            )"""
    )
    # Multimodal embeddings: explicit embedding type with a non-text input.
    op.execute(
        f"""UPDATE models AS m
            SET supports_multimodal_embeddings = TRUE, supports_embeddings = TRUE
            {_REPO_JOIN}
            AND lower(r.raw_source_payload #>> '{{modelsdev,type}}') = 'embedding'
            AND EXISTS (
                SELECT 1 FROM jsonb_array_elements_text({_INPUTS}) AS mod
                WHERE lower(mod) <> 'text' AND lower(mod) NOT LIKE 'text/%%'
            )"""
    )


def downgrade() -> None:
    for flag in _NEW_FLAGS:
        op.drop_column("models", flag)
