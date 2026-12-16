"""DB verification: concurrent ledger-append races (relay deleted Phase 4/5).

Proves no loss / no dupes when many threads append distinct api_request_logs
rows through canonical finalize while duplicates race the same request_ids:
exactly N ledger rows, N unique usage_ledger rows, one usage.recorded
outbox event per request, everything durable.
"""

from __future__ import annotations

import importlib.util
import uuid
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import func, select
from sqlalchemy.orm import sessionmaker

from tollms.api.request_logs.internal import ledger_append
from tollms.models.accounting import UsageLedger
from tollms.models.api_key import ApiRequestLog
from tollms.models.outbox import OutboxEvent


def test_concurrent_ledger_append_no_loss_no_dupes(db):
    assert importlib.util.find_spec("tollms.services.outbox.relay") is None
    n = 20
    rids = [f"verify-conc-{uuid.uuid4().hex[:8]}-{i}" for i in range(n)]
    maker = sessionmaker(bind=db.get_bind())

    def _append(rid: str):
        sess = maker()
        try:
            return ledger_append(sess, target="api_request_logs", request_id=rid, row={})
        finally:
            sess.close()

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(_append, rids + rids[:5]))  # 5 racing duplicates

    sess = maker()
    try:
        api_rows = sess.scalar(select(func.count()).select_from(ApiRequestLog)
                               .where(ApiRequestLog.request_id.in_(rids)))
        ledger_rows = sess.scalar(select(func.count()).select_from(UsageLedger)
                                  .where(UsageLedger.request_id.in_(rids)))
        events = sess.scalar(select(func.count()).select_from(OutboxEvent)
                             .where(OutboxEvent.request_id.in_(rids),
                                    OutboxEvent.type == "usage.recorded"))
    finally:
        sess.close()
    assert api_rows == n  # no loss, projections deduped by request_id
    assert ledger_rows == n  # canonical rows unique per request_id
    assert events == n  # one money event per request despite racing replays
    assert sum(1 for deduped, _ in results if deduped) == 5
