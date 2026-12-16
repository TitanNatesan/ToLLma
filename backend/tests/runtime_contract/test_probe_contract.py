"""Runtime /probe contract tests: validate/discover via the canonical draft path."""

import pytest
from fastapi.testclient import TestClient

from apps.runtime_app.main import create_app

from .conftest import (  # noqa: F401
    PROVIDER_ID,
    FakeAdapter,
    FakeCredentialProvider,
    fake_probe_ok,
    future_ref,
    make_adapter_factory,
)


def _probe_body(**overrides):
    # Phase 2: /probe always requires service_identity (gateway caller).
    body = {"provider_type": "OPENAI", "credentials": {"api_key": "fake"},
            "service_identity": "gateway/0.1.0"}
    body.update(overrides)
    return body


def test_probe_valid_returns_models_and_caches(runtime_client, auth_headers):
    resp = runtime_client.post("/internal/v1/probe", json=_probe_body(), headers=auth_headers)
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["valid"] is True and payload["message"] == "credentials valid"
    assert payload["latency_ms"] == pytest.approx(1.5)
    assert payload["models"][0]["model_id"] == "mock-model"

    calls = {"n": 0}

    async def counting_probe(provider_type, credentials):
        calls["n"] += 1
        return await fake_probe_ok(provider_type, credentials)

    seen: list = []
    app = create_app(credential_provider=FakeCredentialProvider(),
                     adapter_factory=make_adapter_factory(seen), probe_fn=counting_probe)
    with TestClient(app) as client:
        # fresh fingerprints (the fixture app already cached {"api_key": "fake"})
        first = client.post("/internal/v1/probe",
                            json=_probe_body(credentials={"api_key": "count-1"}),
                            headers=auth_headers)
        # different fingerprint => fresh probe, then cached on repeat
        other = _probe_body(credentials={"api_key": "other"})
        second = client.post("/internal/v1/probe", json=other, headers=auth_headers)
        third = client.post("/internal/v1/probe", json=other, headers=auth_headers)
    assert first.status_code == 200 and second.status_code == 200 and third.status_code == 200
    assert calls["n"] == 2  # third call served from Valkey


def test_probe_invalid_is_502_with_envelope(runtime_client, auth_headers):
    async def failing_probe(provider_type, credentials):
        return False, "provider rejected credentials (401)", 12.0, []

    seen: list = []
    app = create_app(credential_provider=FakeCredentialProvider(),
                     adapter_factory=make_adapter_factory(seen), probe_fn=failing_probe)
    with TestClient(app) as client:
        resp = client.post("/internal/v1/probe",
                           json=_probe_body(credentials={"api_key": "bad"}),
                           headers=auth_headers)
    assert resp.status_code == 502, resp.text
    assert resp.json()["valid"] is False


def test_probe_requires_exactly_one_carrier(runtime_client, auth_headers):
    neither = {"provider_type": "OPENAI", "service_identity": "gateway/0.1.0"}
    assert runtime_client.post("/internal/v1/probe", json=neither,
                           headers=auth_headers).status_code == 422
    both = _probe_body(credential_ref=future_ref())
    assert runtime_client.post("/internal/v1/probe", json=both,
                           headers=auth_headers).status_code == 422


def test_probe_credential_ref_resolves_through_seam(runtime_client, auth_headers):
    body = {"provider_type": "OPENAI", "credential_ref": future_ref(),
            "service_identity": "gateway/0.1.0"}
    resp = runtime_client.post("/internal/v1/probe", json=body,
                               headers={**auth_headers, "X-Request-ID": "probe-req-1"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["valid"] is True
    # Phase 2: the real X-Request-ID header propagates into credential resolve.
    calls = runtime_client.app.state.credential_provider.calls
    assert calls and calls[-1]["request_id"] == "probe-req-1"
    assert calls[-1]["purpose"] == "probe"


def test_probe_credential_ref_family_mismatch_is_422(runtime_client, auth_headers):
    body = {"provider_type": "ANTHROPIC_MESSAGES", "credential_ref": future_ref(),
            "service_identity": "gateway/0.1.0"}
    resp = runtime_client.post("/internal/v1/probe", json=body, headers=auth_headers)
    assert resp.status_code == 422, resp.text


def test_probe_rejects_unknown_provider_type(runtime_client, auth_headers):
    resp = runtime_client.post("/internal/v1/probe",
                           json=_probe_body(provider_type="NOPE"),
                           headers=auth_headers)
    assert resp.status_code == 422, resp.text


def test_probe_needs_auth(runtime_client):
    assert runtime_client.post("/internal/v1/probe", json=_probe_body()).status_code == 401


def test_probe_cached_invalid_is_502_with_same_body(auth_headers):
    """D1: cached-invalid probe returns the same 502 as fresh (status parity)."""
    async def failing_probe(provider_type, credentials):
        return False, "provider rejected credentials (401)", 12.0, []

    seen: list = []
    app = create_app(credential_provider=FakeCredentialProvider(),
                     adapter_factory=make_adapter_factory(seen), probe_fn=failing_probe)
    with TestClient(app) as client:
        body = _probe_body(credentials={"api_key": "drift-cached-bad"})
        fresh = client.post("/internal/v1/probe", json=body, headers=auth_headers)
        assert fresh.status_code == 502, fresh.text
        cached = client.post("/internal/v1/probe", json=body, headers=auth_headers)
        assert cached.status_code == 502, cached.text
        assert cached.json() == fresh.json()


def test_probe_valid_still_200_cached_and_fresh(runtime_client, auth_headers):
    """D1: valid probes stay 200 on both fresh and cached paths."""
    body = _probe_body(credentials={"api_key": "drift-valid"})
    fresh = runtime_client.post("/internal/v1/probe", json=body, headers=auth_headers)
    cached = runtime_client.post("/internal/v1/probe", json=body, headers=auth_headers)
    assert fresh.status_code == 200 and cached.status_code == 200, (fresh.text, cached.text)
    assert fresh.json()["valid"] is True and cached.json()["valid"] is True


def test_probe_service_identity_required(runtime_client, auth_headers):
    """Phase 2: omission/blank/legacy identity is denied (403) even authed.

    require_service_identity runs before provider parsing/resolution, so a
    missing identity can never ride the inline-credentials path.
    """
    base = {"provider_type": "OPENAI", "credentials": {"api_key": "fake"}}
    omitted = runtime_client.post("/internal/v1/probe", json=base, headers=auth_headers)
    assert omitted.status_code == 403, omitted.text
    assert omitted.json()["error"]["code"] == "FORBIDDEN"
    for bad in ("", "   ", "s1-gateway/0.1.0", "evil/9.9"):
        resp = runtime_client.post(
            "/internal/v1/probe", json={**base, "service_identity": bad},
            headers=auth_headers)
        assert resp.status_code == 403, (bad, resp.text)
