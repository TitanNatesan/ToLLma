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
    run = store.create_run(ds["id"], "prompt_version", "pv-1")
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
    run = store.create_run(ds["id"], "prompt_version", "pv-1")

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
    run = store.create_run(ds["id"], "prompt_version", "pv-1")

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
    run = store.create_run(ds["id"], "prompt_version", "pv-1")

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
    run = store.create_run(ds["id"], "prompt_version", "pv-1")
    db.execute(text("UPDATE eval_runs SET status = 'running', attempts = :cap,"
                    " updated_at = :t WHERE id = :id"),
               {"cap": worker_engine.MAX_ATTEMPTS, "t": _past(2),
                "id": run["id"]})
    db.commit()

    report = worker_engine.run_worker_pass(db, execute_case=_fake_ok)
    assert report["reclaimed"] == 1 and report["claimed"] == 0
    assert _run_row(db, run["id"])["status"] == "failed"


def test_worker_default_executor_fails_closed(db, user_factory) -> None:
    uid = uuid.UUID(user_factory("w-noexec@tollma.ai")["id"])
    store, ds = _dataset(db, uid)
    run = store.create_run(ds["id"], "prompt_version", "pv-1")

    report = worker_engine.run_worker_pass(db)  # no live backend wired
    assert report["failed"] == 1
    row = _run_row(db, run["id"])
    assert row["status"] == "failed"
    assert all(c["error_code"] == "NO_EXECUTOR"
               for c in row["aggregate"]["cases"])


def test_worker_claim_is_race_safe(db, user_factory) -> None:
    uid = uuid.UUID(user_factory("w-race@tollma.ai")["id"])
    store, ds = _dataset(db, uid, name="w-race-ds")
    for i in range(4):
        store.create_run(ds["id"], "prompt_version", f"pv-{i}")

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
