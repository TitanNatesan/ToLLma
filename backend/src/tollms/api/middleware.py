"""Shared HTTP entrypoint middleware (PY-06).

Single home for the ``csrf_protection`` + ``security_headers`` + ``access_log``
middleware and the
``admin_actor`` helper previously duplicated across ``tollms.main``,
``apps.platform_app.main`` and ``apps.gateway_app.main``.

Per-app divergences are preserved via parameters — not unified away:

- gateway ``Permissions-Policy`` omits the trailing ``geolocation=()`` and its
  HSTS value spells ``includeSubdomains`` (lowercase ``d``);
- gateway ``access_log`` neither tracks ``admin_activity`` nor emits
  ``admin.read`` events (``emit_admin_events=False``).

Registration order is the caller's responsibility: call
:func:`add_csrf_protection` first, then :func:`add_security_headers` before
:func:`add_access_log` (as the original ``@app.middleware`` blocks did — last
registered runs outermost). CSRF runs innermost so its 403 denies still
pass through the security headers and the access log on the way out.
"""

import logging
import time
import uuid

from fastapi import FastAPI, Request

from tollms.core.config import effective_allowed_origins, get_settings, normalize_origin
from tollms.core.security import ACCESS_COOKIE, REFRESH_COOKIE, decode_token

DEFAULT_PERMISSIONS_POLICY = "camera=(), microphone=(), geolocation=()"
GATEWAY_PERMISSIONS_POLICY = "camera=(), microphone=(), geolocation()"
DEFAULT_HSTS_VALUE = "max-age=31536000; includeSubDomains"
GATEWAY_HSTS_VALUE = "max-age=31536000; includeSubdomains"


def admin_actor(request: Request) -> str:
    """User id behind an admin read, best-effort. Never raises (audit only)."""
    try:
        token: str | None = None
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            token = auth[7:].strip() or None
        if token is None:
            token = request.cookies.get(ACCESS_COOKIE)
        payload = decode_token(token) if token else None
        if payload is not None and payload.get("type") == "access":
            return str(payload.get("sub") or "anonymous")
    except Exception:
        logging.getLogger(__name__).warning("admin actor decode failed", exc_info=True)
    return "anonymous"


# Pre-PY-06 private name used by the app mains.
_admin_actor = admin_actor


def add_security_headers(
    app: FastAPI,
    *,
    permissions_policy: str = DEFAULT_PERMISSIONS_POLICY,
    hsts_value: str = DEFAULT_HSTS_VALUE,
):
    """Register the shared ``security_headers`` HTTP middleware on *app*."""

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = permissions_policy
        if get_settings().environment == "prod":
            response.headers["Strict-Transport-Security"] = hsts_value
        if request.url.path.startswith("/api/") or request.url.path.startswith("/v1/"):
            response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
        return response

    return security_headers


def add_access_log(app: FastAPI, *, logger: logging.Logger, emit_admin_events: bool = True):
    """Register the shared ``access_log`` HTTP middleware on *app*.

    ``emit_admin_events=True`` (monolith + platform) tracks
    ``admin_activity`` and emits ``admin.read`` observability events for
    ``/api/admin`` reads. The gateway passes ``False`` and keeps its
    lighter log-only shape.
    """
    if not emit_admin_events:

        @app.middleware("http")
        async def access_log(request: Request, call_next):
            request_id = uuid.uuid4().hex[:8]
            start = time.monotonic()
            try:
                response = await call_next(request)
                logger.info(
                    "%s %s %s -> %s %.0fms",
                    request_id, request.method, request.url.path,
                    response.status_code, (time.monotonic() - start) * 1000,
                )
                return response
            except Exception:
                logger.exception("%s %s %s failed", request_id, request.method, request.url.path)
                raise

        return access_log

    from tollms.services.admin import activity as admin_activity
    from tollms.services.observability.events import emit as emit_event

    @app.middleware("http")
    async def access_log(request: Request, call_next):  # noqa: F811
        request_id = uuid.uuid4().hex[:8]
        start = time.monotonic()
        admin_activity.request_started()
        try:
            response = await call_next(request)
            logger.info(
                "%s %s %s -> %s %.0fms ua=%s",
                request_id, request.method, request.url.path,
                response.status_code, (time.monotonic() - start) * 1000,
                request.headers.get("user-agent", "?")[:80],
            )
            if request.url.path.startswith("/api/admin"):
                emit_event(
                    "admin.read",
                    user_id=_admin_actor(request),
                    method=request.method,
                    path=request.url.path,
                    status=response.status_code,
                )
            return response
        except Exception:
            logger.exception("%s %s %s failed", request_id, request.method, request.url.path)
            raise
        finally:
            admin_activity.request_finished()

    return access_log


# --- CSRF: Origin/Referer allowlist for cookie-authenticated writes (BE-17) ---
# SameSite=Lax is necessary but not sufficient (top-level GET navigations and
# same-site subdomains still send cookies): state-changing requests that carry
# a session cookie must also present an allowed Origin (else Referer origin).
# Pure-Bearer callers are exempt — a cross-origin attacker cannot set the
# Authorization header (CORS preflight) — as are safe methods and requests
# without session cookies (covers public routes + API clients sending the
# refresh token in the JSON body). Requests with neither Origin nor Referer
# (curl, TestClient, non-browser clients) are allowed: browsers always send
# Origin on cookie-bearing POSTs, so real CSRF still carries a checkable,
# foreign Origin. Multipart uploads and export POSTs are covered because the
# check keys on cookies + method, not on custom headers.
_CSRF_STATE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

# Unauthenticated public auth endpoints: no session to forge yet, so the check
# would only break legitimate signups/logins. Refresh + logout are
# authenticated session operations and stay enforced.
_CSRF_PUBLIC_EXEMPT = frozenset(
    {
        "/auth/signup",
        "/auth/login",
        "/auth/forgot-password",
        "/auth/reset-password",
    }
)


def _csrf_allowed_origins() -> set[str]:
    """Allowed request origins: the shared CORS allowlist
    (``effective_allowed_origins``) so localhost dev keeps working."""
    return set(effective_allowed_origins(get_settings()))


def _csrf_origin_of_referer(referer: str) -> str | None:
    """Origin (scheme://host[:port]) parsed from a Referer URL, else None."""
    from urllib.parse import urlparse

    try:
        parts = urlparse((referer or "").strip())
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}"


def add_csrf_protection(app: FastAPI):
    """Register the shared ``csrf_protection`` HTTP middleware on *app*."""

    from datetime import datetime, timezone

    from fastapi.responses import JSONResponse

    @app.middleware("http")
    async def csrf_protection(request: Request, call_next):
        if request.method.upper() not in _CSRF_STATE_METHODS:
            return await call_next(request)
        if request.headers.get("authorization", "").lower().startswith("bearer "):
            return await call_next(request)
        if ACCESS_COOKIE not in request.cookies and REFRESH_COOKIE not in request.cookies:
            return await call_next(request)
        if request.url.path in _CSRF_PUBLIC_EXEMPT:
            return await call_next(request)
        allowed = _csrf_allowed_origins()
        origin = normalize_origin(request.headers.get("origin") or "")
        if origin:
            ok = origin in allowed
            source = f"origin={origin}"
        else:
            referer_origin = _csrf_origin_of_referer(request.headers.get("referer") or "")
            if not referer_origin:
                return await call_next(request)
            ok = referer_origin in allowed
            source = f"referer-origin={referer_origin}"
        if ok:
            return await call_next(request)
        logging.getLogger(__name__).warning(
            "csrf denied: %s %s %s", request.method, request.url.path, source
        )
        return JSONResponse(
            status_code=403,
            content={
                "success": False,
                "error": {
                    "code": "FORBIDDEN",
                    "message": "origin not allowed",
                    "retryable": False,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                },
            },
        )

    return csrf_protection
