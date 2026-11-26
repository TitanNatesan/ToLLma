"""Outbox relay: unpublished PG rows -> Valkey Stream. Never raises into caller.

Polls ``outbox_events`` for ``published_at IS NULL`` in causal order, ``XADD``s
each to ``tollma:events`` with ``event_id`` (= row id) + ``request_id`` fields
so consumers dedupe idempotently on ``(request_id, event_id)``, then marks the
row published in the same commit as the mark (publish-then-mark; a crash
between XADD and mark replays the row — consumers dedupe, relay stays
at-least-once). Rows that fail to publish stay unpublished and are retried on
the next pass (survive relay restarts by construction: unpublished == pending).

Deployment: run as a sidecar loop (``relay_forever``) or a periodic job; NATS
replaces the sink only per ADR-07 (second consumer).
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.models.outbox import OutboxEvent

logger = logging.getLogger(__name__)

STREAM = "tollma:events"
BATCH_DEFAULT = 100


def _fields(row: OutboxEvent) -> dict[str, str]:
    return {
        "event_id": str(row.id),
        "type": row.type,
        "aggregate": row.aggregate,
        "aggregate_id": row.aggregate_id,
        "request_id": row.request_id or "",
        "schema_version": str(row.schema_version),
        "payload": json.dumps(row.payload, default=str),
    }


def relay_batch(
    db: Session,
    client: Any,
    *,
    batch: int = BATCH_DEFAULT,
    stream: str = STREAM,
) -> int:
    """Publish up to ``batch`` unpublished rows. Returns count published.
    Never raises: per-row failures roll back that row's mark and continue."""
    try:
        rows = list(
            db.scalars(
                select(OutboxEvent)
                .where(OutboxEvent.published_at.is_(None))
                .order_by(OutboxEvent.occurred_at, OutboxEvent.id)
                .limit(max(1, batch))
                .with_for_update(skip_locked=True)
            )
        )
    except Exception:
        logger.warning("outbox relay: poll failed", exc_info=True)
        try:
            db.rollback()
        except Exception:
            pass
        return 0
    published = 0
    for row in rows:
        try:
            client.xadd(stream, _fields(row))
            row.published_at = datetime.now(timezone.utc)
            db.commit()
            published += 1
        except Exception:
            logger.warning(
                "outbox relay: publish failed event_id=%s type=%s", row.id, row.type, exc_info=True
            )
            try:
                db.rollback()
            except Exception:
                pass
    return published


def relay_forever(
    session_factory: Callable[[], Session],
    client_factory: Callable[[], Any],
    *,
    batch: int = BATCH_DEFAULT,
    stream: str = STREAM,
    idle_seconds: float = 1.0,
    backoff_seconds: float = 5.0,
    stop_after: int | None = None,
) -> int:
    """Sidecar loop: poll -> publish until ``stop_after`` batches (None = forever).
    Idles when drained, backs off when Valkey is down. Never raises."""
    total, rounds = 0, 0
    idle, backoff = max(0.05, idle_seconds), max(0.5, backoff_seconds)
    while True:
        try:
            client = client_factory()
        except Exception:
            logger.warning("outbox relay: client build failed, backing off", exc_info=True)
            time.sleep(backoff)
            continue
        if client is None:  # Valkey disabled/unreachable: retry with backoff
            time.sleep(backoff)
            continue
        try:
            db = session_factory()
        except Exception:
            logger.warning("outbox relay: session build failed, backing off", exc_info=True)
            time.sleep(backoff)
            continue
        try:
            n = relay_batch(db, client, batch=batch, stream=stream)
        finally:
            try:
                db.close()
            except Exception:
                pass
        total += n
        rounds += 1
        if stop_after is not None and rounds >= stop_after:
            return total
        if n:
            time.sleep(idle)
        else:
            time.sleep(backoff if _client_down(client) else idle)


def _client_down(client: Any) -> bool:
    try:
        client.ping()
        return False
    except Exception:
        return True
