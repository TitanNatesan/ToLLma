"""Login session cookies (browser contract). Canonical home (PY-01).

Routers own shapes and flow; cookie mechanics live here so no router
imports a private helper from another router.
"""

from fastapi import Response

from tollms.core.config import get_settings
from tollms.core.security import ACCESS_COOKIE, REFRESH_COOKIE, SESSION_COOKIE


def _cookie_flags() -> dict:
    secure = get_settings().environment == "prod"
    return {"httponly": True, "samesite": "lax", "secure": secure, "path": "/"}


def set_session_cookies(response: Response, access: str, refresh: str) -> None:
    settings = get_settings()
    flags = _cookie_flags()
    response.set_cookie(ACCESS_COOKIE, access, max_age=settings.access_token_minutes * 60, **flags)
    response.set_cookie(REFRESH_COOKIE, refresh, max_age=settings.refresh_token_days * 86400, **flags)
    # SESSION_COOKIE is a JS-readable presence marker only (value "1", no
    # httponly): the frontend reads it via document.cookie to detect a
    # session; it carries no credential, unlike the token cookies above.
    response.set_cookie(SESSION_COOKIE, "1", max_age=settings.refresh_token_days * 86400,
                        samesite="lax", secure=flags["secure"], path="/")
