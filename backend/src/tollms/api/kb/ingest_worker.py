"""KB ingest worker (PY-02 split, cluster KB-INGEST-WORKER).

Drives one KbIngestJob through extract -> chunk -> embed/index with real
PG rows (kb_chunks + kb_chunk_embeddings) and job state transitions.
Embed/store/extraction defaults resolve via the service facade at call
time so facade-level seam overrides (tests) win. No behavior change vs
the former monolithic service module.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Awaitable, Callable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

import tollms.api.kb.jobs as _jobs
import tollms.api.kb.kbs as _kbs
from tollms.api.kb import purge
from tollms.core.exceptions import (
    NotFoundError,
    ValidationError,
)
from tollms.models.embedding_mappings import KbChunkEmbedding
from tollms.models.embedding_models import EmbeddingModel
from tollms.models.kb import (
    DOC_PURGED,
    KbChunk,
    KbDocument,
    KbIngestJob,
    KnowledgeBase,
)
from tollms.services.embedding_mappings.mapping import collection_name_for
from tollms.services.kb import chunking as chunking_engine
from tollms.services.kb import indexing as indexing_engine
from tollms.services.kb import ingestion as ingestion_engine
from tollms.services.kb.qdrant_store import QdrantStore

logger = logging.getLogger(__name__)


class _PgMappingStore:
    """indexing.MappingStore over ``kb_chunk_embeddings`` rows (real PG wiring
    for the ingest pipeline; the engine stays ORM-agnostic)."""

    def __init__(self, db: Session, *, model_id: uuid.UUID,
                 model: Any) -> None:
        self._db = db
        self._model_id = model_id
        self._model = model

    def queue(self, *, chunk_id: str, model: Any,
              collection: str) -> dict[str, Any]:
        from tollms.core.exceptions import ConflictError
        from tollms.services.embedding_mappings import mapping as mapping_helpers

        ref = uuid.UUID(chunk_id)
        try:
            row = mapping_helpers.queue_mapping(
                self._db, KbChunkEmbedding, ref_id=ref,
                model_id=self._model_id, collection_name=collection)
        except ConflictError:
            row = mapping_helpers.get_mapping(
                self._db, KbChunkEmbedding, ref_id=ref,
                model_id=self._model_id)
        return {"chunk_id": chunk_id, "model_key": model.model_key,
                "collection_name": collection, "point_id": str(row.point_id),
                "indexing_status": row.indexing_status, "error": row.error}

    def mark_indexed(self, chunk_id: str, model: Any, *,
                     point_id: str) -> None:
        from tollms.services.embedding_mappings import mapping as mapping_helpers

        row = mapping_helpers.get_mapping(
            self._db, KbChunkEmbedding, ref_id=uuid.UUID(chunk_id),
            model_id=self._model_id)
        mapping_helpers.mark_indexed(self._db, row,
                                     point_id=uuid.UUID(point_id))

    def mark_failed(self, chunk_id: str, model: Any,
                    error: str) -> None:
        from tollms.services.embedding_mappings import mapping as mapping_helpers

        try:
            row = mapping_helpers.get_mapping(
                self._db, KbChunkEmbedding, ref_id=uuid.UUID(chunk_id),
                model_id=self._model_id)
        except NotFoundError:
            # Embed threw before queue (e.g. embd unreachable): the row was
            # never created, so mint it now -- failures stay recorded as
            # retryable rows instead of vanishing into a "lost" warning.
            row = mapping_helpers.queue_mapping(
                self._db, KbChunkEmbedding,
                ref_id=uuid.UUID(chunk_id), model_id=self._model_id,
                collection_name=collection_name_for(model.model_key))
        mapping_helpers.mark_failed(self._db, row, error)


def run_ingest_job(
    db: Session, job_id: uuid.UUID, *, user_id: uuid.UUID | None = None,
    embed: Callable[[list[str]], Awaitable[list[list[float]]]] | None = None,
    store: QdrantStore | None = None,
    extraction_service: Any | None = None,
) -> dict:
    """Drive one :class:`KbIngestJob` through the pipeline stages.

    Worker/route entrypoint: upload bytes are already stored; this runs
    extract -> chunk -> embed/index with real PG rows
    (``kb_chunks`` + ``kb_chunk_embeddings``) and ``advance_job``
    transitions (``queued -> ... -> done|failed``). Terminal jobs stay
    immutable (re-run via reindex). ``embed``/``store`` default to the real
    backends; ``extraction_service`` defaults to the ocr service client
    (server-side internal token); tests inject fakes.
    """
    from tollms.api.kb import service as _svc
    from tollms.services.ocr.client import OcrClient

    if extraction_service is None:
        extraction_service = OcrClient()
    job = db.get(KbIngestJob, job_id)
    if job is None:
        raise NotFoundError("job not found")
    doc = db.get(KbDocument, job.doc_id)
    if doc is None:
        raise NotFoundError("job not found")
    kb = db.get(KnowledgeBase, doc.kb_id)
    if kb is None or kb.is_deleted:
        raise NotFoundError("kb not found")
    if user_id is not None:
        _kbs.get_kb(db, kb.id, user_id)
    if doc.status == DOC_PURGED:
        raise ValidationError("purged documents cannot be ingested")
    _jobs.advance_job(db, job.id, "upload",
                      user_id=user_id)
    try:
        data = purge.read_object(doc.storage_uri)
    except Exception as exc:
        return _jobs.advance_job(db, job.id, "failed", error=str(exc)[:500],
                                 user_id=user_id)
    _jobs.advance_job(db, job.id, "extract",
                      user_id=user_id)
    try:
        result = _kbs._run_capped(ingestion_engine.ingest_document(
            filename=doc.filename, content_type=doc.mime, data=data,
            doc_id=str(doc.id), extraction_service=extraction_service),
            _svc.INGEST_STEP_TIMEOUT_S, "ingest extract")
        ingestion_engine.require_indexable(result)
        config = chunking_engine.ChunkingConfig.from_mapping(
            kb.chunking_config)
        chunks = chunking_engine.chunk_text(
            result.text, config, doc_id=str(doc.id),
            version_no=doc.version_no, method=result.method or "native-text",
            pages=result.pages)
        # Retry (reindex) of a doc whose previous attempt wrote chunk rows:
        # a failed attempt indexes nothing, so its rows are safe to replace;
        # rows with live Qdrant points refuse (purge first, never orphan).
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
        return _jobs.advance_job(db, job.id, "failed", error=str(exc)[:500],
                                 user_id=user_id)
    _jobs.advance_job(db, job.id, "embed",
                      user_id=user_id)
    try:
        model_row = db.get(EmbeddingModel, kb.embedding_model_id)
        if model_row is None:
            raise ValidationError("kb embedding model is not configured")
        model = model_row  # registry row: model_key/dimensions/metric/is_active
        active_store = store or _svc._default_qdrant_store()
        collection = active_store.ensure_collection(model)
        report = _kbs._run_capped(indexing_engine.index_chunks(
            chunks, model=model, doc_id=str(doc.id), kb_id=str(kb.id),
            tenant=_kbs._kb_tenant(kb),
            embed=embed or _svc._default_embed_batch(model),
            store=active_store,
            mappings=_PgMappingStore(db, model_id=model_row.id,
                                     model=model)),
            _svc.INGEST_STEP_TIMEOUT_S, "ingest index")
        report.raise_on_total_failure()
    except Exception as exc:
        return _jobs.advance_job(db, job.id, "failed", error=str(exc)[:500],
                                 user_id=user_id)
    _jobs.advance_job(db, job.id, "index",
                      user_id=user_id)
    return _jobs.advance_job(db, job.id, "done",
                             user_id=user_id)
