"""Phase 4 (KB part of roadmap P2): KBs, documents, jobs, embedding migrations.

Isolated runs use TOLLMS_TEST_DB=tollms_test_p4k + VALKEY_DB=13.
"""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from tollms.api.kb import purge, service
from tollms.models.embedding_mappings import KbChunkEmbedding, KbEmbeddingMigration
from tollms.models.kb import KbChunk, KbDocument, KbIngestJob, KnowledgeBase
from tollms.models.user import PlatformRole, User


def _promote_admin(db, user_id: str) -> None:
    user = db.get(User, uuid.UUID(user_id))
    assert user is not None
    user.platform_role = PlatformRole.PLATFORM_ADMIN
    db.commit()


def _model(client, db, uid, key="e5-test", dims=8):
    _promote_admin(db, uid)
    r = client.post("/api/v1/embedding-models",
                    json={"model_key": key, "provider": "local",
                          "dimensions": dims, "status": "active"})
    assert r.status_code == 201, r.text
    return r.json()


def _kb(client, model_id, name="kb1", **kw):
    r = client.post("/api/v1/kb",
                    json={"name": name, "embedding_model_id": model_id, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def _upload(client, kb_id, content=b"hello kb", filename="doc.txt",
            mime="text/plain", **kw):
    files = {"file": (filename, content, mime)}
    return client.post(f"/api/v1/kb/{kb_id}/documents", files=files, **kw)


# --- CRUD + scoping oracle -------------------------------------------------

def test_kb_crud_and_scoping_oracle(client, db, user_factory) -> None:
    uid = user_factory()["id"]
    model = _model(client, db, uid)
    kb = _kb(client, model["id"])
    kb_id = kb["id"]
    assert kb["owner_user_id"] is not None
    assert kb["dual_write_model_id"] is None

    assert client.get(f"/api/v1/kb/{kb_id}").status_code == 200
    r = client.patch(f"/api/v1/kb/{kb_id}",
                     json={"retrieval_config": {"top_k": 5}})
    assert r.status_code == 200 and r.json()["retrieval_config"] == {"top_k": 5}

    r = client.get(f"/api/v1/kb/{kb_id}/retrieval-config")
    assert r.status_code == 200 and r.json()["retrieval_config"] == {"top_k": 5}
    r = client.patch(f"/api/v1/kb/{kb_id}/retrieval-config",
                     json={"retrieval_config": {"top_k": 3}})
    assert r.status_code == 200 and r.json()["retrieval_config"] == {"top_k": 3}

    user_factory(email="other@tollma.ai")  # cross-owner: 404-oracle, never 403
    assert client.get(f"/api/v1/kb/{kb_id}").status_code == 404
    assert client.patch(f"/api/v1/kb/{kb_id}",
                        json={"name": "x"}).status_code == 404
    assert client.delete(
        f"/api/v1/kb/{kb_id}").status_code == 404
    assert client.get("/api/v1/kb").json() == []
    assert _upload(client, kb_id).status_code == 404

    # Fresh owner: delete + name reuse (soft-delete keeps history).
    user_factory(email="owner2@tollma.ai")
    kb2 = _kb(client, model["id"], name="kb1")
    assert client.delete(f"/api/v1/kb/{kb2['id']}").status_code == 204
    assert client.get(f"/api/v1/kb/{kb2['id']}").status_code == 404
    assert _kb(client, model["id"], name="kb1")["name"] == "kb1"


def test_kb_org_scoping(client, db, user_factory) -> None:
    uid = user_factory()["id"]
    model = _model(client, db, uid)
    r = client.post("/api/v1/orgs",
                    json={"name": "KB Org", "description": "t", "industry": "Tech"})
    assert r.status_code == 201, r.text
    org_id = r.json()["id"]
    kb = _kb(client, model["id"], name="org-kb", owner_org_id=org_id)
    assert kb["owner_org_id"] == org_id and kb["owner_user_id"] is None

    user_factory(email="stranger@tollma.ai")
    assert client.get(f"/api/v1/kb/{kb['id']}").status_code == 404
    assert client.get("/api/v1/kb").json() == []


def test_kb_validation(client, db, user_factory) -> None:
    _model(client, db, user_factory()["id"])
    missing = str(uuid.uuid4())
    assert client.get(f"/api/v1/kb/{missing}").status_code == 404
    r = client.post("/api/v1/kb", json={"name": "bad",
                                        "embedding_model_id": str(uuid.uuid4())})
    assert r.status_code == 422, r.text
    r = client.post("/api/v1/kb", json={"name": "bad2",
                                        "embedding_model_id": str(uuid.uuid4()),
                                        "retention_days": 0})
    assert r.status_code == 422, r.text  # pydantic gt=0


# --- documents: versions, duplicates, idempotency --------------------------

def test_document_versioning_and_duplicates(client, db, user_factory) -> None:
    uid = user_factory()["id"]
    model = _model(client, db, uid)
    kb_id = _kb(client, model["id"])["id"]

    r = _upload(client, kb_id, content=b"v1 bytes")
    assert r.status_code == 202, r.text
    first = r.json()
    assert first["version_no"] == 1 and first["status"] == "uploaded"
    n_docs = db.scalar(select(func.count(KbDocument.id)))
    n_jobs = db.scalar(select(func.count(KbIngestJob.id)))

    # Same bytes, same name: duplicate-ingest is a no-op (zero new rows).
    r = _upload(client, kb_id, content=b"v1 bytes")
    assert r.status_code == 202 and r.json()["document_id"] == first["document_id"]
    assert db.scalar(select(func.count(KbDocument.id))) == n_docs
    assert db.scalar(select(func.count(KbIngestJob.id))) == n_jobs

    # New bytes, same filename: version 2.
    r = _upload(client, kb_id, content=b"v2 bytes")
    assert r.json()["version_no"] == 2
    assert r.json()["document_id"] != first["document_id"]

    # Idempotency-Key replay returns the existing job; key reuse w/ new
    # content is a 409.
    key = "fixed-key-1"
    r = _upload(client, kb_id, content=b"keyed", filename="k.txt",
                headers={"Idempotency-Key": key})
    assert r.status_code == 202, r.text
    replay = _upload(client, kb_id, content=b"keyed", filename="k.txt",
                     headers={"Idempotency-Key": key}).json()
    assert replay["job_id"] == r.json()["job_id"]
    assert _upload(client, kb_id, content=b"other", filename="k.txt",
                   headers={"Idempotency-Key": key}).status_code == 409

    # Mime + size guards.
    assert _upload(client, kb_id, content=b"x",
                   filename="evil.exe",
                   mime="application/x-msdownload").status_code == 422
    assert _upload(client, kb_id, content=b"").status_code == 422

    docs = client.get(f"/api/v1/kb/{kb_id}/documents").json()
    assert [d["version_no"] for d in docs] == [1, 2, 1]  # newest first


# --- jobs ------------------------------------------------------------------

def test_job_lifecycle_and_terminal(client, db, user_factory) -> None:
    uid = user_factory()["id"]
    model = _model(client, db, uid)
    kb_id = _kb(client, model["id"])["id"]
    up = _upload(client, kb_id).json()
    job_id = up["job_id"]

    body = client.get(f"/api/v1/kb/jobs/{job_id}").json()
    assert body["stage"] == body["state"] == "queued"
    assert body["attempt"] == 0 and body["last_error"] is None

    for stage, doc_status in (("extract", "extracting"), ("chunk", "chunking"),
                              ("embed", "embedding"), ("index", "embedding")):
        row = service.advance_job(db, uuid.UUID(job_id), stage)
        assert row["stage"] == stage
    assert service.advance_job(db, uuid.UUID(job_id), "done")["stage"] == "done"
    doc = db.get(KbDocument, uuid.UUID(up["document_id"]))
    assert doc.status == "ready"
    with pytest.raises(Exception):
        service.advance_job(db, uuid.UUID(job_id), "extract")
    with pytest.raises(Exception):
        service.advance_job(db, uuid.UUID(job_id), "nope")

    user_factory(email="other@tollma.ai")
    assert client.get(f"/api/v1/kb/jobs/{job_id}").status_code == 404


# --- migrations ------------------------------------------------------------

def _seed_chunks(db, kb_id, n=3):
    doc = db.scalar(select(KbDocument).where(KbDocument.kb_id == kb_id))
    chunks = [KbChunk(doc_id=doc.id, chunk_no=i, chars=f"c{i}",
                      token_count=i + 1) for i in range(n)]
    db.add_all(chunks)
    db.commit()
    for c in chunks:
        db.add(KbChunkEmbedding(chunk_id=c.id,
                               embedding_model_id=doc.kb.embedding_model_id,
                               collection_name="kb_chunks__e5-test",
                               point_id=uuid.uuid4(),
                               indexing_status="indexed"))
    db.commit()
    return chunks


def test_migration_state_machine(client, db, user_factory) -> None:
    uid = user_factory()["id"]
    m1 = _model(client, db, uid, key="m1")
    m2 = _model(client, db, uid, key="m2")
    kb = _kb(client, m1["id"])
    kb_id = kb["id"]
    _upload(client, kb_id)
    _seed_chunks(db, uuid.UUID(kb_id), n=3)

    assert client.get(
        f"/api/v1/kb/{kb_id}/embedding-migration").status_code == 404

    r = client.post(f"/api/v1/kb/{kb_id}/embedding-migration",
                    json={"to_model_id": m1["id"]})
    assert r.status_code == 422  # from == to
    r = client.post(f"/api/v1/kb/{kb_id}/embedding-migration",
                    json={"to_model_id": m2["id"]})
    assert r.status_code == 202, r.text
    mig = r.json()
    assert mig["state"] == "in_progress" and mig["dual_write"] is True
    assert mig["total_chunks"] == 3 and mig["indexed_chunks"] == 0

    # Second start conflicts; cutover before backfill is refused.
    assert client.post(f"/api/v1/kb/{kb_id}/embedding-migration",
                       json={"to_model_id": m2["id"]}).status_code == 409
    assert client.post(
        f"/api/v1/kb/{kb_id}/embedding-migration/cutover").status_code == 422

    row = db.scalar(select(KbEmbeddingMigration))
    row.indexed_chunks = 3
    # Simulate the m2 backfill the ingest agent would have written.
    for chunk in db.scalars(select(KbChunk)):
        db.add(KbChunkEmbedding(chunk_id=chunk.id,
                               embedding_model_id=uuid.UUID(m2["id"]),
                               collection_name="kb_chunks__m2",
                               point_id=uuid.uuid4(),
                               indexing_status="indexed"))
    db.commit()
    r = client.post(f"/api/v1/kb/{kb_id}/embedding-migration/cutover")
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "cut_over"
    assert r.json()["validation"]["count_ok"] is True
    assert client.get(f"/api/v1/kb/{kb_id}").json()["embedding_model_id"] \
        == m2["id"]
    by_model = db.execute(
        select(KbChunkEmbedding.embedding_model_id,
               KbChunkEmbedding.indexing_status)).all()
    assert {(str(m), st) for m, st in by_model} == {
        (m1["id"], "stale"), (m2["id"], "indexed")}, by_model

    r = client.post(f"/api/v1/kb/{kb_id}/embedding-migration/rollback")
    assert r.status_code == 200 and r.json()["state"] == "rolled_back"
    assert client.get(f"/api/v1/kb/{kb_id}").json()["embedding_model_id"] \
        == m1["id"]

    dropped: list[str] = []
    purge.register_collection_dropper(
        lambda name: (dropped.append(name), {"dropped": True})[1])
    try:
        r = client.post(f"/api/v1/kb/{kb_id}/embedding-migration/retire")
        assert r.status_code == 200 and r.json()["state"] == "retired"
    finally:
        purge.reset_seams()
    assert dropped == ["kb_chunks__m2"]  # rolled back: the target is dropped
    remaining = db.scalars(select(KbChunkEmbedding.indexing_status)).all()
    assert remaining == ["indexed"] * 3  # m1 rows live again; m2 stale gone
    # Cross-owner migration reads are 404.
    user_factory(email="other@tollma.ai")
    assert client.get(
        f"/api/v1/kb/{kb_id}/embedding-migration").status_code == 404


# --- deletion: tombstone + purge hooks -------------------------------------

def test_document_delete_purge_path(client, db, user_factory) -> None:
    uid = user_factory()["id"]
    model = _model(client, db, uid)
    kb_id = _kb(client, model["id"])["id"]
    up = _upload(client, kb_id, content=b"bye").json()
    chunks = _seed_chunks(db, uuid.UUID(kb_id), n=2)

    calls: dict = {"points": None, "objects": [], "collections": []}
    purge.register_qdrant_purger(
        lambda ids: (calls.update(points=sorted(ids)),
                     {"purged": len(ids)})[1])
    purge.register_object_store(
        lambda uri, data, mime: uri,
        lambda uri: calls["objects"].append(uri))
    try:
        r = client.delete(f"/api/v1/kb/{kb_id}/documents/{up['document_id']}")
        assert r.status_code == 204, r.text
    finally:
        purge.reset_seams()
    assert len(calls["points"]) == 2
    assert calls["objects"] == [
        db.get(KbDocument, uuid.UUID(up["document_id"])).storage_uri]
    doc = db.get(KbDocument, uuid.UUID(up["document_id"]))
    assert doc.status == "purged" and doc.storage_deleted_at is not None
    assert db.scalar(select(func.count(KbChunk.id))) == 0
    assert db.scalar(select(func.count(KbChunkEmbedding.id))) == 0
    # Idempotent second delete.
    assert client.delete(
        f"/api/v1/kb/{kb_id}/documents/{up['document_id']}").status_code == 204

    # Cross-owner delete is 404 and fires no hooks.
    fired: list = []
    purge.register_qdrant_purger(
        lambda ids: (fired.append(ids), {"purged": 0})[1])
    try:
        user_factory(email="other@tollma.ai")
        assert client.delete(
            f"/api/v1/kb/{kb_id}/documents/{up['document_id']}").status_code \
            == 404
    finally:
        purge.reset_seams()
    assert fired == []


# --- retention ---------------------------------------------------------------

def test_retention_window_honored(client, db, user_factory) -> None:
    uid = user_factory()["id"]
    model = _model(client, db, uid)
    kb = _kb(client, model["id"], retention_days=30)
    up = _upload(client, kb["id"], content=b"aging").json()
    doc = db.get(KbDocument, uuid.UUID(up["document_id"]))
    doc.status = "ready"
    doc.updated_at = datetime.now(timezone.utc) - timedelta(days=31)
    db.commit()
    user = db.get(User, uuid.UUID(uid))
    due = service.due_for_retention(db, uuid.UUID(kb["id"]), user.id)
    assert [d["id"] for d in due] == [doc.id]
    doc.updated_at = datetime.now(timezone.utc)
    db.commit()
    assert service.due_for_retention(db, uuid.UUID(kb["id"]), user.id) == []


def test_version_scoped_delete(client, db, user_factory) -> None:
    uid = user_factory()["id"]
    model = _model(client, db, uid)
    kb_id = _kb(client, model["id"])["id"]
    v1 = _upload(client, kb_id, content=b"one").json()
    v2 = _upload(client, kb_id, content=b"two").json()
    assert (v1["version_no"], v2["version_no"]) == (1, 2)

    r = client.delete(f"/api/v1/kb/{kb_id}/documents/{v2['document_id']}?"
                      "version_no=1")
    assert r.status_code == 204, r.text
    assert db.get(KbDocument, uuid.UUID(v1["document_id"])).status == "purged"
    assert db.get(KbDocument, uuid.UUID(v2["document_id"])).status == "uploaded"


def test_idempotency_key_scoped_per_kb(client, db, user_factory) -> None:
    """H1: one client key in two KB scopes -> two isolated jobs, no leak.

    Same-scope replay still resolves; same-scope content mismatch still 409s.
    """
    uid = user_factory()["id"]
    model = _model(client, db, uid)
    kb_a = _kb(client, model["id"], name="kb-scope-a")["id"]
    kb_b = _kb(client, model["id"], name="kb-scope-b")["id"]
    key = "shared-scope-key-1"
    headers = {"Idempotency-Key": key}

    first = _upload(client, kb_a, content=b"same bytes", filename="k.txt",
                    headers=headers)
    assert first.status_code == 202, first.text
    second = _upload(client, kb_b, content=b"same bytes", filename="k.txt",
                     headers=headers)
    assert second.status_code == 202, second.text
    assert second.json()["job_id"] != first.json()["job_id"]
    assert second.json()["document_id"] != first.json()["document_id"]

    # Job reads stay scoped: each job resolves through its own KB only.
    assert client.get(f"/api/v1/kb/jobs/{first.json()['job_id']}").status_code == 200
    other = _upload(client, kb_b, content=b"same bytes", filename="k.txt",
                    headers=headers).json()
    assert other["job_id"] == second.json()["job_id"]  # own-scope replay

    # Same-scope content mismatch -> 409 (within own scope only).
    assert _upload(client, kb_a, content=b"other bytes", filename="k.txt",
                   headers=headers).status_code == 409
