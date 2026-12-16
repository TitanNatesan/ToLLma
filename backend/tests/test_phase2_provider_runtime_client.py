"""Phase 2 provider-runtime client regressions (tests only, hermetic).

Pins the canonical client seam:
- armed (PROVIDER_RUNTIME_BASE_URL set): HTTP invoke via internal_post with
  credential_ref + service_identity, deadline-derived timeout (never the
  transport's fixed 50s), streaming via pooled httpx SSE;
- armed without envelope/ref fails closed and NEVER calls the adapter
  directly (no direct adapter pipeline in the production path);
- offline (URL unset): embedded transport runs the SAME execution core
  (tools/sampling forwarded through dispatch), media endpoints included;
- probe routes through /probe armed (identity + ref) and run_probe offline.
"""

import asyncio

import pytest

from tollms.core.exceptions import ServiceUnavailableError
from tollms.services.adapters.base import (
    BaseProviderAdapter,
    ChatMessage,
    DiscoveredModel,
    StreamChunk,
)
from tollms.services.adapters.unified import UnifiedRequest
from tollms.services.clients import provider_runtime as pr
from tollms.services.clients import transport as transport_mod

REF = {"ref": "vault:s3-cred:deadbeefcafe", "expires_at": "2099-01-01T00:00:00+00:00"}
TOOLS = [{"type": "function", "function": {"name": "lookup"}}]


def _armed(monkeypatch):
    monkeypatch.setattr(pr, "base_url", lambda svc: "http://runtime:8102")


def _offline(monkeypatch):
    monkeypatch.setattr(pr, "base_url", lambda svc: None)


class RecordingAdapter(BaseProviderAdapter):
    """Records execution-core dispatch kwargs; canned chat/media."""

    endpoint = "chat_completions"

    async def chat_stream(self, messages, tools=None, tool_choice=None, *,
                          max_tokens=None, temperature=None, top_p=None, stop=None):
        self.recorded = {
            "messages": list(messages), "tools": tools,
            "tool_choice": tool_choice,
            "sampling": {"max_tokens": max_tokens, "temperature": temperature,
                         "top_p": top_p, "stop": stop},
        }
        yield StreamChunk(delta="Hello", prompt_tokens=5, completion_tokens=7,
                          total_tokens=12, finish_reason="stop")

    async def validate_credentials(self):
        return True, "credentials valid", 1.0

    async def discover_models(self):
        return [DiscoveredModel(model_id="mock-1", name="Mock 1")]

    async def embed(self, inputs):
        self.recorded_embed = list(inputs)
        return [[0.1, 0.2]]

    async def generate_image(self, prompt, image_bytes=None, **options):
        self.last_media_usage = {"input_tokens": 10}
        return b"\x89PNG-fake"

    async def transcribe(self, audio, filename, mime_type):
        return "offline transcript"


def _unified(**overrides):
    kw = dict(
        endpoint="chat_completions",
        model_identifier="openai/mock-1",
        messages=[ChatMessage(role="user", content="hi")],
        tools=TOOLS, tool_choice="auto", temperature=0.7, top_p=0.9,
        stop=["END"], max_tokens=64,
    )
    kw.update(overrides)
    return UnifiedRequest(**kw)


def test_armed_chat_http_envelope_ref_and_deadline_timeout(monkeypatch):
    _armed(monkeypatch)
    captured = {}

    async def fake_post(service, path, **kwargs):
        captured.update(service=service, path=path, **kwargs)
        return {"text": "Hello", "prompt_tokens": 5, "completion_tokens": 7,
                "total_tokens": 12, "finish_reason": "stop"}

    monkeypatch.setattr(pr, "internal_post", fake_post)
    adapter = RecordingAdapter(credentials={}, model_id="mock-1")
    result = asyncio.run(pr.chat(
        adapter, [], provider_key="k", request_id="req-armed-1",
        unified=_unified(), deadline_ms=45_000, credential_ref=REF,
        provider_type="OPENAI",
    ))
    assert result.text == "Hello"
    assert captured["service"] == "provider_runtime"
    assert captured["path"] == pr.INVOKE_PATH
    payload = captured["payload"]
    assert payload["credential_ref"] == REF
    assert payload["service_identity"] == "gateway"
    assert payload["tools"] == TOOLS and payload["tool_choice"] == "auto"
    assert payload["temperature"] == 0.7 and payload["top_p"] == 0.9
    assert payload["stop"] == ["END"] and payload["max_tokens"] == 64
    assert payload["request_id"] == "req-armed-1"
    # Deadline-derived timeout — NOT the transport's fixed 50s default.
    assert captured["deadline_ms"] == 45_000
    assert captured["timeout"] == pytest.approx(45.0)
    assert not hasattr(adapter, "recorded")  # adapter never executed locally


def test_armed_without_ref_fails_closed_never_direct(monkeypatch):
    _armed(monkeypatch)

    async def boom_post(*a, **k):  # pragma: no cover - must not be called
        raise AssertionError("internal_post must not run without a ref")

    monkeypatch.setattr(pr, "internal_post", boom_post)
    adapter = RecordingAdapter(credentials={}, model_id="mock-1")
    with pytest.raises(ServiceUnavailableError):
        asyncio.run(pr.chat(
            adapter, [], provider_key="k", request_id="req-noref",
            unified=_unified(), provider_id=None, credential_ref=None,
        ))
    assert not hasattr(adapter, "recorded")


def test_armed_no_envelope_never_calls_adapter(monkeypatch):
    _armed(monkeypatch)
    adapter = RecordingAdapter(credentials={}, model_id="mock-1")

    async def _chat():
        return await pr.chat(adapter, [], provider_key="k")

    with pytest.raises(ServiceUnavailableError):
        asyncio.run(_chat())

    async def _stream():
        return [c async for c in pr.chat_stream(adapter, [])]

    with pytest.raises(ServiceUnavailableError):
        asyncio.run(_stream())
    assert not hasattr(adapter, "recorded")


class _FakeStreamResponse:
    def raise_for_status(self):
        return None

    async def aiter_lines(self):
        yield 'data: {"delta": "Hel", "prompt_tokens": 5}'
        yield 'data: {"delta": "lo", "finish_reason": "stop", "tool_call_delta": {"index": 0, "id": "c1"}}'
        yield "data: [DONE]"


class _FakeStreamCtx:
    def __init__(self, capture):
        self._capture = capture

    async def __aenter__(self):
        return _FakeStreamResponse()

    async def __aexit__(self, *exc):
        return False


class _FakePooledClient:
    def __init__(self, capture):
        self._capture = capture

    def stream(self, method, url, **kwargs):
        self._capture.update(method=method, url=url, **kwargs)
        return _FakeStreamCtx(self._capture)


def test_armed_streaming_envelope_ref_and_deadline_timeout(monkeypatch):
    _armed(monkeypatch)
    capture = {}
    monkeypatch.setattr(
        transport_mod, "pooled_client", lambda: _FakePooledClient(capture))
    adapter = RecordingAdapter(credentials={}, model_id="mock-1")
    adapter.timeout = 120.0

    async def collect():
        return [c async for c in pr.chat_stream(
            adapter, [], request_id="req-stream-1", unified=_unified(stream=True),
            deadline_ms=30_000, credential_ref=REF, provider_type="OPENAI",
        )]

    chunks = asyncio.run(collect())
    assert "".join(c.delta for c in chunks) == "Hello"
    assert chunks[-1].finish_reason == "stop"
    assert chunks[-1].tool_call_delta and chunks[-1].tool_call_delta["id"] == "c1"
    assert capture["url"] == "http://runtime:8102" + pr.INVOKE_PATH
    assert capture["json"]["credential_ref"] == REF
    assert capture["json"]["service_identity"] == "gateway"
    assert capture["json"]["tools"] == TOOLS
    assert capture["headers"]["X-Request-ID"] == "req-stream-1"
    # Streaming timeout = min(family 120s, deadline 30s), never fixed 50s.
    assert capture["timeout"].read == pytest.approx(30.0)


def test_offline_embedded_uses_same_execution_core(monkeypatch):
    _offline(monkeypatch)
    adapter = RecordingAdapter(credentials={}, model_id="mock-1")
    result = asyncio.run(pr.chat(
        adapter, [ChatMessage(role="user", content="hi")], provider_key="k",
        request_id="req-offline-1", unified=_unified(), provider_type="OPENAI",
    ))
    assert result.text == "Hello"
    # dispatch forwarded tools/tool_choice + sampling kwargs to the adapter.
    assert adapter.recorded["tools"] == TOOLS
    assert adapter.recorded["tool_choice"] == "auto"
    assert adapter.recorded["sampling"]["temperature"] == 0.7
    assert adapter.recorded["sampling"]["top_p"] == 0.9
    assert adapter.recorded["sampling"]["stop"] == ["END"]
    assert adapter.recorded["sampling"]["max_tokens"] == 64
    # apply_request_tuning separated request vs model fields.
    assert adapter.request_temperature == 0.7
    assert adapter.request_max_tokens == 64
    assert adapter.max_output_tokens is None


def test_offline_streaming_tools_forwarded(monkeypatch):
    _offline(monkeypatch)
    adapter = RecordingAdapter(credentials={}, model_id="mock-1")

    async def collect():
        return [c async for c in pr.chat_stream(
            adapter, [], request_id="req-offline-s",
            unified=_unified(stream=True), provider_type="OPENAI",
        )]

    chunks = asyncio.run(collect())
    assert "".join(c.delta for c in chunks) == "Hello"
    assert adapter.recorded["tools"] == TOOLS


def test_offline_media_endpoints_via_canonical_core(monkeypatch):
    _offline(monkeypatch)
    adapter = RecordingAdapter(credentials={}, model_id="mock-1")
    usage_out: dict = {}
    data = asyncio.run(pr.call_endpoint(
        adapter, "images/generations", provider_key="k", request_id="r-img",
        unified=UnifiedRequest(endpoint="images/generations",
                               model_identifier="openai/mock-1",
                               prompt="a circle"),
        provider_type="OPENAI", media_usage_out=usage_out,
    ))
    assert data == b"\x89PNG-fake"
    assert usage_out == {"input_tokens": 10}

    text = asyncio.run(pr.call_endpoint(
        adapter, "audio/transcriptions", provider_key="k", request_id="r-audio",
        unified=UnifiedRequest(endpoint="audio/transcriptions",
                               model_identifier="openai/mock-1",
                               media_options={"filename": "a.wav",
                                              "mime_type": "audio/wav"}),
        provider_type="OPENAI", audio=b"fake-audio",
    ))
    assert text == "offline transcript"

    vectors = asyncio.run(pr.call_endpoint(
        adapter, "embeddings", provider_key="k", request_id="r-emb",
        unified=UnifiedRequest(endpoint="embeddings",
                               model_identifier="openai/mock-1", prompt="x"),
        provider_type="OPENAI",
    ))
    assert vectors == [[0.1, 0.2]]


def test_timeout_seconds_deadline_derived():
    assert pr._timeout_seconds(45_000) == pytest.approx(45.0)  # noqa: SLF001
    assert pr._timeout_seconds(5_000) == pytest.approx(5.0)  # noqa: SLF001
    assert pr._timeout_seconds(None, fallback=60.0) == pytest.approx(60.0)  # noqa: SLF001


def test_armed_probe_identity_ref_and_timeout(monkeypatch):
    _armed(monkeypatch)
    captured = {}

    async def fake_post(service, path, **kwargs):
        captured.update(service=service, path=path, **kwargs)
        return {"valid": True, "message": "ok", "latency_ms": 3.0,
                "models": [{"model_id": "mock-1", "endpoint_type": "chat_completions"}]}

    monkeypatch.setattr(pr, "internal_post", fake_post)
    result = asyncio.run(pr.probe(
        "OPENAI", credential_ref=REF, request_id="probe-armed-1"))
    assert result.valid is True
    assert [m.model_id for m in result.models] == ["mock-1"]
    payload = captured["payload"]
    assert payload["service_identity"] == "gateway"
    assert payload["credential_ref"] == REF
    assert captured["timeout"] == pytest.approx(60.0)  # probe deadline, not 50s
    assert captured["request_id"] == "probe-armed-1"


def test_offline_probe_validates_then_discovers(monkeypatch):
    _offline(monkeypatch)
    adapter = RecordingAdapter(credentials={"api_key": "k"}, model_id="")
    result = asyncio.run(pr.probe(
        "OPENAI", credentials={"api_key": "k"}, request_id="probe-off-1",
        offline_adapter_factory=lambda *a, **k: adapter,
    ))
    assert result.valid is True
    assert [m.model_id for m in result.models] == ["mock-1"]
