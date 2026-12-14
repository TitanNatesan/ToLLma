"""SEC-07: key-churn throttles (+ auth restore); reads stay unthrottled.

Baseline: create/delete/rotate/analytics/routing/decisions on /api/v1/keys
(keys/router.py:71,:109,:119,:165,:185,:197) and POST /auth/restore
(auth/router.py:229) carry rate_limit.limit Depends inheriting the auth window
(60 hits / 60s per IP, core/config.py:117-118); reads (list/get/update/
policy/ip-rules/model-permissions/routing-get) plus logout/me carry none.
429s carry Retry-After (core/exceptions.py:247-248).

No live hammering: 60 hits/IP would be slow/flaky, so the window is proven
against the limiter unit with a low monkeypatched budget, and the 429 shape
is proven over HTTP with a forced deny.
"""

import asyncio
import uuid

import pytest
from fastapi import Request
from fastapi.testclient import TestClient

from tollms.core import rate_limit
from tollms.core.exceptions import TooManyRequestsError
from apps.platform_app.main import app


def _flat_routes(routes):
    """Same flattening as tests/test_audit_trustabuse.py:265."""
    for r in routes:
        orig = getattr(r, "original_router", None)
        if orig is not None:
            yield from _flat_routes(getattr(orig, "routes", []))
            continue
        sub = getattr(r, "routes", None)
        if sub:
            yield from _flat_routes(sub)
        else:
            yield r


def _find(method: str, path: str):
    for r in _flat_routes(app.routes):
        if method in (getattr(r, "methods", None) or set()) and getattr(r, "path", "") == path:
            return r
    raise AssertionError(f"route {method} {path} not found")


def _limit_scopes(route) -> list:
    """Scopes of the tollms.core.rate_limit Depends on a route.

    limit(scope) returns a `_dependency` closure over (scope, max_attempts,
    window_seconds) (core/rate_limit.py:115-131), so the scope is read back
    out of the closure cells; a non-closure rate-limit dep reports a marker.
    """
    scopes = []
    for dep in getattr(getattr(route, "dependant", None), "dependencies", []) or []:
        call = getattr(dep, "call", None)
        if getattr(call, "__module__", "") != "tollms.core.rate_limit":
            continue
        scope = "<rate-limit>"
        try:
            bound = dict(
                zip(getattr(call, "__code__", None).co_freevars,
                    [c.cell_contents for c in (getattr(call, "__closure__", None) or [])])
            )
            if isinstance(bound.get("scope"), str):
                scope = bound["scope"]
        except Exception:
            pass
        scopes.append(scope)
    return scopes


def _fake_request(ip: str = "127.0.0.1") -> Request:
    return Request({
        "type": "http", "method": "GET", "path": "/", "headers": [],
        "client": (ip, 50000), "server": ("testserver", 80), "scheme": "http",
    })


# --- 1. churn endpoints carry their limit dependency ---------------------------


def test_keys_churn_endpoints_carry_limit_dependency() -> None:
    churn = [
        ("POST", "/api/v1/keys", "keys:create"),  # keys/router.py:71
        ("DELETE", "/api/v1/keys/{key_id}", "keys:delete"),  # keys/router.py:109
        ("POST", "/api/v1/keys/{key_id}/rotate", "keys:rotate"),  # keys/router.py:119
        ("GET", "/api/v1/keys/{key_id}/analytics", "keys:analytics"),  # keys/router.py:165
        ("PATCH", "/api/v1/keys/{key_id}/routing", "keys:routing"),  # keys/router.py:185
        ("GET", "/api/v1/keys/{key_id}/routing/decisions", "keys:decisions"),  # keys/router.py:197
    ]
    assert len(churn) == 6
    for method, path, scope in churn:
        assert scope in _limit_scopes(_find(method, path)), (method, path)


def test_auth_restore_carries_limit_dependency() -> None:
    assert "auth:restore" in _limit_scopes(_find("POST", "/auth/restore"))  # auth/router.py:229


# --- 2. reads (+ logout/me) carry no limit dependency --------------------------


def test_keys_reads_and_session_endpoints_carry_no_limit() -> None:
    reads = [
        ("GET", "/api/v1/keys"),
        ("GET", "/api/v1/keys/{key_id}"),
        ("PATCH", "/api/v1/keys/{key_id}"),
        ("PUT", "/api/v1/keys/{key_id}/policy"),
        ("PUT", "/api/v1/keys/{key_id}/ip-rules"),
        ("PUT", "/api/v1/keys/{key_id}/model-permissions"),
        ("GET", "/api/v1/keys/{key_id}/routing"),
        ("POST", "/auth/logout"),  # auth/router.py:201, no limit dep
        ("GET", "/auth/me"),  # auth/router.py:218, no limit dep
    ]
    for method, path in reads:
        assert _limit_scopes(_find(method, path)) == [], (method, path)


# --- 3. limiter unit: fixed window denies with Retry-After ---------------------


def test_fixed_window_denies_with_retry_after(client: TestClient) -> None:
    """Past the window: 429 + Retry-After (core/rate_limit.py:103-112)."""
    key = f"tollma:sec07:{uuid.uuid4().hex}:probe"
    asyncio.run(rate_limit.check_fixed_window(key=key, limit=2, window_seconds=60, scope="sec07"))
    asyncio.run(rate_limit.check_fixed_window(key=key, limit=2, window_seconds=60, scope="sec07"))
    with pytest.raises(TooManyRequestsError) as exc_info:
        asyncio.run(rate_limit.check_fixed_window(key=key, limit=2, window_seconds=60, scope="sec07"))
    denied = exc_info.value
    assert denied.status_code == 429
    assert denied.code.value == "RATE_LIMITED"
    assert denied.retry_after is not None and denied.retry_after > 0


def test_limit_dependency_inherits_auth_window(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """limit(scope) with no explicit max uses the auth window (rate_limit.py:119-127)."""
    from tollms.core.config import get_settings

    settings = get_settings()
    assert settings.auth_rate_limit_attempts == 60  # core/config.py:117
    assert settings.auth_rate_limit_window_seconds == 60  # core/config.py:118
    monkeypatch.setattr(settings, "auth_rate_limit_attempts", 2)
    monkeypatch.setattr(settings, "auth_rate_limit_window_seconds", 60)

    dep = rate_limit.limit(f"keys:sec07-{uuid.uuid4().hex}")
    bound = dict(zip(dep.__code__.co_freevars, [c.cell_contents for c in dep.__closure__]))
    assert bound.get("max_attempts") is None and bound.get("window_seconds") is None

    req = _fake_request()
    asyncio.run(dep(req))
    asyncio.run(dep(req))
    with pytest.raises(TooManyRequestsError) as exc_info:
        asyncio.run(dep(req))
    assert exc_info.value.retry_after is not None and exc_info.value.retry_after > 0


# --- 4. HTTP shape: denied churn is 429 + Retry-After; reads stay green --------


def test_keys_create_denied_shape_over_http(
    client: TestClient, user_factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    user_factory("sec07-throttle@tollma.ai")

    async def _deny(**kwargs):
        raise TooManyRequestsError("too many requests, please try again later", retry_after=7)

    monkeypatch.setattr(rate_limit, "check_fixed_window", _deny)
    denied = client.post("/api/v1/keys", json={"name": "churn"})
    assert denied.status_code == 429, denied.text
    assert denied.json()["error"]["code"] == "RATE_LIMITED"
    assert denied.headers.get("retry-after") == "7"  # exceptions.py:247-248


def test_keys_reads_legit_burst_green(client: TestClient, user_factory) -> None:
    user_factory("sec07-reads@tollma.ai")
    created = client.post("/api/v1/keys", json={"name": "burst"})
    assert created.status_code == 201, created.text
    key_id = created.json()["key"]["id"]
    for _ in range(10):
        assert client.get("/api/v1/keys").status_code == 200
        assert client.get(f"/api/v1/keys/{key_id}").status_code == 200
