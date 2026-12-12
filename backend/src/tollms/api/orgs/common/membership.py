"""Thin re-export shim (transition compat).

Canonical home is ``tollms.services.orgs.membership`` (services as source
per PY-01 direction; this facade re-exports to avoid two truths). No logic
lives here.
"""

from tollms.services.orgs.membership import (
    get_any_membership as get_any_membership,
    get_live_membership as get_live_membership,
    list_active_org_ids as list_active_org_ids,
    require_org_member as require_org_member,
    require_org_perm as require_org_perm,
)
