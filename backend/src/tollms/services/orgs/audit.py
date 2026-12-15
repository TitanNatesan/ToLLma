"""Org audit + notification writers (services-layer canonical home).

Moved verbatim from ``tollms.api.orgs.common.audit``; ``api/orgs/common``
is now a thin re-export shim. Leaf module — imports ONLY models/* and
stdlib. Never ``tollms.api``.
"""

import uuid

from sqlalchemy.orm import Session

from tollms.models.organization import AuditLog, Notification


def _audit(db: Session, org_id: uuid.UUID | None, actor: uuid.UUID | None, action: str, **target) -> None:
    """Stage one AuditLog row (``target`` kwargs become its target dict).
    No commit — the caller owns the transaction boundary."""
    db.add(AuditLog(org_id=org_id, actor_user_id=actor, action=action, target=dict(target)))



def _notify(db: Session, user_id: uuid.UUID, kind: str, title: str, org_id: uuid.UUID | None = None,
            body: str | None = None, **ref) -> None:
    """Stage one Notification row (``ref`` kwargs become its ref dict).
    No commit — the caller owns the transaction boundary."""
    db.add(Notification(user_id=user_id, kind=kind, title=title, body=body, org_id=org_id, ref=dict(ref)))



# Canonical public services-layer API (verbatim moved implementation above).
audit = _audit
notify = _notify
