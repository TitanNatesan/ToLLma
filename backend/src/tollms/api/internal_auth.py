"""Shared internal service-auth dependency (platform/workspace side, same-process).

Accepts EITHER a short-lived service JWT minted by the Rust edge
(``SERVICE_JWT_SECRET``, HS256, claims ``{sub, exp}``, 60s TTL, 60s exp
leeway -- parity with ``rust/gateway/src/service_auth.rs``) OR the shared
service token from ``INTERNAL_SERVICE_TOKEN``, via ``Authorization: Bearer``
or ``X-Internal-Token`` (constant-time compare). Unset credentials => fail
CLOSED (503, never open); a presented JWT that does not verify => 401 and
never falls through to the shared-token path. CUTOVER: mTLS +
X-Service-Name/Version caller checks §3.

Wire as ``_: None = Depends(require_internal_auth)`` on every
``/internal/v1`` route. In-process engine functions (``summarize``,
``model_entry``, ``ledger_append``, ``guardrail_eval``,
``mint_credential_ref``) stay callable without a token - the gate lives in
the FastAPI layer only.
"""

import hmac
import logging
import os

import jwt
from fastapi import Request

from tollms.core.config import ConfigurationError
from tollms.core.exceptions import AuthenticationError, ServiceUnavailableError

logger = logging.getLogger(__name__)

SERVICE_JWT_ALGORITHM = "HS256"
# jsonwebtoken (Rust) defaults to 60s leeway on `exp`; match it so a token
# minted at the edge is not rejected here over clock skew.
SERVICE_JWT_LEEWAY_SECONDS = 60


def _shared_token() -> str:
    return os.environ.get("INTERNAL_SERVICE_TOKEN", "")


def _service_jwt_secret() -> str | None:
    """Service-JWT key, or None when blank (Rust trims and refuses to boot)."""
    secret = os.environ.get("SERVICE_JWT_SECRET", "").strip()
    return secret or None


def _guard_distinct_secrets() -> None:
    """Import-time boot guard: service identity and sessions are separate trust domains."""
    service = _service_jwt_secret()
    session = os.environ.get("JWT_SECRET", "").strip()
    if not service or not session or service != session:
        return
    message = (
        "SERVICE_JWT_SECRET must differ from JWT_SECRET: service identity "
        "tokens and user sessions are separate trust domains"
    )
    if os.environ.get("ENVIRONMENT", "").strip().lower().startswith("prod"):
        raise ConfigurationError(message)
    logger.warning(message)


def _presented_token(request: Request) -> str:
    """Bearer wins over X-Internal-Token (unchanged precedence)."""
    auth = request.headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    return token or request.headers.get("x-internal-token", "").strip()


def _is_jwt_shaped(token: str) -> bool:
    parts = token.split(".")
    return len(parts) == 3 and all(parts)


def _verify_service_jwt(token: str, secret: str) -> None:
    """Raise AuthenticationError unless ``token`` matches the Rust contract."""
    try:
        claims = jwt.decode(
            token,
            secret,
            algorithms=[SERVICE_JWT_ALGORITHM],
            options={
                "require": ["exp", "sub"],
                "verify_iat": False,
                "verify_nbf": False,
            },
            leeway=SERVICE_JWT_LEEWAY_SECONDS,
        )
    except jwt.InvalidTokenError as exc:
        raise AuthenticationError("invalid internal service token") from exc
    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub.strip():
        raise AuthenticationError("invalid internal service token")


async def require_internal_auth(request: Request) -> None:
    """Dependency: valid service JWT or shared token, else 401 (503 unconfigured)."""
    candidate = _presented_token(request)
    service_secret = _service_jwt_secret()
    if candidate and service_secret and _is_jwt_shaped(candidate):
        _verify_service_jwt(candidate, service_secret)
        return
    shared = _shared_token()
    if not shared:
        raise ServiceUnavailableError("internal service auth not configured")
    if not candidate or not hmac.compare_digest(candidate, shared):
        raise AuthenticationError("invalid internal service token")


_guard_distinct_secrets()
