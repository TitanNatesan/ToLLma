"""Workspace cell: tool approval gaps — double-decide replay + guarded resume.

Covers two untested ``services.tools.approvals`` branches (lifecycle,
expiry, self-deny, admin exemption are covered in ``test_tools_p5c``):

* deciding an already-decided gate returns the run unchanged (replay-safe,
  no error, no duplicate side effects);
* ``resume`` with pending approvals raises instead of forking the loop.
"""

from __future__ import annotations

import uuid

import pytest

from tollms.core.exceptions import ValidationError
from tollms.services.agents import executor as executor_engine
from tollms.services.tools import approvals as approvals_engine


def _mkuser(client, tag: str) -> dict:
    email = f"gap-{tag}-{uuid.uuid4().hex[:8]}@tollma.ai"
    r = client.post("/auth/signup", json={"email": email,
                                         "password": "Password123",
                                         "age_confirmed": True})
    assert r.status_code == 200, r.text
    token = r.json().get("debug_verification_token")
    if token:
        v = client.get("/auth/verify", params={"token": token})
        assert v.status_code == 200, v.text
    r = client.get("/auth/me")
    assert r.status_code == 200, r.text
    return r.json()


def _agent(client, name: str = "gaphelper") -> dict:
    limits = {"max_iterations": 5, "max_tool_calls": 3,
              "max_cost_usd": 1.0, "max_duration_s": 60}
    r = client.post("/api/v1/agents", json={"name": name})
    assert r.status_code == 201, r.text
    aid = r.json()["id"]
    r = client.post(f"/api/v1/agents/{aid}/versions",
                    json={"instructions": "Be helpful.",
                          "model_config": {"mode": "explicit",
                                           "model_id": "mock-model"},
                          "execution_limits": limits})
    assert r.status_code == 201, r.text
    ver = r.json()
    r = client.post(f"/api/v1/agents/{aid}/publish", json={"version_no": 1})
    assert r.status_code == 200, r.text
    return {"id": aid, "version_id": ver["id"]}


def _parked(db, client, user_id: str) -> dict:
    agent = _agent(client)
    run, replayed = executor_engine.create_run(
        db, agent_id=uuid.UUID(agent["id"]),
        agent_version_id=uuid.UUID(agent["version_id"]),
        owner_user_id=uuid.UUID(user_id), owner_org_id=None,
        initiated_by_user_id=uuid.UUID(user_id),
        trace_id=f"tr_{uuid.uuid4().hex[:12]}",
        idempotency_key=f"gap-{uuid.uuid4().hex}")
    assert not replayed
    step = executor_engine.append_step(db, run["id"], kind="llm",
                                       trace_id=run["trace_id"])
    approval = approvals_engine.request_for_tool(
        db, run_id=run["id"], step_id=step["id"],
        requested_by=uuid.UUID(user_id), tool_name="risky")
    assert approval["expires_at"] is not None
    return {"run": run, "step": step, "approval": approval}


def test_double_decide_replays_without_side_effects(
        client, user_factory, db) -> None:
    user = user_factory()
    ctx = _parked(db, client, user["id"])
    other = _mkuser(client, "decider")
    first = approvals_engine.decide(
        db, approval_id=ctx["approval"]["id"],
        decider_user_id=uuid.UUID(other["id"]), approved=True)
    assert first is not None and first["status"] == "queued"
    # Second decision on the decided gate: same run, no error, no flip.
    second = approvals_engine.decide(
        db, approval_id=ctx["approval"]["id"],
        decider_user_id=uuid.UUID(other["id"]), approved=False)
    assert second is not None and second["id"] == first["id"]
    assert second["status"] == "queued"
    assert executor_engine.list_pending_approvals(
        db, ctx["run"]["id"]) == []


def test_resume_with_pending_approvals_raises(
        client, user_factory, db) -> None:
    user = user_factory()
    ctx = _parked(db, client, user["id"])
    with pytest.raises(ValidationError, match="pending approvals"):
        approvals_engine.resume(db, ctx["run"]["id"], "continue",
                                model_call=lambda *a, **k: None)
    # Parked state untouched by the refused resume.
    assert executor_engine.get_run(
        db, ctx["run"]["id"])["status"] == "awaiting_approval"
