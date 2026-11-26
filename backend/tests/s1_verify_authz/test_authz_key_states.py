"""Expired/disabled key states with exact codes (AUTHZ gap: 401/403/404 exact).

Public plane (`/v1/*`): unknown -> 401, disabled/expired/owner-blocked/IP -> 403.
In-app chat plane (`run_chat` key gate): every denial is a 404 oracle.
"""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tollms.models.api_key import ApiKey, ApiKeyPolicy
from tollms.services.api_keys import keys as key_engine

from ._helpers import MODELS_PROBE, auth_headers, mkuser, raw_key


def _expire(db: Session, raw: str, kid: str) -> None:
    db.execute(ApiKey.__table__.update().where(ApiKey.id == uuid.UUID(kid)).values(
        expires_at=datetime.now(timezone.utc) - timedelta(days=1)))
    db.commit()
    key_engine.invalidate_context(key_engine.hash_key(raw))


def _disable(client: TestClient, kid: str, enabled: bool = False) -> None:
    r = client.patch(f"/api/v1/keys/{kid}", json={"enabled": enabled})
    assert r.status_code == 200, r.text


def test_public_matrix_exact_codes(client: TestClient, db: Session, user_factory) -> None:
    user_factory()
    raw, kid = raw_key(client)
    # Live key: 200 on the auth-only probe.
    assert client.get(MODELS_PROBE, headers=auth_headers(raw)).status_code == 200
    # Unknown / truncated / prefix-only: 401, indistinguishable.
    for bad in ("tma_sk_live_" + "0" * 48, raw[:20], "tma_sk_live_", raw.strip()[: len(raw) - 4]):
        r = client.get(MODELS_PROBE, headers=auth_headers(bad))
        assert r.status_code == 401, (bad, r.text)
    # Disabled: context still returned (flagged), plane says 403.
    _disable(client, kid)
    ctx = key_engine.authenticate(db, raw)
    assert ctx is not None and ctx.enabled is False
    r = client.get(MODELS_PROBE, headers=auth_headers(raw))
    assert r.status_code == 403 and "disabled" in r.json()["error"]["message"], r.text
    _disable(client, kid, enabled=True)
    assert client.get(MODELS_PROBE, headers=auth_headers(raw)).status_code == 200
    # Expired: context still returned (flagged expired), plane says 403.
    _expire(db, raw, kid)
    ctx = key_engine.authenticate(db, raw)
    assert ctx is not None and ctx.is_expired() is True
    r = client.get(MODELS_PROBE, headers=auth_headers(raw))
    assert r.status_code == 403 and "expired" in r.json()["error"]["message"], r.text
    assert "Traceback" not in r.text and raw not in r.text


def test_public_ip_blocked_is_403_not_401(
    client: TestClient, db: Session, user_factory, provider_factory, model_factory,
) -> None:
    """An IP-blocked key is recognized (403 ip_blocked), not unknown (401).

    Under TestClient the direct peer is untrusted, so XFF is ignored and the
    peer identity is evaluated against the rules.
    """
    user_factory()
    p = provider_factory("IPProbe")
    model_factory(p["id"])
    raw, _ = raw_key(client, ip_rules=[{"type": "deny", "cidr": "0.0.0.0/0"}])
    r = client.get(MODELS_PROBE, headers=auth_headers(raw))
    assert r.status_code == 403, r.text
    assert "IP rules" in r.json()["error"]["message"]


def test_chat_plane_oracle_404_for_disabled_and_expired(
    client: TestClient, db: Session, user_factory, provider_factory, model_factory,
) -> None:
    from tollms.api.gateway import service as gw_service
    from tollms.core.exceptions import NotFoundError

    user = user_factory()
    p = provider_factory("ChatProbe")
    m = model_factory(p["id"])
    raw, kid = raw_key(client)
    key = db.get(ApiKey, uuid.UUID(kid))
    allowed = gw_service._eligible_models(db, key, uuid.UUID(user["id"]))
    assert [str(x.id) for x in allowed] == [m["id"]]
    # Disabled key: 404 oracle, never 403 (existence must not leak).
    _disable(client, kid)
    with pytest.raises(NotFoundError):
        gw_service._require_chat_key(db, uuid.UUID(kid), uuid.UUID(user["id"]))
    _disable(client, kid, enabled=True)
    gw_service._require_chat_key(db, uuid.UUID(kid), uuid.UUID(user["id"]))
    # Expired key: same 404 oracle.
    _expire(db, raw, kid)
    with pytest.raises(NotFoundError):
        gw_service._require_chat_key(db, uuid.UUID(kid), uuid.UUID(user["id"]))


def test_wrong_owner_key_is_404_in_chat_plane(
    client: TestClient, db: Session, user_factory,
) -> None:
    from tollms.api.gateway import service as gw_service
    from tollms.core.exceptions import NotFoundError

    user_factory("chat-owner@tollma.ai")
    _, kid = raw_key(client, name="victim-key")
    intruder = mkuser("chat-intruder")
    intruder_id = intruder.get("/auth/me").json()["id"]
    with pytest.raises(NotFoundError):
        gw_service._require_chat_key(db, uuid.UUID(kid), uuid.UUID(intruder_id))
