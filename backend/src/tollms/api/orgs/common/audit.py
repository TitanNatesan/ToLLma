"""Thin re-export shim (transition compat).

Canonical home is ``tollms.services.orgs.audit``. No logic lives here.
"""

from tollms.services.orgs.audit import audit as audit
from tollms.services.orgs.audit import audit as _audit  # noqa: F401
from tollms.services.orgs.audit import notify as notify
from tollms.services.orgs.audit import notify as _notify  # noqa: F401
