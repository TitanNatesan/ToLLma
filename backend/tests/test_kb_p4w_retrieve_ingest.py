"""P4w KB integration: retrieve-test route, ingest pipeline, purge order.

Isolated run: ``TOLLMS_TEST_DB=tollms_test_p4w VALKEY_DB=15``.
"""

import asyncio
import uuid

import pytest
from sqlalchemy import func, select

from tollms.api.kb import purge, service as kb_service
from tollms.core.exceptions import ServiceUnavailableError
from tollms.models.kb import KbChunk, KbDocument, KbIngestJob
from tollms.models.embedding_mappings import KbChunkEmbedding
from tollms.models.user import PlatformRole, User
from tollms.services.kb.qdrant_store import InMemoryQdrantStore

TEXT = ("Alpha section text about toll bridges. " * 40).strip()


def _promote_admin(db, user_id: str) -> None:
    user = db.get(User, uuid.UUID(user_id))
    assert user is not None
    user.platform_role = PlatformRole.PLATFORM_ADMIN
    db.commit()


def _model(client, db, uid, key="e5-w", dims=4):
    _promote_admin(db, uid)
    r = client.post("/api/v1/embedding-models",
                    json={"model_key": key, "provider": "local",
                          "dimensions": dims, "status": "active"})
    assert r.status_code == 201, r.text
    return r.json()


def _kb(client, model_id, name="kbw"):
    r = client.post("/api/v1/kb",
                    json={"name": name, "embedding_model_id": model_id})
    assert r.status_code == 201, r.text
    return r.json()


def _upload(client, kb_id, content: bytes = TEXT.encode(),
            filename: str = "doc.txt"):
    files = {"file": (filename, content, "text/plain")}
    r = client.post(f"/api/v1/kb/{kb_id}/documents", files=files)
    assert r.status_code == 202, r.text
    return r.json()


def _ingest(db, job_id: str, store) -> dict:
    async def fake_embed(texts: list[str]) -> list[list[float]]:
        return [[1.0, 0.0, 0.0, 0.0] for _ in texts]

    async def fake_query(_q: str) -> list[float]:
        return [1.0, 0.0, 0.0, 0.0]

    job = kb_service.run_ingest_job(
        db, uuid.UUID(job_id), embed=fake_embed, store=store)
    assert job["stage"] == "done", job
    return job


def test_retrieve_test_happy_path(client, db, user_factory, monkeypatch) -> None:
    uid = user_factory()["id"]
    model = _model(client, db, uid)
    kb_id = _kb(client, model["id"])["id"]
    up = _upload(client, kb_id)
    store = InMemoryQdrantStore()
    _ingest(db, up["job_id"], store)

    async def fake_query(_q: str) -> list[float]:
        return [1.0, 0.0, 0.0, 0.0]

    monkeypatch.setattr(kb_service, "_default_qdrant_store", lambda: store)
    monkeypatch.setattr(kb_service, "_default_embed_query",
                        lambda _model: fake_query)
    r = client.post(f"/api/v1/kb/{kb_id}/retrieve-test",
                    json={"query": "alpha bridges", "top_k": 5})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["refs_only"] is False
    assert body["model_key"] == "e5-w"
    assert body["citations"], body
    assert all(c["text"] for c in body["citations"])
    assert "Alpha" in body["citations"][0]["text"]

    # refs-only gate: same passage, no content perm -> ids/scores, no text.
    out = kb_service.retrieve_test(
        db, uuid.UUID(kb_id), uuid.UUID(uid), query="alpha",
        can_view_content=False, store=store, embed_query=fake_query)
    assert out["refs_only"] is True and out["citations"]
    assert all(c["text"] is None for c in out["citations"])

    # unknown client filter keys 422 (never reach Qdrant).
    r = client.post(f"/api/v1/kb/{kb_id}/retrieve-test",
                    json={"query": "alpha", "filters": {"org_id": "u-b"}})
    assert r.status_code == 422, r.text

    # narrowing filter that matches nothing -> 200 with no citations.
    r = client.post(f"/api/v1/kb/{kb_id}/retrieve-test",
                    json={"query": "alpha", "filters": {"section": "nope"}})
    assert r.status_code == 200 and r.json()["citations"] == []


def test_retrieve_test_probe_timeout(client, db, user_factory, monkeypatch) -> None:
    uid = user_factory()["id"]
    model = _model(client, db, uid)
    kb_id = _kb(client, model["id"])["id"]
    up = _upload(client, kb_id)
    store = InMemoryQdrantStore()
    _ingest(db, up["job_id"], store)

    async def slow_query(_q: str) -> list[float]:
        await asyncio.sleep(30)
        return [1.0, 0.0, 0.0, 0.0]

    monkeypatch.setattr(kb_service, "RETRIEVE_PROBE_TIMEOUT_S", 0.05)
    with pytest.raises(ServiceUnavailableError) as exc:
        kb_service.retrieve_test(
            db, uuid.UUID(kb_id), uuid.UUID(uid), query="alpha",
            store=store, embed_query=slow_query)
    assert exc.value.status_code == 503


def test_retrieve_test_cross_tenant_404(client, db, user_factory) -> None:
    uid = user_factory()["id"]
    model = _model(client, db, uid)
    kb_id = _kb(client, model["id"])["id"]
    user_factory(email="stranger@tollma.ai")
    r = client.post(f"/api/v1/kb/{kb_id}/retrieve-test",
                    json={"query": "anything"})
    assert r.status_code == 404, r.text


def test_purge_order_end_to_end(client, db, user_factory) -> None:
    uid = user_factory()["id"]
    model = _model(client, db, uid)
    kb_id = _kb(client, model["id"])["id"]
    up = _upload(client, kb_id)
    _ingest(db, up["job_id"], InMemoryQdrantStore())
    assert db.scalar(select(func.count(KbChunk.id))) > 0
    assert db.scalar(select(func.count(KbChunkEmbedding.id))) > 0

    order: list[str] = []
    purge.register_qdrant_purger(
        lambda ids: (order.append("qdrant"), {"purged": len(ids)})[1])
    purge.register_object_store(
        lambda uri, data, mime: uri, lambda uri: order.append("objects"))
    try:
        r = client.delete(
            f"/api/v1/kb/{kb_id}/documents/{up['document_id']}")
        assert r.status_code == 204, r.text
    finally:
        purge.reset_seams()
    assert order == ["qdrant", "objects"], order
    doc = db.get(KbDocument, uuid.UUID(up["document_id"]))
    assert doc.status == "purged" and doc.storage_deleted_at is not None
    assert db.scalar(select(func.count(KbChunk.id))) == 0
    assert db.scalar(select(func.count(KbChunkEmbedding.id))) == 0
