"""Internal service-auth stub (provider-runtime side).

Accepts a shared internal token from ``INTERNAL_SERVICE_TOKEN`` via
``Authorization: Bearer`` or ``X-Internal-Token`` (constant-time compare).
Unset token => fail CLOSED (503, never open).

Full mTLS / token-rotation decision is later work (see report REQUESTS);
this stub only proves the seam exists and is enforced on every internal
route via the ``require_internal_auth`` dependency.
"""

import hmac
import os

from fastapi import Request

from tollms.core.exceptions import AuthenticationError, ForbiddenError, ServiceUnavailableError

SERVICE_CALLER_PREFIX = "s1-"  # legacy-for-one-release: drop after gateway rename cutover
GATEWAY_CALLER_PREFIX = "gateway"


def _expected_token() -> str:
    return os.environ.get("INTERNAL_SERVICE_TOKEN", "")


async def require_internal_auth(request: Request) -> None:
    """Dependency: valid shared internal token, else 401 (or 503 unconfigured)."""
    expected = _expected_token()
    if not expected:
        raise ServiceUnavailableError("internal service auth not configured")
    auth = request.headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    candidate = token or request.headers.get("x-internal-token", "").strip()
    if not candidate or not hmac.compare_digest(candidate, expected):
        raise AuthenticationError("invalid internal service token")


def require_service_identity(identity: str | None, *, field: str = "service_identity") -> None:
    """provider-runtime accepts ``s1-<name>/<version>`` (legacy) and the renamed ``gateway`` identity. 403 otherwise."""
    lowered = (identity or "").lower()
    if not lowered or not (lowered.startswith(SERVICE_CALLER_PREFIX) or lowered.startswith(GATEWAY_CALLER_PREFIX)):
        raise ForbiddenError(f"{field} must identify an s1/gateway caller (got {identity!r})")
