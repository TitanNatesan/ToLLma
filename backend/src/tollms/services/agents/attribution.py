"""Run attribution helpers (V2 5.4 runtime).

ERD section 16: every ``agent_runs`` row carries explicit attribution columns,
never polymorphic ownership. All authorization and audit queries filter these
directly, so invoke fills every one of them and mid-run checks re-read them.
Raw SQL against the canonical column names keeps this engine independent
of ORM row availability, so partially migrated deployments still resolve.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from tollms.core.exceptions import NotFoundError, ValidationError

logger = logging.getLogger(__name__)

REQUIRED_COLUMNS = (
    "agent_id",
    "agent_version_id",
    "initiated_by_user_id",
    "trace_id",
    "idempotency_key",
    "status",
)

RUN_STATUSES = frozenset({
    "queued", "running", "awaiting_approval", "cancelled", "succeeded", "failed",
})

TERMINAL_STATUSES = frozenset({"cancelled", "succeeded", "failed"})

RUNNER_ROLE = "runner"


def table_exists(db: Session, name: str) -> bool:
    """True when a canonical table exists (models agent may not have landed)."""
    try:
        return db.execute(
            text("SELECT to_regclass(:name)"), {"name": f"public.{name}"},
        ).scalar() is not None
    except Exception:
        return False


def build_attribution(
    *,
    agent_id: uuid.UUID,
    agent_version_id: uuid.UUID,
    owner_user_id: uuid.UUID | None,
    owner_org_id: uuid.UUID | None,
    initiated_by_user_id: uuid.UUID,
    trace_id: str,
    idempotency_key: str,
    api_key_id: uuid.UUID | None = None,
    conversation_id: uuid.UUID | None = None,
) -> dict:
    """Attribution payload for one invoke. Exactly one owner scope (XOR)."""
    if (owner_user_id is None) == (owner_org_id is None):
        raise ValidationError("exactly one of owner_user_id / owner_org_id is required")
    if not trace_id or not idempotency_key:
        raise ValidationError("trace_id and idempotency_key are required")
    return {
        "agent_id": agent_id,
        "agent_version_id": agent_version_id,
        "owner_user_id": owner_user_id,
        "owner_org_id": owner_org_id,
        "initiated_by_user_id": initiated_by_user_id,
        "trace_id": trace_id,
        "idempotency_key": idempotency_key,
        "api_key_id": api_key_id,
        "conversation_id": conversation_id,
        "status": "queued",
    }


def assert_attribution_complete(run: dict) -> None:
    """Every explicit column present (one owner side NULL, never both)."""
    missing = [c for c in REQUIRED_COLUMNS if run.get(c) is None]
    if (run.get("owner_user_id") is None) == (run.get("owner_org_id") is None):
        missing.append("owner scope (owner_user_id XOR owner_org_id)")
    if missing:
        raise ValidationError(f"run attribution incomplete: {sorted(set(missing))}")


def has_runner_grant(
    db: Session,
    agent_id: uuid.UUID,
    user_id: uuid.UUID | None = None,
    team_ids: tuple = (),
) -> bool:
    """True when the caller holds a runner grant. Fail-closed on any error."""
    if not table_exists(db, "agent_grants"):
        return False
    try:
        if user_id is not None:
            hit = db.execute(text(
                "SELECT 1 FROM agent_grants WHERE agent_id = :agent AND "
                "grantee_user_id = :user AND role = :role LIMIT 1"),
                {"agent": agent_id, "user": user_id, "role": RUNNER_ROLE},
            ).first()
            if hit is not None:
                return True
        for team_id in team_ids or ():
            hit = db.execute(text(
                "SELECT 1 FROM agent_grants WHERE agent_id = :agent AND "
                "grantee_team_id = :team AND role = :role LIMIT 1"),
                {"agent": agent_id, "team": team_id, "role": RUNNER_ROLE},
            ).first()
            if hit is not None:
                return True
    except Exception:
        logger.warning("attribution: grant lookup failed (fail-closed)", exc_info=True)
    return False


def check_can_run(
    db: Session,
    agent: dict,
    user_id: uuid.UUID,
    team_ids: tuple = (),
) -> None:
    """Owner scope or runner grant, else 404-oracle (never 403)."""
    if agent.get("owner_user_id") is not None:
        if agent["owner_user_id"] == user_id:
            return
    elif agent.get("owner_org_id") is not None:
        from tollms.models.organization import Membership, MembershipState

        try:
            hit = db.scalar(select(Membership.org_id).where(
                Membership.org_id == agent["owner_org_id"],
                Membership.user_id == user_id,
                Membership.is_deleted.is_(False),
                Membership.state == MembershipState.ACTIVE.value,
            ).limit(1))
        except Exception:
            logger.warning("attribution: membership lookup failed", exc_info=True)
            hit = None
        if hit is not None:
            return
    if has_runner_grant(db, agent["id"], user_id, team_ids):
        return
    raise NotFoundError("agent not found")
