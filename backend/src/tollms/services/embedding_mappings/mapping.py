"""Per-space mapping helpers for KB/memory embedding migrations (3.7).

One row per (content, model): dual-write + backfill + cutover + retire
without touching content rows or mixing spaces. Generic over the two mapping
tables so chunk and fact spaces share one tested code path.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tollms.core.exceptions import ConflictError, NotFoundError, ValidationError
from tollms.models.embedding_mappings import (
    INDEXING_STATUSES,
    KbChunkEmbedding,
    MemoryFactEmbedding,
)

MODEL_CLASSES = (KbChunkEmbedding, MemoryFactEmbedding)
COLLECTION_PREFIXES = {"kb_chunks": KbChunkEmbedding, "memory_facts": MemoryFactEmbedding}

# Model keys may carry ":" tags (e.g. the seeded platform key
# `nomic-embed-text:latest`), but the Qdrant REST layer rejects ":"
# in collection path params (live 422). Sanitize in this one
# function so PG rows and Qdrant stay consistent; valid keys map
# identically (no existing collection renames).
_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_.:\-]{0,127}$")


def collection_name_for(model_key: str, kind: str = "kb_chunks") -> str:
    """Qdrant collection for one model space: ``<kind>__<model_key>``."""
    if kind not in COLLECTION_PREFIXES:
        raise ValidationError(f"unknown embedding collection kind: {kind!r}")
    if not _KEY_RE.match(model_key or ""):
        raise ValidationError(f"invalid embedding model key: {model_key!r}")
    return f"{kind}__{model_key.replace(':', '-')}"


def _ref_col(model_cls: type) -> str:
    return "chunk_id" if model_cls is KbChunkEmbedding else "fact_id"


def queue_mapping(
    db: Session, model_cls: type, *, ref_id: uuid.UUID,
    model_id: uuid.UUID, collection_name: str,
) -> KbChunkEmbedding | MemoryFactEmbedding:
    """Insert one ``queued`` mapping row. Dupe space -> 409 (UNIQUE backstop)."""
    if model_cls not in MODEL_CLASSES:
        raise ValidationError(f"unknown mapping model: {model_cls!r}")
    row = model_cls(**{_ref_col(model_cls): ref_id})  # type: ignore[arg-type]
    row.embedding_model_id = model_id
    row.collection_name = collection_name
    row.indexing_status = "queued"
    try:
        # Savepoint only: a dupe must not wipe the caller's transaction.
        with db.begin_nested():
            db.add(row)
            db.flush()
    except IntegrityError:
        raise ConflictError("embedding mapping already exists for this space") from None
    return row


def get_mapping(
    db: Session, model_cls: type, *, ref_id: uuid.UUID, model_id: uuid.UUID,
):
    """Fetch one mapping row or 404 (never leak other tenants' spaces)."""
    if model_cls not in MODEL_CLASSES:
        raise ValidationError(f"unknown mapping model: {model_cls!r}")
    col = _ref_col(model_cls)
    row = db.scalar(
        select(model_cls).where(
            getattr(model_cls, col) == ref_id,
            model_cls.embedding_model_id == model_id,
        )
    )
    if row is None:
        raise NotFoundError("embedding mapping not found")
    return row


def mark_indexed(db: Session, row, *, point_id: uuid.UUID | None = None) -> None:
    """Flip ``queued|failed -> indexed`` on confirmed Qdrant upsert."""
    if row.indexing_status not in ("queued", "failed"):
        raise ValidationError(
            f"cannot index a mapping in status {row.indexing_status!r}"
        )
    row.indexing_status = "indexed"
    if point_id is not None:
        row.point_id = point_id
    row.indexed_at = datetime.now(timezone.utc)
    row.error = None
    db.flush()


def mark_failed(db: Session, row, error: str) -> None:
    """Record an embed/upsert failure; the row stays retryable."""
    row.indexing_status = "failed"
    row.error = error[:2000]
    db.flush()


def mark_stale_for_model(
    db: Session, model_cls: type, model_id: uuid.UUID,
) -> int:
    """Supersede a whole space after cutover (retained for rollback)."""
    if model_cls not in MODEL_CLASSES:
        raise ValidationError(f"unknown mapping model: {model_cls!r}")
    rows = list(
        db.scalars(
            select(model_cls).where(
                model_cls.embedding_model_id == model_id,
                model_cls.indexing_status == "indexed",
            )
        )
    )
    for row in rows:
        row.indexing_status = "stale"
    db.flush()
    return len(rows)


def validate_status(value: str) -> str:
    if value not in INDEXING_STATUSES:
        raise ValidationError(f"unknown indexing status: {value!r}")
    return value
