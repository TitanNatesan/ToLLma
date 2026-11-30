"""Team lookups (services home).

Canonical home of :func:`get_team` — moved verbatim from
``tollms.api.orgs.teams.service._get_team`` so cross-domain callers
(analytics team scoping) share one lookup instead of importing a private
helper across API domains. Leaf: imports models/core + stdlib only, never
``tollms.api``.
"""

import uuid

from sqlalchemy.orm import Session

from tollms.core.exceptions import NotFoundError
from tollms.models.organization import Team


def get_team(db: Session, org_id: uuid.UUID, team_id: uuid.UUID) -> Team:
    """Live team of this org. Missing, deleted, and foreign-org ids all raise
    the identical 404 (no cross-org existence oracle)."""
    team = db.get(Team, team_id)
    if team is None or team.is_deleted or team.org_id != org_id:
        raise NotFoundError("team not found")
    return team
