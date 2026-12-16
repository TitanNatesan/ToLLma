"""Approvals engine (V2 Phase 5, 5.9): policy, expiry, safe resume.

High-risk tools (``risk='high'`` or ``approval_required``) park the run in
``awaiting_approval`` instead of executing. Decisions enforce the
different-user-or-admin rule: the requester can never approve their own
gate — only a different user or a platform admin may decide. Expired gates
are swept to ``expired`` (runs fail ``approval_expired``); approved runs
resume through the executor seam from persisted state.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from tollms.core.exceptions import ForbiddenError, NotFoundError, ValidationError
from tollms.models.agents import AgentApproval
from tollms.models.user import User

logger = logging.getLogger(__name__)

APPROVAL_TTL_S = 3600


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def is_platform_admin(db: Session, user_id: uuid.UUID) -> bool:
    """Platform-admin gate for the self-approval exemption."""
    user = db.get(User, user_id)
    if user is None:
        return False
    role = getattr(user, "platform_role", None)
    return getattr(role, "value", role) == "platform_admin"


def requires_approval_for(tool: Any) -> bool:
    """Policy check: high risk always parks; otherwise the row flag decides."""
    risk = tool["risk"] if isinstance(tool, dict) else getattr(tool, "risk")
    flagged = (tool["approval_required"] if isinstance(tool, dict)
               else getattr(tool, "approval_required"))
    return bool(flagged) or risk == "high"


def request_for_tool(db: Session, *, run_id: uuid.UUID, step_id: uuid.UUID,
                     requested_by: uuid.UUID, tool_name: str = "",
                     ttl_s: int = APPROVAL_TTL_S) -> dict:
    """Park a run on a tool call. Returns the approval row (no args stored)."""
    from tollms.services.agents import executor as executor_engine

    parked = executor_engine.park_for_approval(
        db, run_id, step_id, requested_by, tool_name=tool_name,
        ttl_s=ttl_s)
    approval = db.get(AgentApproval, parked["id"])
    assert approval is not None
    if approval.expires_at is None:
        approval.expires_at = _utcnow() + timedelta(seconds=max(1, ttl_s))
        db.commit()
        db.refresh(approval)
    logger.info("approvals: gate requested (%s)", approval.id)
    return {
        "id": approval.id, "run_id": approval.run_id,
        "step_id": approval.step_id, "status": approval.status,
        "requested_by": approval.requested_by,
        "decided_by": approval.decided_by,
        "expires_at": approval.expires_at,
    }


def decide(db: Session, *, approval_id: uuid.UUID,
           decider_user_id: uuid.UUID, approved: bool,
           is_admin: bool = False, note: str | None = None) -> dict | None:
    """Decide a pending gate. Self-approval is denied (403) unless admin.

    Expired gates flip to ``expired`` and fail the run instead of deciding.
    Approved runs return to ``queued`` for resume via the executor seam.
    """
    from tollms.services.agents import executor as executor_engine

    approval = db.get(AgentApproval, approval_id)
    if approval is None:
        raise NotFoundError("approval not found")
    if approval.status != "pending":
        return executor_engine.get_run(db, approval.run_id)
    now = _utcnow()
    expires = approval.expires_at
    if expires is not None and expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    if expires is not None and expires <= now:
        return _expire(db, approval, executor_engine)
    if approval.requested_by == decider_user_id and not is_admin:
        raise ForbiddenError("self-approval is denied: "
                             "a different user or admin must decide")
    return executor_engine.decide_approval(
        db, approval_id, approved=approved, decided_by=decider_user_id,
        note=note)


def _expire(db: Session, approval: AgentApproval,
            executor_engine: Any) -> dict | None:
    approval.status = "expired"
    db.commit()
    logger.info("approvals: gate expired (%s)", approval.id)
    return executor_engine.set_run_status(
        db, approval.run_id, "failed", error_code="approval_expired",
        finished=True)


def sweep_expired_approvals(db: Session, *, now: datetime | None = None,
                            limit: int = 200) -> int:
    """Expiry sweeper hook for the jobs scheduler. Returns gates expired."""
    from tollms.services.agents import executor as executor_engine

    moment = now or _utcnow()
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    rows = (db.query(AgentApproval)
            .filter(AgentApproval.status == "pending",
                    AgentApproval.expires_at.is_not(None),
                    AgentApproval.expires_at <= moment)
            .order_by(AgentApproval.expires_at)
            .limit(max(1, limit)).all())
    for approval in rows:
        _expire(db, approval, executor_engine)
    if rows:
        logger.info("approvals: swept %d expired gates", len(rows))
    return len(rows)


def resume(db: Session, run_id: uuid.UUID,
           input_text: str | None = None,
           **loop_kwargs: Any) -> dict | None:
    """Safe resume: re-enter from the persisted ledger after approval."""
    from tollms.services.agents import executor as executor_engine

    pending = executor_engine.list_pending_approvals(db, run_id)
    if pending:
        raise ValidationError("run still has pending approvals")
    return executor_engine.recover_run(db, run_id, input_text, **loop_kwargs)


__all__ = [
    "APPROVAL_TTL_S", "decide", "is_platform_admin", "request_for_tool",
    "requires_approval_for", "resume", "sweep_expired_approvals",
]
