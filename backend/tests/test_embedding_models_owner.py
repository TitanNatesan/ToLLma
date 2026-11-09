"""L1+L2: user/org-owned embedding rows (BYOK), KB pin scope/status gates,
executor-only vault resolution.

Platform rows stay admin-managed; users create/list/get/patch/delete their
OWN rows (+ see platform rows); cross-owner access is a 404 oracle. KB pins
(create + migration target) accept own-scope + platform rows only, and
reject disabled/unverified rows at pin time.

Isolated runs use TOLLMS_TEST_DB=tollms_test_live1 + VALKEY_DB=12.
"""

import uuid

from tollms.models.embedding_models import EmbeddingModel
from tollms.models.secrets import SecretAccessEvent
from tollms.models.user import PlatformRole, User

PW = "Password123"


def _promote(db, user_id: str) -> None:
    user = db.get(User, uuid.UUID(user_id))
    assert user is not None
    user.platform_role = PlatformRole.PLATFORM_ADMIN
    db.commit()


def _uid(client) -> uuid.UUID:
    return uuid.UUID(client.get("/auth/me").json()["id"])


def _login(client, email: str) -> None:
    r = client.post("/auth/login", json={"email": email, "password": PW})
    assert r.status_code == 200, r.text


def _provider(client, name: str = "emb-prov") -> str:
    r = client.post("/api/v1/providers", json={
        "name": name, "provider_type": "CUSTOM",
        "credentials": {"base_url": "http://mock", "api_key": "k"}})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _secret(client, name: str = "emb-key",
            material: str = "sk-owner-secret") -> str:
    r = client.post("/api/v1/secrets", json={
        "name": name, "kind": "provider", "material": material})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _own_row(client, key: str, uid: uuid.UUID, provider_id: str,
             secret_id: str, **kw) -> dict:
    payload = {"model_key": key, "provider": "external", "dimensions": 8,
               "status": "active", "owner_user_id": str(uid),
               "provider_id": provider_id,
               "credential_secret_id": secret_id, **kw}
    r = client.post("/api/v1/embedding-models", json=payload)
    assert r.status_code == 201, r.text
    return r.json()


def _kb(client, model_id: str, name: str = "kb") -> uuid.UUID:
    r = client.post("/api/v1/kb", json={
        "name": f"{name}-{uuid.uuid4().hex[:6]}",
        "embedding_model_id": model_id})
    assert r.status_code == 201, r.text
    return uuid.UUID(r.json()["id"])


# --- user CRUD on own rows ------------------------------------------------

def test_user_crud_own_row(client, db, user_factory) -> None:
    user_factory("owner@tollma.ai")
    uid = _uid(client)
    pid, sid = _provider(client), _secret(client)

    row = _own_row(client, "owner-e5", uid, pid, sid)
    assert row["owner_user_id"] == str(uid)
    assert row["provider_id"] == pid and row["credential_secret_id"] == sid

    assert client.get(f"/api/v1/embedding-models/{row['id']}").status_code == 200
    keys = {m["model_key"] for m in client.get("/api/v1/embedding-models").json()}
    assert "owner-e5" in keys

    r = client.patch(f"/api/v1/embedding-models/{row['id']}",
                     json={"status": "deprecated"})
    assert r.status_code == 200, r.text
    assert client.delete(
        f"/api/v1/embedding-models/{row['id']}").status_code == 204


def test_user_cannot_create_platform_row(client, db, user_factory) -> None:
    user_factory("plain@tollma.ai")
    body = {"model_key": "x", "provider": "local", "dimensions": 8}
    assert client.post("/api/v1/embedding-models", json=body).status_code == 403
    # Claiming another owner's id is rejected, not silently reassigned.
    other = uuid.uuid4()
    r = client.post("/api/v1/embedding-models",
                    json={**body, "owner_user_id": str(other)})
    assert r.status_code == 422, r.text


def test_admin_platform_flow_unchanged(client, db, user_factory) -> None:
    _promote(db, user_factory("admin@tollma.ai")["id"])
    r = client.post("/api/v1/embedding-models", json={
        "model_key": "plat-e5", "provider": "local", "dimensions": 8,
        "status": "active", "deployment_ref": "internal://slot-1"})
    assert r.status_code == 201, r.text
    assert r.json()["deployment_ref"] == "internal://slot-1"

    user_factory("member@tollma.ai")
    rows = client.get("/api/v1/embedding-models").json()
    assert any(m["model_key"] == "plat-e5" for m in rows)
    assert all(m["deployment_ref"] is None for m in rows)
    mid = next(m["id"] for m in rows if m["model_key"] == "plat-e5")
    assert client.patch(f"/api/v1/embedding-models/{mid}",
                        json={"status": "deprecated"}).status_code == 403
    assert client.delete(f"/api/v1/embedding-models/{mid}").status_code == 403


# --- cross-owner oracle ----------------------------------------------------

def test_cross_owner_oracle_and_kb_pin_rejected(client, db, user_factory) -> None:
    user_factory("a@tollma.ai")
    uid_a = _uid(client)
    row = _own_row(client, "a-e5", uid_a, _provider(client), _secret(client))

    user_factory("b@tollma.ai")
    assert client.get(
        f"/api/v1/embedding-models/{row['id']}").status_code == 404
    assert client.patch(f"/api/v1/embedding-models/{row['id']}",
                        json={"status": "deprecated"}).status_code == 404
    assert client.delete(
        f"/api/v1/embedding-models/{row['id']}").status_code == 404
    keys = {m["model_key"] for m in client.get("/api/v1/embedding-models").json()}
    assert "a-e5" not in keys
    # Foreign pin is a 422 validation error, never an existence leak.
    r = client.post("/api/v1/kb", json={
        "name": "b-kb", "embedding_model_id": row["id"]})
    assert r.status_code == 422, r.text


# --- KB pin scope + status gates -------------------------------------------

def test_kb_pin_scope_and_status(client, db, user_factory) -> None:
    user_factory("kb@tollma.ai")
    uid = _uid(client)
    pid, sid = _provider(client), _secret(client)
    good = _own_row(client, "kb-good", uid, pid, sid)
    disabled = _own_row(
        client, "kb-off", uid, pid, sid, status="disabled", dimensions=8)
    unverified = _own_row(
        client, "kb-unver", uid, pid, sid, status="disabled", dimensions=None)

    kb_id = _kb(client, good["id"])
    assert kb_id is not None
    # L2: disabled/unverified rows rejected at PIN time, not just at embed.
    for bad in (disabled, unverified):
        r = client.post("/api/v1/kb", json={
            "name": f"kb-{uuid.uuid4().hex[:6]}",
            "embedding_model_id": bad["id"]})
        assert r.status_code == 422, r.text
    r = client.post("/api/v1/kb", json={
        "name": f"kb-{uuid.uuid4().hex[:6]}",
        "embedding_model_id": str(uuid.uuid4())})
    assert r.status_code == 422, r.text

    target = _own_row(client, "kb-target", uid, pid, sid)
    r = client.post(f"/api/v1/kb/{kb_id}/embedding-migration",
                    json={"to_model_id": target["id"]})
    assert r.status_code in (200, 202), r.text
    # Migration target honors the same gates.
    for bad_id, want in ((disabled["id"], 422), (unverified["id"], 422)):
        kb2 = _kb(client, good["id"], name="mig")
        r = client.post(f"/api/v1/kb/{kb2}/embedding-migration",
                        json={"to_model_id": bad_id})
        assert r.status_code == want, r.text
    kb3 = _kb(client, good["id"], name="migf")
    assert client.post(f"/api/v1/kb/{kb3}/embedding-migration",
                       json={"to_model_id": str(uuid.uuid4())}
                       ).status_code == 422


# --- executor-only vault resolution -----------------------------------------

def test_resolve_user_row_via_secret(client, db, user_factory) -> None:
    from tollms.api.embedding_models import service as emb_service

    user_factory("res@tollma.ai")
    uid = _uid(client)
    material = f"sk-{uuid.uuid4().hex}"
    pid, sid = _provider(client), _secret(client, material=material)
    row = _own_row(client, "res-e5", uid, pid, sid)

    out = emb_service.resolve_embedding_credentials(
        db, uuid.UUID(row["id"]), actor_user_id=uid)
    assert out["material"] == material and out["scope"] == "user"
    assert db.query(SecretAccessEvent).count() == 1

    _promote(db, str(uid))
    r = client.post("/api/v1/embedding-models", json={
        "model_key": "res-plat", "provider": "local", "dimensions": 8,
        "status": "active", "deployment_ref": "internal://slot-9"})
    plat = emb_service.resolve_embedding_credentials(
        db, uuid.UUID(r.json()["id"]), actor_user_id=uid)
    assert plat == {"scope": "platform", "deployment_ref": "internal://slot-9",
                    "provider_id": None, "material": None}
    # Platform resolution touches no secret.
    assert db.query(SecretAccessEvent).count() == 1
    assert db.get(EmbeddingModel, uuid.UUID(row["id"])) is not None
