"""KEK rotation drill (tester-owned, REQ-P0-03).

Simulated rotation against the isolated TEST DB only (TOLLMS_TEST_DB,
never prod): encrypt v1 -> CURRENT=v2 -> re-encrypt subset ->
decrypt-both -> status transitions (idle -> rotation_in_progress) ->
rollback (unset) -> v1 reads still work.

All non-v1 KEK material below is test-only, injected via monkeypatch;
no real secret is ever used. Serial, no new dependencies.
"""

import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

import tollms.models.provider  # noqa: F401 -- register tables
from tollms.api.providers import service as providers_service
from tollms.api.security import service as security_service
from tollms.core import crypto
from tollms.models.provider import Provider, ProviderType

V2_KID = "v2"
V2_SECRET = "test-only-kek-v2-secret-not-a-real-secret-0123456789"
_KEK_VARS = ("CREDENTIAL_KEKS", "CREDENTIAL_KEK_CURRENT", "CREDENTIAL_KEK_PREVIOUS")


def _clear(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in _KEK_VARS:
        monkeypatch.delenv(var, raising=False)


def test_kek_rotation_drill(
    client: TestClient, db: Session, user_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear(monkeypatch)
    user_factory()
    uid = uuid.UUID(client.get("/auth/me").json()["id"])

    # 1. Pre-rotation: idle, everything sealed under v1.
    status = security_service.kek_status(db=db)
    assert status["current_kid"] == "v1"
    assert status["rotation_state"] == "idle"
    blob_v1 = crypto.encrypt(json.dumps({"api_key": "drill-secret-1"}))
    assert crypto.kid_of(blob_v1) == "v1"
    provider = Provider(
        user_id=uid,
        name="kek-drill",
        provider_type=ProviderType.CUSTOM,
        credentials_encrypted=crypto.encrypt(json.dumps({"api_key": "drill-secret-1"})),
        credentials_kek_id=crypto.current_kid(),
    )
    db.add(provider)
    db.commit()

    # 2. Rotation window: CURRENT=v2 (PREVIOUS=v1 kept for fallback).
    monkeypatch.setenv("CREDENTIAL_KEKS", json.dumps({V2_KID: V2_SECRET}))
    monkeypatch.setenv("CREDENTIAL_KEK_CURRENT", V2_KID)
    monkeypatch.setenv("CREDENTIAL_KEK_PREVIOUS", "v1")
    assert crypto.current_kid() == V2_KID
    status = security_service.kek_status(db=db)
    assert status["current_kid"] == V2_KID
    assert status["previous_kid"] == "v1"
    assert status["rotation_state"] == "rotation_in_progress"
    assert status["providers_per_kek"] == {"v1": 1}

    # 3. Re-encrypt subset: the one provider row reseals under v2.
    assert providers_service.reencrypt_provider_credentials(db, provider) is True
    db.refresh(provider)
    assert crypto.kid_of(provider.credentials_encrypted) == V2_KID
    assert provider.credentials_kek_id == V2_KID

    # 4. Decrypt-both: stale v1 blob and resealed v2 row both read.
    assert json.loads(crypto.decrypt(blob_v1))["api_key"] == "drill-secret-1"
    assert json.loads(crypto.decrypt(provider.credentials_encrypted))["api_key"] == "drill-secret-1"
    status = security_service.kek_status(db=db)
    assert set(status["versions_present"]) >= {"v1", "v2"}
    assert status["secret_versions_per_kek"] == {}

    # 4b. Same window over HTTP: contract keys only, no key material on the wire.
    r = client.get("/api/v1/security/kek/status")
    assert r.status_code == 200, r.text
    assert set(r.json()) == set(status)
    assert V2_SECRET not in r.text

    # 5. Rollback: unset CURRENT/PREVIOUS (registry kept so the v2 row stays
    # readable). Mixed versions remain, so the state honestly stays
    # rotation_in_progress -- but every row still decrypts.
    monkeypatch.delenv("CREDENTIAL_KEK_CURRENT")
    monkeypatch.delenv("CREDENTIAL_KEK_PREVIOUS")
    assert crypto.current_kid() == "v1"
    assert json.loads(crypto.decrypt(blob_v1))["api_key"] == "drill-secret-1"
    assert json.loads(crypto.decrypt(provider.credentials_encrypted))["api_key"] == "drill-secret-1"
    rolled = security_service.kek_status(db=db)
    assert rolled["current_kid"] == "v1"
    assert rolled["rotation_state"] == "rotation_in_progress"

    # 6. No key material ever leaks via the status body.
    assert V2_SECRET not in str(rolled)
    assert "key_material" not in str(rolled).lower()
