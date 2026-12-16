"""KB ingest worker facade (api layer) over ``services.kb.ingest_worker``.

The separate background ingest thread was retired; the single platform
durable worker owns row-claimed passes. This module keeps the API seam
wrapper: ``kb_service`` patchable default factories/timeouts are resolved
at call time and passed into the services implementation.
"""

from __future__ import annotations

import uuid
from typing import Any, Awaitable, Callable

from sqlalchemy.orm import Session

from tollms.api.kb import kbs as _kbs
from tollms.models.kb import KbDocument, KbIngestJob
from tollms.services.kb import ingest_worker as _service
from tollms.services.kb.qdrant_store import QdrantStore

_PgMappingStore = _service._PgMappingStore
_STAGE_TO_DOC = _service._STAGE_TO_DOC
INGEST_STEP_TIMEOUT_S = _service.INGEST_STEP_TIMEOUT_S
INGEST_RECOVERY_AFTER_S = _service.INGEST_RECOVERY_AFTER_S
INGEST_RECOVERY_INTERVAL_S = _service.INGEST_RECOVERY_INTERVAL_S
MAX_INGEST_ATTEMPTS = _service.MAX_INGEST_ATTEMPTS

claim_next_job = _service.claim_next_job
claim_due_jobs = _service.claim_due_jobs
recover_stale_jobs = _service.recover_stale_jobs
backoff_seconds = _service.backoff_seconds
run_pass = _service.run_pass


def run_ingest_job(
    db: Session, job_id: uuid.UUID, *, user_id: uuid.UUID | None = None,
    embed: Callable[[list[str]], Awaitable[list[list[float]]]] | None = None,
    store: QdrantStore | None = None,
    extraction_service: Any | None = None,
    embed_factory: Any = None,
    embed_target: Callable[[list[str]], Awaitable[list[list[float]]]] | None = None,
) -> dict:
    """Run one ingest job using the current ``api.kb.service`` seam overrides."""
    from tollms.api.kb import service as _svc

    if user_id is not None:
        job = db.get(KbIngestJob, job_id)
        if job is not None:
            doc = db.get(KbDocument, job.doc_id)
            if doc is not None:
                _kbs.get_kb(db, doc.kb_id, user_id)

    def _default_factory(model):
        try:
            return _svc._default_embed_batch(model, db=db)
        except TypeError:
            # Preserve test seams monkeypatched with a one-argument callable.
            return _svc._default_embed_batch(model)

    return _service.run_ingest_job(
        db, job_id, user_id=user_id, embed=embed, store=store,
        extraction_service=extraction_service,
        embed_factory=embed_factory or _default_factory,
        embed_target=embed_target,
        store_factory=_svc._default_qdrant_store,
        timeout_s=_svc.INGEST_STEP_TIMEOUT_S,
    )
