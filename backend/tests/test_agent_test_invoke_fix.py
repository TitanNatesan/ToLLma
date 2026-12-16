"""Regression tests for DEF-QA-03: session test-invoke gateway seam + run state."""

import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from tollms.api.agent_runs import service as runs_service
from tollms.core.exceptions import NotFoundError, ValidationError
from tollms.services.agents import executor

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
    """CREATE TABLE IF NOT EXISTS agent_grants (
        id UUID PRIMARY KEY, agent_id UUID NOT NULL,
        grantee_user_id UUID, grantee_team_id UUID, role TEXT NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT now())""",
]

CLEAN = ["agent_approvals", "agent_steps", "agent_runs", "agent_grants",
         "agent_versions", "agents"]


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

    user = User(email=f"invoke-fix-{uuid.uuid4().hex}@tollma.ai")
    db.add(user)
    db.commit()
    return user.id


def _agent(db, owner: uuid.UUID, model_config: dict | None = None,
           version_no: int = 1, status: str = "published") -> tuple[dict, dict]:
    agent_id, version_id = uuid.uuid4(), uuid.uuid4()
    db.execute(text(
        "INSERT INTO agents (id, owner_user_id, name, visibility, is_deleted) "
        "VALUES (:id, :owner, 'a', 'private', false)"),
        {"id": agent_id, "owner": owner})
    db.execute(text(
        "INSERT INTO agent_versions (id, agent_id, version_no, instructions, "
        "model_config, memory_config, execution_limits, status, created_by) "
        "VALUES (:id, :agent, :no, 'be helpful', CAST(:model AS JSONB), "
        "CAST('{}' AS JSONB), CAST('{}' AS JSONB), :status, :by)"),
        {"id": version_id, "agent": agent_id, "no": version_no,
         "model": json.dumps(model_config if model_config is not None
                             else {"mode": "explicit", "model_id": "mock"}),
         "status": status, "by": owner})
    db.execute(text("UPDATE agents SET active_version_id = :v WHERE id = :a"),
               {"v": version_id if status == "published" else None,
                "a": agent_id})
    db.commit()
    agent = runs_service.get_agent(db, agent_id)
    version = runs_service.get_version(db, version_id)
    assert agent is not None and version is not None
    return agent, version


def _final(text_out: str = "done", cost: str = "0.000001"):
    async def _call(messages, tools=None):
        return {"text": text_out, "tokens": {"in": 1, "out": 1},
                "cost": cost, "tool_calls": []}
    return _call


def _seed_provider_model(client: TestClient, user: dict,
                         model_id: str = "mock-model") -> tuple[dict, dict]:
    provider = client.post(
        "/api/v1/providers",
        json={"name": f"p-{uuid.uuid4().hex[:8]}", "provider_type": "CUSTOM",
              "credentials": {"base_url": "http://mock"}})
    assert provider.status_code == 201, provider.text
    model = client.post(
        "/api/v1/models",
        json={"provider_id": provider.json()["id"], "model_id": model_id,
              "name": "Mock", "endpoint_type": "chat_completions",
              "input_price": "2.5", "output_price": "10"})
    assert model.status_code == 201, model.text
    assert user["id"]
    return provider.json(), model.json()


def test_test_invoke_resolves_gateway_seam_and_succeeds(
        client: TestClient, agent_tables, user_factory, monkeypatch):
    db = agent_tables
    user = user_factory(email="invoke-gateway@tollma.ai")
    owner = uuid.UUID(user["id"])
    provider, model = _seed_provider_model(client, user, "mock-model")
    agent, _ = _agent(db, owner, {"mode": "explicit", "model_id": "mock-model"})
    seen = {}

    def _build(provider_row, model_row, credentials):
        seen["provider_id"] = provider_row.id
        seen["model_id"] = model_row.id
        seen["credentials"] = credentials
        return _final()

    monkeypatch.setattr(executor, "build_gateway_model_call", _build)
    run, replayed = runs_service.test_invoke(
        db, agent_id=agent["id"], user_id=owner, input_text="hello",
        idempotency_key="k-gateway-ok")
    assert replayed is False
    # Truthful async (Phase 4/5): enqueue persists + returns queued after
    # gateway-seam validation; the durable worker executes to succeeded.
    assert run["status"] == "queued"
    from tollms.services.agents import worker as agent_worker

    agent_worker.run_pass(db)
    run = executor.get_run(db, run["id"])
    assert run["status"] == "succeeded"
    assert seen["provider_id"] == uuid.UUID(provider["id"])
    assert seen["model_id"] == uuid.UUID(model["id"])
    assert isinstance(seen["credentials"], dict)


def test_test_invoke_unresolvable_model_leaves_no_run(agent_tables):
    db = agent_tables
    owner = _user_id(db)
    agent, _ = _agent(db, owner, {"mode": "explicit",
                                  "model_id": "missing-model"})
    with pytest.raises(NotFoundError):
        runs_service.test_invoke(
            db, agent_id=agent["id"], user_id=owner, input_text="hi")
    count = db.execute(text("SELECT COUNT(*) FROM agent_runs")).scalar()
    assert int(count) == 0


def test_test_invoke_missing_model_config_leaves_no_run(agent_tables):
    db = agent_tables
    owner = _user_id(db)
    agent, _ = _agent(db, owner, {})
    with pytest.raises(ValidationError, match="no model configured"):
        runs_service.test_invoke(
            db, agent_id=agent["id"], user_id=owner, input_text="hi")
    count = db.execute(text("SELECT COUNT(*) FROM agent_runs")).scalar()
    assert int(count) == 0


def test_test_invoke_seam_setup_failure_sanitized_and_no_run(
        agent_tables, monkeypatch):
    db = agent_tables
    owner = _user_id(db)
    agent, _ = _agent(db, owner, {"mode": "explicit",
                                  "model_id": "mock-model"})

    def _boom(*args, **kwargs):
        raise RuntimeError("secret material sk-leak-123")

    monkeypatch.setattr(runs_service, "_gateway_model_call", _boom)
    with pytest.raises(ValidationError, match="model is not available") as exc:
        runs_service.test_invoke(
            db, agent_id=agent["id"], user_id=owner, input_text="hi")
    assert "sk-leak-123" not in str(exc.value)
    count = db.execute(text("SELECT COUNT(*) FROM agent_runs")).scalar()
    assert int(count) == 0


def test_start_run_failure_marks_run_failed_not_queued(agent_tables,
                                                       monkeypatch):
    """Phase 4/5: enqueue never executes, so a model failure lands in the
    worker — the run still ends failed (never stranded queued) with the
    secret scrubbed from every surface."""
    db = agent_tables
    owner = _user_id(db)
    agent, _ = _agent(db, owner)

    async def _boom(messages, tools=None):
        raise RuntimeError("boom sk-leak-456")

    run, replayed = runs_service.test_invoke(
        db, agent_id=agent["id"], user_id=owner, input_text="hi",
        model_call=_boom, idempotency_key="k-start-fail")
    assert replayed is False and run["status"] == "queued"
    from tollms.services.agents import worker as agent_worker

    agent_worker.run_pass(db)
    run = executor.get_run_by_key(
        db, "k-start-fail", agent_id=agent["id"], owner_user_id=owner)
    assert run is not None
    assert run["status"] == "failed"
    assert run["status"] != "queued"
    assert run["error_code"] == "provider_error"
    assert "sk-leak-456" not in str(run)


def test_test_invoke_unauthorized_caller_oracle_no_run(agent_tables):
    db = agent_tables
    owner = _user_id(db)
    stranger = _user_id(db)
    agent, _ = _agent(db, owner)
    with pytest.raises(NotFoundError):
        runs_service.test_invoke(
            db, agent_id=agent["id"], user_id=stranger, input_text="hi",
            model_call=_final())
    count = db.execute(text("SELECT COUNT(*) FROM agent_runs")).scalar()
    assert int(count) == 0


def test_test_invoke_same_idempotency_key_replays(
        client: TestClient, agent_tables, user_factory, monkeypatch):
    db = agent_tables
    user = user_factory(email="invoke-idem@tollma.ai")
    owner = uuid.UUID(user["id"])
    _seed_provider_model(client, user, "mock-model")
    agent, _ = _agent(db, owner, {"mode": "explicit",
                                  "model_id": "mock-model"})
    monkeypatch.setattr(
        executor, "build_gateway_model_call",
        lambda provider, model, credentials: _final())
    first = client.post(
        "/api/v1/agent-runs/test",
        json={"agent_id": str(agent["id"]), "input": "hello"},
        headers={"Idempotency-Key": "k-gateway-idem"})
    assert first.status_code == 202, first.text
    assert first.json()["status"] == "queued"  # truthful async enqueue
    from tollms.services.agents import worker as agent_worker

    agent_worker.run_pass(db)
    assert executor.get_run(db, first.json()["id"])["status"] == "succeeded"
    second = client.post(
        "/api/v1/agent-runs/test",
        json={"agent_id": str(agent["id"]), "input": "hello"},
        headers={"Idempotency-Key": "k-gateway-idem"})
    assert second.status_code == 202, second.text
    assert second.json()["id"] == first.json()["id"]
    assert second.json()["replayed"] is True
    count = db.execute(text(
        "SELECT COUNT(*) FROM agent_runs WHERE idempotency_key = 'k-gateway-idem'"
    )).scalar()
    assert int(count) == 1
