"""Shared internal service-auth dependency (platform/workspace side, same-process).

Same shape as the provider-runtime ``apps/runtime_app/auth.py::require_internal_auth``
stub, local to the api layer (no import of ``tollms.main``): a shared
service token from ``INTERNAL_SERVICE_TOKEN`` via ``Authorization: Bearer``
or ``X-Internal-Token`` (constant-time compare). Unset token => fail CLOSED
(503, never open). CUTOVER: mTLS + X-Service-Name/Version caller checks §3.

Wire as ``_: None = Depends(require_internal_auth)`` on every
``/internal/v1`` route. In-process engine functions (``summarize``,
``model_entry``, ``ledger_append``, ``guardrail_eval``,
``mint_credential_ref``) stay callable without a token — the gate lives in
the FastAPI layer only.
"""

import hmac
import os

from fastapi import Request

from tollms.core.exceptions import AuthenticationError, ServiceUnavailableError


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
