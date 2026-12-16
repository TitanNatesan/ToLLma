"""Internal service-auth (provider-runtime side).

Token verification is the canonical
``tollms.api.internal_auth.require_internal_auth`` (service JWT or shared
token, fail closed) — re-exported here for this app's routers. This module
keeps the exact caller-identity allowlist for provider-runtime endpoints:

* ``/internal/v1/invoke`` — exact names ``gateway`` and ``platform-workspace``
  (the Rust edge and the Python platform-workspace canonical provider client).
* ``/internal/v1/probe`` — same exact caller set (platform-workspace provider
  probe/health uses the canonical client; the edge remains accepted).

Every route also requires the identity to be present in the request headers
(``X-Service-Name`` / optional ``X-Service-Version``) AND in the body
``service_identity`` field, with exact name/version agreement. Body-only
identity is rejected; prefix strings such as ``gateway-evil`` never match.
"""

from __future__ import annotations

from tollms.api.internal_auth import (
    GATEWAY_SERVICE,
    PLATFORM_WORKSPACE_SERVICE,
    RUNTIME_INVOKE_ALLOWED,
    RUNTIME_PROBE_ALLOWED,
    authorize_service,
    identity_allowed,
    require_internal_auth as require_internal_auth,
)
from tollms.core.exceptions import ForbiddenError

# Compatibility constant for older callers/tests; matching is exact name-based.
GATEWAY_CALLER_PREFIX = GATEWAY_SERVICE
INVOKE_ALLOWED_IDENTITIES = RUNTIME_INVOKE_ALLOWED
PROBE_ALLOWED_IDENTITIES = RUNTIME_PROBE_ALLOWED


def require_service_identity(
    identity: str | None,
    *,
    field: str = "service_identity",
    request=None,
    allowed: frozenset[str] | None = None,
    route: str = "provider-runtime",
) -> None:
    """Exact service-identity gate (header + body + JWT subject when JWT auth).

    When ``request`` is supplied (all HTTP routes), the token is re-verified,
    ``X-Service-Name``/``X-Service-Version`` are required, JWT ``sub`` (when a
    service JWT is used) must match the claimed name/version, and the body
    ``service_identity`` must agree with the header. Direct unit callers may
    omit ``request``; the body identity is then checked against the exact
    allowlist only.
    """
    permitted = allowed if allowed is not None else frozenset({
        GATEWAY_SERVICE, PLATFORM_WORKSPACE_SERVICE,
    })
    if request is None:
        if not identity_allowed(identity, permitted):
            raise ForbiddenError(
                f"{field} must identify one of {sorted(permitted)} "
                f"(got {identity!r})"
            )
        return
    authorize_service(
        request,
        allowed=permitted,
        route=route,
        body_identity=identity,
        require_body_match=True,
    )
