"""P1.2 durable eval worker: persistence + scheduler execution.

Queued runs transition queued -> running -> terminal via the worker pass;
failures retry below the cap and fail at it; stalled running rows are
reclaimed (restart recovery); per-case attribution sinks to Score rows.
"""

import threading
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from tollms.api.evals.service import PgEvalStore
from tollms.models.scores import Score
from tollms.services.evals.runner import CaseOutcome
from tollms.services.evals import worker as worker_engine


def _past(hours: int) -> datetime:
    return datetime.now(timezone.utc) - timedelta(hours=hours)


def _dataset(db, user_id, name="w-ds"):
    store = PgEvalStore(db)
    ds = store.create_dataset(user_id, None, name)
    store.create_items(ds["id"], [
        {"input_ref": "q1", "expected": {"match": "exact", "value": "yes"}},
        {"input_ref": "q2", "expected": {"match": "exact", "value": "no"}},
    ])
    return store, ds


def _prompt_version(db, owner_id):
    """Real prompt_version target owned by ``owner_id`` (worker authz
    requires resolvable, same-scope targets - opaque ids fail closed)."""
    import hashlib

    from tollms.models.prompts import PromptTemplate, PromptVersion

    template = PromptTemplate(owner_user_id=owner_id,
                              name=f"w-prompt-{uuid.uuid4().hex[:8]}")
    db.add(template)
    db.flush()
    version = PromptVersion(
        template_id=template.id, version_no=1,
        user_template="answer {{q}}", params={},
        sha256=hashlib.sha256(b"w").hexdigest(),
        status="published", created_by=owner_id)
    db.add(version)
    db.commit()
    return version


def _agent_version(db, owner_id):
    """Real agent_version target owned by ``owner_id``."""
    from tollms.models.agents import Agent, AgentVersion

    agent = Agent(owner_user_id=owner_id,
                  name=f"w-agent-{uuid.uuid4().hex[:8]}")
    db.add(agent)
    db.flush()
    version = AgentVersion(
        agent_id=agent.id, version_no=1, instructions="be helpful",
        model_config={}, memory_config={}, execution_limits={},
        status="published", created_by=owner_id)
    db.add(version)
    db.commit()
    return agent, version


def _fake_ok(target_type, target_id, item):
    # Echo the asserted value: both fixture items pass (succeeded).
    return CaseOutcome(actual=item["expected"].get("value"),
                       trace_id=f"tr-{item.get('id')}", latency_ms=1.0)


def _run_row(db, run_id):
    return db.execute(text(
        "SELECT id, status, attempts, last_error, aggregate FROM eval_runs "
        "WHERE id = :id"), {"id": run_id}).mappings().one()


def test_worker_executes_queued_to_succeeded(db, user_factory) -> None:
    uid = uuid.UUID(user_factory("w-ok@tollma.ai")["id"])
    store, ds = _dataset(db, uid)
    pv = _prompt_version(db, uid)
    run = store.create_run(ds["id"], "prompt_version", str(pv.id))
    assert run["status"] == "queued"

    report = worker_engine.run_worker_pass(db, execute_case=_fake_ok)
    assert report == {"reclaimed": 0, "claimed": 1, "succeeded": 1,
                      "failed": 0, "partial": 0, "requeued": 0}

    row = _run_row(db, run["id"])
    assert row["status"] == "succeeded" and row["attempts"] == 1
    agg = row["aggregate"]
    assert agg["n"] == 2 and len(agg["cases"]) == 2
    # Attribution: per-case Score rows keyed by run (experiment_id).
    scores = db.scalars(select(Score).where(
        Score.experiment_id == str(run["id"]))).all()
    assert len(scores) == 2
    assert all(s.user_id == uid and s.name == "eval.case" for s in scores)
    # Second pass finds nothing (idempotent).
    again = worker_engine.run_worker_pass(db, execute_case=_fake_ok)
    assert again["claimed"] == 0 and again["succeeded"] == 0


def test_worker_partial_on_item_failure(db, user_factory) -> None:
    uid = uuid.UUID(user_factory("w-partial@tollma.ai")["id"])
    store, ds = _dataset(db, uid)
    pv = _prompt_version(db, uid)
    run = store.create_run(ds["id"], "prompt_version", str(pv.id))

    def boom(target_type, target_id, item):
        if item["input_ref"] == "q2":
            raise RuntimeError("provider down")
        return CaseOutcome(actual=item["expected"].get("value"),
                           trace_id=f"tr-{item.get('id')}")

    report = worker_engine.run_worker_pass(db, execute_case=boom)
    assert report["partial"] == 1
    assert _run_row(db, run["id"])["status"] == "partial"


class _BrokenStore:
    """Whole-run blowup: item fetch itself is down (no verdict possible)."""

    def list_items(self, dataset_id):
        raise RuntimeError("store gone")

    def record_score(self, score):
        pass

    def complete_run(self, run_id, status, aggregate):
        pass


def test_worker_whole_run_blowup_retries_then_fails(db, user_factory) -> None:
    uid = uuid.UUID(user_factory("w-retry@tollma.ai")["id"])
    store, ds = _dataset(db, uid)
    pv = _prompt_version(db, uid)
    run = store.create_run(ds["id"], "prompt_version", str(pv.id))

    # cap at 2: first pass requeues (attempts 1 < 2), second fails it.
    report = worker_engine.run_worker_pass(
        db, execute_case=_fake_ok, store=_BrokenStore(), max_attempts=2)
    assert report["requeued"] == 1
    row = _run_row(db, run["id"])
    assert row["status"] == "queued" and row["attempts"] == 1
    report = worker_engine.run_worker_pass(
        db, execute_case=_fake_ok, store=_BrokenStore(), max_attempts=2)
    assert report["failed"] == 1
    row = _run_row(db, run["id"])
    assert row["status"] == "failed" and "store gone" in row["last_error"]


def test_worker_restart_recovery_reclaims_stalled(db, user_factory) -> None:
    uid = uuid.UUID(user_factory("w-recover@tollma.ai")["id"])
    store, ds = _dataset(db, uid)
    pv = _prompt_version(db, uid)
    run = store.create_run(ds["id"], "prompt_version", str(pv.id))

    claimed = worker_engine.claim_due_runs(db)
    assert len(claimed) == 1
    # Crash simulation: running row untouched for longer than the window.
    db.execute(text("UPDATE eval_runs SET updated_at = :t WHERE id = :id"),
               {"t": _past(2), "id": run["id"]})
    db.commit()

    report = worker_engine.run_worker_pass(db, execute_case=_fake_ok)
    assert report["reclaimed"] == 1 and report["succeeded"] == 1
    row = _run_row(db, run["id"])
    assert row["status"] == "succeeded" and row["attempts"] == 2


def test_worker_exhausted_stalled_fails(db, user_factory) -> None:
    uid = uuid.UUID(user_factory("w-exhaust@tollma.ai")["id"])
    store, ds = _dataset(db, uid)
    pv = _prompt_version(db, uid)
    run = store.create_run(ds["id"], "prompt_version", str(pv.id))
    db.execute(text("UPDATE eval_runs SET status = 'running', attempts = :cap,"
                    " updated_at = :t WHERE id = :id"),
               {"cap": worker_engine.MAX_ATTEMPTS, "t": _past(2),
                "id": run["id"]})
    db.commit()

    report = worker_engine.run_worker_pass(db, execute_case=_fake_ok)
    assert report["reclaimed"] == 1 and report["claimed"] == 0
    assert _run_row(db, run["id"])["status"] == "failed"


def test_worker_default_executor_fails_closed(db, user_factory) -> None:
    """Phase 4/5: the real eval executor is wired by default (NO_EXECUTOR
    gone). With no resolvable gateway model behind the prompt version the
    cases fail with a real executor/provider error and the run still lands
    terminally (finished_at set) — never stuck, never NO_EXECUTOR."""
    uid = uuid.UUID(user_factory("w-noexec@tollma.ai")["id"])
    store, ds = _dataset(db, uid)
    pv = _prompt_version(db, uid)
    run = store.create_run(ds["id"], "prompt_version", str(pv.id))

    report = worker_engine.run_worker_pass(db)  # real default executor
    assert report["claimed"] == 1
    row = _run_row(db, run["id"])
    assert row["status"] in ("failed", "partial")
    finished_at = db.execute(text(
        "SELECT finished_at FROM eval_runs WHERE id = :id"),
        {"id": run["id"]}).scalar()
    assert finished_at is not None
    assert row["aggregate"]["cases"]
    assert all(c["error_code"] != "NO_EXECUTOR"
               for c in row["aggregate"]["cases"])


def test_worker_claim_is_race_safe(db, user_factory) -> None:
    uid = uuid.UUID(user_factory("w-race@tollma.ai")["id"])
    store, ds = _dataset(db, uid, name="w-race-ds")
    pv = _prompt_version(db, uid)
    for i in range(4):
        store.create_run(ds["id"], "prompt_version", str(pv.id))

    engine = create_engine(db.get_bind().url)
    maker = sessionmaker(bind=engine)
    claimed_ids: list = []
    lock = threading.Lock()

    def grab():
        s = maker()
        try:
            rows = worker_engine.claim_due_runs(s)
            with lock:
                claimed_ids.extend(str(r["id"]) for r in rows)
        finally:
            s.close()

    threads = [threading.Thread(target=grab) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    engine.dispose()

    # Every run claimed exactly once across racing passes.
    assert sorted(claimed_ids) == sorted(set(claimed_ids)) and len(claimed_ids) == 4


def test_worker_cross_owner_agent_target_never_executes(db, user_factory) -> None:
    """Confused deputy: a run queued by A targeting B's agent is denied -
    the executor never fires and the run fails loudly (never queued-forever
    or executed cross-owner)."""
    owner_a = uuid.UUID(user_factory("w-deputy-a@tollma.ai")["id"])
    owner_b = uuid.UUID(user_factory("w-deputy-b@tollma.ai")["id"])
    store, ds = _dataset(db, owner_a, name="w-deputy-ds")
    _, version_b = _agent_version(db, owner_b)

    fired: list = []

    def _spy(target_type, target_id, item):
        fired.append((target_type, target_id, item))
        return _fake_ok(target_type, target_id, item)

    run = store.create_run(ds["id"], "agent_version", str(version_b.id))
    report = worker_engine.run_worker_pass(db, execute_case=_spy)
    assert fired == []  # executor never fired cross-owner
    row = _run_row(db, run["id"])
    assert row["status"] == "failed"
    assert "not authorized" in (row["last_error"] or "")
    assert report["failed"] == 1 and report["succeeded"] == 0


def test_worker_same_owner_agent_target_executes(db, user_factory) -> None:
    """Same-scope agent targets still execute (grant path, not a block-all)."""
    owner = uuid.UUID(user_factory("w-ownagent@tollma.ai")["id"])
    store, ds = _dataset(db, owner, name="w-ownagent-ds")
    _, version = _agent_version(db, owner)

    fired: list = []

    def _spy(target_type, target_id, item):
        fired.append(item["input_ref"])
        return _fake_ok(target_type, target_id, item)

    run = store.create_run(ds["id"], "agent_version", str(version.id))
    report = worker_engine.run_worker_pass(db, execute_case=_spy)
    assert sorted(fired) == ["q1", "q2"]
    assert _run_row(db, run["id"])["status"] == "succeeded"
    assert report["succeeded"] == 1


def test_worker_unresolvable_target_fails_closed(db, user_factory) -> None:
    """Opaque/unknown target ids fail closed: no execution, loud failure."""
    owner = uuid.UUID(user_factory("w-ambig@tollma.ai")["id"])
    store, ds = _dataset(db, owner, name="w-ambig-ds")

    fired: list = []

    def _spy(target_type, target_id, item):
        fired.append(item)
        return _fake_ok(target_type, target_id, item)

    run = store.create_run(ds["id"], "prompt_version", "pv-1")
    report = worker_engine.run_worker_pass(db, execute_case=_spy)
    assert fired == []
    row = _run_row(db, run["id"])
    assert row["status"] == "failed"
    assert "not authorized" in (row["last_error"] or "")
    assert report["failed"] == 1
