"""Org-key pin, seam-targeted (AUTHZ gap: org-key pin).

Recreated equivalent of the deleted B1-probe file: no `/v1/models` or
`/v1/chat/completions` HTTP probes (Rust owns those edge paths now). The
four intents are pinned at the platform seam instead:

- ``key_engine.authenticate`` compiles a ``KeyContext`` whose ``org_id``
  pins the key (``services/api_keys/keys.py``); org keys whose assignee
  lost ACTIVE membership authenticate to None (live membership read,
  ``_assignee_active``).
- ``public_gateway._caller_org_ids`` derives resolution scope from the
  context alone: personal -> [], org -> exactly [ctx.org_id]
  (``api/public_gateway/_shared.py``).
- ``resolve_model`` (``services/gateway/model_resolution.py``) and
  ``_eligible_models`` (``api/gateway/_shared.py``) enforce that scope:
  out-of-scope models are unresolvable (NotFound oracle) and ineligible.
- The internal key-context seam (``api/keys/internal.py``,
  ``read_key_context_by_hash``) mirrors the same membership gate.
"""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.core.exceptions import NotFoundError
from tollms.models.api_key import ApiKey
from tollms.services.api_keys import keys as key_engine
from tollms.services.gateway.model_resolution import resolve_model

from ._helpers import invite_and_accept, issue_org_key, mkorg, mkuser, raw_key


def _org_provider(c: TestClient, oid: str, name: str = "OrgProv") -> dict:
    r = c.post(f"/api/v1/orgs/{oid}/providers", json={
        "name": f"{name}-{uuid.uuid4().hex[:6]}", "provider_type": "CUSTOM",
        "credentials": {"base_url": "http://mock"}})
    assert r.status_code == 201, r.text
    return r.json()


def _org_model(c: TestClient, oid: str, provider_id: str) -> dict:
    r = c.post(f"/api/v1/orgs/{oid}/providers/{provider_id}/models", json={
        "model_id": f"m-{uuid.uuid4().hex[:6]}", "name": "M",
        "endpoint_type": "chat_completions", "input_price": "1", "output_price": "1"})
    assert r.status_code == 201, r.text
    return r.json()


def _remove_member(c: TestClient, oid: str, user_id: str) -> None:
    r = c.delete(f"/api/v1/orgs/{oid}/members/{user_id}")
    assert r.status_code == 204, r.text


def _login_owner(c: TestClient) -> None:
    # A second user's signup expires the owner session held by this client
    # (401 on owner calls thereafter — see suite failures); re-login first.
    r = c.post("/auth/login", json={
        "email": "pin-owner@tollma.ai", "password": "Password123"})
    assert r.status_code == 200, r.text


def _key_row(db: Session, raw: str) -> ApiKey:
    return db.scalars(select(ApiKey).where(
        ApiKey.key_hash == key_engine.hash_key(raw))).one()


def _eligible_ids(db: Session, raw: str) -> list[str]:
    from tollms.api.gateway import service as gw_service

    key = _key_row(db, raw)
    return [str(m.id) for m in gw_service._eligible_models(db, key, key.user_id)]


def _caller_org_ids(ctx) -> list:
    from tollms.api.public_gateway._shared import _caller_org_ids as pin

    return pin(None, ctx)


def _resolve(db: Session, ctx, identifier: str):
    return resolve_model(
        db, identifier, ctx.user_id, org_ids=_caller_org_ids(ctx) or None)


def test_personal_key_cannot_use_org_provider(
    client: TestClient, db: Session, user_factory,
) -> None:
    """Personal key: org provider is out of scope (ctx.org_id None, resolution 404-oracle)."""
    user_factory()
    oid = mkorg(client)["id"]
    prov = _org_provider(client, oid)
    model = _org_model(client, oid, prov["id"])
    raw, _ = raw_key(client)

    ctx = key_engine.authenticate(db, raw)
    assert ctx is not None
    assert ctx.org_id is None
    assert _caller_org_ids(ctx) == []
    assert model["id"] not in _eligible_ids(db, raw)
    with pytest.raises(NotFoundError):
        _resolve(db, ctx, f"{prov['name']}/{model['model_id']}")


def test_org_key_pinned_to_own_org_models_listing(
    client: TestClient, db: Session, user_factory,
) -> None:
    """Org key eligible/resolvable set is exactly its own org's models."""
    uid = user_factory()["id"]
    oid_a = mkorg(client, "Pin A")["id"]
    prov_a = _org_provider(client, oid_a, "PinA")
    model_a = _org_model(client, oid_a, prov_a["id"])
    oid_b = mkorg(client, "Pin B")["id"]
    prov_b = _org_provider(client, oid_b, "PinB")
    model_b = _org_model(client, oid_b, prov_b["id"])

    issued = issue_org_key(client, oid_a, uid)
    org_raw = issued["raw_key"]
    ctx = key_engine.authenticate(db, org_raw)
    assert ctx is not None
    assert ctx.org_id == uuid.UUID(oid_a)
    assert _caller_org_ids(ctx) == [uuid.UUID(oid_a)]

    eligible = _eligible_ids(db, org_raw)
    assert model_a["id"] in eligible
    assert model_b["id"] not in eligible

    resolved = _resolve(db, ctx, f"{prov_a['name']}/{model_a['model_id']}")
    assert str(resolved.provider.id) == prov_a["id"]
    assert str(resolved.model.id) == model_a["id"]
    with pytest.raises(NotFoundError):
        _resolve(db, ctx, f"{prov_b['name']}/{model_b['model_id']}")


def test_org_key_cannot_spend_other_org_provider(
    client: TestClient, db: Session, user_factory,
) -> None:
    """Org key of org A pointed at org B's provider: scope pin denies (404-oracle)."""
    uid = user_factory()["id"]
    oid_a = mkorg(client, "Spend A")["id"]
    oid_b = mkorg(client, "Spend B")["id"]
    prov_b = _org_provider(client, oid_b, "SpendB")
    model_b = _org_model(client, oid_b, prov_b["id"])
    issued = issue_org_key(client, oid_a, uid)
    org_raw = issued["raw_key"]

    ctx = key_engine.authenticate(db, org_raw)
    assert ctx is not None
    assert ctx.org_id == uuid.UUID(oid_a)
    assert _caller_org_ids(ctx) == [uuid.UUID(oid_a)]
    assert model_b["id"] not in _eligible_ids(db, org_raw)
    with pytest.raises(NotFoundError):
        _resolve(db, ctx, f"{prov_b['name']}/{model_b['model_id']}")


def test_org_membership_loss_kills_org_key(
    client: TestClient, db: Session, user_factory,
) -> None:
    """Assignee removed from the org: authenticate -> None and internal seam -> None."""
    from tollms.api.keys.internal import KeyHashIn, read_key_context_by_hash

    user_factory("pin-owner@tollma.ai")
    oid = mkorg(client, "Lapse Pin")["id"]
    member = mkuser("pin-lapse")
    _login_owner(client)
    member_id = invite_and_accept(client, member, db, oid)
    _login_owner(client)
    issued = issue_org_key(client, oid, member_id)
    org_raw = issued["raw_key"]
    key_hash = key_engine.hash_key(org_raw)

    ctx = key_engine.authenticate(db, org_raw)
    assert ctx is not None
    assert ctx.org_id == uuid.UUID(oid)
    live = read_key_context_by_hash(KeyHashIn(key_hash=key_hash), db=db,
                                    x_request_id="pin-req-1")
    assert live is not None
    assert live.org_id == uuid.UUID(oid)

    # Root removes the member: live membership backstop denies at both seams,
    # even though the compiled context was just cached above.
    _login_owner(client)
    _remove_member(client, oid, member_id)
    assert key_engine.authenticate(db, org_raw) is None
    assert read_key_context_by_hash(KeyHashIn(key_hash=key_hash), db=db,
                                    x_request_id="pin-req-2") is None
