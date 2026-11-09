"""P1.4 scoped-uniqueness idempotency: no derived-key shim.

Same client key in different scopes -> distinct rows, never a replay;
same scope + same key -> replay (including under racing threads).
"""

import threading
import uuid

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from tollms.models.agents import Agent, AgentVersion
from tollms.models.kb import KbIngestJob
from tollms.services.agents import executor as executor_engine


def _owner(db, email):
    from tollms.models.user import User

    user = User(email=email)
    db.add(user)
    db.commit()
    return user.id


def _agent_version(db, owner):
    agent = Agent(owner_user_id=owner, name=f"a-{uuid.uuid4().hex[:8]}")
    db.add(agent)
    db.flush()
    version = AgentVersion(agent_id=agent.id, version_no=1,
                           instructions="be helpful", model_config={},
                           memory_config={}, execution_limits={},
                           status="published", created_by=owner)
    db.add(version)
    db.commit()
    return agent, version


def _run(db, agent, version, owner, key, trace="tr_x"):
    return executor_engine.create_run(
        db, agent_id=agent.id, agent_version_id=version.id,
        owner_user_id=owner, owner_org_id=None, initiated_by_user_id=owner,
        trace_id=trace, idempotency_key=key)


def test_cross_agent_same_key_isolated(db) -> None:
    owner = _owner(db, "i-cross@tollma.ai")
    agent_a, version_a = _agent_version(db, owner)
    agent_b, _ = _agent_version(db, owner)
    from tollms.models.agents import AgentVersion as AV

    version_b = db.scalars(select(AV).where(
        AV.agent_id == agent_b.id)).one()

    run_a, replay_a = _run(db, agent_a, version_a, owner, "shared-key")
    run_b, replay_b = _run(db, agent_b, version_b, owner, "shared-key")
    assert replay_a is False and replay_b is False
    assert run_a["id"] != run_b["id"]  # distinct rows, no 500, no leak

    # Same agent + same key replays (no duplicate execution).
    run_a2, replay_a2 = _run(db, agent_a, version_a, owner, "shared-key")
    assert replay_a2 is True and run_a2["id"] == run_a["id"]


def test_cross_owner_same_key_isolated(db) -> None:
    owner_a = _owner(db, "i-owna@tollma.ai")
    owner_b = _owner(db, "i-ownb@tollma.ai")
    agent_a, version_a = _agent_version(db, owner_a)
    agent_b, _ = _agent_version(db, owner_b)
    from tollms.models.agents import AgentVersion as AV

    version_b = db.scalars(select(AV).where(
        AV.agent_id == agent_b.id)).one()

    run_a, replay_a = _run(db, agent_a, version_a, owner_a, "tenant-key")
    run_b, replay_b = _run(db, agent_b, version_b, owner_b, "tenant-key")
    assert replay_a is False and replay_b is False
    assert run_a["id"] != run_b["id"]
    # Cross-tenant replay lookup never resolves the foreign run.
    foreign = executor_engine.get_run_by_key(
        db, "tenant-key", agent_id=agent_b.id,
        owner_user_id=owner_b, owner_org_id=None)
    assert foreign is not None and foreign["id"] == run_b["id"]


def test_concurrent_same_key_single_row(db) -> None:
    owner = _owner(db, "i-race@tollma.ai")
    agent, version = _agent_version(db, owner)
    agent_id, version_id = agent.id, version.id

    engine = create_engine(db.get_bind().url)
    maker = sessionmaker(bind=engine)
    outcomes: list = []
    lock = threading.Lock()

    def attempt():
        s = maker()
        try:
            run, replayed = executor_engine.create_run(
                s, agent_id=agent_id, agent_version_id=version_id,
                owner_user_id=owner, owner_org_id=None,
                initiated_by_user_id=owner, trace_id="tr_race",
                idempotency_key="race-key")
            with lock:
                outcomes.append((run["id"], replayed))
        finally:
            s.close()

    threads = [threading.Thread(target=attempt) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    engine.dispose()

    ids = {str(run_id) for run_id, _ in outcomes}
    assert len(outcomes) == 8 and len(ids) == 1  # one row, seven replays
    assert sum(1 for _, replayed in outcomes if replayed) == 7


def test_kb_jobs_scoped_by_kb(db, client, user_factory) -> None:
    """Same idempotency key in two KBs -> two jobs (DB-scoped UQ)."""
    from tollms.models.user import PlatformRole, User

    uid = user_factory("i-kb@tollma.ai")["id"]
    user = db.get(User, uuid.UUID(uid))
    user.platform_role = PlatformRole.PLATFORM_ADMIN
    db.commit()
    model = client.post("/api/v1/embedding-models",
                        json={"model_key": "e5-scope", "provider": "local",
                              "dimensions": 8, "status": "active"}).json()
    kb_a = client.post("/api/v1/kb", json={
        "name": "kb-scope-a", "embedding_model_id": model["id"]}).json()
    kb_b = client.post("/api/v1/kb", json={
        "name": "kb-scope-b", "embedding_model_id": model["id"]}).json()
    headers = {"Idempotency-Key": "kb-shared-key"}

    def upload(kb_id, content):
        files = {"file": ("doc.txt", content, "text/plain")}
        return client.post(f"/api/v1/kb/{kb_id}/documents", files=files,
                           headers=headers)

    first = upload(kb_a["id"], b"bytes-a")
    second = upload(kb_b["id"], b"bytes-b")
    assert first.status_code == 202, first.text
    assert second.status_code == 202, second.text
    assert first.json()["job_id"] != second.json()["job_id"]

    jobs = db.scalars(select(KbIngestJob).where(
        KbIngestJob.idempotency_key == "kb-shared-key")).all()
    assert len(jobs) == 2
    assert {j.kb_id for j in jobs} == {
        uuid.UUID(kb_a["id"]), uuid.UUID(kb_b["id"])}

    # Own-scope replay still resolves.
    again = upload(kb_a["id"], b"bytes-a")
    assert again.json()["job_id"] == first.json()["job_id"]
