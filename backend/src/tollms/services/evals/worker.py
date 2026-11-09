"""Durable eval worker (P1.2). Scheduler-driven, no new infra.

``start_run`` without an inline executor leaves rows ``queued``; this pass
claims them (queued -> running, attempts + 1) and executes each via
``run_eval`` with an injected executor, then lands the terminal status
(succeeded | failed | partial) with the embedded case aggregate (same
``embed_summary`` shape as the inline path — one persistence shape).

Crash safety: a pass that dies mid-run leaves ``running`` rows. The next
pass reclaims rows stalled past ``RECOVERY_AFTER_S`` back to ``queued``
(restart recovery); runs at ``MAX_ATTEMPTS`` go ``failed`` with the note in
``last_error`` instead of retrying forever. Whole-run executor blowups park
the run back to ``queued`` below the cap (retry) and ``failed`` at it.
Per-case attribution sinks through the runner's ``record_score`` path
(Score.experiment_id = run id) exactly like the inline path.

``default_execute_case`` fails closed (NO_EXECUTOR): there is no honest
default backend — items carry (input_ref, expected) but no execution
context — so the worker never fabricates an ``actual``. Operators wire a
live backend at the same seam tests use; unwired runs fail visibly with
the wiring note in ``last_error`` instead of rotting as ``queued``.

ORM-agnostic like the runner: claims/reclaims are raw SQL over the
canonical ``eval_runs`` columns (services/ never imports tollms.api, so the
api-owned ``PgEvalStore`` cannot be reused here); the case store below
mirrors it. Never imports ``models/`` except ``scores`` for attribution.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from tollms.services.evals.runner import (
    CaseOutcome,
    EvalStore,
    embed_summary,
    run_eval,
)

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
RECOVERY_AFTER_S = 3600
WORKER_CLAIM_LIMIT = 10


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class _WorkerStore:
    """Minimal EvalStore over the canonical eval tables (worker-owned copy).

    Mirrors ``api.evals.service.PgEvalStore`` list/record/complete (same
    columns, same Score attribution shape) because services/ cannot import
    tollms.api — keep the two in sync when the tables evolve.
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    def list_items(self, dataset_id: str) -> list[dict[str, Any]]:
        rows = self._db.execute(text(
            "SELECT id, dataset_id, input_ref, expected, created_at "
            "FROM eval_items WHERE dataset_id = :ds ORDER BY created_at"),
            {"ds": dataset_id}).mappings().all()
        return [dict(r) for r in rows]

    def record_score(self, score: dict[str, Any]) -> None:
        from tollms.models.scores import Score

        trace_id = score.get("trace_id")
        prompt_log_id = _as_uuid(score.get("prompt_log_id"))
        if trace_id is None and prompt_log_id is None:
            return  # ref-less case: aggregate embed is the record
        run = self._db.execute(text(
            "SELECT r.dataset_id, d.owner_user_id, d.owner_org_id "
            "FROM eval_runs r JOIN eval_datasets d ON d.id = r.dataset_id "
            "WHERE r.id = :id"), {"id": score.get("run_id")}).mappings().first()
        if run is None:
            return
        today = _utcnow().date()
        self._db.add(Score(
            user_id=run["owner_user_id"], org_id=run["owner_org_id"],
            name="eval.case", subject_day=today, data_type="numeric",
            value_num=Decimal(str(score.get("score", 0.0))),
            trace_id=trace_id, prompt_log_id=prompt_log_id,
            experiment_id=str(score.get("run_id")), source="system",
            comment=str(score.get("item_id") or "")[:1024]))
        try:
            self._db.commit()
        except Exception:  # rewrite-UQ race: latest wins, never fail the run
            self._db.rollback()
            logger.debug("eval worker score rewrite collision ignored")

    def complete_run(self, run_id: str, status: str,
                     aggregate: dict[str, Any]) -> None:
        import json

        self._db.execute(text(
            "UPDATE eval_runs SET status = :st, aggregate = CAST(:agg AS JSONB),"
            " updated_at = now() WHERE id = :id"),
            {"st": status, "agg": json.dumps(aggregate, default=str),
             "id": run_id})
        self._db.commit()


def _as_uuid(value: Any) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except (ValueError, TypeError):
        return None


def default_execute_case(target_type: str, target_id: str,
                         item: dict[str, Any]) -> CaseOutcome:
    """Fail-closed default: no live backend is wired at this seam."""
    return CaseOutcome(
        error_code="NO_EXECUTOR",
        error=(f"no live executor wired for target_type {target_type!r}: "
               "inject execute_case (same seam tests use)"))


def reclaim_stalled(db: Session, *, now: datetime | None = None,
                    recovery_after_s: int = RECOVERY_AFTER_S,
                    max_attempts: int = MAX_ATTEMPTS) -> int:
    """Restart recovery: stale ``running`` -> ``queued`` (retry) or ``failed``.

    Idempotent: a second pass finds no stale rows and reclaims zero.
    """
    from datetime import timedelta

    moment = now or _utcnow()
    cutoff = moment - timedelta(seconds=max(1, recovery_after_s))
    stale = list(db.execute(text(
        "SELECT id, attempts FROM eval_runs "
        "WHERE status = 'running' AND updated_at < :cutoff"),
        {"cutoff": cutoff}).mappings().all())
    # Runs that somehow sit queued past the attempt cap (crashed between
    # claim-commit and execute) fail instead of clogging the claim query.
    exhausted = list(db.execute(text(
        "SELECT id FROM eval_runs "
        "WHERE status = 'queued' AND attempts >= :cap"),
        {"cap": max_attempts}).mappings().all())
    for row in stale:
        if int(row["attempts"] or 0) >= max_attempts:
            db.execute(text(
                "UPDATE eval_runs SET status = 'failed', "
                "last_error = 'worker restart recovery: attempts exhausted', "
                "updated_at = :now WHERE id = :id"),
                {"now": moment, "id": row["id"]})
        else:
            # No attempt bump here: the claim already counted this execution.
            db.execute(text(
                "UPDATE eval_runs SET status = 'queued', "
                "last_error = 'worker restart recovery', "
                "updated_at = :now WHERE id = :id"),
                {"now": moment, "id": row["id"]})
    for row in exhausted:
        db.execute(text(
            "UPDATE eval_runs SET status = 'failed', "
            "last_error = 'attempts exhausted', "
            "updated_at = :now WHERE id = :id"),
            {"now": moment, "id": row["id"]})
    if stale or exhausted:
        db.commit()
        logger.info("eval worker reclaimed %d stalled + %d exhausted runs",
                    len(stale), len(exhausted))
    return len(stale) + len(exhausted)


def claim_due_runs(db: Session, *, limit: int = WORKER_CLAIM_LIMIT,
                   max_attempts: int = MAX_ATTEMPTS,
                   now: datetime | None = None) -> list[dict[str, Any]]:
    """Atomically claim up to ``limit`` queued runs (queued -> running).

    Single UPDATE...RETURNING: concurrent passes never claim the same row.
    """
    moment = now or _utcnow()
    # Outer status/cap guard: concurrent passes serialize on the row lock
    # and re-check the guard on the new version (the IN-subselect alone
    # would re-fire on an already-claimed row). SKIP LOCKED keeps passes
    # from queueing behind each other.
    rows = db.execute(text(
        "UPDATE eval_runs SET status = 'running', attempts = attempts + 1, "
        "updated_at = :now WHERE id IN ("
        "  SELECT id FROM eval_runs WHERE status = 'queued' "
        "  AND attempts < :cap ORDER BY created_at LIMIT :n"
        "  FOR UPDATE SKIP LOCKED"
        ") AND status = 'queued' AND attempts < :cap "
        "RETURNING id, dataset_id, target_type, target_id, attempts"),
        {"now": moment, "cap": max_attempts, "n": max(1, limit)}).mappings().all()
    claimed = [dict(r) for r in rows]
    if claimed:
        db.commit()
        logger.info("eval worker claimed %d runs", len(claimed))
    return claimed


# --- confused-deputy guard ---------------------------------------------------
#
# The worker executes with ambient service privileges, so a queued run must
# never execute a target its owner scope cannot reach: without this, owner A
# could queue an eval over owner B's agent/model/KB and the worker would run
# it (classic confused deputy). Every claimed run is authorized here before
# any executor runs; denial fails the run loudly (no silent skip, no retry -
# authorization is deterministic) and the executor never fires.
#
# agent_version targets get the check_can_run-style grant check (owner,
# org-member visibility, direct/team runner grants); every other resolvable
# target gets an owner-or-visible same-scope check mirroring its feature
# service gate. Unresolvable targets fail closed (no execution on
# ambiguity). Raw SQL + table_exists guards: services/ never imports
# tollms.api, and missing tables (other owners not migrated yet) deny.


def _run_owner_scope(db: Session, run_id: str) -> tuple | None:
    """Run owner scope via its dataset (owner_user_id, owner_org_id)."""
    try:
        row = db.execute(text(
            "SELECT d.owner_user_id, d.owner_org_id FROM eval_runs r "
            "JOIN eval_datasets d ON d.id = r.dataset_id "
            "WHERE r.id = :id"), {"id": run_id}).mappings().first()
    except Exception:
        logger.warning("eval worker: owner scope lookup failed", exc_info=True)
        return None
    if row is None:
        return None
    return row["owner_user_id"], row["owner_org_id"]


def _same_scope(target: tuple, run_owner: tuple) -> bool:
    """Exact owner-scope equality (personal vs org never equal)."""
    tu, to = target
    ru, ro = run_owner
    norm = lambda v: str(v) if v is not None else None
    return norm(tu) == norm(ru) and norm(to) == norm(ro)


def _active_member(db: Session, org_id, user_id) -> bool:
    """ACTIVE org membership (org-visibility branch of the service gates)."""
    try:
        hit = db.execute(text(
            "SELECT 1 FROM memberships WHERE org_id = :org AND user_id = :user "
            "AND is_deleted = false AND state = 'ACTIVE' LIMIT 1"),
            {"org": org_id, "user": user_id}).first()
        return hit is not None
    except Exception:
        logger.warning("eval worker: membership lookup failed (fail-closed)",
                       exc_info=True)
        return False


def _owner_row(db: Session, table: str, row_id: str, user_col: str,
               org_col: str) -> tuple | None:
    """(owner_user_id, owner_org_id) for one row, or None when the table is
    absent / the id is not a UUID / the row is missing (fail-closed)."""
    from tollms.services.agents.attribution import table_exists

    if not table_exists(db, table):
        return None
    try:
        uid = UUID(str(row_id))
    except (ValueError, TypeError, AttributeError):
        return None
    try:
        row = db.execute(text(
            f"SELECT {user_col}, {org_col} FROM {table} WHERE id = :id"),
            {"id": uid}).mappings().first()
    except Exception:
        logger.warning("eval worker: %s lookup failed (fail-closed)", table,
                       exc_info=True)
        return None
    if row is None:
        return None
    return row[user_col], row[org_col]


def _agent_row(db: Session, agent_version_id: str) -> dict | None:
    """Agent row behind an ``agent_version`` target (version -> agent)."""
    from tollms.services.agents.attribution import table_exists

    if not table_exists(db, "agent_versions") or not table_exists(db, "agents"):
        return None
    try:
        vid = UUID(str(agent_version_id))
    except (ValueError, TypeError, AttributeError):
        return None
    try:
        row = db.execute(text(
            "SELECT a.id, a.owner_user_id, a.owner_org_id FROM agents a "
            "JOIN agent_versions v ON v.agent_id = a.id "
            "WHERE v.id = :vid AND a.is_deleted = false"),
            {"vid": vid}).mappings().first()
    except Exception:
        logger.warning("eval worker: agent lookup failed (fail-closed)",
                       exc_info=True)
        return None
    return dict(row) if row is not None else None


def _team_ids_of(db: Session, user_id) -> tuple:
    """Teams behind a personal caller (runner-grant team branch)."""
    try:
        rows = db.execute(text(
            "SELECT tm.team_id FROM team_memberships tm "
            "JOIN memberships m ON m.id = tm.membership_id "
            "WHERE m.user_id = :user AND m.is_deleted = false "
            "AND m.state = 'ACTIVE' AND tm.team_id IS NOT NULL"),
            {"user": user_id}).all()
        return tuple(r[0] for r in rows)
    except Exception:
        logger.warning("eval worker: team lookup failed (fail-closed)",
                       exc_info=True)
        return ()


def _agent_authorized(db: Session, agent: dict, run_owner: tuple) -> bool:
    """check_can_run-style grant check with the run owner as the caller."""
    from tollms.services.agents.attribution import has_runner_grant

    run_user, run_org = run_owner
    if run_user is not None:
        if agent.get("owner_user_id") is not None:
            if str(agent["owner_user_id"]) == str(run_user):
                return True
        elif agent.get("owner_org_id") is not None:
            if _active_member(db, agent["owner_org_id"], run_user):
                return True
        try:
            if has_runner_grant(db, agent["id"], run_user,
                                _team_ids_of(db, run_user)):
                return True
        except Exception:
            logger.warning("eval worker: grant check failed (fail-closed)",
                           exc_info=True)
        return False
    if run_org is not None:
        if (agent.get("owner_org_id") is not None
                and str(agent["owner_org_id"]) == str(run_org)):
            return True
        if (agent.get("owner_user_id") is not None
                and _active_member(db, run_org, agent["owner_user_id"])):
            return True
        try:
            rows = db.execute(text(
                "SELECT grantee_user_id, grantee_team_id FROM agent_grants "
                "WHERE agent_id = :agent AND role = 'runner'"),
                {"agent": agent["id"]}).mappings().all()
        except Exception:
            logger.warning("eval worker: grant lookup failed (fail-closed)",
                           exc_info=True)
            return False
        for grant in rows:
            gu, gt = grant["grantee_user_id"], grant["grantee_team_id"]
            if gu is not None and _active_member(db, run_org, gu):
                return True
            if gt is not None:
                try:
                    hit = db.execute(text(
                        "SELECT 1 FROM team_memberships tm "
                        "JOIN memberships m ON m.id = tm.membership_id "
                        "WHERE tm.team_id = :team AND m.org_id = :org "
                        "AND m.is_deleted = false AND m.state = 'ACTIVE' "
                        "LIMIT 1"),
                        {"team": gt, "org": run_org}).first()
                    if hit is not None:
                        return True
                except Exception:
                    continue
        return False
    return False


def _visible_authorized(db: Session, target: tuple, run_owner: tuple,
                        platform_visible: bool = False) -> bool:
    """Owner-or-visible check: platform/system rows are shared, owned rows
    require the exact same scope (mirrors the feature read gates)."""
    tu, to = target
    if tu is None and to is None:
        return platform_visible
    return _same_scope(target, run_owner)


def _prompt_template_owner(db: Session, version_id: str) -> tuple | None:
    """Owner scope of the template behind a prompt_version target."""
    from tollms.services.agents.attribution import table_exists

    if not table_exists(db, "prompt_versions") or not table_exists(
            db, "prompt_templates"):
        return None
    try:
        vid = UUID(str(version_id))
    except (ValueError, TypeError, AttributeError):
        return None
    try:
        row = db.execute(text(
            "SELECT t.owner_user_id, t.owner_org_id FROM prompt_templates t "
            "JOIN prompt_versions v ON v.template_id = t.id "
            "WHERE v.id = :vid AND t.is_deleted = false"),
            {"vid": vid}).mappings().first()
    except Exception:
        logger.warning("eval worker: prompt lookup failed (fail-closed)",
                       exc_info=True)
        return None
    if row is None:
        return None
    return row["owner_user_id"], row["owner_org_id"]


def _embedding_model_owner(db: Session, target_id: str) -> tuple | None:
    """Owner scope of an embedding model (id UUID or model_key string)."""
    from tollms.services.agents.attribution import table_exists

    if not table_exists(db, "embedding_models"):
        return None
    try:
        try:
            filt, params = ("id = :v", {"v": UUID(str(target_id))})
        except (ValueError, TypeError, AttributeError):
            filt, params = ("model_key = :v", {"v": str(target_id)})
        row = db.execute(text(
            "SELECT owner_user_id, owner_org_id FROM embedding_models "
            f"WHERE {filt}"), params).mappings().first()
    except Exception:
        logger.warning("eval worker: embedding model lookup failed",
                       exc_info=True)
        return None
    if row is None:
        return None
    return row["owner_user_id"], row["owner_org_id"]


def authorize_target(db: Session, *, target_type: str, target_id: str,
                     owner_user_id=None, owner_org_id=None) -> bool:
    """Confused-deputy gate: may the run owner scope execute this target?

    Fail-closed False on any ambiguity (unresolvable id, missing table,
    unknown target type). Pure predicate - the worker fails denied runs.
    """
    run_owner = (owner_user_id, owner_org_id)
    try:
        if target_type == "agent_version":
            agent = _agent_row(db, target_id)
            if agent is None:
                return False
            return _agent_authorized(db, agent, run_owner)
        if target_type == "prompt_version":
            tmpl = _prompt_template_owner(db, target_id)
            if tmpl is None:
                return False
            return _same_scope(tmpl, run_owner)
        if target_type in ("retrieval_config", "retrieval_quality"):
            kb = _owner_row(db, "knowledge_bases", target_id,
                            "owner_user_id", "owner_org_id")
            if kb is None:
                return False
            return _same_scope(kb, run_owner)
        if target_type == "tool_execution":
            tool = _owner_row(db, "tools", target_id,
                              "owner_user_id", "owner_org_id")
            if tool is None:
                return False
            return _same_scope(tool, run_owner)
        if target_type == "embedding_quality":
            model = _embedding_model_owner(db, target_id)
            if model is None:
                return False
            return _visible_authorized(db, model, run_owner,
                                       platform_visible=True)
        if target_type == "guardrail":
            policy = _owner_row(db, "guardrail_policies", target_id,
                                "user_id", "org_id")
            if policy is None:
                return False
            return _visible_authorized(db, policy, run_owner,
                                       platform_visible=True)
        # model_behavior / ocr_quality: no resolvable owner scope in the
        # backend registry - fail closed rather than guess.
        return False
    except Exception:
        logger.warning("eval worker: authorization failed (fail-closed)",
                       exc_info=True)
        return False


def _deny(db: Session, run_id: str, *, now: datetime) -> None:
    """Fail a deputy-denied run loudly (deterministic - no retry)."""
    db.execute(text(
        "UPDATE eval_runs SET status = 'failed', "
        "last_error = 'target not authorized for run owner scope', "
        "updated_at = :now WHERE id = :id"),
        {"now": now, "id": run_id})
    db.commit()




def _park(db: Session, run_id: str, *, attempts: int,
          max_attempts: int, error: str, now: datetime) -> str:
    """Whole-run blowup: retry below the cap, fail at it. Returns status."""
    status = "failed" if attempts >= max_attempts else "queued"
    db.execute(text(
        "UPDATE eval_runs SET status = :st, last_error = :err, "
        "updated_at = :now WHERE id = :id"),
        {"st": status, "err": error[:2000], "now": now, "id": run_id})
    db.commit()
    return status


def run_worker_pass(db: Session, *, execute_case=None,
                    limit: int = WORKER_CLAIM_LIMIT,
                    store: EvalStore | None = None,
                    max_attempts: int = MAX_ATTEMPTS) -> dict[str, int]:
    """One durable pass: reclaim, claim, execute, land. Returns counters."""
    report: dict[str, int] = {"reclaimed": 0, "claimed": 0, "succeeded": 0,
                              "failed": 0, "partial": 0, "requeued": 0}
    report["reclaimed"] = reclaim_stalled(db, max_attempts=max_attempts)
    claimed = claim_due_runs(db, limit=limit, max_attempts=max_attempts)
    report["claimed"] = len(claimed)
    if not claimed:
        return report
    st = store or _WorkerStore(db)
    run = execute_case or default_execute_case
    for header in claimed:
        run_id = str(header["id"])
        try:
            from tollms.services.evals.metrics import TARGET_TYPES

            if header["target_type"] not in TARGET_TYPES:
                raise ValueError(
                    f"unknown target_type {header['target_type']!r}")
            # Confused-deputy gate: the run owner scope must reach the
            # target. Denied runs fail loudly here - the executor never fires.
            scope = _run_owner_scope(db, run_id)
            if scope is None or not authorize_target(
                    db, target_type=header["target_type"],
                    target_id=header["target_id"],
                    owner_user_id=scope[0], owner_org_id=scope[1]):
                _deny(db, run_id, now=_utcnow())
                report["failed"] += 1
                continue
            summary = run_eval(
                st, run, run_id=run_id,
                dataset_id=str(header["dataset_id"]),
                target_type=header["target_type"],
                target_id=header["target_id"])
            status, aggregate = embed_summary(summary)
            st.complete_run(run_id, status, aggregate)
            report[status] += 1
        except Exception as exc:  # whole-run blowup: retry or fail, never 500
            db.rollback()
            logger.warning("eval worker run failed: %s", exc)
            # Refresh attempts post-claim: the claim already bumped it.
            attempts = int(db.execute(text(
                "SELECT attempts FROM eval_runs WHERE id = :id"),
                {"id": header["id"]}).scalar() or 0)
            parked = _park(db, run_id, attempts=attempts,
                           max_attempts=max_attempts,
                           error=f"{type(exc).__name__}: {exc}",
                           now=_utcnow())
            report["requeued" if parked == "queued" else "failed"] += 1
    return report
