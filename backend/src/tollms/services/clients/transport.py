"""Shared transport for the gateway -> provider-runtime/platform/workspace clients.

RequestContext headers (``X-Request-ID`` / ``X-Deadline-Ms`` /
``X-Service-Name`` / ``X-Service-Version``) follow INTER_SERVICE_CONTRACTS §3.
Base URLs come from the environment (``core.config.Settings`` is the deployed
config surface and lives outside the gateway file set, so env is read here
directly): PROVIDER_RUNTIME_BASE_URL, PLATFORM_BASE_URL, WORKSPACE_BASE_URL
— all unset, which selects the same-process fallback in every
client.
"""

import logging
import os
import time
from typing import Any

import httpx

from tollms import __version__ as SERVICE_VERSION

logger = logging.getLogger(__name__)

SERVICE_NAME = "gateway"

_INTERNAL_TIMEOUT_S = 50.0


# Canonical service name -> env names in precedence order (canonical first).
_BASE_URL_ENV: dict[str, tuple[str, ...]] = {
    "provider_runtime": ("PROVIDER_RUNTIME_BASE_URL",),
    "platform": ("PLATFORM_BASE_URL", "PLATFORM_WORKSPACE_BASE_URL"),
    "workspace": ("WORKSPACE_BASE_URL", "PLATFORM_WORKSPACE_BASE_URL"),
}


def base_url(service: str) -> str | None:
    """Internal base URL for ``provider_runtime``/``platform``/``workspace``.

    Returns None when unset (same-process).
    Effective mode (same-process vs http-cut) is logged once at startup by the
    lifespan seam-visibility line; a set URL does not guarantee the HTTP path —
    CUTOVER-only callers (platform ``check_pools``, workspace
    ``enqueue_promptlog``) ignore it until their contract exists, and
    provider-runtime additionally needs a broker-minted ``credential_ref``.
    """
    for env_name in _BASE_URL_ENV.get(service, (f"{service.upper()}_BASE_URL",)):
        value = os.environ.get(env_name, "").strip()
        if value:
            return value
    return None


def service_headers(
    *,
    request_id: str,
    deadline_ms: int | None = None,
    idempotency_key: str | None = None,
    session_key: str | None = None,
) -> dict[str, str]:
    """§3 propagation headers + the service identity token when configured.

    Never carries user key material. When ``INTERNAL_SERVICE_TOKEN`` is set
    (HTTP-cut), every gateway -> provider-runtime/platform/workspace
    call authenticates as the gateway service via ``Authorization: Bearer``;
    unset (same-process) sends no token and the platform/workspace
    gates fail closed server-side.
    """
    headers = {
        "X-Request-ID": request_id,
        "X-Service-Name": SERVICE_NAME,
        "X-Service-Version": SERVICE_VERSION,
    }
    token = os.environ.get("INTERNAL_SERVICE_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if deadline_ms is not None:
        headers["X-Deadline-Ms"] = str(max(1, int(deadline_ms)))
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key[:128]
    if session_key:
        headers["X-Tollma-Session-Key"] = session_key[:128]
    return headers


async def internal_post(
    service: str,
    path: str,
    *,
    request_id: str,
    payload: dict,
    deadline_ms: int | None = None,
    idempotency_key: str | None = None,
) -> dict:
    """POST one contract-shaped body to a sibling internal service.

    Only called when the service base URL is set (``PROVIDER_RUNTIME_BASE_URL`` /
    ``PLATFORM_BASE_URL`` / ``WORKSPACE_BASE_URL``).
    50s SLO (§3 unary reads/appends); any transport or shape error raises,
    and every caller treats that as fail-per-§3-polarity. Never logs payload
    bodies.
    """
    base = base_url(service)
    assert base is not None, f"{service} base URL is not configured"
    started = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=_INTERNAL_TIMEOUT_S) as client:
            response = await client.post(
                base.rstrip("/") + path,
                json=payload,
                headers=service_headers(
                    request_id=request_id,
                    deadline_ms=deadline_ms,
                    idempotency_key=idempotency_key,
                ),
            )
        response.raise_for_status()
        body = response.json()
        return body if isinstance(body, dict) else {}
    finally:
        logger.debug(
            "internal %s %s took %.0fms",
            service, path, (time.monotonic() - started) * 1000,
        )


def run_blocking(coro: Any) -> Any:
    """Run a client coroutine from sync code, loop-safe.

    ``asyncio.run`` when no loop is running; otherwise a fresh thread with its
    own loop (sync gateway paths execute under a running loop in HTTP-cut).
    Only used by the HTTP-cut branches (unreached while no base URL is set).
    """
    import asyncio

    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    result: dict[str, Any] = {}
    error: list[BaseException] = []

    def _target() -> None:
        try:
            result["value"] = asyncio.run(coro)
        except BaseException as exc:  # noqa: BLE001
            error.append(exc)

    import threading

    worker = threading.Thread(target=_target, name="internal-client", daemon=True)
    worker.start()
    worker.join(timeout=_INTERNAL_TIMEOUT_S + 5.0)
    if error:
        raise error[0]
    return result.get("value")
