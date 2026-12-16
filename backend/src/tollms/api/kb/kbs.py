"""KB scope + CRUD (V2 Phase 4 KB part, PY-02 split, clusters KB-SCOPE/CRUD).

Canonical home for KB-scoped helpers shared by the sibling cluster modules
(documents/jobs/migrations/retrieval_probe/ingest_worker): outer deadlines,
config caps, scope guards, cursor pagination, row serializers, the read-pin
gate, and the Qdrant tenant predicate. No behavior change vs the former
monolithic service module.
"""

from __future__ import annotations

import base64
import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Awaitable

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tollms.api.kb.schemas import (
    KBIn,
    KBPatch,
    RetrievalConfigPatch,
)
from tollms.core.exceptions import (
    ConflictError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)
from tollms.models.embedding_models import ACTIVE, EmbeddingModel
from tollms.models.kb import KnowledgeBase
from tollms.models.organization import Membership, MembershipState
from tollms.services.kb import ingestion as ingestion_engine

logger = logging.getLogger(__name__)


def _require_kb_mutator(db: Session, kb: KnowledgeBase,
                        user_id: uuid.UUID) -> None:
    """Personal KB: owner only. Org KB mutations: org-root only (404-oracle)."""
    if kb.owner_user_id is not None:
        if kb.owner_user_id != user_id:
            raise NotFoundError("kb not found")
        return
    from tollms.services.orgs.membership import require_org_root

    require_org_root(db, kb.owner_org_id, user_id, not_found="kb not found")


def _audit_kb(db: Session, kb: KnowledgeBase, actor_user_id: uuid.UUID,
              action: str, **target) -> None:
    if kb.owner_org_id is None:
        return
    from tollms.services.orgs.audit import audit as _audit

    _audit(db, kb.owner_org_id, actor_user_id, action,
           kb_id=str(kb.id), **target)

# Outer deadlines: per-chunk sequential embeds can hold a worker 10+ min.
# Generous caps fail closed (503) instead of hanging the worker forever.
INGEST_STEP_TIMEOUT_S = 600.0
RETRIEVE_PROBE_TIMEOUT_S = 120.0


def _run_capped(coro: Awaitable[Any], timeout_s: float, step: str) -> Any:
    # Run one blocking pipeline step with an outer deadline (fail-closed 503).
    try:
        import asyncio

        return asyncio.run(asyncio.wait_for(coro, timeout_s))
    except TimeoutError as exc:
        raise ServiceUnavailableError(
            f"{step} timed out after {timeout_s:g}s") from exc

# MIME allowlist mirrors the ingestion engine (single source of truth);
# the API enforces the same 20MB cap before the engine's own limits.
ALLOWED_MIMES = ingestion_engine.ALLOWED_MIME
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
DEFAULT_RETENTION_DAYS = 90  # used when the KB pins none (org policy P-side)
CONFIG_MAX_BYTES = 8 * 1024  # retrieval/chunking config JSON cap
RETRIEVAL_CONFIG_KEYS = frozenset({"top_k", "score_threshold", "filters"})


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
                Membership.state == MembershipState.ACTIVE.value,
            )
        )
    )


def _scope_check(db: Session, kb: KnowledgeBase, user_id: uuid.UUID) -> None:
    if kb.owner_user_id is not None:
        if kb.owner_user_id != user_id:
            raise NotFoundError("kb not found")
        return
    import tollms.api.orgs.common.guards as _org_guards

    try:
        _org_guards._member_org(db, kb.owner_org_id, user_id)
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


def _kb_tenant(kb: KnowledgeBase) -> dict[str, str]:
    """Qdrant tenant predicate for one KB (both keys always present: the
    HTTP transport rejects None payload values)."""
    if kb.owner_user_id is not None:
        return {"user_id": str(kb.owner_user_id), "org_id": ""}
    return {"org_id": str(kb.owner_org_id), "user_id": ""}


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


def _read_doc(doc) -> dict:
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


def _read_job(job) -> dict:
    return {
        "id": job.id, "doc_id": job.doc_id, "stage": job.stage,
        "state": job.stage, "attempt": job.attempt,
        "error": job.error, "last_error": job.error,
        "next_attempt_at": getattr(job, "next_attempt_at", None),
        "updated_at": job.updated_at,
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
        from tollms.services.orgs.membership import require_org_root

        require_org_root(db, data.owner_org_id, user_id,
                         not_found="organization not found")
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
        db.flush()
        _audit_kb(db, kb, user_id, "kb.created", name=kb.name)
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
        import tollms.api.orgs.common.guards as _org_guards

        _org_guards._member_org(db, owner_org_id, user_id)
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
    _require_kb_mutator(db, kb, user_id)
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
        _audit_kb(db, kb, user_id, "kb.updated", name=kb.name)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise ConflictError("kb name already exists in this scope") from exc
    return _read_kb(kb)


def delete_kb(db: Session, kb_id: uuid.UUID, user_id: uuid.UUID) -> None:
    kb = get_kb(db, kb_id, user_id)
    _require_kb_mutator(db, kb, user_id)
    kb.is_deleted = True
    kb.deleted_at = datetime.now(timezone.utc)
    kb.deleted_by = user_id
    _audit_kb(db, kb, user_id, "kb.deleted", name=kb.name)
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
    _require_kb_mutator(db, kb, user_id)
    _validate_kb_configs(None, data.retrieval_config)
    kb.retrieval_config = dict(data.retrieval_config)
    _audit_kb(db, kb, user_id, "kb.retrieval_config_updated")
    db.commit()
    return {"kb_id": kb.id, "retrieval_config": kb.retrieval_config or {}}
