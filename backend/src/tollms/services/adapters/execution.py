"""Canonical provider-runtime execution core (adapter layer).

Both the provider-runtime HTTP app and the offline embedded transport in
``services.clients.provider_runtime`` call these functions, so every endpoint
(request tuning, unary dispatch, streaming, probe) executes one implementation.

Nothing here performs provider retries directly: unary calls ride
``dispatch.call_endpoint`` (breaker + bounded retry), streaming is naked and
retry-free (no retry after stream bytes).
"""

from __future__ import annotations

import base64
import inspect
import json
import logging
import traceback
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

from tollms.core.exceptions import ValidationError
from tollms.models.provider import Provider, ProviderType
from tollms.models.registered_model import CHAT_ENDPOINTS
from tollms.services.adapters.base import (
    ChatMessage,
    MediaPart,
    StreamChunk,
)
from tollms.services.adapters.caching import CachingPlan
from tollms.services.adapters.dispatch import call_endpoint

logger = logging.getLogger(__name__)

MEDIA_ENDPOINTS = frozenset({
    "embeddings",
    "images/generations",
    "images/edits",
    "audio/transcriptions",
    "audio/speech",
    "video/generations",
})
SUPPORTED_ENDPOINTS = frozenset(set(CHAT_ENDPOINTS) | MEDIA_ENDPOINTS)

_DEFAULT_IMAGE_OPTIONS = ("size", "quality")
_DEFAULT_VIDEO_OPTIONS = (
    "size", "seconds", "image_filename", "image_mime", "poll_interval", "deadline",
)
_DEFAULT_SPEECH_OPTIONS = ("voice", "response_format")


def parse_provider_type(value: str | ProviderType) -> ProviderType:
    if isinstance(value, ProviderType):
        return value
    try:
        return ProviderType(str(value or "").upper())
    except ValueError:
        raise ValidationError(
            f"unknown provider_type {value!r} (expected one of "
            f"{sorted(t.value for t in ProviderType)})"
        ) from None


def split_model_identifier(identifier: str) -> str:
    """``provider/model`` tail, or the whole bare id. Never empty."""
    text = (identifier or "").strip()
    if not text:
        raise ValidationError("model_identifier is required")
    _, sep, tail = text.partition("/")
    tail = tail.strip() if sep else text
    if not tail:
        raise ValidationError("model_identifier is required")
    return tail


def check_endpoint(endpoint: str) -> str:
    if endpoint not in SUPPORTED_ENDPOINTS:
        raise ValidationError(
            f"endpoint {endpoint!r} is not supported by provider-runtime "
            f"(supported: {sorted(SUPPORTED_ENDPOINTS)})"
        )
    return endpoint


def default_adapter_factory(
    provider_type_value: str,
    endpoint: str,
    model_identifier: str,
    credentials: dict,
    transport=None,
):
    """Transient (never persisted) provider/model shims -> canonical factory."""
    from tollms.services.adapters.factory import build_adapter

    provider_type = parse_provider_type(provider_type_value)
    provider = Provider(
        name="s2-transient", provider_type=provider_type, credentials_encrypted="",
    )
    model = SimpleNamespace(
        model_id=split_model_identifier(model_identifier) if model_identifier else "",
        primary_endpoint=endpoint,
        endpoint_type=endpoint,
        supports_image_generation=False,
        max_output_tokens=None,
    )
    return build_adapter(provider, model, credentials or {}, transport)


def to_canonical_messages(body: dict[str, Any]) -> list[ChatMessage]:
    """Wire messages -> canonical dataclasses (system prepended)."""
    messages = [
        ChatMessage(
            role=str(m.get("role", "user")),
            content=str(m.get("content") or ""),
            media=[
                MediaPart(
                    kind=str(p.get("kind", "image")),
                    mime_type=str(p.get("mime_type", "application/octet-stream")),
                    data_b64=str(p.get("data_b64", "")),
                    filename=str(p.get("filename") or ""),
                )
                for p in (m.get("media") or [])
            ],
            extra=dict(m.get("extra") or {}),
        )
        for m in (body.get("messages") or [])
    ]
    system = body.get("system")
    if system:
        return [ChatMessage(role="system", content=str(system)), *messages]
    return messages


def apply_request_tuning(adapter: Any, body: dict[str, Any]) -> None:
    """Attach request-scoped tuning onto an adapter/descriptor.

    Request ``max_tokens`` is stored separately (``request_max_tokens``) and
    never overwrites ``max_output_tokens`` (the model's declared capability
    used to clamp thinking budgets). Model metadata arrives in
    ``model_metadata``; capability gates (Gemini/Vertex reasoning) apply here
    for parity with the gateway.
    """
    metadata = body.get("model_metadata") or {}
    provider_type = str(body.get("provider_type") or "").upper()
    reasoning = body.get("reasoning_level")
    if metadata:
        if "max_output_tokens" in metadata:
            adapter.max_output_tokens = metadata.get("max_output_tokens")
        if "image_output" in metadata or "supports_image_generation" in metadata:
            adapter.image_output = bool(
                metadata.get("image_output", metadata.get("supports_image_generation"))
            )
        if "supports_reasoning" in metadata:
            if provider_type in ("GEMINI", "VERTEX_AI") and not metadata.get("supports_reasoning"):
                reasoning = None
    adapter.reasoning_level = reasoning
    cache = body.get("prompt_cache")
    if isinstance(cache, dict):
        try:
            adapter.prompt_cache = CachingPlan(
                enabled=bool(cache.get("enabled", False)),
                strategy=str(cache.get("strategy") or "none"),
                cache_key=cache.get("cache_key"),
                reason=str(cache.get("reason") or "unknown"),
            )
        except Exception:
            logger.warning("apply_request_tuning: invalid prompt_cache payload ignored")
    adapter.request_max_tokens = body.get("max_tokens")
    adapter.request_temperature = body.get("temperature")
    adapter.request_top_p = body.get("top_p")
    adapter.request_stop = body.get("stop")
    deadline_ms = body.get("deadline_ms")
    if isinstance(deadline_ms, (int, float)) and deadline_ms > 0:
        family = float(getattr(adapter, "timeout", 120.0) or 120.0)
        adapter.timeout = min(family, float(deadline_ms) / 1000.0)


async def chat_stream_call(adapter, messages, tools, tool_choice):
    """chat_stream with the canonical legacy-adapter fallback."""
    if "tools" in inspect.signature(adapter.chat_stream).parameters:
        return adapter.chat_stream(messages, tools=tools, tool_choice=tool_choice)
    return adapter.chat_stream(messages)  # pragma: no cover - legacy adapters


async def iter_chat_stream(adapter, body: dict[str, Any]) -> AsyncIterator[StreamChunk]:
    messages = to_canonical_messages(body)
    stream = await chat_stream_call(
        adapter, messages, body.get("tools"), body.get("tool_choice")
    )
    async for chunk in stream:
        yield chunk


def _chat_result_payload(result: Any) -> dict[str, Any]:
    return {
        "text": str(getattr(result, "text", "") or ""),
        "prompt_tokens": int(getattr(result, "prompt_tokens", 0) or 0),
        "completion_tokens": int(getattr(result, "completion_tokens", 0) or 0),
        "total_tokens": int(getattr(result, "total_tokens", 0) or 0),
        "cache_read_tokens": int(getattr(result, "cache_read_tokens", 0) or 0),
        "cache_write_tokens": int(getattr(result, "cache_write_tokens", 0) or 0),
        "reasoning_tokens": int(getattr(result, "reasoning_tokens", 0) or 0),
        "images": list(getattr(result, "images", []) or []),
        "tool_calls": [dict(call) for call in (getattr(result, "tool_calls", []) or [])],
        "finish_reason": getattr(result, "finish_reason", None),
    }


def _media_payload(
    data: bytes, *, kind: str, mime_type: str, filename: str = "",
    media_usage: dict | None = None,
) -> dict[str, Any]:
    return {
        "text": "",
        "media": [{
            "kind": kind,
            "mime_type": mime_type,
            "data_b64": base64.b64encode(data or b"").decode(),
            "filename": filename,
        }],
        "media_usage": media_usage if isinstance(media_usage, dict) else None,
    }


def _decode_b64(value: Any, field: str) -> bytes:
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    try:
        return base64.b64decode(str(value or ""), validate=True)
    except Exception:
        raise ValidationError(f"{field} must be valid base64") from None


def _speech_mime(response_format: str) -> str:
    fmt = (response_format or "mp3").lower()
    return {
        "mp3": "audio/mpeg",
        "wav": "audio/wav",
        "opus": "audio/ogg",
        "aac": "audio/aac",
        "flac": "audio/flac",
        "pcm": "audio/pcm",
    }.get(fmt, "application/octet-stream")


async def run_unary(adapter: Any, body: dict[str, Any], provider_key: str | None) -> dict[str, Any]:
    """Execute one non-streaming endpoint through dispatch (breaker+retry)."""
    endpoint = check_endpoint(str(body.get("endpoint") or ""))
    messages = to_canonical_messages(body)
    if endpoint in CHAT_ENDPOINTS:
        result = await call_endpoint(
            adapter, endpoint, provider_key=provider_key, messages=messages,
            tools=body.get("tools"), tool_choice=body.get("tool_choice"),
            max_tokens=body.get("max_tokens"), temperature=body.get("temperature"),
            top_p=body.get("top_p"), stop=body.get("stop"),
        )
        return _chat_result_payload(result)

    options = dict(body.get("media_options") or {})
    if endpoint == "embeddings":
        prompt = str(body.get("prompt") or "")
        inputs = [prompt] if prompt else [m.content for m in messages]
        if not any(text.strip() for text in inputs):
            raise ValidationError("embeddings requires prompt or non-empty messages")
        vectors = await call_endpoint(
            adapter, endpoint, provider_key=provider_key, inputs=inputs,
        )
        return {"text": "", "embeddings": vectors}

    if endpoint in ("images/generations", "images/edits"):
        raw_image = options.pop("image_b64", None)
        if raw_image is None:
            raw_image = options.pop("image", None)
        image_bytes: bytes | None = None
        if endpoint == "images/edits" and raw_image is not None:
            image_bytes = _decode_b64(raw_image, "image")
        opts = {k: options[k] for k in _DEFAULT_IMAGE_OPTIONS if options.get(k) is not None}
        kwargs: dict[str, Any] = {"prompt": str(body.get("prompt") or ""), "options": opts}
        if image_bytes is not None:
            kwargs["image_bytes"] = image_bytes
        data = await call_endpoint(adapter, endpoint, provider_key=provider_key, **kwargs)
        usage = getattr(adapter, "last_media_usage", None)
        return _media_payload(
            bytes(data or b""), kind="image", mime_type="image/png",
            media_usage=usage if isinstance(usage, dict) else None,
        )

    if endpoint == "audio/transcriptions":
        audio_b64 = options.get("audio_b64", options.get("audio"))
        if audio_b64 is None:
            raise ValidationError("audio/transcriptions requires audio payload")
        audio = _decode_b64(audio_b64, "audio")
        filename = str(options.get("filename") or "audio")
        mime_type = str(options.get("mime_type") or "application/octet-stream")
        text = await call_endpoint(
            adapter, endpoint, provider_key=provider_key,
            audio=audio, filename=filename, mime_type=mime_type,
        )
        return {"text": str(text or "")}

    if endpoint == "audio/speech":
        opts = {k: options[k] for k in _DEFAULT_SPEECH_OPTIONS if options.get(k) is not None}
        data = await call_endpoint(
            adapter, endpoint, provider_key=provider_key,
            text=str(body.get("prompt") or ""), options=opts,
        )
        return _media_payload(
            bytes(data or b""), kind="audio",
            mime_type=_speech_mime(str(opts.get("response_format") or "mp3")),
        )

    if endpoint == "video/generations":
        raw_image = options.pop("image_b64", None)
        if raw_image is None:
            raw_image = options.pop("image", None)
        image_bytes: bytes | None = None
        if raw_image is not None:
            image_bytes = _decode_b64(raw_image, "image")
        opts = {k: options[k] for k in _DEFAULT_VIDEO_OPTIONS if options.get(k) is not None}
        if "deadline" not in opts:
            deadline_ms = body.get("deadline_ms")
            if isinstance(deadline_ms, (int, float)) and deadline_ms > 0:
                opts["deadline"] = float(deadline_ms) / 1000.0
        if image_bytes is not None:
            opts["image"] = image_bytes
        data = await call_endpoint(
            adapter, endpoint, provider_key=provider_key,
            prompt=str(body.get("prompt") or ""), options=opts,
        )
        return _media_payload(bytes(data or b""), kind="video", mime_type="video/mp4")

    raise ValidationError(f"endpoint {endpoint!r} has no invoke mapping")  # pragma: no cover


async def run_probe(
    provider_type: str | ProviderType,
    credentials: dict,
    *,
    transport=None,
    adapter_factory=None,
):
    """Validate + discover with adapters directly. Returns (valid,msg,ms,models)."""
    from tollms.core.sanitize import sanitize_validation_message
    from tollms.services.adapters.factory import build_adapter, default_endpoint

    pt = parse_provider_type(provider_type)
    probe_provider = Provider(name="draft", provider_type=pt, credentials_encrypted="")
    try:
        if adapter_factory is not None:
            endpoint = default_endpoint(probe_provider)
            adapter = adapter_factory(pt.value, endpoint, "", credentials or {}, transport)
        else:
            adapter = build_adapter(probe_provider, None, credentials or {}, transport)
    except Exception as exc:
        scrubbed = sanitize_validation_message(traceback.format_exc()) or "validation crashed"
        logger.error("probe adapter construction crashed for %s: %s", pt.value, scrubbed)
        detail = sanitize_validation_message(f"validation failed: {exc}") or "validation failed"
        return False, detail, 0.0, []
    try:
        valid, message, latency = await adapter.validate_credentials()
    except Exception as exc:
        scrubbed_trace = sanitize_validation_message(traceback.format_exc()) or "validation crashed"
        logger.error("provider probe validation crashed for %s: %s", pt.value, scrubbed_trace)
        detail = sanitize_validation_message(f"validation failed: {exc}") or "validation failed"
        return False, detail, 0.0, []
    discovered: list = []
    if valid and hasattr(adapter, "discover_models"):
        try:
            discovered = list(await adapter.discover_models() or [])
        except Exception as exc:
            scrubbed_trace = sanitize_validation_message(traceback.format_exc()) or "discovery crashed"
            logger.error("provider probe discovery crashed for %s: %s", pt.value, scrubbed_trace)
            suffix = sanitize_validation_message(f"(model listing failed: {exc})") or "(model listing failed)"
            message = f"{message} {suffix}".strip()
    return (
        bool(valid),
        sanitize_validation_message(message) or "",
        float(latency or 0),
        discovered,
    )


def dumps_wire(value: Any) -> str:
    return json.dumps(value, default=str)
