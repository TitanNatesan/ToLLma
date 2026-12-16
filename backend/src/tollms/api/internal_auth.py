"""Shared internal service-auth dependency (platform/workspace and runtime).

Two credential forms are accepted, fail-closed when unconfigured (503):

* A short-lived HS256 service JWT minted by the Rust edge
  (``SERVICE_JWT_SECRET``, claims ``{sub, exp}``, 60s TTL, 60s exp leeway —
  parity with ``rust/gateway/src/service_auth.rs``). ``sub`` is the caller's
  service identity (for example ``gateway/0.1.0``) and is cryptographically
  bound to the claimed ``X-Service-Name`` / ``X-Service-Version`` headers.
* The shared ``INTERNAL_SERVICE_TOKEN`` via ``Authorization: Bearer`` or
  ``X-Internal-Token`` (constant-time compare).

**Route-group allowlists are exact service names** (``<service>`` or
``<service>/<version>``; a name such as ``gateway-evil`` never matches
``gateway``). Every route must use one of the allowlisted dependencies below
(or ``require_service_auth(...)``) rather than the bare token check:

* gateway-only — key-context, credential-mint, model-entry, model-list,
  guardrail-eval, ledger-append, prompt-log-append, accounting
  reserve/finalize/refund/snapshot, legacy budget/accounting shims,
  pool-check.
* provider-runtime-only — credential redeem/resolve.
* provider-runtime app endpoints have their own exact caller allowlist
  (``apps/runtime_app/auth.py``).

Allowlists are compile-time constants: environment variables (including
``INTERNAL_ALLOWED_SERVICES`` and ``PROVIDER_RUNTIME_ALLOWED_IDENTITIES``)
never widen or replace them.

Shared-token trust boundary (documented residual, mTLS is the cutover
follow-up): a holder of ``INTERNAL_SERVICE_TOKEN`` could present any
allowlisted ``X-Service-Name``. The header is therefore an authorization
partition among trusted internal callers, not proof against a compromised
shared-token holder. Service JWTs bind the identity to the signed ``sub``
claim and are checked against the presented header.

``X-Request-ID`` is validated/normalized with the Rust ingress contract
(1..128 ASCII chars from ``[A-Za-z0-9._:-]``); invalid/missing values fail
closed on routes that require it and are replaced with a fresh UUID on
optional seams.
"""

from __future__ import annotations

import hmac
import logging
import os
import re
import uuid
from collections.abc import Iterable
from typing import Any

import jwt
from fastapi import Request

from tollms.core.config import ConfigurationError
from tollms.core.exceptions import (
    AuthenticationError,
    ForbiddenError,
    ServiceUnavailableError,
    ValidationError,
)

logger = logging.getLogger(__name__)

SERVICE_JWT_ALGORITHM = "HS256"
# jsonwebtoken (Rust) defaults to 60s leeway on `exp`; match it so a token
# minted at the edge is not rejected here over clock skew.
SERVICE_JWT_LEEWAY_SECONDS = 60

# Exact canonical service names used by the deployed callers.
GATEWAY_SERVICE = "gateway"
PLATFORM_WORKSPACE_SERVICE = "platform-workspace"
PROVIDER_RUNTIME_SERVICE = "provider-runtime"

GATEWAY_ALLOWED = frozenset({GATEWAY_SERVICE})
PROVIDER_RUNTIME_ALLOWED = frozenset({PROVIDER_RUNTIME_SERVICE})
RUNTIME_INVOKE_ALLOWED = frozenset({GATEWAY_SERVICE, PLATFORM_WORKSPACE_SERVICE})
RUNTIME_PROBE_ALLOWED = frozenset({GATEWAY_SERVICE, PLATFORM_WORKSPACE_SERVICE})

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_VERSION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,31}$")
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
MAX_REQUEST_ID_LEN = 128


def parse_service_identity(value: str | None) -> tuple[str, str | None] | None:
    """Parse ``<service>`` or ``<service>/<version>`` exactly, else None.

    Rejects prefix-like values (``gateway-evil``), multiple slashes, empty
    names/versions and malformed characters.
    """
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > 128:
        return None
    if "/" in text:
        name, version = text.split("/", 1)
        if not version or "/" in version or not _VERSION_RE.fullmatch(version):
            return None
    else:
        name, version = text, None
    if not _NAME_RE.fullmatch(name):
        return None
    return name, version


def service_identity_name(value: str | None) -> str | None:
    parsed = parse_service_identity(value)
    return parsed[0] if parsed is not None else None


def identity_allowed(value: str | None, allowed: Iterable[str]) -> bool:
    parsed = parse_service_identity(value)
    return parsed is not None and parsed[0] in set(allowed)


def normalize_request_id(raw: str | None, *, required: bool = False) -> str:
    """Validate/normalize an inbound ``X-Request-ID`` header.

    Mirrors the Rust ingress contract: 1..128 ASCII chars from
    ``[A-Za-z0-9._:-]``. Invalid values fail closed (422) when ``required``;
    otherwise a fresh UUID-v4 hex id is returned.
    """
    text = raw.strip() if isinstance(raw, str) else ""
    if text and len(text) <= MAX_REQUEST_ID_LEN and _REQUEST_ID_RE.fullmatch(text):
        return text
    if required:
        raise ValidationError(
            "X-Request-ID header is required (1..128 chars from [A-Za-z0-9._:-])"
        )
    return uuid.uuid4().hex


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


def _verify_service_jwt(token: str, secret: str) -> str:
    """Raise AuthenticationError unless ``token`` matches the Rust contract.

    Returns the verified ``sub`` service identity.
    """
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
    if parse_service_identity(sub) is None:
        raise AuthenticationError("invalid internal service token")
    return sub.strip()


def _authenticate_token(request: Request) -> dict[str, Any]:
    candidate = _presented_token(request)
    service_secret = _service_jwt_secret()
    if candidate and service_secret and _is_jwt_shaped(candidate):
        sub = _verify_service_jwt(candidate, service_secret)
        return {"method": "jwt", "subject": sub}
    shared = _shared_token()
    if not shared:
        raise ServiceUnavailableError("internal service auth not configured")
    if not candidate or not hmac.compare_digest(candidate, shared):
        raise AuthenticationError("invalid internal service token")
    return {"method": "shared", "subject": None}


async def require_internal_auth(request: Request) -> None:
    """Token authentication only (JWT or shared token); identity/allowlist is
    enforced by the route-group dependencies below / ``authorize_service``."""
    _authenticate_token(request)


def _claimed_header_identity(request: Request) -> tuple[str, str | None, str]:
    """Return (name, version, full_identity) from X-Service-Name/Version.

    Accepts ``X-Service-Name: gateway`` + ``X-Service-Version: 0.1.0`` (Rust
    and Python transport) and the combined ``X-Service-Name: gateway/0.1.0``.
    Raises ForbiddenError on missing/malformed/conflicting values.
    """
    raw_name = request.headers.get("x-service-name")
    raw_version = request.headers.get("x-service-version")
    parsed = parse_service_identity(raw_name)
    if parsed is None:
        raise ForbiddenError(
            "X-Service-Name is required and must be an exact service identity"
        )
    name, embedded_version = parsed
    version = raw_version.strip() if isinstance(raw_version, str) and raw_version.strip() else None
    if raw_version is not None and str(raw_version).strip() == "":
        version = None
    if version is not None:
        if not _VERSION_RE.fullmatch(version):
            raise ForbiddenError("X-Service-Version is malformed")
        if embedded_version is not None and embedded_version != version:
            raise ForbiddenError("X-Service-Name and X-Service-Version disagree")
    effective_version = version or embedded_version
    full = f"{name}/{effective_version}" if effective_version else name
    return name, effective_version, full


def authorize_service(
    request: Request,
    *,
    allowed: Iterable[str],
    route: str,
    auth: dict[str, Any] | None = None,
    body_identity: str | None = None,
    require_body_match: bool = False,
) -> str:
    """Authenticate + bind identity header/JWT subject + enforce exact allowlist.

    Returns the authorized exact service name. Raises 401/503 for token
    failures and 403 for missing/malformed/mismatched/unauthorized identities.
    """
    authenticated = auth if auth is not None else _authenticate_token(request)
    name, header_version, _full = _claimed_header_identity(request)
    if authenticated.get("method") == "jwt":
        sub = authenticated.get("subject")
        parsed_sub = parse_service_identity(sub)
        if parsed_sub is None or parsed_sub[0] != name:
            raise ForbiddenError("X-Service-Name does not match the service token subject")
        sub_version = parsed_sub[1]
        if header_version is not None and sub_version is not None and header_version != sub_version:
            raise ForbiddenError("X-Service-Version does not match the service token subject")
    # Shared token: possession of the shared secret is the trust boundary;
    # X-Service-Name is an exact allowlisted partition among trusted callers.
    # The route allowlist is compile-time only (env can never widen it).
    permitted = frozenset(allowed)
    if name not in permitted:
        raise ForbiddenError(
            f"{route} caller must identify as one of {sorted(permitted)} "
            f"(got {name!r})"
        )
    if body_identity is not None or require_body_match:
        parsed_body = parse_service_identity(body_identity)
        if parsed_body is None or parsed_body[0] != name:
            raise ForbiddenError("service_identity does not match X-Service-Name")
        body_version = parsed_body[1]
        if (header_version is not None and body_version is not None
                and header_version != body_version):
            raise ForbiddenError("service_identity version does not match X-Service-Version")
    return name


def service_auth_dependency(*, allowed: Iterable[str], route: str):
    """Build a FastAPI dependency enforcing token + exact identity allowlist."""
    allowed_set = frozenset(allowed)

    async def _dependency(request: Request) -> None:
        authorize_service(request, allowed=allowed_set, route=route)

    return _dependency


async def require_gateway_service(request: Request) -> None:
    authorize_service(request, allowed=GATEWAY_ALLOWED, route="gateway internal seam")


async def require_provider_runtime_service(request: Request) -> None:
    authorize_service(
        request, allowed=PROVIDER_RUNTIME_ALLOWED,
        route="provider-runtime credential seam",
    )


_guard_distinct_secrets()
