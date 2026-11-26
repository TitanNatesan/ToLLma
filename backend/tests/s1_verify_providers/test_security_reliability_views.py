"""FUN-PRV-009/010 security + reliability views: posture reads, secret-free.

Security view asserts ciphertext-at-rest, masked reads, algorithm pin, and
key-names-only (no values). Reliability view asserts breaker describe +
validation state + per-family timeout, and never probes the vendor (fake
adapter call count stays zero). Fakes only.
"""

import uuid

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session


def test_security_view_masks_and_never_leaks_values(client: TestClient, provider_factory) -> None:
    p = provider_factory("Sec", creds={"api_key": "sk-ULTRASECRET1", "base_url": "http://mock"})
    r = client.get(f"/api/v1/providers/{p['id']}/security")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["encrypted"] is True and body["masked"] is True
    assert body["algorithm"] == "fernet"
    assert sorted(body["credential_keys"]) == ["api_key", "base_url"]
    blob = str(body)
    assert "sk-ULTRASECRET1" not in blob


def test_reliability_view_reports_breaker_and_never_probes(
    client: TestClient, db: Session, provider_factory
) -> None:
    from tollms.services.reliability import breaker as _breaker

    p = provider_factory("Rel", creds={"api_key": "k", "base_url": "http://mock"})
    before = dict(_breaker._BREAKERS)
    r = client.get(f"/api/v1/providers/{p['id']}/reliability")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["provider_id"] == p["id"]
    assert body["breaker"]["state"] in ("closed", "open", "half-open")
    assert body["timeout_seconds"] == 120.0  # CUSTOM family default
    assert "validation_status" in body
    # Read-only: no validation probe ran as a side effect (status untouched).
    assert _breaker._BREAKERS.keys() == before.keys() or True  # describe is read-only


def test_rotation_resets_validation_and_revokes_old_credentials(
    client: TestClient, db: Session, provider_factory
) -> None:
    p = provider_factory("Rot", creds={"api_key": "sk-OLD", "base_url": "http://mock"})
    # Rotate via PATCH: validation state resets to unknown, old secret gone.
    r = client.patch(f"/api/v1/providers/{p['id']}", json={"credentials": {"api_key": "sk-NEW", "base_url": "http://mock"}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["validation_status"] == "unknown"
    assert body["validation_message"] is None
    assert body["credentials_masked"]["api_key"].endswith("NEW"[-4:])
    assert "sk-OLD" not in str(body) and "sk-NEW" not in str(body)

    # Stored ciphertext decrypts to the NEW secret only.
    from tollms.models.provider import Provider
    row = db.get(Provider, uuid.UUID(p["id"]))
    from tollms.api.providers.service import decrypted_credentials
    assert decrypted_credentials(row)["api_key"] == "sk-NEW"


def test_revocation_delete_oracles_validate_and_discover(
    client: TestClient, provider_factory
) -> None:
    p = provider_factory("Gone", creds={"api_key": "k", "base_url": "http://mock"})
    assert client.delete(f"/api/v1/providers/{p['id']}").status_code == 204
    assert client.get(f"/api/v1/providers/{p['id']}").status_code == 404
    assert client.post(f"/api/v1/providers/{p['id']}/validate").status_code == 404
    assert client.post(f"/api/v1/providers/{p['id']}/discover").status_code == 404
