"""Same-transaction outbox append. Never commits — the caller owns the commit.

Money events (``usage.recorded`` / ``hold.settled`` / ``hold.refunded``) are
idempotent on ``(request_id, type)``: a double-append adopts the existing row
(pre-check + partial-UQ savepoint fallback for races). Informational
``ledger.persisted`` rows insert freely; the ledger adopt rules upstream
guarantee at most one owner commit per request, so at most one such row.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tollms.models.outbox import MONEY_TYPES, OutboxEvent

logger = logging.getLogger(__name__)


def append_event(
    db: Session,
    *,
    aggregate: str,
    aggregate_id: str,
    type: str,
    payload: dict[str, Any],
    request_id: str | None = None,
    schema_version: int = 1,
) -> OutboxEvent:
    """Stage one event row in the caller's transaction. Returns the row
    (existing row on money-event replay). May raise; the caller rolls back."""
    if request_id is not None and type in MONEY_TYPES:
        existing = db.scalar(
            select(OutboxEvent).where(
                OutboxEvent.request_id == request_id, OutboxEvent.type == type
            )
        )
        if existing is not None:
            return existing
    row = OutboxEvent(
        aggregate=aggregate,
        aggregate_id=str(aggregate_id),
        type=type,
        payload=dict(payload),
        request_id=request_id,
        schema_version=schema_version,
    )
    if request_id is not None and type in MONEY_TYPES:
        # Race with a concurrent double-append: the partial UQ rejects the
        # loser inside a savepoint so the caller's tx stays usable.
        try:
            with db.begin_nested():
                db.add(row)
                db.flush()
        except IntegrityError:
            existing = db.scalar(
                select(OutboxEvent).where(
                    OutboxEvent.request_id == request_id, OutboxEvent.type == type
                )
            )
            if existing is None:  # pragma: no cover - constraint fired, row vanished
                raise
            logger.info("outbox: adopt replayed %s request_id=%s", type, request_id)
            return existing
    else:
        db.add(row)
        db.flush()
    return row


def append_best_effort(db: Session, events: list[dict[str, Any]]) -> int:
    """Append + commit for post-commit branches (api_request_logs, holds: the
    engine already committed). Never raises — logs and rolls back on error."""
    try:
        for event in events:
            append_event(db, **event)  # type: ignore[arg-type]
        db.commit()
        return len(events)
    except Exception:
        logger.warning("outbox: best-effort append failed, dropping %d events", len(events), exc_info=True)
        try:
            db.rollback()
        except Exception:
            pass
        return 0
