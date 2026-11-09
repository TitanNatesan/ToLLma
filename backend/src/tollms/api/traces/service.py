"""Trace inspector feature service (6.7). Read-only: list + detail.

PG reads for the sibling-owned tables (``traces``, ``spans``) are raw
``text()`` SQL against the ERD canonical columns — no model import needed
until the tables owner lands the ORM classes. Bodies never leave PG here:
rows carry timing/cost/error refs only, and bodies stay in PromptLog.
"""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

from tollms.core.exceptions import NotFoundError, ValidationError

STATUSES = ("running", "succeeded", "failed")
ROOT_KINDS = ("chat", "agent_run", "tool_invoke", "retrieval")


class PgTraceStore:
    """Raw-SQL reads over the canonical trace tables (ERD §§25–26).

    Assumed columns (integration contract for the tables owner):
    traces(trace_id PK, scope_type, scope_id, root_kind, status,
      started_at, finished_at, created_at);
    spans(id, span_id UQ, trace_id FK, parent_span_id, kind, latency_ms,
      tokens JSONB, cost_usd, error_code, started_at, finished_at).
    """

    def __init__(self, db: Session) -> None:
        self._db = db

    def list_traces(self, scope_type: str, scope_id: uuid.UUID,
                    status: str | None, limit: int) -> list[dict]:
        filt = "AND status = :status" if status else ""
        rows = self._db.execute(text(
            "SELECT trace_id, scope_type, scope_id, root_kind, status, "
            "       started_at, finished_at "
            "FROM traces WHERE scope_type = :st AND scope_id = :sid "
            f"{filt} ORDER BY started_at DESC LIMIT :limit"),
            {"st": scope_type, "sid": scope_id, "status": status,
             "limit": limit}).mappings().all()
        return [dict(r) for r in rows]

    def fetch_trace(self, scope_type: str, scope_id: uuid.UUID,
                    trace_id: str) -> dict | None:
        row = self._db.execute(text(
            "SELECT trace_id, scope_type, scope_id, root_kind, status, "
            "       started_at, finished_at "
            "FROM traces WHERE trace_id = :tid AND scope_type = :st "
            "  AND scope_id = :sid"),
            {"tid": trace_id, "st": scope_type,
             "sid": scope_id}).mappings().first()
        return dict(row) if row else None

    def fetch_spans(self, scope_type: str, scope_id: uuid.UUID,
                    trace_id: str) -> list[dict]:
        # Scope JOIN predicate: spans are readable only through their
        # trace's scope (a forged trace_id in another scope yields none).
        rows = self._db.execute(text(
            "SELECT s.span_id, s.trace_id, s.parent_span_id, s.kind, "
            "       s.latency_ms, s.tokens, s.cost_usd, s.error_code, "
            "       s.started_at, s.finished_at "
            "FROM spans s JOIN traces t ON t.trace_id = s.trace_id "
            "WHERE s.trace_id = :tid AND t.scope_type = :st "
            "  AND t.scope_id = :sid ORDER BY s.started_at"),
            {"tid": trace_id, "st": scope_type, "sid": scope_id}).mappings().all()
        return [dict(r) for r in rows]


def _scope(scope_type: str, scope_id: uuid.UUID) -> None:
    if scope_type not in ("user", "org", "agent"):
        raise ValidationError(f"bad scope_type {scope_type!r}")


def _check_membership(db: Session, caller_id: uuid.UUID, scope_type: str,
                      scope_id: uuid.UUID, membership=None,
                      team_ids: tuple = ()) -> None:
    if scope_type == "org":
        if membership is not None:
            membership(caller_id, scope_id)
        else:
            from tollms.api.orgs.common.guards import _member_org

            _member_org(db, scope_id, caller_id)
    elif scope_type == "agent":
        # Agent scope: owner scope or runner grant (same oracle as runs).
        # Strangers — including other orgs' members — get the 404 oracle.
        from tollms.api.agent_runs.service import get_agent
        from tollms.services.agents.attribution import check_can_run

        agent = get_agent(db, scope_id)
        if agent is None:
            raise NotFoundError("trace not found")
        check_can_run(db, agent, caller_id, team_ids)
    elif scope_id != caller_id:
        raise NotFoundError("trace not found")  # personal scope: self only


def list_traces(db: Session, caller_id: uuid.UUID, scope_type: str,
                scope_id: uuid.UUID, status: str | None = None,
                limit: int = 50, *, store: PgTraceStore | None = None,
                membership=None, team_ids: tuple = ()) -> list[dict]:
    _scope(scope_type, scope_id)
    if status is not None and status not in STATUSES:
        raise ValidationError(f"bad status {status!r}")
    _check_membership(db, caller_id, scope_type, scope_id, membership,
                       team_ids)
    return (store or PgTraceStore(db)).list_traces(
        scope_type, scope_id, status, limit)


def get_trace(db: Session, caller_id: uuid.UUID, scope_type: str,
              scope_id: uuid.UUID, trace_id: str, *,
              store: PgTraceStore | None = None, membership=None,
              team_ids: tuple = ()) -> dict:
    from tollms.services.tracing.inspector import get_trace as _assemble

    _scope(scope_type, scope_id)
    _check_membership(db, caller_id, scope_type, scope_id, membership,
                       team_ids)
    st = store or PgTraceStore(db)
    detail = _assemble(
        lambda tid: st.fetch_trace(scope_type, scope_id, tid),
        lambda tid: st.fetch_spans(scope_type, scope_id, tid),
        trace_id[:128])
    if detail is None:
        raise NotFoundError("trace not found")  # 404 oracle
    return detail
