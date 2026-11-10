"""Phase 3 (3.1/3.6/3.7): prompts lifecycle, embedding registry, space mappings.

Isolated runs use TOLLMS_TEST_DB=tollms_test_p3p + VALKEY_DB=13.
"""

import uuid

import pytest
from sqlalchemy import select

from tests.conftest import seed_kb_chunk_id, seed_memory_fact_id

from tollms.models.embedding_mappings import (
    KbChunkEmbedding,
    MemoryFactEmbedding,
)
from tollms.models.embedding_models import EmbeddingModel
from tollms.models.prompt_logging import PromptLog


def _template(client, name="summarize", **kw):
    r = client.post("/api/v1/prompts", json={"name": name, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def _version(client, tid, user_template="Summarize: {{ticket}}", **kw):
    r = client.post(f"/api/v1/prompts/{tid}/versions",
                    json={"user_template": user_template, **kw})
    return r


def _publish(client, tid, version_no):
    r = client.post(f"/api/v1/prompts/{tid}/publish", json={"version_no": version_no})
    assert r.status_code == 200, r.text
    return r.json()


# --- 3.1 lifecycle -------------------------------------------------------

def test_template_crud_lifecycle(client, user_factory) -> None:
    user_factory()
    body = _template(client)
    assert body["current_version_id"] is None
    assert body["current_version_no"] is None
    assert body["version_count"] == 0

    r = client.get(f"/api/v1/prompts/{body['id']}")
    assert r.status_code == 200, r.text

    r = client.patch(f"/api/v1/prompts/{body['id']}", json={"description": "d"})
    assert r.status_code == 200 and r.json()["description"] == "d"

    r = client.delete(f"/api/v1/prompts/{body['id']}")
    assert r.status_code == 204, r.text
    assert client.get(f"/api/v1/prompts/{body['id']}").status_code == 404

    # Soft-deleted names are reusable in the same scope.
    assert _template(client)["name"] == "summarize"


def test_version_lifecycle_publish_rollback_archive(client, user_factory) -> None:
    user_factory()
    tid = _template(client)["id"]

    assert _version(client, tid).status_code == 201
    assert _version(client, tid).status_code == 409  # one open draft

    t = _publish(client, tid, 1)
    assert t["current_version_no"] == 1

    assert _version(client, tid, user_template="Other: {{ticket}}").status_code == 201
    t = _publish(client, tid, 2)
    assert t["current_version_no"] == 2

    r = client.post(f"/api/v1/prompts/{tid}/rollback", json={"version_no": 1})
    assert r.status_code == 200 and r.json()["current_version_no"] == 1

    # Rollback to a draft is rejected; archive is terminal.
    r = client.post(f"/api/v1/prompts/{tid}/publish", json={"version_no": 2})
    assert r.status_code == 200  # re-publish = pointer move
    r = client.post(f"/api/v1/prompts/{tid}/archive", json={"version_no": 2})
    assert r.status_code == 200 and r.json()["status"] == "archived"
    r = client.post(f"/api/v1/prompts/{tid}/publish", json={"version_no": 2})
    assert r.status_code == 422, r.text
    # Archiving the current pointer clears it back to draft-only.
    r = client.post(f"/api/v1/prompts/{tid}/archive", json={"version_no": 1})
    assert r.status_code == 200, r.text
    assert client.get(f"/api/v1/prompts/{tid}").json()["current_version_id"] is None


def test_version_immutability_and_conflicts(client, user_factory) -> None:
    user_factory()
    tid = _template(client)["id"]
    assert _version(client, tid).status_code == 201
    _publish(client, tid, 1)

    # Same content as v1 is a dupe once the draft slot is free.
    r = _version(client, tid, user_template="Other: {{x}}")
    assert r.status_code == 201, r.text
    assert _version(client, tid, user_template="Summarize: {{ticket}}").status_code == 409

    # No edit/delete surface for versions; unknown versions 404.
    assert client.put(f"/api/v1/prompts/{tid}/versions/1").status_code == 405
    assert client.delete(f"/api/v1/prompts/{tid}/versions/1").status_code == 405
    assert client.get(f"/api/v1/prompts/{tid}/versions/99").status_code == 404
    assert client.post(f"/api/v1/prompts/{tid}/publish",
                       json={"version_no": 99}).status_code == 404

    # Rename is blocked after the first publish.
    r = client.patch(f"/api/v1/prompts/{tid}", json={"name": "renamed"})
    assert r.status_code == 422, r.text


def test_version_retrieval_order_and_cross_owner(client, user_factory) -> None:
    user_factory()
    tid = _template(client)["id"]
    _version(client, tid)
    _publish(client, tid, 1)
    _version(client, tid, user_template="B: {{ticket}}")
    _publish(client, tid, 2)

    r = client.get(f"/api/v1/prompts/{tid}/versions")
    assert r.status_code == 200, r.text
    assert [v["version_no"] for v in r.json()] == [2, 1]

    r = client.get(f"/api/v1/prompts/{tid}/versions/1")
    assert r.status_code == 200 and r.json()["status"] == "published"

    user_factory(email="other@tollma.ai")
    assert client.get(f"/api/v1/prompts/{tid}").status_code == 404
    assert client.post(f"/api/v1/prompts/{tid}/publish",
                       json={"version_no": 1}).status_code == 404


# --- 3.1 render ----------------------------------------------------------

def test_render_pointer_and_missing(client, user_factory) -> None:
    user_factory()
    tid = _template(client)["id"]
    _version(client, tid, system_text="You are concise.")
    _publish(client, tid, 1)

    r = client.post(f"/api/v1/prompts/{tid}/render",
                    json={"variables": {"ticket": "VIP outage"}})
    assert r.status_code == 200, r.text
    assert r.json() == {"system_text": "You are concise.",
                        "user_text": "Summarize: VIP outage", "missing": []}

    # No schema: missing vars are reported, placeholders preserved.
    r = client.post(f"/api/v1/prompts/{tid}/render", json={"variables": {}})
    assert r.status_code == 200, r.text
    assert r.json()["missing"] == ["ticket"]
    assert "{{ticket}}" in r.json()["user_text"]

    # Schema-required vars are enforced.
    tid2 = _template(client, name="strict",
                     variable_schema={"required": ["ticket"]})["id"]
    _version(client, tid2)
    _publish(client, tid2, 1)
    r = client.post(f"/api/v1/prompts/{tid2}/render", json={"variables": {}})
    assert r.status_code == 422, r.text


# --- 3.1 gateway-billed test/compare -------------------------------------

class _FakeAdapter:
    def __init__(self, *args, **kwargs) -> None:
        pass

    async def chat(self, messages, tools=None, tool_choice=None):
        from tollms.services.gateway.adapters.base import ChatResult

        return ChatResult(text="Hello", prompt_tokens=8, completion_tokens=5,
                          total_tokens=13)


@pytest.fixture()
def _fake_provider(monkeypatch):
    from tollms.api.gateway import service as gateway_service

    def _factory(*args, **kwargs):
        return _FakeAdapter()

    monkeypatch.setattr(gateway_service, "build_adapter", _factory)


def test_prompt_test_and_compare_billed(
    client, db, user_factory, provider_factory, model_factory,
    _fake_provider, monkeypatch,
) -> None:
    from tollms.services.prompt_logging import queue as promptlog_queue

    # Synchronous capture: the lifespan worker persists via the dev DB.
    monkeypatch.setattr(promptlog_queue, "running", lambda: False)
    user_factory()
    provider = provider_factory()
    model = model_factory(provider["id"])
    tid = _template(client)["id"]
    _version(client, tid)
    _publish(client, tid, 1)
    _version(client, tid, user_template="Short: {{ticket}}")
    _publish(client, tid, 2)

    # Prompt-log capture needs an enabled personal setting (same as chat).
    r = client.put("/api/v1/prompt-logs/settings",
                   json={"enabled": True, "mode": "global",
                         "capture_input": True, "capture_output": True})
    assert r.status_code == 200, r.text

    payload = {"variables": {"ticket": "outage"}, "model_id": model["id"]}
    r = client.post(f"/api/v1/prompts/{tid}/test", json=payload)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["output"] == "Hello"
    assert body["tokens"] == {"in": 8, "out": 5}
    assert body["cost_usd"] == pytest.approx(8 * 2.5 / 1e6 + 5 * 10 / 1e6)
    assert body["trace_id"]

    # Default model path (no model_id) resolves the first eligible model.
    r = client.post(f"/api/v1/prompts/{tid}/test",
                    json={"variables": {"ticket": "outage"}})
    assert r.status_code == 200, r.text

    r = client.post(f"/api/v1/prompts/{tid}/compare",
                    json={"a_version_no": 1, "b_version_no": 2, **payload})
    assert r.status_code == 200, r.text
    assert set(r.json()) == {"a", "b"}
    assert r.json()["a"]["output"] == "Hello"

    # Gateway billing path: prompt-log capture ran for the test call.
    assert body["prompt_log_id"] is not None
    row = db.scalar(select(PromptLog).where(PromptLog.request_id == body["trace_id"]))
    assert row is not None and row.model_id == uuid.UUID(model["id"])


# --- 3.6 registry ---------------------------------------------------------

def _promote_admin(db, user_id: str) -> None:
    from tollms.models.user import PlatformRole, User

    user = db.get(User, uuid.UUID(user_id))
    assert user is not None
    user.platform_role = PlatformRole.PLATFORM_ADMIN
    db.commit()


def test_registry_crud_and_validation(client, db, user_factory) -> None:
    _promote_admin(db, user_factory()["id"])
    base = {"model_key": "e5-large-v2", "provider": "local",
            "dimensions": 1024, "modalities": ["text"], "status": "active"}

    r = client.post("/api/v1/embedding-models", json=base)
    assert r.status_code == 201, r.text
    row_id = r.json()["id"]
    assert r.json()["is_active"] is True

    assert client.post("/api/v1/embedding-models", json=base).status_code == 409
    bad = dict(base, model_key="bad", metric="manhattan")
    assert client.post("/api/v1/embedding-models", json=bad).status_code == 422

    # Active status requires verified dimensions.
    from tollms.core.config import get_settings
    default_key = get_settings().embedding_platform_default
    unverified = dict(base, model_key=default_key,
                      dimensions=None, status="active")
    assert client.post("/api/v1/embedding-models", json=unverified).status_code == 422
    unverified["status"] = "disabled"
    r = client.post("/api/v1/embedding-models", json=unverified)
    assert r.status_code == 201, r.text
    assert client.patch(f"/api/v1/embedding-models/{r.json()['id']}",
                        json={"status": "active"}).status_code == 422

    # Platform default resolves by config key.
    r = client.get("/api/v1/embedding-models/default")
    assert r.status_code == 200 and r.json()["model_key"] == default_key

    r = client.get("/api/v1/embedding-models")
    assert r.status_code == 200 and len(r.json()) == 2

    assert client.delete(f"/api/v1/embedding-models/{row_id}").status_code == 204
    assert client.get(f"/api/v1/embedding-models/{row_id}").status_code == 404


def test_registry_delete_blocked_by_mappings(client, db, user_factory) -> None:
    from tollms.services.embedding_mappings import mapping as mapping_helpers

    _promote_admin(db, user_factory()["id"])
    r = client.post("/api/v1/embedding-models",
                    json={"model_key": "m1", "provider": "local", "dimensions": 8,
                          "status": "active"})
    assert r.status_code == 201, r.text
    model_id = uuid.UUID(r.json()["id"])
    mapping_helpers.queue_mapping(
        db, KbChunkEmbedding, ref_id=seed_kb_chunk_id(db, model_id),
        model_id=model_id, collection_name="kb_chunks__m1")
    db.commit()
    assert client.delete(
        f"/api/v1/embedding-models/{model_id}").status_code == 409


# --- 3.7 mapping helpers ---------------------------------------------------

def test_mapping_unique_per_space_and_stale(db) -> None:
    from tollms.core.exceptions import ConflictError, NotFoundError
    from tollms.services.embedding_mappings import mapping as mapping_helpers

    db.add(EmbeddingModel(model_key="k1", provider="local", dimensions=4))
    db.add(EmbeddingModel(model_key="k2", provider="local", dimensions=4))
    db.commit()
    m1 = db.scalar(select(EmbeddingModel).where(EmbeddingModel.model_key == "k1"))
    m2 = db.scalar(select(EmbeddingModel).where(EmbeddingModel.model_key == "k2"))

    assert mapping_helpers.collection_name_for("k1") == "kb_chunks__k1"
    assert (mapping_helpers.collection_name_for("k1", "memory_facts")
            == "memory_facts__k1")
    with pytest.raises(Exception):
        mapping_helpers.collection_name_for("nope!", "bogus-kind")

    chunk = seed_kb_chunk_id(db, m1.id)
    row = mapping_helpers.queue_mapping(
        db, KbChunkEmbedding, ref_id=chunk, model_id=m1.id,
        collection_name="kb_chunks__k1")
    assert row.indexing_status == "queued"
    with pytest.raises(ConflictError):
        mapping_helpers.queue_mapping(
            db, KbChunkEmbedding, ref_id=chunk, model_id=m1.id,
            collection_name="kb_chunks__k1")
    # Same chunk under another model is a different space (allowed).
    mapping_helpers.queue_mapping(
        db, KbChunkEmbedding, ref_id=chunk, model_id=m2.id,
        collection_name="kb_chunks__k2")
    # Facts live in their own table (allowed), with their own UQ.
    fact = seed_memory_fact_id(db)
    mapping_helpers.queue_mapping(
        db, MemoryFactEmbedding, ref_id=fact, model_id=m1.id,
        collection_name="memory_facts__k1")
    with pytest.raises(ConflictError):
        mapping_helpers.queue_mapping(
            db, MemoryFactEmbedding, ref_id=fact, model_id=m1.id,
            collection_name="memory_facts__k1")
    with pytest.raises(NotFoundError):
        mapping_helpers.get_mapping(
            db, KbChunkEmbedding, ref_id=uuid.uuid4(), model_id=m1.id)

    mapping_helpers.mark_indexed(db, row)
    assert mapping_helpers.mark_stale_for_model(db, KbChunkEmbedding, m1.id) == 1
    assert (mapping_helpers.get_mapping(
        db, KbChunkEmbedding, ref_id=chunk, model_id=m1.id).indexing_status
        == "stale")
    db.rollback()


# --- Stage 8 H1: prompt write gate (editor seam, 404-oracle) ----------------

def _org_client(tag: str):
    from fastapi.testclient import TestClient

    from tollms.main import app

    c = TestClient(app)
    email = f"s8h1-{tag}-{uuid.uuid4().hex[:8]}@tollma.ai"
    r = c.post("/auth/signup", json={"email": email, "password": "Password123",
                                     "age_confirmed": True})
    assert r.status_code == 200, r.text
    token = r.json().get("debug_verification_token")
    if token:
        assert c.get("/auth/verify", params={"token": token}).status_code == 200
    return c


def test_prompt_write_gate_personal_cross_owner_404(client, user_factory) -> None:
    """Personal prompt writes are owner-only; strangers get the oracle."""
    user_factory()
    stranger = _org_client("stranger")
    tid = _template(client)["id"]
    assert _version(client, tid).status_code == 201
    assert stranger.post(f"/api/v1/prompts/{tid}/versions",
                         json={"user_template": "Hi"}).status_code == 404
    assert stranger.post(f"/api/v1/prompts/{tid}/publish",
                         json={"version_no": 1}).status_code == 404
    assert stranger.patch(f"/api/v1/prompts/{tid}",
                          json={"description": "x"}).status_code == 404
    assert stranger.delete(f"/api/v1/prompts/{tid}").status_code == 404
    # Reads are untouched for the owner.
    assert client.get(f"/api/v1/prompts/{tid}").status_code == 200


def test_prompt_org_write_gate_member_ok_stranger_404(client, db, user_factory) -> None:
    """Org prompt writes: ACTIVE members pass, strangers 404; reads stay open."""
    from tollms.models.organization import Invitation

    user_factory()
    owner = client
    org = owner.post("/api/v1/orgs", json={"name": "Prompt Org"}).json()
    oid = org["id"]
    tid = _template(owner, name="org-tpl", owner_org_id=oid)["id"]
    assert _version(owner, tid, user_template="Owner draft {{x}}").status_code == 201

    stranger = _org_client("outsider")
    assert stranger.post(f"/api/v1/prompts/{tid}/versions",
                         json={"user_template": "Hi"}).status_code == 404
    assert stranger.post(f"/api/v1/prompts/{tid}/publish",
                         json={"version_no": 1}).status_code == 404
    assert stranger.post(f"/api/v1/prompts/{tid}/rollback",
                         json={"version_no": 1}).status_code == 404
    assert stranger.post(f"/api/v1/prompts/{tid}/archive",
                         json={"version_no": 1}).status_code == 404
    assert stranger.get(f"/api/v1/prompts/{tid}").status_code == 404

    member = _org_client("member")
    mem_email = member.get("/auth/me").json()["email"]
    inv = owner.post(f"/api/v1/orgs/{oid}/invitations",
                     json={"email": mem_email, "set_ids": []})
    assert inv.status_code == 201, inv.text
    inv_row = db.get(Invitation, uuid.UUID(inv.json()["id"]))
    acc = member.post(
        f"/api/v1/orgs/invitations/by-token/{inv_row.token}/accept")
    assert acc.status_code == 200, acc.text

    # Member reads + writes pass.
    assert member.get(f"/api/v1/prompts/{tid}").status_code == 200
    r = member.post(f"/api/v1/prompts/{tid}/publish", json={"version_no": 1})
    assert r.status_code == 200, r.text
    assert _version(member, tid).status_code == 201
    r = member.post(f"/api/v1/prompts/{tid}/publish", json={"version_no": 2})
    assert r.status_code == 200, r.text


def test_prompt_bind_requires_agent_editor(client, user_factory) -> None:
    """Viewers who can see the agent still cannot bind prompts to its slots."""
    from fastapi.testclient import TestClient

    user_factory()
    me = client.get("/auth/me").json()
    stranger = _org_client("viewer")

    aid = client.post("/api/v1/agents", json={"name": "bound"}).json()["id"]
    aver = client.post(
        f"/api/v1/agents/{aid}/versions",
        json={"instructions": "Be helpful.",
              "model_config": {"mode": "explicit", "model_id": "m"},
              "execution_limits": {"max_iterations": 1, "max_tool_calls": 1,
                                   "max_cost_usd": 1.0, "max_duration_s": 5}}).json()
    tid = _template(stranger, name="vprompt")["id"]
    assert _version(stranger, tid).status_code == 201
    stranger.post(f"/api/v1/prompts/{tid}/publish", json={"version_no": 1})
    v1_id = stranger.get(f"/api/v1/prompts/{tid}/versions").json()[0]["id"]

    stranger_me = stranger.get("/auth/me").json()
    g = client.post(f"/api/v1/agents/{aid}/grants",
                    json={"grantee_user_id": stranger_me["id"], "role": "viewer"})
    assert g.status_code == 201, g.text

    # Viewer sees the agent version but cannot bind (editor gate, 404-oracle).
    assert stranger.get(f"/api/v1/agents/{aid}").status_code == 200
    r = stranger.post("/api/v1/prompts/associations",
                      json={"prompt_version_id": v1_id,
                            "agent_version_id": aver["id"], "slot": "s"})
    assert r.status_code == 404, r.text

    # Editor grant opens the bind.
    assert client.delete(
        f"/api/v1/agents/{aid}/grants/{g.json()['id']}").status_code == 204
    g2 = client.post(
        f"/api/v1/agents/{aid}/grants",
        json={"grantee_user_id": stranger_me["id"], "role": "editor"})
    assert g2.status_code == 201, g2.text
    r = stranger.post("/api/v1/prompts/associations",
                      json={"prompt_version_id": v1_id,
                            "agent_version_id": aver["id"], "slot": "s"})
    assert r.status_code == 201, r.text


def test_prompt_delete_clears_current_pointer(client, db, user_factory) -> None:
    """LOW: delete clears current_version_id like the archive-patch path."""
    from tollms.models.prompts import PromptTemplate

    user_factory()
    tid = _template(client)["id"]
    assert _version(client, tid).status_code == 201
    _publish(client, tid, 1)
    assert client.delete(f"/api/v1/prompts/{tid}").status_code == 204
    row = db.get(PromptTemplate, uuid.UUID(tid))
    assert row.is_deleted and row.current_version_id is None
