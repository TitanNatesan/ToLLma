"""Gateway API-key auth dependency. Canonical home (PY-01).

``finish_key_context`` is the single gate implementation (fail-closed +
404-oracle); the ``api_key_required`` Depends wrappers here and in
``api.public_gateway.service`` only resolve (header parse, client IP) and
delegate. Each wrapper consults its own module-level ``policy_client_ip``
seam so the long-standing test patch surface
(``pg_service.policy_client_ip``) stays effective.
"""

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from tollms.core.deps import get_db
from tollms.core.exceptions import (
    AccountPendingDeletionError,
    AuthenticationError,
    ForbiddenError,
)
from tollms.core.sessions import gateway_client_ip
from tollms.services.api_keys.keys import KeyContext, authenticate, parse_bearer
from tollms.services.gateway import key_policy
from tollms.services.observability.events import emit, incr_counter


def policy_client_ip(request: Request) -> str | None:
    """Policy-grade client IP for key checks (XFF only behind a trusted peer)."""
    return gateway_client_ip(request) or None


def _ip_allowed(ctx: KeyContext, ip_text: str | None) -> bool:
    """Shared deny-wins IP rules (see `services.gateway.key_policy`)."""
    return key_policy.ip_allowed(ctx, ip_text)


def _deny_event(
    *,
    reason: str,
    key_prefix: str | None = None,
    endpoint: str | None = None,
    retry_after: bool = False,
    status_code: int | None = None,
) -> None:
    """One structured pre-call deny event + metrics counter (no behavior change)."""
    emit(
        "gateway.denied",
        reason=reason,
        key_prefix=key_prefix or "unknown",
        endpoint=endpoint or "unknown",
        retry_after=retry_after,
        status_code=status_code,
    )
    incr_counter("gateway.denied", {"reason": reason})


def finish_key_context(
    ctx: KeyContext | None, raw: str | None, resolve_ip,
) -> KeyContext:
    """Shared tail of the key gate (single implementation, plain function).

    ``ctx`` is the ``keys.authenticate`` result (None when the raw key is
    missing/unknown); ``resolve_ip`` is a zero-arg callable so the client IP
    resolves LAZY and LAST — after missing/invalid/owner/disabled/expired —
    exactly like the historical sequence (expiry is checked BEFORE IP, and a
    401 never pays for IP resolution). Both Depends wrappers share this;
    they differ only in which module seam resolves
    parse/authenticate/client-IP.
    """
    if not raw:
        _deny_event(reason="auth", status_code=401)
        raise AuthenticationError("missing API key")
    if ctx is None:
        _deny_event(reason="auth", status_code=401)
        raise AuthenticationError("invalid API key")
    if ctx.owner_is_deleted or not ctx.owner_is_active:
        _deny_event(reason="owner", key_prefix=ctx.key_prefix, status_code=403)
        raise ForbiddenError("API key owner account is disabled")
    if ctx.owner_pending_deletion:
        _deny_event(reason="pending", key_prefix=ctx.key_prefix, status_code=403)
        raise AccountPendingDeletionError("Account scheduled for deletion.")
    if not ctx.enabled:
        _deny_event(reason="disabled", key_prefix=ctx.key_prefix, status_code=403)
        raise ForbiddenError("API key is disabled")
    if ctx.is_expired():
        _deny_event(reason="expired", key_prefix=ctx.key_prefix, status_code=403)
        raise ForbiddenError("API key is expired")
    if not _ip_allowed(ctx, resolve_ip()):
        _deny_event(reason="ip", key_prefix=ctx.key_prefix, status_code=403)
        raise ForbiddenError("request blocked by API key IP rules")
    return ctx


def api_key_required(request: Request, db: Session = Depends(get_db)) -> KeyContext:
    """Authenticate `Authorization: Bearer` / `x-api-key` into a KeyContext."""
    raw = parse_bearer(request.headers.get("authorization"), request.headers.get("x-api-key"))
    return finish_key_context(
        authenticate(db, raw) if raw else None, raw, lambda: policy_client_ip(request),
    )
