"""Embedding registry (V2 Phase 3, 3.6; L1 owner scope): platform catalog +
user/org rows.

Rows are created via the session API only — no hardcoded seed. The platform
default key resolves from config (``embedding_platform_default``); selection
never silently switches (resolution engine fails closed on unknown/inactive).

Ownership: both owner columns NULL = platform row (admin-managed,
server-side ``deployment_ref``); exactly one set = user/org row (BYOK —
references the owner's provider credential via the secrets vault,
executor-only resolution). Cross-owner access is a 404 oracle.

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
    ForeignKey,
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
        # Both NULL = platform row; exactly one set = user/org row.
        CheckConstraint(
            "(owner_user_id IS NULL AND owner_org_id IS NULL) OR "
            "(owner_user_id IS NOT NULL AND owner_org_id IS NULL) OR "
            "(owner_user_id IS NULL AND owner_org_id IS NOT NULL)",
            name="ck_embedding_models_owner_xor",
        ),
        Index("ix_embedding_models_owner_user", "owner_user_id"),
        Index("ix_embedding_models_owner_org", "owner_org_id"),
        Index("ix_embedding_models_provider", "provider_id"),
        Index("ix_embedding_models_credential", "credential_secret_id"),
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
    # Owner scope (NULL/NULL = platform row). Bare FK columns, no
    # relationships — same precedent as KnowledgeBase.embedding_model_id.
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id"), nullable=True
    )
    owner_org_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("organizations.id"), nullable=True
    )
    # Owner credential pointer (NULL on platform rows): provider row for
    # display/config + vault secret for executor-only material resolution.
    provider_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("providers.id", ondelete="SET NULL"),
        nullable=True,
    )
    credential_secret_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("secrets.id", ondelete="RESTRICT"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(String(16), default=ACTIVE, nullable=False)
    price_per_million: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), default=Decimal("0"), nullable=False
    )

    @property
    def is_active(self) -> bool:
        """Duck-type hook for the embeddings engine (status-derived)."""
        return self.status == ACTIVE
