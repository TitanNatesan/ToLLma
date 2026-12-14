"""gateway -> provider-runtime execution client (INTER_SERVICE_CONTRACTS §4-§7).

same-process: provider-runtime does not exist yet, so every call takes the same-process fallback
— the exact in-process adapter path used today (breaker-guarded non-streaming
calls, direct streaming iteration, dispatch for media endpoints). Call sites in
``api/public_gateway/service.py`` and ``api/gateway/service.py`` invoke the
provider ONLY through this module; adapter *construction* (credentials +
``build_adapter``) stays in the api layer until the platform credential broker mints
``credential_ref`` (ADR-11, CUTOVER).

HTTP-cut: set ``PROVIDER_RUNTIME_BASE_URL`` and pass a ``credential_ref`` — execution moves to
``POST /internal/v1/invoke`` with the §3 headers, and responses parse back
into ``ChatResult`` / ``StreamChunk`` per §5-§6 (provider signal preserved in
``provider_status``/``provider_code``, never branched on).
"""

import logging
from collections.abc import AsyncIterator
from typing import Any

from tollms.services.clients.transport import base_url, internal_post

logger = logging.getLogger(__name__)

INVOKE_PATH = "/internal/v1/invoke"

# Money is Decimal-as-string per-1M on the wire (§2); micro-USD stays Valkey-internal.


def invoke_envelope(
    unified: Any,
    *,
    request_id: str,
    deadline_ms: int | None = None,
    credential_ref: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
    service_identity: str = "gateway",
) -> dict[str, Any]:
    """Contract-shaped ``UnifiedProviderRequest`` body (§4).

    Pure: field-for-field from ``UnifiedRequest`` plus the NEW envelope keys
    (``request_id``, ``deadline_ms``, ``credential_ref``, ``service_identity``,
    ``idempotency_key``). ``credential_ref`` is None in same-process (no platform broker
    yet — the HTTP path requires it, see ``_http_ready``).
    """
    return {
        "endpoint": unified.endpoint,
        "model_identifier": unified.model_identifier,
        "messages": [
            {
                "role": message.role,
                "content": message.content,
                "media": [
                    {
                        "kind": part.kind,
                        "mime_type": part.mime_type,
                        "data_b64": part.data_b64,
                    }
                    for part in (message.media or [])
                ],
                "extra": dict(message.extra or {}),
            }
            for message in (unified.messages or [])
        ],
        "stream": bool(unified.stream),
        "system": unified.system,
        "max_tokens": unified.max_tokens,
        "temperature": unified.temperature,
        "top_p": unified.top_p,
        "stop": unified.stop,
        "tools": unified.tools,
        "tool_choice": unified.tool_choice,
        "reasoning_level": unified.reasoning_level,
        "prompt": unified.prompt,
        "media_options": dict(unified.media_options or {}),
        "raw": dict(unified.raw or {}),
        "response_format": unified.response_format,
        "request_id": request_id,
        "deadline_ms": deadline_ms,
        "credential_ref": credential_ref,
        "service_identity": service_identity,
        "idempotency_key": idempotency_key,
    }


def _http_ready(envelope: dict[str, Any]) -> bool:
    """True only when provider-runtime is deployed AND the broker minted a ref (HTTP-cut).

    A set PROVIDER_RUNTIME_BASE_URL alone silently stays same-process until a
    ``credential_ref`` is passed — the startup seam-visibility line logs the
    base URL plus this per-call ref requirement so the silent fallback is visible.
    """
    return base_url("provider_runtime") is not None and envelope.get("credential_ref") is not None


def _armed() -> bool:
    """HTTP-cut armed: provider-runtime is deployed (base URL set)."""
    return base_url("provider_runtime") is not None


def _fail_closed_without_ref(envelope: dict[str, Any]) -> None:
    """Armed topology never runs provider I/O without a broker ref.

    Same-process fallback stays only while no base URL is set (Stage 1).
    Once provider-runtime is deployed, a missing credential_ref raises
    instead of silently executing against gateway-held credentials.
    Carve-out: v1-excluded media endpoints stay same-process until the media
    contract lands (see ``call_endpoint``).
    """
    from tollms.core.exceptions import ServiceUnavailableError

    if _armed() and envelope.get("credential_ref") is None:
        raise ServiceUnavailableError(
            "provider-runtime is armed but no credential_ref was minted"
        )


def _default_deadline_ms(adapter: Any) -> int:
    """Envelope deadline when the caller sets none: adapter family timeout."""
    try:
        family = float(getattr(adapter, "timeout", 120.0) or 120.0)
    except (TypeError, ValueError):
        family = 120.0
    return max(1, int(family * 1000))


async def mint_invoke_ref(
    provider_id: Any, request_id: str | None,
) -> dict[str, Any] | None:
    """Broker-mint one single-use credential ref for an invoke (gateway edge).

    None while HTTP-cut is unarmed (Stage 1: zero behavior change, no Valkey
    touch). Armed: mints via the platform broker; any mint failure propagates
    so the call fails closed instead of running against gateway-held creds.
    """
    if not _armed() or not request_id:
        return None
    from tollms.services.ledger.seams import mint_credential_ref

    ref, expires_at = await mint_credential_ref(provider_id, request_id=request_id)
    return {"ref": ref, "expires_at": expires_at.isoformat()}


def _result_from_wire(body: dict[str, Any]) -> Any:
    """§6 ProviderResponse -> ``ChatResult``. Unknown fields ignored (§2)."""
    from tollms.services.adapters.base import ChatResult

    usage = body.get("usage") or {}
    calls = body.get("tool_calls") or []
    return ChatResult(
        text=body.get("text") or "",
        prompt_tokens=int(usage.get("prompt") or body.get("prompt_tokens") or 0),
        completion_tokens=int(usage.get("completion") or body.get("completion_tokens") or 0),
        total_tokens=int(usage.get("total") or body.get("total_tokens") or 0),
        cache_read_tokens=int(usage.get("cache_read") or 0),
        cache_write_tokens=int(usage.get("cache_write") or 0),
        reasoning_tokens=int(usage.get("reasoning") or 0),
        images=list(body.get("images") or []),
        tool_calls=[dict(call) for call in calls],
        finish_reason=body.get("finish_reason"),
    )


async def chat(
    adapter: Any,
    messages: Any,
    *,
    provider_key: str | None,
    request_id: str | None = None,
    unified: Any = None,
    deadline_ms: int | None = None,
    credential_ref: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
    **kwargs: Any,
) -> Any:
    """Non-streaming provider call (§6). Bounded retries, safe codes only.

    SEAM: ``POST /internal/v1/invoke`` (HTTP-cut, needs provider-runtime app +
    credential_ref). Same-process fallback below is today's path verbatim.
    """
    from tollms.services.reliability import breaker as reliability

    if deadline_ms is None:
        deadline_ms = _default_deadline_ms(adapter)
    envelope = (
        invoke_envelope(
            unified, request_id=request_id or "", deadline_ms=deadline_ms,
            credential_ref=credential_ref, idempotency_key=idempotency_key,
        )
        if unified is not None else None
    )
    if envelope is not None:
        _fail_closed_without_ref(envelope)
    elif _armed():
        from tollms.core.exceptions import ServiceUnavailableError

        raise ServiceUnavailableError(
            "provider-runtime is armed but no invoke envelope was built"
        )
    if envelope is not None and _http_ready(envelope):
        body = await internal_post(
            "provider_runtime", INVOKE_PATH, request_id=envelope["request_id"],
            payload=envelope, deadline_ms=deadline_ms,
            idempotency_key=idempotency_key,
        )
        return _result_from_wire(body)
    return await reliability.guarded_call(
        lambda: adapter.chat(messages, **kwargs),
        provider_key=provider_key,
    )


async def chat_stream(
    adapter: Any,
    messages: Any,
    *,
    request_id: str | None = None,
    unified: Any = None,
    deadline_ms: int | None = None,
    credential_ref: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
    **kwargs: Any,
) -> AsyncIterator[Any]:
    """Streaming provider call (§5 ``ProviderStreamChunk`` SSE events).

    SEAM: ``POST /internal/v1/invoke`` with SSE response (HTTP-cut).
    Same-process fallback below is today's direct iteration verbatim — no
    retry after first byte, cancel propagates as close + Valkey flag (driver).
    """
    if deadline_ms is None:
        deadline_ms = _default_deadline_ms(adapter)
    envelope = (
        invoke_envelope(
            unified, request_id=request_id or "", deadline_ms=deadline_ms,
            credential_ref=credential_ref, idempotency_key=idempotency_key,
        )
        if unified is not None else None
    )
    if envelope is not None:
        _fail_closed_without_ref(envelope)
    elif _armed():
        from tollms.core.exceptions import ServiceUnavailableError

        raise ServiceUnavailableError(
            "provider-runtime is armed but no invoke envelope was built"
        )
    if envelope is not None and _http_ready(envelope):
        family = float(getattr(adapter, "timeout", 120.0) or 120.0)
        secs = min(family, deadline_ms / 1000.0) if deadline_ms is not None else family
        async for chunk in _http_chat_stream(
            envelope, deadline_ms, idempotency_key, timeout_secs=secs
        ):
            yield chunk
        return
    async for chunk in adapter.chat_stream(messages, **kwargs):
        yield chunk


async def _http_chat_stream(
    envelope: dict[str, Any], deadline_ms: int | None, idempotency_key: str | None,
    timeout_secs: float | None = None,
) -> AsyncIterator[Any]:
    """HTTP-cut SSE transport. Unreached until provider-runtime deploys (see ``_http_ready``)."""
    import json

    import httpx

    from tollms.services.clients.transport import pooled_client, service_headers
    from tollms.services.adapters.base import StreamChunk

    base = base_url("provider_runtime")
    assert base is not None
    if timeout_secs is None:
        family = 120.0
        timeout_secs = min(family, deadline_ms / 1000.0) if deadline_ms is not None else family
    client = pooled_client()
    async with client.stream(
        "POST", base.rstrip("/") + INVOKE_PATH, json=envelope,
        headers=service_headers(
            request_id=envelope["request_id"], deadline_ms=deadline_ms,
            idempotency_key=idempotency_key,
        ),
        timeout=httpx.Timeout(max(timeout_secs, 0.001)),
    ) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    return
                try:
                    body = json.loads(data)
                except ValueError:
                    continue
                yield StreamChunk(
                    delta=body.get("delta") or "",
                    prompt_tokens=body.get("prompt_tokens"),
                    completion_tokens=body.get("completion_tokens"),
                    total_tokens=body.get("total_tokens"),
                    cache_read_tokens=body.get("cache_read_tokens"),
                    cache_write_tokens=body.get("cache_write_tokens"),
                    reasoning_tokens=body.get("reasoning_tokens"),
                    images=body.get("images") or [],
                    tool_call_delta=body.get("tool_call_delta"),
                    finish_reason=body.get("finish_reason"),
                )


async def call_endpoint(
    adapter: Any,
    endpoint: str,
    *,
    provider_key: str | None,
    request_id: str | None = None,
    **kwargs: Any,
) -> Any:
    """Media/utility endpoint dispatch (images, video, audio, embeddings).

    SEAM: ``POST /internal/v1/invoke`` with the media ``endpoint`` +
    ``prompt``/``media_options`` (HTTP-cut). Same-process fallback below is
    today's ``dispatch.call_endpoint`` verbatim (breaker-guarded per call).
    """
    from tollms.services.adapters import dispatch as runtime_dispatch

    _ = request_id  # envelope correlation rides the HTTP path in HTTP-cut.
    return await runtime_dispatch.call_endpoint(
        adapter, endpoint, provider_key=provider_key, **kwargs
    )
