"""Agent owner-scope membership reads (services home).

Canonical home of :func:`member_org_ids` — moved verbatim from
``tollms.api.agents.service._member_org_ids`` so non-agent consumers
(tools listing, kb, prompts, embedding-models) share one predicate instead
of importing a private helper across API domains. Leaf: imports models +
stdlib only, never ``tollms.api``.
"""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.models.organization import Membership, MembershipState


def member_org_ids(db: Session, user_id: uuid.UUID) -> list[uuid.UUID]:
    """Org ids where `user_id` holds an ACTIVE, live membership."""
    return list(
        db.scalars(
            select(Membership.org_id).where(
                Membership.user_id == user_id,
                Membership.is_deleted.is_(False),
                Membership.state == MembershipState.ACTIVE.value,
            )
        )
    )
