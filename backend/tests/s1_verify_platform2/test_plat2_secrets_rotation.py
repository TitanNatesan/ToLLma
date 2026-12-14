"""Part 8 PLATFORM-GAPS: secrets rotation + access-audit trail.

FUN-AGT-009 names versioned secrets + rotate + access audit; the executor
surface under test is `services/secrets/resolution.py` (owned) driven through
the HTTP secrets API (read-only neighbour) and directly for executor paths:

* rotate bumps the version pointer and keeps every prior version row
  (immutable history — old material still decrypts from its own row);
* every resolve AND every rotate appends an access event carrying purpose
  only — plaintext material never appears in events or API payloads;
* the executor resolve follows the CURRENT pointer after rotation;
* resolving a tampered pointer (missing version row) is a 404, not a leak;
* deleted secrets are unresolvable/unrotatable; strangers get 404 on
  read/rotate/access-events.
"""

import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

import tollms.models.secrets  # noqa: F401 — register tables
from tollms.core import crypto
from tollms.core.exceptions import NotFoundError
from apps.platform_app.main import app
from tollms.models.secrets import Secret, SecretAccessEvent, SecretVersion
from tollms.services.secrets import resolution


def _mkuser(tag: str) -> TestClient:
    c = TestClient(app)
    email = f"p2-sec-{tag}-{uuid.uuid4().hex[:8]}@tollma.ai"
    r = c.post("/auth/signup", json={"email": email, "password": "Password123",
                                    "age_confirmed": True})
    assert r.status_code == 200, r.text
    token = r.json().get("debug_verification_token")
    if token:
        assert c.get("/auth/verify", params={"token": token}).status_code == 200
    return c


def _create(c: TestClient, name: str, material: str) -> dict:
    r = c.post("/api/v1/secrets", json={"name": name, "kind": "tool", "material": material})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["masked_hint"] == "****"
    assert material not in r.text  # write-only: never echoed
    return body


def _version_rows(db: Session, secret_id: uuid.UUID) -> list:
    return list(db.scalars(select(SecretVersion).where(
        SecretVersion.secret_id == secret_id).order_by(SecretVersion.version_no)).all())


def test_rotate_bumps_pointer_and_keeps_history(client: TestClient, db: Session) -> None:
    c = _mkuser("hist")
    created = _create(c, "hist-secret", "first-material")
    sid = uuid.UUID(created["id"])
    assert created["current_version_no"] == 1

    rotated = c.post(f"/api/v1/secrets/{sid}/rotate", json={"material": "second-material"}).json()
    assert rotated["current_version_no"] == 2
    assert rotated["masked_hint"] == "****"

    rows = _version_rows(db, sid)
    assert [r.version_no for r in rows] == [1, 2]
    assert json.loads(crypto.decrypt(rows[0].encrypted_blob))["material"] == "first-material"
    assert json.loads(crypto.decrypt(rows[1].encrypted_blob))["material"] == "second-material"


def test_executor_resolve_follows_current_pointer_and_audits(client: TestClient, db: Session) -> None:
    c = _mkuser("exec")
    me = c.get("/auth/me").json()
    created = _create(c, "exec-secret", "alpha-material")
    sid = uuid.UUID(created["id"])
    c.post(f"/api/v1/secrets/{sid}/rotate", json={"material": "beta-material"})

    before = db.scalar(select(func.count()).select_from(SecretAccessEvent).where(
        SecretAccessEvent.secret_id == sid))
    material = resolution.resolve_secret_material(
        db, secret_id=sid, actor_user_id=uuid.UUID(me["id"]),
        purpose={"action": "tool_call", "run_id": str(uuid.uuid4())})
    assert material == "beta-material"
    after = db.scalar(select(func.count()).select_from(SecretAccessEvent).where(
        SecretAccessEvent.secret_id == sid))
    assert after == before + 1

    event = db.scalars(select(SecretAccessEvent).where(
        SecretAccessEvent.secret_id == sid).order_by(SecretAccessEvent.created_at.desc())).first()
    assert event is not None
    assert event.purpose.get("action") == "tool_call"
    assert "beta-material" not in json.dumps(event.purpose)
    assert "alpha-material" not in json.dumps(event.purpose)


def test_executor_rotate_audits_and_missing_version_404(client: TestClient, db: Session) -> None:
    c = _mkuser("execrot")
    me = c.get("/auth/me").json()
    created = _create(c, "execrot-secret", "one-material")
    sid = uuid.UUID(created["id"])

    meta = resolution.rotate_secret_material(
        db, secret_id=sid, material="two-material",
        actor_user_id=uuid.UUID(me["id"]))
    assert meta["current_version_no"] == 2
    assert meta["masked_hint"] == "****"
    assert "two-material" not in json.dumps(meta, default=str)

    secret = db.get(Secret, sid)
    assert secret is not None
    pointer, stored_max = secret.current_version_no, 2
    assert pointer == stored_max
    # Tamper the pointer past the newest row: executor must 404, never leak.
    secret.current_version_no = 99
    db.commit()
    with pytest.raises(NotFoundError):
        resolution.resolve_secret_material(
            db, secret_id=sid, actor_user_id=uuid.UUID(me["id"]),
            purpose={"action": "tool_call"})


def test_access_events_trail_lists_rotate_and_resolve_without_material(
    client: TestClient, db: Session
) -> None:
    c = _mkuser("trail")
    me = c.get("/auth/me").json()
    created = _create(c, "trail-secret", "trail-plain-aaa")
    sid = uuid.UUID(created["id"])
    c.post(f"/api/v1/secrets/{sid}/rotate", json={"material": "trail-plain-bbb"})
    resolution.resolve_secret_material(
        db, secret_id=sid, actor_user_id=uuid.UUID(me["id"]),
        purpose={"action": "tool_call", "run_id": str(uuid.uuid4())})

    r = c.get(f"/api/v1/secrets/{sid}/access-events")
    assert r.status_code == 200, r.text
    actions = [e["purpose"].get("action") for e in r.json()]
    assert "rotate" in actions and "tool_call" in actions
    assert "trail-plain-aaa" not in r.text
    assert "trail-plain-bbb" not in r.text


def test_deleted_secret_unresolvable_and_stranger_404(client: TestClient, db: Session) -> None:
    c = _mkuser("del")
    me = c.get("/auth/me").json()
    created = _create(c, "del-secret", "del-material")
    sid = uuid.UUID(created["id"])
    assert c.delete(f"/api/v1/secrets/{sid}").status_code == 204

    with pytest.raises(NotFoundError):
        resolution.resolve_secret_material(
            db, secret_id=sid, actor_user_id=uuid.UUID(me["id"]),
            purpose={"action": "tool_call"})
    with pytest.raises(NotFoundError):
        resolution.rotate_secret_material(
            db, secret_id=sid, material="x", actor_user_id=uuid.UUID(me["id"]))

    stranger = _mkuser("stranger")
    assert stranger.get(f"/api/v1/secrets/{sid}").status_code == 404
    assert stranger.post(f"/api/v1/secrets/{sid}/rotate",
                         json={"material": "zzz"}).status_code == 404
    assert stranger.get(f"/api/v1/secrets/{sid}/access-events").status_code == 404
