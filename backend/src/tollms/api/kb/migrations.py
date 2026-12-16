"""KB embedding migrations (PY-02 split, cluster KB-JOBS-MIGRATION).

Dual-write backfill lifecycle: start -> (in_progress) -> cutover ->
cut_over -> retire/retired, with rollback to the previous read pin.
Cutover gates on real indexed counts (never the cached row). No behavior
change vs the former monolithic service module.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import tollms.api.kb.kbs as _kbs
from tollms.api.kb import purge
from tollms.api.kb.schemas import MigrationStartIn
from tollms.core.exceptions import (
    ConflictError,
    NotFoundError,
    ValidationError,
)
from tollms.models.embedding_mappings import (
    KbChunkEmbedding,
    KbEmbeddingMigration,
)
from tollms.models.embedding_models import EmbeddingModel
from tollms.models.kb import KbChunk, KbDocument
from tollms.services.embedding_mappings.mapping import collection_name_for

logger = logging.getLogger(__name__)


def _latest_migration(
    db: Session, kb,
) -> KbEmbeddingMigration:
    row = db.scalar(
        select(KbEmbeddingMigration)
        .where(KbEmbeddingMigration.kb_id == kb.id)
        .order_by(KbEmbeddingMigration.created_at.desc(),
                  KbEmbeddingMigration.id.desc()))
    if row is None:
        raise NotFoundError("no embedding migration for this kb")
    return row


def _kb_chunk_ids(db: Session, kb_id: uuid.UUID) -> list[uuid.UUID]:
    return list(db.scalars(
        select(KbChunk.id).where(
            KbChunk.doc_id.in_(
                select(KbDocument.id).where(
                    KbDocument.kb_id == kb_id,
                    KbDocument.status != "purged")))))


def _target_indexed_count(
    db: Session, kb_id: uuid.UUID, to_model_id: uuid.UUID,
) -> int:
    """Real backfill progress: indexed rows for the target model."""
    chunk_ids = _kb_chunk_ids(db, kb_id)
    if not chunk_ids:
        return 0
    return int(db.scalar(
        select(func.count()).where(
            KbChunkEmbedding.chunk_id.in_(chunk_ids),
            KbChunkEmbedding.embedding_model_id == to_model_id,
            KbChunkEmbedding.indexing_status == "indexed",
        )) or 0)


def _read_migration(db: Session, row: KbEmbeddingMigration, kb) -> dict:
    # indexed_chunks is derived live from kb_chunk_embeddings (never trusted
    # blind). Reads are pure: GET/migration_status must not mutate or commit.
    live = _target_indexed_count(db, kb.id, row.to_model_id)
    return {
        "id": row.id, "kb_id": row.kb_id,
        "from_model_id": row.from_model_id, "to_model_id": row.to_model_id,
        "state": row.state, "total_chunks": row.total_chunks,
        "indexed_chunks": live, "validation": row.validation,
        "dual_write": kb.dual_write_model_id is not None,
        "cut_over_at": row.cut_over_at,
    }


def start_migration(
    db: Session, kb_id: uuid.UUID, data: MigrationStartIn,
    user_id: uuid.UUID,
) -> dict:
    kb = _kbs.get_kb(db, kb_id, user_id)
    _kbs._require_kb_mutator(db, kb, user_id)
    _kbs._require_pinnable_model(
        db, data.to_model_id, user_id, what="to_model_id")
    if data.to_model_id == kb.embedding_model_id:
        raise ValidationError("to_model_id is already the read pin")
    if kb.dual_write_model_id is not None:
        raise ConflictError("a migration is already in progress for this kb")
    existing = db.scalar(
        select(KbEmbeddingMigration).where(
            KbEmbeddingMigration.kb_id == kb.id,
            KbEmbeddingMigration.to_model_id == data.to_model_id))
    if existing is not None and existing.state != "retired":
        raise ConflictError("a migration to this model already exists")
    if existing is not None:  # retired rows hold history; mint a fresh one
        db.delete(existing)
        db.flush()
    total = len(_kb_chunk_ids(db, kb.id))
    row = KbEmbeddingMigration(
        kb_id=kb.id, from_model_id=kb.embedding_model_id,
        to_model_id=data.to_model_id, state="in_progress",
        total_chunks=total, indexed_chunks=0)
    kb.dual_write_model_id = data.to_model_id
    db.add(row)
    try:
        db.flush()
        _kbs._audit_kb(db, kb, user_id, "kb.migration_started",
                       migration_id=str(row.id),
                       to_model_id=str(data.to_model_id))
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("migration already exists") from exc
    return _read_migration(db, row, kb)


def migration_status(
    db: Session, kb_id: uuid.UUID, user_id: uuid.UUID,
) -> dict:
    kb = _kbs.get_kb(db, kb_id, user_id)
    # Read-only GET: do not mutate row caches or commit the session.
    return _read_migration(db, _latest_migration(db, kb), kb)


def cutover_migration(
    db: Session, kb_id: uuid.UUID, user_id: uuid.UUID,
) -> dict:
    kb = _kbs.get_kb(db, kb_id, user_id)
    _kbs._require_kb_mutator(db, kb, user_id)
    row = _latest_migration(db, kb)
    if row.state not in ("in_progress", "validated"):
        raise ValidationError(f"cannot cut over from state {row.state}")
    live = _target_indexed_count(db, kb.id, row.to_model_id)
    row.indexed_chunks = live
    db.flush()
    if live < row.total_chunks:
        raise ValidationError(
            f"backfill incomplete: {live}/{row.total_chunks}")
    chunk_ids = _kb_chunk_ids(db, kb.id)
    if chunk_ids:
        db.query(KbChunkEmbedding).filter(
            KbChunkEmbedding.chunk_id.in_(chunk_ids),
            KbChunkEmbedding.embedding_model_id == row.from_model_id,
        ).update({"indexing_status": "stale"}, synchronize_session=False)
    if row.validation is None:
        row.validation = {"count_ok": True, "checked_at":
                          datetime.now(timezone.utc).isoformat()}
        db.flush()
    kb.embedding_model_id = row.to_model_id
    kb.dual_write_model_id = None
    row.state = "cut_over"
    row.cut_over_at = datetime.now(timezone.utc)
    _kbs._audit_kb(db, kb, user_id, "kb.migration_cutover",
                   migration_id=str(row.id))
    db.commit()
    return _read_migration(db, row, kb)


def rollback_migration(
    db: Session, kb_id: uuid.UUID, user_id: uuid.UUID,
) -> dict:
    kb = _kbs.get_kb(db, kb_id, user_id)
    _kbs._require_kb_mutator(db, kb, user_id)
    row = _latest_migration(db, kb)
    if row.state != "cut_over":
        raise ValidationError(f"cannot roll back from state {row.state}")
    chunk_ids = _kb_chunk_ids(db, kb.id)
    if chunk_ids:  # read pin moves back: superseded rows swap liveness
        db.query(KbChunkEmbedding).filter(
            KbChunkEmbedding.chunk_id.in_(chunk_ids),
            KbChunkEmbedding.embedding_model_id == row.from_model_id,
        ).update({"indexing_status": "indexed"}, synchronize_session=False)
        db.query(KbChunkEmbedding).filter(
            KbChunkEmbedding.chunk_id.in_(chunk_ids),
            KbChunkEmbedding.embedding_model_id == row.to_model_id,
        ).update({"indexing_status": "stale"}, synchronize_session=False)
    kb.embedding_model_id = row.from_model_id
    kb.dual_write_model_id = None
    row.state = "rolled_back"
    _kbs._audit_kb(db, kb, user_id, "kb.migration_rolled_back",
                   migration_id=str(row.id))
    db.commit()
    return _read_migration(db, row, kb)


def retire_migration(
    db: Session, kb_id: uuid.UUID, user_id: uuid.UUID,
) -> dict:
    kb = _kbs.get_kb(db, kb_id, user_id)
    _kbs._require_kb_mutator(db, kb, user_id)
    row = _latest_migration(db, kb)
    if row.state not in ("cut_over", "rolled_back"):
        raise ValidationError(f"cannot retire from state {row.state}")
    old_model_id = (row.from_model_id if row.state == "cut_over"
                    else row.to_model_id)
    chunk_ids = _kb_chunk_ids(db, kb.id)
    if chunk_ids:
        db.query(KbChunkEmbedding).filter(
            KbChunkEmbedding.chunk_id.in_(chunk_ids),
            KbChunkEmbedding.embedding_model_id == old_model_id,
            KbChunkEmbedding.indexing_status == "stale",
        ).delete(synchronize_session=False)
    old_model = db.get(EmbeddingModel, old_model_id)
    if old_model is not None:
        purge.drop_collection(collection_name_for(old_model.model_key))
    kb.dual_write_model_id = None
    row.state = "retired"
    _kbs._audit_kb(db, kb, user_id, "kb.migration_retired",
                   migration_id=str(row.id))
    db.commit()
    return _read_migration(db, row, kb)
