"""Thin re-export shim (transition compat).

Canonical home is ``tollms.services.orgs.membership`` (services as source
per PY-01 direction; this facade re-exports to avoid two truths). No logic
lives here.
"""

from tollms.services.orgs.membership import (
    get_any_membership,
    get_live_membership,
    list_active_org_ids,
    require_org_member,
    require_org_perm,
)
