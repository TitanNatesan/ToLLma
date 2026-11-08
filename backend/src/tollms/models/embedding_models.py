"""Embedding registry (V2 Phase 3, 3.6): platform catalog of embedding models.

Rows are created via the session API only — no hardcoded seed. The platform
default key resolves from config (``embedding_platform_default``); selection
never silently switches (resolution engine fails closed on unknown/inactive).

``status`` is the lifecycle (``active`` | ``deprecated`` | ``disabled``);
``is_active`` is a derived view kept so the embeddings engine's duck-typed
``from_mapping`` contract (ERD §10 keys) reads rows without a migration.
``dimensions=None`` means UNVERIFIED: activating such a row is rejected (422)
and the engine refuses to serve embeds from it.
"""

import uuid
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Mapped, mapped_column

from tollms.db.base import TimestampedModel

ACTIVE = "active"
DEPRECATED = "deprecated"
DISABLED = "disabled"
MODEL_STATUSES = (ACTIVE, DEPRECATED, DISABLED)

PROVIDERS = ("local", "external")
METRICS = ("cosine", "dot")
ENCODINGS = ("float", "base64")
SCOPES = ("platform", "org")


class EmbeddingModel(TimestampedModel):
    """One registered embedding model. No soft-delete: deactivate via status."""

    __tablename__ = "embedding_models"
    __table_args__ = (
        UniqueConstraint("model_key", name="uq_embedding_models_key"),
        CheckConstraint("provider IN ('local', 'external')",
                        name="ck_embedding_models_provider"),
        CheckConstraint("dimensions IS NULL OR dimensions > 0",
                        name="ck_embedding_models_dims"),
        CheckConstraint("metric IN ('cosine', 'dot')",
                        name="ck_embedding_models_metric"),
        CheckConstraint("encoding_format IN ('float', 'base64')",
                        name="ck_embedding_models_encoding"),
        CheckConstraint("scope IN ('platform', 'org')",
                        name="ck_embedding_models_scope"),
        CheckConstraint("status IN ('active', 'deprecated', 'disabled')",
                        name="ck_embedding_models_status"),
        CheckConstraint(
            "max_input_chars IS NULL OR max_input_chars > 0",
            name="ck_embedding_models_max_chars",
        ),
        CheckConstraint(
            "max_batch IS NULL OR max_batch > 0",
            name="ck_embedding_models_max_batch",
        ),
        Index("ix_embedding_models_status", "status"),
    )

    model_key: Mapped[str] = mapped_column(String(128), nullable=False)
    provider: Mapped[str] = mapped_column(String(16), nullable=False)
    version: Mapped[str] = mapped_column(String(32), default="1", nullable=False)
    deployment_ref: Mapped[str | None] = mapped_column(Text, nullable=True)
    dimensions: Mapped[int | None] = mapped_column(nullable=True)
    modalities: Mapped[list] = mapped_column(ARRAY(Text), default=["text"], nullable=False)
    metric: Mapped[str] = mapped_column(String(16), default="cosine", nullable=False)
    encoding_format: Mapped[str] = mapped_column(String(16), default="float", nullable=False)
    query_prefix: Mapped[str] = mapped_column(Text, default="", nullable=False)
    doc_prefix: Mapped[str] = mapped_column(Text, default="", nullable=False)
    normalize: Mapped[bool] = mapped_column(default=True, nullable=False)
    max_input_chars: Mapped[int | None] = mapped_column(nullable=True)
    max_batch: Mapped[int | None] = mapped_column(nullable=True)
    scope: Mapped[str] = mapped_column(String(16), default="platform", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default=ACTIVE, nullable=False)
    price_per_million: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), default=Decimal("0"), nullable=False
    )

    @property
    def is_active(self) -> bool:
        """Duck-type hook for the embeddings engine (status-derived)."""
        return self.status == ACTIVE
