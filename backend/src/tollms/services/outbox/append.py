"""Same-transaction outbox append + durable retention cleanup.

Never commits in ``append_event`` — the caller owns the commit. Money events
(``usage.recorded`` / ``hold.settled`` / ``hold.refunded``) are idempotent on
``(request_id, type)``: a double-append adopts the existing row (pre-check +
partial-UQ savepoint fallback for races). Informational ``ledger.persisted``
rows insert freely; the ledger adopt rules upstream guarantee at most one
owner commit per request, so at most one such row.

``outbox_events`` is a durable audit/idempotency table with no stream
consumer; rows are hard-purged by the daily retention sweep after
``OUTBOX_RETENTION_DAYS``. Best-effort post-commit appends must never carry
money events — those require the owning transaction's ``append_event``.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, or_, select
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


#: Durable outbox rows older than this are hard-purged by the daily
#: retention sweep. Kept well beyond the 90-day terminal hold window and
#: aligned with the 180-day budget-event window so money-event idempotency
#: rows outlive any replay window. ``outbox_events`` has no stream consumer;
#: this is the only row-retention mechanism for the table.
OUTBOX_RETENTION_DAYS = 180


def append_best_effort(db: Session, events: list[dict[str, Any]]) -> int:
    """Append + commit for post-commit branches (non-money events only).

    Money events require the owning transaction's ``append_event`` so they can
    never be silently dropped: passing one logs an error and raises
    ``ValueError`` before touching the session. Other failures log and roll
    back (return 0), preserving best-effort behavior for informational events.
    """
    for event in events:
        event_type = event.get("type") if isinstance(event, dict) else None
        if event_type in MONEY_TYPES:
            logger.error(
                "outbox: refusing best-effort append for money event type=%s; "
                "use append_event inside the owning transaction",
                event_type,
            )
            raise ValueError(
                "append_best_effort cannot persist money events "
                f"({event_type!r}); use append_event in the owning transaction"
            )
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


def purge_old_events(
    db: Session,
    *,
    older_than_days: int = OUTBOX_RETENTION_DAYS,
    now: datetime | None = None,
) -> int:
    """Hard-purge durable outbox rows past retention. Idempotent, fail-open 0."""
    moment = now or datetime.now(timezone.utc)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    cutoff = moment - timedelta(days=max(1, older_than_days))
    try:
        result = db.execute(
            delete(OutboxEvent).where(
                or_(
                    OutboxEvent.created_at < cutoff,
                    OutboxEvent.occurred_at < cutoff,
                )
            )
        )
        db.commit()
        count = result.rowcount or 0
        if count:
            logger.info("outbox: purged %d old events", count)
        return count
    except Exception:
        db.rollback()
        logger.warning("outbox: event purge failed", exc_info=True)
        return 0
