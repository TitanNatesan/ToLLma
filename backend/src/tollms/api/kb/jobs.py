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
from tollms.core.exceptions import (
    NotFoundError,
    ValidationError,
)
from tollms.models.kb import (
    DOC_PURGED,
    JOB_DONE,
    JOB_FAILED,
    JOB_QUEUED,
    JOB_STAGES,
    JOB_TERMINAL,
    KbDocument,
    KbIngestJob,
)

logger = logging.getLogger(__name__)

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
        _kbs.get_kb(db, doc.kb_id, user_id)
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
    return _kbs._read_job(job)
