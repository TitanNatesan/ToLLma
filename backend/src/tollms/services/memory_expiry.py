"""Neutral memory-expiry engine (services layer, no api imports).

Owns ``sweep_expired_memory`` + Qdrant point drops so both the API service
(``api.memory.service``, thin wrapper for backwards-compat) and the jobs
scheduler share one implementation. Services must never import ``tollms.api``.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.models.embedding_mappings import MemoryFactEmbedding
from tollms.models.memory import ACTIVE, DELETED, MemoryFact

logger = logging.getLogger(__name__)


def sweep_expired_memory(db: Session, *, store=None) -> int:
    """Flip past-``expires_at`` active facts to ``deleted`` AND drop their
    Qdrant points (canonical sweeper path).

    Vector drops follow the mapping rows' ``point_id`` read-back grouped by
    ``collection_name`` (same seam shape as the KB purge path). The PG
    tombstone commits first so reads fail closed immediately; point drops
    are best-effort after (mapping rows survive for sweeper retry, and a
    later pass finds no active facts left to re-tombstone). Failures are
    loud in logs but never un-expire facts.
    """
    now = datetime.now(timezone.utc)
    try:
        rows = list(db.scalars(
            select(MemoryFact).where(
                MemoryFact.status == ACTIVE,
                MemoryFact.expires_at.is_not(None),
                MemoryFact.expires_at <= now,
            )
        ).all())
        for fact in rows:
            fact.status = DELETED
        db.commit()
    except Exception:
        db.rollback()
        logger.warning("memory expiry sweep failed", exc_info=True)
        raise
    if not rows:
        return 0
    drop_fact_points(db, [f.id for f in rows], store=store)
    return len(rows)


def drop_fact_points(db: Session, fact_ids: list, *, store=None) -> int:
    """Delete Qdrant points for expired facts (mapping read-back)."""
    import asyncio

    try:
        mappings = list(db.scalars(
            select(MemoryFactEmbedding).where(
                MemoryFactEmbedding.fact_id.in_(fact_ids),
                MemoryFactEmbedding.point_id.is_not(None),
            )
        ).all())
    except Exception:
        logger.warning("memory sweep: mapping read-back failed", exc_info=True)
        return 0
    by_collection: dict[str, list[str]] = {}
    for row in mappings:
        try:
            by_collection.setdefault(row.collection_name, []).append(
                str(row.point_id))
        except Exception:
            continue
    if not by_collection:
        return 0
    active = store
    if active is None:
        try:
            from tollms.services.kb.qdrant_store import HttpQdrantStore

            active = HttpQdrantStore()
        except Exception:
            logger.warning("memory sweep: qdrant store unavailable",
                           exc_info=True)
            return 0
    dropped = 0
    for collection, point_ids in by_collection.items():
        try:
            asyncio.run(active.delete_points(collection, point_ids))
            dropped += len(point_ids)
        except Exception:
            # Tombstones already fail reads closed; retry next pass.
            logger.warning("memory sweep: qdrant drop failed (%s, %d points)",
                           collection, len(point_ids), exc_info=True)
    if dropped:
        logger.info("memory sweep dropped %d vector points", dropped)
    return dropped
