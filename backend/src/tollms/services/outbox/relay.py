"""Outbox relay: unpublished PG rows -> Valkey Stream. Never raises into caller.

Polls ``outbox_events`` for ``published_at IS NULL`` in causal order, ``XADD``s
each to ``tollma:events`` with ``event_id`` (= row id) + ``request_id`` fields
so consumers dedupe idempotently on ``(request_id, event_id)``, then marks the
row published in the same commit as the mark (publish-then-mark; a crash
between XADD and mark replays the row — consumers dedupe, relay stays
at-least-once). Rows that fail to publish stay unpublished and are retried on
the next pass (survive relay restarts by construction: unpublished == pending).

Stream retention: XADD trims approximately to ``OUTBOX_STREAM_MAXLEN`` entries
(``MAXLEN ~``, cheap server-side trimming; the real bound is the cap plus at
most one stream macro-node - 100 entries by default - so memory stays bounded,
never exact). The stream is BEST-EFFORT delivery,
not the durable record: ``outbox_events`` in Postgres stays authoritative
(unpublished rows always replay; published rows are retained until an operator
cleanup - none exists in-process today) and consumers MUST dedupe on
``(request_id, event_id)``. Loss window: an entry trimmed before a consumer
reads it is lost to that consumer - accepted, because the stream is a
notification fan-out over a durable PG log and 100k entries is far above
current volume. If a consumer ever needs ack-based retention, move to a
consumer group + XACK + MINID trimming then (no consumer exists yet, so a
group would be speculative).

Deployment: the platform-workspace lifespan starts the sidecar thread
(:func:`start`) exactly once per deployable; gateway/runtime and the opt-in
monolith never start it, so one deployable owns the stream producer. NATS
replaces the sink only per ADR-07 (second consumer).
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from contextlib import nullcontext
from datetime import datetime, timezone
from typing import Any, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.models.outbox import OutboxEvent

logger = logging.getLogger(__name__)

STREAM = "tollma:events"
BATCH_DEFAULT = 100
# Approximate MAXLEN retention: bounds Valkey memory; PG keeps the durable log.
OUTBOX_STREAM_MAXLEN = 100_000


def _fields(row: OutboxEvent) -> dict[str, str]:
    """Stream fields, never None.

    Coercion closes the identified poison vector (a legacy/NULL column would
    make this row's XADD fail on every pass forever). No attempt cap: a cap
    needs durable per-row state, and coercion already makes the row
    publishable, so the cap would add nothing.
    """
    return {
        "event_id": str(row.id),
        "type": str(row.type or ""),
        "aggregate": str(row.aggregate or ""),
        "aggregate_id": str(row.aggregate_id or ""),
        "request_id": str(row.request_id or ""),
        "schema_version": str(
            row.schema_version if row.schema_version is not None else 1),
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
            client.xadd(stream, _fields(row),
                        maxlen=OUTBOX_STREAM_MAXLEN, approximate=True)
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
    stop_event: threading.Event | None = None,
    batch_guard: Callable[[], Any] | None = None,
) -> int:
    """Sidecar loop: poll -> publish until ``stop_after`` batches (None = forever)
    or ``stop_event`` is set. Idles when drained, backs off exponentially (capped
    at ``backoff_seconds``) on empty/error rounds. Never raises.

    ``batch_guard`` is a context manager yielding an acquired bool (production
    passes the Valkey relay lock) so replicas never publish concurrently;
    ``stop_event`` makes the loop shutdown-aware between batches.
    """
    total, rounds, empty_streak = 0, 0, 0
    idle, backoff = max(0.05, idle_seconds), max(0.5, backoff_seconds)

    def _sleep(seconds: float) -> None:
        if stop_event is not None:
            stop_event.wait(seconds)
        else:
            time.sleep(seconds)

    while stop_event is None or not stop_event.is_set():
        try:
            client = client_factory()
        except Exception:
            logger.warning("outbox relay: client build failed, backing off", exc_info=True)
            _sleep(backoff)
            continue
        if client is None:  # Valkey disabled/unreachable: retry with backoff
            _sleep(backoff)
            continue
        try:
            db = session_factory()
        except Exception:
            logger.warning("outbox relay: session build failed, backing off", exc_info=True)
            _sleep(backoff)
            continue
        n = 0
        try:
            guard = batch_guard() if batch_guard is not None else nullcontext(True)
            with guard as acquired:
                if acquired:
                    n = relay_batch(db, client, batch=batch, stream=stream)
        except Exception:
            # Guard acquire/exit (lock transport) must never kill the sidecar
            # for the process lifetime: log and back off like any other error.
            logger.warning("outbox relay: guarded batch failed, backing off",
                           exc_info=True)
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
            empty_streak = 0
            _sleep(idle)
        else:
            empty_streak = min(empty_streak + 1, 6)
            delay = backoff if _client_down(client) else min(
                backoff, idle * (2 ** (empty_streak - 1)))
            _sleep(delay)
    return total


def _client_down(client: Any) -> bool:
    try:
        client.ping()
        return False
    except Exception:
        return True


# --- platform-workspace sidecar ------------------------------------------------
# Single-owner rule: only the platform-workspace deployable starts the relay
# (gateway/runtime never do; the opt-in monolith profile does not either), so
# the stream has one producer. Cross-replica safety is the per-batch Valkey
# lock (crash-recovery dedup with a TTL, not leader election: deploy one active
# replica). Delivery is at-least-once by design: publish-then-mark can replay a
# row after a crash, and consumers dedupe on (request_id, event_id).
#
# Accepted residuals (documented, no code path around them):
# - Shutdown budget: stop() joins at most 10s. A publish still in flight is
#   abandoned with the daemon thread; the row stays unpublished and replays.
# - Lock TTL is not refreshed mid-batch: LOCK_OUTBOX_RELAY (600s) is sized to
#   the worst batch (100 rows x 5s bridge timeout = 500s + overhead), so an
#   expired lock can only overlap a batch that already exceeded its worst
#   case; row claims (FOR UPDATE SKIP LOCKED) keep that duplicate-free and the
#   consumer dedupe absorbs the at-least-once replay.

_start_lock = threading.Lock()
_stop_event = threading.Event()
_thread: threading.Thread | None = None


class BridgeStreamClient:
    """Sync ``xadd``/``ping`` facade over the shared async Valkey client.

    The relay is a sync sidecar thread and this codebase has no sync Valkey
    client: calls ride the existing cache bridge loop instead of opening a
    second connection pool. ``xadd`` returns the stream entry id on success, so
    a ``None`` bridge result raises (a row is never silently marked published).
    """

    def xadd(self, stream: str, fields: dict[str, str], **kwargs: Any) -> Any:
        from tollms.services.cache.client import resolve_client
        from tollms.services.cache.manager import call_sync

        async def _go() -> Any:
            client = await resolve_client()
            if client is None:
                raise ConnectionError("valkey unavailable")
            return await client.xadd(stream, fields, **kwargs)

        result = call_sync(_go(), timeout=5.0)
        if result is None:
            raise ConnectionError("valkey unavailable")
        return result

    def ping(self) -> bool:
        from tollms.services.cache.client import resolve_client
        from tollms.services.cache.manager import call_sync

        async def _go() -> bool:
            client = await resolve_client()
            return bool(client is not None and await client.ping())

        return bool(call_sync(_go(), default=False))


_BRIDGE_CLIENT = BridgeStreamClient()


def _relay_guard() -> Any:
    from tollms.services.cache import constants as cache_ttl
    from tollms.services.cache import keys as cache_keys
    from tollms.services.cache.locks import locked_sync

    return locked_sync(
        cache_keys.LOCK_OUTBOX_RELAY, cache_ttl.LOCK_OUTBOX_RELAY * 1000)


def _relay_loop(idle_seconds: float, backoff_seconds: float) -> None:
    from tollms.db.session import SessionLocal

    try:
        relay_forever(
            SessionLocal, lambda: _BRIDGE_CLIENT,
            idle_seconds=idle_seconds, backoff_seconds=backoff_seconds,
            stop_event=_stop_event, batch_guard=_relay_guard)
    except Exception:  # a sidecar must never take the process down
        logger.exception("outbox relay loop crashed")


def start(*, idle_seconds: float = 1.0, backoff_seconds: float = 5.0) -> None:
    """Start the relay sidecar thread. Idempotent; skipped under pytest."""
    global _thread
    if os.getenv("PYTEST_CURRENT_TEST"):
        return
    with _start_lock:
        if _thread is not None and _thread.is_alive():
            return
        _stop_event.clear()
        _thread = threading.Thread(
            target=_relay_loop, name="outbox-relay", daemon=True,
            args=(idle_seconds, backoff_seconds))
        _thread.start()
    from tollms.services.cache import keys as cache_keys

    logger.info(
        "outbox relay started: stream=%s, poll<=%ss, single-consumer lock=%s",
        STREAM, max(0.05, backoff_seconds), cache_keys.LOCK_OUTBOX_RELAY)


def stop(timeout_s: float = 10.0) -> None:
    """Signal the relay loop and join it (bounded; the daemon thread dies with
    the process if a publish is still in flight - the row stays unpublished and
    replays on the next start)."""
    global _thread
    with _start_lock:
        thread = _thread
    if thread is None:
        return
    _stop_event.set()
    thread.join(timeout_s if timeout_s > 0 else None)
    with _start_lock:
        if not thread.is_alive():
            _thread = None
    if thread.is_alive():
        logger.warning("outbox relay still running after %.0fs shutdown wait", timeout_s)
