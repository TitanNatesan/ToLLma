"""Services-layer KB ingest worker + durable pass (no api imports).

Core pipeline extract -> chunk -> embed/index with real PG rows
(``kb_chunks`` + ``kb_chunk_embeddings``), row-claimed with
``FOR UPDATE SKIP LOCKED``, stale recovery, bounded retry/backoff/requeue.
The legacy separate ingest thread is retired; the platform durable worker
calls :func:`run_pass`.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime, timedelta, timezone
from collections.abc import Mapping
from typing import Any, Awaitable, Callable

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from tollms.core.exceptions import (
    ConflictError,
    NotFoundError,
    ValidationError,
)
from tollms.models.embedding_mappings import KbChunkEmbedding
from tollms.models.embedding_models import EmbeddingModel
from tollms.models.kb import (
    DOC_PURGED,
    JOB_DONE,
    JOB_FAILED,
    JOB_QUEUED,
    JOB_STAGES,
    JOB_TERMINAL,
    KbChunk,
    KbDocument,
    KbIngestJob,
    KnowledgeBase,
)
from tollms.services.embedding_mappings.mapping import collection_name_for
from tollms.services.kb import chunking as chunking_engine
from tollms.services.kb import indexing as indexing_engine
from tollms.services.kb import ingestion as ingestion_engine
from tollms.services.kb import runtime as kb_runtime
from tollms.services.kb import storage as kb_storage
from tollms.services.kb.qdrant_store import QdrantStore

logger = logging.getLogger(__name__)

INGEST_STEP_TIMEOUT_S = 600.0
INGEST_RECOVERY_AFTER_S = 3600
INGEST_RECOVERY_INTERVAL_S = 600
MAX_INGEST_ATTEMPTS = 3
INGEST_POLL_SECONDS = 2.0
_IN_FLIGHT_STAGES = ("upload", "extract", "chunk", "embed", "index")

_STAGE_TO_DOC = {
    JOB_QUEUED: "uploaded",
    "upload": "uploaded",
    "extract": "extracting",
    "chunk": "chunking",
    "embed": "embedding",
    "index": "embedding",
    JOB_DONE: "ready",
    JOB_FAILED: "failed",
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def default_extraction_service() -> Any:
    from tollms.services.ocr.client import OcrClient

    return OcrClient()


def default_embed_batch(
    model: Any, *, db: Session | None = None,
) -> Callable[[list[str]], Awaitable[list[list[float]]]]:
    return kb_runtime.embed_batch_for_model(model, db=db)


def default_qdrant_store() -> QdrantStore:
    return kb_runtime.default_qdrant_store()


def _run_capped(coro: Awaitable[Any], timeout_s: float, step: str) -> Any:
    try:
        return asyncio.run(asyncio.wait_for(coro, timeout_s))
    except TimeoutError as exc:
        from tollms.core.exceptions import ServiceUnavailableError

        raise ServiceUnavailableError(
            f"{step} timed out after {timeout_s:g}s") from exc


class _PgMappingStore:
    """indexing.MappingStore over ``kb_chunk_embeddings`` rows.

    Supports one model (constructor fallback) or per-space models resolved
    from the ``model`` argument (dual-write / migration backfill).
    """

    def __init__(self, db: Session, *, model_id: uuid.UUID | None = None,
                 model: Any = None) -> None:
        self._db = db
        self._model_id = model_id
        self._model = model

    def _model_id_for(self, model: Any) -> uuid.UUID:
        """Resolve the mapping space from the explicit ``model`` argument.

        Never silently falls back to the constructor model for a different
        model: an explicit ``model_key`` is looked up in ``embedding_models``
        and a mismatch/missing identity fails closed.
        """
        if model is None:
            if self._model_id is not None:
                return self._model_id
            raise ValidationError("mapping store has no model id")
        candidate = getattr(model, "id", None)
        if candidate is not None:
            try:
                return uuid.UUID(str(candidate))
            except (ValueError, TypeError):
                pass
        key = (model if isinstance(model, str)
               else getattr(model, "model_key", None))
        if key and self._model is model and self._model_id is not None:
            return self._model_id
        if key:
            resolved = self._db.scalar(
                select(EmbeddingModel.id).where(EmbeddingModel.model_key == key))
            if resolved is not None:
                return uuid.UUID(str(resolved))
        if self._model is model and self._model_id is not None:
            return self._model_id
        raise ValidationError(
            "mapping store cannot resolve model identity for mapping transition")

    def queue(self, *, chunk_id: str, model: Any,
              collection: str) -> dict[str, Any]:
        from tollms.services.embedding_mappings import mapping as mapping_helpers

        ref = uuid.UUID(chunk_id)
        model_id = self._model_id_for(model)
        try:
            row = mapping_helpers.queue_mapping(
                self._db, KbChunkEmbedding, ref_id=ref,
                model_id=model_id, collection_name=collection)
        except ConflictError:
            row = mapping_helpers.get_mapping(
                self._db, KbChunkEmbedding, ref_id=ref, model_id=model_id)
        return {"chunk_id": chunk_id, "model_key": model.model_key,
                "collection_name": collection, "point_id": str(row.point_id),
                "indexing_status": row.indexing_status, "error": row.error}

    def mark_indexed(self, chunk_id: str, model: Any, *,
                     point_id: str) -> None:
        from tollms.services.embedding_mappings import mapping as mapping_helpers

        model_id = self._model_id_for(model)
        row = mapping_helpers.get_mapping(
            self._db, KbChunkEmbedding, ref_id=uuid.UUID(chunk_id),
            model_id=model_id)
        mapping_helpers.mark_indexed(self._db, row,
                                     point_id=uuid.UUID(point_id))

    def mark_failed(self, chunk_id: str, model: Any, error: str) -> None:
        from tollms.services.embedding_mappings import mapping as mapping_helpers

        model_id = self._model_id_for(model)
        try:
            row = mapping_helpers.get_mapping(
                self._db, KbChunkEmbedding, ref_id=uuid.UUID(chunk_id),
                model_id=model_id)
        except NotFoundError:
            row = mapping_helpers.queue_mapping(
                self._db, KbChunkEmbedding, ref_id=uuid.UUID(chunk_id),
                model_id=model_id,
                collection_name=collection_name_for(
                    model.model_key, "kb_chunks"))
        mapping_helpers.mark_failed(self._db, row, error)


def advance_job_record(
    db: Session, job_id: uuid.UUID, stage: str, *,
    error: str | None = None,
) -> dict:
    """Core job state transition (services-owned; owner scope checked by API)."""
    if stage not in JOB_STAGES:
        raise ValidationError(f"unknown stage: {stage}")
    job = db.get(KbIngestJob, job_id)
    if job is None:
        raise NotFoundError("job not found")
    if job.stage in JOB_TERMINAL and stage != job.stage:
        raise ValidationError(f"job is terminal ({job.stage})")
    if stage != job.stage:
        job.stage = stage
    job.error = error
    job.next_attempt_at = None
    doc = db.get(KbDocument, job.doc_id)
    if doc is not None and doc.status != DOC_PURGED:
        doc.status = _STAGE_TO_DOC[stage]
        doc.error = error if stage == JOB_FAILED else None
    db.commit()
    db.refresh(job)
    return {
        "id": job.id, "doc_id": job.doc_id, "stage": job.stage,
        "state": job.stage, "attempt": job.attempt,
        "error": job.error, "last_error": job.error,
        "next_attempt_at": job.next_attempt_at,
        "updated_at": job.updated_at,
    }


def _read_job(job: KbIngestJob) -> dict:
    return {
        "id": job.id, "doc_id": job.doc_id, "stage": job.stage,
        "state": job.stage, "attempt": job.attempt,
        "error": job.error, "last_error": job.error,
        "next_attempt_at": job.next_attempt_at,
        "updated_at": job.updated_at,
    }


def _call_default_embed(db: Session | None, model: Any):
    try:
        return default_embed_batch(model, db=db)
    except TypeError:
        return default_embed_batch(model)


def _resolve_embed(
    db: Session | None, model: Any, *, embed: Any, embed_factory: Any,
) -> Callable[[list[str]], Awaitable[list[list[float]]]]:
    if embed is not None:
        return embed
    if embed_factory is not None:
        return embed_factory(model)
    return _call_default_embed(db, model)


def _sync_chunk_statuses(db: Session, chunks: list[Any], model_id: uuid.UUID) -> None:
    """Mirror primary-space mapping outcomes onto ``kb_chunks.status``."""
    chunk_ids: list[uuid.UUID] = []
    by_id: dict[uuid.UUID, Any] = {}
    for chunk in chunks:
        raw = (chunk.metadata_ or {}).get("chunk_id")
        try:
            cid = uuid.UUID(str(raw))
        except (ValueError, TypeError):
            continue
        chunk_ids.append(cid)
        by_id[cid] = chunk
    if not chunk_ids:
        return
    rows = db.scalars(select(KbChunkEmbedding).where(
        KbChunkEmbedding.chunk_id.in_(chunk_ids),
        KbChunkEmbedding.embedding_model_id == model_id)).all()
    by_chunk = {row.chunk_id: row for row in rows}
    for cid in chunk_ids:
        row = by_chunk.get(cid)
        if row is None:
            continue
        chunk_row = db.get(KbChunk, cid)
        if chunk_row is None:
            continue
        if row.indexing_status == "indexed":
            chunk_row.status = "embedded"
        elif row.indexing_status == "failed":
            chunk_row.status = "failed"
        else:
            chunk_row.status = "pending"
    db.flush()


def _resolve_store(store: QdrantStore | None, store_factory: Any) -> QdrantStore:
    if store is not None:
        return store
    if store_factory is not None:
        return store_factory()
    return default_qdrant_store()


def run_ingest_job(
    db: Session, job_id: uuid.UUID, *, user_id: uuid.UUID | None = None,
    embed: Callable[[list[str]], Awaitable[list[list[float]]]] | Mapping[str, Any] | None = None,
    store: QdrantStore | None = None,
    extraction_service: Any | None = None,
    embed_factory: Any = None,
    store_factory: Any = None,
    timeout_s: float | None = None,
    embed_target: Callable[[list[str]], Awaitable[list[list[float]]]] | None = None,
) -> dict:
    """Drive one KbIngestJob through extract -> chunk -> embed/index."""
    del user_id  # worker/core path; API wrapper validates scope before invoking
    if extraction_service is None:
        extraction_service = default_extraction_service()
    effective_timeout = float(timeout_s or INGEST_STEP_TIMEOUT_S)
    job = db.get(KbIngestJob, job_id)
    if job is None:
        raise NotFoundError("job not found")
    doc = db.get(KbDocument, job.doc_id)
    if doc is None:
        raise NotFoundError("job not found")
    kb = db.get(KnowledgeBase, doc.kb_id)
    if kb is None or kb.is_deleted:
        raise NotFoundError("kb not found")
    if doc.status == DOC_PURGED:
        raise ValidationError("purged documents cannot be ingested")
    advance_job_record(db, job.id, "upload")
    try:
        data = kb_storage.read_object(doc.storage_uri)
    except Exception as exc:
        return advance_job_record(db, job.id, "failed", error=str(exc)[:500])
    advance_job_record(db, job.id, "extract")
    try:
        result = _run_capped(ingestion_engine.ingest_document(
            filename=doc.filename, content_type=doc.mime, data=data,
            doc_id=str(doc.id), extraction_service=extraction_service),
            effective_timeout, "ingest extract")
        ingestion_engine.require_indexable(result)
        config = chunking_engine.ChunkingConfig.from_mapping(
            kb.chunking_config)
        chunks = chunking_engine.chunk_text(
            result.text, config, doc_id=str(doc.id),
            version_no=doc.version_no, method=result.method or "native-text",
            pages=result.pages)
        prior_ids = list(db.scalars(
            select(KbChunk.id).where(KbChunk.doc_id == doc.id)))
        if prior_ids:
            n_live = db.scalar(select(func.count()).where(
                KbChunkEmbedding.chunk_id.in_(prior_ids),
                KbChunkEmbedding.indexing_status == "indexed")) or 0
            if n_live:
                raise ValidationError(
                    "document already indexed; purge before re-ingest")
            db.query(KbChunkEmbedding).filter(
                KbChunkEmbedding.chunk_id.in_(prior_ids)
            ).delete(synchronize_session=False)
            db.query(KbChunk).filter(
                KbChunk.id.in_(prior_ids)).delete(synchronize_session=False)
            db.flush()
        for chunk in chunks:
            row_id = uuid.uuid4()
            chunk.metadata_["chunk_id"] = str(row_id)
            db.add(KbChunk(id=row_id, doc_id=doc.id, chunk_no=chunk.chunk_no,
                           chars=chunk.chars, token_count=chunk.token_count,
                           metadata_=dict(chunk.metadata_)))
        db.flush()
    except Exception as exc:
        return advance_job_record(db, job.id, "failed", error=str(exc)[:500])
    advance_job_record(db, job.id, "embed")
    try:
        model_row = db.get(EmbeddingModel, kb.embedding_model_id)
        if model_row is None:
            raise ValidationError("kb embedding model is not configured")
        target_model = None
        if kb.dual_write_model_id is not None:
            target_model = db.get(EmbeddingModel, kb.dual_write_model_id)
        active_store = _resolve_store(store, store_factory)
        active_store.ensure_collection(model_row, kind="kb_chunks")
        mapping_embed = isinstance(embed, Mapping)
        if mapping_embed:
            primary_embed = embed
            target_embed = embed_target
        else:
            primary_embed = _resolve_embed(
                db, model_row, embed=embed, embed_factory=embed_factory)
            target_embed = embed_target
            if target_model is not None and target_embed is None:
                # Dual-write target space always embeds through its own model
                # callback/executor, never the primary space's callback.
                if embed_factory is not None:
                    target_embed = embed_factory(target_model)
                else:
                    target_embed = _call_default_embed(db, target_model)
        if target_model is not None:
            active_store.ensure_collection(target_model, kind="kb_chunks")
        report = _run_capped(indexing_engine.index_chunks(
            chunks, model=model_row, target_model=target_model,
            doc_id=str(doc.id), kb_id=str(kb.id),
            tenant=kb_runtime.kb_tenant(kb),
            embed=primary_embed, embed_target=target_embed,
            store=active_store,
            mappings=_PgMappingStore(db, model_id=model_row.id,
                                     model=model_row)),
            effective_timeout, "ingest index")
        _sync_chunk_statuses(db, chunks, model_row.id)
        report.raise_on_total_failure()
    except Exception as exc:
        return advance_job_record(db, job.id, "failed", error=str(exc)[:500])
    advance_job_record(db, job.id, "index")
    return advance_job_record(db, job.id, "done")


def backoff_seconds(attempt: int) -> int:
    return min(300, 2 ** max(1, int(attempt or 1)))


def claim_due_jobs(
    db: Session, *, limit: int = 1,
    max_attempts: int = MAX_INGEST_ATTEMPTS,
    now: datetime | None = None,
) -> list[uuid.UUID]:
    """Atomically claim due queued jobs (queued -> upload, attempt + 1)."""
    moment = now or _utcnow()
    rows = db.execute(text(
        "UPDATE kb_ingest_jobs SET stage = 'upload', attempt = attempt + 1, "
        "next_attempt_at = NULL, updated_at = :now "
        "WHERE id IN ("
        "  SELECT id FROM kb_ingest_jobs WHERE stage = 'queued' "
        "  AND attempt < :cap "
        "  AND (next_attempt_at IS NULL OR next_attempt_at <= :now) "
        "  ORDER BY created_at, id LIMIT :n FOR UPDATE SKIP LOCKED"
        ") AND stage = 'queued' AND attempt < :cap "
        "AND (next_attempt_at IS NULL OR next_attempt_at <= :now) "
        "RETURNING id"),
        {"now": moment, "cap": max_attempts, "n": max(1, limit)}
    ).all()
    ids = [row[0] for row in rows]
    db.commit()
    return ids


def claim_next_job(db: Session, *, max_attempts: int = MAX_INGEST_ATTEMPTS,
                   now: datetime | None = None) -> uuid.UUID | None:
    claimed = claim_due_jobs(db, limit=1, max_attempts=max_attempts, now=now)
    return claimed[0] if claimed else None


def _requeue(db: Session, job_id: uuid.UUID, *, error: str,
             attempt: int, now: datetime) -> None:
    job = db.get(KbIngestJob, job_id)
    if job is None:
        return
    job.stage = JOB_QUEUED
    job.next_attempt_at = now + timedelta(seconds=backoff_seconds(attempt))
    job.error = error[:500]
    doc = db.get(KbDocument, job.doc_id)
    if doc is not None and doc.status != DOC_PURGED:
        doc.status = "uploaded"
        doc.error = error[:500]
    db.commit()


def recover_stale_jobs(
    db: Session, *, now: datetime | None = None,
    older_than_s: int = INGEST_RECOVERY_AFTER_S,
    max_attempts: int = MAX_INGEST_ATTEMPTS,
) -> int:
    """Recover stale in-flight jobs: requeue below cap, fail at cap."""
    moment = now or _utcnow()
    cutoff = moment - timedelta(seconds=max(0, older_than_s))
    stale = list(db.scalars(select(KbIngestJob).where(
        KbIngestJob.stage.in_(_IN_FLIGHT_STAGES),
        KbIngestJob.updated_at < cutoff)))
    recovered = 0
    for job in stale:
        try:
            if int(job.attempt or 0) >= max_attempts:
                advance_job_record(
                    db, job.id, JOB_FAILED,
                    error="worker restart recovery: attempts exhausted; reindex to retry")
            else:
                _requeue(db, job.id, error="worker restart recovery",
                         attempt=int(job.attempt or 0), now=moment)
            recovered += 1
        except Exception:
            db.rollback()
            logger.warning("kb ingest recovery failed for job %s", job.id,
                           exc_info=True)
    exhausted = list(db.scalars(select(KbIngestJob).where(
        KbIngestJob.stage == JOB_QUEUED,
        KbIngestJob.attempt >= max_attempts)))
    for job in exhausted:
        try:
            advance_job_record(db, job.id, JOB_FAILED,
                               error="attempts exhausted; reindex to retry")
            recovered += 1
        except Exception:
            db.rollback()
            logger.warning("kb ingest exhausted failure failed for job %s",
                           job.id, exc_info=True)
    if recovered:
        logger.info("kb ingest recovered %d stale/exhausted jobs", recovered)
    return recovered


def run_pass(
    db: Session, *, limit: int = 4,
    max_attempts: int = MAX_INGEST_ATTEMPTS,
    embed: Callable | Mapping | None = None, store: QdrantStore | None = None,
    extraction_service: Any | None = None,
    embed_factory: Any = None, store_factory: Any = None,
    timeout_s: float | None = None,
    recovery_after_s: int = INGEST_RECOVERY_AFTER_S,
    embed_target: Callable | None = None,
) -> dict[str, int]:
    """One durable pass: recover stale, claim due, execute with bounded retry."""
    report = {"reclaimed": 0, "claimed": 0, "succeeded": 0, "failed": 0,
              "requeued": 0}
    report["reclaimed"] = recover_stale_jobs(
        db, older_than_s=recovery_after_s, max_attempts=max_attempts)
    ids = claim_due_jobs(db, limit=limit, max_attempts=max_attempts)
    report["claimed"] = len(ids)
    for job_id in ids:
        try:
            result = run_ingest_job(
                db, job_id, embed=embed, store=store,
                extraction_service=extraction_service,
                embed_factory=embed_factory, store_factory=store_factory,
                timeout_s=timeout_s, embed_target=embed_target)
            stage = result.get("stage")
            if stage == JOB_DONE:
                report["succeeded"] += 1
                continue
            if stage == JOB_FAILED:
                job = db.get(KbIngestJob, job_id)
                attempts = int(job.attempt if job is not None else 0)
                if attempts < max_attempts:
                    _requeue(db, job_id, error=result.get("error") or "ingest failed",
                             attempt=attempts, now=_utcnow())
                    report["requeued"] += 1
                else:
                    report["failed"] += 1
        except Exception as exc:
            db.rollback()
            logger.warning("kb ingest job %s crashed", job_id, exc_info=True)
            job = db.get(KbIngestJob, job_id)
            attempts = int(job.attempt if job is not None else 0)
            try:
                if attempts < max_attempts:
                    _requeue(db, job_id, error=f"{type(exc).__name__}: {exc}"[:500],
                             attempt=attempts, now=_utcnow())
                    report["requeued"] += 1
                else:
                    advance_job_record(
                        db, job_id, JOB_FAILED,
                        error=f"{type(exc).__name__}: {exc}"[:500])
                    report["failed"] += 1
            except Exception:
                db.rollback()
                report["failed"] += 1
    return report


def startup_recover(db: Session) -> dict[str, int]:
    """Consumer startup: recover interrupted in-flight jobs immediately."""
    return {"reclaimed": recover_stale_jobs(db, older_than_s=0)}
