"""gateway -> provider-runtime canonical execution client (INTER_SERVICE_CONTRACTS §4-§7).

Production (`PROVIDER_RUNTIME_BASE_URL` set): every provider operation
(chat, streaming chat, embeddings, media/audio, probe) is sent as a full
unified envelope to ``POST /internal/v1/invoke`` / ``POST /internal/v1/probe``
with ``X-Request-ID`` / ``X-Deadline-Ms`` / service headers plus a broker
minted ``credential_ref`` (never raw secrets on the wire).

Offline/test transport (``PROVIDER_RUNTIME_BASE_URL`` unset AND explicit
``PROVIDER_RUNTIME_ALLOW_EMBEDDED=true`` opt-in): the client runs the SAME
canonical execution core (``services.adapters.execution``) in-process with
caller supplied adapter hooks. This exists only for offline/tests and keeps
the module-level ``build_adapter`` / ``decrypted_credentials`` monkeypatch
seams working; missing both the URL and the opt-in fails fast with
``ConfigurationError`` instead of silently executing providers in-process.

Specialized safety/eval/inference boundaries remain intentionally separate
(not provider adapters): guardrail JEV / OpenAI moderation evaluators, Laya,
embd and OCR sidecar clients.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from tollms.services.clients.transport import (
    base_url,
    internal_post,
    service_identity as client_service_identity,
)

logger = logging.getLogger(__name__)

INVOKE_PATH = "/internal/v1/invoke"
PROBE_PATH = "/internal/v1/probe"

# Money is Decimal-as-string per-1M on the wire (§2); micro-USD stays Valkey-internal.


_EMBEDDED_FLAG_ENV = "PROVIDER_RUNTIME_ALLOW_EMBEDDED"
_TRUE_ENV_VALUES = frozenset({"1", "true", "yes", "on"})


def _embedded_allowed() -> bool:
    """Explicit embedded-offline opt-in (env first, then Settings field)."""
    raw = os.environ.get(_EMBEDDED_FLAG_ENV)
    if raw is not None:
        return raw.strip().lower() in _TRUE_ENV_VALUES
    try:
        from tollms.core.config import get_settings

        return bool(getattr(get_settings(), "provider_runtime_allow_embedded", False))
    except Exception:
        return False


def _runtime_mode() -> str:
    """Resolve ``http`` vs explicitly opted-in ``embedded``; fail closed otherwise."""
    if base_url("provider_runtime") is not None:
        return "http"
    if _embedded_allowed():
        return "embedded"
    from tollms.core.config import ConfigurationError

    raise ConfigurationError(
        "PROVIDER_RUNTIME_BASE_URL is required but not set. Set it to the "
        "provider-runtime service URL, or explicitly opt into embedded offline "
        "execution with PROVIDER_RUNTIME_ALLOW_EMBEDDED=true (tests/offline "
        "only). Refusing to run (fail-closed)."
    )


def offline() -> bool:
    """True only when the explicit embedded-offline opt-in is configured.

    Raises ``ConfigurationError`` when ``PROVIDER_RUNTIME_BASE_URL`` is unset
    without ``PROVIDER_RUNTIME_ALLOW_EMBEDDED=true`` — never silently falls
    back to embedded in-process execution.
    """
    return _runtime_mode() == "embedded"


def is_armed() -> bool:
    return _runtime_mode() == "http"


def _armed() -> bool:
    """HTTP-cut armed: provider-runtime is deployed (base URL set)."""
    return _runtime_mode() == "http"


def _b64(value: bytes | bytearray) -> str:
    return base64.b64encode(bytes(value)).decode()


def _wire_media_options(options: dict[str, Any] | None) -> dict[str, Any]:
    """JSON-safe media options: bytes become base64 wire fields."""
    out: dict[str, Any] = {}
    for key, value in (options or {}).items():
        if isinstance(value, (bytes, bytearray)):
            if key in ("image_bytes", "image"):
                out["image_b64"] = _b64(value)
            else:
                out[f"{key}_b64"] = _b64(value)
        elif key == "image_bytes" and isinstance(value, str):
            out["image_b64"] = value
        else:
            out[key] = value
    return out


def invoke_envelope(
    unified: Any,
    *,
    request_id: str,
    deadline_ms: int | None = None,
    credential_ref: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
    service_identity: str | None = None,
    provider_type: str | None = None,
    model_metadata: dict[str, Any] | None = None,
    prompt_cache: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Contract-shaped ``UnifiedProviderRequest`` body (§4 + additive fields)."""
    env_provider_type = provider_type or getattr(unified, "provider_type", None)
    env_metadata = (
        model_metadata
        if model_metadata is not None
        else dict(getattr(unified, "model_metadata", None) or {})
    )
    env_cache = (
        prompt_cache
        if prompt_cache is not None
        else getattr(unified, "prompt_cache", None)
    )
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
                        "filename": getattr(part, "filename", "") or "",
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
        "media_options": _wire_media_options(dict(unified.media_options or {})),
        "raw": dict(unified.raw or {}),
        "response_format": unified.response_format,
        "provider_type": env_provider_type,
        "model_metadata": dict(env_metadata or {}),
        "prompt_cache": env_cache,
        "request_id": request_id,
        "deadline_ms": deadline_ms,
        "credential_ref": credential_ref,
        "service_identity": (service_identity if service_identity is not None
                             else client_service_identity()),
        "idempotency_key": idempotency_key,
    }


def model_metadata(model: Any) -> dict[str, Any]:
    """Wire model metadata/capability flags (no credentials/secrets)."""
    if model is None:
        return {}
    metadata = getattr(model, "metadata_", None) or {}
    return {
        "model_id": getattr(model, "model_id", None),
        "name": getattr(model, "name", None),
        "max_output_tokens": getattr(model, "max_output_tokens", None),
        "supports_image_generation": bool(getattr(model, "supports_image_generation", False)),
        "supports_reasoning": bool(getattr(model, "supports_reasoning", False)),
        "supports_vision": bool(getattr(model, "supports_vision", False)),
        "supports_audio_input": bool(getattr(model, "supports_audio_input", False)),
        "supports_audio_output": bool(getattr(model, "supports_audio_output", False)),
        "supports_video_generation": bool(getattr(model, "supports_video_generation", False)),
        "supports_video_input": bool(metadata.get("supports_video_input", False)),
    }


def caching_payload(plan: Any) -> dict[str, Any] | None:
    """Serialize a CachingPlan (or None) for the runtime envelope."""
    if plan is None:
        return None
    return {
        "enabled": bool(getattr(plan, "enabled", False)),
        "strategy": str(getattr(plan, "strategy", "none")),
        "cache_key": getattr(plan, "cache_key", None),
        "reason": str(getattr(plan, "reason", "unknown")),
    }


def _http_ready(envelope: dict[str, Any]) -> bool:
    """True only when provider-runtime is deployed AND a credential ref exists."""
    return base_url("provider_runtime") is not None and envelope.get("credential_ref") is not None


def _fail_closed_without_ref(envelope: dict[str, Any]) -> None:
    """Armed topology never runs provider I/O without a broker ref."""
    from tollms.core.exceptions import ServiceUnavailableError

    if _armed() and envelope.get("credential_ref") is None:
        raise ServiceUnavailableError(
            "provider-runtime is armed but no credential_ref was minted"
        )


def _default_deadline_ms(adapter: Any, provider_type: str | None = None) -> int:
    """Envelope deadline when the caller sets none: adapter family timeout."""
    try:
        value = getattr(adapter, "timeout", None)
        family = float(value) if value else None
    except (TypeError, ValueError):
        family = None
    if not family:
        try:
            from tollms.services.reliability.breaker import provider_timeout

            family = float(provider_timeout(provider_type))
        except Exception:
            family = 120.0
    return max(1, int(family * 1000))


def _media_deadline_ms(
    adapter: Any,
    endpoint: str,
    provider_type: str | None,
    options: dict[str, Any] | None,
) -> int:
    family_ms = _default_deadline_ms(adapter, provider_type)
    opts = options or {}
    if endpoint == "video/generations":
        try:
            poll_deadline = float(opts.get("deadline") or 900.0)
        except (TypeError, ValueError):
            poll_deadline = 900.0
        return max(family_ms, int(poll_deadline * 1000))
    if endpoint == "audio/transcriptions":
        return max(family_ms, 180_000)
    return family_ms


def _timeout_seconds(deadline_ms: int | None, fallback: float = 120.0) -> float:
    if deadline_ms is None:
        return max(fallback, 0.001)
    return max(deadline_ms / 1000.0, 0.001)


async def mint_invoke_ref(
    provider_id: Any, request_id: str | None,
) -> dict[str, Any] | None:
    """Broker-mint one single-use credential ref for an invoke/probe.

    None while HTTP-cut is unarmed (offline/Stage 1: no Valkey touch). Armed:
    mints via the platform broker; failure propagates (fail closed).
    """
    if not _armed() or not request_id:
        return None
    from tollms.services.ledger.seams import mint_credential_ref

    ref, expires_at = await mint_credential_ref(provider_id, request_id=request_id)
    return {"ref": ref, "expires_at": expires_at.isoformat()}


def _int_field(body: dict[str, Any], key: str, fallback: dict[str, Any], nested: str) -> int:
    if key in body and body.get(key) is not None:
        try:
            return int(body[key])
        except (TypeError, ValueError):
            pass
    try:
        return int(fallback.get(nested) or 0)
    except (TypeError, ValueError):
        return 0


def _result_from_wire(body: dict[str, Any]) -> Any:
    """§6 ProviderResponse -> ``ChatResult``. Unknown fields ignored (§2)."""
    from tollms.services.adapters.base import ChatResult

    usage = body.get("usage") or {}
    calls = body.get("tool_calls") or []
    return ChatResult(
        text=body.get("text") or "",
        prompt_tokens=_int_field(body, "prompt_tokens", usage, "prompt"),
        completion_tokens=_int_field(body, "completion_tokens", usage, "completion"),
        total_tokens=_int_field(body, "total_tokens", usage, "total"),
        cache_read_tokens=_int_field(body, "cache_read_tokens", usage, "cache_read"),
        cache_write_tokens=_int_field(body, "cache_write_tokens", usage, "cache_write"),
        reasoning_tokens=_int_field(body, "reasoning_tokens", usage, "reasoning"),
        images=list(body.get("images") or []),
        tool_calls=[dict(call) for call in calls],
        finish_reason=body.get("finish_reason"),
    )


def _result_from_payload(payload: dict[str, Any]) -> Any:
    from tollms.services.adapters.base import ChatResult

    return ChatResult(
        text=payload.get("text") or "",
        prompt_tokens=int(payload.get("prompt_tokens") or 0),
        completion_tokens=int(payload.get("completion_tokens") or 0),
        total_tokens=int(payload.get("total_tokens") or 0),
        cache_read_tokens=int(payload.get("cache_read_tokens") or 0),
        cache_write_tokens=int(payload.get("cache_write_tokens") or 0),
        reasoning_tokens=int(payload.get("reasoning_tokens") or 0),
        images=list(payload.get("images") or []),
        tool_calls=[dict(call) for call in (payload.get("tool_calls") or [])],
        finish_reason=payload.get("finish_reason"),
    )


def _constrain_payload(payload: dict[str, Any], body: dict[str, Any]):
    return payload


def _endpoint_result(
    payload: dict[str, Any], endpoint: str, media_usage_out: dict[str, Any] | None
) -> Any:
    """Typed endpoint response -> existing call_endpoint return shapes."""
    usage = payload.get("media_usage")
    if media_usage_out is not None and isinstance(usage, dict):
        media_usage_out.clear()
        media_usage_out.update(usage)
    if endpoint == "embeddings":
        return list(payload.get("embeddings") or [])
    if endpoint == "audio/transcriptions":
        return str(payload.get("text") or "")
    media = payload.get("media") or []
    if not media:
        raise ValueError(f"provider-runtime returned no media for {endpoint}")
    return base64.b64decode(str(media[0].get("data_b64") or ""))


def _resolve_offline_adapter(
    adapter: Any,
    factory: Any,
    credentials_hook: Any,
    *,
    provider_type: str | None,
    endpoint: str,
    model_identifier: str,
    transport: Any = None,
) -> Any:
    if adapter is not None:
        return adapter
    if factory is None:
        # Offline/test embedded transport uses the same canonical transient
        # adapter factory as provider-runtime itself (no platform-direct
        # adapter path; armed production still rides HTTP).
        from tollms.services.adapters import execution

        factory = execution.default_adapter_factory
    if callable(credentials_hook):
        credentials = credentials_hook() or {}
    elif isinstance(credentials_hook, dict):
        credentials = dict(credentials_hook)
    else:
        credentials = {}
    return factory(
        provider_type or "OPENAI", endpoint, model_identifier or "", credentials, transport,
    )


def _envelope_body(envelope: dict[str, Any]) -> dict[str, Any]:
    """Envelope -> execution-core body shape (same keys as UnifiedProviderRequest)."""
    return dict(envelope)


async def _embedded_unary(
    *,
    adapter: Any,
    factory: Any,
    credentials_hook: Any,
    body: dict[str, Any],
    provider_key: str | None,
) -> dict[str, Any]:
    from tollms.services.adapters import execution

    resolved_adapter = _resolve_offline_adapter(
        adapter, factory, credentials_hook,
        provider_type=body.get("provider_type"),
        endpoint=str(body.get("endpoint") or ""),
        model_identifier=str(body.get("model_identifier") or ""),
    )
    execution.apply_request_tuning(resolved_adapter, body)
    return await execution.run_unary(resolved_adapter, body, provider_key)


async def _embedded_stream(
    *,
    adapter: Any,
    factory: Any,
    credentials_hook: Any,
    body: dict[str, Any],
) -> AsyncIterator[Any]:
    from tollms.services.adapters import execution

    resolved_adapter = _resolve_offline_adapter(
        adapter, factory, credentials_hook,
        provider_type=body.get("provider_type"),
        endpoint=str(body.get("endpoint") or ""),
        model_identifier=str(body.get("model_identifier") or ""),
    )
    execution.apply_request_tuning(resolved_adapter, body)
    async for chunk in execution.iter_chat_stream(resolved_adapter, body):
        yield chunk


def local_adapter_stream(adapter: Any, messages: Any, **kwargs: Any) -> AsyncIterator[Any]:
    """Local orchestration-facade stream (media progress adapters).

    Only used for a local facade that itself calls the canonical runtime client
    for all provider I/O (``_MediaGenerationAdapter``); not a direct provider
    adapter path.
    """
    return adapter.chat_stream(messages, **kwargs)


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
    provider_id: Any = None,
    provider_type: str | None = None,
    model_metadata: dict[str, Any] | None = None,
    prompt_cache: dict[str, Any] | None = None,
    offline_adapter_factory: Any = None,
    offline_credentials: Any = None,
    offline_transport: Any = None,
    **kwargs: Any,
) -> Any:
    """Non-streaming provider call (§6). Runtime/dispatch owns retry+breaker."""
    from tollms.services.reliability import breaker as reliability

    if unified is None:
        if _armed():
            from tollms.core.exceptions import ServiceUnavailableError

            raise ServiceUnavailableError(
                "provider-runtime is armed but no invoke envelope was built"
            )
        return await reliability.guarded_call(
            lambda: adapter.chat(messages, **kwargs),
            provider_key=provider_key,
        )

    resolved_provider_type = provider_type or getattr(unified, "provider_type", None)
    if deadline_ms is None:
        deadline_ms = _default_deadline_ms(adapter, resolved_provider_type)
    if credential_ref is None and _armed() and provider_id is not None:
        credential_ref = await mint_invoke_ref(provider_id, request_id)
    envelope = invoke_envelope(
        unified,
        request_id=request_id or uuid.uuid4().hex,
        deadline_ms=deadline_ms,
        credential_ref=credential_ref,
        idempotency_key=idempotency_key,
        provider_type=resolved_provider_type,
        model_metadata=model_metadata,
        prompt_cache=prompt_cache,
    )
    _fail_closed_without_ref(envelope)
    if _http_ready(envelope):
        body = await internal_post(
            "provider_runtime", INVOKE_PATH,
            request_id=envelope["request_id"], payload=envelope,
            deadline_ms=deadline_ms, idempotency_key=idempotency_key,
            timeout=_timeout_seconds(deadline_ms),
        )
        return _result_from_wire(body)
    payload = await _embedded_unary(
        adapter=adapter,
        factory=offline_adapter_factory,
        credentials_hook=offline_credentials,
        body=_envelope_body(envelope),
        provider_key=provider_key,
    )
    return _result_from_payload(payload)


async def chat_stream(
    adapter: Any,
    messages: Any,
    *,
    request_id: str | None = None,
    unified: Any = None,
    deadline_ms: int | None = None,
    credential_ref: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
    provider_key: str | None = None,
    provider_id: Any = None,
    provider_type: str | None = None,
    model_metadata: dict[str, Any] | None = None,
    prompt_cache: dict[str, Any] | None = None,
    offline_adapter_factory: Any = None,
    offline_credentials: Any = None,
    **kwargs: Any,
) -> AsyncIterator[Any]:
    """Streaming provider call (§5 ``ProviderStreamChunk`` SSE events)."""
    if unified is None:
        if _armed():
            from tollms.core.exceptions import ServiceUnavailableError

            raise ServiceUnavailableError(
                "provider-runtime is armed but no invoke envelope was built"
            )
        async for chunk in adapter.chat_stream(messages, **kwargs):
            yield chunk
        return

    resolved_provider_type = provider_type or getattr(unified, "provider_type", None)
    if deadline_ms is None:
        deadline_ms = _default_deadline_ms(adapter, resolved_provider_type)
    if credential_ref is None and _armed() and provider_id is not None:
        credential_ref = await mint_invoke_ref(provider_id, request_id)
    envelope = invoke_envelope(
        unified,
        request_id=request_id or uuid.uuid4().hex,
        deadline_ms=deadline_ms,
        credential_ref=credential_ref,
        idempotency_key=idempotency_key,
        provider_type=resolved_provider_type,
        model_metadata=model_metadata,
        prompt_cache=prompt_cache,
    )
    _fail_closed_without_ref(envelope)
    if _http_ready(envelope):
        family = float(getattr(adapter, "timeout", 120.0) or 120.0)
        secs = min(family, deadline_ms / 1000.0) if deadline_ms is not None else family
        async for chunk in _http_chat_stream(
            envelope, deadline_ms, idempotency_key, timeout_secs=secs
        ):
            yield chunk
        return
    async for chunk in _embedded_stream(
        adapter=adapter,
        factory=offline_adapter_factory,
        credentials_hook=offline_credentials,
        body=_envelope_body(envelope),
    ):
        yield chunk


async def _http_chat_stream(
    envelope: dict[str, Any], deadline_ms: int | None, idempotency_key: str | None,
    timeout_secs: float | None = None,
) -> AsyncIterator[Any]:
    """HTTP-cut SSE transport (armed when base URL + credential_ref are present)."""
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
            if body.get("event") == "interrupted":
                from tollms.core.exceptions import StreamInterruptedError

                raise StreamInterruptedError(
                    str(body.get("code") or "STREAM_INTERRUPTED")
                )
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


def _normalize_media_envelope(
    envelope: dict[str, Any], endpoint: str, kwargs: dict[str, Any]
) -> dict[str, Any]:
    envelope = dict(envelope)
    envelope["endpoint"] = endpoint
    # Caller-supplied kwargs (legacy call style) merge into wire media options.
    if endpoint == "audio/transcriptions":
        options = dict(envelope.get("media_options") or {})
        if kwargs.get("audio") is not None and "audio_b64" not in options:
            options["audio_b64"] = _b64(bytes(kwargs["audio"]))
        if kwargs.get("filename") is not None:
            options["filename"] = kwargs["filename"]
        if kwargs.get("mime_type") is not None:
            options["mime_type"] = kwargs["mime_type"]
        envelope["media_options"] = options
    elif endpoint in ("images/generations", "images/edits", "video/generations"):
        options = dict(envelope.get("media_options") or {})
        if kwargs.get("options"):
            options.update(kwargs["options"])
        if kwargs.get("image_bytes") is not None:
            options["image_b64"] = _b64(bytes(kwargs["image_bytes"]))
        if kwargs.get("prompt") is not None:
            envelope["prompt"] = kwargs["prompt"]
        envelope["media_options"] = _wire_media_options(options)
    elif endpoint == "audio/speech":
        options = dict(envelope.get("media_options") or {})
        if kwargs.get("options"):
            options.update(kwargs["options"])
        envelope["media_options"] = _wire_media_options(options)
        if kwargs.get("text") is not None:
            envelope["prompt"] = kwargs["text"]
    elif endpoint == "embeddings":
        if kwargs.get("inputs") and not envelope.get("prompt"):
            envelope["messages"] = [
                {"role": "user", "content": str(item), "media": [], "extra": {}}
                for item in kwargs["inputs"]
            ]
    return envelope


async def call_endpoint(
    adapter: Any = None,
    endpoint: str = "",
    *,
    provider_key: str | None = None,
    request_id: str | None = None,
    unified: Any = None,
    deadline_ms: int | None = None,
    credential_ref: dict[str, Any] | None = None,
    idempotency_key: str | None = None,
    provider_id: Any = None,
    provider_type: str | None = None,
    model_metadata: dict[str, Any] | None = None,
    prompt_cache: dict[str, Any] | None = None,
    offline_adapter_factory: Any = None,
    offline_credentials: Any = None,
    offline_transport: Any = None,
    media_usage_out: dict[str, Any] | None = None,
    **kwargs: Any,
) -> Any:
    """Media/utility endpoint execution (embeddings, images, video, audio).

    Offline legacy call style (no unified body) delegates verbatim to the
    canonical dispatch engine; production and new callers ride the unified
    runtime envelope (HTTP or embedded canonical execution).
    """
    from tollms.services.adapters import dispatch as runtime_dispatch

    if unified is None and not _armed():
        return await runtime_dispatch.call_endpoint(
            adapter, endpoint, provider_key=provider_key, **kwargs
        )

    if unified is None:
        from tollms.core.exceptions import ServiceUnavailableError

        raise ServiceUnavailableError(
            "provider-runtime is armed but no unified media request was built"
        )

    resolved_provider_type = (
        provider_type or getattr(unified, "provider_type", None) or "OPENAI"
    )
    options_for_deadline = dict(getattr(unified, "media_options", None) or {})
    if kwargs.get("options"):
        options_for_deadline.update(kwargs["options"])
    if deadline_ms is None:
        deadline_ms = _media_deadline_ms(
            adapter, endpoint, resolved_provider_type, options_for_deadline
        )
    if credential_ref is None and _armed() and provider_id is not None:
        credential_ref = await mint_invoke_ref(provider_id, request_id)
    envelope = invoke_envelope(
        unified,
        request_id=request_id or uuid.uuid4().hex,
        deadline_ms=deadline_ms,
        credential_ref=credential_ref,
        idempotency_key=idempotency_key,
        provider_type=resolved_provider_type,
        model_metadata=model_metadata,
        prompt_cache=prompt_cache,
    )
    envelope = _normalize_media_envelope(envelope, endpoint, kwargs)
    _fail_closed_without_ref(envelope)
    if _http_ready(envelope):
        body = await internal_post(
            "provider_runtime", INVOKE_PATH,
            request_id=envelope["request_id"], payload=envelope,
            deadline_ms=deadline_ms, idempotency_key=idempotency_key,
            timeout=_timeout_seconds(deadline_ms),
        )
        return _endpoint_result(body, endpoint, media_usage_out)
    payload = await _embedded_unary(
        adapter=adapter,
        factory=offline_adapter_factory,
        credentials_hook=offline_credentials,
        body=envelope,
        provider_key=provider_key,
    )
    return _endpoint_result(payload, endpoint, media_usage_out)


@dataclass
class ProbeResult:
    valid: bool
    message: str
    latency_ms: float
    models: list[Any] = field(default_factory=list)


def _probe_model_from_wire(item: dict[str, Any]) -> Any:
    from tollms.services.adapters.base import DiscoveredModel

    return DiscoveredModel(
        model_id=str(item.get("model_id") or ""),
        name=str(item.get("name") or item.get("model_id") or ""),
        endpoint_type=str(item.get("endpoint_type") or "chat_completions"),
        context_window=item.get("context_window"),
        max_output_tokens=item.get("max_output_tokens"),
        primary_endpoint=item.get("primary_endpoint"),
        supported_endpoints=list(item.get("supported_endpoints") or []),
    )


async def probe(
    provider_type: Any,
    *,
    credentials: dict[str, Any] | None = None,
    credential_ref: dict[str, Any] | None = None,
    provider_id: Any = None,
    request_id: str | None = None,
    transport: Any = None,
    offline_adapter_factory: Any = None,
) -> ProbeResult:
    """Validate + discover credentials through runtime /probe (or embedded)."""
    from tollms.core.exceptions import ProviderError, ValidationError
    from tollms.core.sanitize import sanitize_validation_message

    provider_type_value = getattr(provider_type, "value", None) or str(provider_type or "")
    provider_type_value = provider_type_value.upper()
    request_id = request_id or uuid.uuid4().hex

    if offline():
        if not isinstance(credentials, dict) or not credentials:
            raise ValidationError("probe requires credentials in offline mode")
        from tollms.services.adapters import execution

        valid, message, latency, discovered = await execution.run_probe(
            provider_type_value, credentials, transport=transport,
            adapter_factory=offline_adapter_factory,
        )
        return ProbeResult(
            valid=bool(valid),
            message=sanitize_validation_message(message) or "",
            latency_ms=float(latency or 0),
            models=list(discovered or []),
        )

    if credential_ref is None and provider_id is not None:
        credential_ref = await mint_invoke_ref(provider_id, request_id)
    payload: dict[str, Any] = {
        "provider_type": provider_type_value,
        "service_identity": client_service_identity(),
    }
    if credential_ref is not None:
        payload["credential_ref"] = credential_ref
    elif isinstance(credentials, dict) and credentials:
        payload["credentials"] = credentials
    else:
        raise ValidationError("probe requires credentials or a credential_ref")

    deadline_ms = 60_000
    try:
        body = await internal_post(
            "provider_runtime", PROBE_PATH, request_id=request_id,
            payload=payload, deadline_ms=deadline_ms,
            timeout=_timeout_seconds(deadline_ms, fallback=60.0),
            accept_status=(502,),
        )
    except Exception as exc:
        detail = sanitize_validation_message(str(exc)) or type(exc).__name__
        raise ProviderError(f"probe request failed: {detail}") from exc
    raw_models = body.get("models") or []
    models = [
        _probe_model_from_wire(item)
        for item in raw_models
        if isinstance(item, dict) and item.get("model_id")
    ]
    return ProbeResult(
        valid=bool(body.get("valid", False)),
        message=sanitize_validation_message(str(body.get("message") or "")) or "",
        latency_ms=float(body.get("latency_ms") or 0),
        models=models,
    )
