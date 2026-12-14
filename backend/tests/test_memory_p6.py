"""Phase 6 memory (6.1): scoped vault, correction chain, expiry, consent.

Contracts §8 + ERD §24. Every test is owner-scoped first: cross-scope
reads/recalls 404 or return empty — never leak.
"""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.api.memory import service as memory_service
from tollms.core.exceptions import NotFoundError, ValidationError
from tollms.core.deps import get_db
from apps.platform_app.main import app
from tollms.models.embedding_mappings import MemoryFactEmbedding
from tollms.models.embedding_models import EmbeddingModel
from tollms.models.memory import MemoryFact
from tollms.models.organization import Membership, Organization

MEM = "/api/v1/memory"


@pytest.fixture()
def model_a(db: Session) -> EmbeddingModel:
    from tollms.core.config import get_settings

    row = EmbeddingModel(
        model_key=get_settings().embedding_platform_default,
        provider="local", dimensions=8, status="active")
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


@pytest.fixture()
def client_b(db: Session):
    def _override():
        yield db

    app.dependency_overrides[get_db] = _override
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def _signup(c: TestClient, tag: str) -> dict:
    email = f"p6m-{tag}-{uuid.uuid4().hex[:8]}@tollma.ai"
    r = c.post("/auth/signup", json={"email": email, "password": "Password123",
                                     "age_confirmed": True})
    assert r.status_code == 200, r.text
    token = r.json().get("debug_verification_token")
    if token:
        v = c.get("/auth/verify", params={"token": token})
        assert v.status_code == 200, v.text
        return v.json()["user"]
    return r.json()["user"]


def _mkorg(db: Session, user_id: str) -> Organization:
    org = Organization(name=f"p6m-{uuid.uuid4().hex[:6]}",
                       slug=f"p6m-{uuid.uuid4().hex[:8]}",
                       root_user_id=uuid.UUID(user_id))
    db.add(org)
    db.flush()
    db.add(Membership(org_id=org.id, user_id=uuid.UUID(user_id), is_root=True))
    db.commit()
    db.refresh(org)
    return org


def _mkagent(c: TestClient, name: str = "mem-agent") -> dict:
    r = c.post("/api/v1/agents", json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()


def _publish_version(c: TestClient, agent_id: str,
                     memory_config: dict | None = None) -> dict:
    body: dict = {"model_config": {"mode": "explicit",
                                     "model_id": "mock-model"},
                  "execution_limits": {"max_iterations": 5,
                                       "max_tool_calls": 3,
                                       "max_cost_usd": 1.0,
                                       "max_duration_s": 60},
                  "instructions": "remember things"}
    if memory_config is not None:
        body["memory_config"] = memory_config
    r = c.post(f"/api/v1/agents/{agent_id}/versions", json=body)
    assert r.status_code == 201, r.text
    p = c.post(f"/api/v1/agents/{agent_id}/publish",
               json={"version_no": r.json()["version_no"]})
    assert p.status_code == 200, p.text
    return r.json()


def test_create_list_get_roundtrip(client: TestClient, db: Session,
                                   user_factory, model_a) -> None:
    user = user_factory()
    r = client.post(MEM, json={"scope_type": "user", "scope_id": user["id"],
                               "content": "loves espresso", "importance": 0.8})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["content"] == "loves espresso"
    assert body["status"] == "active" and body["supersedes_id"] is None

    # Cipher at rest, plaintext on the wire for the owner.
    row = db.get(MemoryFact, uuid.UUID(body["id"]))
    assert row is not None and row.content_cipher != "loves espresso"

    # Initial embed queued for the resolved space.
    maps = db.scalars(select(MemoryFactEmbedding).where(
        MemoryFactEmbedding.fact_id == row.id)).all()
    assert len(maps) == 1
    assert maps[0].collection_name == f"memory_facts__{model_a.model_key}"
    assert maps[0].indexing_status == "queued"

    lst = client.get(MEM, params={"scope_type": "user",
                                  "scope_id": user["id"]})
    assert lst.status_code == 200, lst.text
    assert [f["id"] for f in lst.json()] == [body["id"]]
    assert client.get(f"{MEM}/{body['id']}").status_code == 200


def test_scope_isolation_no_cross_scope_recall(
    client: TestClient, client_b: TestClient, db: Session,
    user_factory, model_a,
) -> None:
    alice = user_factory()
    bob = _signup(client_b, "bob")
    r = client.post(MEM, json={"scope_type": "user", "scope_id": alice["id"],
                               "content": "alice secret hobby"})
    assert r.status_code == 201, r.text
    fid = r.json()["id"]

    # Bob reads nothing of Alice's scope: 404 on get, empty list, empty recall.
    assert client_b.get(f"{MEM}/{fid}").status_code == 404
    lst = client_b.get(MEM, params={"scope_type": "user",
                                    "scope_id": alice["id"]})
    assert lst.status_code == 404
    rec = client_b.post(f"{MEM}/recall-preview",
                        json={"scope_type": "user", "scope_id": alice["id"],
                              "query": "hobby"})
    assert rec.status_code == 404
    # Bob's own recall never surfaces Alice's fact either.
    own = client_b.post(f"{MEM}/recall-preview",
                        json={"scope_type": "user", "scope_id": bob["id"],
                              "query": "hobby"})
    assert own.status_code == 200 and own.json()["hits"] == []


def test_org_scope_member_ok_stranger_404(
    client: TestClient, client_b: TestClient, db: Session,
    user_factory, model_a,
) -> None:
    user = user_factory()
    _signup(client_b, "stranger")
    org = _mkorg(db, user["id"])
    r = client.post(MEM, json={"scope_type": "org",
                               "scope_id": str(org.id),
                               "content": "org launch date"})
    assert r.status_code == 201, r.text
    fid = r.json()["id"]
    assert client_b.get(f"{MEM}/{fid}").status_code == 404
    rec = client.post(f"{MEM}/recall-preview",
                      json={"scope_type": "org", "scope_id": str(org.id),
                            "query": "launch"})
    assert rec.status_code == 200 and len(rec.json()["hits"]) == 1


def test_agent_scope_recall_stays_in_scope(
    client: TestClient, client_b: TestClient, db: Session,
    user_factory, model_a,
) -> None:
    user = user_factory()
    _signup(client_b, "outsider")
    agent = _mkagent(client)
    _publish_version(client, agent["id"])
    r = client.post(MEM, json={"scope_type": "agent",
                               "scope_id": agent["id"],
                               "content": "agent runbook note",
                               "agent_id": agent["id"]})
    assert r.status_code == 201, r.text
    assert r.json()["agent_id"] == agent["id"]

    # Outsider (no grant) gets the oracle; owner recalls via agent scope…
    assert client_b.get(f"{MEM}/{r.json()['id']}").status_code == 404
    hit = client.post(f"{MEM}/recall-preview",
                      json={"scope_type": "agent",
                            "scope_id": agent["id"], "query": "runbook"})
    assert hit.status_code == 200 and len(hit.json()["hits"]) == 1
    # …but never via personal scope (agent_id is provenance, not scope).
    personal = client.post(
        f"{MEM}/recall-preview",
        json={"scope_type": "user", "scope_id": user["id"],
              "query": "runbook"})
    assert personal.status_code == 200 and personal.json()["hits"] == []


def test_correction_chain(client: TestClient, user_factory, model_a) -> None:
    user = user_factory()
    r = client.post(MEM, json={"scope_type": "user", "scope_id": user["id"],
                               "content": "lives in Berlin"})
    fid = r.json()["id"]
    c = client.post(f"{MEM}/{fid}/correct",
                    json={"content": "lives in Lisbon"})
    assert c.status_code == 201, c.text
    new = c.json()
    assert new["supersedes_id"] == fid and new["content"] == "lives in Lisbon"

    old = client.get(f"{MEM}/{fid}").json()
    assert old["status"] == "corrected"
    assert old["content"] == "lives in Berlin"  # history preserved

    # Stale corrector loses: only the head is correctable.
    assert client.post(f"{MEM}/{fid}/correct",
                       json={"content": "lives in Rome"}).status_code == 422
    # Recall serves the head, not the corrected row.
    hits = client.post(f"{MEM}/recall-preview",
                       json={"scope_type": "user", "scope_id": user["id"],
                             "query": "lives"}).json()["hits"]
    assert [h["fact_id"] for h in hits] == [new["id"]]


def test_expiry_sweeper_hook(client: TestClient, db: Session,
                             user_factory, model_a) -> None:
    user = user_factory()
    past = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    r = client.post(MEM, json={"scope_type": "user", "scope_id": user["id"],
                               "content": "short-lived note",
                               "expires_at": past})
    assert r.status_code == 201, r.text
    fid = r.json()["id"]
    # Expired facts never surface in recall even before the sweep runs.
    assert client.post(f"{MEM}/recall-preview",
                       json={"scope_type": "user", "scope_id": user["id"],
                             "query": "short-lived"}).json()["hits"] == []
    assert memory_service.sweep_expired_memory(db) == 1
    assert memory_service.sweep_expired_memory(db) == 0  # idempotent
    assert client.get(f"{MEM}/{fid}").status_code == 404


def test_consent_gate(client: TestClient, user_factory, model_a) -> None:
    user = user_factory()
    base = {"scope_type": "user", "scope_id": user["id"],
            "content": "medical note", "sensitive": True}
    assert client.post(MEM, json=base).status_code == 422
    r = client.post(MEM, json={**base, "consent": True})
    assert r.status_code == 201, r.text
    assert r.json()["provenance"]["consent"] is True

    q = {"scope_type": "user", "scope_id": user["id"], "query": "medical"}
    assert client.post(f"{MEM}/recall-preview", json=q).json()["hits"] == []
    gated = client.post(f"{MEM}/recall-preview",
                        json={**q, "include_sensitive": True}).json()["hits"]
    assert gated == []  # flag without re-affirmed consent still hides
    open_ = client.post(
        f"{MEM}/recall-preview",
        json={**q, "include_sensitive": True, "consent": True}).json()
    assert len(open_["hits"]) == 1


def test_attribution_and_per_scope_model_pin(
    client: TestClient, db: Session, user_factory, model_a,
) -> None:
    _user = user_factory()
    model_b = EmbeddingModel(model_key="p6-embed-b", provider="local",
                             dimensions=8, status="active")
    db.add(model_b)
    db.commit()
    db.refresh(model_b)

    agent = _mkagent(client)
    _publish_version(client, agent["id"],
                     memory_config={"embedding_model_id": str(model_b.id)})
    r = client.post(MEM, json={"scope_type": "agent",
                               "scope_id": agent["id"],
                               "content": "pinned space fact",
                               "agent_id": agent["id"]})
    assert r.status_code == 201, r.text
    maps = db.scalars(select(MemoryFactEmbedding).where(
        MemoryFactEmbedding.fact_id == uuid.UUID(r.json()["id"]))).all()
    assert len(maps) == 1
    assert maps[0].embedding_model_id == model_b.id
    assert maps[0].collection_name == "memory_facts__p6-embed-b"


def test_reembed_and_rollback(client: TestClient, db: Session,
                              user_factory, model_a) -> None:
    user = user_factory()
    model_b = EmbeddingModel(model_key="p6-embed-c", provider="local",
                             dimensions=8, status="active")
    db.add(model_b)
    db.commit()
    db.refresh(model_b)
    r = client.post(MEM, json={"scope_type": "user", "scope_id": user["id"],
                               "content": "migrating fact"})
    fid = uuid.UUID(r.json()["id"])

    moved = memory_service.reembed_fact(db, fid, uuid.UUID(user["id"]),
                                        model_b.id)
    assert moved["collection_name"] == "memory_facts__p6-embed-c"
    rows = db.scalars(select(MemoryFactEmbedding).where(
        MemoryFactEmbedding.fact_id == fid)).all()
    assert {m.collection_name for m in rows} == {
        f"memory_facts__{model_a.model_key}", "memory_facts__p6-embed-c"}

    out = memory_service.rollback_fact(db, fid, uuid.UUID(user["id"]),
                                       model_b.id)
    assert out["stale_rows"] >= 1
    db.refresh(rows[1])
    assert rows[1].indexing_status == "stale"
    with pytest.raises(NotFoundError):
        memory_service.rollback_fact(db, fid, uuid.UUID(user["id"]),
                                     model_b.id)


def test_correct_sensitive_requires_fresh_consent(
    client: TestClient, user_factory, model_a) -> None:
    user = user_factory()
    r = client.post(MEM, json={"scope_type": "user",
                               "scope_id": user["id"],
                               "content": "sensitive note",
                               "sensitive": True, "consent": True})
    assert r.status_code == 201, r.text
    fid = r.json()["id"]
    # No silent sensitive-head minting: fresh consent required.
    assert client.post(f"{MEM}/{fid}/correct",
                       json={"content": "edited"}).status_code == 422
    ok = client.post(f"{MEM}/{fid}/correct",
                     json={"content": "edited", "consent": True})
    assert ok.status_code == 201, ok.text
    assert ok.json()["provenance"]["sensitive"] is True


def test_list_rejects_deleted_status(client: TestClient, user_factory,
                                     model_a) -> None:
    user = user_factory()
    r = client.get(MEM, params={"scope_type": "user",
                                "scope_id": user["id"], "status": "deleted"})
    assert r.status_code == 422  # tombstones undiscoverable by design


def test_reembed_refuses_non_text_model(client: TestClient, db: Session,
                                        user_factory, model_a) -> None:
    user = user_factory()
    img = EmbeddingModel(model_key="p6-img-only", provider="local",
                         dimensions=8, status="active",
                         modalities=["image"])
    db.add(img)
    db.commit()
    db.refresh(img)
    r = client.post(MEM, json={"scope_type": "user",
                               "scope_id": user["id"],
                               "content": "text fact"})
    assert r.status_code == 201, r.text
    with pytest.raises(ValidationError):
        memory_service.reembed_fact(db, uuid.UUID(r.json()["id"]),
                                    uuid.UUID(user["id"]), img.id)
