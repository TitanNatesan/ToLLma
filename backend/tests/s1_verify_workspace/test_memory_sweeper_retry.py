"""Workspace cell: memory sweeper orphan-point retry (WS-MEM-001 regression).

Defect: the sweeper docstring claimed "mapping rows survive for sweeper
retry", but no pass ever retried drops for already-tombstoned facts —
``sweep_expired_memory`` only processed still-ACTIVE facts, so a Qdrant
outage left orphan vectors (and their mappings) forever. App reads stay
fail-closed via the PG tombstone (recall/list filter ``status == ACTIVE``),
so this is storage hygiene, not a leak — fixed by the orphan drop pass in
``services.memory_expiry.drop_orphan_fact_points``.

* failing store -> facts tombstoned (reads fail closed), mappings survive,
  zero drops;
* a later pass with a working store drops the orphaned points (no new
  expiries needed), facts stay tombstoned, recall stays empty.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from tollms.api.memory import service as memory_service
from tollms.models.embedding_mappings import MemoryFactEmbedding
from tollms.models.embedding_models import EmbeddingModel
from tollms.services.memory_expiry import (
    drop_orphan_fact_points as _drop_orphans,
)


@pytest.fixture()
def model_a(db):
    from tollms.core.config import get_settings

    row = EmbeddingModel(
        model_key=get_settings().embedding_platform_default,
        provider="local", dimensions=8, status="active")
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


class _FailingStore:
    async def delete_points(self, collection, point_ids):
        raise ConnectionError("qdrant down")


class _FakeStore:
    def __init__(self):
        self.dropped: list = []

    async def delete_points(self, collection, point_ids):
        self.dropped.append((collection, list(point_ids)))


def _expired_fact(client, db, user_factory, model_a) -> tuple:
    user = user_factory()
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    r = client.post("/api/v1/memory", json={"scope_type": "user",
                                            "scope_id": user["id"],
                                            "content": "short-lived fact",
                                            "expires_at": past})
    assert r.status_code == 201, r.text
    fid = r.json()["id"]
    mapping = db.scalars(select(MemoryFactEmbedding).where(
        MemoryFactEmbedding.fact_id == uuid.UUID(fid))).one()
    mapping.point_id = uuid.uuid4()  # simulate an indexed vector
    db.commit()
    return fid, user["id"], mapping.point_id


def test_sweeper_retries_orphan_drops_on_later_pass(
        client, db, user_factory, model_a) -> None:
    fid, uid, point_id = _expired_fact(client, db, user_factory, model_a)

    # Qdrant down: tombstone still lands (fail-closed reads), drop fails.
    assert memory_service.sweep_expired_memory(db, store=_FailingStore()) == 1
    assert db.scalars(select(MemoryFactEmbedding).where(
        MemoryFactEmbedding.fact_id == uuid.UUID(fid))).all() != []
    assert client.post("/api/v1/memory/recall-preview",
                       json={"scope_type": "user", "scope_id": uid,
                             "query": "short-lived"}).json()["hits"] == []

    # Orphan mapping (point never dropped) survives for retry...
    orphans = _drop_orphans(db, store=_FailingStore())
    assert orphans == 0

    # ...and a later pass with a live store drops it with no new expiries.
    store = _FakeStore()
    assert memory_service.sweep_expired_memory(db, store=store) == 0
    assert store.dropped == [(f"memory_facts__{model_a.model_key}",
                              [str(point_id)])]
    # Converged: confirmed-dropped mappings are hard-deleted, so a
    # further pass finds nothing left to drop.
    remaining = db.scalars(select(MemoryFactEmbedding).where(
        MemoryFactEmbedding.fact_id == uuid.UUID(fid))).all()
    assert remaining == []
    assert _drop_orphans(
        db, store=store) == 0
    assert store.dropped == [(f"memory_facts__{model_a.model_key}",
                              [str(point_id)])]
