"""Public membership queries: single canonical home for ACTIVE-membership reads.

Services-layer source of truth (moved from
``tollms.api.orgs.common.membership`` facade logic; that module is now a thin
re-export shim). Auth gates use the LIVE predicate (ACTIVE state +
not-deleted). Two sibling semantics live elsewhere and are INTENTIONALLY not
folded in: roster (members/teams/listing: not-deleted regardless of state, so
suspended members still display) and history (overview/approver/audit: bare
existence, so revoked rows still resolve). Do NOT "simplify" every membership
read to ACTIVE. Thin facade over the services ``guards`` leaf; no policy
lives here. Leaf-adjacent: imports ONLY services.orgs.guards, models/* and
stdlib. Never ``tollms.api``.
"""

import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.core.exceptions import NotFoundError
from tollms.models.organization import Membership, MembershipState, Organization
from tollms.services.orgs import guards
from tollms.services.orgs.audit import audit as _audit

logger = logging.getLogger(__name__)


def get_live_membership(db: Session, org_id: uuid.UUID, user_id: uuid.UUID) -> Membership | None:
    """ACTIVE + not-deleted membership, or None (auth gate)."""
    return guards.live_membership(db, org_id, user_id)


def get_any_membership(db: Session, org_id: uuid.UUID, user_id: uuid.UUID) -> Membership | None:
    """Not-deleted membership in any state, or None (roster/history use)."""
    return guards.any_membership(db, org_id, user_id)


def require_org_member(db: Session, org_id: uuid.UUID, user_id: uuid.UUID) -> tuple[Organization, Membership]:
    """Live org + ACTIVE membership; strangers/non-active get 404."""
    return guards.member_org(db, org_id, user_id)


def require_org_perm(
    db: Session, org: Organization, mem: Membership, user_id: uuid.UUID, code: str
) -> set[str]:
    """404 unless `code` (plus its prereq-ladder read) is held."""
    return guards.require_perm(db, org, mem, user_id, code)


def require_org_root(
    db: Session, org_id: uuid.UUID, user_id: uuid.UUID, *,
    not_found: str | None = None,
) -> Membership:
    """ACTIVE membership with organization-root authority (least privilege).

    Non-root members and strangers get the same 404 oracle so callers cannot
    use a high-risk mutation endpoint to probe org membership.
    """
    try:
        _org, mem = require_org_member(db, org_id, user_id)
    except NotFoundError:
        if not_found is not None:
            raise NotFoundError(not_found) from None
        raise
    if not mem.is_root:
        raise NotFoundError(not_found or guards.ORG_NOT_FOUND)
    return mem


def list_active_org_ids(db: Session, user_id: uuid.UUID) -> set[uuid.UUID]:
    """Org ids where `user_id` holds ACTIVE, live membership."""
    return set(
        db.scalars(
            select(Membership.org_id).where(
                Membership.user_id == user_id,
                Membership.is_deleted.is_(False),
                Membership.state == MembershipState.ACTIVE.value,
            )
        )
    )


def revoke_member_keys(db: Session, org_id: uuid.UUID, user_id: uuid.UUID, *,
                       reason: str, actor_id: uuid.UUID | None) -> None:
    """Revoke ALL live org keys assigned to `user_id` in `org_id`.

    Services home — moved verbatim from
    ``tollms.api.keys.organization_service._revoke_member_keys`` so the
    members API domain shares one helper instead of importing a private
    helper across API domains. Placed here (not in ``services.api_keys``)
    because it is org-membership lifecycle (called from remove/suspend/
    leave), not key-engine work.

    Called from remove/suspend/leave. Resume/approve NEVER restore keys:
    re-issuance is always a new row. Other members' keys and the user's
    personal keys are untouched.
    """
    from tollms.models.api_key import ApiKey
    from tollms.services.api_keys import keys as key_engine
    from tollms.services.observability.events import emit

    rows = db.scalars(
        select(ApiKey).where(
            ApiKey.org_id == org_id, ApiKey.user_id == user_id,
            ApiKey.is_deleted.is_(False),
        )
    ).all()
    for key in rows:
        key_hash = key.key_hash
        key.enabled = False
        key.is_deleted = True
        key.deleted_at = datetime.now(timezone.utc)
        key.deleted_by = actor_id
        _audit(db, org_id, actor_id, "key.revoked", key_id=str(key.id),
               user_id=str(user_id), reason=reason)
        emit("key.revoked", key_id=str(key.id), org_id=str(org_id),
             user_id=str(user_id), reason=reason)
        try:
            key_engine.invalidate_context(key_hash)
            key_engine.write_tombstone(key_hash)
        except Exception:
            logger.warning("org key revocation cache cleanup failed: %s", key.id, exc_info=True)
    if rows:
        logger.info("org keys revoked on %s: user=%s count=%d", reason, user_id, len(rows))
    db.flush()
