"""Secret redaction in responses/logs (AUTHZ gap: secret redaction).

Passwords, password hashes, raw API keys, key hashes, provider credentials,
and tokens must never appear in API responses, error bodies, or log records.
"""

import logging
import uuid

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tollms.services.api_keys import keys as key_engine

from ._helpers import MODELS_PROBE, auth_headers, mkuser, raw_key


def test_failed_login_logs_carry_no_password(
    client: TestClient, db: Session, user_factory, caplog,
) -> None:
    user_factory("redact-a@tollma.ai")
    with caplog.at_level(logging.INFO):
        r = client.post("/auth/login", json={
            "email": "redact-a@tollma.ai", "password": "WrongSecret123"})
    assert r.status_code in (401, 429), r.text
    blob = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "WrongSecret123" not in blob
    assert "wrongsecret123" not in blob.lower()


def test_auth_responses_carry_no_hash_or_secret(
    client: TestClient, db: Session, user_factory,
) -> None:
    user = user_factory("redact-b@tollma.ai")
    me = client.get("/auth/me").json()
    assert "password_hash" not in str(me).lower()
    blob = client.get("/openapi.json").text
    assert "password_hash" not in blob
    assert user["id"]


def test_provider_credentials_masked_in_reads(
    client: TestClient, db: Session, user_factory, provider_factory,
) -> None:
    user_factory("redact-c@tollma.ai")
    secret = f"sk-live-{uuid.uuid4().hex}"
    p = provider_factory("RedactProv", creds={"api_key": secret, "base_url": "http://mock"})
    body = client.get(f"/api/v1/providers/{p['id']}").json()
    assert secret not in str(body)
    listed = client.get("/api/v1/providers").json()
    assert secret not in str(listed)
    assert "sk-live" not in str(body).replace("***", "")


def test_key_material_never_rereturned(
    client: TestClient, db: Session, user_factory,
) -> None:
    user_factory("redact-d@tollma.ai")
    raw, kid = raw_key(client)
    key_hash = key_engine.hash_key(raw)
    for r in (
        client.get("/api/v1/keys"),
        client.get(f"/api/v1/keys/{kid}"),
        client.patch(f"/api/v1/keys/{kid}", json={"description": "d"}),
        client.get(f"{MODELS_PROBE}", headers=auth_headers("tma_sk_live_" + "0" * 48)),
    ):
        assert raw not in r.text and key_hash not in r.text, r.text[:500]


def test_safe_error_shape_leaks_no_material(
    client: TestClient, db: Session, user_factory,
) -> None:
    user_factory("redact-e@tollma.ai")
    raw, _ = raw_key(client)
    r = client.get(MODELS_PROBE, headers=auth_headers(raw[:-8]))
    assert r.status_code == 401, r.text
    body = r.json()
    assert set(body["error"]) >= {"code", "message", "retryable", "timestamp"}
    assert raw not in r.text
    assert "Traceback" not in r.text


def test_cross_user_key_rows_excluded_from_list(
    client: TestClient, db: Session, user_factory,
) -> None:
    user_factory("redact-f@tollma.ai")
    raw, kid = raw_key(client)
    intruder = mkuser("redact-intruder")
    rows = intruder.get("/api/v1/keys").json()
    assert kid not in [k["id"] for k in rows]
    assert raw not in intruder.get("/api/v1/keys").text
