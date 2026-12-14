"""ADR-11 credential broker tests: mint -> HTTP redeem (platform decrypts).

HTTP-only since the broker cutover (REQ-P0-01): hermetic fakeredis-backed
CacheManager for the mint store (no Valkey, no PG, no network) plus
httpx.MockTransport for the runtime HTTP redeem branch. The runtime never
reads the providers table and never decrypts -- platform_base_url is required
(fail-closed 503 when unset) and material arrives over HTTP.
"""

import logging
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import httpx
import pytest
from fakeredis.aioredis import FakeRedis
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tollms.api.keys.internal import (
    CREDENTIAL_REF_PREFIX,
    CREDENTIAL_REF_TTL_SECONDS,
    credref_cache_key,
    internal_router,
)
from tollms.core.exceptions import (
    ForbiddenError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
    register_handlers,
)
from tollms.services.cache.manager import CacheManager

from apps.runtime_app.credentials import BrokerCredentialProvider, ResolvedCredentials
from apps.runtime_app.main import create_app
from apps.runtime_app.schemas import CredentialRef

from .conftest import TEST_TOKEN, fake_probe_ok, invoke_body, make_adapter_factory

PROVIDER_ID = "22222222-3333-4444-8555-666666666666"
SECRET_SENTINEL = "broker-test-secret-material-xyz"


@pytest.fixture()
def fake_manager():
    return CacheManager(FakeRedis())


@pytest.fixture()
def mint_client(monkeypatch, fake_manager):
    """Bare app with only the platform mint route; store pinned to fakeredis."""
    import tollms.services.cache.manager as cache_manager_mod

    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TEST_TOKEN)
    monkeypatch.setattr(cache_manager_mod, "_manager", fake_manager)
    app = FastAPI()
    register_handlers(app)
    app.include_router(internal_router)
    with TestClient(app) as client:
        yield client


def _provider(**overrides):
    from tollms.models.provider import ProviderType

    base = {
        "id": uuid.UUID(PROVIDER_ID),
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


def _broker(provider=None, manager=None, **kw):
    return BrokerCredentialProvider(
        session_factory=_sessions(provider if provider is not None else _provider()),
        manager=manager,
        **kw,
    )


async def _mint(manager, provider_id=PROVIDER_ID, request_id="req-1"):
    from tollms.api.keys.internal import mint_credential_ref

    return await mint_credential_ref(
        uuid.UUID(provider_id), request_id=request_id, manager=manager,
    )


def _ref(ref, **overrides):
    payload = {
        "ref": ref,
        "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
    }
    payload.update(overrides)
    return CredentialRef(**payload)


# --- mint ---------------------------------------------------------------

def test_mint_shape_and_ttl(mint_client, fake_manager):
    import asyncio

    resp = mint_client.post(
        "/internal/v1/credential-mint",
        json={"provider_id": PROVIDER_ID, "request_id": "req-1", "purpose": "invoke"},
        headers={"Authorization": f"Bearer {TEST_TOKEN}",
                 "X-Service-Name": "gateway"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["credential_ref"].startswith(CREDENTIAL_REF_PREFIX)
    expires_at = datetime.fromisoformat(body["expires_at"])
    assert timedelta(seconds=50) < expires_at - datetime.now(timezone.utc) <= timedelta(
        seconds=CREDENTIAL_REF_TTL_SECONDS + 5
    )
    ttl = asyncio.run(fake_manager.ttl(credref_cache_key(body["credential_ref"])))
    assert ttl is not None and 0 < ttl <= CREDENTIAL_REF_TTL_SECONDS


def test_mint_auth_matrix(mint_client, monkeypatch):
    url = "/internal/v1/credential-mint"
    payload = {"provider_id": PROVIDER_ID, "request_id": "r", "purpose": "p"}
    assert mint_client.post(url, json=payload).status_code == 401
    bad = mint_client.post(
        url, json=payload, headers={"Authorization": "Bearer wrong"},
    )
    assert bad.status_code == 401
    # N-01 caller gate: valid token but missing/unknown/wrong-service -> 403
    good_no_svc = {"Authorization": f"Bearer {TEST_TOKEN}"}
    r = mint_client.post(url, json=payload, headers=good_no_svc)
    assert r.status_code == 403, r.text
    assert r.json()["error"]["code"] == "FORBIDDEN"
    evil = {"Authorization": f"Bearer {TEST_TOKEN}",
            "X-Service-Name": "evil/9.9"}
    assert mint_client.post(url, json=payload, headers=evil).status_code == 403
    rt = {"Authorization": f"Bearer {TEST_TOKEN}",
          "X-Service-Name": "provider-runtime"}
    assert mint_client.post(url, json=payload, headers=rt).status_code == 403
    monkeypatch.delenv("INTERNAL_SERVICE_TOKEN")
    assert mint_client.post(url, json=payload).status_code == 503  # fail closed


def test_mint_gateway_positive_pin(mint_client):
    """Positive pin: gateway identity mints 200 (distinct request_id)."""
    resp = mint_client.post(
        "/internal/v1/credential-mint",
        json={"provider_id": PROVIDER_ID, "request_id": "req-positive-pin",
              "purpose": "invoke"},
        headers={"Authorization": f"Bearer {TEST_TOKEN}",
                 "X-Service-Name": "gateway/0.1.0"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["credential_ref"].startswith(CREDENTIAL_REF_PREFIX)


def test_mint_store_failure_fail_closed(monkeypatch, fake_manager):
    """Valkey down => no unbacked ref handed out."""

    async def _boom(*args, **kwargs):
        return False

    monkeypatch.setattr(fake_manager, "set", _boom)
    import asyncio

    from tollms.api.keys.internal import mint_credential_ref

    with pytest.raises(ServiceUnavailableError):
        asyncio.run(
            mint_credential_ref(uuid.uuid4(), request_id="r", manager=fake_manager)
        )


# --- redeem: single-use + expiry ----------------------------------------

def test_redeem_once_then_denied(fake_manager):
    """HTTP single-use: server 200 once, then 404 (never twice).

    Cutover semantics: single-use is enforced platform-side; the runtime
    surfaces 200 then NotFound. Constructor-compat: session_factory +
    manager accepted but unused (no DB, no decrypt runtime-side).
    """
    import asyncio
    import json as jsonlib

    calls: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = jsonlib.loads(request.content)
        calls.append(payload)
        if len(calls) == 1:
            return httpx.Response(
                200,
                json={"credentials": {"api_key": "canned"},
                      "provider_type": "OPENAI", "provider_id": PROVIDER_ID},
            )
        return httpx.Response(404, json={"detail": "consumed"})

    broker = _http_broker(handler, manager=fake_manager)
    ref = f"{CREDENTIAL_REF_PREFIX}{'a' * 32}"
    resolved = asyncio.run(
        broker.resolve(_ref(ref), request_id="req-1", purpose="invoke")
    )
    assert isinstance(resolved, ResolvedCredentials)
    assert resolved.credentials == {"api_key": "canned"}
    assert resolved.provider_type == "OPENAI"
    assert resolved.provider_id == PROVIDER_ID
    assert calls[0]["request_id"] == "req-1"
    with pytest.raises(NotFoundError):
        asyncio.run(broker.resolve(_ref(ref), request_id="req-1", purpose="invoke"))


def test_double_redeem_via_invoke_is_404(mint_client, fake_manager, auth_headers):
    """Full platform->gateway->runtime wire over HTTP: mint, invoke 200, replay 404."""
    import json as jsonlib

    minted = mint_client.post(
        "/internal/v1/credential-mint",
        json={"provider_id": PROVIDER_ID, "request_id": "req-e2e", "purpose": "invoke"},
        headers={"Authorization": f"Bearer {TEST_TOKEN}",
                 "X-Service-Name": "gateway"},
    ).json()
    ref, expires_at = minted["credential_ref"], minted["expires_at"]
    calls: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = jsonlib.loads(request.content)
        assert payload["credential_ref"] == ref
        calls.append(payload)
        if len(calls) == 1:
            return httpx.Response(
                200,
                json={"credentials": {"api_key": "canned"},
                      "provider_type": "OPENAI", "provider_id": PROVIDER_ID},
            )
        return httpx.Response(404, json={"detail": "consumed"})

    http_client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://platform",
    )
    broker = BrokerCredentialProvider(
        session_factory=_sessions(_provider()), manager=fake_manager,
        platform_base_url="http://platform", service_token="tok",
        http_client=http_client,
    )
    seen: list = []
    app = create_app(
        credential_provider=broker,
        adapter_factory=make_adapter_factory(seen),
        probe_fn=fake_probe_ok,
    )
    payload = invoke_body(
        request_id="req-e2e",
        credential_ref={"ref": ref, "expires_at": expires_at},
    )
    with TestClient(app) as client:
        first = client.post("/internal/v1/invoke", json=payload, headers=auth_headers)
        assert first.status_code == 200, first.text
        assert first.json()["text"] == "Hello world"
        second = client.post("/internal/v1/invoke", json=payload, headers=auth_headers)
        assert second.status_code == 404, second.text
        assert second.json()["error"]["code"] == "NOT_FOUND"


def test_expired_envelope_rejected_without_consuming(fake_manager):
    import asyncio

    ref, _ = asyncio.run(_mint(fake_manager))
    broker = _broker(manager=fake_manager)
    past = (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()
    with pytest.raises(NotFoundError):
        asyncio.run(broker.resolve(_ref(ref, expires_at=past), request_id="req-1", purpose="p"))
    # envelope check fires before consume: the ref is still live
    assert asyncio.run(fake_manager.get(credref_cache_key(ref))) is not None


def test_ttl_expiry_redeem_denied(fake_manager):
    """TTL lapse is a server 404 over HTTP: redeem denied, same as double-redeem."""
    import asyncio

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"detail": "expired"})

    broker = _http_broker(handler, manager=fake_manager)
    with pytest.raises(NotFoundError):
        asyncio.run(
            broker.resolve(_ref(f"{CREDENTIAL_REF_PREFIX}{'c' * 32}"),
                           request_id="req-1", purpose="p")
        )


def test_request_binding_enforced_and_burns_ref(fake_manager):
    """Binding enforced platform-side: wrong request_id 403, retry 404 (burned)."""
    import asyncio
    import json as jsonlib

    seen: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = jsonlib.loads(request.content)
        seen.append(payload["request_id"])
        if payload["request_id"] == "other-req":
            return httpx.Response(403, json={"detail": "bound elsewhere"})
        return httpx.Response(404, json={"detail": "burned"})

    broker = _http_broker(handler, manager=fake_manager)
    ref = f"{CREDENTIAL_REF_PREFIX}{'d' * 32}"
    with pytest.raises(ForbiddenError):
        asyncio.run(broker.resolve(_ref(ref), request_id="other-req", purpose="p"))
    # fail closed: the binding violation burned the ref
    with pytest.raises(NotFoundError):
        asyncio.run(broker.resolve(_ref(ref), request_id="req-1", purpose="p"))
    assert seen == ["other-req", "req-1"]


def test_rejects_non_broker_ref(fake_manager):
    import asyncio

    broker = _broker(manager=fake_manager)
    with pytest.raises(ValidationError):
        asyncio.run(
            broker.resolve(_ref(f"provider:{PROVIDER_ID}"), request_id="r", purpose="p")
        )


def test_redeem_decrypts_via_canonical_path(fake_manager):
    """Decrypt lives platform-side: runtime surfaces HTTP material verbatim.

    No ``decrypted_credentials`` mock, no Fernet round-trip, no provider row
    read runtime-side -- the server decrypts via the canonical path and the
    broker maps the HTTP payload. Constructor-compat: session_factory +
    manager accepted but unused.
    """
    import asyncio

    blob = {"api_key": SECRET_SENTINEL}

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"credentials": dict(blob), "provider_type": "OPENAI",
                  "provider_id": PROVIDER_ID},
        )

    broker = _http_broker(handler, manager=fake_manager)
    resolved = asyncio.run(
        broker.resolve(_ref(f"{CREDENTIAL_REF_PREFIX}{'e' * 32}"),
                       request_id="req-1", purpose="p")
    )
    assert resolved.credentials == blob
    assert resolved.provider_type == "OPENAI"
    assert resolved.provider_id == PROVIDER_ID


def test_no_material_in_logs(fake_manager, caplog):
    """HTTP redeem logs purpose only: no material, no ref value."""
    import asyncio

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"credentials": {"api_key": SECRET_SENTINEL},
                  "provider_type": "OPENAI", "provider_id": PROVIDER_ID},
        )

    broker = _http_broker(handler, manager=fake_manager)
    ref = f"{CREDENTIAL_REF_PREFIX}{'f' * 32}"
    with caplog.at_level(logging.INFO):
        asyncio.run(broker.resolve(_ref(ref), request_id="req-log", purpose="invoke"))
    text = caplog.text
    assert SECRET_SENTINEL not in text
    assert ref not in text
    assert "credential.access" in text  # purpose-only audit line still present


def _http_broker(handler, **kw):
    transport = httpx.MockTransport(handler)
    client = httpx.AsyncClient(transport=transport, base_url="http://platform")
    return BrokerCredentialProvider(
        session_factory=_sessions(_provider()), platform_base_url="http://platform",
        service_token="tok", http_client=client, **kw,
    )


def test_http_redeem_maps_statuses(caplog):
    import asyncio
    import json as jsonlib

    seen: list = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(jsonlib.loads(request.content))
        ref = jsonlib.loads(request.content)["credential_ref"]
        if ref.endswith("gone"):
            return httpx.Response(404, json={"detail": "consumed"})
        if ref.endswith("denied"):
            return httpx.Response(403, json={"detail": "nope"})
        return httpx.Response(
            200,
            json={"credentials": {"api_key": SECRET_SENTINEL},
                  "provider_type": "OPENAI", "provider_id": PROVIDER_ID},
        )

    broker = _http_broker(handler)
    good = f"{CREDENTIAL_REF_PREFIX}{'a' * 32}"
    with caplog.at_level(logging.INFO):
        resolved = asyncio.run(
            broker.resolve(_ref(good), request_id="r", purpose="invoke")
        )
    assert resolved.credentials == {"api_key": SECRET_SENTINEL}
    assert seen[0]["request_id"] == "r"
    assert SECRET_SENTINEL not in caplog.text and good not in caplog.text
    with pytest.raises(NotFoundError):
        asyncio.run(
            broker.resolve(_ref(f"{CREDENTIAL_REF_PREFIX}{'g' * 28}gone"),
                           request_id="r", purpose="p")
        )
    with pytest.raises(ForbiddenError):
        asyncio.run(
            broker.resolve(_ref(f"{CREDENTIAL_REF_PREFIX}{'d' * 26}denied"),
                           request_id="r", purpose="p")
        )


def test_http_redeem_unreachable_fail_closed():
    import asyncio

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    broker = _http_broker(handler)
    with pytest.raises(ServiceUnavailableError):
        asyncio.run(
            broker.resolve(_ref(f"{CREDENTIAL_REF_PREFIX}{'b' * 32}"),
                           request_id="r", purpose="p")
        )


# --- HTTP-only cutover: unset URL fail-closed -----------------------------


def test_broker_unset_platform_url_fail_closed(monkeypatch):
    """No PLATFORM_BASE_URL -> 503 fail-closed (never unbacked material)."""
    import asyncio

    monkeypatch.delenv("PLATFORM_BASE_URL", raising=False)
    monkeypatch.delenv("PLATFORM_WORKSPACE_BASE_URL", raising=False)
    broker = BrokerCredentialProvider(
        session_factory=_sessions(_provider()), manager=None,
        platform_base_url="", service_token="tok",
    )
    with pytest.raises(ServiceUnavailableError):
        asyncio.run(
            broker.resolve(_ref(f"{CREDENTIAL_REF_PREFIX}{'b' * 32}"),
                           request_id="r", purpose="p")
        )
