"""Expired/disabled key states with exact codes (AUTHZ gap: 401/403/404 exact).

Public plane (`/v1/*`): unknown -> 401, disabled/expired/owner-blocked/IP -> 403.
In-app chat plane (`run_chat` key gate): every denial is a 404 oracle.
"""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tollms.models.api_key import ApiKey
from tollms.services.api_keys import keys as key_engine

from ._helpers import mkuser, raw_key


def _expire(db: Session, raw: str, kid: str) -> None:
    db.execute(ApiKey.__table__.update().where(ApiKey.id == uuid.UUID(kid)).values(
        expires_at=datetime.now(timezone.utc) - timedelta(days=1)))
    db.commit()
    key_engine.invalidate_context(key_engine.hash_key(raw))


def _disable(client: TestClient, kid: str, enabled: bool = False) -> None:
    r = client.patch(f"/api/v1/keys/{kid}", json={"enabled": enabled})
    assert r.status_code == 200, r.text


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
