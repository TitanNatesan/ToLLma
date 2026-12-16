"""Phase 4/5 regressions: durable worker truthfulness + internal identity.

Worker: encrypted persisted input at enqueue, terminal scrub, stale-run
reclaim (bounded attempts), approval-expiry sweep, worker-pass execution
via registered seams. Security: exact identity allowlists bound to
headers/JWT subject/body, request-ID header/body binding, per-principal
rate limit fail-closed polarity. Real isolated TEST DB; fakes only at
transport edges (model_call seams, fakeredis client).
"""

import asyncio
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from tollms.core.deps import get_db
from tollms.core.exceptions import register_handlers
from tollms.models.agents import Agent, AgentApproval, AgentRun, AgentVersion
from tollms.models.user import User
from tollms.services.agents import executor, worker as agent_worker
from tollms.services.tools import approvals as approvals_engine

TOKEN = "phase45-sec-test-token"
JWT_SECRET = "phase45-test-jwt-secret"


def _seed_run(db: Session, *, status="queued", attempts=0, heartbeat=None,
              input_text="secret input text"):
    user = User(email=f"p45-{uuid.uuid4().hex}@tollma.ai")
    db.add(user)
    db.flush()
    agent = Agent(owner_user_id=user.id, name=f"p45-{uuid.uuid4().hex[:8]}")
    db.add(agent)
    db.flush()
    ver = AgentVersion(
        agent_id=agent.id, version_no=1, instructions="x",
        model_config={"model": "m"}, execution_limits={"max_steps": 1},
        status="published", created_by=user.id)
    db.add(ver)
    db.flush()
    run, replayed = executor.create_run(
        db, agent_id=agent.id, agent_version_id=ver.id,
        owner_user_id=user.id, owner_org_id=None,
        initiated_by_user_id=user.id,
        trace_id=f"tr_{uuid.uuid4().hex[:16]}",
        idempotency_key=f"p45-{uuid.uuid4().hex}", input_text=input_text)
    assert replayed is False
    if status != "queued" or attempts or heartbeat is not None:
        db.execute(text(
            "UPDATE agent_runs SET status=:s, attempts=:a, heartbeat_at=:hb "
            "WHERE id=:id"), {"s": status, "a": attempts, "hb": heartbeat,
                              "id": run["id"]})
        db.commit()
    return user, agent, ver, run


def test_create_run_persists_encrypted_input_never_plaintext(db) -> None:
    _user, _agent_row, _ver, run = _seed_run(db)
    cipher = executor.get_run_input_cipher(db, run["id"])
    assert cipher is not None
    assert "secret input text" not in cipher
    assert executor.decrypt_run_input(cipher) == "secret input text"
    assert run["status"] == "queued"


def test_worker_pass_executes_and_scrubs_terminal_input(db) -> None:
    _u, _a, _v, run = _seed_run(db)

    async def _final(messages, tools=None):
        return {"text": "done", "tokens": {"in": 1, "out": 1},
                "cost": "0.000001", "tool_calls": []}

    agent_worker.register_seams(run["id"], model_call=_final)
    try:
        report = agent_worker.run_pass(db)
    finally:
        agent_worker.clear_seams(run["id"])
    assert report["succeeded"] == 1
    finished = executor.get_run(db, run["id"])
    assert finished["status"] == "succeeded"
    # Terminal runs scrub persisted input (ciphertext gone).
    assert executor.get_run_input_cipher(db, run["id"]) is None


def test_reclaim_stale_running_requeues(db) -> None:
    _u, _a, _v, run = _seed_run(
        db, status="running", attempts=1,
        heartbeat=datetime.now(timezone.utc) - timedelta(hours=2))
    assert agent_worker.reclaim_stalled(db) >= 1
    db.expire_all()
    row = db.get(AgentRun, run["id"])
    assert row.status == "queued"
    assert row.last_error == "worker restart recovery"


def test_reclaim_exhausted_attempts_fails(db) -> None:
    _u, _a, _v, run = _seed_run(
        db, status="running", attempts=agent_worker.MAX_ATTEMPTS,
        heartbeat=datetime.now(timezone.utc) - timedelta(hours=2))
    agent_worker.reclaim_stalled(db)
    db.expire_all()
    row = db.get(AgentRun, run["id"])
    assert row.status == "failed"
    assert row.error_code == "worker_attempts_exhausted"


def test_approval_expiry_sweep_fails_run(db) -> None:
    owner, _a, _v, run = _seed_run(db, status="awaiting_approval")
    approval = AgentApproval(
        run_id=run["id"], status="pending", requested_by=owner.id,
        expires_at=datetime.now(timezone.utc) - timedelta(minutes=5))
    db.add(approval)
    db.commit()
    assert approvals_engine.sweep_expired_approvals(db) == 1
    db.expire_all()
    assert db.get(AgentApproval, approval.id).status == "expired"
    assert db.get(AgentRun, run["id"]).status == "failed"


# --- internal identity binding ----------------------------------------------


@pytest.fixture()
def sec_client(db: Session, monkeypatch: pytest.MonkeyPatch):
    from tollms.api.budgets.internal import internal_router as budgets_router

    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", TOKEN)
    monkeypatch.setenv("SERVICE_JWT_SECRET", JWT_SECRET)
    app = FastAPI()
    register_handlers(app)
    app.include_router(budgets_router)

    def _override():
        yield db

    app.dependency_overrides[get_db] = _override
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()


def _snap(client: TestClient, headers: dict):
    return client.get("/internal/v1/spend-snapshot",
                      params={"scope_type": "user", "scope_id": str(uuid.uuid4())},
                      headers=headers)


def test_identity_missing_spoof_and_prefix_rejected(sec_client: TestClient) -> None:
    base = {"Authorization": f"Bearer {TOKEN}"}
    assert _snap(sec_client, base).status_code == 403  # missing identity
    assert _snap(sec_client, {**base, "X-Service-Name": "gateway-evil"}).status_code == 403
    assert _snap(sec_client, {**base, "X-Service-Name": "evil/1.0"}).status_code == 403
    assert _snap(sec_client, {**base, "X-Service-Name": "provider-runtime"}).status_code == 403


def test_identity_exact_and_versioned_accepted(sec_client: TestClient) -> None:
    base = {"Authorization": f"Bearer {TOKEN}"}
    assert _snap(sec_client, {**base, "X-Service-Name": "gateway"}).status_code == 200
    assert _snap(sec_client, {**base, "X-Service-Name": "gateway/0.1.0"}).status_code == 200
    assert _snap(sec_client, {**base, "X-Service-Name": "gateway",
                              "X-Service-Version": "0.1.0"}).status_code == 200
    # Embedded version conflicting with the version header -> 403.
    assert _snap(sec_client, {**base, "X-Service-Name": "gateway/0.1.0",
                              "X-Service-Version": "9.9.9"}).status_code == 403


def _jwt(sub: str) -> str:
    return jwt.encode({"sub": sub, "exp": int(datetime.now(timezone.utc).timestamp()) + 60},
                      JWT_SECRET, algorithm="HS256")


def test_jwt_subject_bound_to_header_identity(sec_client: TestClient) -> None:
    # JWT sub gateway + header gateway: bound, accepted.
    ok = _snap(sec_client, {"Authorization": f"Bearer {_jwt('gateway/0.1.0')}",
                            "X-Service-Name": "gateway"})
    assert ok.status_code == 200, ok.text
    # JWT sub provider-runtime + header gateway: subject/header mismatch -> 403.
    bad = _snap(sec_client, {"Authorization": f"Bearer {_jwt('provider-runtime/1.0')}",
                             "X-Service-Name": "gateway"})
    assert bad.status_code == 403, bad.text
    # JWT sub gateway-evil (malformed identity) + header gateway -> mismatch 403.
    bad2 = _snap(sec_client, {"Authorization": f"Bearer {_jwt('gateway-evil')}",
                              "X-Service-Name": "gateway"})
    assert bad2.status_code == 403, bad2.text


def test_request_id_header_body_binding_on_settle(sec_client: TestClient, db: Session, user_factory) -> None:
    from tollms.services.budgets import holds as holds_engine

    user = user_factory(f"p45-bind-{uuid.uuid4().hex[:6]}@tollma.ai")
    hold = holds_engine.create_hold(
        db, scope_type="user", scope_id=uuid.UUID(user["id"]),
        amount_usd=Decimal("1.00"))
    headers = {"Authorization": f"Bearer {TOKEN}", "X-Service-Name": "gateway",
               "X-Request-ID": "hdr-rid-1"}
    r = sec_client.post("/internal/v1/budget-settle", json={
        "hold_id": str(hold.id), "tokens": 1, "actual_cost_usd": "0.01",
        "request_id": "body-rid-2"}, headers=headers)
    assert r.status_code == 422, r.text  # header/body mismatch fails closed
    # Matching header settles.
    r = sec_client.post("/internal/v1/budget-settle", json={
        "hold_id": str(hold.id), "tokens": 1, "actual_cost_usd": "0.01",
        "request_id": "hdr-rid-1"}, headers=headers)
    assert r.status_code == 200 and r.json()["status"] == "settled", r.text


def test_invalid_request_id_rejected(sec_client: TestClient) -> None:
    headers = {"Authorization": f"Bearer {TOKEN}", "X-Service-Name": "gateway",
               "X-Request-ID": "bad id with spaces!"}
    assert _snap(sec_client, headers).status_code == 422


# --- per-principal rate limit polarity ----------------------------------------


def test_principal_rate_limit_429_and_valkey_outage_503(monkeypatch) -> None:
    import fakeredis.aioredis

    from tollms.core import rate_limit as rl
    from tollms.core.exceptions import (
        ServiceUnavailableError,
        TooManyRequestsError,
    )

    fake = fakeredis.aioredis.FakeRedis(decode_responses=True)

    async def _client():
        return fake

    monkeypatch.setattr(rl, "_client_provider", _client)
    key = f"test:{uuid.uuid4().hex}"
    for _ in range(20):
        asyncio.run(rl.check_fixed_window(key=key, limit=20, window_seconds=60,
                                          scope="p45"))
    with pytest.raises(TooManyRequestsError) as excinfo:
        asyncio.run(rl.check_fixed_window(key=key, limit=20, window_seconds=60,
                                          scope="p45"))
    assert excinfo.value.retry_after and excinfo.value.retry_after > 0

    async def _down():
        return None

    monkeypatch.setattr(rl, "_client_provider", _down)
    with pytest.raises(ServiceUnavailableError):
        asyncio.run(rl.check_fixed_window(key=key, limit=20, window_seconds=60,
                                          scope="p45"))


# --- accounting refund metadata -------------------------------------------------


def test_refund_metadata_fields(db, user_factory) -> None:
    from tollms.models.budgets import BudgetHold as _Hold
    from tollms.models.outbox import OutboxEvent as _Outbox
    from tollms.services import accounting as acct

    user = user_factory(f"p45-refund-{uuid.uuid4().hex[:6]}@tollma.ai")
    uid = uuid.UUID(user["id"])
    res = acct.reserve(db, request_id="p45-refund-meta", source="internal_chat",
                       user_id=uid, estimated_micros=100_000)
    acct.refund(db, request_id="p45-refund-meta", hold_id=res.hold_id,
                reason="cancel")
    db.expire_all()
    hold = db.get(_Hold, res.hold_id)
    assert hold.status == "refunded"
    assert hold.terminal_reason == "cancel"
    from tollms.models.accounting import UsageLedger

    ledger = db.scalar(select(UsageLedger)
                       .where(UsageLedger.request_id == "p45-refund-meta"))
    assert ledger is not None and ledger.hold_id == res.hold_id
    assert ledger.total_cost == Decimal(0)
    evt = db.scalar(select(_Outbox).where(
        _Outbox.type == "hold.refunded",
        _Outbox.request_id == "p45-refund-meta"))
    assert evt is not None
    assert evt.payload["reason"] == "cancel"
    assert evt.payload["hold_id"] == str(res.hold_id)
