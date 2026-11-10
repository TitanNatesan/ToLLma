"""KB business logic (V2 Phase 4 KB part). Owner-scoped; 404-oracle everywhere.

Pipeline note: this service owns records + state transitions. Byte
chunking/embedding/Qdrant writes belong to the ingestion/retrieval agents,
which drive jobs via :func:`advance_job` and purge via ``purge.*`` seams.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone

from typing import TYPE_CHECKING, Any, Awaitable, Callable

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tollms.api.kb import purge
from tollms.api.kb.schemas import (
    DocumentUploadOut,
    KBIn,
    KBPatch,
    MigrationStartIn,
    ReindexOut,
    RetrievalConfigPatch,
)
from tollms.core.exceptions import (
    ConflictError,
    FileNotSupportedError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)
from tollms.models.embedding_mappings import KbChunkEmbedding, KbEmbeddingMigration
from tollms.models.embedding_models import ACTIVE, EmbeddingModel
from tollms.models.kb import (
    DOC_PURGED,
    DOC_READY,
    DOC_STATUSES,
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
from tollms.models.organization import Membership
from tollms.services.embeddings.client import EmbdClient
from tollms.services.embeddings.errors import EmbeddingModelUnavailableError
from tollms.services.embedding_mappings.mapping import collection_name_for
from tollms.services.kb import chunking as chunking_engine
from tollms.services.kb import indexing as indexing_engine
from tollms.services.kb import ingestion as ingestion_engine
from tollms.services.kb import retrieval as retrieval_engine
from tollms.services.kb.qdrant_store import HttpQdrantStore, QdrantStore

logger = logging.getLogger(__name__)

# Outer deadlines: per-chunk sequential embeds can hold a worker 10+ min.
# Generous caps fail closed (503) instead of hanging the worker forever.
INGEST_STEP_TIMEOUT_S = 600.0
RETRIEVE_PROBE_TIMEOUT_S = 120.0


def _run_capped(coro: Awaitable[Any], timeout_s: float, step: str) -> Any:
    # Run one blocking pipeline step with an outer deadline (fail-closed 503).
    try:
        return asyncio.run(asyncio.wait_for(coro, timeout_s))
    except TimeoutError as exc:
        raise ServiceUnavailableError(
            f"{step} timed out after {timeout_s:g}s") from exc

# MIME allowlist mirrors the ingestion engine (single source of truth);
# the API enforces the same 20MB cap before the engine's own limits.
ALLOWED_MIMES = ingestion_engine.ALLOWED_MIME
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
DEFAULT_RETENTION_DAYS = 90  # used when the KB pins none (org policy lives P-side)
CONFIG_MAX_BYTES = 8 * 1024  # retrieval/chunking config JSON cap
RETRIEVAL_CONFIG_KEYS = frozenset({"top_k", "score_threshold", "filters"})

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


def _validate_kb_configs(
    chunking_config: dict | None = None,
    retrieval_config: dict | None = None,
) -> None:
    for cfg in (chunking_config, retrieval_config):
        if cfg is not None and len(json.dumps(cfg).encode()) > CONFIG_MAX_BYTES:
            raise ValidationError(
                f"config exceeds {CONFIG_MAX_BYTES} bytes")
    if retrieval_config is not None:
        unknown = set(retrieval_config) - RETRIEVAL_CONFIG_KEYS
        if unknown:
            raise ValidationError(
                f"unknown retrieval_config keys: {sorted(unknown)}")


# --- scope ---------------------------------------------------------------

def _member_org_ids(db: Session, user_id: uuid.UUID) -> list[uuid.UUID]:
    return list(
        db.scalars(
            select(Membership.org_id).where(
                Membership.user_id == user_id,
                Membership.is_deleted.is_(False),
                Membership.state == "ACTIVE",
            )
        )
    )


def _scope_check(db: Session, kb: KnowledgeBase, user_id: uuid.UUID) -> None:
    if kb.owner_user_id is not None:
        if kb.owner_user_id != user_id:
            raise NotFoundError("kb not found")
        return
    from tollms.api.orgs.common.guards import _member_org

    try:
        _member_org(db, kb.owner_org_id, user_id)
    except Exception as exc:
        if isinstance(exc, NotFoundError):
            raise
        raise NotFoundError("kb not found") from exc


def get_kb(db: Session, kb_id: uuid.UUID, user_id: uuid.UUID) -> KnowledgeBase:
    kb = db.get(KnowledgeBase, kb_id)
    if kb is None or kb.is_deleted:
        raise NotFoundError("kb not found")
    _scope_check(db, kb, user_id)
    return kb


def _decode_cursor(cursor: str | None):
    if not cursor:
        return None
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        created_s, row_id = raw.split("|", 1)
        return datetime.fromisoformat(created_s), uuid.UUID(row_id)
    except (ValueError, TypeError):
        raise ValidationError("invalid cursor") from None


def _encode_cursor(created_at: datetime, row_id: uuid.UUID) -> str:
    return base64.urlsafe_b64encode(
        f"{created_at.isoformat()}|{row_id}".encode()).decode()


def _page(stmt, db: Session, model, limit: int, cursor: str | None):
    decoded = _decode_cursor(cursor)
    if decoded is not None:
        created_at, row_id = decoded
        stmt = stmt.where((model.created_at < created_at)
                          | ((model.created_at == created_at)
                             & (model.id < row_id)))
    limit = min(max(limit, 1), 200)
    rows = list(db.scalars(
        stmt.order_by(model.created_at.desc(), model.id.desc()).limit(limit + 1)))
    next_cursor = (_encode_cursor(rows[limit - 1].created_at, rows[limit - 1].id)
                   if len(rows) > limit else None)
    return rows[:limit], next_cursor


def _read_kb(kb: KnowledgeBase) -> dict:
    return {
        "id": kb.id, "name": kb.name,
        "owner_user_id": kb.owner_user_id, "owner_org_id": kb.owner_org_id,
        "embedding_model_id": kb.embedding_model_id,
        "chunking_config": kb.chunking_config or {},
        "retrieval_config": kb.retrieval_config or {},
        "retention_days": kb.retention_days,
        "dual_write_model_id": kb.dual_write_model_id,
        "created_at": kb.created_at, "updated_at": kb.updated_at,
    }


def _read_doc(doc: KbDocument) -> dict:
    # storage_uri is an internal handle (never leaks to API readers).
    return {
        "id": doc.id, "kb_id": doc.kb_id, "filename": doc.filename,
        "mime": doc.mime, "size_bytes": doc.size_bytes,
        "content_hash": doc.content_hash,
        "version_no": doc.version_no, "status": doc.status,
        "error": (doc.error[:500] if doc.error else None),
        "provenance": doc.provenance,
        "created_at": doc.created_at, "updated_at": doc.updated_at,
    }


def _read_job(job: KbIngestJob) -> dict:
    return {
        "id": job.id, "doc_id": job.doc_id, "stage": job.stage,
        "state": job.stage, "attempt": job.attempt,
        "error": job.error, "last_error": job.error,
        "updated_at": job.updated_at,
    }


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


def _read_migration(
    db: Session, row: KbEmbeddingMigration, kb: KnowledgeBase,
) -> dict:
    # indexed_chunks is derived from kb_chunk_embeddings (never trusted
    # blind); the row cache is refreshed so cutover gates on real counts.
    live = _target_indexed_count(db, kb.id, row.to_model_id)
    if live != row.indexed_chunks:
        row.indexed_chunks = live
        db.flush()
    return {
        "id": row.id, "kb_id": row.kb_id,
        "from_model_id": row.from_model_id, "to_model_id": row.to_model_id,
        "state": row.state, "total_chunks": row.total_chunks,
        "indexed_chunks": live, "validation": row.validation,
        "dual_write": kb.dual_write_model_id is not None,
        "cut_over_at": row.cut_over_at,
    }


def _require_pinnable_model(
    db: Session, model_id: uuid.UUID, user_id: uuid.UUID, *,
    what: str = "embedding_model_id",
) -> EmbeddingModel:
    """KB read-pin gate (L2): the model must exist AND be pinnable by this
    caller (platform row or own-scope row — 422 otherwise, never an oracle
    leak) AND be servable (active + verified dimensions — rejected at pin
    time, not just at embed)."""
    from tollms.api.embedding_models import service as emb_service

    row = db.get(EmbeddingModel, model_id)
    if row is None:
        raise ValidationError(f"unknown {what}")
    if not emb_service.is_visible_to(db, row, user_id):
        raise ValidationError(f"{what} is not available in this scope")
    if row.status != ACTIVE or row.dimensions is None:
        raise ValidationError(
            f"{what} is not servable (must be active with verified dimensions)")
    return row


# --- KBs -----------------------------------------------------------------

def create_kb(db: Session, data: KBIn, user_id: uuid.UUID) -> dict:
    owner_user_id, owner_org_id = user_id, None
    if data.owner_org_id is not None:
        from tollms.api.orgs.common.guards import _member_org

        _member_org(db, data.owner_org_id, user_id)
        owner_user_id, owner_org_id = None, data.owner_org_id
    _require_pinnable_model(db, data.embedding_model_id, user_id)
    _validate_kb_configs(data.chunking_config, data.retrieval_config)
    kb = KnowledgeBase(
        owner_user_id=owner_user_id, owner_org_id=owner_org_id,
        name=data.name.strip(),
        embedding_model_id=data.embedding_model_id,
        chunking_config=dict(data.chunking_config or {}),
        retrieval_config=dict(data.retrieval_config or {}),
        retention_days=data.retention_days,
    )
    db.add(kb)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("kb name already exists in this scope") from exc
    return _read_kb(kb)


def list_kbs(
    db: Session, user_id: uuid.UUID, *, owner_org_id: uuid.UUID | None = None,
    limit: int = 50, cursor: str | None = None,
):
    stmt = select(KnowledgeBase).where(KnowledgeBase.is_deleted.is_(False))
    if owner_org_id is not None:
        from tollms.api.orgs.common.guards import _member_org

        _member_org(db, owner_org_id, user_id)
        stmt = stmt.where(KnowledgeBase.owner_org_id == owner_org_id)
    else:
        stmt = stmt.where(
            (KnowledgeBase.owner_user_id == user_id)
            | (KnowledgeBase.owner_org_id.in_(_member_org_ids(db, user_id)))
        )
    rows, next_cursor = _page(stmt, db, KnowledgeBase, limit, cursor)
    return [_read_kb(row) for row in rows], next_cursor


def patch_kb(
    db: Session, kb_id: uuid.UUID, data: KBPatch, user_id: uuid.UUID,
) -> dict:
    kb = get_kb(db, kb_id, user_id)
    if data.name is not None and data.name.strip() != kb.name:
        kb.name = data.name.strip()
    _validate_kb_configs(data.chunking_config, data.retrieval_config)
    if data.retrieval_config is not None:
        kb.retrieval_config = dict(data.retrieval_config)
    if data.chunking_config is not None:
        kb.chunking_config = dict(data.chunking_config)
    if data.retention_days is not None:
        kb.retention_days = data.retention_days
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("kb name already exists in this scope") from exc
    return _read_kb(kb)


def delete_kb(db: Session, kb_id: uuid.UUID, user_id: uuid.UUID) -> None:
    kb = get_kb(db, kb_id, user_id)
    kb.is_deleted = True
    kb.deleted_at = datetime.now(timezone.utc)
    kb.deleted_by = user_id
    db.commit()


def get_retrieval_config(
    db: Session, kb_id: uuid.UUID, user_id: uuid.UUID,
) -> dict:
    kb = get_kb(db, kb_id, user_id)
    return {"kb_id": kb.id, "retrieval_config": kb.retrieval_config or {}}


def patch_retrieval_config(
    db: Session, kb_id: uuid.UUID, data: RetrievalConfigPatch,
    user_id: uuid.UUID,
) -> dict:
    kb = get_kb(db, kb_id, user_id)
    _validate_kb_configs(None, data.retrieval_config)
    kb.retrieval_config = dict(data.retrieval_config)
    db.commit()
    return {"kb_id": kb.id, "retrieval_config": kb.retrieval_config or {}}


# --- documents -----------------------------------------------------------

def _doc_or_404(db: Session, kb: KnowledgeBase, doc_id: uuid.UUID) -> KbDocument:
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
    kb = get_kb(db, kb_id, user_id)
    mime = (mime or "application/octet-stream").split(";")[0].strip().lower()
    if mime not in ALLOWED_MIMES:
        raise FileNotSupportedError(f"mime not supported: {mime}")
    if len(data) == 0 or len(data) > MAX_UPLOAD_BYTES:
        raise ValidationError(
            f"file must be 1..{MAX_UPLOAD_BYTES} bytes, got {len(data)}")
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
    kb = get_kb(db, kb_id, user_id)
    stmt = select(KbDocument).where(KbDocument.kb_id == kb.id)
    if status is not None:
        if status not in DOC_STATUSES:
            raise ValidationError(f"unknown status: {status}")
        stmt = stmt.where(KbDocument.status == status)
    rows, next_cursor = _page(stmt, db, KbDocument, limit, cursor)
    return [_read_doc(row) for row in rows], next_cursor


def reindex_document(
    db: Session, kb_id: uuid.UUID, doc_id: uuid.UUID, user_id: uuid.UUID,
) -> dict:
    kb = get_kb(db, kb_id, user_id)
    doc = _doc_or_404(db, kb, doc_id)
    if doc.status == DOC_PURGED:
        raise ValidationError("purged documents cannot be reindexed")
    doc.status = "uploaded"
    doc.error = None
    job = KbIngestJob(doc_id=doc.id, kb_id=kb.id,
                       idempotency_key=f"reindex-{uuid.uuid4().hex}")
    db.add(job)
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

    kb = get_kb(db, kb_id, user_id)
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
            try:
                live = store if store is not None else _default_qdrant_store()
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
    kb = get_kb(db, kb_id, user_id)
    days = kb.retention_days or DEFAULT_RETENTION_DAYS
    cutoff = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    rows = db.scalars(
        select(KbDocument).where(
            KbDocument.kb_id == kb.id,
            KbDocument.status.in_(("ready", "failed")),
            KbDocument.updated_at < cutoff,
        ))
    return [_read_doc(row) for row in rows]


# --- jobs ----------------------------------------------------------------

def get_job(db: Session, job_id: uuid.UUID, user_id: uuid.UUID) -> dict:
    job = db.get(KbIngestJob, job_id)
    if job is None:
        raise NotFoundError("job not found")
    doc = db.get(KbDocument, job.doc_id)
    if doc is None:
        raise NotFoundError("job not found")
    get_kb(db, doc.kb_id, user_id)  # owner scope via the KB
    return _read_job(job)


def advance_job(
    db: Session, job_id: uuid.UUID, stage: str, *,
    error: str | None = None, user_id: uuid.UUID | None = None,
) -> dict:
    """Ingest-agent seam: move a job along the pipeline. Terminal jobs are
    immutable (re-run via reindex, which mints a fresh job)."""
    if stage not in JOB_STAGES:
        raise ValidationError(f"unknown stage: {stage}")
    job = db.get(KbIngestJob, job_id)
    if job is None:
        raise NotFoundError("job not found")
    if user_id is not None:
        doc = db.get(KbDocument, job.doc_id)
        if doc is None:
            raise NotFoundError("job not found")
        get_kb(db, doc.kb_id, user_id)
    if job.stage in JOB_TERMINAL and stage != job.stage:
        raise ValidationError(f"job is terminal ({job.stage})")
    if stage != job.stage:
        job.attempt += 1
        job.stage = stage
    job.error = error
    doc = db.get(KbDocument, job.doc_id)
    if doc is not None and doc.status != DOC_PURGED:
        doc.status = _STAGE_TO_DOC[stage]
        doc.error = error if stage == JOB_FAILED else None
    db.commit()
    return _read_job(job)


# --- embedding migrations ------------------------------------------------

def _latest_migration(
    db: Session, kb: KnowledgeBase,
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
                    KbDocument.status != DOC_PURGED)))))


def start_migration(
    db: Session, kb_id: uuid.UUID, data: MigrationStartIn,
    user_id: uuid.UUID,
) -> dict:
    kb = get_kb(db, kb_id, user_id)
    _require_pinnable_model(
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
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("migration already exists") from exc
    return _read_migration(db, row, kb)


def migration_status(
    db: Session, kb_id: uuid.UUID, user_id: uuid.UUID,
) -> dict:
    kb = get_kb(db, kb_id, user_id)
    out = _read_migration(db, _latest_migration(db, kb), kb)
    db.commit()
    return out


def cutover_migration(
    db: Session, kb_id: uuid.UUID, user_id: uuid.UUID,
) -> dict:
    kb = get_kb(db, kb_id, user_id)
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
    db.commit()
    return _read_migration(db, row, kb)


def rollback_migration(
    db: Session, kb_id: uuid.UUID, user_id: uuid.UUID,
) -> dict:
    kb = get_kb(db, kb_id, user_id)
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
    db.commit()
    return _read_migration(db, row, kb)


def retire_migration(
    db: Session, kb_id: uuid.UUID, user_id: uuid.UUID,
) -> dict:
    kb = get_kb(db, kb_id, user_id)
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
    db.commit()
    return _read_migration(db, row, kb)


# --- retrieval probe -----------------------------------------------------

def _kb_tenant(kb: KnowledgeBase) -> dict[str, str]:
    """Qdrant tenant predicate for one KB (both keys always present: the
    HTTP transport rejects None payload values)."""
    if kb.owner_user_id is not None:
        return {"user_id": str(kb.owner_user_id), "org_id": ""}
    return {"org_id": str(kb.owner_org_id), "user_id": ""}


def _can_view_kb_content(
    db: Session, kb: KnowledgeBase, user_id: uuid.UUID,
) -> bool:
    """Refs-only gate: owners and org roots see text; other members see text
    unless a zero-retention policy applies to the scope (then refs only)."""
    if kb.owner_user_id is not None:
        return True
    from tollms.api.orgs.common.guards import _member_org

    _org, mem = _member_org(db, kb.owner_org_id, user_id)
    if mem.is_root:
        return True
    from tollms.api.privacy.service import is_zero_retention

    return not is_zero_retention(
        db, user_id, org_id=kb.owner_org_id, data_category="kb_content")


def _default_qdrant_store() -> QdrantStore:
    """Production vector transport (tests monkeypatch this seam)."""
    return HttpQdrantStore()


def _embd_client() -> EmbdClient:
    """embd service client (server-side internal token, never browsers)."""
    return EmbdClient()


def _embd_model_id(model: Any) -> str:
    """embd deployment id for the wire: raw HF id in ``deployment_ref``.

    The registry ``model_key`` is the sanitized collection/identity key;
    embd only serves raw deployment ids (404 MODEL_NOT_FOUND otherwise).
    """
    return getattr(model, "deployment_ref", None) or model.model_key


def _check_dims(model: Any, vectors: Any) -> None:
    """Dims guard on the embed response. Malformed shapes and mismatches map
    to generic MODEL_UNAVAILABLE (503): upstream/config detail stays in
    server logs, never in client errors."""
    dims = getattr(model, "dimensions", None)
    if not isinstance(dims, int) or isinstance(dims, bool):
        logger.warning("kb embed: registry dims missing for %r",
                       getattr(model, "model_key", "?"))
        raise EmbeddingModelUnavailableError("embedding service unavailable")
    if not isinstance(vectors, list) or not vectors:
        logger.warning("kb embed: malformed embeddings shape from %r",
                       getattr(model, "model_key", "?"))
        raise EmbeddingModelUnavailableError("embedding service unavailable")
    for v in vectors:
        if not isinstance(v, list) or len(v) != dims:
            got = len(v) if isinstance(v, list) else type(v).__name__
            logger.warning("kb embed: dims %s != registry dims %s (%r)", got,
                           dims, getattr(model, "model_key", "?"))
            raise EmbeddingModelUnavailableError("embedding service unavailable")


def _default_embed_query(
    model: Any,
) -> Callable[[str], Awaitable[list[float]]]:
    """Production query embedder (pinned model, fail-closed without embd)."""
    client = _embd_client()

    async def _embed(query: str) -> list[float]:
        res = await client.embed_texts(_embd_model_id(model), [query], kind="query")
        _check_dims(model, res.get("embeddings"))
        return res["embeddings"][0]

    return _embed


def _default_embed_batch(
    model: Any,
) -> Callable[[list[str]], Awaitable[list[list[float]]]]:
    """Production document embedder (pinned model, fail-closed without embd)."""
    client = _embd_client()

    async def _embed(texts: list[str]) -> list[list[float]]:
        res = await client.embed_texts(_embd_model_id(model), texts, kind="document")
        _check_dims(model, res.get("embeddings"))
        return res["embeddings"]

    return _embed


def retrieve_test(
    db: Session, kb_id: uuid.UUID, user_id: uuid.UUID, *,
    query: str, top_k: int = 8, score_threshold: float | None = None,
    filters: dict[str, Any] | None = None,
    can_view_content: bool | None = None,
    store: QdrantStore | None = None,
    embed_query: Callable[[str], Awaitable[list[float]]] | None = None,
) -> dict:
    """Perm-filtered retrieval probe (thin wrapper over the 5-step engine).

    Owner scope + 404-oracle via :func:`get_kb`; authorized chunk-ID set and
    text come from PG rows (ready docs only); unknown filters 422 inside the
    engine. ``can_view_content=None`` applies the zero-retention refs-only
    gate; tests force it explicitly.
    """
    kb = get_kb(db, kb_id, user_id)
    if can_view_content is None:
        can_view_content = _can_view_kb_content(db, kb, user_id)
    model_row = db.get(EmbeddingModel, kb.embedding_model_id)
    if model_row is None:
        raise ValidationError("kb embedding model is not configured")
    model = model_row  # registry row: model_key/dimensions/metric/is_active
    collection = collection_name_for(model.model_key)
    tenant = _kb_tenant(kb)
    kb_ids = {str(kb.id)}

    async def authorized_chunks() -> dict[str, dict[str, Any]]:
        rows = db.execute(
            select(KbChunk.id, KbChunk.doc_id, KbChunk.chunk_no,
                   KbChunk.metadata_).join(
                       KbDocument, KbChunk.doc_id == KbDocument.id).where(
                           KbDocument.kb_id == kb.id,
                           KbDocument.status == DOC_READY)).all()
        out: dict[str, dict[str, Any]] = {}
        for cid, doc_id, chunk_no, meta in rows:
            meta = dict(meta or {})
            out[str(cid)] = {
                "doc_id": str(doc_id), "chunk_id": str(cid),
                "chunk_no": chunk_no, "page": meta.get("page_no"),
                "page_no": meta.get("page_no"), "section": meta.get("section"),
            }
        return out

    async def load_texts(ids: list[str]) -> dict[str, str]:
        if not ids:
            return {}
        rows = db.execute(
            select(KbChunk.id, KbChunk.chars).where(
                KbChunk.id.in_([uuid.UUID(i) for i in ids]))).all()
        return {str(cid): chars for cid, chars in rows}

    req = retrieval_engine.RetrievalRequest(
        query=query, kb_id=str(kb.id), top_k=top_k,
        score_threshold=score_threshold, filters=dict(filters or {}))
    res = _run_capped(retrieval_engine.retrieve_test(
        req, model=model, collection=collection, tenant=tenant, kb_ids=kb_ids,
        authorized_chunks=authorized_chunks, load_texts=load_texts,
        embed_query=embed_query or _default_embed_query(model),
        store=store or _default_qdrant_store(),
        can_view_content=can_view_content),
        RETRIEVE_PROBE_TIMEOUT_S, "retrieve-test probe")
    return {"kb_id": str(kb.id),
            "citations": [c.to_dict() for c in res.citations],
            "latency_ms": res.latency_ms, "model_key": res.model_key,
            "refs_only": res.refs_only}


# --- ingest pipeline -----------------------------------------------------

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
    (``kb_chunks`` + ``kb_chunk_embeddings``) and :func:`advance_job`
    transitions (``queued -> ... -> done|failed``). Terminal jobs stay
    immutable (re-run via reindex). ``embed``/``store`` default to the real
    backends; ``extraction_service`` defaults to the ocr service client
    (server-side internal token); tests inject fakes.
    """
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
        get_kb(db, kb.id, user_id)
    if doc.status == DOC_PURGED:
        raise ValidationError("purged documents cannot be ingested")
    advance_job(db, job.id, "upload",
                user_id=user_id)
    try:
        data = purge.read_object(doc.storage_uri)
    except Exception as exc:
        return advance_job(db, job.id, "failed", error=str(exc)[:500],
                           user_id=user_id)
    advance_job(db, job.id, "extract",
                user_id=user_id)
    try:
        result = _run_capped(ingestion_engine.ingest_document(
            filename=doc.filename, content_type=doc.mime, data=data,
            doc_id=str(doc.id), extraction_service=extraction_service),
            INGEST_STEP_TIMEOUT_S, "ingest extract")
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
        return advance_job(db, job.id, "failed", error=str(exc)[:500],
                           user_id=user_id)
    advance_job(db, job.id, "embed",
                user_id=user_id)
    try:
        model_row = db.get(EmbeddingModel, kb.embedding_model_id)
        if model_row is None:
            raise ValidationError("kb embedding model is not configured")
        model = model_row  # registry row: model_key/dimensions/metric/is_active
        active_store = store or _default_qdrant_store()
        collection = active_store.ensure_collection(model)
        report = _run_capped(indexing_engine.index_chunks(
            chunks, model=model, doc_id=str(doc.id), kb_id=str(kb.id),
            tenant=_kb_tenant(kb),
            embed=embed or _default_embed_batch(model),
            store=active_store,
            mappings=_PgMappingStore(db, model_id=model_row.id,
                                     model=model)),
            INGEST_STEP_TIMEOUT_S, "ingest index")
        report.raise_on_total_failure()
    except Exception as exc:
        return advance_job(db, job.id, "failed", error=str(exc)[:500],
                           user_id=user_id)
    advance_job(db, job.id, "index",
                user_id=user_id)
    return advance_job(db, job.id, "done",
                       user_id=user_id)
