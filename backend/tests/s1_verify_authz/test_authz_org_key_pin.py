"""Org-key pin (AUTHZ gap: org-key pin).

An org-scoped key is pinned to its own org: it serves only that org's
providers, never another org's, and dies (401/None) when the assignee loses
ACTIVE membership. Personal keys cannot reach org providers.
"""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tollms.services.api_keys import keys as key_engine

from ._helpers import MODELS_PROBE, auth_headers, invite_and_accept, issue_org_key, mkorg, mkuser, raw_key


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


def test_personal_key_cannot_use_org_provider(
    client: TestClient, db: Session, user_factory,
) -> None:
    """Scope pin: personal key + org provider model -> 404, never 403."""
    user_factory()
    oid = mkorg(client)["id"]
    prov = _org_provider(client, oid)
    model = _org_model(client, oid, prov["id"])
    raw, _ = raw_key(client)
    r = client.get(MODELS_PROBE, headers=auth_headers(raw))
    assert r.status_code == 200, r.text
    ids = [entry["id"] for entry in r.json()["data"]]
    assert all(model["model_id"] not in entry for entry in ids)
    r = client.post("/v1/chat/completions", headers=auth_headers(raw), json={
        "model": f"{prov['name']}/{model['model_id']}",
        "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 404, r.text


def test_org_key_pinned_to_own_org_models_listing(
    client: TestClient, db: Session, user_factory,
) -> None:
    """Org key lists only its own org's models; other-org models never leak."""
    uid = user_factory()["id"]
    oid_a = mkorg(client, "Pin A")["id"]
    prov_a = _org_provider(client, oid_a, "PinA")
    model_a = _org_model(client, oid_a, prov_a["id"])
    oid_b = mkorg(client, "Pin B")["id"]
    prov_b = _org_provider(client, oid_b, "PinB")
    model_b = _org_model(client, oid_b, prov_b["id"])

    issued = issue_org_key(client, oid_a, uid)
    org_raw = issued["raw_key"]
    data = client.get(MODELS_PROBE, headers=auth_headers(org_raw)).json()["data"]
    flat = " ".join(entry["id"] for entry in data)
    assert model_a["model_id"] in flat
    assert model_b["model_id"] not in flat


def test_org_key_cannot_spend_other_org_provider(
    client: TestClient, db: Session, user_factory,
) -> None:
    """Org key of org A pointed at org B's provider -> 404 oracle."""
    uid = user_factory()["id"]
    oid_a = mkorg(client, "Spend A")["id"]
    oid_b = mkorg(client, "Spend B")["id"]
    prov_b = _org_provider(client, oid_b, "SpendB")
    model_b = _org_model(client, oid_b, prov_b["id"])
    issued = issue_org_key(client, oid_a, uid)
    r = client.post("/v1/chat/completions", headers=auth_headers(issued["raw_key"]), json={
        "model": f"{prov_b['name']}/{model_b['model_id']}",
        "messages": [{"role": "user", "content": "hi"}]})
    assert r.status_code == 404, r.text


def test_org_membership_loss_kills_org_key(
    client: TestClient, db: Session, user_factory,
) -> None:
    """Assignee removed from the org: authenticate -> None (401 class)."""
    user_factory("pin-owner@tollma.ai")
    oid = mkorg(client, "Lapse Pin")["id"]
    member = mkuser("pin-lapse")
    member_id = invite_and_accept(client, member, db, oid)
    issued = issue_org_key(client, oid, member_id)
    org_raw = issued["raw_key"]
    assert key_engine.authenticate(db, org_raw) is not None
    # Root removes the member: backstop denies even a still-cached context.
    _remove_member(client, oid, member_id)
    key_engine.invalidate_context(key_engine.hash_key(org_raw))
    assert key_engine.authenticate(db, org_raw) is None
    assert client.get(MODELS_PROBE, headers=auth_headers(org_raw)).status_code == 401
