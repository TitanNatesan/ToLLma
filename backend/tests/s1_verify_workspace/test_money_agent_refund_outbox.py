"""Workspace cell: MONEY-004 regression — agent refund paths emit outbox events.

Covers the defect: agent/executor ``refund_hold`` paths emitted no outbox
event, unlike the internal-seam refunds (``api/budgets/internal.py``).

* ``executor.cancel_run`` refunds open holds -> one ``hold.refunded`` event
  per refunded hold (reason ``cancel``).
* ``executor.cancel_run`` with N open holds -> N ``hold.refunded`` events
  (``settle_run_holds`` was removed in Phase 4/5; cancel is the surviving
  terminal refund path for run holds).
* Replays emit no second event (row-guard + money-event partial-UQ adopt).

Isolation: TOLLMS_TEST_DB=tollms_test_workspace VALKEY_DB=6.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from sqlalchemy import func, select

from tollms.api.agent_runs import service as runs_service
from tollms.models.agents import Agent, AgentVersion
from tollms.models.outbox import OutboxEvent
from tollms.models.user import User
from tollms.services.agents import executor
from tollms.services.budgets import holds as holds_engine


def _user(db) -> uuid.UUID:
    user = User(email=f"money004-{uuid.uuid4().hex}@tollma.ai")
    db.add(user)
    db.commit()
    return user.id


def _agent(db, owner: uuid.UUID) -> tuple[dict, dict]:
    agent = Agent(owner_user_id=owner, name=f"a-{uuid.uuid4().hex[:8]}",
                  visibility="private")
    db.add(agent)
    db.flush()
    version = AgentVersion(
        agent_id=agent.id, version_no=1, instructions="be helpful",
        model_config={"mode": "explicit", "model_id": "mock"},
        memory_config={}, execution_limits={}, status="published",
        created_by=owner,
    )
    db.add(version)
    db.flush()
    db.commit()
    return (
        runs_service.get_agent(db, agent.id),
        runs_service.get_version(db, version.id),
    )


def _run(db, agent: dict, version: dict, owner: uuid.UUID,
         trace: str, key: str) -> dict:
    run, replayed = executor.create_run(
        db, agent_id=agent["id"], agent_version_id=version["id"],
        owner_user_id=owner, owner_org_id=None, initiated_by_user_id=owner,
        trace_id=trace, idempotency_key=key)
    assert replayed is False
    return run


def _refund_events(db, hold_id: uuid.UUID) -> list:
    return db.scalars(select(OutboxEvent).where(
        OutboxEvent.type == "hold.refunded",
        OutboxEvent.aggregate_id == str(hold_id),
    )).all()


def _count(db, type: str) -> int:
    return int(db.scalar(select(func.count()).select_from(OutboxEvent).where(
        OutboxEvent.type == type)) or 0)


def test_cancel_run_emits_hold_refunded(db):
    owner = _user(db)
    agent, version = _agent(db, owner)
    run = _run(db, agent, version, owner, "tr-money004-cancel", "k-m004-cancel")
    hold = holds_engine.create_hold(
        db, scope_type="user", scope_id=owner,
        amount_usd=Decimal("0.01"), run_id=run["id"])
    assert _count(db, "hold.refunded") == 0
    cancelled = executor.cancel_run(db, run["id"], cancelled_by=owner)
    assert cancelled is not None and cancelled["status"] == "cancelled"
    db.refresh(hold)
    assert hold.status == "refunded"
    events = _refund_events(db, hold.id)
    assert len(events) == 1
    event = events[0]
    assert event.aggregate == "hold"
    assert event.request_id == f"{run['trace_id']}:hold:{hold.id}"
    assert event.payload["hold_id"] == str(hold.id)
    assert event.payload["status"] == "refunded"
    assert event.payload["reason"] == "cancel"
    assert event.payload["run_id"] == str(run["id"])
    # Terminal replay: no second event.
    again = executor.cancel_run(db, run["id"], cancelled_by=owner)
    assert again is not None and again["status"] == "cancelled"
    assert _count(db, "hold.refunded") == 1


def test_cancel_run_refunds_all_open_holds(db):
    """Phase 4/5 equivalent of settle_run_holds coverage: cancelling a run
    refunds EVERY open hold -> one hold.refunded event per hold with
    distinct request_ids; replay emits no second event."""
    owner = _user(db)
    agent, version = _agent(db, owner)
    run = _run(db, agent, version, owner, "tr-money004-settle", "k-m004-settle")
    hold_a = holds_engine.create_hold(
        db, scope_type="user", scope_id=owner,
        amount_usd=Decimal("0.01"), run_id=run["id"])
    hold_b = holds_engine.create_hold(
        db, scope_type="user", scope_id=owner,
        amount_usd=Decimal("0.01"), run_id=run["id"])
    # N holds -> N events with distinct request_ids (no UQ collapse).
    cancelled = executor.cancel_run(db, run["id"], cancelled_by=owner)
    assert cancelled is not None and cancelled["status"] == "cancelled"
    db.refresh(hold_a)
    db.refresh(hold_b)
    assert hold_a.status == "refunded" and hold_b.status == "refunded"
    assert _count(db, "hold.refunded") == 2
    evt_a, evt_b = _refund_events(db, hold_a.id), _refund_events(db, hold_b.id)
    assert len(evt_a) == 1 and len(evt_b) == 1
    assert evt_a[0].request_id != evt_b[0].request_id
    assert evt_a[0].payload["reason"] == "cancel"
    assert evt_a[0].payload["run_id"] == str(run["id"])
    # Replay (terminal run): no second event.
    again = executor.cancel_run(db, run["id"], cancelled_by=owner)
    assert again is not None and again["status"] == "cancelled"
    assert _count(db, "hold.refunded") == 2
