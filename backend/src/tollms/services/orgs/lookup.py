"""Org view data (services home).

Canonical home of :func:`read_org` — moved verbatim from
``tollms.api.orgs.overview.service._read_org`` so cross-domain callers
(invitations accept flow) share one builder instead of importing a private
helper across API domains. Depends on the ``guards`` leaf only — never on
``tollms.api`` (services→api imports are a hard boundary violation).
Returns plain data; the api layer owns ``OrgRead`` construction.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy.orm import Session

from tollms.models.organization import Organization
from tollms.services.orgs.guards import (
    effective_permissions,
    live_membership as _live_membership,
)


@dataclass(frozen=True)
class OrgView:
    """Plain org view data: ORM row + computed membership flags."""

    org: Organization
    is_root: bool
    permissions: list[str]


def read_org(db: Session, org: Organization, user_id: uuid.UUID) -> OrgView:
    """Org view data for a member: flags + effective permission codes."""
    mem = _live_membership(db, org.id, user_id)
    perms = effective_permissions(db, org.id, user_id) if mem else set()
    return OrgView(org=org, is_root=bool(mem and mem.is_root), permissions=sorted(perms))
