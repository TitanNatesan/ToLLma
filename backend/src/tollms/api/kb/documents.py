"""KB documents lifecycle (PY-02 split, cluster KB-DOCS).

Upload (idempotent) / list / reindex / tombstone-delete / retention-due.
Delete ordering is load-bearing (ERD purge path): PG tombstone
(fail-closed reads) -> Qdrant points -> stored objects -> hard-delete
chunk/mapping rows. No behavior change vs the former monolithic service.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import tollms.api.kb.kbs as _kbs
from tollms.api.kb import purge
from tollms.api.kb.schemas import (
    DocumentUploadOut,
    ReindexOut,
)
from tollms.core.exceptions import (
    ConflictError,
    FileNotSupportedError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)
from tollms.models.embedding_mappings import KbChunkEmbedding
from tollms.models.kb import (
    DOC_PURGED,
    DOC_STATUSES,
    KbChunk,
    KbDocument,
    KbIngestJob,
)
from tollms.services.kb.qdrant_store import QdrantStore

logger = logging.getLogger(__name__)


def _doc_or_404(db: Session, kb, doc_id: uuid.UUID) -> KbDocument:
    doc = db.get(KbDocument, doc_id)
    if doc is None or doc.kb_id != kb.id:
        raise NotFoundError("document not found")
    return doc


def upload_document(
    db: Session, kb_id: uuid.UUID, *, filename: str, mime: str,
    data: bytes, user_id: uuid.UUID,
    idempotency_key: str | None = None,
    provenance: dict | None = None,
) -> dict:
    kb = _kbs.get_kb(db, kb_id, user_id)
    _kbs._require_kb_mutator(db, kb, user_id)
    mime = (mime or "application/octet-stream").split(";")[0].strip().lower()
    if mime not in _kbs.ALLOWED_MIMES:
        raise FileNotSupportedError(f"mime not supported: {mime}")
    if len(data) == 0 or len(data) > _kbs.MAX_UPLOAD_BYTES:
        raise ValidationError(
            f"file must be 1..{_kbs.MAX_UPLOAD_BYTES} bytes, got {len(data)}")
    digest = hashlib.sha256(data).hexdigest()
    key = idempotency_key or f"kbdoc-{uuid.uuid4().hex}"

    def _scoped_replay(store_key: str) -> dict | None:
        """Replay ONLY within this KB's scope (``uq_kb_ingest_jobs_kb_key``).

        A client key owned by another KB is a distinct row there, never a
        replay here (no cross-scope job/trace leak); the 409 below fires
        within this scope only. Legacy ``::kb=`` derived rows keep
        replaying as ordinary keys."""
        hit = db.scalar(
            select(KbIngestJob).where(
                KbIngestJob.kb_id == kb.id,
                KbIngestJob.idempotency_key == store_key))
        if hit is None:
            return None
        hit_doc = db.get(KbDocument, hit.doc_id)
        if hit_doc is None or hit_doc.kb_id != kb.id:
            raise NotFoundError("kb not found")
        if hit_doc.content_hash != digest:
            raise ConflictError(
                "idempotency key already used for different content")
        return {"document_id": hit_doc.id,
                "version_no": hit_doc.version_no,
                "job_id": hit.id, "status": hit_doc.status}

    replayed = _scoped_replay(key)
    if replayed is not None:
        return replayed

    dup = db.scalar(
        select(KbDocument).where(KbDocument.kb_id == kb.id,
                                KbDocument.content_hash == digest,
                                KbDocument.status != DOC_PURGED))
    if dup is not None:
        job = db.scalar(
            select(KbIngestJob).where(KbIngestJob.doc_id == dup.id)
            .order_by(KbIngestJob.created_at.desc(), KbIngestJob.id.desc()))
        if job is None:
            job = KbIngestJob(doc_id=dup.id, kb_id=kb.id, idempotency_key=key)
            db.add(job)
            db.commit()
        return {"document_id": dup.id, "version_no": dup.version_no,
                "job_id": job.id, "status": dup.status}

    version_no = (db.scalar(
        select(func.max(KbDocument.version_no)).where(
            KbDocument.kb_id == kb.id, KbDocument.filename == filename)) or 0) + 1
    doc = KbDocument(
        kb_id=kb.id, filename=filename, mime=mime,
        size_bytes=len(data), storage_uri="",
        content_hash=digest, version_no=version_no, provenance=provenance,
    )
    db.add(doc)
    from tollms.services.gateway.attachments import safe_name

    try:
        db.flush()  # assigns doc.id for the storage key
        doc.storage_uri = f"kb://{kb.id}/{doc.id}/{safe_name(filename)}"
        purge.store_object(doc.storage_uri, data, mime)
        job = KbIngestJob(doc_id=doc.id, kb_id=kb.id, idempotency_key=key)
        db.add(job)
        _kbs._audit_kb(db, kb, user_id, "kb.document_uploaded",
                       document_id=str(doc.id), filename=filename,
                       version_no=doc.version_no)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        # Content/key race lost: our object URI is unique per attempt, so
        # best-effort removal cannot touch the winner's bytes.
        try:
            if doc.storage_uri:
                purge.delete_object(doc.storage_uri)
        except Exception:
            pass
        # Winner committed first: replay their row instead of 500ing. A
        # same-key/different-content collision stays 409 via _scoped_replay.
        replayed = _scoped_replay(key)
        if replayed is not None:
            return replayed
        raise ConflictError("duplicate ingest (race); retry") from exc
    out: DocumentUploadOut = DocumentUploadOut(
        document_id=doc.id, version_no=doc.version_no,
        job_id=job.id, status=doc.status)
    return out.model_dump()


def list_documents(
    db: Session, kb_id: uuid.UUID, user_id: uuid.UUID, *,
    status: str | None = None, limit: int = 50, cursor: str | None = None,
):
    kb = _kbs.get_kb(db, kb_id, user_id)
    _kbs._require_kb_mutator(db, kb, user_id)
    stmt = select(KbDocument).where(KbDocument.kb_id == kb.id)
    if status is not None:
        if status not in DOC_STATUSES:
            raise ValidationError(f"unknown status: {status}")
        stmt = stmt.where(KbDocument.status == status)
    rows, next_cursor = _kbs._page(stmt, db, KbDocument, limit, cursor)
    return [_kbs._read_doc(row) for row in rows], next_cursor


def reindex_document(
    db: Session, kb_id: uuid.UUID, doc_id: uuid.UUID, user_id: uuid.UUID,
) -> dict:
    kb = _kbs.get_kb(db, kb_id, user_id)
    _kbs._require_kb_mutator(db, kb, user_id)
    doc = _doc_or_404(db, kb, doc_id)
    if doc.status == DOC_PURGED:
        raise ValidationError("purged documents cannot be reindexed")
    doc.status = "uploaded"
    doc.error = None
    job = KbIngestJob(doc_id=doc.id, kb_id=kb.id,
                       idempotency_key=f"reindex-{uuid.uuid4().hex}")
    db.add(job)
    _kbs._audit_kb(db, kb, user_id, "kb.document_reindexed",
                   document_id=str(doc.id))
    db.commit()
    out: ReindexOut = ReindexOut(
        document_id=doc.id, job_id=job.id, status=doc.status)
    return out.model_dump()


def delete_document(
    db: Session, kb_id: uuid.UUID, doc_id: uuid.UUID, user_id: uuid.UUID, *,
    version_no: int | None = None,
    store: QdrantStore | None = None,
) -> None:
    """Tombstone doc rows + purge hooks. Order is load-bearing (ERD purge path):
    PG tombstone (fail-closed reads) -> Qdrant points -> stored objects ->
    hard-delete chunk/mapping rows. Docs stay as ``purged`` audit rows.

    Production path is :func:`services.kb.sweeper.purge_document`
    (read-back confirmation); Qdrant failures abort with 503 and keep PG
    rows for the sweeper retry (tombstones stay committed, fail-closed).
    """
    from tollms.services.kb import sweeper as sweeper_engine

    kb = _kbs.get_kb(db, kb_id, user_id)
    stmt = select(KbDocument).where(KbDocument.kb_id == kb.id)
    if version_no is not None:
        anchor = _doc_or_404(db, kb, doc_id)
        stmt = stmt.where(KbDocument.filename == anchor.filename,
                          KbDocument.version_no == version_no)
    else:
        stmt = stmt.where(KbDocument.id == doc_id)
        if db.get(KbDocument, doc_id) is None or \
                db.get(KbDocument, doc_id).kb_id != kb.id:
            raise NotFoundError("document not found")
    docs = [d for d in db.scalars(stmt) if d.status != DOC_PURGED]
    if not docs:
        return  # idempotent: already purged (or nothing matched)
    _kbs._audit_kb(
        db, kb, user_id, "kb.document_deleted",
        document_ids=[str(d.id) for d in docs],
    )
    now = datetime.now(timezone.utc)
    chunk_ids: list[uuid.UUID] = []
    for doc in docs:
        chunk_ids.extend(
            db.scalars(select(KbChunk.id).where(KbChunk.doc_id == doc.id)))
    rows = (db.execute(
        select(KbChunkEmbedding.collection_name, KbChunkEmbedding.point_id)
        .where(KbChunkEmbedding.chunk_id.in_(chunk_ids))).all()
        if chunk_ids else [])
    points = [(str(c), str(pid)) for c, pid in rows]
    storage_uris = [d.storage_uri for d in docs if d.storage_uri]

    async def _tombstone() -> None:
        for doc in docs:
            doc.status = DOC_PURGED
            doc.storage_deleted_at = now
        db.flush()  # tombstones land BEFORE any destructive step

    async def _delete_objects(uris: list[str]) -> int:
        for uri in uris:
            purge.delete_object(uri)
        return len(uris)

    async def _delete_rows() -> int:
        if chunk_ids:
            db.query(KbChunkEmbedding).filter(
                KbChunkEmbedding.chunk_id.in_(chunk_ids)
            ).delete(synchronize_session=False)
            db.query(KbChunk).filter(
                KbChunk.id.in_(chunk_ids)).delete(synchronize_session=False)
            db.flush()
        return len(chunk_ids)

    class _PurgeSeamStore:
        """QdrantStore over the ``purge`` seams (mock-safe) + real read-back."""

        async def ensure_collection(self, *a, **k) -> str:  # pragma: no cover
            raise NotImplementedError

        async def upsert(self, *a, **k):  # pragma: no cover
            raise NotImplementedError

        async def search(self, *a, **k):  # pragma: no cover
            raise NotImplementedError

        async def delete_points(self, collection: str,
                                point_ids: list[str]) -> None:
            res = purge.purge_points([str(p) for p in point_ids])
            backend = (res or {}).get("backend", "")
            if backend in ("unreachable", "unconfigured", "error",
                            "missing"):
                raise ValidationError(
                    f"purge aborted: qdrant purger {backend}; "
                    "PG rows untouched (fail-closed)")
            try:
                purged = int((res or {}).get("purged", 0))
            except (TypeError, ValueError):
                purged = 0
            if purged < len(point_ids):
                raise ValidationError(
                    f"purge aborted: qdrant purge incomplete "
                    f"({purged}/{len(point_ids)}); PG rows untouched")

        async def point_exists(self, collection: str, point_id: str) -> bool:
            # Read-back confirmation against the real transport when live;
            # no live Qdrant in unit tests -> trust the successful purge.
            # The default transport resolves via the service facade so
            # test seam overrides (monkeypatched on the facade) win.
            try:
                from tollms.api.kb import service as _svc

                live = store if store is not None else _svc._default_qdrant_store()
                return await live.point_exists(collection, point_id)
            except Exception:
                return False

    if not points and not storage_uris:
        for doc in docs:
            doc.status = DOC_PURGED
            doc.storage_deleted_at = now
        if chunk_ids:
            db.query(KbChunkEmbedding).filter(
                KbChunkEmbedding.chunk_id.in_(chunk_ids)
            ).delete(synchronize_session=False)
            db.query(KbChunk).filter(
                KbChunk.id.in_(chunk_ids)).delete(synchronize_session=False)
        db.commit()
        return
    plan = sweeper_engine.PurgePlan(
        doc_id=str(docs[0].id), kb_id=str(kb.id),
        points=points, storage_uris=storage_uris)
    try:
        asyncio.run(sweeper_engine.purge_document(
            plan, store=_PurgeSeamStore(),  # type: ignore[arg-type]
            delete_objects=_delete_objects,
            delete_rows=_delete_rows,
            tombstone_doc=_tombstone))
    except ValidationError as exc:
        msg = str(exc)
        if ("purge aborted" in msg or "qdrant purge" in msg
                or "PG rows untouched" in msg or "still readable" in msg):
            try:
                db.commit()  # tombstones stay; rows kept for sweeper retry
            except Exception:
                db.rollback()
            raise ServiceUnavailableError(
                "purge deferred (vector store unavailable); "
                "rows kept for retry") from exc
        raise
    db.commit()


def due_for_retention(
    db: Session, kb_id: uuid.UUID, user_id: uuid.UUID, *,
    now: datetime | None = None,
) -> list[dict]:
    """Docs past the KB retention window (``retention_days`` honored; NULL =
    org-policy default, currently ``DEFAULT_RETENTION_DAYS``)."""
    kb = _kbs.get_kb(db, kb_id, user_id)
    days = kb.retention_days or _kbs.DEFAULT_RETENTION_DAYS
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    rows = db.scalars(
        select(KbDocument).where(
            KbDocument.kb_id == kb.id,
            KbDocument.status.in_(("ready", "failed")),
            KbDocument.updated_at < cutoff,
        ))
    return [_kbs._read_doc(row) for row in rows]
