"""Circuit breaker + bounded retry + provider timeouts for gateway calls.

Single-process in-process state (mirrors the generation manager's documented
assumption); Valkey is not needed — breaker state is advisory and rebuilds
from live traffic after a restart. Every helper fails open except the open
breaker itself, which fail-closes with a retryable 502.

Rules:
* Provider-specific timeouts via :func:`provider_timeout`.
* Bounded retries via :func:`run_with_retry`: only safe errors
  (TIMEOUT, RATE_LIMITED from upstream, MODEL_UNAVAILABLE) and NEVER after
  streaming bytes reached the client (``stream_started=True`` disables all
  retries). Local policy denies (429 TooManyRequests) and auth/not-found/
  validation errors never retry.
* Breaker via :func:`guarded_call`: closed -> open after N consecutive
  provider-caused failures; open fail-closes for ``OPEN_TTL`` seconds, then
  half-open allows one probe (success closes, failure re-opens).
"""

import asyncio
import logging
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from tollms.core.exceptions import (
    ApplicationException,
    AuthenticationError,
    ErrorCode,
    ForbiddenError,
    ModelNotFoundError,
    ModelUnavailableError,
    NotFoundError,
    ProviderError,
    TooManyRequestsError,
    ValidationError,
    classify_provider_failure,
)
from tollms.services.observability.events import emit, incr_counter

logger = logging.getLogger(__name__)

__all__ = [
    "provider_timeout",
    "is_retryable_error",
    "run_with_retry",
    "allow",
    "on_success",
    "on_failure",
    "describe",
    "reset_for_tests",
    "guarded_call",
    "interrupted_envelope",
    "INTERRUPTED_CODE",
    "RETRYABLE_CODES",
    "FAILURE_THRESHOLD",
    "OPEN_TTL_SECONDS",
]

# Errors safe to retry: the request never produced a client-visible effect,
# so a bounded replay cannot double-deliver. Generic PROVIDER_ERROR stays out:
# unclassified failures are not proven safe.
RETRYABLE_CODES = frozenset({
    ErrorCode.TIMEOUT,
    ErrorCode.RATE_LIMITED,
    ErrorCode.MODEL_UNAVAILABLE,
})

# Local policy denials share the RATE_LIMITED code but must never retry:
# re-issuing a denied request burns budget and hammers Valkey.
_NEVER_RETRY_TYPES = (
    TooManyRequestsError,
    AuthenticationError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
    ModelNotFoundError,
)

# Failures that count toward tripping the breaker: provider-side health
# signals only. Client errors (4xx/auth/validation) never trip it.
_BREAKER_CODES = frozenset({
    ErrorCode.TIMEOUT,
    ErrorCode.MODEL_UNAVAILABLE,
    ErrorCode.PROVIDER_ERROR,
    ErrorCode.STREAM_INTERRUPTED,
})

FAILURE_THRESHOLD = 5
OPEN_TTL_SECONDS = 30.0
MAX_ATTEMPTS = 3
RETRY_BASE_DELAY = 0.2
RETRY_MAX_DELAY = 2.0

# Per-family request timeouts (seconds). Chat/streaming adapters use these
# via the factory; media polling keeps its own deadline. Bedrock/Vertex run
# slower on average, so they get headroom; everything else stays at the
# historical 120s default.
_PROVIDER_TIMEOUTS: dict[str, float] = {
    "OPENAI": 120.0,
    "ANTHROPIC_MESSAGES": 120.0,
    "GEMINI": 180.0,
    "VERTEX_AI": 180.0,
    "BEDROCK_CONVERSE": 300.0,
    "CUSTOM": 120.0,
}
_DEFAULT_TIMEOUT = 120.0

INTERRUPTED_CODE = "STREAM_INTERRUPTED"


def provider_timeout(provider_type: str | None) -> float:
    """Request timeout for a provider family. Unknown families get 120s."""
    if not provider_type:
        return _DEFAULT_TIMEOUT
    return _PROVIDER_TIMEOUTS.get(str(provider_type).upper(), _DEFAULT_TIMEOUT)


def is_retryable_error(exc: BaseException, *, stream_started: bool = False) -> bool:
    """True only when a retry is proven safe. Never raises."""
    if stream_started:
        return False  # bytes already delivered: a retry would double-deliver
    try:
        if isinstance(exc, _NEVER_RETRY_TYPES):
            return False
        classified = classify_provider_failure(exc)
        return classified.code in RETRYABLE_CODES
    except Exception:
        logger.warning("breaker: retry classification failed", exc_info=True)
        return False


async def run_with_retry(
    call: Callable[[], Awaitable[Any]],
    *,
    max_attempts: int = MAX_ATTEMPTS,
    base_delay: float = RETRY_BASE_DELAY,
    stream_started: bool = False,
    provider_key: str | None = None,
) -> Any:
    """Bounded retry around one provider call. Never retries unsafe errors."""
    attempts = max(1, int(max_attempts or 1))
    last: BaseException | None = None
    for attempt in range(1, attempts + 1):
        try:
            return await call()
        except Exception as exc:
            last = exc
            if attempt >= attempts or not is_retryable_error(exc, stream_started=stream_started):
                raise
            delay = min(RETRY_MAX_DELAY, base_delay * (2 ** (attempt - 1)))
            logger.info(
                "breaker: retry %d/%d for %s (%s)",
                attempt, attempts, provider_key or "unknown", type(exc).__name__,
            )
            incr_counter("gateway.retry", {"provider": provider_key or "unknown"})
            if delay > 0:
                await asyncio.sleep(delay)
    if last is not None:
        raise last
    raise ProviderError("gateway call failed")


@dataclass
class _Breaker:
    failures: int = 0
    state: str = "closed"  # closed | open | half-open
    opened_at: float | None = None


_BREAKERS: dict[str, _Breaker] = {}
_LOCK = threading.Lock()


def _breaker_for(key: str) -> _Breaker:
    breaker = _BREAKERS.get(key)
    if breaker is None:
        breaker = _Breaker()
        _BREAKERS[key] = breaker
    return breaker


def allow(provider_key: str | None) -> bool:
    """True when a call may proceed. Open breakers fail closed until the TTL
    lapses, then exactly one half-open probe is admitted. Never raises."""
    if not provider_key:
        return True
    try:
        with _LOCK:
            breaker = _breaker_for(provider_key)
            if breaker.state == "closed":
                return True
            opened = breaker.opened_at or 0.0
            if (time.monotonic() - opened) < OPEN_TTL_SECONDS:
                return False
            breaker.state = "half-open"  # TTL lapsed: admit one probe
            return True
    except Exception:
        logger.warning("breaker: allow check failed", exc_info=True)
        return True


def on_success(provider_key: str | None) -> None:
    """A completed call closes the breaker. Never raises."""
    if not provider_key:
        return
    try:
        with _LOCK:
            breaker = _breaker_for(provider_key)
            breaker.failures = 0
            breaker.state = "closed"
            breaker.opened_at = None
    except Exception:
        logger.warning("breaker: success record failed", exc_info=True)


def on_failure(provider_key: str | None, exc: BaseException | None = None) -> None:
    """A provider-caused failure counts toward tripping. Client errors and
    local policy denies never trip the breaker. Never raises."""
    if not provider_key:
        return
    try:
        if exc is not None:
            if isinstance(exc, _NEVER_RETRY_TYPES):
                return
            if classify_provider_failure(exc).code not in _BREAKER_CODES:
                return
        with _LOCK:
            breaker = _breaker_for(provider_key)
            breaker.failures += 1
            if breaker.state == "half-open" or breaker.failures >= FAILURE_THRESHOLD:
                if breaker.state != "open":
                    logger.warning(
                        "breaker: circuit open for %s after %d failures",
                        provider_key, breaker.failures,
                    )
                    emit("gateway.breaker_open", provider_key=provider_key)
                    incr_counter("gateway.breaker_open", {"provider": provider_key})
                breaker.state = "open"
                breaker.opened_at = time.monotonic()
    except Exception:
        logger.warning("breaker: failure record failed", exc_info=True)


def describe(provider_key: str | None) -> dict[str, Any]:
    """Breaker snapshot for the reliability read endpoint. Never raises."""
    if not provider_key:
        return {"state": "closed", "failures": 0, "open": False}
    try:
        with _LOCK:
            breaker = _breaker_for(provider_key)
            state = breaker.state
            if state == "open" and (time.monotonic() - (breaker.opened_at or 0.0)) >= OPEN_TTL_SECONDS:
                state = "half-open"  # read view: TTL lapsed, probe admissible
            return {
                "state": state,
                "failures": breaker.failures,
                "open": state == "open",
                "opened_at": breaker.opened_at,
                "threshold": FAILURE_THRESHOLD,
                "open_ttl_seconds": OPEN_TTL_SECONDS,
            }
    except Exception:
        logger.warning("breaker: describe failed", exc_info=True)
        return {"state": "closed", "failures": 0, "open": False}


def reset_for_tests(provider_key: str | None = None) -> None:
    """Clear breaker state (tests only)."""
    with _LOCK:
        if provider_key is None:
            _BREAKERS.clear()
        else:
            _BREAKERS.pop(provider_key, None)


async def guarded_call(
    call: Callable[[], Awaitable[Any]],
    *,
    provider_key: str | None = None,
    max_attempts: int = MAX_ATTEMPTS,
    stream_started: bool = False,
) -> Any:
    """Breaker guard + bounded retry around one provider call.

    Open breakers fail closed with a retryable 502 (MODEL_UNAVAILABLE); every
    other path preserves the provider error taxonomy untouched.
    """
    if not allow(provider_key):
        raise ModelUnavailableError(
            f"provider {provider_key} temporarily unavailable (circuit open)"
        )
    try:
        result = await run_with_retry(
            call, max_attempts=max_attempts,
            stream_started=stream_started, provider_key=provider_key,
        )
    except Exception as exc:
        on_failure(provider_key, exc)
        raise
    on_success(provider_key)
    return result


def interrupted_envelope(trace_id: str | None = None) -> dict[str, Any]:
    """SSE-drop interrupt envelope: retryable, id-correlated, content-free."""
    return {
        "event": "interrupted",
        "code": INTERRUPTED_CODE,
        "retryable": True,
        "trace_id": trace_id or "",
    }
