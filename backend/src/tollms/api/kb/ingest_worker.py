"""KB ingest worker (PY-02 split, cluster KB-INGEST-WORKER).

Drives one KbIngestJob through extract -> chunk -> embed/index with real
PG rows (kb_chunks + kb_chunk_embeddings) and job state transitions.
Embed/store/extraction defaults resolve via the service facade at call
time so facade-level seam overrides (tests) win. No behavior change vs
the former monolithic service module.
"""

from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from typing import Any, Awaitable, Callable

from sqlalchemy import func, select, text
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
    JOB_FAILED,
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


# --- production consumer: drives queued KbIngestJob rows ----------------------
# Single-owner rule: started only by the platform-workspace lifespan
# (api/lifespan.start_background_pipelines) - never by gateway/runtime or the
# opt-in monolith, so no two deployables consume the queue concurrently. The
# Valkey lock is crash-recovery dedup with a TTL, not leader election: deploy a
# single active replica. Even if the lock expires mid-job the SQL claim below is
# atomic (UPDATE ... FOR UPDATE SKIP LOCKED), so one job never runs twice.

INGEST_POLL_SECONDS = 2.0
# A live job refreshes updated_at at every stage transition and the longest
# capped step is 600s, so 1h untouched means orphaned.
INGEST_RECOVERY_AFTER_S = 3600
INGEST_RECOVERY_INTERVAL_S = 600
_IN_FLIGHT_STAGES = ("upload", "extract", "chunk", "embed", "index")

# Accepted residuals (documented, not fixed):
# - Shutdown budget: stop() joins at most 30s. A job still running at the
#   deadline is abandoned with the daemon thread; its row is recovered at the
#   next startup when the ingest lock is free, otherwise by the periodic sweep
#   after the stale window.
# - Lock stall: LOCK_KB_INGEST (1800s) is not refreshed mid-job, so a crashed
#   holder can delay takeover up to 30 min. Row-level claims stay atomic, so
#   an expired lock never double-runs one job.
# - Recovery race: the periodic sweep could fail a job whose single stage ran
#   past the stale window (needs a wedged process; capped steps are 600s).
#   Accepted: the claim still prevents double execution.
# - start/stop interplay: start is idempotent and clears a previous stop,
#   stop is a bounded join; both are no-ops under pytest.

_start_lock = threading.Lock()
_stop_event = threading.Event()
_thread: threading.Thread | None = None


def claim_next_job(db: Session) -> uuid.UUID | None:
    """Atomically claim one queued job: queued -> upload (attempt + 1).

    Single UPDATE ... RETURNING; the inner ``FOR UPDATE SKIP LOCKED`` never
    queues behind another claimer and the outer stage guard re-checks after the
    row lock, so concurrent workers never take the same row (same claim shape
    as the eval worker). ``run_ingest_job`` then re-enters at ``upload``
    (``advance_job`` is a no-op transition for the stage it already holds).

    Boundary note (kept in ``api/``, deliberately): ``run_ingest_job`` - the
    pipeline driver this claim feeds - is api-owned, and the layering rule is
    api -> services, so the queue primitive lives with its consumer.
    ``services/kb`` is the ORM-agnostic engine (chunking/indexing/retrieval),
    not job state, and splitting claim from run across layers would be worse.
    Raw SQL in api is already the norm for worker stores
    (``api/evals/service.py``, ``api/request_logs/internal.py``).
    """
    job_id = db.execute(text(
        "UPDATE kb_ingest_jobs SET stage = 'upload', attempt = attempt + 1, "
        "updated_at = now() WHERE id = ("
        "  SELECT id FROM kb_ingest_jobs WHERE stage = 'queued'"
        "  ORDER BY created_at, id LIMIT 1 FOR UPDATE SKIP LOCKED"
        ") AND stage = 'queued' RETURNING id")).scalar()
    db.commit()
    return job_id


def recover_stale_jobs(
    db: Session, *, now: Any = None,
    older_than_s: int = INGEST_RECOVERY_AFTER_S,
) -> int:
    """Recovery pass: in-flight jobs untouched past the window are dead.

    Runs at startup (immediately when no other worker holds the ingest lock,
    see ``_recover(force=True)``), then every ``INGEST_RECOVERY_INTERVAL_S``
    from the loop. Mirrors the generation sweep (mark FAILED, never leave rows
    mid-pipeline forever). Not requeued: ``attempt`` counts stage transitions,
    not runs, so no durable retry counter bounds a requeue loop against a
    poison document; the document surfaces ``failed`` and a reindex mints a
    fresh job. Idempotent: a second pass finds no stale rows.
    """
    from datetime import datetime, timedelta, timezone

    moment = now or datetime.now(timezone.utc)
    cutoff = moment - timedelta(seconds=max(0, older_than_s))
    stale = list(db.scalars(select(KbIngestJob.id).where(
        KbIngestJob.stage.in_(_IN_FLIGHT_STAGES),
        KbIngestJob.updated_at < cutoff)))
    recovered = 0
    for job_id in stale:
        try:
            _jobs.advance_job(
                db, job_id, JOB_FAILED,
                error="worker restart recovery; reindex to retry")
            recovered += 1
        except Exception:
            db.rollback()
            logger.warning("kb ingest recovery failed for job %s", job_id,
                           exc_info=True)
    if recovered:
        logger.info(
            "kb ingest recovered %d stale jobs (failed; reindex to retry)",
            recovered)
    return recovered


def _process_one() -> bool:
    """Claim + run one job under the consumer lock. True when a job ran."""
    from tollms.db.session import SessionLocal
    from tollms.services.cache import constants as cache_ttl
    from tollms.services.cache import keys as cache_keys
    from tollms.services.cache.locks import locked_sync

    with locked_sync(cache_keys.LOCK_KB_INGEST,
                     cache_ttl.LOCK_KB_INGEST * 1000) as acquired:
        if not acquired:
            return False
        db = SessionLocal()
        try:
            job_id = claim_next_job(db)
            if job_id is None:
                return False
            try:
                run_ingest_job(db, job_id)
            except Exception as exc:
                # Pre-stage failures (missing doc/kb, purged doc) raise out of
                # run_ingest_job; fail the job so it never sits in-flight.
                logger.warning("kb ingest job %s crashed", job_id, exc_info=True)
                try:
                    _jobs.advance_job(
                        db, job_id, JOB_FAILED,
                        error=f"{type(exc).__name__}: {exc}"[:500])
                except Exception:
                    db.rollback()
                    logger.warning("kb ingest job %s could not be failed",
                                   job_id, exc_info=True)
            return True
        finally:
            db.close()


def _recover(*, force: bool = False) -> int:
    """One recovery pass.

    ``force=True`` (startup): only runs while holding the ingest lock - if it
    is free no worker is live anywhere, so every in-flight row is orphaned and
    the stale cutoff drops to 0: a job interrupted by a graceful restart is
    recovered immediately instead of waiting out the stale window.
    The periodic pass keeps the 1h cutoff and runs outside the lock (a live
    job refreshes updated_at per stage, so it never looks stale).
    """
    from tollms.db.session import SessionLocal

    if force:
        from tollms.services.cache import constants as cache_ttl
        from tollms.services.cache import keys as cache_keys
        from tollms.services.cache.locks import locked_sync

        with locked_sync(cache_keys.LOCK_KB_INGEST,
                         cache_ttl.LOCK_KB_INGEST * 1000) as acquired:
            if not acquired:
                return 0
            db = SessionLocal()
            try:
                return recover_stale_jobs(db, older_than_s=0)
            finally:
                db.close()
    db = SessionLocal()
    try:
        return recover_stale_jobs(db)
    finally:
        db.close()


def _loop() -> None:
    try:
        _recover(force=True)
    except Exception:
        logger.exception("kb ingest worker recovery crashed")
    next_recovery = time.monotonic() + INGEST_RECOVERY_INTERVAL_S
    while not _stop_event.is_set():
        if time.monotonic() >= next_recovery:
            try:
                _recover()
            except Exception:
                logger.exception("kb ingest worker periodic recovery crashed")
            next_recovery = time.monotonic() + INGEST_RECOVERY_INTERVAL_S
        try:
            worked = _process_one()
        except Exception:
            logger.exception("kb ingest worker pass crashed")
            worked = False
        if not worked:
            _stop_event.wait(INGEST_POLL_SECONDS)


def start() -> None:
    """Start the ingest consumer thread. Idempotent; skipped under pytest."""
    global _thread
    if os.getenv("PYTEST_CURRENT_TEST"):
        return
    with _start_lock:
        if _thread is not None and _thread.is_alive():
            return
        _stop_event.clear()
        _thread = threading.Thread(
            target=_loop, name="kb-ingest-worker", daemon=True)
        _thread.start()
    from tollms.services.cache import keys as cache_keys

    logger.info(
        "kb ingest worker started: poll=%ss, single-consumer lock=%s, "
        "stale recovery every %ss after %ss",
        INGEST_POLL_SECONDS, cache_keys.LOCK_KB_INGEST,
        INGEST_RECOVERY_INTERVAL_S, INGEST_RECOVERY_AFTER_S)


def stop(timeout_s: float = 30.0) -> None:
    """Signal and join (bounded).

    A job still running at the deadline is abandoned with the daemon thread;
    its row is recovered at the next startup when the ingest lock is free
    (immediate), otherwise by the 10-minute periodic sweep once it is older
    than the 1h stale window.
    """
    global _thread
    with _start_lock:
        thread = _thread
    if thread is None:
        return
    _stop_event.set()
    thread.join(timeout_s if timeout_s > 0 else None)
    with _start_lock:
        if not thread.is_alive():
            _thread = None
    if thread.is_alive():
        logger.warning(
            "kb ingest worker still running after %.0fs; in-flight job "
            "recovers on next startup", timeout_s)
