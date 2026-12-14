"""IP-rule spoofing via X-Forwarded-For (AUTHZ gap: XFF spoofing).

Policy: XFF is honored ONLY behind a trusted direct peer (loopback/private or
TRUSTED_PROXIES). An untrusted peer forging XFF must never elect the client
identity — key IP rules fail closed, and the auth flood guard cannot be
rotated by forging XFF.
"""

from fastapi import Request
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tollms.core import rate_limit, sessions



def _req(peer: str | None, headers: dict | None = None) -> Request:
    scope = {"type": "http", "headers": [
        (k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]}
    if peer is not None:
        scope["client"] = (peer, 50000)
    return Request(scope)


def test_gateway_client_ip_matrix() -> None:
    # Trusted peers: leftmost XFF wins.
    assert sessions.gateway_client_ip(_req("127.0.0.1", {"x-forwarded-for": "9.9.9.9"})) == "9.9.9.9"
    assert sessions.gateway_client_ip(_req("10.0.0.5", {"x-forwarded-for": "1.1.1.1, 2.2.2.2"})) == "1.1.1.1"
    # Untrusted public peer: forged XFF ignored, direct peer is the identity.
    assert sessions.gateway_client_ip(_req("8.8.8.8", {"x-forwarded-for": "9.9.9.9"})) == "8.8.8.8"
    # Unparseable peer (TestClient "testclient"): never trusts XFF.
    assert sessions.gateway_client_ip(_req("testclient", {"x-forwarded-for": "9.9.9.9"})) == "testclient"
    # X-Real-IP / Forwarded are never read; empty XFF falls back to the peer.
    spoof = {"x-forwarded-for": "", "x-real-ip": "9.9.9.9", "forwarded": "for=9.9.9.9"}
    assert sessions.gateway_client_ip(_req("10.0.0.5", spoof)) == "10.0.0.5"
    # Empty peer never elects XFF (fail-closed when the key has IP rules).
    assert sessions.gateway_client_ip(_req(None, {"x-forwarded-for": "9.9.9.9"})) == ""


def test_rate_limit_client_ip_ignores_xff_from_untrusted_peer() -> None:
    """Regression for the XFF-rotation bypass: the flood-guard key source
    honors XFF only behind a trusted peer, matching `gateway_client_ip`."""
    assert rate_limit.client_ip(_req("testclient", {"x-forwarded-for": "1.2.3.4"})) == "testclient"
    assert rate_limit.client_ip(_req("8.8.8.8", {"x-forwarded-for": "1.2.3.4"})) == "8.8.8.8"
    assert rate_limit.client_ip(_req("127.0.0.1", {"x-forwarded-for": "1.2.3.4"})) == "1.2.3.4"
    assert rate_limit.client_ip(_req(None, {"x-forwarded-for": "1.2.3.4"})) == "unknown"


def test_xff_rotation_does_not_bypass_auth_flood_guard(
    client: TestClient, db: Session, user_factory,
) -> None:
    """Rotating X-Forwarded-For per request must not mint fresh flood-guard
    buckets: `forgot-password` (limit-only, no lockout) still trips 429."""
    from tollms.core.config import get_settings

    user_factory("xff-guard@tollma.ai")
    attempts = get_settings().auth_rate_limit_attempts
    statuses = set()
    for i in range(attempts + 5):
        r = client.post("/auth/forgot-password",
                        json={"email": "xff-guard@tollma.ai"},
                        headers={"x-forwarded-for": f"10.99.0.{i % 250 + 1}"})
        statuses.add(r.status_code)
    assert 429 in statuses, statuses
