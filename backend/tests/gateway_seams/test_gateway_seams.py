"""Gateway cell: STAGE1-SEAM HTTP cutover paths (INT-SVC-001..009).

Stage 1 runs the same-process fallbacks verbatim (no base URL set); the HTTP
branches only engage when the owning service deploys. These tests pin both
sides: fallbacks delegate to today's engines byte-identically, envelopes are
contract-shaped, `_http_ready` gating never fires without a credential_ref,
and the provider-runtime wire parsers map provider signals without branching on them.
"""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from tollms.core.exceptions import ProviderTimeoutError, classify_provider_failure
from tollms.services.clients import platform
from tollms.services.clients import provider_runtime
from tollms.services.clients import transport
from tollms.services.clients import workspace
from tollms.services.adapters.base import (
    ChatMessage,
    ChatResult,
    StreamChunk,
)
from tollms.services.adapters.unified import UnifiedRequest


def _unified(**kw) -> UnifiedRequest:
    base = {
        "endpoint": "chat_completions",
        "model_identifier": "openai/gpt-x",
        "messages": [ChatMessage(role="user", content="hi")],
        "stream": False,
    }
    base.update(kw)
    return UnifiedRequest(**base)


# --- transport gating --------------------------------------------------------


# Canonical env names (+ the shared alias the Settings gate also honors) —
# every row below starts unwired.
_ALL_BASE_URL_VARS = (
    "PROVIDER_RUNTIME_BASE_URL",
    "PLATFORM_BASE_URL",
    "WORKSPACE_BASE_URL",
    "PLATFORM_WORKSPACE_BASE_URL",
)


def test_no_base_url_in_stage1(monkeypatch):
    for var in _ALL_BASE_URL_VARS:
        monkeypatch.delenv(var, raising=False)
    for svc in (
        "provider_runtime", "platform", "workspace",
    ):
        assert transport.base_url(svc) is None


def test_transport_shared_alias_and_canonical_precedence(monkeypatch):
    """Shared PLATFORM_WORKSPACE_BASE_URL wires platform+workspace; canonical wins."""
    for var in _ALL_BASE_URL_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("PLATFORM_WORKSPACE_BASE_URL", "http://shared:8000")
    assert transport.base_url("platform") == "http://shared:8000"
    assert transport.base_url("workspace") == "http://shared:8000"
    # Canonical still wins when both shared + canonical are set.
    monkeypatch.setenv("PLATFORM_BASE_URL", "http://canonical-p:8000")
    monkeypatch.setenv("WORKSPACE_BASE_URL", "http://canonical-w:8000")
    assert transport.base_url("platform") == "http://canonical-p:8000"
    assert transport.base_url("workspace") == "http://canonical-w:8000"


def test_service_headers_never_carry_secrets(monkeypatch):
    # Isolate from the devenv token: this row pins the unset-token shape.
    monkeypatch.delenv("INTERNAL_SERVICE_TOKEN", raising=False)
    headers = transport.service_headers(
        request_id="r1", deadline_ms=500, idempotency_key="k" * 200,
    )
    assert headers["X-Request-ID"] == "r1"
    assert headers["X-Deadline-Ms"] == "500"
    assert headers["X-Service-Name"] == "gateway"
    assert headers["Idempotency-Key"] == "k" * 128  # capped, never raw bulk
    assert "Authorization" not in headers
    assert all("key" not in k.lower() or k == "Idempotency-Key"
               for k in headers)


def test_http_ready_requires_both_url_and_credential(monkeypatch):
    env = _unified()
    envelope = provider_runtime.invoke_envelope(env, request_id="r")
    assert envelope["credential_ref"] is None
    assert provider_runtime._http_ready(envelope) is False
    # Even with a URL, a missing credential_ref stays on the fallback path.
    monkeypatch.setattr(
        transport, "base_url", lambda svc: "http://provider-runtime:1"
    )
    monkeypatch.setattr(
        provider_runtime, "base_url", lambda svc: "http://provider-runtime:1"
    )
    assert provider_runtime._http_ready(envelope) is False
    ready = provider_runtime.invoke_envelope(
        env, request_id="r", credential_ref={"ref": "abc"},
    )
    assert provider_runtime._http_ready(ready) is True


def test_invoke_envelope_contract_shape():
    env = provider_runtime.invoke_envelope(
        _unified(
            system="sys", max_tokens=5, temperature=0.5, tools=[{"type": "f"}],
            prompt="p", media_options={"size": "s"},
        ),
        request_id="req-1", deadline_ms=1000,
        credential_ref={"ref": "c"}, idempotency_key="idem",
    )
    assert env["endpoint"] == "chat_completions"
    assert env["request_id"] == "req-1"
    assert env["deadline_ms"] == 1000
    assert env["service_identity"] == "gateway"
    assert env["idempotency_key"] == "idem"
    assert env["messages"][0] == {
        "role": "user", "content": "hi", "media": [], "extra": {},
    }
    assert env["system"] == "sys" and env["max_tokens"] == 5


def test_result_from_wire_maps_usage_and_tools():
    out = provider_runtime._result_from_wire({
        "text": "hello",
        "usage": {"prompt": 3, "completion": 4, "total": 7,
                  "cache_read": 1, "cache_write": 2, "reasoning": 0},
        "tool_calls": [{"id": "c1", "name": "t", "arguments": "{}"}],
        "finish_reason": "stop",
        "unknown_future_field": "ignored",
    })
    assert isinstance(out, ChatResult)
    assert (out.prompt_tokens, out.completion_tokens, out.total_tokens) == (3, 4, 7)
    assert (out.cache_read_tokens, out.cache_write_tokens) == (1, 2)
    assert out.tool_calls == [{"id": "c1", "name": "t", "arguments": "{}"}]
    assert out.finish_reason == "stop"


# --- same-process fallbacks are verbatim -------------------------------------


class _FakeAdapter:
    def __init__(self, result: ChatResult, chunks: list[StreamChunk] | None = None):
        self._result = result
        self._chunks = chunks or []
        self.chat_calls = 0

    async def chat(self, messages, **kwargs):
        self.chat_calls += 1
        return self._result

    async def chat_stream(self, messages, **kwargs):
        for chunk in self._chunks:
            yield chunk


def test_provider_runtime_chat_fallback_is_guarded_call(monkeypatch):
    adapter = _FakeAdapter(ChatResult(text="ok", prompt_tokens=1))
    seen = {}

    async def _guarded(fn, provider_key=None):
        seen["key"] = provider_key
        return await fn()

    import tollms.services.reliability.breaker as breaker

    monkeypatch.setattr(breaker, "guarded_call", _guarded)
    out = asyncio.run(
        provider_runtime.chat(adapter, [{"role": "user"}], provider_key="pk-1")
    )
    assert out.text == "ok"
    assert seen["key"] == "pk-1"  # breaker still owns the call
    assert adapter.chat_calls == 1


def test_provider_runtime_chat_stream_fallback_no_retry_after_bytes():
    chunks = [StreamChunk(delta="a"), StreamChunk(delta="b")]

    async def _main():
        return [c async for c in provider_runtime.chat_stream(
            _FakeAdapter(ChatResult(text=""), chunks), [{"role": "user"}]
        )]

    assert [c.delta for c in asyncio.run(_main())] == ["a", "b"]


def test_provider_runtime_call_endpoint_falls_back_to_dispatch(monkeypatch):
    import tollms.services.adapters.dispatch as dispatch

    async def _fake(adapter, endpoint, provider_key=None, **kwargs):
        return ("endpoint", endpoint, provider_key, kwargs)

    monkeypatch.setattr(dispatch, "call_endpoint", _fake)
    out = asyncio.run(
        provider_runtime.call_endpoint(object(), "embeddings", provider_key="p",
                                inputs=["x"])
    )
    assert out == ("endpoint", "embeddings", "p", {"inputs": ["x"]})


def test_workspace_model_entry_fallback_and_http_parse(monkeypatch, db):
    import tollms.services.model_repository.lookup as lookup

    monkeypatch.setattr(
        lookup, "find_for_model", lambda _db, pt, ml: f"repo:{pt}:{ml}"
    )
    assert workspace.find_model_entry(db, "OPENAI", "m") == "repo:OPENAI:m"

    # Runtime transport: per-1M Decimal-as-string -> per-token floats.
    async def _post(service, path, **kw):
        assert service == "workspace" and path == workspace.MODEL_ENTRY_PATH
        return {
            "pricing": {"input": "3000000", "output": "10000000",
                        "cache_read": None, "cache_write": "500000",
                        "reasoning": "2000000"},
            "supports_prompt_caching": True,
            "pricing_pin": "pin-1",
        }

    monkeypatch.setattr(
        workspace, "base_url", lambda svc: "http://workspace:1"
    )
    monkeypatch.setattr(workspace, "internal_post", _post)
    entry = workspace.find_model_entry(db, "OPENAI", "m")
    assert entry.input_cost == pytest.approx(3.0)
    assert entry.output_cost == pytest.approx(10.0)
    assert entry.cache_read_cost is None
    assert entry.cache_write_cost == pytest.approx(0.5)
    assert entry.reasoning_cost == pytest.approx(2.0)
    assert entry.supports_prompt_caching is True
    assert entry.pricing_pin_hint == "pin-1"


def test_workspace_guardrail_fallbacks_are_verbatim(monkeypatch, db):
    import tollms.services.guardrails.enforcement as enforcement

    monkeypatch.setattr(
        enforcement, "check_pre_sync", lambda *a, **k: "pre-ok"
    )
    monkeypatch.setattr(
        enforcement, "record_post_sync", lambda *a, **k: "post-ok"
    )
    assert workspace.guardrail_pre(db, text="t") == "pre-ok"
    assert workspace.guardrail_post(db, text="t") == "post-ok"


def test_workspace_request_log_fallback_records(monkeypatch, db):
    from tollms.models.request_log import RequestLog
    from tollms.services.ledger import seams

    saved = RequestLog()
    db.add(saved)
    db.flush()
    seen = {}

    def _append(_db, *, target, request_id, row):
        seen.update(target=target, request_id=request_id, row=row)
        return False, str(saved.id)

    monkeypatch.setattr(seams, "ledger_append", _append)
    fields = (
        "user_id", "org_id", "api_key_id", "conversation_id", "message_id",
        "provider_id", "model_id", "request_started_at",
        "request_completed_at", "latency_ms", "prompt_tokens",
        "completion_tokens", "total_tokens", "cache_read_tokens",
        "cache_write_tokens", "reasoning_tokens", "input_cost",
        "output_cost", "total_cost", "error_code", "is_regeneration",
        "is_streaming", "usage_estimated",
    )
    entry = SimpleNamespace(request_id="req-1", **dict.fromkeys(fields))
    assert workspace.append_request_log(db, entry) is saved
    assert seen["target"] == "request_logs"
    assert seen["request_id"] == "req-1"


def test_platform_key_context_round_trip():
    wire = {
        "key_id": "11111111-1111-1111-1111-111111111111",
        "user_id": "22222222-2222-2222-2222-222222222222",
        "name": "k", "key_prefix": "tma_x", "enabled": True,
        "expires_at": None,
        "policy": {"rpm": 60, "max_budget_usd": "5"},
        "org_id": None,
        "model_permissions": [{"provider_id": "33333333-3333-3333-3333-333333333333",
                               "model_id": None, "enabled": True, "rpm": 10}],
        "allow_rules": [], "deny_rules": [],
        "owner_is_active": True, "owner_is_deleted": False,
        "owner_pending_deletion": False,
        "future_field": "ignored",
    }
    ctx = platform._context_from_wire(wire)
    assert str(ctx.key_id) == wire["key_id"]
    assert str(ctx.user_id) == wire["user_id"]
    assert ctx.policy.rpm == 60
    assert ctx.model_permissions[0].rpm == 10
    assert ctx.model_permissions[0].model_id is None


def test_seam_bindings_are_the_patch_surface():
    """Module-global seam names are the long-standing patch surface for
    tests — call sites must go through them, never the engines directly."""
    from tollms.api.gateway import _shared as inapp
    from tollms.api.public_gateway import _shared as public

    assert inapp.find_for_model is workspace.find_model_entry
    assert public.find_for_model is workspace.find_model_entry
    assert public.log_request is platform.append_api_log


# --- BE-12 gate: HTTP streaming timeouts, SSE parsing, idle-gap ----------



class _Be12StreamResponse:
    def __init__(self, lines, exc_after=None):
        self._lines = list(lines)
        self._exc_after = exc_after

    def raise_for_status(self):
        return None

    async def aiter_lines(self):
        for line in self._lines:
            yield line
        if self._exc_after is not None:
            raise self._exc_after


class _Be12StreamCM:
    def __init__(self, response):
        self._response = response

    async def __aenter__(self):
        return self._response

    async def __aexit__(self, *exc):
        return False


def _install_be12_fake_httpx(monkeypatch, *, lines=(), exc_after=None):
    # Pooled-client contract: production calls pooled_client() once per loop,
    # then passes the per-request timeout to the pooled client's stream().
    # Capture that per-request timeout (never constructor state).
    captured = {"timeout": None, "client_count": 0, "stream_calls": 0}
    response = _Be12StreamResponse(lines, exc_after)

    class _FakePooledClient:
        def stream(self, method, url, json=None, headers=None, **kwargs):
            captured["stream_calls"] += 1
            captured["method"] = method
            captured["url"] = url
            captured["timeout"] = kwargs.get("timeout")
            return _Be12StreamCM(response)

    def _fake_pooled_client():
        captured["client_count"] += 1
        return _FakePooledClient()

    monkeypatch.setattr(transport, "pooled_client", _fake_pooled_client)
    return captured


def _be12_drive_http(monkeypatch, adapter, *, deadline_ms=None, lines=(), exc_after=None):
    captured = _install_be12_fake_httpx(monkeypatch, lines=lines, exc_after=exc_after)
    monkeypatch.setattr(
        provider_runtime, "base_url", lambda svc: "http://provider-runtime:1"
    )

    async def _main():
        return [chunk async for chunk in provider_runtime.chat_stream(
            adapter, [{"role": "user", "content": "hi"}],
            unified=_unified(stream=True), deadline_ms=deadline_ms,
            credential_ref={"ref": "abc"},
        )]

    chunks = asyncio.run(_main())
    return captured, chunks


def _assert_be12_timeout(captured, expected):
    timeout = captured["timeout"]
    assert isinstance(timeout, httpx.Timeout)
    assert (timeout.connect, timeout.read, timeout.write, timeout.pool) == (expected,) * 4


_DONE_LINES = ['data: {"delta": "x"}', "data: [DONE]"]


def test_be12_http_timeout_deadline_wins(monkeypatch):
    captured, _chunks = _be12_drive_http(
        monkeypatch, SimpleNamespace(timeout=120), deadline_ms=5000, lines=_DONE_LINES
    )
    _assert_be12_timeout(captured, 5.0)


def test_be12_http_timeout_family_fallback(monkeypatch):
    captured, _chunks = _be12_drive_http(
        monkeypatch, SimpleNamespace(timeout=30), deadline_ms=None, lines=_DONE_LINES
    )
    _assert_be12_timeout(captured, 30.0)
    captured, _chunks = _be12_drive_http(
        monkeypatch, SimpleNamespace(), deadline_ms=None, lines=_DONE_LINES
    )
    _assert_be12_timeout(captured, 120.0)
    captured, _chunks = _be12_drive_http(
        monkeypatch, SimpleNamespace(timeout=0), deadline_ms=None, lines=_DONE_LINES
    )
    _assert_be12_timeout(captured, 120.0)


def test_be12_http_timeout_min_semantics(monkeypatch):
    captured, _chunks = _be12_drive_http(
        monkeypatch, SimpleNamespace(timeout=2), deadline_ms=60000, lines=_DONE_LINES
    )
    _assert_be12_timeout(captured, 2.0)


def test_be12_http_timeout_floor_direct(monkeypatch):
    captured = _install_be12_fake_httpx(monkeypatch, lines=_DONE_LINES)
    monkeypatch.setattr(
        provider_runtime, "base_url", lambda svc: "http://provider-runtime:1"
    )
    env = provider_runtime.invoke_envelope(_unified(stream=True), request_id="r1")

    async def _main():
        return [chunk async for chunk in provider_runtime._http_chat_stream(
            env, None, None, timeout_secs=0.0
        )]

    asyncio.run(_main())
    _assert_be12_timeout(captured, 0.001)


def test_be12_http_timeout_zero_deadline(monkeypatch):
    captured, _chunks = _be12_drive_http(
        monkeypatch, SimpleNamespace(timeout=120), deadline_ms=0, lines=_DONE_LINES
    )
    _assert_be12_timeout(captured, 0.001)


def test_be12_http_chunk_parsing_unchanged(monkeypatch):
    payload = {
        "delta": "hello",
        "prompt_tokens": 3,
        "completion_tokens": 2,
        "total_tokens": 5,
        "cache_read_tokens": 1,
        "cache_write_tokens": 4,
        "reasoning_tokens": 6,
        "images": [{"kind": "image", "mime_type": "image/png", "data_b64": "AA=="}],
        "tool_call_delta": {"index": 0, "id": "c1", "name": "f", "arguments_delta": "{}"},
        "finish_reason": "stop",
    }
    lines = [
        "data: " + json.dumps(payload),
        ": ping",
        "data: {not-json",
        "data: [DONE]",
        'data: {"delta": "must-not-appear"}',
    ]
    captured, chunks = _be12_drive_http(
        monkeypatch, SimpleNamespace(timeout=30), lines=lines
    )
    assert chunks == [StreamChunk(
        delta="hello",
        prompt_tokens=3,
        completion_tokens=2,
        total_tokens=5,
        cache_read_tokens=1,
        cache_write_tokens=4,
        reasoning_tokens=6,
        images=payload["images"],
        tool_call_delta=payload["tool_call_delta"],
        finish_reason="stop",
    )]
    assert captured["stream_calls"] == 1


def test_be12_http_idle_gap_timeout_after_first_chunk(monkeypatch):
    exc = httpx.ReadTimeout(
        "read timeout idle gap",
        request=httpx.Request("POST", "http://provider-runtime:1/internal/v1/invoke"),
    )
    captured = _install_be12_fake_httpx(
        monkeypatch,
        lines=['data: {"delta": "first"}'],
        exc_after=exc,
    )
    monkeypatch.setattr(
        provider_runtime, "base_url", lambda svc: "http://provider-runtime:1"
    )
    delivered = []

    async def _main():
        async for chunk in provider_runtime.chat_stream(
            SimpleNamespace(timeout=30), [{"role": "user", "content": "hi"}],
            unified=_unified(stream=True), credential_ref={"ref": "abc"},
        ):
            delivered.append(chunk)

    with pytest.raises(httpx.ReadTimeout) as excinfo:
        asyncio.run(_main())
    assert delivered == [StreamChunk(delta="first")]
    assert captured["client_count"] == 1
    assert captured["stream_calls"] == 1
    assert type(classify_provider_failure(excinfo.value)) is ProviderTimeoutError
