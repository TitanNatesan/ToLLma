"""KB ingest job state machine (PY-02 split, cluster KB-JOBS-MIGRATION).

The ingestion-agent seam: jobs move along the pipeline; terminal jobs are
immutable (re-run via reindex, which mints a fresh job). No behavior change
vs the former monolithic service module.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy.orm import Session

import tollms.api.kb.kbs as _kbs
from tollms.services.kb import ingest_worker as _ingest_service
from tollms.core.exceptions import (
    NotFoundError,
    ValidationError,
)
from tollms.models.kb import JOB_STAGES, KbDocument, KbIngestJob

logger = logging.getLogger(__name__)

_STAGE_TO_DOC = _ingest_service._STAGE_TO_DOC


def get_job(db: Session, job_id: uuid.UUID, user_id: uuid.UUID) -> dict:
    job = db.get(KbIngestJob, job_id)
    if job is None:
        raise NotFoundError("job not found")
    doc = db.get(KbDocument, job.doc_id)
    if doc is None:
        raise NotFoundError("job not found")
    _kbs.get_kb(db, doc.kb_id, user_id)  # owner scope via the KB
    return _kbs._read_job(job)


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
        kb = _kbs.get_kb(db, doc.kb_id, user_id)
        _kbs._require_kb_mutator(db, kb, user_id)
    return _ingest_service.advance_job_record(db, job_id, stage, error=error)
