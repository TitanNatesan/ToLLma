"""A-01 broker redeem via HTTP: platform redeem route + runtime HTTP client.

Hermetic: fakeredis-backed CacheManager (no Valkey, no PG, no network) plus
a fake get_db override for the provider row; runtime HTTP branch is faked
with httpx.MockTransport (one e2e case forwards to the real platform route).
Isolated by construction: no TEST DB, no TEST Valkey, no shared dev state;
per-test fakeredis is hard-cleaned via fixture teardown (fresh FakeRedis).

Baseline (read-only, never edited here):
- backend/src/tollms/api/keys/internal.py:252-263 consume helper (atomic
  GETDEL, None on miss/expired/redeemed/store-down, non-dict burned),
  :277-290 mint (60s TTL, fail-closed on store-write failure),
  :295-337 redeem (consume -> 404 on None, 403 on request mismatch, decrypt
  via canonical path, purpose-only logs, returns credentials/provider_type/
  provider_id).
- backend/apps/runtime_app/credentials.py:175-225 _resolve_via_http
  (404/410->NotFound, 403->Forbidden, else 503 incl. unreachable ConnectError
  and bad payload; audit log purpose-only).
- conftest broker patterns (TEST_TOKEN test-only, FakeCredentialProvider,
  make_adapter_factory) reused for shapes only.
- Auth: require_internal_auth (unset->503 fail-closed, mismatch->401).
- Graphify treated as stale; seam shapes verified by grep only.

Test-only secrets: INTERNAL_SERVICE_TOKEN + CREDENTIAL_KEKS are monkeypatched
to obviously-fake Bryan-style vectors (never real secrets, never prod creds).
"""
import asyncio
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
    credref_cache_key,
    internal_router,
)
from tollms.core.deps import get_db
from tollms.core.exceptions import (
    ForbiddenError,
    NotFoundError,
    ServiceUnavailableError,
    register_handlers,
)
from tollms.services.cache.manager import CacheManager

from apps.runtime_app.credentials import BrokerCredentialProvider
from apps.runtime_app.schemas import CredentialRef

from .conftest import TEST_TOKEN, make_adapter_factory

PROVIDER_ID_HTTP = "33333333-4444-5555-8666-777777777777"
SECRET_SENTINEL = "http-broker-test-only-secret-xyz"
FAKE_KEKS_JSON = '{"test-kid-bryan-1": "test-only-fake-kek-not-a-secret"}'
MINT_PATH = "/internal/v1/credential-mint"
REDEEM_PATH = "/internal/v1/credential/redeem"


def _provider(**overrides):
    from tollms.models.provider import ProviderType

    base = {
        "id": uuid.UUID(PROVIDER_ID_HTTP),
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


@pytest.fixture()
def fake_manager():
    return CacheManager(FakeRedis())


@pytest.fixture()
def platform_client(monkeypatch, fake_manager):
    """Bare platform app: mint + redeem routes, fakeredis store, fake DB row."""
    import tollms.services.cache.manager as cache_manager_mod
    import tollms.services.provider_health as provider_health_mod

    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TEST_TOKEN)
    monkeypatch.setenv("CREDENTIAL_KEKS", FAKE_KEKS_JSON)
    monkeypatch.setattr(cache_manager_mod, "_manager", fake_manager)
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


def _auth(service="gateway"):
    return {"Authorization": f"Bearer {TEST_TOKEN}",
            "X-Service-Name": service}


def _mint(platform_client, request_id="req-http-1", provider_id=PROVIDER_ID_HTTP):
    resp = platform_client.post(
        MINT_PATH,
        json={"provider_id": provider_id, "request_id": request_id,
              "purpose": "invoke"},
        headers=_auth("gateway"),
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _redeem(platform_client, ref, request_id, expires_at=None):
    if expires_at is None:
        expires_at = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
    # mint returns expires_at; reuse caller-supplied value when given
    return platform_client.post(
        REDEEM_PATH,
        json={"credential_ref": ref, "request_id": request_id,
              "purpose": "invoke"},
        headers=_auth("provider-runtime"),
    )


def _cred_ref(ref, expires_at=None):
    return CredentialRef(
        ref=ref,
        expires_at=expires_at
        or (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(),
    )


# --- 1. mint -> redeem -> invoke material path (HTTP) ------------------------

def test_http_mint_redeem_adapter_material_path(platform_client):
    """Mint via HTTP, redeem via HTTP, redeemed material builds a working
    adapter and matches the minted provider identity/type."""
    minted = _mint(platform_client, request_id="req-e2e-http")
    ref = minted["credential_ref"]
    assert ref.startswith(CREDENTIAL_REF_PREFIX)

    redeemed = _redeem(platform_client, ref, "req-e2e-http")
    assert redeemed.status_code == 200, redeemed.text
    body = redeemed.json()
    assert body["credentials"] == {"api_key": SECRET_SENTINEL}
    assert body["provider_type"] == "OPENAI"
    assert body["provider_id"] == PROVIDER_ID_HTTP

    seen: list = []
    factory = make_adapter_factory(seen)
    adapter = factory(
        body["provider_type"], "chat_completions",
        "openai/mock-model", dict(body["credentials"]),
    )
    assert adapter is not None
    ok, msg, _ = asyncio.run(adapter.validate_credentials())
    assert ok is True and msg == "credentials valid"
    assert seen and seen[0]["provider_type"] == "OPENAI"


def test_http_mint_redeem_via_runtime_client_e2e(platform_client, fake_manager):
    """Full HTTP cut: runtime BrokerCredentialProvider redeems against the
    real platform redeem route (MockTransport forwards into TestClient)."""
    minted = _mint(platform_client, request_id="req-cutover")
    ref, expires_at = minted["credential_ref"], minted["expires_at"]

    def handler(request: httpx.Request) -> httpx.Response:
        # M1 wire-identity pin: runtime client must send provider-runtime +
        # version; forwarder relays verbatim with no default (absent stays
        # absent so the platform gate 403s instead of masking the regression).
        assert request.headers.get("x-service-name") == "provider-runtime", (
            dict(request.headers))
        assert request.headers.get("x-service-version"), dict(request.headers)
        payload = json.loads(request.content)
        fwd_headers = {"Authorization": f"Bearer {TEST_TOKEN}"}
        if "x-service-name" in request.headers:
            fwd_headers["X-Service-Name"] = request.headers["x-service-name"]
        if "x-service-version" in request.headers:
            fwd_headers["X-Service-Version"] = request.headers[
                "x-service-version"]
        fwd = platform_client.post(REDEEM_PATH, json=payload,
                                   headers=fwd_headers)
        return httpx.Response(status_code=fwd.status_code, json=fwd.json())

    http_client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler), base_url="http://platform",
    )
    broker = BrokerCredentialProvider(
        session_factory=lambda: _FakeSession(_provider()),
        platform_base_url="http://platform", service_token="tok",
        http_client=http_client, manager=fake_manager,
    )
    resolved = asyncio.run(
        broker.resolve(_cred_ref(ref, expires_at),
                       request_id="req-cutover", purpose="invoke")
    )
    assert resolved.credentials == {"api_key": SECRET_SENTINEL}
    assert resolved.provider_type == "OPENAI"
    assert resolved.provider_id == PROVIDER_ID_HTTP
    with pytest.raises(NotFoundError):
        asyncio.run(
            broker.resolve(_cred_ref(ref, expires_at),
                           request_id="req-cutover", purpose="invoke")
        )


# --- 2. double-redeem -> 404 -------------------------------------------------

def test_http_double_redeem_404(platform_client):
    first_mint = _mint(platform_client, request_id="req-double")
    ref = first_mint["credential_ref"]
    first = _redeem(platform_client, ref, "req-double")
    assert first.status_code == 200, first.text
    second = _redeem(platform_client, ref, "req-double")
    assert second.status_code == 404, second.text
    assert second.json()["error"]["code"] == "NOT_FOUND"
    assert "credentials" not in second.json()


# --- 3. wrong request_id -> 403 (and burns the ref) ---------------------------

def test_http_wrong_request_id_403_and_burns(platform_client):
    minted = _mint(platform_client, request_id="req-correct")
    ref = minted["credential_ref"]
    denied = _redeem(platform_client, ref, "req-wrong")
    assert denied.status_code == 403, denied.text
    assert denied.json()["error"]["code"] == "FORBIDDEN"
    assert "credentials" not in denied.json()
    # binding violation burns the single-use ref: correct id now 404s
    retry = _redeem(platform_client, ref, "req-correct")
    assert retry.status_code == 404, retry.text


# --- 4. expired ref (TTL lapse) -> 404 pre-redeem ------------------------------

def test_http_expired_ref_404(platform_client, fake_manager):
    """Simulated TTL lapse (key gone, same as 60s TTL expiry) redeems 404."""
    minted = _mint(platform_client, request_id="req-ttl")
    ref = minted["credential_ref"]
    asyncio.run(fake_manager.delete(credref_cache_key(ref)))
    resp = _redeem(platform_client, ref, "req-ttl")
    assert resp.status_code == 404, resp.text
    assert resp.json()["error"]["code"] == "NOT_FOUND"


# --- 5. store-down / unreachable -> fail-closed --------------------------------

def test_http_store_down_fail_closed(platform_client, monkeypatch):
    """Valkey down on the platform side: redeem denies 404, never material."""
    from redis.asyncio import Redis

    minted = _mint(platform_client, request_id="req-down")
    ref = minted["credential_ref"]
    dead = Redis(host="127.0.0.1", port=1, decode_responses=True,
                 socket_connect_timeout=1, socket_timeout=1)
    try:
        import tollms.services.cache.manager as cache_manager_mod

        monkeypatch.setattr(
            cache_manager_mod, "_manager", CacheManager(dead),
        )
        resp = _redeem(platform_client, ref, "req-down")
    finally:
        asyncio.run(dead.aclose())
    assert resp.status_code == 404, resp.text
    assert "credentials" not in resp.json()


def test_http_broker_unreachable_fail_closed():
    """Runtime side unreachable: ConnectError maps to 503, never material."""

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    broker = BrokerCredentialProvider(
        session_factory=lambda: _FakeSession(_provider()),
        platform_base_url="http://platform", service_token="tok",
        http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(handler), base_url="http://platform"),
    )
    with pytest.raises(ServiceUnavailableError):
        asyncio.run(
            broker.resolve(_cred_ref(f"{CREDENTIAL_REF_PREFIX}{'b' * 32}"),
                           request_id="r", purpose="p")
        )


# --- 6. no material in logs ----------------------------------------------------

def test_http_no_material_in_logs(platform_client, caplog):
    minted = _mint(platform_client, request_id="req-log")
    ref = minted["credential_ref"]
    with caplog.at_level(logging.INFO):
        resp = _redeem(platform_client, ref, "req-log")
    assert resp.status_code == 200, resp.text
    text = caplog.text
    assert SECRET_SENTINEL not in text
    assert ref not in text
    assert "req-log" in text  # purpose-only audit line still present
    assert "invoke" in text


# --- 7. runtime HTTP status mapping --------------------------------------------

def _runtime_broker(handler):
    return BrokerCredentialProvider(
        session_factory=lambda: _FakeSession(_provider()),
        platform_base_url="http://platform", service_token="tok",
        http_client=httpx.AsyncClient(
            transport=httpx.MockTransport(handler), base_url="http://platform"),
    )


def test_http_broker_maps_statuses():
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        ref = payload["credential_ref"]
        if ref.endswith("gone") or ref.endswith("gone410"):
            status = 410 if ref.endswith("gone410") else 404
            return httpx.Response(status, json={"detail": "consumed"})
        if ref.endswith("denied"):
            return httpx.Response(403, json={"detail": "nope"})
        if ref.endswith("badpayload"):
            return httpx.Response(200, json={"nope": True})
        if ref.endswith("oops"):
            return httpx.Response(500, json={"detail": "boom"})
        return httpx.Response(
            200,
            json={"credentials": {"api_key": SECRET_SENTINEL},
                  "provider_type": "OPENAI", "provider_id": PROVIDER_ID_HTTP},
        )

    broker = _runtime_broker(handler)
    good = asyncio.run(
        broker.resolve(_cred_ref(f"{CREDENTIAL_REF_PREFIX}{'a' * 32}"),
                       request_id="r", purpose="invoke")
    )
    assert good.credentials == {"api_key": SECRET_SENTINEL}
    with pytest.raises(NotFoundError):
        asyncio.run(
            broker.resolve(_cred_ref(f"{CREDENTIAL_REF_PREFIX}{'g' * 28}gone"),
                           request_id="r", purpose="p")
        )
    with pytest.raises(NotFoundError):  # 410 maps same as 404
        asyncio.run(
            broker.resolve(_cred_ref(f"{CREDENTIAL_REF_PREFIX}{'h' * 25}gone410"),
                           request_id="r", purpose="p")
        )
    with pytest.raises(ForbiddenError):
        asyncio.run(
            broker.resolve(_cred_ref(f"{CREDENTIAL_REF_PREFIX}{'d' * 26}denied"),
                           request_id="r", purpose="p")
        )
    with pytest.raises(ServiceUnavailableError):  # 500 -> 503 fail-closed
        asyncio.run(
            broker.resolve(_cred_ref(f"{CREDENTIAL_REF_PREFIX}{'e' * 28}oops"),
                           request_id="r", purpose="p")
        )
    with pytest.raises(ServiceUnavailableError):  # bad payload -> 503
        asyncio.run(
            broker.resolve(
                _cred_ref(f"{CREDENTIAL_REF_PREFIX}{'f' * 22}badpayload"),
                request_id="r", purpose="p")
        )


# --- 8. auth matrix on the redeem route -----------------------------------------

def test_http_redeem_auth_matrix(platform_client, monkeypatch):
    minted = _mint(platform_client, request_id="req-auth")
    payload = {"credential_ref": minted["credential_ref"],
               "request_id": "req-auth", "purpose": "invoke"}
    assert platform_client.post(REDEEM_PATH, json=payload).status_code == 401
    bad = platform_client.post(
        REDEEM_PATH, json=payload, headers={"Authorization": "Bearer wrong"},
    )
    assert bad.status_code == 401
    # N-01 gate: valid token but missing/unknown/wrong-service identity -> 403
    # (gate fires before the store is touched, so the ref is not burned).
    good_no_svc = {"Authorization": f"Bearer {TEST_TOKEN}"}
    r = platform_client.post(REDEEM_PATH, json=payload, headers=good_no_svc)
    assert r.status_code == 403, r.text
    assert r.json()["error"]["code"] == "FORBIDDEN"
    evil = {"Authorization": f"Bearer {TEST_TOKEN}",
            "X-Service-Name": "evil/9.9"}
    assert platform_client.post(
        REDEEM_PATH, json=payload, headers=evil).status_code == 403
    gw = _auth("gateway")  # mint-only identity on redeem -> 403
    assert platform_client.post(
        REDEEM_PATH, json=payload, headers=gw).status_code == 403
    # m2: gate-before-store — the 403s above did not burn the ref, so the
    # same ref redeems 200 with the correct provider-runtime identity.
    ok = platform_client.post(
        REDEEM_PATH, json=payload, headers=_auth("provider-runtime"))
    assert ok.status_code == 200, ok.text
    assert "credentials" in ok.json()
    monkeypatch.delenv("INTERNAL_SERVICE_TOKEN")
    missing = platform_client.post(
        REDEEM_PATH, json=payload, headers=_auth("provider-runtime"),
    )
    assert missing.status_code == 503  # fail closed, never open


def test_http_gateway_mint_provider_runtime_redeem_positive_pin(platform_client):
    """Positive pin: gateway mints 200, provider-runtime redeems 200."""
    minted = _mint(platform_client, request_id="req-positive-pin")
    assert minted["credential_ref"].startswith(CREDENTIAL_REF_PREFIX)
    resp = _redeem(platform_client, minted["credential_ref"],
                   "req-positive-pin")
    assert resp.status_code == 200, resp.text
    assert resp.json()["credentials"] == {"api_key": SECRET_SENTINEL}
