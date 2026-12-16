"""Auth abuse protection: Valkey fixed-window rate limiter + login lockout.

Fail CLOSED: every helper denies with 503 when Valkey is unreachable, since
sessions already require Valkey. Audit logs never carry passwords, tokens,
credentials or keys — only scopes, counters and non-reversible digests.

Reuse: the verification-resend path applies its own fixed-window cooldown
(`auth:resend-cooldown` scope) via `check_fixed_window`, with no changes
to this module.
"""

import hashlib
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import Depends, Request
from redis.asyncio import Redis

from tollms.core.config import get_settings
from tollms.core.exceptions import ServiceUnavailableError, TooManyRequestsError

logger = logging.getLogger(__name__)


# --- ports (PY-04): core never imports tollms.services -----------------------
# Valkey access is injected by the api layer (tollms.api.lifespan.
# configure_core_ports). The allowed direction is services->core, never
# core->services. Unwired core fails CLOSED (503), same as Valkey-down.
RateLimitClientProvider = Callable[[], Awaitable["Redis | None"]]

_client_provider: RateLimitClientProvider | None = None


def configure_rate_limit_client(provider: RateLimitClientProvider) -> None:
    """Inject the Valkey client provider (services.cache manager)."""
    global _client_provider
    _client_provider = provider


def reset_rate_limit_client() -> None:
    """Drop the injected provider (tests)."""
    global _client_provider
    _client_provider = None


def _key(section: str, identifier: str) -> str:
    # Mirrors the services.cache.keys layout (`tollma:<section>:...`);
    # duplicated here so core stays import-free. The canonical registry lives
    # in services/cache/keys.py; the wire format must not drift.
    return f"tollma:{section}:{identifier}"


def _auth_rate_limit_key(scope: str, identifier: str) -> str:
    safe = "".join(c if c.isalnum() or c in "-_:. " else "_" for c in identifier).strip()
    return _key("ratelimit", f"{scope}:{safe or 'unknown'}")


def _login_attempts_key(digest: str) -> str:
    return _key("login_attempts", digest)


def client_ip(request: Request) -> str:
    """Best-effort client IP for rate-limit keying. Never trusted for auth decisions.

    X-Forwarded-For is honored only behind a trusted direct peer (same rule
    as `sessions.gateway_client_ip`): an untrusted peer must not rotate the
    flood-guard/lockout bucket by forging XFF. Falls back to "unknown" when
    no peer identity exists.
    """
    from tollms.core.sessions import gateway_client_ip

    return gateway_client_ip(request) or "unknown"


async def _client_or_raise() -> Redis:
    """Valkey client or fail-closed 503. Never returns None, never leaks details."""
    try:
        provider = _client_provider
        client = await provider() if provider is not None else None
    except Exception:
        logger.exception("auth limiter: Valkey resolution failed, denying")
        raise ServiceUnavailableError("authentication temporarily unavailable") from None
    if client is None:
        logger.error("auth limiter: Valkey unavailable, denying auth path")
        raise ServiceUnavailableError("authentication temporarily unavailable")
    return client


async def _window_incr(client: Redis, key: str, window_seconds: int) -> tuple[int, int]:
    """INCR + first-write EXPIRE. Returns (count, ttl_seconds)."""
    try:
        pipe = client.pipeline(transaction=True)
        pipe.incr(key)
        pipe.expire(key, window_seconds, nx=True)
        pipe.ttl(key)
        count, _, ttl = await pipe.execute()
        return int(count), int(ttl)
    except Exception:
        logger.exception("auth limiter: Valkey command failed, denying")
        raise ServiceUnavailableError("authentication temporarily unavailable") from None


async def check_fixed_window(*, key: str, limit: int, window_seconds: int, scope: str) -> None:
    """Allow, or raise 429 with Retry-After (503 when Valkey is down)."""
    client = await _client_or_raise()
    count, ttl = await _window_incr(client, key, window_seconds)
    if count > limit:
        retry_after = ttl if ttl and ttl > 0 else window_seconds
        logger.warning("rate limit exceeded: scope=%s count=%d", scope, count)
        raise TooManyRequestsError(
            "too many requests, please try again later", retry_after=retry_after
        )


def principal_limit(
    scope: str, *, max_attempts: int = 20, window_seconds: int = 60
) -> Any:
    """FastAPI dependency factory: fixed-window limit per authenticated principal.

    Keyed by the authenticated user id (never IP), so rotating source IPs does
    not widen the bucket. Fail-closed: 503 when Valkey is unavailable; 429 +
    Retry-After when the window is exceeded.
    """

    from tollms.core.dependencies import require_active_user

    async def _dependency(user: Any = Depends(require_active_user)) -> None:
        principal = str(getattr(user, "id", "") or "")
        if not principal:
            raise ServiceUnavailableError("authentication temporarily unavailable")
        await check_fixed_window(
            key=_auth_rate_limit_key(scope, principal),
            limit=max_attempts,
            window_seconds=window_seconds,
            scope=scope,
        )

    return _dependency


def limit(scope: str, *, max_attempts: int | None = None, window_seconds: int | None = None) -> Any:
    """FastAPI dependency factory: fixed-window limit per scope + client IP."""

    async def _dependency(request: Request) -> None:
        settings = get_settings()
        await check_fixed_window(
            key=_auth_rate_limit_key(scope, client_ip(request)),
            limit=settings.auth_rate_limit_attempts if max_attempts is None else max_attempts,
            window_seconds=(
                settings.auth_rate_limit_window_seconds
                if window_seconds is None
                else window_seconds
            ),
            scope=scope,
        )

    return _dependency


def _attempt_digest(email: str, ip: str | None) -> str:
    return hashlib.sha256(f"{email.strip().lower()}|{(ip or 'unknown')[:64]}".encode()).hexdigest()


async def check_login_lockout(email: str, ip: str | None) -> None:
    """Raise 429 while the email+IP pair is locked (503 when Valkey is down)."""
    settings = get_settings()
    client = await _client_or_raise()
    key = _login_attempts_key(_attempt_digest(email, ip))
    try:
        raw = await client.get(key)
        ttl = await client.ttl(key)
    except Exception:
        logger.exception("auth limiter: lockout read failed, denying")
        raise ServiceUnavailableError("authentication temporarily unavailable") from None
    count = 0
    if raw is not None:
        try:
            count = int(raw)
        except (TypeError, ValueError):
            logger.warning("auth limiter: unparsable attempt counter, denying")
            raise ServiceUnavailableError("authentication temporarily unavailable") from None
    threshold = max(1, settings.login_max_attempts)
    if count >= threshold:
        retry_after = ttl if isinstance(ttl, int) and ttl > 0 else settings.login_lockout_seconds
        logger.warning("login locked out: attempts=%d retry_after=%d", count, retry_after)
        raise TooManyRequestsError(
            "too many failed login attempts, try again later", retry_after=retry_after
        )


async def record_failed_login(email: str, ip: str | None) -> int:
    """Count a failed attempt. Returns the new total (503 when Valkey is down)."""
    settings = get_settings()
    client = await _client_or_raise()
    key = _login_attempts_key(_attempt_digest(email, ip))
    count, _ = await _window_incr(client, key, settings.login_lockout_seconds)
    threshold = max(1, settings.login_max_attempts)
    if count >= threshold:
        logger.warning(
            "login lockout engaged: attempts=%d lockout=%ds", count, settings.login_lockout_seconds
        )
    else:
        logger.info("login failed: attempts=%d", count)
    return count


async def clear_failed_logins(email: str, ip: str | None) -> None:
    """Reset the counter after a successful login. Best-effort; never raises."""
    try:
        provider = _client_provider
        client = await provider() if provider is not None else None
        if client is not None:
            await client.delete(_login_attempts_key(_attempt_digest(email, ip)))
    except Exception:
        logger.warning("auth limiter: attempt reset failed", exc_info=True)
