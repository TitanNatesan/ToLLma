"""Eval feature service (6.4–6.6). Orchestrates engines + PG persistence.

PG access for the sibling-owned tables (``eval_datasets``, ``eval_items``,
``eval_runs``) is raw ``text()`` SQL against the ERD canonical columns, so
no model import is needed until the tables owner lands the ORM classes —
swap ``PgEvalStore`` for the ORM CRUD then without touching routers or
engines. Per-case scores ALSO sink to EXISTS ``Score`` (``experiment_id``
= run id) when the executor supplies trace/prompt-log refs, preserving the
contract's drill-down path; the run aggregate always embeds the case list
so ref-less runs still read back via ``results``.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from tollms.api.evals.schemas import (
    DatasetCreate,
    EvalItemCreate,
    RunCreate,
)
from tollms.core.exceptions import NotFoundError, ValidationError
from tollms.services.evals.store import PgEvalStore as _SharedPgEvalStore

MAX_BULK_ITEMS = 500


def check_target(target_type: str, target_id: str) -> None:
    from tollms.services.evals import executor as eval_executor

    if target_type not in eval_executor.SUPPORTED_TARGET_TYPES:
        raise ValidationError(
            f"unsupported target_type {target_type!r}: no real executor")
    if not target_id.strip():
        raise ValidationError("target_id is required")


def _parse_model_id(
    db: Session | None, raw: str | None, owner_user_id: uuid.UUID | None,
    owner_org_id: uuid.UUID | None,
) -> uuid.UUID | None:
    if raw is None or not str(raw).strip():
        return None
    text = str(raw).strip()
    try:
        model_uuid = uuid.UUID(text)
    except (ValueError, TypeError):
        model_uuid = None
    if db is None:
        if model_uuid is None:
            raise ValidationError("model_id must be a model UUID") from None
        return model_uuid
    from tollms.services.agents import runtime as agent_runtime

    if model_uuid is not None:
        found = agent_runtime.resolve_model_row(
            db, model_uuid, owner_user_id=owner_user_id,
            owner_org_id=owner_org_id)
        if found is None:
            raise ValidationError("model_id is not available in this scope")
        return model_uuid
    found = agent_runtime.resolve_model_identifier(
        db, text, owner_user_id=owner_user_id, owner_org_id=owner_org_id)
    if found is None:
        raise ValidationError("model_id must resolve to a registered model in scope")
    return found[1].id


def check_membership_default(db: Session, caller_id: uuid.UUID,
                             org_id: uuid.UUID) -> None:
    """Org gate: ACTIVE membership; strangers get the 404 oracle."""
    from tollms.api.orgs.common.guards import _member_org

    _member_org(db, org_id, caller_id)


class PgEvalStore(_SharedPgEvalStore):
    """Raw-SQL store over the canonical eval tables (ERD §§27–29).

    Assumed columns (integration contract for the tables owner):
    eval_datasets(id, owner_user_id, owner_org_id, name,
      is_deleted, deleted_at, deleted_by, created_at, updated_at);
    eval_items(id, dataset_id, input_ref, expected JSONB, created_at, updated_at);
    eval_runs(id, dataset_id, target_type, target_id, status,
      aggregate JSONB, created_at, updated_at).
    """

    # -- datasets --

    def create_dataset(self, owner_user_id: uuid.UUID | None,
                       owner_org_id: uuid.UUID | None, name: str) -> dict:
        row = self._db.execute(text(
            "INSERT INTO eval_datasets "
            "(id, owner_user_id, owner_org_id, name, is_deleted, "
            " created_at, updated_at) "
            "VALUES (:id, :uid, :oid, :name, false, now(), now()) "
            "RETURNING id, name, owner_user_id, owner_org_id, "
            "          created_at, updated_at"),
            {"id": uuid.uuid4(), "uid": owner_user_id, "oid": owner_org_id,
             "name": name}).mappings().one()
        self._db.commit()
        return {**row, "item_count": 0}

    def get_dataset(self, dataset_id: uuid.UUID,
                    owner_user_id: uuid.UUID | None,
                    owner_org_id: uuid.UUID | None) -> dict | None:
        row = self._db.execute(text(
            "SELECT d.id, d.name, d.owner_user_id, d.owner_org_id, "
            "       d.created_at, d.updated_at, "
            "       (SELECT count(*) FROM eval_items i "
            "         WHERE i.dataset_id = d.id) AS item_count "
            "FROM eval_datasets d "
            "WHERE d.id = :id AND d.is_deleted = false "
            "  AND d.owner_user_id IS NOT DISTINCT FROM :uid "
            "  AND d.owner_org_id IS NOT DISTINCT FROM :oid"),
            {"id": dataset_id, "uid": owner_user_id,
             "oid": owner_org_id}).mappings().first()
        return dict(row) if row else None

    def list_datasets(self, owner_user_id: uuid.UUID | None,
                      owner_org_id: uuid.UUID | None,
                      limit: int) -> list[dict]:
        rows = self._db.execute(text(
            "SELECT d.id, d.name, d.owner_user_id, d.owner_org_id, "
            "       d.created_at, d.updated_at, "
            "       (SELECT count(*) FROM eval_items i "
            "         WHERE i.dataset_id = d.id) AS item_count "
            "FROM eval_datasets d "
            "WHERE d.is_deleted = false "
            "  AND d.owner_user_id IS NOT DISTINCT FROM :uid "
            "  AND d.owner_org_id IS NOT DISTINCT FROM :oid "
            "ORDER BY d.created_at DESC LIMIT :limit"),
            {"uid": owner_user_id, "oid": owner_org_id,
             "limit": limit}).mappings().all()
        return [dict(r) for r in rows]

    # -- items (append-only: no UPDATE/DELETE routes, history via runs) --

    def create_items(self, dataset_id: uuid.UUID,
                     items: list[dict]) -> list[dict]:
        out = []
        for item in items:
            row = self._db.execute(text(
                "INSERT INTO eval_items (id, dataset_id, input_ref, expected, "
                " created_at, updated_at) "
                "VALUES (:id, :ds, :ref, CAST(:exp AS JSONB), now(), now()) "
                "RETURNING id, dataset_id, input_ref, expected, created_at"),
                {"id": uuid.uuid4(), "ds": dataset_id,
                 "ref": item["input_ref"], "exp": _json(item["expected"])}) \
                .mappings().one()
            out.append(dict(row))
        self._db.commit()
        return out

    # -- runs (append-only log; update path is status completion only) --

    def create_run(self, dataset_id: uuid.UUID, target_type: str,
                   target_id: str, model_id: uuid.UUID | None = None) -> dict:
        row = self._db.execute(text(
            "INSERT INTO eval_runs (id, dataset_id, target_type, target_id, "
            " model_id, status, attempts, last_error, created_at, updated_at) "
            "VALUES (:id, :ds, :tt, :tid, :mid, 'queued', 0, NULL, now(), now()) "
            "RETURNING id, dataset_id, target_type, target_id, model_id, status, "
            "          aggregate, attempts, last_error, finished_at, "
            "          created_at, updated_at"),
            {"id": uuid.uuid4(), "ds": dataset_id, "tt": target_type,
             "tid": target_id, "mid": model_id}).mappings().one()
        self._db.commit()
        return dict(row)

    def get_run(self, run_id: uuid.UUID, dataset_id: uuid.UUID | None = None,
                owner_user_id: uuid.UUID | None = None,
                owner_org_id: uuid.UUID | None = None,
                allow_unscoped: bool = False) -> dict | None:
        if ((owner_user_id is None and owner_org_id is None)
                and not allow_unscoped):
            raise ValidationError(
                "unscoped eval run lookup requires allow_unscoped=True")
        filt = ("AND r.dataset_id = :ds" if dataset_id is not None else "")
        scope = ("AND (d.owner_user_id = :uid OR d.owner_org_id = :oid)"
                 if owner_user_id is not None or owner_org_id is not None
                 else "")
        row = self._db.execute(text(
            "SELECT r.id, r.dataset_id, r.target_type, r.target_id, "
            "       r.model_id, r.status, r.aggregate, r.finished_at, "
            "       r.created_at, r.updated_at "
            "FROM eval_runs r JOIN eval_datasets d ON d.id = r.dataset_id "
            f"WHERE r.id = :id {filt} {scope}"),
            {"id": run_id, "ds": dataset_id, "uid": owner_user_id,
             "oid": owner_org_id}).mappings().first()
        return dict(row) if row else None

    def list_runs(self, dataset_id: uuid.UUID, limit: int) -> list[dict]:
        rows = self._db.execute(text(
            "SELECT id, dataset_id, target_type, target_id, model_id, status, "
            "       aggregate, finished_at, created_at, updated_at "
            "FROM eval_runs WHERE dataset_id = :ds "
            "ORDER BY created_at DESC LIMIT :limit"),
            {"ds": dataset_id, "limit": limit}).mappings().all()
        return [dict(r) for r in rows]

def _json(value: Any) -> str:
    import json

    return json.dumps(value, default=str)


def _scope(db: Session, caller_id: uuid.UUID, org_id: uuid.UUID | None,
           membership=None, *, write: bool = False
           ) -> tuple[uuid.UUID | None, uuid.UUID | None]:
    if org_id is None:
        return caller_id, None
    if membership is not None:
        membership(caller_id, org_id)
    else:
        check_membership_default(db, caller_id, org_id)
    if write and db is not None:
        from tollms.services.orgs.membership import require_org_root

        require_org_root(db, org_id, caller_id,
                         not_found="organization not found")
    return None, org_id


def _audit_org(db: Session | None, org_id: uuid.UUID | None,
               actor_user_id: uuid.UUID, action: str, **target) -> None:
    if db is None or org_id is None:
        return
    from tollms.services.orgs.audit import audit as _audit

    _audit(db, org_id, actor_user_id, action, **target)
    db.commit()


def _not_found() -> NotFoundError:
    return NotFoundError("eval not found")  # 404 oracle, never 403


def create_dataset(db: Session, caller_id: uuid.UUID, data: DatasetCreate,
                   *, store: PgEvalStore | None = None,
                   membership=None) -> dict:
    uid, oid = _scope(db, caller_id, data.owner_org_id, membership, write=True)
    row = (store or PgEvalStore(db)).create_dataset(uid, oid, data.name.strip())
    _audit_org(db, oid, caller_id, "eval.dataset_created",
               dataset_id=str(row["id"]), name=data.name.strip())
    return row


def get_dataset(db: Session, caller_id: uuid.UUID, dataset_id: uuid.UUID,
                org_id: uuid.UUID | None = None, *,
                store: PgEvalStore | None = None, membership=None) -> dict:
    uid, oid = _scope(db, caller_id, org_id, membership)
    row = (store or PgEvalStore(db)).get_dataset(dataset_id, uid, oid)
    if row is None:
        raise _not_found()
    return row


def list_datasets(db: Session, caller_id: uuid.UUID,
                  org_id: uuid.UUID | None = None, limit: int = 50, *,
                  store: PgEvalStore | None = None, membership=None) -> list[dict]:
    uid, oid = _scope(db, caller_id, org_id, membership)
    return (store or PgEvalStore(db)).list_datasets(uid, oid, limit)


def add_items(db: Session, caller_id: uuid.UUID, dataset_id: uuid.UUID,
              items: list[EvalItemCreate],
              org_id: uuid.UUID | None = None, *,
              store: PgEvalStore | None = None, membership=None) -> list[dict]:
    if len(items) > MAX_BULK_ITEMS:
        raise ValidationError(f"at most {MAX_BULK_ITEMS} items per request")
    uid, oid = _scope(db, caller_id, org_id, membership, write=True)
    st = store or PgEvalStore(db)
    if st.get_dataset(dataset_id, uid, oid) is None:
        raise _not_found()
    rows = st.create_items(dataset_id, [i.model_dump() for i in items])
    _audit_org(db, oid, caller_id, "eval.items_added",
               dataset_id=str(dataset_id), count=len(rows))
    return rows


def list_items(db: Session, caller_id: uuid.UUID, dataset_id: uuid.UUID,
               org_id: uuid.UUID | None = None, *,
               store: PgEvalStore | None = None, membership=None) -> list[dict]:
    uid, oid = _scope(db, caller_id, org_id, membership)
    st = store or PgEvalStore(db)
    if st.get_dataset(dataset_id, uid, oid) is None:
        raise _not_found()
    return st.list_items(str(dataset_id))


def start_run(db: Session, caller_id: uuid.UUID, dataset_id: uuid.UUID,
              data: RunCreate, org_id: uuid.UUID | None = None, *,
              store: PgEvalStore | None = None, membership=None,
              execute_case=None) -> dict:
    """Create the run row (``queued``), then execute inline when an executor
    is supplied (tests / future worker); without one the row stays queued
    for the async worker — 202 either way, status tells the truth."""
    check_target(data.target_type, data.target_id)
    uid, oid = _scope(db, caller_id, org_id, membership, write=True)
    model_uuid = _parse_model_id(db, data.model_id, uid, oid)
    st = store or PgEvalStore(db)
    if st.get_dataset(dataset_id, uid, oid) is None:
        raise _not_found()
    try:
        try:
            run = st.create_run(
                dataset_id, data.target_type, data.target_id,
                model_id=model_uuid)
        except TypeError:
            try:
                run = st.create_run(
                    dataset_id, data.target_type, data.target_id, model_uuid)
            except TypeError:
                run = st.create_run(
                    dataset_id, data.target_type, data.target_id)
    except Exception as exc:  # CHECK-level guard: unknown target_type or
        # status fails here — 422 with an actionable message, never a 500.
        from sqlalchemy.exc import IntegrityError

        if isinstance(exc, IntegrityError):
            db.rollback()
            raise ValidationError(
                "target_type not enabled in this deployment "
                "(database CHECK rejected the value)") from exc
        raise
    if execute_case is None:
        _audit_org(db, oid, caller_id, "eval.run_started",
                   run_id=str(run["id"]), dataset_id=str(dataset_id),
                   target_type=data.target_type)
        return run  # worker path: stays queued
    from tollms.services.evals.runner import embed_summary, run_eval

    summary = run_eval(st, execute_case, run_id=str(run["id"]),
                       dataset_id=str(dataset_id),
                       target_type=data.target_type, target_id=data.target_id)
    # Run status vs case results are different levels: the engine's
    # terminal status (succeeded | failed | partial) persists verbatim —
    # ck_eval_runs_status carries all three plus queued/running.
    persisted, aggregate = embed_summary(summary)
    st.complete_run(str(run["id"]), persisted, aggregate)
    _audit_org(db, oid, caller_id, "eval.run_started",
               run_id=str(run["id"]), dataset_id=str(dataset_id),
               target_type=data.target_type)
    return st.get_run(run["id"], allow_unscoped=True) or run


def get_run(db: Session, caller_id: uuid.UUID, run_id: uuid.UUID,
            org_id: uuid.UUID | None = None, *,
            store: PgEvalStore | None = None, membership=None) -> dict:
    uid, oid = _scope(db, caller_id, org_id, membership)
    st = store or PgEvalStore(db)
    row = st.get_run(run_id, owner_user_id=uid, owner_org_id=oid)
    if row is None:
        raise _not_found()
    return row


def list_runs(db: Session, caller_id: uuid.UUID, dataset_id: uuid.UUID,
              org_id: uuid.UUID | None = None, limit: int = 50, *,
              store: PgEvalStore | None = None, membership=None) -> list[dict]:
    uid, oid = _scope(db, caller_id, org_id, membership)
    st = store or PgEvalStore(db)
    if st.get_dataset(dataset_id, uid, oid) is None:
        raise _not_found()
    return st.list_runs(dataset_id, limit)


def get_results(db: Session, caller_id: uuid.UUID, run_id: uuid.UUID,
                org_id: uuid.UUID | None = None, *,
                store: PgEvalStore | None = None, membership=None) -> dict:
    row = get_run(db, caller_id, run_id, org_id, store=store,
                  membership=membership)
    agg = row.get("aggregate") or {}
    return {"run_id": row["id"], "items": agg.get("cases", []),
            "aggregate": {k: v for k, v in agg.items() if k != "cases"}}


def compare_runs(db: Session, caller_id: uuid.UUID, base_id: uuid.UUID,
                 candidate_id: uuid.UUID, org_id: uuid.UUID | None = None,
                 *, store: PgEvalStore | None = None,
                 membership=None) -> dict:
    from tollms.services.evals.analysis import compare_runs as _compare

    base = get_run(db, caller_id, base_id, org_id, store=store,
                   membership=membership)
    cand = get_run(db, caller_id, candidate_id, org_id, store=store,
                   membership=membership)
    out = _compare(base.get("aggregate") or {}, cand.get("aggregate") or {},
                   (base.get("aggregate") or {}).get("cases"),
                   (cand.get("aggregate") or {}).get("cases"))
    return {"base_run_id": base["id"], "candidate_run_id": cand["id"], **out}


def analyze_failures(db: Session, caller_id: uuid.UUID, run_id: uuid.UUID,
                     org_id: uuid.UUID | None = None, *,
                     store: PgEvalStore | None = None,
                     membership=None) -> dict:
    from tollms.services.evals.analysis import attribute_failures

    row = get_run(db, caller_id, run_id, org_id, store=store,
                  membership=membership)
    cases = (row.get("aggregate") or {}).get("cases", [])
    out = attribute_failures([c for c in cases if not c.get("passed", True)]
                             or [c for c in cases if c.get("error_code")])
    return {"run_id": row["id"], **out}
