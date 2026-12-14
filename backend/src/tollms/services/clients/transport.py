"""Shared transport for the gateway -> provider-runtime/platform/workspace clients.

RequestContext headers (``X-Request-ID`` / ``X-Deadline-Ms`` /
``X-Service-Name`` / ``X-Service-Version``) follow INTER_SERVICE_CONTRACTS §3.
Base URLs come from the environment (``core.config.Settings`` is the deployed
config surface and lives outside the gateway file set, so env is read here
directly): PROVIDER_RUNTIME_BASE_URL, PLATFORM_BASE_URL, WORKSPACE_BASE_URL
— all unset, which selects the same-process fallback in every
client.

HTTP clients are pooled instead of constructed per call: one
``httpx.AsyncClient`` per running event loop (an httpx client is bound to the
loop that created it), and one shared background loop for sync seam callers
(``run_blocking``), so keep-alive connections survive across calls. Measured
effect (PT-01): a fresh client per call roughly doubles p50 versus a shared
client. Timeouts stay explicit per request (50 s unary SLO, §3) and no retry
loop is added.
"""

import asyncio
import atexit
import logging
import os
import threading
import time
import weakref
from concurrent.futures import TimeoutError as FutureTimeoutError
from typing import Any

import httpx

from tollms import __version__ as SERVICE_VERSION

logger = logging.getLogger(__name__)

SERVICE_NAME = "gateway"

_INTERNAL_TIMEOUT_S = 50.0

# Pooled-connection limits. Keep-alive expiry sits under uvicorn's 5 s
# keep-alive timeout so the client drops an idle connection before the server
# does (avoids reusing a connection the server already closed).
_LIMITS = httpx.Limits(
    max_connections=100, max_keepalive_connections=20, keepalive_expiry=4.0
)

_clients_lock = threading.Lock()
# An httpx client owns loop-bound sockets and locks, so it cannot be a process
# singleton; weak keys let a loop's client go away with the loop.
_async_clients: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, httpx.AsyncClient] = (
    weakref.WeakKeyDictionary()
)


def _async_client() -> httpx.AsyncClient:
    """The pooled ``AsyncClient`` for the running loop (created lazily)."""
    loop = asyncio.get_running_loop()
    with _clients_lock:
        client = _async_clients.get(loop)
        if client is None or client.is_closed:
            client = httpx.AsyncClient(timeout=_INTERNAL_TIMEOUT_S, limits=_LIMITS)
            _async_clients[loop] = client
        return client


def pooled_client() -> httpx.AsyncClient:
    """Public pooled ``AsyncClient`` for the running loop (BE-12).

    Same pool as the internal seams: 50 s default timeout (per-request
    ``timeout=`` overrides), keep-alive expiry 4 s (under uvicorn 5 s).
    External callers (guardrails, ocr, embeddings, auth) pass their own
    per-request timeout; test ``MockTransport`` flows through
    ``httpx.AsyncClient`` construction, so monkeypatching still applies.
    """
    return _async_client()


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
        response = await _async_client().post(
            base.rstrip("/") + path,
            json=payload,
            headers=service_headers(
                request_id=request_id,
                deadline_ms=deadline_ms,
                idempotency_key=idempotency_key,
            ),
            timeout=_INTERNAL_TIMEOUT_S,
        )
        response.raise_for_status()
        body = response.json()
        return body if isinstance(body, dict) else {}
    finally:
        logger.debug(
            "internal %s %s took %.0fms",
            service, path, (time.monotonic() - started) * 1000,
        )


_loop_lock = threading.Lock()
_loop: asyncio.AbstractEventLoop | None = None
_loop_thread: threading.Thread | None = None


def _shared_loop() -> asyncio.AbstractEventLoop:
    """One lazily started daemon loop that all sync seam callers submit to.

    Reusing it (instead of a fresh thread + loop per call) keeps the pooled
    ``AsyncClient`` and its keep-alive connections alive across calls.
    """
    global _loop, _loop_thread
    if _loop is not None and _loop_thread is not None and _loop_thread.is_alive():
        return _loop
    with _loop_lock:
        if _loop is None or _loop_thread is None or not _loop_thread.is_alive():
            _loop = asyncio.new_event_loop()
            _loop_thread = threading.Thread(
                target=_loop.run_forever, name="internal-client-loop", daemon=True
            )
            _loop_thread.start()
        return _loop


def _run_private_thread(coro: Any) -> Any:
    """Last-resort driver for callers already on the shared loop (no deadlock)."""
    result: dict[str, Any] = {}
    error: list[BaseException] = []

    async def _with_client_cleanup() -> Any:
        try:
            return await coro
        finally:
            # The fallback loop is private to this call: drop and close the
            # client it created so the registry cannot leak one per call.
            loop = asyncio.get_running_loop()
            with _clients_lock:
                client = _async_clients.pop(loop, None)
            if client is not None:
                await client.aclose()

    def _target() -> None:
        try:
            result["value"] = asyncio.run(_with_client_cleanup())
        except BaseException as exc:  # noqa: BLE001
            error.append(exc)

    worker = threading.Thread(target=_target, name="internal-client", daemon=True)
    worker.start()
    worker.join(timeout=_INTERNAL_TIMEOUT_S + 5.0)
    if error:
        raise error[0]
    return result.get("value")


def run_blocking(coro: Any) -> Any:
    """Run a client coroutine from sync code, loop-safe and loop-reusing.

    The coroutine runs on the shared background loop, so repeated seam calls
    share one loop and one pooled HTTP client (sync gateway paths execute under
    a running loop in HTTP-cut; the old code paid a thread + fresh event loop
    per call). The 50 s unary SLO + 5 s grace bound, exception propagation and
    the return-None-on-timeout behavior are unchanged. Only used by the
    HTTP-cut branches (unreached while no base URL is set).

    The shared loop must never host blocking work (I/O only): a blocking
    coroutine would stall every other sync seam call queued behind it. Each
    sync caller is bounded by the 55 s future timeout.
    """
    loop = _shared_loop()
    if threading.current_thread() is _loop_thread:
        return _run_private_thread(coro)
    future = asyncio.run_coroutine_threadsafe(coro, loop)
    try:
        return future.result(timeout=_INTERNAL_TIMEOUT_S + 5.0)
    except FutureTimeoutError:
        # future.done() means the coroutine itself raised TimeoutError - keep it.
        if future.done():
            raise
        # ponytail: no cancellation; repeated timeouts can exhaust the pool
        # until requests complete; full fix = request cancellation.
        logger.warning("internal client call exceeded the %.0fs bound", _INTERNAL_TIMEOUT_S + 5.0)
        return None


def _shutdown_loop() -> None:
    """Best effort at interpreter exit: close the shared loop's client, stop it."""
    loop = _loop
    if loop is None or not loop.is_running():
        return

    async def _close() -> None:
        with _clients_lock:
            client = _async_clients.pop(loop, None)
        if client is not None:
            await client.aclose()

    try:
        asyncio.run_coroutine_threadsafe(_close(), loop).result(timeout=2.0)
    except Exception:  # noqa: BLE001 - shutdown is best effort
        pass
    finally:
        try:
            loop.call_soon_threadsafe(loop.stop)
        except RuntimeError:
            pass


atexit.register(_shutdown_loop)
