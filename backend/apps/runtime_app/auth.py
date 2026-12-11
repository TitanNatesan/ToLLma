"""Internal service-auth (provider-runtime side).

Credential verification is the canonical
``tollms.api.internal_auth.require_internal_auth`` (service JWT or shared
token, fail closed) - re-exported here for this app's routers. This module
keeps only the caller-identity allow-list for the ``service_identity``
envelope field.
"""

from tollms.api.internal_auth import require_internal_auth as require_internal_auth
from tollms.core.exceptions import ForbiddenError

SERVICE_CALLER_PREFIX = "s1-"  # legacy-for-one-release: drop after gateway rename cutover
GATEWAY_CALLER_PREFIX = "gateway"


def require_service_identity(identity: str | None, *, field: str = "service_identity") -> None:
    """provider-runtime accepts ``s1-<name>/<version>`` (legacy) and the renamed ``gateway`` identity. 403 otherwise."""
    lowered = (identity or "").lower()
    if not lowered or not (lowered.startswith(SERVICE_CALLER_PREFIX) or lowered.startswith(GATEWAY_CALLER_PREFIX)):
        raise ForbiddenError(f"{field} must identify an s1/gateway caller (got {identity!r})")
