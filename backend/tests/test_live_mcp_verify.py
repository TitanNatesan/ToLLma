"""Live MCP verification (FastMCP 1.28.1 probe server, host 127.0.0.1:8123).

Run (from repo root):
  docker compose exec -e TOLLMS_TEST_DB=tollms_test_mcp -e VALKEY_DB=12 \\
    backend python -m pytest tests/test_live_mcp_verify.py -q

Live evidence (host python has ``mcp``; backend image does not, so the
server was probed from the host and its exact payloads are replayed here):
  - real MCP client (initialize -> tools/list -> tools/call -> resources):
    VERIFIED (echo args pass through, fail/unknown come back isError=true).
  - bare HttpxMcpTransport-shaped POST (no Accept header, no handshake):
    VERIFIED 406 ``Not Acceptable: Client must accept application/json``,
    which the transport maps to ConnectionError (fail closed).
  - same POST with ``Accept: application/json, text/event-stream`` against
    a stateless server: VERIFIED 200 with standard tools/list + tools/call
    shapes (inputSchema key, result.content/isError envelope).
  - any localhost/loopback URL through the app: BLOCKED by the SSRF egress
    guard (allowlist narrows only; loopback is never permitted) — asserted
    below as correct fail-closed behavior, not worked around.

Two minimal source fixes in services/tools/mcp.py are pinned here:
  1. HttpxMcpTransport sends the MCP-required Accept header.
  2. prepare_call maps result.isError=true to ConnectionError (previously a
     failed tool would audit as ``succeeded`` with the error text as output).
"""
import uuid

import httpx
import pytest

from tollms.services.tools import mcp as mcp_engine
from tollms.services.tools import registry as registry_engine
from tollms.services.tools import security as security_engine

PUBLIC_IP_URL = "http://93.184.216.0/mcp"  # literal public IP: no DNS needed
LOOPBACK_URL = "http://127.0.0.1:8123/mcp"  # the live probe server's URL

# --- exact payloads captured live from FastMCP 1.28.1 (stateless+json) ---
LIVE_TOOLS_LIST = {
    "tools": [
        {"name": "echo", "description": "Echo back the input text.",
         "inputSchema": {"properties": {"text": {"title": "Text", "type": "string"}},
                         "required": ["text"], "title": "echoArguments",
                         "type": "object"},
         "outputSchema": {"properties": {"result": {"title": "Result"}}},
         "annotations": {"readOnlyHint": True}},
        {"name": "fail", "description": "Always fails with a server-side error.",
         "inputSchema": {"properties": {"mode": {"title": "Mode", "type": "string"}},
                         "title": "failArguments", "type": "object"}},
    ]
}
LIVE_ECHO_RESULT = {
    "content": [{"type": "text", "text": "echo:hi-live"}],
    "structuredContent": {"result": "echo:hi-live"}, "isError": False,
}
LIVE_FAIL_RESULT = {
    "content": [{"type": "text",
                 "text": "Error executing tool fail: boom-fail-tool:x"}],
    "isError": True,
}
LIVE_UNKNOWN_RESULT = {
    "content": [{"type": "text", "text": "Unknown tool: nope"}],
    "isError": True,
}
LIVE_406_BODY = {
    "jsonrpc": "2.0", "id": "server-error",
    "error": {"code": -32600,
              "message": "Not Acceptable: Client must accept application/json"},
}


class _Resp:
    def __init__(self, payload, status_code: int = 200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


def _fake_post(payload=None, *, exc=None, captured=None):
    def _post(url, **kwargs):
        if captured is not None:
            captured.update(url=url, kwargs=kwargs)
        if exc is not None:
            raise exc
        return _Resp(payload)
    return _post


def _live_routes():
    return {
        "tools/list": dict(LIVE_TOOLS_LIST),
        "tools/call": lambda params: (
            dict(LIVE_ECHO_RESULT) if params.get("name") == "echo"
            else dict(LIVE_FAIL_RESULT)),
    }


# --- transport: headers, timeout, server-error mapping ----------------------

def test_transport_sends_mcp_accept_header(monkeypatch) -> None:
    captured: dict = {}
    monkeypatch.setattr(mcp_engine.httpx, "post",
                        _fake_post({"result": {"tools": []}}, captured=captured))
    mcp_engine.HttpxMcpTransport(PUBLIC_IP_URL)("tools/list", {})
    accept = captured["kwargs"]["headers"]["Accept"]
    assert "application/json" in accept and "text/event-stream" in accept


def test_transport_bearer_header(monkeypatch) -> None:
    captured: dict = {}
    monkeypatch.setattr(mcp_engine.httpx, "post",
                        _fake_post({"result": {}}, captured=captured))
    mcp_engine.HttpxMcpTransport(PUBLIC_IP_URL, secret="s3cr3t")("tools/list", {})
    assert captured["kwargs"]["headers"]["Authorization"] == "Bearer s3cr3t"


def test_transport_timeout_maps(monkeypatch) -> None:
    monkeypatch.setattr(mcp_engine.httpx, "post",
                        _fake_post(exc=httpx.ConnectTimeout("slow")))
    with pytest.raises(TimeoutError):
        mcp_engine.HttpxMcpTransport(PUBLIC_IP_URL, timeout_s=0.1)("tools/list", {})


def test_transport_406_error_body_fails_closed(monkeypatch) -> None:
    monkeypatch.setattr(mcp_engine.httpx, "post", _fake_post(dict(LIVE_406_BODY)))
    with pytest.raises(ConnectionError, match="mcp error"):
        mcp_engine.HttpxMcpTransport(PUBLIC_IP_URL)("tools/list", {})


def test_transport_non_json_fails_closed(monkeypatch) -> None:
    monkeypatch.setattr(mcp_engine.httpx, "post",
                        _fake_post(ValueError("no json")))
    with pytest.raises(ConnectionError, match="non-JSON"):
        mcp_engine.HttpxMcpTransport(PUBLIC_IP_URL)("tools/list", {})


# --- discovery shape (live inputSchema tolerated) ----------------------------

def test_discover_live_shape(monkeypatch) -> None:
    monkeypatch.setattr(mcp_engine.httpx, "post",
                        _fake_post({"result": dict(LIVE_TOOLS_LIST)}))
    found = mcp_engine.discover(mcp_engine.HttpxMcpTransport(PUBLIC_IP_URL))
    by_name = {c.name: c for c in found}
    assert sorted(by_name) == ["echo", "fail"]
    assert by_name["echo"].schema["required"] == ["text"]


def test_discover_skips_nameless_and_non_object_schema() -> None:
    t = mcp_engine.MockMcpTransport({"tools/list": {"tools": [
        {"description": "no name"}, {"name": "ok", "schema": ["not-a-dict"]}]}})
    found = mcp_engine.discover(t)
    assert [(c.name, c.schema) for c in found] == [("ok", {})]


def test_discover_unknown_method_fails_closed() -> None:
    with pytest.raises(ConnectionError):
        mcp_engine.discover(mcp_engine.MockMcpTransport({}))


# --- SSRF: loopback never permitted (fail closed, by design) -----------------

def test_loopback_blocked_even_with_allowlist() -> None:
    with pytest.raises(Exception, match="egress_blocked"):
        mcp_engine.HttpxMcpTransport(LOOPBACK_URL)
    with pytest.raises(Exception, match="egress_blocked"):
        security_engine.assert_url_allowed(LOOPBACK_URL,
                                           allowlist=["127.0.0.1"])
    with pytest.raises(Exception, match="egress_blocked"):
        security_engine.assert_url_allowed("http://localhost:8123/mcp",
                                           allowlist=["localhost"])


def test_api_rejects_loopback_server(client, user_factory) -> None:
    user_factory()
    r = client.post("/api/v1/mcp-servers",
                    json={"name": "live", "base_url": LOOPBACK_URL,
                          "transport": "streamable-http"})
    assert r.status_code == 403, r.text
    assert "egress_blocked" in r.text


# --- app layer: discover -> register -> invoke (live-shaped payloads) --------

def test_app_discover_register_invoke_echo(client, user_factory, db) -> None:
    from tollms.api.tools import service as tools_service

    user = user_factory()
    uid = uuid.UUID(user["id"])
    r = client.post("/api/v1/mcp-servers",
                    json={"name": "live-mock", "base_url": PUBLIC_IP_URL,
                          "transport": "streamable-http"})
    assert r.status_code == 201, r.text
    server_id = uuid.UUID(r.json()["id"])

    found = tools_service.discover_server(
        db, server_id, uid,
        transport=mcp_engine.MockMcpTransport(_live_routes()))
    assert sorted(f["name"] for f in found) == ["echo", "fail"]
    again = tools_service.discover_server(
        db, server_id, uid,
        transport=mcp_engine.MockMcpTransport(_live_routes()))
    assert {f["tool_id"] for f in again} == {f["tool_id"] for f in found}

    echo_id = next(f["tool_id"] for f in found if f["name"] == "echo")
    result = registry_engine.invoke(
        db, echo_id, {"text": "hi-live"}, invoked_by=uid,
        transport=mcp_engine.MockMcpTransport(_live_routes()))
    assert result.status == "succeeded"
    assert "echo:hi-live" in (result.output or "")


def test_app_fail_and_unknown_tools_fail_closed(client, user_factory, db) -> None:
    from tollms.api.tools import service as tools_service
    from tollms.core.exceptions import ProviderError

    user = user_factory()
    uid = uuid.UUID(user["id"])
    r = client.post("/api/v1/mcp-servers",
                    json={"name": "live-mock2", "base_url": PUBLIC_IP_URL,
                          "transport": "streamable-http"})
    assert r.status_code == 201, r.text
    server_id = uuid.UUID(r.json()["id"])
    found = tools_service.discover_server(
        db, server_id, uid,
        transport=mcp_engine.MockMcpTransport(_live_routes()))
    echo_id = next(f["tool_id"] for f in found if f["name"] == "echo")

    # Live fail envelope (isError=true) must not audit as succeeded.
    with pytest.raises(ProviderError, match="mcp tool error"):
        registry_engine.invoke(
            db, echo_id, {"text": "x"}, invoked_by=uid,
            transport=mcp_engine.MockMcpTransport(
                {"tools/call": dict(LIVE_FAIL_RESULT)}))
    # Live unknown-tool envelope likewise fails closed.
    with pytest.raises(ProviderError, match="Unknown tool"):
        registry_engine.invoke(
            db, echo_id, {"text": "x"}, invoked_by=uid,
            transport=mcp_engine.MockMcpTransport(
                {"tools/call": dict(LIVE_UNKNOWN_RESULT)}))
    # Unknown transport method fails closed too.
    with pytest.raises(ProviderError):
        registry_engine.invoke(db, echo_id, {"text": "x"}, invoked_by=uid,
                               transport=mcp_engine.MockMcpTransport({}))


def test_app_allowlist_still_enforced_on_invoke(client, user_factory, db) -> None:
    from tollms.api.tools import service as tools_service

    user = user_factory()
    uid = uuid.UUID(user["id"])
    r = client.post("/api/v1/mcp-servers",
                    json={"name": "live-mock3", "base_url": PUBLIC_IP_URL,
                          "transport": "streamable-http"})
    server_id = uuid.UUID(r.json()["id"])
    found = tools_service.discover_server(
        db, server_id, uid,
        transport=mcp_engine.MockMcpTransport(_live_routes()))
    echo_id = next(f["tool_id"] for f in found if f["name"] == "echo")
    with pytest.raises(Exception, match="egress_blocked"):
        registry_engine.invoke(
            db, echo_id, {"text": "x"}, invoked_by=uid,
            allowlist=["other.example"],
            transport=mcp_engine.MockMcpTransport(_live_routes()))


def test_app_invoke_timeout_audited(client, user_factory, db) -> None:
    import time

    from sqlalchemy import select

    from tollms.core.exceptions import ProviderTimeoutError
    from tollms.models.tools import ToolInvocation

    user = user_factory()
    uid = uuid.UUID(user["id"])
    r = client.post("/api/v1/tools",
                    json={"name": "slow", "kind": "http",
                          "schema": {"type": "object"}, "timeout_s": 1})
    assert r.status_code == 201, r.text
    tool_id = uuid.UUID(r.json()["id"])

    def _slow(request):
        time.sleep(5)
        return registry_engine.TransportResponse(status=200, body={})

    with pytest.raises(ProviderTimeoutError):
        registry_engine.invoke(db, tool_id, {}, invoked_by=uid,
                               endpoint=PUBLIC_IP_URL, transport=_slow)
    row = db.scalar(select(ToolInvocation).where(
        ToolInvocation.tool_id == tool_id))
    assert row is not None and row.error_code == "tool_timeout"


# --- output validation --------------------------------------------------------

def test_output_validation_live_schema(client, user_factory, db) -> None:
    from tollms.api.tools import service as tools_service

    user = user_factory()
    uid = uuid.UUID(user["id"])
    r = client.post("/api/v1/mcp-servers",
                    json={"name": "live-mock4", "base_url": PUBLIC_IP_URL,
                          "transport": "streamable-http"})
    server_id = uuid.UUID(r.json()["id"])
    found = tools_service.discover_server(
        db, server_id, uid,
        transport=mcp_engine.MockMcpTransport(_live_routes()))
    echo_id = next(f["tool_id"] for f in found if f["name"] == "echo")
    # Live echo inputSchema requires text:str — missing/wrong type rejected.
    with pytest.raises(Exception):
        registry_engine.invoke(db, echo_id, {}, invoked_by=uid,
                               transport=mcp_engine.MockMcpTransport(
                                   _live_routes()))
    with pytest.raises(Exception):
        registry_engine.invoke(db, echo_id, {"text": 5}, invoked_by=uid,
                               transport=mcp_engine.MockMcpTransport(
                                   _live_routes()))
    # Output is capped and secret-shaped strings are redacted.
    assert len(security_engine.sanitize_output("x" * 5000)) == 4000
    assert "sk-test-abcdefgh" not in security_engine.sanitize_output(
        "key sk-test-abcdefgh here")
