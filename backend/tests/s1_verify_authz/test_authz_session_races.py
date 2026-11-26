"""Session rotation races + refresh/logout lifecycle (AUTHZ gap: rotation races).

Refresh rotation is read-modify-write on the session record: any interleaving
must fail closed (401 + family revoked), never mint two live refresh tokens.
"""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tollms.core.exceptions import AuthenticationError


def _sync(coro):
    from tollms.services.cache.manager import call_sync_strict

    return call_sync_strict(coro)


def _login_pair(db: Session, email: str):
    from tollms.api.auth import service as auth_service

    async def _go():
        return await auth_service.login(
            db, email, "Password123", user_agent="t", ip="127.0.0.1")

    return _sync(_go())


def _refresh(db: Session, refresh_token: str):
    from tollms.api.auth import service as auth_service

    async def _go():
        return await auth_service.refresh(db, refresh_token)

    return _sync(_go())


def test_double_refresh_reuse_revokes_family(
    client: TestClient, db: Session, user_factory,
) -> None:
    """Second use of a rotated refresh token kills the whole family."""
    from tollms.core import sessions as session_mod

    user_factory("race-a@tollma.ai")
    _, _, refresh, sid = _login_pair(db, "race-a@tollma.ai")
    _, _, new_refresh = _refresh(db, refresh)
    assert new_refresh != refresh
    # Reuse of the already-rotated token: family revoked, both tokens dead.
    with pytest.raises(AuthenticationError):
        _refresh(db, refresh)
    with pytest.raises(AuthenticationError):
        _refresh(db, new_refresh)
    assert _sync(session_mod.get_session(sid)) is None


def test_refresh_after_logout_is_reuse_and_revokes(
    client: TestClient, db: Session, user_factory,
) -> None:
    """Refresh presented after logout: unknown session -> family revoked."""
    from tollms.core import sessions as session_mod

    user_factory("race-b@tollma.ai")
    _, _, refresh, sid = _login_pair(db, "race-b@tollma.ai")
    _sync(session_mod.destroy_session(sid))  # logout
    with pytest.raises(AuthenticationError):
        _refresh(db, refresh)
    # Family gone: nothing left to resurrect.
    with pytest.raises(AuthenticationError):
        _refresh(db, refresh)


def test_racing_rotations_leave_no_live_lineage(
    client: TestClient, db: Session, user_factory,
) -> None:
    """Two rotations on the same token (sequential simulation of the race):
    the first wins, the second is reuse -> whole family revoked. Never two
    live refresh lineages."""
    from tollms.core import sessions as session_mod

    user_factory("race-c@tollma.ai")
    _, _, refresh, sid = _login_pair(db, "race-c@tollma.ai")
    results = []
    for _ in range(2):
        try:
            _, _, rotated = _refresh(db, refresh)
            results.append(("ok", rotated))
        except AuthenticationError as exc:
            results.append(("denied", str(exc)))
    assert sorted(k for k, _ in results) == ["denied", "ok"], results
    winner_refresh = next(v[1] for v in results if v[0] == "ok")
    with pytest.raises(AuthenticationError):
        _refresh(db, winner_refresh)
    assert _sync(session_mod.get_session(sid)) is None


def test_access_token_dies_with_session_but_survives_rotation(
    client: TestClient, db: Session, user_factory,
) -> None:
    """Rotation keeps the session (access stays valid); logout kills it."""
    from tollms.core import sessions as session_mod

    user_factory("race-d@tollma.ai")
    user, access, refresh, sid = _login_pair(db, "race-d@tollma.ai")
    me_r = client.get("/auth/me", headers={"Authorization": f"Bearer {access}"})
    assert me_r.status_code == 200, me_r.text
    _refresh(db, refresh)  # rotate: session persists
    assert _sync(session_mod.get_session(sid)) is not None
    me_r = client.get("/auth/me", headers={"Authorization": f"Bearer {access}"})
    assert me_r.status_code == 200, me_r.text
    _sync(session_mod.destroy_session(sid))  # logout
    me_r = client.get("/auth/me", headers={"Authorization": f"Bearer {access}"})
    assert me_r.status_code == 401, me_r.text
