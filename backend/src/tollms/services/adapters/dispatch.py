"""Endpoint dispatch. One place maps an endpoint to the adapter method.

Chat endpoints stream assistant text; utility endpoints (embeddings, images,
audio) call their dedicated adapter methods. The validation suite and any
future REST surface share this dispatcher so routing stays endpoint-aware.

Reliability: every call runs through the circuit breaker + bounded retry
(`services.reliability.breaker.guarded_call`) — safe errors only, never
after client-visible bytes (non-streaming here, so retries stay safe).
"""

from typing import Any

from tollms.core.exceptions import ProviderError
from tollms.models.registered_model import CHAT_ENDPOINTS
from tollms.services.adapters.base import BaseProviderAdapter, ChatMessage


async def call_endpoint(
    adapter: BaseProviderAdapter,
    endpoint: str,
    provider_key: str | None = None,
    **kwargs: Any,
) -> Any:
    """Invoke `endpoint` on `adapter`.

    Keyword args per endpoint:
      chat*:               messages, tools, tool_choice, max_tokens,
                           temperature, top_p, stop
      embeddings:          inputs: list[str]
      images/generations:  prompt: str, options: dict (size/quality)
      images/edits:        prompt: str, options: dict (size/quality/image_bytes)
      audio/transcriptions: audio: bytes, filename: str, mime_type: str
      audio/speech:        text: str, voice: str
    """
    async def _do() -> Any:
        if endpoint in CHAT_ENDPOINTS:
            chat_kwargs: dict[str, Any] = {}
            for key in ("tools", "tool_choice", "max_tokens", "temperature", "top_p", "stop"):
                if kwargs.get(key) is not None:
                    chat_kwargs[key] = kwargs[key]
            return await adapter.chat(kwargs["messages"], **chat_kwargs)
        if endpoint == "embeddings":
            return await adapter.embed(kwargs["inputs"])
        if endpoint in ("images/generations", "images/edits"):
            options = dict(kwargs.get("options") or {})
            image_bytes = kwargs.get("image_bytes", options.pop("image_bytes", None))
            return await adapter.generate_image(kwargs["prompt"], image_bytes=image_bytes, **options)
        if endpoint == "audio/transcriptions":
            return await adapter.transcribe(kwargs["audio"], kwargs["filename"], kwargs["mime_type"])
        if endpoint == "audio/speech":
            return await adapter.speak(kwargs["text"], **(kwargs.get("options") or {}))
        if endpoint == "video/generations":
            return await adapter.generate_video(kwargs["prompt"], **(kwargs.get("options") or {}))
        raise ProviderError(f"unsupported endpoint '{endpoint}'")

    from tollms.services.reliability.breaker import guarded_call

    return await guarded_call(_do, provider_key=provider_key)


def chat_text(result: Any) -> str:
    """Answer text from a dispatched chat call (ChatResult)."""
    return getattr(result, "text", "") or ""


__all__ = ["call_endpoint", "chat_text", "ChatMessage"]
