"""Phase 3 reviewer fixes (H1/H2/H3/M7/M8/M9): registry auth + redaction,
identity-immutability guard, compare distinctness, archive-patch clearing.

Isolated runs use TOLLMS_TEST_DB=tollms_test_p3f + VALKEY_DB=13.
"""

import uuid

from tollms.models.user import PlatformRole, User


def _promote(db, user_id: str) -> None:
    user = db.get(User, uuid.UUID(user_id))
    assert user is not None
    user.platform_role = PlatformRole.PLATFORM_ADMIN
    db.commit()


def _admin(client, db, user_factory, email="admin@tollma.ai") -> dict:
    me = user_factory(email)
    _promote(db, me["id"])
    return me


def _model(client, key="emb-a", **kw):
    payload = {"model_key": key, "provider": "local", "dimensions": 8,
               "status": "active", **kw}
    r = client.post("/api/v1/embedding-models", json=payload)
    assert r.status_code == 201, r.text
    return r.json()


# --- H1: writes are platform-admin only; reads stay open -------------------

def test_registry_writes_require_platform_admin(client, db, user_factory) -> None:
    user_factory()
    body = {"model_key": "x", "provider": "local", "dimensions": 8}
    assert client.post("/api/v1/embedding-models", json=body).status_code == 403
    # Reads stay open for plain members.
    assert client.get("/api/v1/embedding-models").status_code == 200

    _admin(client, db, user_factory)
    row = _model(client)
    mid = row["id"]
    assert client.patch(f"/api/v1/embedding-models/{mid}",
                        json={"scope": "org"}).status_code == 200
    user_factory("other@tollma.ai")
    assert client.patch(f"/api/v1/embedding-models/{mid}",
                        json={"scope": "org"}).status_code == 403
    assert client.delete(f"/api/v1/embedding-models/{mid}").status_code == 403


# --- H2: deployment_ref redacted for non-admins ----------------------------

def test_deployment_ref_redacted_for_non_admins(client, db, user_factory) -> None:
    _admin(client, db, user_factory)
    row = _model(client, deployment_ref="internal://cluster-a/slot-3")
    assert row["deployment_ref"] == "internal://cluster-a/slot-3"

    user_factory("member@tollma.ai")
    r = client.get(f"/api/v1/embedding-models/{row['id']}")
    assert r.status_code == 200 and r.json()["deployment_ref"] is None
    rows = client.get("/api/v1/embedding-models").json()
    assert rows and all(m["deployment_ref"] is None for m in rows)


# --- H3: identity guard ----------------------------------------------------

def test_identity_change_blocked_with_refs(client, db, user_factory) -> None:
    from tollms.services.embedding_mappings import mapping as mapping_helpers
    from tollms.models.embedding_mappings import KbChunkEmbedding

    _admin(client, db, user_factory)
    row = _model(client)
    mid = uuid.UUID(row["id"])
    from tests.conftest import seed_kb_chunk_id

    mapping_helpers.queue_mapping(
        db, KbChunkEmbedding, ref_id=seed_kb_chunk_id(db, mid),
        model_id=mid, collection_name="kb_chunks__emb-a")
    db.commit()

    r = client.patch(f"/api/v1/embedding-models/{row['id']}",
                     json={"dimensions": 16})
    assert r.status_code == 409, r.text
    assert "dual-write/cutover" in r.text
    r = client.patch(f"/api/v1/embedding-models/{row['id']}",
                     json={"metric": "dot"})
    assert r.status_code == 409, r.text

    # Same-value rewrites and non-identity edits still pass.
    assert client.patch(f"/api/v1/embedding-models/{row['id']}",
                        json={"dimensions": 8}).status_code == 200
    r = client.patch(f"/api/v1/embedding-models/{row['id']}",
                     json={"scope": "org", "deployment_ref": "internal://b"})
    assert r.status_code == 200, r.text


def test_identity_change_allowed_without_refs(client, db, user_factory) -> None:
    _admin(client, db, user_factory)
    row = _model(client, key="emb-b")
    r = client.patch(f"/api/v1/embedding-models/{row['id']}",
                     json={"dimensions": 16, "metric": "dot"})
    assert r.status_code == 200, r.text
    assert r.json()["dimensions"] == 16


# --- M7: compare requires two different versions ---------------------------

def test_compare_same_version_rejected(client, user_factory) -> None:
    user_factory()
    r = client.post("/api/v1/prompts", json={"name": "summarize"})
    assert r.status_code == 201, r.text
    tid = r.json()["id"]
    assert client.post(f"/api/v1/prompts/{tid}/versions",
                       json={"user_template": "Hi {{x}}"}).status_code == 201
    assert client.post(f"/api/v1/prompts/{tid}/publish",
                       json={"version_no": 1}).status_code == 200
    r = client.post(f"/api/v1/prompts/{tid}/compare",
                    json={"a_version_no": 1, "b_version_no": 1,
                          "variables": {"x": "y"}})
    assert r.status_code == 422, r.text


# --- M8: archive-patch clears the current pointer --------------------------

def test_archive_patch_clears_current_pointer(client, user_factory) -> None:
    user_factory()
    r = client.post("/api/v1/prompts", json={"name": "summarize"})
    tid = r.json()["id"]
    assert client.post(f"/api/v1/prompts/{tid}/versions",
                       json={"user_template": "Hi {{x}}"}).status_code == 201
    assert client.post(f"/api/v1/prompts/{tid}/publish",
                       json={"version_no": 1}).status_code == 200
    assert client.get(f"/api/v1/prompts/{tid}").json()["current_version_no"] == 1

    r = client.patch(f"/api/v1/prompts/{tid}", json={"is_archived": True})
    assert r.status_code == 200, r.text
    assert r.json()["is_archived"] is True
    assert r.json()["current_version_id"] is None


# --- M9: new registry rows default to disabled ------------------------------

def test_registry_create_defaults_to_disabled(client, db, user_factory) -> None:
    _admin(client, db, user_factory)
    r = client.post("/api/v1/embedding-models",
                    json={"model_key": "new-m", "provider": "local"})
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "disabled"
    assert r.json()["is_active"] is False
