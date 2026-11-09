"""KB deletion sweeper (V2 Phase 4, 4.9): purge-order deletion, fail-closed.

Purge order is load-bearing (ERD §deletion + service delete path): a crash
must leave orphans the sweeper removes — never dangling references
retrieval could serve:

1. PG tombstone (``status='purged'``, fail-closed reads first);
2. delete Qdrant points (per-space collections);
3. READ-BACK confirmation: every point must be gone (retry + backoff);
4. delete ``storage_uri`` objects via the injected object-store callable;
5. hard-delete chunk/mapping PG rows (caller callable).

Reads stay fail-closed throughout: :func:`is_readable` reports False for
anything mid-purge, the PG tombstone blocks text lookups immediately, and
the retrieval engine drops orphan points even before the sweeper runs.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from sqlalchemy.orm import Session

from tollms.core.exceptions import ValidationError
from tollms.services.kb.qdrant_store import QdrantStore
from tollms.services.observability import events as obs_events

logger = logging.getLogger(__name__)


@dataclass
class PurgePlan:
    """One doc purge: chunk→point bindings resolved in PG first."""

    doc_id: str
    kb_id: str
    points: list[tuple[str, str]] = field(default_factory=list)  # (collection, point_id)
    storage_uris: list[str] = field(default_factory=list)


@dataclass
class PurgeReport:
    doc_id: str
    points_deleted: int = 0
    points_confirmed: int = 0
    objects_deleted: int = 0
    rows_deleted: int = 0
    tombstoned: bool = False
    errors: list[str] = field(default_factory=list)


async def _confirm_gone(store: QdrantStore, collection: str, point_id: str,
                        *, retries: int = 5) -> bool:
    """Read-back confirmation with bounded retries (sweeper hygiene)."""
    delay = 0.1
    for _ in range(retries):
        if not await store.point_exists(collection, point_id):
            return True
        await asyncio.sleep(delay)
        delay = min(delay * 2, 2.0)
    return not await store.point_exists(collection, point_id)


def is_readable(*, doc_status: str, purging: bool = False) -> bool:
    """Fail-closed read gate: only ``ready`` + not-mid-purge docs serve."""
    return doc_status == "ready" and not purging


async def purge_document(
    plan: PurgePlan,
    *,
    store: QdrantStore,
    delete_objects: Callable[[list[str]], Awaitable[int]],
    delete_rows: Callable[[], Awaitable[int]],
    tombstone_doc: Callable[[], Awaitable[None]],
    confirm_retries: int = 5,
    trace_id: str | None = None,
) -> PurgeReport:
    """Execute the purge order; unconfirmed points abort before PG deletes."""
    started = time.time()
    report = PurgeReport(doc_id=plan.doc_id)
    if not plan.points and not plan.storage_uris:
        raise ValidationError("purge plan is empty; refusing no-op purge")

    # Step 1: PG tombstone first (fail-closed reads before any destructive
    # step; matches the service delete path order).
    await tombstone_doc()
    report.tombstoned = True

    # Steps 2–3: Qdrant deletes + read-back confirmation (BEFORE PG rows).
    by_collection: dict[str, list[str]] = {}
    for collection, point_id in plan.points:
        by_collection.setdefault(collection, []).append(point_id)
    for collection, point_ids in by_collection.items():
        try:
            await store.delete_points(collection, point_ids)
            report.points_deleted += len(point_ids)
        except Exception as exc:
            report.errors.append(f"qdrant delete {collection}: {exc!s}"[:300])
            raise ValidationError(
                f"purge aborted: qdrant delete failed for {collection}; "
                "PG rows untouched (fail-closed)") from exc
        for pid in point_ids:
            if await _confirm_gone(store, collection, pid, retries=confirm_retries):
                report.points_confirmed += 1
            else:
                report.errors.append(f"read-back still present: {collection}/{pid}")
                raise ValidationError(
                    f"purge aborted: point {pid} still readable after delete; "
                    "PG rows untouched (fail-closed)")

    # Step 4: object-store blobs (in-flight retrievals already fail closed:
    # their PG text lookups hit tombstoned docs).
    try:
        report.objects_deleted = await delete_objects(plan.storage_uris)
    except Exception as exc:
        report.errors.append(f"object delete: {exc!s}"[:300])
        raise ValidationError(
            "purge aborted after Qdrant deletes: objects failed; "
            "PG rows untouched") from exc

    # Step 5: hard-delete rows (tombstone already landed in step 1).
    report.rows_deleted = await delete_rows()
    try:
        obs_events.emit(
            "kb.purged", trace_id=trace_id or "",
            doc_id=plan.doc_id, kb_id=plan.kb_id,
            points=report.points_confirmed,
            latency_ms=round((time.time() - started) * 1000.0, 1))
    except Exception:
        pass
    return report


#: Terminal ingest-job rows older than this are hard-purged by the retention
#: sweep (the parent document row carries the durable status history).
JOB_TERMINAL_RETENTION_DAYS = 30


def purge_terminal_jobs(db: Session, *,
                        older_than_days: int = JOB_TERMINAL_RETENTION_DAYS,
                        now=None) -> int:
    """Hard-purge done/failed ingest jobs past retention.

    Live (queued..index) rows are never touched; the pipeline owns those.
    Idempotent (deleted rows stay deleted), fail-open 0 on error.
    """
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import delete

    from tollms.models.kb import JOB_DONE, JOB_FAILED, KbIngestJob

    moment = now or datetime.now(timezone.utc)
    cutoff = moment - timedelta(days=max(1, older_than_days))
    try:
        result = db.execute(
            delete(KbIngestJob).where(
                KbIngestJob.stage.in_((JOB_DONE, JOB_FAILED)),
                KbIngestJob.created_at < cutoff,
            )
        )
        db.commit()
        count = result.rowcount or 0
        if count:
            logger.info("kb: purged %d terminal ingest jobs", count)
        return count
    except Exception:
        db.rollback()
        logger.warning("kb: terminal job purge failed", exc_info=True)
        return 0
