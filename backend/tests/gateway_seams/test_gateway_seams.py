"""Gateway cell: STAGE1-SEAM HTTP cutover paths (INT-SVC-001..009).

Stage 1 runs the same-process fallbacks verbatim (no base URL set); the HTTP
branches only engage when the owning service deploys. These tests pin both
sides: fallbacks delegate to today's engines byte-identically, envelopes are
contract-shaped, `_http_ready` gating never fires without a credential_ref,
and the provider-runtime wire parsers map provider signals without branching on them.
"""

import asyncio

import pytest

from tollms.services.clients import platform
from tollms.services.clients import provider_runtime
from tollms.services.clients import transport
from tollms.services.clients import workspace
from tollms.services.gateway.adapters.base import (
    ChatMessage,
    ChatResult,
    StreamChunk,
)
from tollms.services.gateway.unified import UnifiedRequest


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
    import tollms.services.gateway.dispatch as dispatch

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
    from tollms.services import request_logs as engine

    monkeypatch.setattr(engine, "record", lambda _db, entry: "recorded")
    assert workspace.append_request_log(db, object()) == "recorded"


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
    from tollms.api.gateway import service as inapp
    from tollms.api.public_gateway import service as public

    assert inapp.find_for_model is workspace.find_model_entry
    assert public.find_for_model is workspace.find_model_entry
    assert public.log_request is platform.append_api_log
