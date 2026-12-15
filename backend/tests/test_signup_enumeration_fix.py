"""DEF-QA-07 pins: signup does not enumerate emails and hides tokens in prod."""

import asyncio

import pytest
from sqlalchemy import func, select

from tollms.api.auth import service as auth_service
from tollms.core.config import get_settings
from tollms.models.user import User


def _signup(client, email: str, password: str = "Password123", **extra):
    payload = {"email": email, "password": password, "age_confirmed": True, **extra}
    return client.post("/auth/signup", json=payload)


def test_duplicate_signup_returns_generic_accepted_without_cookies(
    client, db, monkeypatch
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "environment", "local")
    sent: list[tuple[str, str]] = []

    def _capture(to: str, url: str) -> bool:
        sent.append((to, url))
        return True

    monkeypatch.setattr(auth_service, "send_verification_email", _capture)
    first = _signup(client, "dup@tollma.ai")
    assert first.status_code == 200, first.text
    assert first.json()["user"]["email"] == "dup@tollma.ai"
    assert len(sent) == 1
    sent.clear()
    count_before = db.scalar(select(func.count(User.id)))
    client.cookies.clear()

    dup = _signup(client, "dup@tollma.ai")
    assert dup.status_code == 200, dup.text
    body = dup.json()
    assert body["accepted"] is True
    assert body["verification_sent"] is True
    assert body["message"] == "If this email can be used, a verification link has been sent."
    assert "user" not in body
    assert "debug_verification_token" not in body
    assert "access_token" not in body
    assert "set-cookie" not in dup.headers
    assert client.cookies.get("access_token") is None
    assert sent == []
    assert db.scalar(select(func.count(User.id))) == count_before
    assert db.scalar(select(func.count(User.id)).where(User.email == "dup@tollma.ai")) == 1


def test_signup_integrity_error_race_returns_generic_and_rolls_back(
    client, db, monkeypatch
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "environment", "local")
    sent: list[tuple[str, str]] = []

    def _capture(to: str, url: str) -> bool:
        sent.append((to, url))
        return True

    monkeypatch.setattr(auth_service, "send_verification_email", _capture)
    first = _signup(client, "race@tollma.ai")
    assert first.status_code == 200, first.text
    sent.clear()
    client.cookies.clear()

    real_get_by_email = auth_service.get_by_email

    def _skip_precheck(db_, email):
        if auth_service.normalize_email(email) == "race@tollma.ai":
            return None
        return real_get_by_email(db_, email)

    monkeypatch.setattr(auth_service, "get_by_email", _skip_precheck)

    dup = _signup(client, "race@tollma.ai")
    assert dup.status_code == 200, dup.text
    body = dup.json()
    assert body["accepted"] is True
    assert body["verification_sent"] is True
    assert "user" not in body
    assert "debug_verification_token" not in body
    assert "access_token" not in body
    assert "set-cookie" not in dup.headers
    assert client.cookies.get("access_token") is None
    assert sent == []
    assert db.scalar(
        select(func.count(User.id)).where(User.email == "race@tollma.ai")
    ) == 1

    result = asyncio.run(auth_service.signup(
        db, "race@tollma.ai", "Password123", None, age_confirmed=True,
    ))
    assert result == (None, None, False)
    assert sent == []

    follow = _signup(client, "after-race@tollma.ai")
    assert follow.status_code == 200, follow.text
    assert follow.json()["user"]["email"] == "after-race@tollma.ai"
    assert len(sent) == 1 and sent[0][0] == "after-race@tollma.ai"
    db.expire_all()
    assert db.scalar(
        select(func.count(User.id)).where(User.email == "after-race@tollma.ai")
    ) == 1


def test_new_signup_nonprod_keeps_auth_response_and_flow(client, monkeypatch) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "environment", "local")
    r = _signup(client, "fresh@tollma.ai")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["user"]["email"] == "fresh@tollma.ai"
    assert body["user"]["email_verified"] is False
    assert body["debug_verification_token"]
    assert "access_token" in body
    assert "set-cookie" in r.headers

    verify = client.get("/auth/verify", params={"token": body["debug_verification_token"]})
    assert verify.status_code == 200, verify.text
    assert verify.json()["user"]["email_verified"] is True

    client.cookies.clear()
    login = client.post("/auth/login", json={"email": "fresh@tollma.ai", "password": "Password123"})
    assert login.status_code == 200, login.text
    assert login.json()["user"]["email_verified"] is True


def test_prod_new_signup_returns_generic_accepted_but_creates_user(
    client, db, monkeypatch
) -> None:
    settings = get_settings()
    monkeypatch.setattr(settings, "environment", "production")
    sent: list[tuple[str, str]] = []

    def _capture(to: str, url: str) -> bool:
        sent.append((to, url))
        return True

    monkeypatch.setattr(auth_service, "send_verification_email", _capture)
    r = _signup(client, "prod-new@tollma.ai")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["accepted"] is True
    assert body["verification_sent"] is True
    assert "user" not in body
    assert "debug_verification_token" not in body
    assert "access_token" not in body
    assert "set-cookie" not in r.headers
    assert client.cookies.get("access_token") is None
    assert len(sent) == 1 and sent[0][0] == "prod-new@tollma.ai"
    assert "/verify?token=" in sent[0][1]

    db.expire_all()
    user = db.scalar(select(User).where(User.email == "prod-new@tollma.ai"))
    assert user is not None and user.email_verified is False


@pytest.mark.parametrize("payload", [
    {"email": "not-an-email", "password": "Password123", "age_confirmed": True},
    {"email": "no-age@tollma.ai", "password": "Password123"},
    {"email": "no-age2@tollma.ai", "password": "Password123", "age_confirmed": False},
])
def test_signup_validation_still_422(client, payload) -> None:
    r = client.post("/auth/signup", json=payload)
    assert r.status_code == 422, r.text


def test_duplicate_email_validation_errors_still_422(client) -> None:
    first = _signup(client, "weak-dup@tollma.ai")
    assert first.status_code == 200, first.text
    weak = _signup(client, "weak-dup@tollma.ai", password="weakweak")
    assert weak.status_code == 422, weak.text
    assert weak.json()["error"]["code"] == "VALIDATION_ERROR"
    no_age = _signup(client, "weak-dup@tollma.ai", age_confirmed=False)
    assert no_age.status_code == 422, no_age.text
