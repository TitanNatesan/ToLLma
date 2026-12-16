"""Phase 2 canonical execution regressions (runtime /invoke HTTP layer).

Pins: tools/tool_choice forwarded in unary + streaming, sampling params
reach the adapter with request-scoped separation, media/audio/embeddings
endpoints execute through the canonical core with typed media fields and
media_usage, and ProviderHTTPError maps onto the normalized taxonomy
(401/404/429/5xx) with provider_status/provider_code preserved.
"""

import base64

import pytest

from apps.runtime_app.schemas import ProviderResponseBody
from apps.runtime_app.wiring import provider_error_payload
from tollms.core.exceptions import ProviderHTTPError

from .conftest import invoke_body  # noqa: F401


def test_tools_and_sampling_forwarded_unary(runtime_client, auth_headers):
    tools = [{"type": "function", "function": {"name": "lookup"}}]
    body = invoke_body(
        tools=tools, tool_choice="auto", temperature=0.7, top_p=0.9,
        stop=["END"], max_tokens=64,
    )
    resp = runtime_client.post("/internal/v1/invoke", json=body, headers=auth_headers)
    assert resp.status_code == 200, resp.text
    adapter = runtime_client.app.state.seen[-1]["adapter"]
    assert adapter.seen_tools == tools
    assert adapter.seen_tool_choice == "auto"
    # Sampling reached the adapter as request-scoped fields (never rewrites
    # the model's declared max_output_tokens).
    assert adapter.request_temperature == 0.7
    assert adapter.request_top_p == 0.9
    assert adapter.request_stop == ["END"]
    assert adapter.request_max_tokens == 64
    assert adapter.max_output_tokens is None


def test_tools_forwarded_streaming(runtime_client, auth_headers):
    tools = [{"type": "function", "function": {"name": "lookup"}}]
    body = invoke_body(stream=True, tools=tools, tool_choice={"type": "auto"})
    resp = runtime_client.post("/internal/v1/invoke", json=body, headers=auth_headers)
    assert resp.status_code == 200, resp.text
    adapter = runtime_client.app.state.seen[-1]["adapter"]
    assert adapter.seen_tools == tools
    assert adapter.seen_tool_choice == {"type": "auto"}


def test_embeddings_canonical(runtime_client, auth_headers):
    body = invoke_body(endpoint="embeddings", prompt="embed me")
    resp = runtime_client.post("/internal/v1/invoke", json=body, headers=auth_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"embeddings": [[0.1, 0.2, 0.3]]}
    adapter = runtime_client.app.state.seen[-1]["adapter"]
    assert adapter.seen_embed_inputs == ["embed me"]


def test_images_generations_media_usage(runtime_client, auth_headers):
    body = invoke_body(endpoint="images/generations", prompt="a green circle",
                       media_options={"size": "1024x1024", "quality": "high"})
    resp = runtime_client.post("/internal/v1/invoke", json=body, headers=auth_headers)
    assert resp.status_code == 200, resp.text
    parsed = ProviderResponseBody(**resp.json())
    assert len(parsed.media) == 1
    media = parsed.media[0]
    assert media.kind == "image" and media.mime_type == "image/png"
    assert base64.b64decode(media.data_b64) == b"\x89PNG-fake-image"
    # Typed top-level media_usage from the adapter's last_media_usage.
    assert parsed.media_usage == {"input_tokens": 60, "output_tokens": 4160}
    adapter = runtime_client.app.state.seen[-1]["adapter"]
    assert adapter.seen_image["prompt"] == "a green circle"
    assert adapter.seen_image["options"] == {"size": "1024x1024", "quality": "high"}


def test_images_edits_forwards_image_bytes(runtime_client, auth_headers):
    image_b64 = base64.b64encode(b"edit-bytes").decode()
    body = invoke_body(endpoint="images/edits", prompt="make it blue",
                       media_options={"image_b64": image_b64})
    resp = runtime_client.post("/internal/v1/invoke", json=body, headers=auth_headers)
    assert resp.status_code == 200, resp.text
    adapter = runtime_client.app.state.seen[-1]["adapter"]
    assert adapter.seen_image["image_bytes"] == b"edit-bytes"
    assert resp.json()["media"][0]["kind"] == "image"


def test_audio_transcriptions_canonical(runtime_client, auth_headers):
    audio_b64 = base64.b64encode(b"fake-audio").decode()
    body = invoke_body(endpoint="audio/transcriptions",
                       media_options={"audio_b64": audio_b64, "filename": "clip.wav",
                                      "mime_type": "audio/wav"})
    resp = runtime_client.post("/internal/v1/invoke", json=body, headers=auth_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json()["text"] == "fake transcript"
    adapter = runtime_client.app.state.seen[-1]["adapter"]
    assert adapter.seen_transcribe == {
        "audio": b"fake-audio", "filename": "clip.wav", "mime_type": "audio/wav"}


def test_audio_speech_canonical(runtime_client, auth_headers):
    body = invoke_body(endpoint="audio/speech", prompt="say hello",
                       media_options={"voice": "alloy", "response_format": "wav"})
    resp = runtime_client.post("/internal/v1/invoke", json=body, headers=auth_headers)
    assert resp.status_code == 200, resp.text
    parsed = ProviderResponseBody(**resp.json())
    assert parsed.media[0].kind == "audio"
    assert parsed.media[0].mime_type == "audio/wav"
    assert base64.b64decode(parsed.media[0].data_b64) == b"fake-speech-bytes"
    adapter = runtime_client.app.state.seen[-1]["adapter"]
    assert adapter.seen_speak == {"text": "say hello",
                                  "options": {"voice": "alloy", "response_format": "wav"}}


def test_video_generations_canonical(runtime_client, auth_headers):
    body = invoke_body(endpoint="video/generations", prompt="a flying squirrel",
                       media_options={"size": "1280x720", "seconds": 4})
    resp = runtime_client.post("/internal/v1/invoke", json=body, headers=auth_headers)
    assert resp.status_code == 200, resp.text
    parsed = ProviderResponseBody(**resp.json())
    assert parsed.media[0].kind == "video"
    assert parsed.media[0].mime_type == "video/mp4"
    assert base64.b64decode(parsed.media[0].data_b64) == b"fake-video-bytes"
    adapter = runtime_client.app.state.seen[-1]["adapter"]
    assert adapter.seen_video["prompt"] == "a flying squirrel"
    assert adapter.seen_video["options"]["size"] == "1280x720"
    assert adapter.seen_video["options"]["seconds"] == 4
    assert adapter.seen_video["options"]["deadline"] == pytest.approx(60.0)  # deadline_ms


@pytest.mark.parametrize(
    "status,code,retryable",
    [
        (401, "INVALID_CREDENTIALS", False),
        (403, "INVALID_CREDENTIALS", False),
        (404, "MODEL_NOT_FOUND", False),
        (429, "RATE_LIMITED", True),
        (500, "MODEL_UNAVAILABLE", True),
        (503, "MODEL_UNAVAILABLE", True),
        (400, "PROVIDER_ERROR", True),
    ],
)
def test_provider_http_error_mapping(status, code, retryable):
    exc = ProviderHTTPError(status, provider_code="upstream_code",
                            message=f"provider error {status}: upstream detail")
    _http_status, payload = provider_error_payload(exc, "req-map-1")
    assert payload["success"] is False
    assert payload["request_id"] == "req-map-1"
    assert payload["provider_status"] == status
    assert payload["provider_code"] == "upstream_code"
    assert payload["error"]["code"] == code
    assert payload["error"]["retryable"] is retryable


def test_invoke_typed_http_error_envelope(auth_headers, monkeypatch):
    """A typed 429 from the adapter surfaces normalized on the wire."""
    from fastapi.testclient import TestClient

    from apps.runtime_app.main import create_app

    from .conftest import FakeCredentialProvider, fake_probe_ok, make_adapter_factory

    seen: list = []
    typed = ProviderHTTPError(429, provider_code="rate_limited",
                              message="provider error 429: slow down")
    app = create_app(
        credential_provider=FakeCredentialProvider(),
        adapter_factory=make_adapter_factory(seen, raise_error=typed),
        probe_fn=fake_probe_ok,
    )
    with TestClient(app) as client:
        resp = client.post("/internal/v1/invoke", json=invoke_body(), headers=auth_headers)
    assert resp.status_code == 502, resp.text
    payload = resp.json()
    assert payload["provider_status"] == 429
    assert payload["provider_code"] == "rate_limited"
    assert payload["error"]["code"] == "RATE_LIMITED"
    assert payload["error"]["retryable"] is True
