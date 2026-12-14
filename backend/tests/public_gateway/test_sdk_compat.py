"""SDK-compatibility tests for the public gateway (`/v1/*`).

Wire-shape contracts that third-party SDKs depend on, exercised end to end
through TestClient with a mocked provider transport: OpenAI chat shape,
Anthropic messages shape, model listing, key identity, alias ambiguity,
capability gating and SSE streaming. No network, no paid calls.
"""

import base64

import httpx
from fastapi.testclient import TestClient

from tollms.api.public_gateway import _shared as gateway_shared  # moved-home seam (identical: factory.build_adapter)
from tollms.services.adapters.factory import build_adapter as real_build_adapter

SSE_BODY = (
    'data: {"choices": [{"delta": {"content": "Hello"}}]}\n\n'
    'data: {"choices": [{"delta": {"content": " world"}}]}\n\n'
    'data: {"choices": [{"delta": {}}], "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}\n\n'
    "data: [DONE]\n\n"
)

PNG_BYTES = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\x0f\x00"
    b"\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _mock_transport() -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/chat/completions":
            return httpx.Response(
                200, content=SSE_BODY.encode(), headers={"content-type": "text/event-stream"}
            )
        if request.url.path == "/images/generations":
            return httpx.Response(
                200, json={"data": [{"b64_json": base64.b64encode(PNG_BYTES).decode()}]},
            )
        return httpx.Response(404, json={"error": "unexpected path"})

    return httpx.MockTransport(handler)


def _bind_mock(monkeypatch) -> None:
    transport = _mock_transport()

    def fake_build_adapter(provider, model, credentials):
        return real_build_adapter(provider, model, credentials, transport)

    monkeypatch.setattr(gateway_shared, "build_adapter", fake_build_adapter)


def _make_key(client: TestClient) -> str:
    response = client.post("/api/v1/keys", json={"name": "SDK compat key"})
    assert response.status_code == 201, response.text
    return response.json()["raw_key"]


def _auth(raw_key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {raw_key}"}


def test_image_capability_denied_for_chat_model(
    client: TestClient, provider_factory, model_factory
) -> None:
    provider = provider_factory("MockSDK")
    model_factory(provider["id"])  # supports_image_generation defaults False
    raw_key = _make_key(client)

    response = client.post(
        "/v1/images/generations",
        json={"model": "MockSDK/mock-model", "prompt": "a circle"},
        headers=_auth(raw_key),
    )
    assert response.status_code == 403, response.text
    assert "model_not_allowed" in response.text


def test_image_generation_allowed_for_capable_model(
    client: TestClient, provider_factory, model_factory, monkeypatch
) -> None:
    provider = provider_factory("MockSDK")
    model_factory(
        provider["id"],
        supports_image_generation=True,
        endpoint_type="images_generations",
        primary_endpoint="images/generations",
    )
    _bind_mock(monkeypatch)
    raw_key = _make_key(client)

    response = client.post(
        "/v1/images/generations",
        json={"model": "MockSDK/mock-model", "prompt": "a circle"},
        headers=_auth(raw_key),
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"][0]["b64_json"] == base64.b64encode(PNG_BYTES).decode()


CACHED_SSE_BODY = (
    'data: {"choices": [{"delta": {"content": "Hello"}}]}\n\n'
    'data: {"choices": [{"delta": {}}], "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15, "prompt_tokens_details": {"cached_tokens": 8}}}\n\n'
    "data: [DONE]\n\n"
)


def _bind_cached_mock(monkeypatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/chat/completions":
            return httpx.Response(
                200, content=CACHED_SSE_BODY.encode(), headers={"content-type": "text/event-stream"}
            )
        return httpx.Response(404, json={"error": "unexpected path"})

    transport = httpx.MockTransport(handler)

    def fake_build_adapter(provider, model, credentials):
        return real_build_adapter(provider, model, credentials, transport)

    monkeypatch.setattr(gateway_shared, "build_adapter", fake_build_adapter)
