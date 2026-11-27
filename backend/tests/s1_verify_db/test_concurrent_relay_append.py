"""DB verification: concurrent ledger-append races the outbox relay.

Proves no loss / no dupes when appends and relay run at the same time:
N threads append distinct api_request_logs rows while a relay thread drains
to a fake stream; final drain must publish exactly N rows, stream holds N
unique event_ids, nothing stays unpublished.
"""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import fakeredis
from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from tollms.api.request_logs.internal import ledger_append
from tollms.models.outbox import OutboxEvent
from tollms.services.outbox.relay import STREAM, relay_batch


def test_concurrent_relay_plus_ledger_append_no_loss_no_dupes(db):
    n = 20
    rids = [f"verify-relay-{uuid.uuid4().hex[:8]}-{i}" for i in range(n)]
    maker = sessionmaker(bind=db.get_bind())
    client = fakeredis.FakeRedis(decode_responses=True)
    stop = threading.Event()
    relayed = {"total": 0}

    def _relay_loop():
        sess = maker()
        try:
            while not stop.is_set():
                relayed["total"] += relay_batch(sess, client)
        finally:
            sess.close()

    def _append(rid: str):
        sess = maker()
        try:
            ledger_append(sess, target="api_request_logs", request_id=rid, row={})
        finally:
            sess.close()

    relay_thread = threading.Thread(target=_relay_loop)
    relay_thread.start()
    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(_append, rids))
    finally:
        stop.set()
        relay_thread.join()

    # Final drain: rows appended after the last poll must still publish.
    tail = maker()
    try:
        relayed["total"] += relay_batch(tail, client)
        remaining = tail.scalar(
            select(func.count())
            .select_from(OutboxEvent)
            .where(OutboxEvent.published_at.is_(None))
        )
        total_rows = tail.scalar(select(func.count()).select_from(OutboxEvent))
    finally:
        tail.close()

    assert remaining == 0
    assert total_rows == n  # no loss, no dupes
    assert relayed["total"] == n
    assert client.xlen(STREAM) == n
    seen = [
        fields["event_id"]
        for _, entries in client.xread({STREAM: "0"})
        for _, fields in entries
    ]
    assert len(set(seen)) == n
