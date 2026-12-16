"""Agent-run routes: session test-invoke + inspector + public invoke.

Router only: auth deps, request/response shapes, SSE framing. All business
logic lives in the feature service, engines in ``services.agents``.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from tollms.api.agent_runs import service
from tollms.api import rate_limits
from tollms.api.agent_runs.schemas import (
    ApprovalDecisionIn,
    ApprovalOut,
    InvokeIn,
    RunOut,
    StepOut,
    TestInvokeIn,
)
from tollms.core.deps import get_db
from tollms.core.security import require_active_user
from tollms.models.user import User
from tollms.services.gateway.auth import api_key_required

router = APIRouter(tags=["agent-runs"])

DbSession = Annotated[Session, Depends(get_db)]
SessionUser = Annotated[User, Depends(require_active_user)]

_SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


def _run_out(run: dict, replayed: bool = False) -> RunOut:
    return RunOut(**{**run, "replayed": replayed})


@router.post("/api/v1/agent-runs/test", response_model=RunOut, status_code=202,
             summary="Test-invoke an agent (session)")
def test_invoke(
    data: TestInvokeIn,
    db: DbSession,
    user: SessionUser,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    _: None = Depends(rate_limits.high_risk("agent-runs:test-invoke")),
) -> RunOut:
    run, replayed = service.test_invoke(
        db, agent_id=data.agent_id, user_id=user.id,
        team_ids=service.caller_team_ids(db, user.id),
        input_text=data.input, conversation_id=data.conversation_id,
        idempotency_key=data.idempotency_key or idempotency_key,
        version_no=data.version_no,
    )
    return _run_out(run, replayed)


@router.post("/v1/agents/{agent_id}/invoke", response_model=RunOut,
             status_code=202, summary="Invoke an agent (API key)")
def public_invoke(
    agent_id: uuid.UUID,
    data: InvokeIn,
    request: Request,
    db: DbSession,
    ctx=Depends(api_key_required),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> RunOut:
    del request
    run, replayed = service.public_invoke(
        db, agent_id=agent_id, ctx=ctx, input_text=data.input,
        conversation_id=data.conversation_id,
        idempotency_key=data.idempotency_key or idempotency_key,
    )
    return _run_out(run, replayed)


@router.get("/api/v1/agent-runs/{run_id}", response_model=RunOut,
            summary="Read a run")
def read_run(run_id: uuid.UUID, db: DbSession, user: SessionUser) -> RunOut:
    return _run_out(service.get_run_or_404(
        db, run_id, user.id, service.caller_team_ids(db, user.id)))


@router.get("/api/v1/agent-runs/{run_id}/steps", response_model=list[StepOut],
            summary="Read the step ledger")
def read_steps(run_id: uuid.UUID, db: DbSession, user: SessionUser) -> list[StepOut]:
    _, steps = service.list_steps_or_404(
        db, run_id, user.id, service.caller_team_ids(db, user.id))
    return [StepOut(**step) for step in steps]


@router.get("/api/v1/agent-runs/{run_id}/events",
            summary="Stream run events (SSE)")
def read_events(run_id: uuid.UUID, db: DbSession, user: SessionUser) -> StreamingResponse:
    teams = service.caller_team_ids(db, user.id)
    run = service.get_run_or_404(db, run_id, user.id, teams)

    def _frames():
        # Bounded poll (~30 x 0.2s): each pass emits newly finished steps and
        # pending approvals; a terminal status ends with run.finished and
        # awaiting_approval parks with run.parked. Exhausting the bound
        # emits an interrupted frame and ends the stream — the polls are
        # read-only, so the run itself is unaffected.
        seen_steps = 0
        for _ in range(30):
            current = service.get_run_or_404(db, run_id, user.id, teams)
            _, steps = service.list_steps_or_404(db, run_id, user.id, teams)
            for step in steps[seen_steps:]:
                yield _sse("step.finished", {"seq": step["seq"],
                                             "kind": step["kind"],
                                             "status": step["status"]})
            seen_steps = len(steps)
            for approval in service.pending_for_run(db, run_id):
                yield _sse("approval.requested", {"approval_id": str(approval["id"]),
                                                  "status": approval["status"]})
            if current["status"] in ("cancelled", "succeeded", "failed"):
                yield _sse("run.finished", {"status": current["status"],
                                            "error_code": current.get("error_code"),
                                            "total_tokens": current.get("total_tokens") or 0})
                return
            if current["status"] == "awaiting_approval":
                yield _sse("run.parked", {"status": current["status"]})
                return
            time.sleep(0.2)
        yield _sse("interrupted", {"event": "interrupted",
                                   "code": "STREAM_INTERRUPTED",
                                   "trace_id": run.get("trace_id")})

    return StreamingResponse(_frames(), media_type="text/event-stream",
                             headers=_SSE_HEADERS)


@router.post("/api/v1/agent-runs/{run_id}/cancel", response_model=RunOut,
             summary="Cancel a live run")
def cancel_run(run_id: uuid.UUID, db: DbSession, user: SessionUser,
               _: None = Depends(rate_limits.high_risk("agent-runs:cancel"))) -> RunOut:
    return _run_out(service.cancel_or_404(
        db, run_id, user.id, service.caller_team_ids(db, user.id)))


@router.post("/api/v1/agent-runs/approvals/{approval_id}/approve",
             response_model=RunOut, summary="Approve a parked tool call")
def approve_gate(approval_id: uuid.UUID, data: ApprovalDecisionIn,
                 db: DbSession, user: SessionUser,
                 _: None = Depends(rate_limits.high_risk("agent-runs:approval"))) -> RunOut:
    return _run_out(service.decide_or_404(
        db, approval_id, user.id, approved=True, note=data.comment,
        team_ids=service.caller_team_ids(db, user.id)))


@router.post("/api/v1/agent-runs/approvals/{approval_id}/reject",
             response_model=RunOut, summary="Reject a parked tool call")
def reject_gate(approval_id: uuid.UUID, data: ApprovalDecisionIn,
                db: DbSession, user: SessionUser,
                _: None = Depends(rate_limits.high_risk("agent-runs:approval"))) -> RunOut:
    return _run_out(service.decide_or_404(
        db, approval_id, user.id, approved=False, note=data.comment,
        team_ids=service.caller_team_ids(db, user.id)))


@router.get("/api/v1/agent-runs/{run_id}/approvals", response_model=list[ApprovalOut],
             summary="List approvals for a run (pending + decided)")
def list_approvals(run_id: uuid.UUID, db: DbSession,
                   user: SessionUser,
                   status: str | None = None) -> list[ApprovalOut]:
    return [ApprovalOut(**row) for row in service.list_approvals_or_404(
        db, run_id, user.id, service.caller_team_ids(db, user.id),
        status=status)]


@router.get("/api/v1/agent-runs/approvals/{approval_id}",
            response_model=ApprovalOut,
            summary="Read one approval (incl. decision_note)")
def read_approval(approval_id: uuid.UUID, db: DbSession,
                  user: SessionUser) -> ApprovalOut:
    return ApprovalOut(**service.get_approval_or_404(
        db, approval_id, user.id, service.caller_team_ids(db, user.id)))


def _sse(event: str, payload: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, default=str)}\n\n"
