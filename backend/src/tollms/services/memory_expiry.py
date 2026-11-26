"""Neutral memory-expiry engine (services layer, no api imports).

Owns ``sweep_expired_memory`` + Qdrant point drops so both the API service
(``api.memory.service``, thin wrapper for backwards-compat) and the jobs
scheduler share one implementation. Services must never import ``tollms.api``.
"""

from __future__ import annotations

import asyncio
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
    are best-effort after. Mapping rows survive failures precisely so every
    pass retries them — the orphan pass below covers this pass's tombstones
    (now DELETED) and previously orphaned points alike (WS-MEM-001).
    Failures are loud in logs but never un-expire facts.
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
    drop_orphan_fact_points(db, store=store)
    if not rows:
        return 0
    return len(rows)


def _resolve_store(store):
    """Injected fake in tests; the real Qdrant store in production."""
    if store is not None:
        return store
    try:
        from tollms.services.kb.qdrant_store import HttpQdrantStore

        return HttpQdrantStore()
    except Exception:
        logger.warning("memory sweep: qdrant store unavailable", exc_info=True)
        return None


def _drop_grouped(active, by_collection: dict, label: str) -> int:
    """Best-effort ``delete_points`` per collection; failures only log."""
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
        logger.info("memory sweep dropped %d %s vector points",
                    dropped, label)
    return dropped


def _grouped(mappings) -> dict:
    """Mapping rows -> {collection_name: [point_id]} (skips bad rows)."""
    by_collection: dict[str, list[str]] = {}
    for row in mappings:
        try:
            by_collection.setdefault(row.collection_name, []).append(
                str(row.point_id))
        except Exception:
            continue
    return by_collection


def drop_fact_points(db: Session, fact_ids: list, *, store=None) -> int:
    """Delete Qdrant points for explicit fact ids (mapping read-back)."""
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
    by_collection = _grouped(mappings)
    if not by_collection:
        return 0
    active = _resolve_store(store)
    if active is None:
        return 0
    return _drop_grouped(active, by_collection, "")


def drop_orphan_fact_points(db: Session, *, store=None) -> int:
    """Retry Qdrant drops for tombstoned facts (storage hygiene, WS-MEM-001).

    Only ``DELETED`` facts qualify: ``CORRECTED`` history rows keep their
    mappings (reembed/rollback flows own that lifecycle). Mapping rows with
    no ``point_id`` (never indexed, or already dropped) are skipped. A
    successful drop deletes the mapping row (same hard-delete shape as the
    KB purge path — the mapping is operational indexing state, not audit;
    the tombstoned fact row itself survives), so later passes converge; a
    failed drop keeps the row for the next pass.
    """
    try:
        mappings = list(db.scalars(
            select(MemoryFactEmbedding)
            .join(MemoryFact, MemoryFact.id == MemoryFactEmbedding.fact_id)
            .where(MemoryFact.status == DELETED,
                   MemoryFactEmbedding.point_id.is_not(None))
        ).all())
    except Exception:
        logger.warning("memory sweep: orphan mapping read-back failed",
                       exc_info=True)
        return 0
    by_collection = _grouped(mappings)
    if not by_collection:
        return 0
    active = _resolve_store(store)
    if active is None:
        return 0
    dropped = 0
    cleared: list = []
    for collection, point_ids in by_collection.items():
        try:
            asyncio.run(active.delete_points(collection, point_ids))
            dropped += len(point_ids)
            cleared.extend(
                m for m in mappings if m.collection_name == collection)
        except Exception:
            logger.warning("memory sweep: orphan drop failed (%s, %d points)",
                           collection, len(point_ids), exc_info=True)
    if dropped:
        logger.info("memory sweep dropped %d orphan vector points", dropped)
    if cleared:
        # Hard-delete confirmed-dropped mappings in one commit (best-effort;
        # the drops already landed, so a delete failure only costs a
        # re-drop on the next pass).
        try:
            for row in cleared:
                db.delete(row)
            db.commit()
        except Exception:
            db.rollback()
            logger.warning("memory sweep: orphan mapping delete failed",
                           exc_info=True)
    return dropped
