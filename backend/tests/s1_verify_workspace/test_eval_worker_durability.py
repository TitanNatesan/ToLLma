"""Workspace cell: eval worker durability gaps (WS round).

Three untested ``services.evals.worker`` branches (happy path, retry cap,
reclaim, claim race, deputy gates are covered in ``test_evals_worker_p1``):

* an unknown ``target_type`` blows up the whole run loudly — retried below
  the cap, failed at it, never a 500;
* a ``queued`` run already at the attempts cap (crashed between claim and
  execute) is failed by reclaim with ``attempts exhausted`` — never
  clogging the claim query;
* a ref-less case (no ``trace_id``) lands aggregate-only: no ``Score`` row,
  run still succeeds.
"""

from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import func, select, text

from tollms.api.evals.service import PgEvalStore
from tollms.models.scores import Score
from tollms.services.evals.runner import CaseOutcome
from tollms.services.evals import worker as worker_engine


def _past(hours: int):
    from datetime import datetime, timezone

    return datetime.now(timezone.utc) - timedelta(hours=hours)


def _dataset(db, user_id, name="d-dur"):
    store = PgEvalStore(db)
    ds = store.create_dataset(user_id, None, name)
    store.create_items(ds["id"], [
        {"input_ref": "q1", "expected": {"match": "exact", "value": "yes"}},
        {"input_ref": "q2", "expected": {"match": "exact", "value": "no"}},
    ])
    return store, ds


def _prompt_version(db, owner_id):
    import hashlib

    from tollms.models.prompts import PromptTemplate, PromptVersion

    template = PromptTemplate(owner_user_id=owner_id,
                              name=f"d-prompt-{uuid.uuid4().hex[:8]}")
    db.add(template)
    db.flush()
    version = PromptVersion(
        template_id=template.id, version_no=1,
        user_template="answer {{q}}", params={},
        sha256=hashlib.sha256(b"d").hexdigest(),
        status="published", created_by=owner_id)
    db.add(version)
    db.commit()
    return version


def _fake_ok(target_type, target_id, item):
    return CaseOutcome(actual=item["expected"].get("value"),
                       trace_id=f"tr-{item.get('id')}", latency_ms=1.0)


def _run_row(db, run_id):
    return db.execute(text(
        "SELECT id, status, attempts, last_error, aggregate FROM eval_runs "
        "WHERE id = :id"), {"id": run_id}).mappings().one()


def test_unresolvable_scope_target_type_fails_closed(db, user_factory) -> None:
    """``model_behavior`` is DB-legal and metrics-known but has no resolvable
    owner scope — the deputy gate denies it loudly (no execution, no retry:
    authorization is deterministic)."""
    uid = uuid.UUID(user_factory("d-modelbeh@tollma.ai")["id"])
    store, ds = _dataset(db, uid)

    fired: list = []

    def _spy(target_type, target_id, item):
        fired.append(item)
        return _fake_ok(target_type, target_id, item)

    run = store.create_run(ds["id"], "model_behavior", "some-model")
    report = worker_engine.run_worker_pass(db, execute_case=_spy)
    assert fired == []  # executor never fired
    assert report == {"reclaimed": 0, "claimed": 1, "succeeded": 0,
                      "failed": 1, "partial": 0, "requeued": 0}
    row = _run_row(db, run["id"])
    assert row["status"] == "failed"
    assert "not authorized" in (row["last_error"] or "")
    # Deterministic denial: a second pass re-claims nothing new for it.
    again = worker_engine.run_worker_pass(db, execute_case=_spy)
    assert again["claimed"] == 0 and fired == []


def test_queued_at_cap_reclaimed_as_exhausted(db, user_factory) -> None:
    """Queued + attempts >= cap (claim/execute crash gap) fails on reclaim."""
    uid = uuid.UUID(user_factory("d-exhaust@tollma.ai")["id"])
    store, ds = _dataset(db, uid)
    pv = _prompt_version(db, uid)
    run = store.create_run(ds["id"], "prompt_version", str(pv.id))
    db.execute(text("UPDATE eval_runs SET attempts = :cap, updated_at = :t "
                    "WHERE id = :id"),
               {"cap": worker_engine.MAX_ATTEMPTS, "t": _past(2),
                "id": run["id"]})
    db.commit()

    report = worker_engine.run_worker_pass(db, execute_case=_fake_ok)
    assert report["reclaimed"] == 1 and report["claimed"] == 0
    row = _run_row(db, run["id"])
    assert row["status"] == "failed"
    assert row["last_error"] == "attempts exhausted"


def test_refless_case_lands_aggregate_only(db, user_factory) -> None:
    """Cases without a trace_id record no Score row; the run still lands."""
    uid = uuid.UUID(user_factory("d-refless@tollma.ai")["id"])
    store, ds = _dataset(db, uid)
    pv = _prompt_version(db, uid)
    run = store.create_run(ds["id"], "prompt_version", str(pv.id))

    def _refless(target_type, target_id, item):
        return CaseOutcome(actual=item["expected"].get("value"))

    report = worker_engine.run_worker_pass(db, execute_case=_refless)
    assert report["succeeded"] == 1
    row = _run_row(db, run["id"])
    assert row["status"] == "succeeded"
    assert row["aggregate"]["n"] == 2
    assert db.scalar(select(func.count()).select_from(Score).where(
        Score.experiment_id == str(run["id"]))) == 0
