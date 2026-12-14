"""Phase 5 (5.1+5.4): agents lifecycle/pointer/attribution/grants + secrets.

Isolated runs use TOLLMS_TEST_DB=tollms_test_p5a + VALKEY_DB=13.
"""

import uuid

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from apps.platform_app.main import app
from tollms.models.agents import AgentRun, AgentStep
from tollms.models.secrets import SecretAccessEvent, SecretVersion
from tollms.models.tools import Tool, ToolCredential

LIMITS = {"max_iterations": 5, "max_tool_calls": 3,
          "max_cost_usd": 1.0, "max_duration_s": 60}
MODEL_EXPLICIT = {"mode": "explicit", "model_id": "mock-model"}


def _mkuser(tag: str) -> TestClient:
    c = TestClient(app)
    email = f"p5-{tag}-{uuid.uuid4().hex[:8]}@tollma.ai"
    r = c.post("/auth/signup", json={"email": email, "password": "Password123",
                                     "age_confirmed": True})
    assert r.status_code == 200, r.text
    token = r.json().get("debug_verification_token")
    if token:
        v = c.get("/auth/verify", params={"token": token})
        assert v.status_code == 200, v.text
    return c


def _me(c: TestClient) -> dict:
    r = c.get("/auth/me")
    assert r.status_code == 200, r.text
    return r.json()


def _agent(c: TestClient, name: str = "helper", **kw) -> dict:
    r = c.post("/api/v1/agents", json={"name": name, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def _version(c: TestClient, aid: str, **kw) -> dict:
    payload = {"instructions": "Be helpful.", "model_config": MODEL_EXPLICIT,
               "execution_limits": LIMITS, **kw}
    r = c.post(f"/api/v1/agents/{aid}/versions", json=payload)
    assert r.status_code == 201, r.text
    return r.json()


def _publish(c: TestClient, aid: str, version_no: int) -> dict:
    r = c.post(f"/api/v1/agents/{aid}/publish",
               json={"version_no": version_no})
    assert r.status_code == 200, r.text
    return r.json()


# --- 5.1 lifecycle ---------------------------------------------------------

def test_agent_crud_lifecycle(client, user_factory) -> None:
    user_factory()
    body = _agent(client)
    assert body["active_version_id"] is None
    assert body["version_count"] == 0

    r = client.get(f"/api/v1/agents/{body['id']}")
    assert r.status_code == 200, r.text

    r = client.patch(f"/api/v1/agents/{body['id']}",
                     json={"description": "d"})
    assert r.status_code == 200 and r.json()["description"] == "d"

    r = client.delete(f"/api/v1/agents/{body['id']}")
    assert r.status_code == 204, r.text
    assert client.get(f"/api/v1/agents/{body['id']}").status_code == 404

    # Soft-deleted names are reusable in the same scope.
    assert _agent(client)["name"] == "helper"


def test_agent_cross_owner_oracle(client, db, user_factory) -> None:
    user_factory()
    other = _mkuser("stranger")
    body = _agent(client, name="private-agent")
    assert other.get(f"/api/v1/agents/{body['id']}").status_code == 404
    assert other.get("/api/v1/agents").json() == []


def test_version_lifecycle_publish_rollback_archive(client,
                                                    user_factory) -> None:
    user_factory()
    aid = _agent(client)["id"]

    assert _version(client, aid)["version_no"] == 1
    r = client.post(f"/api/v1/agents/{aid}/versions",
                    json={"instructions": "x", "model_config": MODEL_EXPLICIT,
                          "execution_limits": LIMITS})
    assert r.status_code == 409, r.text  # one open draft

    t = _publish(client, aid, 1)
    assert t["active_version_no"] == 1

    assert _version(client, aid, instructions="Other.")["version_no"] == 2
    t = _publish(client, aid, 2)
    assert t["active_version_no"] == 2

    r = client.post(f"/api/v1/agents/{aid}/rollback",
                    json={"version_no": 1})
    assert r.status_code == 200 and r.json()["active_version_no"] == 1

    # Rollback to a draft is rejected; archive is terminal.
    r = client.post(f"/api/v1/agents/{aid}/publish",
                    json={"version_no": 2})
    assert r.status_code == 200  # republish moves the pointer (= rollback)
    r = client.post(f"/api/v1/agents/{aid}/archive",
                    json={"version_no": 1})
    assert r.status_code == 200 and r.json()["status"] == "archived"

    r = client.post(f"/api/v1/agents/{aid}/publish",
                    json={"version_no": 1})
    assert r.status_code == 422, r.text  # archived rows stay terminal

    # Rename is blocked once a version has published.
    r = client.patch(f"/api/v1/agents/{aid}", json={"name": "renamed"})
    assert r.status_code == 422, r.text


def test_pointer_same_parent_only(client, user_factory) -> None:
    user_factory()
    a = _agent(client, name="a")["id"]
    b = _agent(client, name="b")["id"]
    _version(client, a)
    _publish(client, a, 1)

    # Version 1 of B does not exist under A: same-parent enforced (404).
    r = client.post(f"/api/v1/agents/{b}/publish", json={"version_no": 1})
    assert r.status_code == 404, r.text


def test_binding_same_scope_rule(client, db, user_factory) -> None:
    user_factory()
    other = _mkuser("toolowner")
    other_me = _me(other)

    aid = _agent(client)["id"]
    stranger_tool = Tool(owner_user_id=uuid.UUID(other_me["id"]),
                         kind="http", name="stranger-tool",
                         schema_={"type": "object"})
    db.add(stranger_tool)
    db.commit()

    r = client.post(f"/api/v1/agents/{aid}/versions",
                    json={"instructions": "x", "model_config": MODEL_EXPLICIT,
                          "execution_limits": LIMITS,
                          "bindings": {"tool_ids": [str(stranger_tool.id)]}})
    assert r.status_code == 422, r.text  # cross-scope bind rejected

    r = client.post(f"/api/v1/agents/{aid}/versions",
                    json={"instructions": "x", "model_config": MODEL_EXPLICIT,
                          "execution_limits": LIMITS,
                          "bindings": {"tool_ids": [str(uuid.uuid4())]}})
    assert r.status_code == 404, r.text  # unknown tool id


def test_grant_scoping(client, user_factory) -> None:
    user_factory()
    _me(client)
    other = _mkuser("grantee")
    other_me = _me(other)

    aid = _agent(client, name="shared")["id"]
    _version(client, aid)
    _publish(client, aid, 1)

    # No grant: stranger sees nothing.
    assert other.get(f"/api/v1/agents/{aid}").status_code == 404

    r = client.post(f"/api/v1/agents/{aid}/grants",
                    json={"grantee_user_id": other_me["id"],
                          "role": "viewer"})
    assert r.status_code == 201, r.text
    gid = r.json()["id"]

    r = other.get(f"/api/v1/agents/{aid}")
    assert r.status_code == 200, r.text
    assert any(a["id"] == aid for a in other.get("/api/v1/agents").json())

    # Viewer is read-only: patch stays hidden.
    r = other.patch(f"/api/v1/agents/{aid}", json={"description": "hijack"})
    assert r.status_code == 404, r.text

    r = client.delete(f"/api/v1/agents/{aid}/grants/{gid}")
    assert r.status_code == 204, r.text
    assert other.get(f"/api/v1/agents/{aid}").status_code == 404


def test_runs_steps_reads(client, db, user_factory) -> None:
    user_factory()
    me = _me(client)
    other = _mkuser("runstranger")
    aid = _agent(client)["id"]
    ver = _version(client, aid)
    _publish(client, aid, 1)

    run = AgentRun(agent_version_id=uuid.UUID(ver["id"]),
                   agent_id=uuid.UUID(aid),
                   owner_user_id=uuid.UUID(me["id"]),
                   initiated_by_user_id=uuid.UUID(me["id"]),
                   trace_id="tr_test_1", status="succeeded",
                   idempotency_key=f"run-{uuid.uuid4().hex}",
                   total_tokens=42)
    db.add(run)
    db.flush()
    db.add(AgentStep(run_id=run.id, seq=0, kind="llm", status="succeeded",
                     trace_id="tr_test_1", tokens={"in": 10, "out": 5}))
    db.commit()

    r = client.get(f"/api/v1/agents/runs/{run.id}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["initiated_by_user_id"] == me["id"]
    assert body["trace_id"] == "tr_test_1"
    assert body["total_tokens"] == 42

    r = client.get(f"/api/v1/agents/runs/{run.id}/steps")
    assert r.status_code == 200 and len(r.json()) == 1, r.text
    assert r.json()[0]["kind"] == "llm"

    r = client.get(f"/api/v1/agents/{aid}/runs")
    assert r.status_code == 200 and len(r.json()) == 1, r.text

    # Attribution is explicit: strangers get the oracle, not the run.
    assert other.get(f"/api/v1/agents/runs/{run.id}").status_code == 404
    assert other.get(
        f"/api/v1/agents/runs/{run.id}/steps").status_code == 404


# --- 5.4 secrets -----------------------------------------------------------

def _secret(c: TestClient, name: str = "vault-key",
             material: str = "super-secret-material-abcd") -> dict:
    r = c.post("/api/v1/secrets",
               json={"name": name, "kind": "tool", "material": material})
    assert r.status_code == 201, r.text
    return r.json()


def test_secret_write_only_and_masked(client, user_factory) -> None:
    user_factory()
    created = _secret(client)
    assert created["current_version_no"] == 1
    # Fixed sentinel: reads never derive anything from live material.
    assert created["masked_hint"] == "****"

    raw = client.post("/api/v1/secrets",
                      json={"name": "probe", "kind": "tool",
                            "material": "probe-material-wxyz"}).text
    assert "probe-material-wxyz" not in raw  # create never echoes material

    body = client.get(f"/api/v1/secrets/{created['id']}").json()
    dumped = str(body)
    assert "super-secret-material-abcd" not in dumped
    assert body["masked_hint"] == "****"
    assert "material" not in body


def test_secret_rotation_and_events(client, db, user_factory) -> None:
    user_factory()
    _me(client)
    created = _secret(client, material="first-material-1111")
    sid = created["id"]

    r = client.post(f"/api/v1/secrets/{sid}/rotate",
                    json={"material": "second-material-2222"})
    assert r.status_code == 200, r.text
    assert r.json()["current_version_no"] == 2
    assert r.json()["masked_hint"] == "****"

    # Old versions are retained, never served.
    count = db.scalar(select(func.count(SecretVersion.id)).where(
        SecretVersion.secret_id == uuid.UUID(sid)))
    assert count == 2

    r = client.get(f"/api/v1/secrets/{sid}/access-events")
    assert r.status_code == 200, r.text
    events = r.json()
    assert any(e["purpose"].get("action") == "rotate" for e in events)
    assert all("material" not in str(e) for e in events)
    assert "second-material-2222" not in str(events)

    # Cross-owner access is the oracle, not a leak.
    other = _mkuser("nosy")
    assert other.get(f"/api/v1/secrets/{sid}").status_code == 404


def test_secret_delete_blocked_while_referenced(client, db,
                                                user_factory) -> None:
    user_factory()
    me = _me(client)
    created = _secret(client)
    sid = created["id"]

    tool = Tool(owner_user_id=uuid.UUID(me["id"]), kind="http",
                name="bound-tool", schema_={"type": "object"})
    db.add(tool)
    db.flush()
    db.add(ToolCredential(tool_id=tool.id,
                          secret_id=uuid.UUID(sid)))
    db.commit()

    r = client.delete(f"/api/v1/secrets/{sid}")
    assert r.status_code == 409, r.text

    db.delete(db.scalar(select(ToolCredential).where(
        ToolCredential.secret_id == uuid.UUID(sid))))
    db.delete(tool)
    db.commit()

    # Audit history never blocks deletion: rotate logs an access event,
    # then the delete succeeds while the evidence rows are retained.
    r = client.post(f"/api/v1/secrets/{sid}/rotate",
                    json={"material": "rotated-material-3333"})
    assert r.status_code == 200, r.text
    r = client.delete(f"/api/v1/secrets/{sid}")
    assert r.status_code == 204, r.text
    assert client.get(f"/api/v1/secrets/{sid}").status_code == 404
    remaining = db.scalar(select(func.count(SecretAccessEvent.id)).where(
        SecretAccessEvent.secret_id == uuid.UUID(sid)))
    assert remaining >= 1
