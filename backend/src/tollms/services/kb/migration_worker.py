"""Durable KB embedding-migration backfill pass.

Claims an in-progress/validated migration row with ``FOR UPDATE SKIP
LOCKED``, backfills a bounded batch of chunks into the target embedding
space through the existing indexing engine, records real indexed counts,
and marks the row ``validated`` once complete (cutover stays an API call).
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from tollms.models.embedding_mappings import KbChunkEmbedding, KbEmbeddingMigration
from tollms.models.embedding_models import EmbeddingModel
from tollms.models.kb import DOC_PURGED, KbChunk, KbDocument, KnowledgeBase
from tollms.services.kb import indexing as indexing_engine
from tollms.services.kb import runtime as kb_runtime
from tollms.services.kb.ingest_worker import _PgMappingStore

logger = logging.getLogger(__name__)

MIGRATION_BATCH_SIZE = 32


def default_qdrant_store():
    return kb_runtime.default_qdrant_store()


def default_embed_batch(
    model: Any, *, db: Session | None = None,
) -> Callable[[list[str]], Awaitable[list[list[float]]]]:
    return kb_runtime.embed_batch_for_model(model, db=db)


def _target_indexed_count(
    db: Session, kb_id: uuid.UUID, to_model_id: uuid.UUID,
) -> tuple[int, int]:
    chunk_ids = select(KbChunk.id).join(
        KbDocument, KbChunk.doc_id == KbDocument.id).where(
            KbDocument.kb_id == kb_id,
            KbDocument.status != DOC_PURGED)
    total = int(db.scalar(
        select(func.count()).select_from(chunk_ids.subquery())) or 0)
    indexed = int(db.scalar(
        select(func.count()).select_from(KbChunkEmbedding).where(
            KbChunkEmbedding.chunk_id.in_(chunk_ids),
            KbChunkEmbedding.embedding_model_id == to_model_id,
            KbChunkEmbedding.indexing_status == "indexed",
        )) or 0)
    return indexed, total


def _run_coro(coro: Awaitable[Any], timeout_s: float = 600.0) -> Any:
    return asyncio.run(asyncio.wait_for(coro, timeout_s))


def _backfill_batch(
    db: Session, migration: KbEmbeddingMigration, kb: KnowledgeBase,
    target: EmbeddingModel, *, store=None,
    embed_factory: Callable | None = None,
) -> tuple[int, int, str | None]:
    """Backfill one bounded batch of missing/failed target mappings.

    Groups the claimed chunks by document so each Qdrant payload carries its
    real ``doc_id``; the target collection is ensured before writing and the
    target model's own embedding callback is used for every chunk.
    """
    chunk_ids = select(KbChunk.id).join(
        KbDocument, KbChunk.doc_id == KbDocument.id).where(
            KbDocument.kb_id == kb.id,
            KbDocument.status != DOC_PURGED)
    mapping = KbChunkEmbedding
    rows = list(db.scalars(
        select(KbChunk)
        .outerjoin(mapping, (mapping.chunk_id == KbChunk.id)
                   & (mapping.embedding_model_id == target.id))
        .where(
            KbChunk.id.in_(chunk_ids),
            or_(mapping.id.is_(None),
                mapping.indexing_status != "indexed"),
        )
        .order_by(KbChunk.doc_id, KbChunk.chunk_no)
        .limit(MIGRATION_BATCH_SIZE)))
    if not rows:
        return 0, 0, None
    active_store = store or default_qdrant_store()
    active_store.ensure_collection(target, kind="kb_chunks")
    if embed_factory is not None:
        embed = embed_factory(target)
    else:
        try:
            embed = default_embed_batch(target, db=db)
        except TypeError:
            embed = default_embed_batch(target)
    from tollms.services.kb.chunking import Chunk

    by_doc: dict[Any, list[KbChunk]] = {}
    for row in rows:
        by_doc.setdefault(row.doc_id, []).append(row)
    indexed = failed = 0
    first_error: str | None = None
    for doc_id, doc_rows in by_doc.items():
        chunks = []
        for row in doc_rows:
            meta = dict(row.metadata_ or {})
            meta["chunk_id"] = str(row.id)
            chunks.append(Chunk(
                chunk_no=row.chunk_no, chars=row.chars,
                token_count=row.token_count or 0, metadata_=meta))
        report = _run_coro(indexing_engine.index_chunks(
            chunks, model=target, doc_id=str(doc_id),
            kb_id=str(kb.id), tenant=kb_runtime.kb_tenant(kb),
            embed=embed, store=active_store,
            mappings=_PgMappingStore(db, model_id=target.id, model=target)))
        indexed += report.indexed
        failed += report.failed
        if first_error is None:
            for outcome in report.outcomes:
                if outcome.status == "failed" and outcome.error:
                    first_error = outcome.error[:500]
                    break
        db.flush()
    return indexed, failed, first_error


def run_pass(
    db: Session, *, limit: int = 1, store=None,
    embed_factory: Callable | None = None,
) -> dict[str, int]:
    """Backfill one bounded batch for one claimed in-progress migration."""
    report = {"claimed": 0, "indexed": 0, "failed": 0, "validated": 0}
    row = db.scalars(
        select(KbEmbeddingMigration)
        .where(KbEmbeddingMigration.state == "in_progress")
        .order_by(KbEmbeddingMigration.created_at,
                  KbEmbeddingMigration.id)
        .limit(max(1, limit))
        .with_for_update(skip_locked=True)
    ).first()
    if row is None:
        return report
    report["claimed"] = 1
    kb = db.get(KnowledgeBase, row.kb_id)
    if kb is None or kb.is_deleted:
        db.rollback()
        return report
    target = db.get(EmbeddingModel, row.to_model_id)
    if target is None or not target.is_active or target.dimensions is None:
        row.validation = {
            **(row.validation or {}),
            "last_error": "target embedding model is not servable",
        }
        db.commit()
        report["failed"] += 1
        return report
    validation = dict(row.validation or {})
    if row.state == "in_progress":
        attempts = int(validation.get("attempts") or 0) + 1
        started_at = datetime.now(timezone.utc).isoformat()
        indexed, failed, error = _backfill_batch(
            db, row, kb, target, store=store, embed_factory=embed_factory)
        report["indexed"] = indexed
        report["failed"] = failed
        validation["attempts"] = attempts
        validation["retries"] = max(0, attempts - 1)
        validation["last_batch_indexed"] = indexed
        validation["last_batch_failed"] = failed
        validation["last_attempt_at"] = started_at
        if error:
            validation["last_error"] = error
        elif failed == 0:
            validation.pop("last_error", None)
        row.validation = validation
    live, total = _target_indexed_count(db, kb.id, row.to_model_id)
    row.indexed_chunks = live
    if total != row.total_chunks:
        row.total_chunks = total
    if live >= total:
        if row.state == "in_progress":
            row.state = "validated"
            report["validated"] = 1
        validation["count_ok"] = True
        validation.setdefault(
            "checked_at", datetime.now(timezone.utc).isoformat())
        row.validation = validation
    db.commit()
    logger.info(
        "kb migration backfill kb=%s target=%s indexed=%d/%d batch=%d",
        kb.id, target.model_key, live, total, report["indexed"])
    return report
