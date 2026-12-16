"""Memory-embedding durable pass (platform worker registry: memory-embeddings).

Claims queued/failed ``memory_fact_embeddings`` rows with ``FOR UPDATE SKIP
LOCKED``, validates the fact is active/non-expired, resolves the mapping's
embedding model, decrypts content in memory only, embeds document-side via
the shared executor, upserts one memory-payload point (never text/secrets)
through the generalized Qdrant store, and marks indexed/failed with bounded
retries. Deleted/expired/stale-fact mappings are cleaned (point drop when
reachable + row delete). Plaintext is never logged.
"""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timezone
from typing import Any, Callable

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from tollms.core.crypto import decrypt
from tollms.core.exceptions import ApplicationException, ValidationError
from tollms.models.embedding_mappings import MemoryFactEmbedding
from tollms.models.embedding_models import EmbeddingModel
from tollms.models.memory import ACTIVE, MemoryFact
from tollms.services import memory_runtime
from tollms.services.embeddings import executor as embedding_executor
from tollms.services.embeddings.errors import (
    EmbeddingCapabilityError,
    EmbeddingModelUnavailableError,
)
from tollms.services.kb.qdrant_store import QdrantStore

logger = logging.getLogger(__name__)

MAX_MEMORY_EMBED_ATTEMPTS = 3
_ATTEMPT_RE = re.compile(r"^attempts=(\d+)/\d+:")


def default_qdrant_store() -> QdrantStore:
    return memory_runtime.default_qdrant_store()


def default_embed_texts(
    db: Session | None, model: Any, texts: list[str], *,
    kind: str = "document",
) -> list[list[float]]:
    return embedding_executor.embed_texts_sync(
        db, model, texts, kind=kind)


def _run_sync(coro):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def _attempts(error: str | None) -> int:
    if not error:
        return 0
    match = _ATTEMPT_RE.match(error)
    return int(match.group(1)) if match else 0


def _fail_row(db: Session, row_id: Any, *, error: str) -> str:
    """Increment bounded attempts and persist failed status (no plaintext)."""
    db.rollback()
    row = db.get(MemoryFactEmbedding, row_id)
    if row is None:
        return "failed"
    previous = _attempts(row.error)
    attempts = min(MAX_MEMORY_EMBED_ATTEMPTS, previous + 1)
    safe = " ".join(str(error or type(error).__name__).split())[:300]
    row.indexing_status = "failed"
    row.error = f"attempts={attempts}/{MAX_MEMORY_EMBED_ATTEMPTS}: {safe}"
    try:
        db.commit()
    except Exception:
        db.rollback()
        logger.warning("memory embed failure state persist failed: row=%s",
                       row_id, exc_info=True)
    return "failed"


def _model_servable(model: EmbeddingModel | None) -> EmbeddingModel:
    if model is None:
        raise ValidationError("memory embedding model not found")
    if not model.is_active or model.dimensions is None:
        raise EmbeddingModelUnavailableError(
            f"memory embedding model {model.model_key!r} is not servable")
    modalities = model.modalities or ["text"]
    supports_text = "text" in modalities or bool(
        getattr(model, "supports_text_embeddings", False))
    if not supports_text:
        raise EmbeddingCapabilityError(
            f"memory embedding model {model.model_key!r} does not support text")
    return model


def _cleanup_fact_mapping(
    db: Session, row: MemoryFactEmbedding, store: QdrantStore | None,
) -> bool:
    """Drop the orphan point (best effort) and remove the mapping row."""
    collection = str(row.collection_name or "")
    point_id = str(row.point_id) if row.point_id is not None else None
    if point_id and collection and store is not None:
        try:
            _run_sync(store.delete_points(collection, [point_id]))
        except Exception:
            logger.warning(
                "memory embed cleanup point drop failed: collection=%s",
                collection, exc_info=True)
            return False
    db.delete(row)
    db.commit()
    return True


def run_pass(
    db: Session, *, limit: int = 32, store: QdrantStore | None = None,
    embed: Callable[..., Any] | None = None,
) -> dict[str, int]:
    """One durable pass over queued/failed memory-fact embeddings."""
    now = datetime.now(timezone.utc)
    report = {"processed": 0, "indexed": 0, "failed": 0, "cleaned": 0,
              "skipped": 0, "queued": 0, "deferred": 0}
    rows = list(db.scalars(
        select(MemoryFactEmbedding)
        .outerjoin(MemoryFact, MemoryFact.id == MemoryFactEmbedding.fact_id)
        .where(or_(
            MemoryFactEmbedding.indexing_status.in_(("queued", "failed")),
            MemoryFact.id.is_(None),
            MemoryFact.status != ACTIVE,
            and_(MemoryFact.expires_at.is_not(None),
                 MemoryFact.expires_at <= now),
        ))
        .order_by(MemoryFactEmbedding.created_at, MemoryFactEmbedding.id)
        .limit(max(1, limit) * 3)
        .with_for_update(skip_locked=True, of=MemoryFactEmbedding)
    ).all())
    if not rows:
        return report
    resolved_store: QdrantStore | None = store
    for row in rows:
        if report["processed"] >= max(1, limit):
            break
        if _attempts(row.error) >= MAX_MEMORY_EMBED_ATTEMPTS:
            report["skipped"] += 1
            continue
        row_id = row.id
        report["processed"] += 1
        try:
            fact = db.get(MemoryFact, row.fact_id)
            expired = (
                fact is not None and fact.expires_at is not None
                and fact.expires_at.tzinfo is not None
                and fact.expires_at <= now
            ) or (
                fact is not None and fact.expires_at is not None
                and fact.expires_at.tzinfo is None
                and fact.expires_at.replace(tzinfo=timezone.utc) <= now
            )
            if fact is None or fact.status != ACTIVE or expired:
                if resolved_store is None:
                    try:
                        resolved_store = default_qdrant_store()
                    except Exception:
                        resolved_store = None
                cleaned = _cleanup_fact_mapping(db, row, resolved_store)
                if cleaned:
                    report["cleaned"] += 1
                else:
                    report["skipped"] += 1
                continue
            model = _model_servable(db.get(EmbeddingModel, row.embedding_model_id))
            content = decrypt(fact.content_cipher)
            if embed is not None:
                try:
                    vectors = embed(model, [content], kind="document")
                except TypeError:
                    vectors = embed([content])
            else:
                try:
                    vectors = default_embed_texts(
                        db, model, [content], kind="document")
                except TypeError:
                    try:
                        vectors = default_embed_texts(
                            model, [content], kind="document")
                    except TypeError:
                        vectors = default_embed_texts(model, [content])
            if asyncio.iscoroutine(vectors):
                vectors = _run_sync(vectors)
            if not isinstance(vectors, list) or len(vectors) != 1:
                raise EmbeddingModelUnavailableError(
                    "embedding service unavailable")
            vector = vectors[0]
            if resolved_store is None:
                resolved_store = default_qdrant_store()
            try:
                collection = resolved_store.ensure_collection(
                    model, kind="memory_facts")
            except TypeError:
                collection = resolved_store.ensure_collection(model)
            awaitable = resolved_store.upsert(collection, [{
                "id": str(row.point_id),
                "vector": list(vector),
                "payload": memory_runtime.memory_payload(fact, model),
            }])
            _run_sync(awaitable)
            row = db.get(MemoryFactEmbedding, row_id)
            if row is None:
                continue
            row.indexing_status = "indexed"
            row.collection_name = collection
            row.indexed_at = now
            row.error = None
            db.commit()
            report["indexed"] += 1
        except Exception as exc:
            if isinstance(exc, ApplicationException):
                message = str(exc)
            else:
                message = f"{type(exc).__name__}: {exc}"
            _fail_row(db, row_id, error=message)
            report["failed"] += 1
            logger.warning("memory embed row failed: row=%s err=%s",
                           row_id, type(exc).__name__)
    try:
        from sqlalchemy import func

        report["queued"] = int(db.scalar(
            select(func.count()).select_from(MemoryFactEmbedding).where(
                MemoryFactEmbedding.indexing_status == "queued")) or 0)
    except Exception:
        db.rollback()
        report["queued"] = 0
    return report
