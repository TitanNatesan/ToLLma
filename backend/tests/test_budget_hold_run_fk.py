"""DB-03 hold-run integrity: BudgetHold.run_id -> agent_runs.id (nullable SET NULL).

Model shape: backend/src/tollms/models/budgets.py:103 (index),
backend/src/tollms/models/budgets.py:112-114 (FK, nullable, SET NULL).
Migration: backend/alembic/versions/db03_budget_hold_run_fk.py (parent sec04).
Isolated TEST DB only via the conftest `db` fixture (hard-cleaned between tests).
"""
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import func, select, text

from tollms.models.agents import Agent, AgentRun, AgentVersion
from tollms.models.budgets import BudgetHold
from tollms.models.user import User
from tollms.core.exceptions import ServiceUnavailableError
from tollms.services.budgets import holds as holds_engine


def _seed_run(db, tag: str = "db03") -> AgentRun:
    user = User(email=f"db03-{tag}-{uuid.uuid4().hex}@tollma.ai")
    db.add(user)
    db.flush()
    agent = Agent(owner_user_id=user.id, name=f"db03-{tag}-{uuid.uuid4().hex[:8]}")
    db.add(agent)
    db.flush()
    ver = AgentVersion(
        agent_id=agent.id,
        version_no=1,
        instructions="x",
        model_config={"model": "m"},
        execution_limits={"max_steps": 1},
        status="published",
        created_by=user.id,
    )
    db.add(ver)
    db.flush()
    run = AgentRun(
        agent_version_id=ver.id,
        agent_id=agent.id,
        owner_user_id=user.id,
        initiated_by_user_id=user.id,
        trace_id=f"tr_db03_{uuid.uuid4().hex}",
        status="succeeded",
        idempotency_key=f"db03-{uuid.uuid4().hex}",
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def test_hold_with_valid_run_persists(db) -> None:
    run = _seed_run(db, "valid")
    hold = holds_engine.create_hold(
        db, scope_type="user", scope_id=uuid.uuid4(),
        amount_usd=Decimal("1.00"), run_id=run.id,
    )
    assert hold.run_id == run.id
    assert db.get(BudgetHold, hold.id).run_id == run.id


def test_hold_nullable_run_persists(db) -> None:
    hold = holds_engine.create_hold(
        db, scope_type="user", scope_id=uuid.uuid4(),
        amount_usd=Decimal("0.50"),
    )
    assert hold.run_id is None
    assert db.get(BudgetHold, hold.id).run_id is None


def test_delete_run_set_nulls_hold_money_preserved(db) -> None:
    run = _seed_run(db, "setnull")
    hold = holds_engine.create_hold(
        db, scope_type="user", scope_id=uuid.uuid4(),
        amount_usd=Decimal("2.00"), run_id=run.id,
    )
    hold_id = hold.id
    db.delete(run)
    db.commit()
    orphan = db.get(BudgetHold, hold_id)
    assert orphan is not None  # money row never deleted (no CASCADE)
    assert orphan.run_id is None  # SET NULL on run delete
    assert orphan.amount_micros == 2_000_000


def test_invalid_run_rejected(db) -> None:
    # Phase 3: create_hold routes through canonical accounting.reserve, which
    # wraps the FK IntegrityError into a fail-closed ServiceUnavailableError
    # (503 DATABASE_ERROR) — the invalid run is still rejected, no row lands.
    with pytest.raises(ServiceUnavailableError):
        holds_engine.create_hold(
            db, scope_type="user", scope_id=uuid.uuid4(),
            amount_usd=Decimal("1.00"), run_id=uuid.uuid4(),
        )
    db.rollback()
    assert db.scalar(select(func.count()).select_from(BudgetHold)) == 0


def test_run_id_index_exists(db) -> None:
    row = db.execute(text(
        "SELECT indexname FROM pg_indexes "
        "WHERE tablename = 'budget_holds' AND indexname = 'ix_budget_holds_run_id'"
    )).first()
    assert row is not None, "ix_budget_holds_run_id missing"
