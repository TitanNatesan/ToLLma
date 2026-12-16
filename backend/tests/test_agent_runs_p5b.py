"""P5b runtime tests: bounded loop, cancel, recovery, revocation, idempotency, attribution."""

import json
import uuid
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from tollms.api.agent_runs import service as runs_service
from tollms.core.exceptions import ValidationError
from tollms.services.agents import attribution, executor, retrieval

DDL = [
    """CREATE TABLE IF NOT EXISTS agents (
        id UUID PRIMARY KEY, owner_user_id UUID, owner_org_id UUID,
        name TEXT NOT NULL, active_version_id UUID,
        is_deleted BOOLEAN NOT NULL DEFAULT false,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""",
    """CREATE TABLE IF NOT EXISTS agent_versions (
        id UUID PRIMARY KEY, agent_id UUID NOT NULL, version_no INT NOT NULL,
        instructions TEXT NOT NULL DEFAULT '', model_config JSONB NOT NULL DEFAULT '{}',
        memory_config JSONB NOT NULL DEFAULT '{}', execution_limits JSONB NOT NULL DEFAULT '{}',
        status TEXT NOT NULL DEFAULT 'draft', published_at TIMESTAMPTZ, created_by UUID,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        UNIQUE(agent_id, version_no))""",
    """CREATE TABLE IF NOT EXISTS tools (
        id UUID PRIMARY KEY, owner_user_id UUID, owner_org_id UUID,
        kind TEXT NOT NULL DEFAULT 'http', name TEXT NOT NULL, mcp_server_id UUID,
        schema_ JSONB NOT NULL DEFAULT '{}', timeout_s INT NOT NULL DEFAULT 30,
        max_concurrency INT NOT NULL DEFAULT 5, risk TEXT NOT NULL DEFAULT 'low',
        approval_required BOOLEAN NOT NULL DEFAULT false,
        is_deleted BOOLEAN NOT NULL DEFAULT false,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""",
    """CREATE TABLE IF NOT EXISTS agent_tool_bindings (
        id UUID PRIMARY KEY, agent_version_id UUID NOT NULL, tool_id UUID NOT NULL,
        config JSONB NOT NULL DEFAULT '{}',
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        UNIQUE(agent_version_id, tool_id))""",
    """CREATE TABLE IF NOT EXISTS agent_kb_bindings (
        id UUID PRIMARY KEY, agent_version_id UUID NOT NULL, kb_id UUID NOT NULL,
        retrieval_override JSONB,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        UNIQUE(agent_version_id, kb_id))""",
    """CREATE TABLE IF NOT EXISTS agent_grants (
        id UUID PRIMARY KEY, agent_id UUID NOT NULL,
        grantee_user_id UUID, grantee_team_id UUID, role TEXT NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""",
    """CREATE TABLE IF NOT EXISTS agent_runs (
        id UUID PRIMARY KEY, agent_version_id UUID NOT NULL, agent_id UUID NOT NULL,
        owner_user_id UUID, owner_org_id UUID, initiated_by_user_id UUID NOT NULL,
        api_key_id UUID, conversation_id UUID, trace_id TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'queued', idempotency_key TEXT NOT NULL UNIQUE,
        total_tokens INT NOT NULL DEFAULT 0, total_cost_usd NUMERIC(12,6) NOT NULL DEFAULT 0,
        latency_ms INT, started_at TIMESTAMPTZ, finished_at TIMESTAMPTZ,
        error_code TEXT, cancelled_by UUID,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""",
    """CREATE TABLE IF NOT EXISTS agent_steps (
        id UUID PRIMARY KEY, run_id UUID NOT NULL, seq INT NOT NULL,
        kind TEXT NOT NULL, status TEXT NOT NULL, prompt_log_id UUID,
        trace_id TEXT, latency_ms INT, tokens JSONB, cost_usd NUMERIC(12,6),
        error_code TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        UNIQUE(run_id, seq))""",
    """CREATE TABLE IF NOT EXISTS agent_approvals (
        id UUID PRIMARY KEY, run_id UUID NOT NULL, step_id UUID,
        status TEXT NOT NULL DEFAULT 'pending', requested_by UUID NOT NULL,
        decided_by UUID, expires_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""",
]

CLEAN = ["agent_approvals", "agent_steps", "agent_runs", "agent_grants",
         "agent_tool_bindings", "agent_kb_bindings", "agent_versions",
         "tools", "agents"]


@pytest.fixture()
def agent_tables(db):
    for statement in DDL:
        db.execute(text(statement))
    db.commit()
    yield db
    for table in CLEAN:
        db.execute(text(f"DELETE FROM {table}"))
    db.commit()


def _user_id(db) -> uuid.UUID:
    from tollms.models.user import User

    user = User(email=f"p5b-{uuid.uuid4().hex}@tollma.ai")
    db.add(user)
    db.commit()
    return user.id


def _agent(db, owner: uuid.UUID, version_no: int = 1, status: str = "published",
           limits: dict | None = None, memory_config: dict | None = None,
           tool_ids: list | None = None) -> tuple[dict, dict]:
    agent_id, version_id = uuid.uuid4(), uuid.uuid4()
    db.execute(text(
        "INSERT INTO agents (id, owner_user_id, name, visibility, is_deleted) "
        "VALUES (:id, :owner, 'a', 'private', false)"),
        {"id": agent_id, "owner": owner})
    db.execute(text(
        "INSERT INTO agent_versions (id, agent_id, version_no, instructions, "
        "model_config, memory_config, execution_limits, status, created_by) "
        "VALUES (:id, :agent, :no, 'be helpful', CAST(:model AS JSONB), "
        "CAST(:memory AS JSONB), CAST(:limits AS JSONB), :status, :by)"),
        {"id": version_id, "agent": agent_id, "no": version_no,
         "model": json.dumps({"mode": "explicit", "model_id": "mock"}),
         "memory": json.dumps(memory_config or {}),
         "limits": json.dumps(limits or {}), "status": status, "by": owner})
    db.execute(text("UPDATE agents SET active_version_id = :v WHERE id = :a"),
               {"v": version_id if status == "published" else None, "a": agent_id})
    for tool_id in tool_ids or []:
        db.execute(text(
            "INSERT INTO agent_tool_bindings (id, agent_version_id, tool_id, config) "
            "VALUES (:id, :v, :t, CAST('{}' AS JSONB))"),
            {"id": uuid.uuid4(), "v": version_id, "t": tool_id})
    db.commit()
    agent = runs_service.get_agent(db, agent_id)
    version = runs_service.get_version(db, version_id)
    assert agent is not None and version is not None
    return agent, version


def _tool(db, owner: uuid.UUID, name: str = "t", approval: bool = False) -> uuid.UUID:
    tool_id = uuid.uuid4()
    db.execute(text(
        "INSERT INTO tools (id, owner_user_id, kind, name, schema_, timeout_s, "
        "max_concurrency, risk, approval_required, is_deleted) "
        "VALUES (:id, :owner, 'http', :name, CAST('{}' AS JSONB), 30, 5, "
        "'low', :approval, false)"),
        {"id": tool_id, "owner": owner, "name": name, "approval": approval})
    db.commit()
    return tool_id


def _final(text_out: str = "done", cost: str = "0.000001"):
    async def _call(messages, tools=None):
        return {"text": text_out, "tokens": {"in": 1, "out": 1},
                "cost": cost, "tool_calls": []}
    return _call


def _looping(name: str = "t", then_final: bool = False):
    state = {"n": 0}

    async def _call(messages, tools=None):
        state["n"] += 1
        if then_final and state["n"] > 1:
            return {"text": "done", "tokens": {"in": 1, "out": 1},
                    "cost": "0.000001", "tool_calls": []}
        return {"text": "", "tokens": {"in": 1, "out": 0},
                "cost": "0.000001",
                "tool_calls": [{"id": f"c{state['n']}", "name": name,
                                "arguments": {}}]}
    return _call


async def _tool_ok(tool_id, args):
    return {"output": "tool says hi", "cost": "0.000001"}


def test_caps_max_iterations(agent_tables):
    db = agent_tables
    owner = _user_id(db)
    tool_id = _tool(db, owner)
    agent, version = _agent(db, owner, limits={"max_iterations": 2}, tool_ids=[tool_id])
    run, replayed = executor.create_run(
        db, agent_id=agent["id"], agent_version_id=version["id"],
        owner_user_id=owner, owner_org_id=None, initiated_by_user_id=owner,
        trace_id="tr_caps", idempotency_key="k-caps-iter")
    assert replayed is False
    finished = executor.run_loop(db, run["id"], "hi", model_call=_looping(),
                                 tool_call=_tool_ok)
    assert finished["status"] == "failed"
    assert finished["error_code"] == "max_iterations"
    assert len(executor.list_steps(db, run["id"])) == 4  # 2 llm + 2 tool


def test_caps_max_tool_calls(agent_tables):
    db = agent_tables
    owner = _user_id(db)
    tool_id = _tool(db, owner)
    agent, version = _agent(db, owner, limits={"max_tool_calls": 1}, tool_ids=[tool_id])
    run, _ = executor.create_run(
        db, agent_id=agent["id"], agent_version_id=version["id"],
        owner_user_id=owner, owner_org_id=None, initiated_by_user_id=owner,
        trace_id="tr_toolcap", idempotency_key="k-caps-tool")
    finished = executor.run_loop(db, run["id"], "hi", model_call=_looping(),
                                 tool_call=_tool_ok)
    assert finished["status"] == "failed"
    assert finished["error_code"] == "max_tool_calls"
    assert sum(1 for s in executor.list_steps(db, run["id"]) if s["kind"] == "tool") == 1


def test_caps_max_cost(agent_tables):
    db = agent_tables
    owner = _user_id(db)
    agent, version = _agent(db, owner, limits={"max_cost_usd": "1.00"})
    run, _ = executor.create_run(
        db, agent_id=agent["id"], agent_version_id=version["id"],
        owner_user_id=owner, owner_org_id=None, initiated_by_user_id=owner,
        trace_id="tr_cost", idempotency_key="k-caps-cost")
    finished = executor.run_loop(db, run["id"], "hi",
                                 model_call=_final(cost="5.00"))
    assert finished["status"] == "failed"
    assert finished["error_code"] == "max_cost_usd"


def test_caps_max_duration(agent_tables):
    import time as _time

    db = agent_tables
    owner = _user_id(db)
    agent, version = _agent(db, owner, limits={"max_duration_s": 1})
    run, _ = executor.create_run(
        db, agent_id=agent["id"], agent_version_id=version["id"],
        owner_user_id=owner, owner_org_id=None, initiated_by_user_id=owner,
        trace_id="tr_dur", idempotency_key="k-caps-dur")
    finished = executor.run_loop(db, run["id"], "hi", model_call=_final(),
                                 started_monotonic=_time.monotonic() - 100)
    assert finished["status"] == "failed"
    assert finished["error_code"] == "max_duration_s"


def test_cancel_before_and_during(agent_tables):
    db = agent_tables
    owner = _user_id(db)
    agent, version = _agent(db, owner)
    run, _ = executor.create_run(
        db, agent_id=agent["id"], agent_version_id=version["id"],
        owner_user_id=owner, owner_org_id=None, initiated_by_user_id=owner,
        trace_id="tr_cancel", idempotency_key="k-cancel")
    cancelled = executor.cancel_run(db, run["id"], cancelled_by=owner)
    assert cancelled is not None and cancelled["status"] == "cancelled"
    assert cancelled["cancelled_by"] == owner
    called = {"n": 0}

    async def _never(messages, tools=None):
        called["n"] += 1
        return {"text": "x", "tokens": {}, "tool_calls": []}

    finished = executor.run_loop(db, run["id"], "hi", model_call=_never)
    assert finished["status"] == "cancelled"
    assert called["n"] == 0
    # terminal rows are idempotent
    assert executor.cancel_run(db, run["id"])["status"] == "cancelled"


def test_restart_recovery_continues_from_ledger(agent_tables):
    db = agent_tables
    owner = _user_id(db)
    tool_id = _tool(db, owner)
    agent, version = _agent(db, owner, tool_ids=[tool_id])
    run, _ = executor.create_run(
        db, agent_id=agent["id"], agent_version_id=version["id"],
        owner_user_id=owner, owner_org_id=None, initiated_by_user_id=owner,
        trace_id="tr_recover", idempotency_key="k-recover")
    # simulate a crash: one persisted llm step, run stuck in running
    step = executor.append_step(db, run["id"], kind="llm", trace_id="tr_recover")
    executor.finish_step(db, step["id"], status="succeeded",
                         tokens={"in": 1, "out": 1}, cost_usd=Decimal("0.000001"))
    executor.set_run_status(db, run["id"], "running")
    recovered = executor.recover_run(db, run["id"], "hi",
                                     model_call=_final(), tool_call=_tool_ok)
    assert recovered is not None and recovered["status"] == "succeeded"
    steps = executor.list_steps(db, run["id"])
    assert [s["seq"] for s in steps] == sorted(s["seq"] for s in steps)
    assert len(steps) == 2  # crashed step + recovery step, no replay


def test_revocation_stops_run(agent_tables):
    db = agent_tables
    owner = _user_id(db)
    agent, version = _agent(db, owner)
    run, _ = executor.create_run(
        db, agent_id=agent["id"], agent_version_id=version["id"],
        owner_user_id=owner, owner_org_id=None, initiated_by_user_id=owner,
        trace_id="tr_revoke", idempotency_key="k-revoke")
    called = {"n": 0}

    async def _never(messages, tools=None):
        called["n"] += 1
        return {"text": "x", "tokens": {}, "tool_calls": []}

    finished = executor.run_loop(db, run["id"], "hi", model_call=_never,
                                 grant_check=lambda: False)
    assert finished["status"] == "failed"
    assert finished["error_code"] == "grant_revoked"
    assert called["n"] == 0


def test_idempotent_invoke_replays(agent_tables):
    db = agent_tables
    owner = _user_id(db)
    agent, version = _agent(db, owner)
    kwargs = dict(agent_id=agent["id"], agent_version_id=version["id"],
                  owner_user_id=owner, owner_org_id=None,
                  initiated_by_user_id=owner, trace_id="tr_idem",
                  idempotency_key="k-idem")
    first, replayed_first = executor.create_run(db, **kwargs)
    second, replayed_second = executor.create_run(db, **kwargs)
    assert replayed_first is False
    assert replayed_second is True
    assert first["id"] == second["id"]
    count = db.execute(text(
        "SELECT COUNT(*) FROM agent_runs WHERE idempotency_key = 'k-idem'")).scalar()
    assert int(count) == 1


def test_attribution_completeness(agent_tables):
    db = agent_tables
    owner = _user_id(db)
    agent, version = _agent(db, owner)
    run, _ = executor.create_run(
        db, agent_id=agent["id"], agent_version_id=version["id"],
        owner_user_id=owner, owner_org_id=None, initiated_by_user_id=owner,
        trace_id="tr_attr", idempotency_key="k-attr")
    attribution.assert_attribution_complete(run)
    assert run["agent_id"] == agent["id"]
    assert run["agent_version_id"] == version["id"]
    with pytest.raises(ValidationError):
        attribution.build_attribution(
            agent_id=agent["id"], agent_version_id=version["id"],
            owner_user_id=owner, owner_org_id=uuid.uuid4(),
            initiated_by_user_id=owner, trace_id="t", idempotency_key="k")


def test_approval_park_and_resume(agent_tables):
    db = agent_tables
    owner = _user_id(db)
    tool_id = _tool(db, owner, name="risky", approval=True)
    agent, version = _agent(db, owner, tool_ids=[tool_id])
    run, _ = executor.create_run(
        db, agent_id=agent["id"], agent_version_id=version["id"],
        owner_user_id=owner, owner_org_id=None, initiated_by_user_id=owner,
        trace_id="tr_park", idempotency_key="k-park")
    parked = executor.run_loop(db, run["id"], "hi",
                               model_call=_looping("risky", then_final=True),
                               tool_call=_tool_ok)
    assert parked["status"] == "awaiting_approval"
    pending = executor.list_pending_approvals(db, run["id"])
    assert len(pending) == 1 and pending[0]["status"] == "pending"
    resumed = executor.decide_approval(
        db, pending[0]["id"], approved=True, decided_by=owner)
    assert resumed is not None and resumed["status"] == "queued"
    finished = executor.recover_run(db, run["id"], "hi",
                                    model_call=_final(), tool_call=_tool_ok)
    assert finished is not None and finished["status"] == "succeeded"


def test_approval_reject_fails_run(agent_tables):
    db = agent_tables
    owner = _user_id(db)
    tool_id = _tool(db, owner, name="risky", approval=True)
    agent, version = _agent(db, owner, tool_ids=[tool_id])
    run, _ = executor.create_run(
        db, agent_id=agent["id"], agent_version_id=version["id"],
        owner_user_id=owner, owner_org_id=None, initiated_by_user_id=owner,
        trace_id="tr_reject", idempotency_key="k-reject")
    parked = executor.run_loop(db, run["id"], "hi",
                               model_call=_looping("risky"),
                               tool_call=_tool_ok)
    assert parked["status"] == "awaiting_approval"
    pending = executor.list_pending_approvals(db, run["id"])
    finished = executor.decide_approval(
        db, pending[0]["id"], approved=False, decided_by=owner)
    assert finished is not None and finished["status"] == "failed"
    assert finished["error_code"] == "approval_rejected"


def test_retrieval_pins_never_share_models(agent_tables):
    db = agent_tables
    owner = _user_id(db)
    model_a, model_b = uuid.uuid4(), uuid.uuid4()
    agent, version = _agent(
        db, owner, memory_config={"embedding_model_id": str(model_b)})
    kb_a, kb_b = uuid.uuid4(), uuid.uuid4()
    # kb pins resolve through the real knowledge_bases JOIN; without KB rows
    # the JOIN yields nothing — resolution degrades to memory config only.
    resolved = retrieval.resolve_agent_retrieval(db, version["id"])
    assert resolved["kb_pins"] == []
    assert resolved["memory_config"].get("embedding_model_id") == str(model_b)
    pins = retrieval.distinct_pins({
        "kb_pins": [{"kb_id": kb_a, "embedding_model_id": model_a},
                    {"kb_id": kb_b, "embedding_model_id": model_a}],
        "memory_config": {"embedding_model_id": model_b},
    })
    assert pins == [model_a, model_b]  # one embed per pin, never one shared


def test_session_api_flow(client: TestClient, agent_tables, user_factory,
                          monkeypatch):
    db = agent_tables
    user = user_factory(email="api@tollma.ai")
    owner = uuid.UUID(user["id"])
    agent, _ = _agent(db, owner)
    monkeypatch.setattr(runs_service, "DEFAULT_MODEL_CALL", _final())
    monkeypatch.setattr(runs_service, "DEFAULT_TOOL_CALL", _tool_ok)
    response = client.post(
        "/api/v1/agent-runs/test",
        json={"agent_id": str(agent["id"]), "input": "hello"},
        headers={"Idempotency-Key": "k-api-flow"})
    assert response.status_code == 202, response.text
    body = response.json()
    # Phase 4/5 truthful async: enqueue returns queued; the durable worker
    # executes (seams registered at enqueue from DEFAULT_* monkeypatches).
    assert body["status"] == "queued"
    from tollms.services.agents import worker as agent_worker

    agent_worker.run_pass(db)
    body = executor.get_run(db, body["id"])
    assert body["status"] == "succeeded", body
    assert str(body["initiated_by_user_id"]) == user["id"]
    assert str(body["owner_user_id"]) == user["id"]
    assert body["trace_id"].startswith("tr_")
    assert body["idempotency_key"] == "k-api-flow"
    steps = client.get(f"/api/v1/agent-runs/{body['id']}/steps")
    assert steps.status_code == 200, steps.text
    assert len(steps.json()) >= 1
    events = client.get(f"/api/v1/agent-runs/{body['id']}/events")
    assert events.status_code == 200, events.text
    assert "run.finished" in events.text
    assert "interrupted" not in events.text
    # idempotent replay via the same key
    replay = client.post(
        "/api/v1/agent-runs/test",
        json={"agent_id": str(agent["id"]), "input": "hello",
              "idempotency_key": "k-api-flow"})
    assert replay.status_code == 202, replay.text
    assert replay.json()["id"] == str(body["id"])
    assert replay.json()["replayed"] is True


def test_public_invoke_key_authed(client: TestClient, agent_tables,
                                 user_factory, monkeypatch):
    db = agent_tables
    user = user_factory(email="pub@tollma.ai")
    owner = uuid.UUID(user["id"])
    created = client.post("/api/v1/keys", json={"name": "agent-key"})
    assert created.status_code == 201, created.text
    raw = created.json()["raw_key"]
    agent, _ = _agent(db, owner)
    monkeypatch.setattr(runs_service, "DEFAULT_MODEL_CALL", _final())
    monkeypatch.setattr(runs_service, "DEFAULT_TOOL_CALL", _tool_ok)
    # Mock-model ids do not resolve through the gateway: the fail-closed
    # unresolvable-model path requires the explicit test-only bypass.
    monkeypatch.setattr(runs_service, "ALLOW_UNRESOLVED_MODEL_FOR_TESTS", True)
    response = client.post(
        f"/v1/agents/{agent['id']}/invoke",
        json={"input": "hi", "idempotency_key": "k-pub"},
        headers={"x-api-key": raw})
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["status"] == "queued"  # truthful async enqueue (Phase 4/5)
    from tollms.services.agents import worker as agent_worker

    agent_worker.run_pass(db)
    body = executor.get_run(db, body["id"])
    assert body["status"] == "succeeded", body
    assert body["api_key_id"] is not None
    assert str(body["initiated_by_user_id"]) == user["id"]
    ghost = client.post(
        f"/v1/agents/{uuid.uuid4()}/invoke", json={"input": "hi"},
        headers={"x-api-key": raw})
    assert ghost.status_code == 404


def test_cancel_endpoint_on_parked_run(client: TestClient, agent_tables,
                                      user_factory, monkeypatch):
    db = agent_tables
    user = user_factory(email="cancel@tollma.ai")
    owner = uuid.UUID(user["id"])
    tool_id = _tool(db, owner, name="risky", approval=True)
    agent, _ = _agent(db, owner, tool_ids=[tool_id])
    monkeypatch.setattr(runs_service, "DEFAULT_MODEL_CALL", _looping("risky"))
    monkeypatch.setattr(runs_service, "DEFAULT_TOOL_CALL", _tool_ok)
    started = client.post(
        "/api/v1/agent-runs/test",
        json={"agent_id": str(agent["id"]), "input": "hi"},
        headers={"Idempotency-Key": "k-park-api"})
    assert started.status_code == 202, started.text
    assert started.json()["status"] == "queued"
    run_id = started.json()["id"]
    from tollms.services.agents import worker as agent_worker

    agent_worker.run_pass(db)  # worker parks the run at the approval gate
    assert executor.get_run(db, run_id)["status"] == "awaiting_approval"
    approvals = client.get(f"/api/v1/agent-runs/{run_id}/approvals")
    assert approvals.status_code == 200, approvals.text
    assert len(approvals.json()) == 1
    cancelled = client.post(f"/api/v1/agent-runs/{run_id}/cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"


def test_approval_comment_round_trip_shows_decision_note(
        client: TestClient, agent_tables, user_factory, monkeypatch):
    """Approve-with-comment round-trip: the decided approval read surfaces
    the persisted decision_note (not just pending rows). Self-approval is
    denied (403), so a granted second user decides."""
    from apps.platform_app.main import app

    db = agent_tables
    user = user_factory(email="approvenote@tollma.ai")
    owner = uuid.UUID(user["id"])
    tool_id = _tool(db, owner, name="risky", approval=True)
    agent, _ = _agent(db, owner, tool_ids=[tool_id])
    decider_client = TestClient(app)
    r = decider_client.post(
        "/auth/signup",
        json={"email": f"decider-{uuid.uuid4().hex}@tollma.ai",
              "password": "Password123", "age_confirmed": True})
    assert r.status_code == 200, r.text
    token = r.json().get("debug_verification_token")
    if token:
        v = decider_client.get("/auth/verify", params={"token": token})
        assert v.status_code == 200, v.text
    decider_me = decider_client.get("/auth/me").json()
    db.execute(text(
        "INSERT INTO agent_grants (id, agent_id, grantee_user_id, role) "
        "VALUES (:id, :agent, :user, 'runner')"),
        {"id": uuid.uuid4(), "agent": agent["id"],
         "user": uuid.UUID(decider_me["id"])})
    db.commit()
    monkeypatch.setattr(runs_service, "DEFAULT_MODEL_CALL", _looping("risky"))
    monkeypatch.setattr(runs_service, "DEFAULT_TOOL_CALL", _tool_ok)
    started = client.post(
        "/api/v1/agent-runs/test",
        json={"agent_id": str(agent["id"]), "input": "hi"},
        headers={"Idempotency-Key": "k-approve-note"})
    assert started.status_code == 202, started.text
    assert started.json()["status"] == "queued"
    run_id = started.json()["id"]
    from tollms.services.agents import worker as agent_worker

    agent_worker.run_pass(db)  # worker parks the run at the approval gate
    assert executor.get_run(db, run_id)["status"] == "awaiting_approval"
    approvals = client.get(f"/api/v1/agent-runs/{run_id}/approvals")
    assert approvals.status_code == 200, approvals.text
    assert len(approvals.json()) == 1
    approval_id = approvals.json()[0]["id"]
    # No self-approval: the requester cannot decide their own gate.
    denied = client.post(
        f"/api/v1/agent-runs/approvals/{approval_id}/approve",
        json={"comment": "self approve"})
    assert denied.status_code == 403, denied.text
    decided = decider_client.post(
        f"/api/v1/agent-runs/approvals/{approval_id}/approve",
        json={"comment": "looks good"})
    assert decided.status_code == 200, decided.text
    reread = client.get(f"/api/v1/agent-runs/{run_id}/approvals")
    assert reread.status_code == 200, reread.text
    rows = reread.json()
    assert any(r["id"] == approval_id
               and r.get("decision_note") == "looks good" for r in rows), rows
    single = client.get(f"/api/v1/agent-runs/approvals/{approval_id}")
    assert single.status_code == 200, single.text
    assert single.json()["decision_note"] == "looks good"


def test_cross_tenant_same_key_isolated_runs(agent_tables):
    """H1: one client key in two scopes -> two runs, no trace/cost leak."""
    db = agent_tables
    owner_a = _user_id(db)
    owner_b = _user_id(db)
    agent_a, ver_a = _agent(db, owner_a)
    agent_b, ver_b = _agent(db, owner_b)

    def _kwargs(agent, version, owner, trace):
        return dict(
            agent_id=agent["id"], agent_version_id=version["id"],
            owner_user_id=owner, owner_org_id=None,
            initiated_by_user_id=owner, trace_id=trace,
            idempotency_key="k-shared-cross-tenant")

    run_a, replayed_a = executor.create_run(db, **_kwargs(agent_a, ver_a, owner_a, "tr-a"))
    assert replayed_a is False
    run_b, replayed_b = executor.create_run(db, **_kwargs(agent_b, ver_b, owner_b, "tr-b"))
    assert replayed_b is False  # isolated: never another tenant's run
    assert run_b["id"] != run_a["id"]
    assert run_a["trace_id"] == "tr-a" and run_b["trace_id"] == "tr-b"
    assert run_b["total_cost_usd"] == 0  # no foreign cost leaks in
    # Same-scope replays still resolve to the own run.
    again_a, rep_a = executor.create_run(db, **_kwargs(agent_a, ver_a, owner_a, "tr-a2"))
    again_b, rep_b = executor.create_run(db, **_kwargs(agent_b, ver_b, owner_b, "tr-b2"))
    assert rep_a is True and again_a["id"] == run_a["id"]
    assert rep_b is True and again_b["id"] == run_b["id"]
    unscoped = executor.get_run_by_key(db, "k-shared-cross-tenant",
                                       allow_unscoped=True)
    assert unscoped is not None  # explicit unscoped read still works
    with pytest.raises(Exception, match="allow_unscoped"):
        executor.get_run_by_key(db, "k-shared-cross-tenant")


def test_step_reserve_fails_closed_on_accounting_error(agent_tables, monkeypatch):
    """Phase 3: the duplicate ``_session_spend_gate`` was removed; per-step
    canonical ``accounting.reserve`` is the enforcement point. An accounting
    outage (503 DATABASE_ERROR) fails the run BEFORE any model call — never
    unseen spend (fail-closed polarity preserved)."""
    from tollms.core.exceptions import ErrorCode, ServiceUnavailableError
    from tollms.services import accounting as accounting_engine

    db = agent_tables
    owner = _user_id(db)
    agent, version = _agent(db, owner)
    run, _ = executor.create_run(
        db, agent_id=agent["id"], agent_version_id=version["id"],
        owner_user_id=owner, owner_org_id=None, initiated_by_user_id=owner,
        trace_id="tr-gate-fc", idempotency_key="k-gate-fc")

    def _down(*args, **kwargs):
        raise ServiceUnavailableError(
            "accounting ledger unavailable", code=ErrorCode.DATABASE_ERROR)

    called = {"n": 0}

    async def _never(messages, tools=None):
        called["n"] += 1
        return {"text": "x", "tokens": {}, "tool_calls": []}

    monkeypatch.setattr(accounting_engine, "reserve", _down)
    finished = executor.run_loop(db, run["id"], "hi", model_call=_never)
    assert finished["status"] == "failed"
    assert finished["error_code"] == ErrorCode.DATABASE_ERROR.value
    assert called["n"] == 0  # model never invoked on accounting outage


def test_step_reserve_pool_breach_denies(agent_tables):
    """Phase 3: breached user pool denies the agent step at canonical
    reserve (429 pool_limit_exceeded -> RATE_LIMITED run failure), model
    never invoked, no ledger row written for the denied step."""
    from decimal import Decimal as _Decimal

    from sqlalchemy import func, select

    from datetime import datetime, timedelta, timezone

    from tollms.models.accounting import UsageLedger
    from tollms.models.budgets import BudgetHold, BudgetPool

    db = agent_tables
    owner = _user_id(db)
    agent, version = _agent(db, owner)
    db.add(BudgetPool(scope_type="user", scope_id=owner, window="rolling",
                      limit_usd=_Decimal("0.01"), notify_at_pct=80))
    db.commit()
    # Pre-existing open hold consuming the pool (direct insert: canonical
    # reserve would itself reject this over-limit hold at creation time).
    db.add(BudgetHold(
        scope_type="user", scope_id=owner, user_id=owner,
        amount_micros=1_000_000, request_id="p5b-breach-seed",
        status="held",
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1)))
    db.commit()
    run, _ = executor.create_run(
        db, agent_id=agent["id"], agent_version_id=version["id"],
        owner_user_id=owner, owner_org_id=None, initiated_by_user_id=owner,
        trace_id="tr-gate-breach", idempotency_key="k-gate-breach")

    called = {"n": 0}

    async def _never(messages, tools=None):
        called["n"] += 1
        return {"text": "x", "tokens": {}, "tool_calls": []}

    finished = executor.run_loop(db, run["id"], "hi", model_call=_never)
    assert finished["status"] == "failed"
    assert finished["error_code"] == "RATE_LIMITED"
    assert called["n"] == 0
    assert db.scalar(
        select(func.count()).select_from(UsageLedger)
        .where(UsageLedger.agent_run_id == run["id"])) == 0


def test_step_accounting_records_real_cost_in_canonical_ledger(agent_tables):
    """Phase 3: a completed agent LLM step reserves + finalizes through the
    canonical accounting service with the outcome's REAL cost (never the
    estimate), attributed to the run (agent_run_id) with a settled hold."""
    from sqlalchemy import func, select

    from tollms.models.accounting import UsageLedger
    from tollms.models.budgets import BudgetHold

    db = agent_tables
    owner = _user_id(db)
    agent, version = _agent(db, owner)
    run, _ = executor.create_run(
        db, agent_id=agent["id"], agent_version_id=version["id"],
        owner_user_id=owner, owner_org_id=None, initiated_by_user_id=owner,
        trace_id="tr-acct-step", idempotency_key="k-acct-step")
    finished = executor.run_loop(
        db, run["id"], "hi", model_call=_final(cost="0.42"))
    assert finished["status"] == "succeeded", finished
    rows = list(db.scalars(select(UsageLedger)
                          .where(UsageLedger.agent_run_id == run["id"])))
    assert len(rows) == 1
    assert rows[0].source == "agent_step"
    assert rows[0].total_cost == Decimal("0.42")
    assert rows[0].total_tokens == 2
    hold = db.scalar(select(BudgetHold)
                     .where(BudgetHold.request_id == rows[0].request_id))
    assert hold is not None and hold.status == "settled"
    assert hold.actual_cost_micros == 420_000
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(UsageLedger)
                     .where(UsageLedger.agent_run_id == run["id"])) == 1
