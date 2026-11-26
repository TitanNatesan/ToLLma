"""Shared helpers for the AUTHZ verification suite. Not a test module."""

import uuid

from fastapi.testclient import TestClient

from tollms.main import app
from tollms.services.api_keys import keys as key_engine

ORG = "/api/v1/orgs"
MODELS_PROBE = "/v1/models"


def mkuser(tag: str) -> TestClient:
    """Separate session user. Requires the `client` fixture active in the test."""
    c = TestClient(app)
    r = c.post("/auth/signup", json={
        "email": f"authz-{tag}-{uuid.uuid4().hex[:8]}@tollma.ai",
        "password": "Password123", "age_confirmed": True})
    assert r.status_code == 200, r.text
    token = r.json().get("debug_verification_token")
    if token:
        assert c.get("/auth/verify", params={"token": token}).status_code == 200
    return c


def me(c: TestClient) -> dict:
    r = c.get("/auth/me")
    assert r.status_code == 200, r.text
    return r.json()


def raw_key(c: TestClient, **overrides) -> tuple[str, str]:
    body = {"name": f"authz-{uuid.uuid4().hex[:6]}", **overrides}
    r = c.post("/api/v1/keys", json=body)
    assert r.status_code == 201, r.text
    data = r.json()
    return data["raw_key"], data["key"]["id"]


def auth_headers(raw: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {raw}"}


def mkorg(c: TestClient, name: str | None = None) -> dict:
    r = c.post(ORG, json={"name": name or f"Authz Org {uuid.uuid4().hex[:6]}"})
    assert r.status_code == 201, r.text
    return r.json()


def member_set_id(c: TestClient, oid: str, name: str = "Member") -> str:
    sets = c.get(f"{ORG}/{oid}/sets").json()
    return next(s["id"] for s in sets if s["name"] == name)


def invite_and_accept(owner: TestClient, member: TestClient, db, oid: str) -> str:
    from tollms.models.organization import Invitation

    email = me(member)["email"]
    inv = owner.post(f"{ORG}/{oid}/invitations",
                     json={"email": email, "set_ids": [member_set_id(owner, oid)]})
    assert inv.status_code == 201, inv.text
    token = db.get(Invitation, uuid.UUID(inv.json()["id"])).token
    assert member.post(f"{ORG}/invitations/by-token/{token}/accept").status_code == 200
    return me(member)["id"]


def issue_org_key(c: TestClient, oid: str, assignee: str, **kw) -> dict:
    payload = {"assignee_user_id": assignee, "name": f"ok-{uuid.uuid4().hex[:6]}", **kw}
    r = c.post(f"{ORG}/{oid}/keys", json=payload)
    assert r.status_code == 201, r.text
    return r.json()


def valkey_ttl(key: str) -> int | None:
    from tollms.services.cache.manager import call_sync_strict, get_manager

    return call_sync_strict(get_manager().ttl(key))


def tombstone_key_for(raw: str) -> str:
    return key_engine._tombstone_key(key_engine.hash_key(raw))  # noqa: SLF001
