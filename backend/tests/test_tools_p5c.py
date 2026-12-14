"""Phase 5c (5.5-5.9): tool abstraction, MCP mock, secrets executor, egress,
approvals. Isolated runs: TOLLMS_TEST_DB=tollms_test_p5c VALKEY_DB=15."""

import json
import logging
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from apps.platform_app.main import app
from tollms.models.agents import AgentApproval
from tollms.models.secrets import SecretAccessEvent
from tollms.models.tools import ToolInvocation
from tollms.services.tools import approvals as approvals_engine
from tollms.services.tools import mcp as mcp_engine
from tollms.services.tools import registry as registry_engine
from tollms.services.tools import security as security_engine
from tollms.services.tools.registry import TransportResponse

LIMITS = {"max_iterations": 5, "max_tool_calls": 3,
          "max_cost_usd": 1.0, "max_duration_s": 60}
MODEL_EXPLICIT = {"mode": "explicit", "model_id": "mock-model"}
PUBLIC_IP_URL = "http://93.184.216.0/mcp"  # literal public IP: no DNS needed


def _mkuser(tag: str) -> tuple[TestClient, dict]:
    c = TestClient(app)
    email = f"p5c-{tag}-{uuid.uuid4().hex[:8]}@tollma.ai"
    r = c.post("/auth/signup", json={"email": email, "password": "Password123",
                                     "age_confirmed": True})
    assert r.status_code == 200, r.text
    token = r.json().get("debug_verification_token")
    if token:
        v = c.get("/auth/verify", params={"token": token})
        assert v.status_code == 200, v.text
    r = c.get("/auth/me")
    assert r.status_code == 200, r.text
    return c, r.json()


def _agent(c: TestClient, name: str = "helper") -> dict:
    r = c.post("/api/v1/agents", json={"name": name})
    assert r.status_code == 201, r.text
    aid = r.json()["id"]
    r = c.post(f"/api/v1/agents/{aid}/versions",
               json={"instructions": "Be helpful.",
                     "model_config": MODEL_EXPLICIT,
                     "execution_limits": LIMITS})
    assert r.status_code == 201, r.text
    ver = r.json()
    r = c.post(f"/api/v1/agents/{aid}/publish", json={"version_no": 1})
    assert r.status_code == 200, r.text
    return {"id": aid, "version_id": ver["id"]}


def _ok_transport(captured: dict | None = None):
    def _call(request):
        if captured is not None:
            captured.update(headers=dict(request.headers),
                            url=request.url, payload=request.payload)
        return TransportResponse(status=200, body={"output": "tool-ok"})
    return _call


# --- 5.8 egress ---------------------------------------------------------------

FAKE_DNS = {"good.example": ["93.184.216.1"],
            "localhost": ["127.0.0.1"],
            "internal.example": ["10.0.0.5"]}


def _fake_resolve(host: str) -> list[str]:
    return FAKE_DNS[host]


def test_ssrf_literals_blocked() -> None:
    for url in ("http://169.254.169.254/", "http://127.0.0.1/",
                "http://10.0.0.5/x", "http://192.168.1.1/",
                "http://[::1]/", "ftp://example.com/x", "file:///etc/passwd"):
        with pytest.raises(Exception) as exc:
            security_engine.assert_url_allowed(url, resolve=_fake_resolve)
        assert "egress_blocked" in str(exc.value), url


def test_ssrf_dns_and_allowlist() -> None:
    with pytest.raises(Exception) as exc:
        security_engine.assert_url_allowed("http://localhost/",
                                           resolve=_fake_resolve)
    assert "egress_blocked" in str(exc.value)
    with pytest.raises(Exception) as exc:
        security_engine.assert_url_allowed("http://internal.example/",
                                           resolve=_fake_resolve)
    assert "egress_blocked" in str(exc.value)
    ok = security_engine.assert_url_allowed("http://good.example/x",
                                            resolve=_fake_resolve)
    assert ok == "http://good.example/x"
    with pytest.raises(Exception) as exc:
        security_engine.assert_url_allowed("http://good.example/x",
                                           allowlist=["other.example"],
                                           resolve=_fake_resolve)
    assert "egress_blocked" in str(exc.value)


def test_ssrf_redirect_to_internal_blocked() -> None:
    def _fetch(url: str):
        if "good" in url:
            return 302, {"location": "http://169.254.169.254/latest"}, None
        return 200, {}, {"output": "never"}
    with pytest.raises(Exception) as exc:
        security_engine.walk_redirects("http://good.example/start",
                                       fetch=_fetch, resolve=_fake_resolve)
    assert "egress_blocked" in str(exc.value)


def test_ssrf_redirect_chain_allowed() -> None:
    def _fetch(url: str):
        if url.endswith("/start"):
            return 302, {"location": "/final"}, None
        return 200, {}, {"output": "done"}
    body, final = security_engine.walk_redirects(
        "http://good.example/start", fetch=_fetch, resolve=_fake_resolve)
    assert body == {"output": "done"} and final.endswith("/final")


def test_api_rejects_internal_server_url(client, user_factory) -> None:
    user_factory()
    r = client.post("/api/v1/mcp-servers",
                    json={"name": "evil", "base_url": "http://169.254.169.254/",
                          "transport": "streamable-http"})
    assert r.status_code == 403, r.text
    assert "egress_blocked" in r.text


def test_api_test_invoke_rejects_internal_endpoint(
        client, user_factory) -> None:
    user_factory()
    r = client.post("/api/v1/tools",
                    json={"name": "http-tool", "kind": "http",
                          "schema": {"type": "object"}})
    assert r.status_code == 201, r.text
    tid = r.json()["id"]
    r = client.post(f"/api/v1/tools/{tid}/test-invoke",
                    json={"args": {}, "endpoint": "http://127.0.0.1:9/x"})
    assert r.status_code == 403, r.text
    assert "egress_blocked" in r.text


# --- 5.5 schema validation ------------------------------------------------------

def test_schema_validation_rejections(client, user_factory, db) -> None:
    user_factory()
    me = client.get("/auth/me").json()
    r = client.post("/api/v1/tools",
                    json={"name": "strict", "kind": "http",
                          "schema": {"type": "object",
                                     "required": ["q"],
                                     "properties": {
                                         "q": {"type": "string"},
                                         "n": {"type": "integer",
                                               "minimum": 1}}}})
    assert r.status_code == 201, r.text
    tool_id = uuid.UUID(r.json()["id"])
    uid = uuid.UUID(me["id"])

    with pytest.raises(Exception):
        registry_engine.invoke(db, tool_id, {}, invoked_by=uid,
                               endpoint=PUBLIC_IP_URL,
                               transport=_ok_transport())
    with pytest.raises(Exception):
        registry_engine.invoke(db, tool_id, {"q": 5}, invoked_by=uid,
                               endpoint=PUBLIC_IP_URL,
                               transport=_ok_transport())
    rows = db.scalars(select(ToolInvocation).where(
        ToolInvocation.tool_id == tool_id,
        ToolInvocation.error_code == "validation_error")).all()
    assert len(rows) == 2 and all(r.status == "failed" for r in rows)


def test_invoke_audit_carries_hash_only(client, user_factory, db) -> None:
    user_factory()
    me = client.get("/auth/me").json()
    r = client.post("/api/v1/tools",
                    json={"name": "audited", "kind": "http",
                          "schema": {"type": "object"}})
    tool_id = uuid.UUID(r.json()["id"])
    result = registry_engine.invoke(
        db, tool_id, {"secret_arg": "shh"}, invoked_by=uuid.UUID(me["id"]),
        endpoint=PUBLIC_IP_URL, transport=_ok_transport())
    assert result.status == "succeeded" and result.output == "tool-ok"
    row = db.scalar(select(ToolInvocation).where(
        ToolInvocation.tool_id == tool_id))
    assert row is not None and row.status == "succeeded"
    assert row.args_hash == registry_engine.args_hash({"secret_arg": "shh"})
    dumped = f"{row.args_hash} {row.status} {row.error_code}"
    assert "shh" not in dumped


# --- 5.7 secret never in logs/definitions ------------------------------------------

def test_secret_material_never_logged_or_returned(
        client, user_factory, db, caplog) -> None:
    user_factory()
    material = f"live-material-{uuid.uuid4().hex}"
    r = client.post("/api/v1/secrets",
                    json={"name": "tool-key", "kind": "tool",
                          "material": material})
    assert r.status_code == 201, r.text
    secret_id = r.json()["id"]

    r = client.post("/api/v1/tools",
                    json={"name": "authed", "kind": "http",
                          "schema": {"type": "object"}})
    assert r.status_code == 201, r.text
    tool_id = r.json()["id"]
    r = client.post(f"/api/v1/tools/{tool_id}/credential",
                    json={"secret_id": secret_id})
    assert r.status_code == 200, r.text
    assert material not in r.text

    captured: dict = {}
    from tollms.api.tools import service as tools_service
    from tollms.api.tools.schemas import TestInvokeIn
    me = client.get("/auth/me").json()
    with caplog.at_level(logging.INFO):
        result = tools_service.test_invoke(
            db, uuid.UUID(tool_id),
            TestInvokeIn(args={}, endpoint=PUBLIC_IP_URL),
            uuid.UUID(me["id"]), transport=_ok_transport(captured))
    assert result["status"] == "succeeded"
    assert captured["headers"].get("Authorization") == f"Bearer {material}"
    assert material not in caplog.text
    assert material not in json.dumps(result, default=str)
    assert material not in client.get(f"/api/v1/tools/{tool_id}").text
    inv = db.scalar(select(ToolInvocation).where(
        ToolInvocation.tool_id == uuid.UUID(tool_id)))
    assert inv is not None and material not in str(inv.args_hash)
    events = db.scalars(select(SecretAccessEvent).where(
        SecretAccessEvent.secret_id == uuid.UUID(secret_id))).all()
    assert events and all(
        material not in json.dumps(e.purpose) for e in events)
    assert any(e.purpose.get("action") == "tool_call" for e in events)


# --- 5.6 MCP mock ---------------------------------------------------------------------

def test_mcp_discover_registers_and_invokes(client, user_factory, db) -> None:
    user_factory()
    me = client.get("/auth/me").json()
    uid = uuid.UUID(me["id"])
    r = client.post("/api/v1/mcp-servers",
                    json={"name": "mock-srv", "base_url": PUBLIC_IP_URL,
                          "transport": "streamable-http"})
    assert r.status_code == 201, r.text
    server_id = uuid.UUID(r.json()["id"])

    routes = {
        "tools/list": {"tools": [
            {"name": "lookup",
             "description": "mock lookup",
             "inputSchema": {"type": "object", "required": ["q"],
                             "properties": {"q": {"type": "string"}}}}]},
        "tools/call": lambda params: {"output": f"mock:{params['arguments']['q']}"},
    }
    from tollms.api.tools import service as tools_service

    found = tools_service.discover_server(
        db, server_id, uid, transport=mcp_engine.MockMcpTransport(routes))
    assert [f["name"] for f in found] == ["lookup"]

    # Re-discovery is idempotent: no duplicate rows.
    found2 = tools_service.discover_server(
        db, server_id, uid, transport=mcp_engine.MockMcpTransport(routes))
    assert found2[0]["tool_id"] == found[0]["tool_id"]

    tool_id = found[0]["tool_id"]
    result = registry_engine.invoke(
        db, tool_id, {"q": "hi"}, invoked_by=uid,
        transport=mcp_engine.MockMcpTransport(routes))
    assert result.status == "succeeded" and result.output == "mock:hi"

    # Cross-owner server is the oracle, and bad servers fail with audit.
    other_c, other_me = _mkuser("stranger")
    assert other_c.get(f"/api/v1/mcp-servers/{server_id}").status_code == 404
    bad = mcp_engine.MockMcpTransport({})
    with pytest.raises(Exception):
        registry_engine.invoke(db, tool_id, {"q": "hi"}, invoked_by=uid,
                               transport=bad)


# --- 5.9 approvals ----------------------------------------------------------------------

def _parked(db, client, user_id: str) -> dict:
    from tollms.services.agents import executor as executor_engine

    agent = _agent(client, name=f"appr-{uuid.uuid4().hex[:6]}")
    run, replayed = executor_engine.create_run(
        db, agent_id=uuid.UUID(agent["id"]),
        agent_version_id=uuid.UUID(agent["version_id"]),
        owner_user_id=uuid.UUID(user_id), owner_org_id=None,
        initiated_by_user_id=uuid.UUID(user_id),
        trace_id=f"tr_{uuid.uuid4().hex[:12]}",
        idempotency_key=f"appr-{uuid.uuid4().hex}")
    assert not replayed
    step = executor_engine.append_step(db, run["id"], kind="llm",
                                       trace_id=run["trace_id"])
    approval = approvals_engine.request_for_tool(
        db, run_id=run["id"], step_id=step["id"],
        requested_by=uuid.UUID(user_id), tool_name="risky")
    assert approval["expires_at"] is not None
    return {"run": run, "step": step, "approval": approval}


def test_approval_lifecycle_self_approve_denied(
        client, user_factory, db) -> None:
    user = user_factory()
    ctx = _parked(db, client, user["id"])
    approval_id = ctx["approval"]["id"]

    # Self-approval denied at the engine and at the API (403-oracle intact).
    with pytest.raises(Exception) as exc:
        approvals_engine.decide(db, approval_id=approval_id,
                                decider_user_id=uuid.UUID(user["id"]),
                                approved=True)
    assert "self-approval" in str(exc.value)
    r = client.post(f"/api/v1/tools/approvals/{approval_id}/approve", json={})
    assert r.status_code == 403, r.text

    # A different user may approve; the run returns to queued for resume.
    _, other = _mkuser("decider")
    run = approvals_engine.decide(
        db, approval_id=approval_id,
        decider_user_id=uuid.UUID(other["id"]), approved=True)
    assert run is not None and run["status"] == "queued"
    resumed = approvals_engine.resume(
        db, run["id"], "continue",
        model_call=lambda messages, tools=None: {"text": "done",
                                                 "tool_calls": []})
    assert resumed["status"] == "succeeded"


def test_approval_expiry_and_sweeper(client, user_factory, db) -> None:
    user = user_factory()
    ctx = _parked(db, client, user["id"])
    approval = ctx["approval"]
    row = db.get(AgentApproval, approval["id"])
    assert row is not None
    row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()

    # Deciding an expired gate fails the run instead of deciding.
    from tollms.services.agents import executor as executor_engine

    _, other = _mkuser("late")
    run = approvals_engine.decide(
        db, approval_id=approval["id"],
        decider_user_id=uuid.UUID(other["id"]), approved=True)
    assert run is not None and run["status"] == "failed"
    assert run["error_code"] == "approval_expired"
    assert db.get(AgentApproval, approval["id"]).status == "expired"

    ctx2 = _parked(db, client, user["id"])
    row2 = db.get(AgentApproval, ctx2["approval"]["id"])
    assert row2 is not None
    row2.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    assert approvals_engine.sweep_expired_approvals(db) == 1
    assert db.get(AgentApproval, ctx2["approval"]["id"]).status == "expired"
    assert executor_engine.get_run(
        db, ctx2["run"]["id"])["status"] == "failed"


def test_admin_may_decide_own_gate(client, user_factory, db) -> None:
    from tollms.models.user import PlatformRole, User

    user = user_factory()
    db_user = db.get(User, uuid.UUID(user["id"]))
    assert db_user is not None
    db_user.platform_role = PlatformRole.PLATFORM_ADMIN
    db.commit()
    assert approvals_engine.is_platform_admin(db, uuid.UUID(user["id"]))

    ctx = _parked(db, client, user["id"])
    run = approvals_engine.decide(
        db, approval_id=ctx["approval"]["id"],
        decider_user_id=uuid.UUID(user["id"]), approved=True, is_admin=True)
    assert run is not None and run["status"] == "queued"
