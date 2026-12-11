"""ADR-11 credential broker tests: mint -> redeem-once -> decrypt.

Hermetic: fakeredis-backed CacheManager (no Valkey, no PG, no network) plus
a fake session factory for the provider row. The decrypt step runs both
mocked and for real (Fernet round-trip through the canonical path).
"""

import json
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

import tollms.services.provider_health as provider_health_mod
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
        headers={"Authorization": f"Bearer {TEST_TOKEN}"},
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
    monkeypatch.delenv("INTERNAL_SERVICE_TOKEN")
    assert mint_client.post(url, json=payload).status_code == 503  # fail closed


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

def test_redeem_once_then_denied(fake_manager, monkeypatch):
    import asyncio

    monkeypatch.setattr(
        provider_health_mod, "decrypted_credentials",
        lambda provider: {"api_key": "canned"},
    )
    broker = _broker(manager=fake_manager)
    ref, _ = asyncio.run(_mint(fake_manager))
    resolved = asyncio.run(
        broker.resolve(_ref(ref), request_id="req-1", purpose="invoke")
    )
    assert isinstance(resolved, ResolvedCredentials)
    assert resolved.credentials == {"api_key": "canned"}
    assert resolved.provider_type == "OPENAI"
    assert resolved.provider_id == PROVIDER_ID
    with pytest.raises(NotFoundError):
        asyncio.run(broker.resolve(_ref(ref), request_id="req-1", purpose="invoke"))


def test_double_redeem_via_invoke_is_404(mint_client, fake_manager, monkeypatch, auth_headers):
    """Full platform->gateway->runtime wire: mint, invoke 200, replay same ref 404 (never twice)."""
    monkeypatch.setattr(
        provider_health_mod, "decrypted_credentials",
        lambda provider: {"api_key": "canned"},
    )
    seen: list = []
    app = create_app(
        credential_provider=_broker(manager=fake_manager),
        adapter_factory=make_adapter_factory(seen),
        probe_fn=fake_probe_ok,
    )
    minted = mint_client.post(
        "/internal/v1/credential-mint",
        json={"provider_id": PROVIDER_ID, "request_id": "req-e2e", "purpose": "invoke"},
        headers={"Authorization": f"Bearer {TEST_TOKEN}"},
    ).json()
    payload = invoke_body(
        request_id="req-e2e",
        credential_ref={"ref": minted["credential_ref"], "expires_at": minted["expires_at"]},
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
    """TTL lapse (key gone) => redeem denied, same as double-redeem."""
    import asyncio

    broker = _broker(manager=fake_manager)
    ref, _ = asyncio.run(_mint(fake_manager))
    asyncio.run(fake_manager.delete(credref_cache_key(ref)))  # simulate TTL lapse
    with pytest.raises(NotFoundError):
        asyncio.run(broker.resolve(_ref(ref), request_id="req-1", purpose="p"))


def test_request_binding_enforced_and_burns_ref(fake_manager):
    import asyncio

    broker = _broker(manager=fake_manager)
    ref, _ = asyncio.run(_mint(fake_manager))
    with pytest.raises(ForbiddenError):
        asyncio.run(broker.resolve(_ref(ref), request_id="other-req", purpose="p"))
    # fail closed: a binding violation burns the ref
    with pytest.raises(NotFoundError):
        asyncio.run(broker.resolve(_ref(ref), request_id="req-1", purpose="p"))


def test_rejects_non_broker_ref(fake_manager):
    import asyncio

    broker = _broker(manager=fake_manager)
    with pytest.raises(ValidationError):
        asyncio.run(
            broker.resolve(_ref(f"provider:{PROVIDER_ID}"), request_id="r", purpose="p")
        )


def test_redeem_decrypts_via_canonical_path(fake_manager, monkeypatch):
    """No decrypt mock: Fernet round-trip through `decrypted_credentials`."""
    import asyncio
    import json as jsonlib

    monkeypatch.setenv("SECRET_KEY", "test-broker-fernet-key-32-bytes!!")
    from tollms.core.crypto import encrypt

    blob = {"api_key": SECRET_SENTINEL}
    provider = _provider(credentials_encrypted=encrypt(jsonlib.dumps(blob)))
    broker = _broker(provider=provider, manager=fake_manager)
    ref, _ = asyncio.run(_mint(fake_manager))
    resolved = asyncio.run(broker.resolve(_ref(ref), request_id="req-1", purpose="p"))
    assert resolved.credentials == blob


# --- no material in logs --------------------------------------------------

def test_no_material_in_logs(mint_client, fake_manager, monkeypatch, caplog):
    import asyncio

    monkeypatch.setattr(
        provider_health_mod, "decrypted_credentials",
        lambda provider: {"api_key": SECRET_SENTINEL},
    )
    broker = _broker(manager=fake_manager)
    ref, _ = asyncio.run(_mint(fake_manager, request_id="req-log"))
    with caplog.at_level(logging.INFO):
        asyncio.run(broker.resolve(_ref(ref), request_id="req-log", purpose="invoke"))
    text = caplog.text
    assert SECRET_SENTINEL not in text
    assert ref not in text
    assert "credential.access" in text  # purpose-only audit line still present


# --- HTTP redeem branch (platform cutover peer; server side is a REQUEST) --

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
