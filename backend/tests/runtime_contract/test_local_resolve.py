"""BE-09 local resolve: LocalCredentialProvider + platform resolve route.

HTTP-only since the broker cutover (REQ-P0-01): ``provider:<uuid>`` refs
resolve via HTTP POST /internal/v1/credential/resolve (PLATFORM_BASE_URL
required, fail-closed 503 when unset). Hermetic: injectable ``http_client``
(httpx.MockTransport); the constructor-compat session_factory is retained
but unused. No TEST DB, no Valkey, no network, no real secrets (canned
sentinel material only).
"""
import asyncio
import json
import logging
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tollms.api.keys.internal import internal_router
from tollms.core.deps import get_db
from tollms.core.exceptions import (
    ForbiddenError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
    register_handlers,
)

from apps.runtime_app.credentials import LocalCredentialProvider, ResolvedCredentials
from apps.runtime_app.schemas import CredentialRef

from .conftest import TEST_TOKEN

PID_OK = "44444444-5555-4666-8777-888888888888"
PID_GONE = "44444444-5555-4666-8777-888888888881"
PID_GONE410 = "44444444-5555-4666-8777-888888888882"
PID_DENIED = "44444444-5555-4666-8777-888888888883"
PID_OOPS = "44444444-5555-4666-8777-888888888884"
PID_BADPAYLOAD = "44444444-5555-4666-8777-888888888885"
PID_BADJSON = "44444444-5555-4666-8777-888888888886"
SECRET_SENTINEL = "local-resolve-test-only-secret-xyz"
RESOLVE_PATH = "/internal/v1/credential/resolve"


def _provider(**overrides):
    from tollms.models.provider import ProviderType

    base = {
        "id": uuid.UUID(PID_OK),
        "is_deleted": False,
        "is_active": True,
        "provider_type": ProviderType.OPENAI,
        "credentials_encrypted": "unused-when-decrypt-mocked",
    }
    base.update(overrides)
    return SimpleNamespace(**base)


class _FakeSession:
    def __init__(self, provider):
        self._provider = provider

    def get(self, model, pid):
        if self._provider is not None and str(pid) == str(self._provider.id):
            return self._provider
        return None

    def close(self):
        pass


def _sessions(provider):
    return lambda: _FakeSession(provider)


def _local_ref(provider_id=PID_OK):
    return CredentialRef(
        ref=f"provider:{provider_id}",
        expires_at=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
    )


def _local_broker(handler):
    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport, base_url="http://platform")
    return LocalCredentialProvider(
        session_factory=_sessions(_provider()),
        platform_base_url="http://platform", service_token="tok",
        http_client=client,
    )


def _auth():
    return {"Authorization": f"Bearer {TEST_TOKEN}",
            "X-Service-Name": "provider-runtime"}


@pytest.fixture()
def resolve_client(monkeypatch):
    """Bare platform app: resolve route only, fake DB row, mocked decrypt."""
    import tollms.services.provider_health as provider_health_mod

    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TEST_TOKEN)
    monkeypatch.setattr(
        provider_health_mod, "decrypted_credentials",
        lambda provider: {"api_key": SECRET_SENTINEL},
    )
    app = FastAPI()
    register_handlers(app)
    app.include_router(internal_router)

    def _override():
        yield _FakeSession(_provider())

    app.dependency_overrides[get_db] = _override
    with TestClient(app) as client:
        yield client


# --- LocalCredentialProvider HTTP status mapping ---------------------------

def test_local_http_maps_statuses():
    seen: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        seen.append(payload)
        pid = payload["provider_id"]
        if pid == PID_GONE410:
            return httpx.Response(410, json={"detail": "consumed"})
        if pid == PID_GONE:
            return httpx.Response(404, json={"detail": "missing"})
        if pid == PID_DENIED:
            return httpx.Response(403, json={"detail": "nope"})
        if pid == PID_OOPS:
            return httpx.Response(500, json={"detail": "boom"})
        if pid == PID_BADPAYLOAD:
            return httpx.Response(200, json={"nope": True})
        if pid == PID_BADJSON:
            return httpx.Response(200, content=b"not-json{{{")
        return httpx.Response(
            200,
            json={"credentials": {"api_key": SECRET_SENTINEL},
                  "provider_type": "OPENAI", "provider_id": pid},
        )

    broker = _local_broker(handler)
    good = asyncio.run(
        broker.resolve(_local_ref(PID_OK), request_id="r", purpose="invoke")
    )
    assert isinstance(good, ResolvedCredentials)
    assert good.credentials == {"api_key": SECRET_SENTINEL}
    assert good.provider_type == "OPENAI"
    assert good.provider_id == PID_OK
    assert seen[0]["request_id"] == "r"
    assert seen[0]["purpose"] == "invoke"
    with pytest.raises(NotFoundError):
        asyncio.run(broker.resolve(_local_ref(PID_GONE), request_id="r", purpose="p"))
    with pytest.raises(NotFoundError):  # 410 maps same as 404
        asyncio.run(broker.resolve(_local_ref(PID_GONE410), request_id="r", purpose="p"))
    with pytest.raises(ForbiddenError):
        asyncio.run(broker.resolve(_local_ref(PID_DENIED), request_id="r", purpose="p"))
    with pytest.raises(ServiceUnavailableError):  # 500 -> 503 fail-closed
        asyncio.run(broker.resolve(_local_ref(PID_OOPS), request_id="r", purpose="p"))
    with pytest.raises(ServiceUnavailableError):  # bad payload -> 503
        asyncio.run(broker.resolve(_local_ref(PID_BADPAYLOAD), request_id="r", purpose="p"))
    with pytest.raises(ServiceUnavailableError):  # unparseable body -> 503
        asyncio.run(broker.resolve(_local_ref(PID_BADJSON), request_id="r", purpose="p"))


def test_local_http_sends_service_auth():
    seen: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(dict(request.headers))
        return httpx.Response(
            200,
            json={"credentials": {"api_key": SECRET_SENTINEL},
                  "provider_type": "OPENAI", "provider_id": PID_OK},
        )

    broker = _local_broker(handler)
    asyncio.run(broker.resolve(_local_ref(), request_id="r", purpose="p"))
    assert seen[0].get("authorization") == "Bearer tok"
    # M1 wire-identity pin: resolve path must identify as provider-runtime
    # with a version present (mirrors the redeem-path pin in
    # test_credential_broker_http.py).
    assert seen[0].get("x-service-name") == "provider-runtime", seen[0]
    assert seen[0].get("x-service-version"), seen[0]


def test_local_http_unreachable_fail_closed():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    broker = _local_broker(handler)
    with pytest.raises(ServiceUnavailableError):
        asyncio.run(broker.resolve(_local_ref(), request_id="r", purpose="p"))


def test_local_rejects_non_local_ref():
    broker = LocalCredentialProvider(session_factory=_sessions(_provider()))
    bad = CredentialRef(
        ref=f"vault:s3-cred:{'b' * 32}",
        expires_at=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
    )
    with pytest.raises(ValidationError):
        asyncio.run(broker.resolve(bad, request_id="r", purpose="p"))


def test_local_rejects_malformed_uuid():
    broker = LocalCredentialProvider(session_factory=_sessions(_provider()))
    bad = CredentialRef(
        ref="provider:not-a-uuid",
        expires_at=(datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
    )
    with pytest.raises(ValidationError):
        asyncio.run(broker.resolve(bad, request_id="r", purpose="p"))


# --- LocalCredentialProvider same-process seam ------------------------------

def test_same_process_resolves_via_platform_seam():
    """HTTP-only seam: platform resolve roundtrip over HTTP.

    Cutover semantics: the row read + canonical decrypt live platform-side;
    the runtime surfaces HTTP material verbatim. Constructor-compat:
    session_factory retained but unused (no DB runtime-side).
    """

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"credentials": {"api_key": SECRET_SENTINEL},
                  "provider_type": "OPENAI", "provider_id": PID_OK},
        )

    broker = _local_broker(handler)
    resolved = asyncio.run(broker.resolve(_local_ref(), request_id="r", purpose="p"))
    assert isinstance(resolved, ResolvedCredentials)
    assert resolved.credentials == {"api_key": SECRET_SENTINEL}
    assert resolved.provider_type == "OPENAI"
    assert resolved.provider_id == PID_OK


def test_same_process_unknown_provider_404():
    """Unknown provider is a server 404 over HTTP (session seam unused, even None)."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"detail": "missing"})

    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport, base_url="http://platform")
    broker = LocalCredentialProvider(
        session_factory=_sessions(None), platform_base_url="http://platform",
        service_token="tok", http_client=client,
    )
    with pytest.raises(NotFoundError):
        asyncio.run(broker.resolve(_local_ref(), request_id="r", purpose="p"))


def test_resolve_route_returns_material(resolve_client):
    resp = resolve_client.post(
        RESOLVE_PATH,
        json={"provider_id": PID_OK, "request_id": "req-resolve",
              "purpose": "invoke"},
        headers=_auth(),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["credentials"] == {"api_key": SECRET_SENTINEL}
    assert body["provider_type"] == "OPENAI"
    assert body["provider_id"] == PID_OK


def test_resolve_route_unknown_provider_404(resolve_client):
    resp = resolve_client.post(
        RESOLVE_PATH,
        json={"provider_id": str(uuid.uuid4()), "request_id": "r",
              "purpose": "p"},
        headers=_auth(),
    )
    assert resp.status_code == 404, resp.text
    assert resp.json()["error"]["code"] == "NOT_FOUND"
    assert "credentials" not in resp.json()
    # Gate-first ordering is intentional: without a provider-runtime identity
    # the same unknown-provider payload is 403 (gate) before 404 (lookup).
    no_svc = {"Authorization": f"Bearer {TEST_TOKEN}"}
    denied = resolve_client.post(
        RESOLVE_PATH,
        json={"provider_id": str(uuid.uuid4()), "request_id": "r",
              "purpose": "p"},
        headers=no_svc,
    )
    assert denied.status_code == 403, denied.text


def test_resolve_route_no_material_in_logs(resolve_client, caplog):
    with caplog.at_level(logging.INFO):
        resp = resolve_client.post(
            RESOLVE_PATH,
            json={"provider_id": PID_OK, "request_id": "req-log",
                  "purpose": "invoke"},
            headers=_auth(),
        )
    assert resp.status_code == 200, resp.text
    assert SECRET_SENTINEL not in caplog.text
    assert "req-log" in caplog.text  # purpose-only audit line still present


def test_resolve_route_auth_matrix(resolve_client, monkeypatch):
    payload = {"provider_id": PID_OK, "request_id": "req-auth",
               "purpose": "invoke"}
    assert resolve_client.post(RESOLVE_PATH, json=payload).status_code == 401
    bad = resolve_client.post(
        RESOLVE_PATH, json=payload, headers={"Authorization": "Bearer wrong"},
    )
    assert bad.status_code == 401
    # N-01 gate: valid token but missing/unknown/wrong-service identity -> 403
    # (gate fires before the provider lookup, so unknown-provider + no
    # identity is 403-before-404 by design).
    good_no_svc = {"Authorization": f"Bearer {TEST_TOKEN}"}
    r = resolve_client.post(RESOLVE_PATH, json=payload, headers=good_no_svc)
    assert r.status_code == 403, r.text
    assert r.json()["error"]["code"] == "FORBIDDEN"
    evil = {"Authorization": f"Bearer {TEST_TOKEN}",
            "X-Service-Name": "evil/9.9"}
    assert resolve_client.post(
        RESOLVE_PATH, json=payload, headers=evil).status_code == 403
    gw = {"Authorization": f"Bearer {TEST_TOKEN}",
          "X-Service-Name": "gateway"}
    assert resolve_client.post(
        RESOLVE_PATH, json=payload, headers=gw).status_code == 403
    monkeypatch.delenv("INTERNAL_SERVICE_TOKEN")
    missing = resolve_client.post(RESOLVE_PATH, json=payload, headers=_auth())
    assert missing.status_code == 503  # fail closed, never open


def test_resolve_provider_runtime_positive_pin(resolve_client):
    """Positive pin: provider-runtime identity resolves 200."""
    resp = resolve_client.post(
        RESOLVE_PATH,
        json={"provider_id": PID_OK, "request_id": "req-positive-pin",
              "purpose": "invoke"},
        headers=_auth(),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["credentials"] == {"api_key": SECRET_SENTINEL}


def test_local_unset_platform_url_fail_closed(monkeypatch):
    """No PLATFORM_BASE_URL -> 503 fail-closed (never a local row read)."""
    monkeypatch.delenv("PLATFORM_BASE_URL", raising=False)
    monkeypatch.delenv("PLATFORM_WORKSPACE_BASE_URL", raising=False)
    broker = LocalCredentialProvider(
        session_factory=_sessions(_provider()), platform_base_url="",
        service_token="tok",
    )
    with pytest.raises(ServiceUnavailableError):
        asyncio.run(broker.resolve(_local_ref(), request_id="r", purpose="p"))
