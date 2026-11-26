"""Workspace cell: agent engine gaps — spend-gate denial + provider blowup.

Covers two untested ``run_loop`` failure branches (caps/park/recover paths
are covered in ``test_agent_runs_p5b``):

* a ``spend_gate`` raising mid-loop fails the run with the mapped error
  code (the exception's ``code.value`` when present, ``budget_exceeded``
  otherwise);
* a ``model_call`` raising fails the run ``provider_error`` with the llm
  step terminal-failed (tokens/cost still roll up exactly once).
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest

from tollms.core.exceptions import TooManyRequestsError
from tollms.models.user import User
from tollms.services.agents import executor


def _user(db) -> uuid.UUID:
    user = User(email=f"eng-gap-{uuid.uuid4().hex}@tollma.ai")
    db.add(user)
    db.commit()
    return user.id


def _agent(db, owner: uuid.UUID) -> tuple[dict, dict]:
    from tollms.api.agent_runs import service as runs_service
    from tollms.models.agents import Agent, AgentVersion

    agent = Agent(owner_user_id=owner, name=f"g-{uuid.uuid4().hex[:8]}",
                  visibility="private")
    db.add(agent)
    db.flush()
    version = AgentVersion(
        agent_id=agent.id, version_no=1, instructions="be helpful",
        model_config={"mode": "explicit", "model_id": "mock"},
        memory_config={}, execution_limits={}, status="published",
        created_by=owner)
    db.add(version)
    db.commit()
    return (runs_service.get_agent(db, agent.id),
            runs_service.get_version(db, version.id))


def _run(db, agent: dict, version: dict, owner: uuid.UUID,
         trace: str, key: str) -> dict:
    run, replayed = executor.create_run(
        db, agent_id=agent["id"], agent_version_id=version["id"],
        owner_user_id=owner, owner_org_id=None, initiated_by_user_id=owner,
        trace_id=trace, idempotency_key=key)
    assert replayed is False
    return run


def _final(text_out: str = "done"):
    async def _call(messages, tools=None):
        return {"text": text_out, "tokens": {"in": 1, "out": 1},
                "cost": "0.000001", "tool_calls": []}
    return _call


def test_spend_gate_denial_fails_run_with_mapped_code(db) -> None:
    """Gate raising a coded error -> that code; uncoded -> budget_exceeded."""
    owner = _user(db)
    agent, version = _agent(db, owner)

    def _coded(total: Decimal) -> None:
        raise TooManyRequestsError("pool breached")

    run = _run(db, agent, version, owner, "tr-gate-coded", "k-gate-coded")
    finished = executor.run_loop(db, run["id"], "hi", model_call=_final(),
                                 spend_gate=_coded)
    assert finished["status"] == "failed"
    assert finished["error_code"] == TooManyRequestsError.code.value
    # The llm step was never appended: denial precedes the model call.
    assert executor.list_steps(db, run["id"]) == []

    def _boom(total: Decimal) -> None:
        raise RuntimeError("ledger down")

    run2 = _run(db, agent, version, owner, "tr-gate-plain", "k-gate-plain")
    finished2 = executor.run_loop(db, run2["id"], "hi", model_call=_final(),
                                  spend_gate=_boom)
    assert finished2["status"] == "failed"
    assert finished2["error_code"] == "budget_exceeded"


def test_model_call_blowup_fails_run_provider_error(db) -> None:
    """Provider raising mid-turn -> failed/provider_error, step failed."""
    owner = _user(db)
    agent, version = _agent(db, owner)
    run = _run(db, agent, version, owner, "tr-prov", "k-prov")

    async def _down(messages, tools=None):
        raise RuntimeError("provider down")

    finished = executor.run_loop(db, run["id"], "hi", model_call=_down)
    assert finished["status"] == "failed"
    assert finished["error_code"] == "provider_error"
    steps = executor.list_steps(db, run["id"])
    assert len(steps) == 1 and steps[0]["kind"] == "llm"
    assert steps[0]["status"] == "failed"
    assert steps[0]["error_code"] == "provider_error"
    # Terminal: a second pass never re-enters the loop.
    again = executor.run_loop(db, run["id"], "hi", model_call=_final())
    assert again["status"] == "failed"
    assert len(executor.list_steps(db, run["id"])) == 1


def test_recover_parked_without_pending_requeues(db) -> None:
    """``awaiting_approval`` with no pending gate re-queues and resumes."""
    owner = _user(db)
    agent, version = _agent(db, owner)
    run = _run(db, agent, version, owner, "tr-parkempty", "k-parkempty")
    executor.set_run_status(db, run["id"], "awaiting_approval")
    assert executor.list_pending_approvals(db, run["id"]) == []
    recovered = executor.recover_run(db, run["id"], "hi",
                                     model_call=_final("resumed"))
    assert recovered is not None and recovered["status"] == "succeeded"
