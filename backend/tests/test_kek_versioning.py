"""SEC-03 mutation gates + SEC-04 versioned KEK (tester-owned).

SEC-03: POST /api/v1/model-repository/sync + POST .../map require
``require_active_user`` (router.py:125,131): unverified or deletion-pending
callers get 403 while verified-active callers pass. Reads
(stats/models/lookup) stay on ``get_current_user`` by recorded product
decision -- asserted reachable here, never restricted.

SEC-04: credential envelopes ``{kid, ct}`` (crypto.py): encrypt stamps the
current kid, legacy (unenveloped) blobs decrypt as v1, a previous KEK is
accepted as decrypt fallback during a rotation window, unknown/weak kids
fail closed, and lazy re-encrypt helpers reseal provider credentials and
secret versions without logging material.

KEY STILL FROZEN: SECRET_KEY remains the sole KEK -- the default kid is v1
and no rotation is performed. All non-v1 KEKs below are test-only values
injected via CREDENTIAL_KEKS monkeypatch; no real secret is ever used.
"""

import base64
import hashlib
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

import tollms.models.provider  # noqa: F401 -- register tables
import tollms.models.secrets  # noqa: F401 -- register tables
from tollms.api.providers import service as providers_service
from tollms.core import crypto
from tollms.core.config import get_settings
from tollms.models.provider import Provider, ProviderType
from tollms.models.secrets import Secret, SecretAccessEvent, SecretVersion
from tollms.models.user import User
from tollms.services.secrets import resolution

V2_KID = "v2"
V2_SECRET = "test-only-kek-v2-secret-not-a-real-secret-0123456789"


def _clear_kek_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("CREDENTIAL_KEKS", "CREDENTIAL_KEK_CURRENT", "CREDENTIAL_KEK_PREVIOUS"):
        monkeypatch.delenv(var, raising=False)


def _use_v2(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CREDENTIAL_KEKS", json.dumps({V2_KID: V2_SECRET}))
    monkeypatch.setenv("CREDENTIAL_KEK_CURRENT", V2_KID)


def _v1_fernet() -> Fernet:
    digest = hashlib.sha256(get_settings().secret_key.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


# --- SEC-03: mutation gates -------------------------------------------------


def test_sync_and_map_reject_unverified_403_and_open_after_verify(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    r = client.post(
        "/auth/signup",
        json={"email": "kek-unv@tollma.ai", "password": "Password123", "age_confirmed": True},
    )
    assert r.status_code == 200, r.text
    assert r.json()["user"]["email_verified"] is False

    # Reads stay reachable for unverified callers (product decision: no read-tier change).
    assert client.get("/api/v1/model-repository/stats").status_code == 200
    # Mutations are gated: unverified -> 403 (not 401: the session itself is valid).
    assert client.post("/api/v1/model-repository/sync").status_code == 403
    assert client.post("/api/v1/model-repository/map", json={"model_ids": []}).status_code == 403

    # Verify -> gates open. Sync fetch explodes offline; fail-closed service still 200s.
    token = r.json()["debug_verification_token"]
    assert client.get("/auth/verify", params={"token": token}).status_code == 200
    monkeypatch.setattr(
        "tollms.services.model_repository.sync.ModelsDevSourceAdapter.fetch",
        lambda self: (_ for _ in ()).throw(RuntimeError("offline")),
    )
    assert client.post("/api/v1/model-repository/sync").status_code == 200
    ok = client.post("/api/v1/model-repository/map", json={"model_ids": []})
    assert ok.status_code == 200, ok.text
    assert ok.json() == {"mapped": []}


def test_sync_and_map_reject_pending_deletion_403(
    client: TestClient, db: Session, user_factory
) -> None:
    user_factory()
    me = client.get("/auth/me").json()
    assert client.post("/api/v1/model-repository/map", json={"model_ids": []}).status_code == 200

    user = db.get(User, uuid.UUID(me["id"]))
    assert user is not None
    user.deletion_scheduled_for = datetime.now(timezone.utc) + timedelta(days=30)
    db.commit()

    assert client.post("/api/v1/model-repository/map", json={"model_ids": []}).status_code == 403
    assert client.post("/api/v1/model-repository/sync").status_code == 403
    # Reads stay reachable while pending deletion (get_current_user bars only deleted/inactive).
    assert client.get("/api/v1/model-repository/stats").status_code == 200

    user.deletion_scheduled_for = None
    db.commit()
    assert client.post("/api/v1/model-repository/map", json={"model_ids": []}).status_code == 200


# --- SEC-04: versioned KEK --------------------------------------------------


def test_key_still_frozen_secret_key_is_sole_kek(monkeypatch: pytest.MonkeyPatch) -> None:
    """KEY STILL FROZEN: with no rotation configured the default kid is v1,
    no previous KEK is accepted, and no non-v1 KEK exists (encrypt under any
    other kid fails) -- SECRET_KEY stays the only KEK in play."""
    _clear_kek_env(monkeypatch)
    assert crypto.current_kid() == crypto.DEFAULT_KID == "v1"
    assert crypto.previous_kid() is None
    with pytest.raises(ValueError):
        crypto.encrypt("x", kid="v2")
    blob = crypto.encrypt("frozen-check")
    assert crypto.kid_of(blob) == "v1"
    assert crypto.decrypt(blob) == "frozen-check"


def test_encrypt_stamps_kid_envelope_and_roundtrips(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_kek_env(monkeypatch)
    blob = crypto.encrypt(json.dumps({"api_key": "sk-live-1"}))
    env = json.loads(blob)
    assert set(env) == {"kid", "ct"}
    assert env["kid"] == "v1"
    assert "sk-live-1" not in blob
    assert json.loads(crypto.decrypt(blob))["api_key"] == "sk-live-1"
    assert crypto.kid_of(blob) == "v1"
    assert crypto.needs_reencrypt(blob) is False

    _use_v2(monkeypatch)
    assert crypto.needs_reencrypt(blob) is True
    blob2 = crypto.encrypt("v2-sealed")
    assert crypto.kid_of(blob2) == V2_KID
    assert crypto.needs_reencrypt(blob2) is False
    assert crypto.decrypt(blob2) == "v2-sealed"
    # v1 blob still decrypts after a rotation is configured (no data rewrite).
    assert json.loads(crypto.decrypt(blob))["api_key"] == "sk-live-1"


def test_legacy_blob_decrypts_as_v1(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pre-envelope (raw Fernet) blobs sealed by the SECRET_KEY-derived key
    are treated as v1."""
    _clear_kek_env(monkeypatch)
    legacy = _v1_fernet().encrypt(b"legacy-plaintext").decode()
    assert not legacy.lstrip().startswith("{")
    assert crypto.kid_of(legacy) == "v1"
    assert crypto.decrypt(legacy) == "legacy-plaintext"
    assert crypto.needs_reencrypt(legacy) is False

    _use_v2(monkeypatch)
    assert crypto.needs_reencrypt(legacy) is True
    assert crypto.decrypt(legacy) == "legacy-plaintext"


def test_previous_key_fallback_and_closed_without_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """Rotation-window retry: a blob whose envelope KEK cannot open it is
    retried against CREDENTIAL_KEK_PREVIOUS; without a previous KEK it fails
    closed instead."""
    _use_v2(monkeypatch)
    mislabeled = json.dumps({"kid": V2_KID, "ct": _v1_fernet().encrypt(b"fallback-ok").decode()})
    with pytest.raises(ValueError):
        crypto.decrypt(mislabeled)
    monkeypatch.setenv("CREDENTIAL_KEK_PREVIOUS", "v1")
    assert crypto.decrypt(mislabeled) == "fallback-ok"


def test_unknown_and_weak_kids_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_kek_env(monkeypatch)
    with pytest.raises(ValueError, match="unknown credential key id: nope"):
        crypto.decrypt(json.dumps({"kid": "nope", "ct": "gAAAAABbogus"}))
    with pytest.raises(ValueError, match="cannot decrypt credentials"):
        crypto.decrypt("definitely-not-a-token")
    with pytest.raises(ValueError, match="cannot decrypt credentials"):
        crypto.decrypt(json.dumps({"kid": 42, "ct": "x"}))

    # Tampered envelope ciphertext fails closed without naming the secret.
    blob = crypto.encrypt("tamper-material-abc")
    env = json.loads(blob)
    bad_ct = ("A" if not env["ct"].startswith("A") else "B") + env["ct"][1:]
    with pytest.raises(ValueError) as exc_info:
        crypto.decrypt(json.dumps({"kid": "v1", "ct": bad_ct}))
    assert "tamper-material-abc" not in str(exc_info.value)


def test_provider_lazy_reencrypt_reseals_under_current_kek(
    client: TestClient, db: Session, user_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_kek_env(monkeypatch)
    user_factory()
    uid = uuid.UUID(client.get("/auth/me").json()["id"])
    provider = Provider(
        user_id=uid,
        name="kek-reenc",
        provider_type=ProviderType.CUSTOM,
        credentials_encrypted=crypto.encrypt(json.dumps({"api_key": "sekrit-1"})),
        credentials_kek_id=crypto.current_kid(),
    )
    db.add(provider)
    db.commit()
    assert crypto.kid_of(provider.credentials_encrypted) == "v1"

    _use_v2(monkeypatch)
    assert providers_service.reencrypt_provider_credentials(db, provider) is True
    db.refresh(provider)
    assert crypto.kid_of(provider.credentials_encrypted) == V2_KID
    assert provider.credentials_kek_id == V2_KID
    assert json.loads(crypto.decrypt(provider.credentials_encrypted))["api_key"] == "sekrit-1"
    assert providers_service.reencrypt_provider_credentials(db, provider) is False


def _mk_secret(db: Session, uid: uuid.UUID, material: str) -> Secret:
    secret = Secret(
        owner_user_id=uid,
        name=f"kek-{uuid.uuid4().hex[:8]}",
        kind="tool",
        current_version_no=1,
        created_by=uid,
    )
    db.add(secret)
    db.flush()
    db.add(
        SecretVersion(
            secret_id=secret.id,
            version_no=1,
            encrypted_blob=crypto.encrypt(json.dumps({"material": material})),
            kek_id="v1",
            created_by=uid,
        )
    )
    db.commit()
    return secret


def test_secret_resolve_reencrypt_stale_appends_version(
    client: TestClient, db: Session, user_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_kek_env(monkeypatch)
    user_factory()
    uid = uuid.UUID(client.get("/auth/me").json()["id"])
    secret = _mk_secret(db, uid, "mat-1")

    # Default reads stay pure: no rotation-shaped insert.
    assert resolution.resolve_secret_material(
        db, secret_id=secret.id, actor_user_id=uid, purpose={"action": "tool_call"}
    ) == "mat-1"
    assert (
        db.scalar(
            select(func.count())
            .select_from(SecretVersion)
            .where(SecretVersion.secret_id == secret.id)
        )
        == 1
    )

    _use_v2(monkeypatch)
    assert resolution.resolve_secret_material(
        db, secret_id=secret.id, actor_user_id=uid,
        purpose={"action": "tool_call"}, reencrypt_stale=True,
    ) == "mat-1"
    rows = list(
        db.scalars(
            select(SecretVersion)
            .where(SecretVersion.secret_id == secret.id)
            .order_by(SecretVersion.version_no)
        ).all()
    )
    assert [r.version_no for r in rows] == [1, 2]
    assert rows[0].kek_id == "v1" and rows[1].kek_id == V2_KID
    assert json.loads(crypto.decrypt(rows[1].encrypted_blob))["material"] == "mat-1"
    db.refresh(secret)
    assert secret.current_version_no == 2
    purposes = [
        json.dumps(e.purpose)
        for e in db.scalars(
            select(SecretAccessEvent).where(SecretAccessEvent.secret_id == secret.id)
        ).all()
    ]
    assert any('"reencrypt"' in p for p in purposes)
    assert not any("mat-1" in p for p in purposes)


def test_no_secret_logging_on_decrypt_paths(
    client: TestClient,
    db: Session,
    user_factory,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    _clear_kek_env(monkeypatch)
    user_factory()
    uid = uuid.UUID(client.get("/auth/me").json()["id"])
    material = "no-log-material-zzz-12345"
    env = json.loads(crypto.encrypt(json.dumps({"material": material})))
    bad_ct = ("A" if not env["ct"].startswith("A") else "B") + env["ct"][1:]
    provider = Provider(
        user_id=uid,
        name="kek-nolog",
        provider_type=ProviderType.CUSTOM,
        credentials_encrypted=json.dumps({"kid": "v1", "ct": bad_ct}),
    )
    db.add(provider)
    db.commit()

    with caplog.at_level(logging.INFO):
        assert providers_service.masked_credentials(provider) == {}
        with pytest.raises(ValueError):
            crypto.decrypt(json.dumps({"kid": "mystery", "ct": "x"}))
    assert str(provider.id) in caplog.text  # auditable by id ...
    assert material not in caplog.text  # ... but never by material
    assert get_settings().secret_key not in caplog.text
    assert V2_SECRET not in caplog.text
