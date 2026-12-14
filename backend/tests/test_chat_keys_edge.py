"""Edge cases around in-app chat keys + keyed external requests.

Companion to test_chat_keys.py (which owns the core cases: primary
lifecycle, key-gated gateway, picker endpoints, cross-org service oracles,
attribution). Nothing here duplicates those; each test below covers a seam
they leave open.

Plane notes (read before "fixing" these tests):
- Budget (max_budget_usd) is enforced on the EXTERNAL gateway only
  (public_gateway._prepare -> limits.check_request). The in-app UI gateway
  (gateway/service.run_chat) gates key validity (404 oracle) + model
  allow-list (403) but does not meter budgets. So the budget test lives on /v1.
- Streaming failure on the EXTERNAL gateway logs one failed ApiRequestLog
  row with NULL tokens/cost (no fabricated usage). The UI streaming engine
  instead deliberately estimates partial usage (see test_generations.py).
- GET /api/v1/chat/keys never 404s for an authenticated caller: it lists
  the caller's own keys (empty when none). Stranger isolation = the other's
  key is absent (200); /chat/models?key_id=<other> is the 404 oracle.
"""

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tollms.api.gateway import service as gateway_service
from tollms.api.gateway.schemas import ChatRequest
from tollms.api.public_gateway import _shared as pg_shared
from tollms.core.exceptions import NotFoundError
from apps.platform_app.main import app
from tollms.models.api_key import ApiKey, ApiKeyModelPermission

SSE_BODY = (
    'data: {"choices": [{"delta": {"content": "Hello"}}]}\n\n'
    'data: {"choices": [{"delta": {"content": " world"}}]}\n\n'
    'data: {"choices": [{"delta": {}}], "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}\n\n'
    "data: [DONE]\n\n"
)


def _transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/chat/completions"
        return httpx.Response(200, content=SSE_BODY.encode(), headers={"content-type": "text/event-stream"})

    return httpx.MockTransport(handler)


def _req(pid: str, mid: str, kid: uuid.UUID | None, **kw) -> ChatRequest:
    return ChatRequest(
        provider_id=uuid.UUID(pid), model_id=uuid.UUID(mid), message="hi",
        key_id=kid, **kw,
    )


def _primary_rows(db: Session, uid: uuid.UUID) -> list[ApiKey]:
    return list(
        db.scalars(
            select(ApiKey).where(
                ApiKey.user_id == uid, ApiKey.org_id.is_(None),
                ApiKey.is_primary.is_(True), ApiKey.is_deleted.is_(False),
            )
        )
    )


def _mkuser(tag: str) -> TestClient:
    c = TestClient(app)
    r = c.post("/auth/signup", json={"email": f"edgekeys-{tag}@tollma.ai", "password": "Password123", "age_confirmed": True})
    assert r.status_code == 200, r.text
    token = r.json().get("debug_verification_token")
    if token:
        assert c.get("/auth/verify", params={"token": token}).status_code == 200
    return c


def _member_set_id(c: TestClient, oid: str) -> str:
    sets = c.get(f"/api/v1/orgs/{oid}/sets").json()
    return next(s["id"] for s in sets if s["name"] == "Member")


def _invite_and_accept(client: TestClient, member: TestClient, db: Session, oid: str) -> str:
    from tollms.models.organization import Invitation

    email = member.get("/auth/me").json()["email"]
    inv = client.post(f"/api/v1/orgs/{oid}/invitations",
                      json={"email": email, "set_ids": [_member_set_id(client, oid)]})
    assert inv.status_code == 201, inv.text
    token = db.get(Invitation, uuid.UUID(inv.json()["id"])).token
    assert member.post(f"/api/v1/orgs/invitations/by-token/{token}/accept").status_code == 200
    return member.get("/auth/me").json()["id"]


def _bind_success(monkeypatch: pytest.MonkeyPatch) -> None:
    from tollms.services.adapters.factory import build_adapter as real_build

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/chat/completions":
            return httpx.Response(200, content=SSE_BODY.encode(), headers={"content-type": "text/event-stream"})
        return httpx.Response(404, json={"error": "unexpected"})

    transport = httpx.MockTransport(handler)

    def fake_build(provider, model, credentials):
        return real_build(provider, model, credentials, transport)

    monkeypatch.setattr(pg_shared, "build_adapter", fake_build)


class _BoomAdapter:
    """Provider adapter that explodes mid-stream (no usage ever reported)."""

    async def chat_stream(self, messages):
        raise RuntimeError("provider blew up")
        yield  # unreachable after raise; makes this an async generator

    async def chat(self, messages):
        raise RuntimeError("provider blew up")


# --- 1. org picker isolation between two members -------------------------------


def test_org_members_see_only_own_assigned_keys(client: TestClient, db: Session, user_factory) -> None:
    user_factory("edge1owner@tollma.ai")
    oid = client.post("/api/v1/orgs", json={"name": "Edge Iso Org"}).json()["id"]
    ma, mb = _mkuser("isoA"), _mkuser("isoB")
    a_id = _invite_and_accept(client, ma, db, oid)
    b_id = _invite_and_accept(client, mb, db, oid)

    ka = client.post(f"/api/v1/orgs/{oid}/keys",
                     json={"assignee_user_id": a_id, "name": "key-a"}).json()
    kb = client.post(f"/api/v1/orgs/{oid}/keys",
                     json={"assignee_user_id": b_id, "name": "key-b"}).json()
    assert ka["key"]["id"] != kb["key"]["id"]

    got_a = ma.get("/api/v1/chat/keys")
    got_b = mb.get("/api/v1/chat/keys")
    assert got_a.status_code == 200 and got_b.status_code == 200
    ids_a = [k["id"] for k in got_a.json()]
    ids_b = [k["id"] for k in got_b.json()]
    assert ka["key"]["id"] in ids_a and kb["key"]["id"] not in ids_a
    assert kb["key"]["id"] in ids_b and ka["key"]["id"] not in ids_b
    assert len(ids_a) == 2 and len(ids_b) == 2  # own org key + signup primary
    assert {k["scope"] for k in got_a.json()} == {"organization", "personal"}
    assert all(k["scope"] == "organization" and k["org_id"] == oid
               for k in got_a.json() + got_b.json() if k["scope"] == "organization")


# --- 2. revoked / disabled / expired keys denied on chat send ------------------


def test_revoked_disabled_expired_keys_denied_on_chat_send(
    client: TestClient, db: Session, user_factory, provider_factory, model_factory
) -> None:
    user_factory("edge2@tollma.ai")
    p = provider_factory("EdgeSend")
    m = model_factory(p["id"])
    key_id = _primary_rows(db, uuid.UUID(client.get("/auth/me").json()["id"]))[0].id
    body = {"provider_id": p["id"], "model_id": m["id"], "message": "hi", "key_id": str(key_id)}

    assert client.patch(f"/api/v1/keys/{key_id}", json={"enabled": False}).status_code == 200
    assert client.post("/api/v1/gateway/chat", json=body).status_code == 404

    assert client.patch(f"/api/v1/keys/{key_id}", json={"enabled": True}).status_code == 200
    assert client.delete(f"/api/v1/keys/{key_id}").status_code == 204
    assert client.post("/api/v1/gateway/chat", json=body).status_code == 404

    created = client.post("/api/v1/keys", json={"name": "expiring"})
    assert created.status_code == 201, created.text
    row = db.get(ApiKey, uuid.UUID(created.json()["key"]["id"]))
    row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    expired = client.post("/api/v1/gateway/chat",
                          json={**body, "key_id": created.json()["key"]["id"]})
    assert expired.status_code == 404, expired.text


# --- 3. membership lapse: org key dead, personal key lives --------------------


def test_removed_member_org_key_dead_personal_key_lives(
    client: TestClient, db: Session, user_factory
) -> None:
    user_factory("edge3owner@tollma.ai")
    oid = client.post("/api/v1/orgs", json={"name": "Edge Lapse Org"}).json()["id"]
    mcli = _mkuser("lapse")
    mid = _invite_and_accept(client, mcli, db, oid)
    muid = uuid.UUID(mid)

    mp = mcli.post("/api/v1/providers", json={
        "name": "MPriv", "provider_type": "CUSTOM", "credentials": {"base_url": "http://mock"}})
    assert mp.status_code == 201, mp.text
    mm = mcli.post("/api/v1/models", json={
        "provider_id": mp.json()["id"], "model_id": "m-model", "name": "M",
        "endpoint_type": "chat_completions", "input_price": "2.5", "output_price": "10"})
    assert mm.status_code == 201, mm.text
    personal = _primary_rows(db, muid)[0]

    orgkey = client.post(f"/api/v1/orgs/{oid}/keys",
                         json={"assignee_user_id": mid, "name": "mem-key"}).json()
    okid = uuid.UUID(orgkey["key"]["id"])

    members = client.get(f"/api/v1/orgs/{oid}/members").json()
    target = next(x["user_id"] for x in members if x["user_id"] == mid)
    assert client.delete(f"/api/v1/orgs/{oid}/members/{target}").status_code == 204
    db.expire_all()

    # Lapsed org key is a 404 oracle on send (not a 403 allow-list deny).
    with pytest.raises(NotFoundError):
        asyncio.run(gateway_service.run_chat(
            db, _req(mp.json()["id"], mm.json()["id"], okid), _transport(), user_id=muid))
    # ...while the member's own personal key still serves.
    good = asyncio.run(gateway_service.run_chat(
        db, _req(mp.json()["id"], mm.json()["id"], personal.id), _transport(), user_id=muid))
    assert good.message_id is not None
    assert db.get(ApiKey, personal.id).is_deleted is False


# --- 4. budget enforcement on keyed external send ------------------------------


# --- 5. streaming failure logs no fabricated usage ----------------------------


# --- 6. external keyed requests: attribution, allow-list, revocation ----------


# --- 7. stranger vs another user's org key ------------------------------------


def test_stranger_excluded_from_others_org_key(client: TestClient, db: Session, user_factory) -> None:
    """Stranger isolation: /chat/keys is 200-by-design (own list only, so the
    other's key must be ABSENT); /chat/models?key_id=<other> is the 404 oracle."""
    user_factory("edge7owner@tollma.ai")
    oid = client.post("/api/v1/orgs", json={"name": "Edge Stranger Org"}).json()["id"]
    mem = _mkuser("stranger-member")
    mid = _invite_and_accept(client, mem, db, oid)
    issued = client.post(f"/api/v1/orgs/{oid}/keys",
                         json={"assignee_user_id": mid, "name": "mem-key"}).json()
    okid = issued["key"]["id"]

    user_factory("edge7stranger@tollma.ai")  # client session is now the stranger
    keys = client.get("/api/v1/chat/keys")
    assert keys.status_code == 200, keys.text
    assert okid not in [k["id"] for k in keys.json()]
    assert client.get(f"/api/v1/chat/models?key_id={okid}").status_code == 404


# --- 8. double registration idempotency ---------------------------------------


def test_double_registration_keeps_single_primary(client: TestClient, db: Session, user_factory) -> None:
    from tollms.models.provider import Provider
    from tollms.models.registered_model import AIModel

    user_factory("edge8@tollma.ai")
    uid = uuid.UUID(client.get("/auth/me").json()["id"])
    payload = {
        "name": "EdgeReg", "provider_type": "CUSTOM",
        "credentials": {"base_url": "http://mock"},
        "models": [
            {"model_id": "r-1", "name": "R1"},
            {"model_id": "r-2", "name": "R2"},
        ],
    }
    assert client.post("/api/v1/providers/register", json=payload).status_code == 201
    dup = client.post("/api/v1/providers/register", json=payload)
    assert dup.status_code == 422, dup.text

    keys = _primary_rows(db, uid)
    assert len(keys) == 1
    perms = db.scalars(select(ApiKeyModelPermission).where(
        ApiKeyModelPermission.api_key_id == keys[0].id)).all()
    assert len(perms) == 2
    prov = db.scalar(select(Provider).where(
        Provider.name == "EdgeReg", Provider.is_deleted.is_(False)))
    assert prov is not None
    assert db.scalar(select(func.count()).select_from(Provider).where(
        Provider.name == "EdgeReg", Provider.is_deleted.is_(False))) == 1
    assert db.scalar(select(func.count()).select_from(AIModel).where(
        AIModel.provider_id == prov.id, AIModel.is_deleted.is_(False))) == 2
