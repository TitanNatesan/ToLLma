"""KB endpoints. Thin: no business logic, no services.* imports, no DB access."""

import json
import uuid

from fastapi import (APIRouter, Depends, File, Header, HTTPException, Query,
                     Request, Response, UploadFile)
from sqlalchemy.orm import Session

from tollms.api.kb import service
from tollms.api import rate_limits
from tollms.api.kb.schemas import (
    CitationOut,
    DocumentRead,
    DocumentUploadOut,
    JobRead,
    KBIn,
    KBPatch,
    KBRead,
    MigrationRead,
    MigrationStartIn,
    ReindexOut,
    RetrievalConfigPatch,
    RetrievalConfigRead,
    RetrieveTestIn,
    RetrieveTestOut,
)
from tollms.core.deps import get_db
from tollms.core.security import require_active_user
from tollms.models.user import User

router = APIRouter(prefix="/api/v1/kb", tags=["kb"])


@router.post("", response_model=KBRead, status_code=201)
def create_kb(
    data: KBIn, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.mutation("kb:create")),
) -> KBRead:
    return KBRead(**service.create_kb(db, data, user.id))


@router.get("", response_model=list[KBRead])
def list_kbs(
    response: Response, owner_org_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = None, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> list[KBRead]:
    rows, next_cursor = service.list_kbs(
        db, user.id, owner_org_id=owner_org_id, limit=limit, cursor=cursor)
    if next_cursor is not None:
        response.headers["X-Next-Cursor"] = next_cursor
    return [KBRead(**row) for row in rows]


@router.get("/jobs/{job_id}", response_model=JobRead)
def get_job(
    job_id: uuid.UUID, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> JobRead:
    return JobRead(**service.get_job(db, job_id, user.id))


@router.get("/{kb_id}", response_model=KBRead)
def get_kb(
    kb_id: uuid.UUID, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> KBRead:
    return KBRead(**service._read_kb(service.get_kb(db, kb_id, user.id)))


@router.patch("/{kb_id}", response_model=KBRead)
def patch_kb(
    kb_id: uuid.UUID, data: KBPatch, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.mutation("kb:update")),
) -> KBRead:
    return KBRead(**service.patch_kb(db, kb_id, data, user.id))


@router.delete("/{kb_id}", status_code=204)
def delete_kb(
    kb_id: uuid.UUID, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.high_risk("kb:delete")),
) -> None:
    service.delete_kb(db, kb_id, user.id)


@router.get("/{kb_id}/retrieval-config", response_model=RetrievalConfigRead)
def get_retrieval_config(
    kb_id: uuid.UUID, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> RetrievalConfigRead:
    return RetrievalConfigRead(
        **service.get_retrieval_config(db, kb_id, user.id))


@router.patch("/{kb_id}/retrieval-config", response_model=RetrievalConfigRead)
def patch_retrieval_config(
    kb_id: uuid.UUID, data: RetrievalConfigPatch,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.mutation("kb:update")),
) -> RetrievalConfigRead:
    return RetrievalConfigRead(
        **service.patch_retrieval_config(db, kb_id, data, user.id))


@router.post("/{kb_id}/documents", response_model=DocumentUploadOut,
             status_code=202)
async def upload_document(
    kb_id: uuid.UUID, request: Request, file: UploadFile = File(...),
    provenance: str | None = None,
    idempotency_key: str | None = Header(default=None,
                                         alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.upload("kb:upload")),
) -> DocumentUploadOut:
    provenance_doc = (json.loads(provenance) if provenance else None)
    if provenance is not None and not isinstance(provenance_doc, dict):
        from tollms.core.exceptions import ValidationError
        raise ValidationError("provenance must be a JSON object")
    # Cap BEFORE the full read: Content-Length short-circuits oversize
    # bodies, then a chunked read enforces the same cap on lying clients.
    try:
        declared = int(request.headers.get("content-length", "0") or "0")
    except ValueError:
        declared = 0
    if declared > service.MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="file too large")
    body = bytearray()
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        body.extend(chunk)
        if len(body) > service.MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="file too large")
    return DocumentUploadOut(**service.upload_document(
        db, kb_id, filename=file.filename or "upload",
        mime=file.content_type or "application/octet-stream",
        data=bytes(body), user_id=user.id, idempotency_key=idempotency_key,
        provenance=provenance_doc))


@router.get("/{kb_id}/documents", response_model=list[DocumentRead])
def list_documents(
    kb_id: uuid.UUID, response: Response, status: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = None, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> list[DocumentRead]:
    rows, next_cursor = service.list_documents(
        db, kb_id, user.id, status=status, limit=limit, cursor=cursor)
    if next_cursor is not None:
        response.headers["X-Next-Cursor"] = next_cursor
    return [DocumentRead(**row) for row in rows]


@router.post("/{kb_id}/documents/{doc_id}/reindex", response_model=ReindexOut,
             status_code=202)
def reindex_document(
    kb_id: uuid.UUID, doc_id: uuid.UUID, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.high_risk("kb:document-mutate")),
) -> ReindexOut:
    return ReindexOut(**service.reindex_document(db, kb_id, doc_id, user.id))


@router.delete("/{kb_id}/documents/{doc_id}", status_code=204)
def delete_document(
    kb_id: uuid.UUID, doc_id: uuid.UUID,
    version_no: int | None = Query(default=None, ge=1),
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.high_risk("kb:document-mutate")),
) -> None:
    service.delete_document(db, kb_id, doc_id, user.id,
                            version_no=version_no)


@router.post("/{kb_id}/embedding-migration", response_model=MigrationRead,
             status_code=202)
def start_migration(
    kb_id: uuid.UUID, data: MigrationStartIn, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.high_risk("kb:migration")),
) -> MigrationRead:
    return MigrationRead(**service.start_migration(db, kb_id, data, user.id))


@router.get("/{kb_id}/embedding-migration", response_model=MigrationRead)
def migration_status(
    kb_id: uuid.UUID, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> MigrationRead:
    return MigrationRead(**service.migration_status(db, kb_id, user.id))


@router.post("/{kb_id}/embedding-migration/cutover",
             response_model=MigrationRead)
def cutover_migration(
    kb_id: uuid.UUID, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.high_risk("kb:migration")),
) -> MigrationRead:
    return MigrationRead(**service.cutover_migration(db, kb_id, user.id))


@router.post("/{kb_id}/embedding-migration/rollback",
             response_model=MigrationRead)
def rollback_migration(
    kb_id: uuid.UUID, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.high_risk("kb:migration")),
) -> MigrationRead:
    return MigrationRead(**service.rollback_migration(db, kb_id, user.id))


@router.post("/{kb_id}/embedding-migration/retire", response_model=MigrationRead)
def retire_migration(
    kb_id: uuid.UUID, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
    _: None = Depends(rate_limits.high_risk("kb:migration")),
) -> MigrationRead:
    return MigrationRead(**service.retire_migration(db, kb_id, user.id))


@router.post("/{kb_id}/retrieve-test", response_model=RetrieveTestOut)
def retrieve_test(
    kb_id: uuid.UUID, data: RetrieveTestIn, db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> RetrieveTestOut:
    out = service.retrieve_test(
        db, kb_id, user.id, query=data.query, top_k=data.top_k,
        score_threshold=data.score_threshold, filters=data.filters)
    return RetrieveTestOut(
        kb_id=out["kb_id"],
        citations=[CitationOut(**c) for c in out["citations"]],
        latency_ms=out["latency_ms"], model_key=out["model_key"],
        refs_only=out["refs_only"])
