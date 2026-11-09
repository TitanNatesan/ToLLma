"""Trace inspector endpoints only. No business logic. Read-only."""

import uuid

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from tollms.api.agent_runs import service as runs_service
from tollms.api.traces import service
from tollms.api.traces.schemas import SpanNode, TraceDetail, TraceList, TraceRead
from tollms.core.deps import get_db
from tollms.core.security import require_active_user
from tollms.models.user import User

router = APIRouter(prefix="/api/v1/traces", tags=["traces"])


def _read(row: dict) -> TraceRead:
    return TraceRead(trace_id=row["trace_id"], scope_type=row["scope_type"],
                     scope_id=str(row["scope_id"]), root_kind=row["root_kind"],
                     status=row["status"],
                     started_at=row.get("started_at"),
                     finished_at=row.get("finished_at"))


@router.get("", response_model=TraceList)
def list_traces(
    scope_type: str = Query(pattern="^(user|org|agent)$"),
    scope_id: uuid.UUID | None = None,
    status: str | None = Query(default=None, pattern="^(running|succeeded|failed)$"),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> TraceList:
    rows = service.list_traces(db, user.id, scope_type, scope_id or user.id,
                               status=status, limit=limit,
                               team_ids=runs_service.caller_team_ids(db, user.id))
    return TraceList(items=[_read(r) for r in rows])


@router.get("/{trace_id}", response_model=TraceDetail)
def get_trace(
    trace_id: str,
    scope_type: str = Query(pattern="^(user|org|agent)$"),
    scope_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(require_active_user),
) -> TraceDetail:
    detail = service.get_trace(db, user.id, scope_type, scope_id or user.id,
                               trace_id,
                               team_ids=runs_service.caller_team_ids(db, user.id))
    return TraceDetail(trace=_read(detail["trace"]),
                       spans=[SpanNode(**n) for n in detail["spans"]],
                       span_count=detail["span_count"])
