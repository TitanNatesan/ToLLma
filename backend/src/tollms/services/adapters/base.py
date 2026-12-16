"""Adapter contracts. All adapters stream normalized chunks; chat() collects."""

import inspect
import logging
import os
import urllib.parse
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, ClassVar

import httpx

from tollms.core.egress import assert_safe_url
from tollms.core.exceptions import ProviderError, ProviderHTTPError
from tollms.services.adapters.caching import CachingPlan

logger = logging.getLogger(__name__)


def validated_join(base_url: str, path: str = "") -> str:
    """Request-time egress re-validation for one provider dial (H2).

    The write-time guard (``api/providers/service._guard_base_url``) validates
    once at persist/probe, but credentials can change afterwards — so every
    dial re-validates the exact URL about to be requested and raises
    ``UnsafeEgressError`` before any socket opens (fail-closed). Under pytest
    mock transports own the dial (no socket opens, nothing to fail closed
    on), so validation is skipped there — adapter suites dial fake hosts
    (e.g. ``*.local``) the string checks would otherwise refuse.
    """
    url = (
        urllib.parse.urljoin(base_url.rstrip("/") + "/", path.lstrip("/"))
        if path
        else base_url
    )
    if "PYTEST_CURRENT_TEST" in os.environ:
        return url
    return assert_safe_url(url)


def provider_http_error(
    status_code: int, detail: str = "", *, provider_code: str | None = None
) -> ProviderHTTPError:
    """Build a sanitized typed upstream HTTP error (never leaks secrets/bodies)."""
    from tollms.core.sanitize import sanitize_validation_message

    text = sanitize_validation_message((detail or "").strip()) or ""
    message = f"provider error {int(status_code)}"
    if text:
        message = f"{message}: {text}"
    return ProviderHTTPError(int(status_code), provider_code=provider_code, message=message)


@dataclass
class MediaPart:
    """One non-text attachment payload. Gate on the adapter's supports_* flags."""

    kind: str  # "image" | "audio" | "video"
    mime_type: str
    data_b64: str
    filename: str = ""


@dataclass
class ChatMessage:
    role: str
    content: str
    media: list[MediaPart] = field(default_factory=list)
    # Provider-agnostic tool envelope. Translators stash wire tool payloads
    # here (OpenAI `tool_calls`/`function_call`/`tool_call_id`, Anthropic
    # `tool_use`/`tool_result` blocks, Responses function-call items) so text
    # extraction, guardrail scans, and usage estimates keep working on
    # `content` while adapters forward the raw blocks untouched.
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class StreamChunk:
    delta: str = ""
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    reasoning_tokens: int | None = None
    images: list = field(default_factory=list)
    # One tool-call fragment: {"index", "id", "name", "arguments_delta"}.
    # `arguments_delta` appends to that call's JSON arguments string.
    tool_call_delta: dict[str, Any] | None = None
    # Provider-native stop reason ("tool_calls", "tool_use", ...).
    finish_reason: str | None = None


@dataclass
class ChatResult:
    text: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    reasoning_tokens: int = 0
    images: list = field(default_factory=list)
    # Normalized tool calls in first-seen order:
    # [{"id", "name", "arguments"}] where arguments is a JSON string.
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    # Provider-native stop reason ("tool_calls", "tool_use", ...).
    finish_reason: str | None = None


# Reasoning normalization contract (provider-agnostic rendering).
#
# Every adapter maps its wire-specific reasoning format into <think> spans
# embedded in the delta text — the same convention Bedrock established.
# Gateway, SSE, persistence, and the frontend all treat these spans
# identically, so reasoning-capable models work with zero provider-specific
# handling downstream. The chat UI renders <think>…</think> as the
# collapsible Thinking pill for every provider.
THINK_OPEN = "<think>\n"
THINK_CLOSE = "\n</think>\n\n"

# Composer levels that mean "do not request reasoning". "none" is the
# explicit UI off switch; "default" predates it and maps the same way, so
# adapters omit thinking/reasoning request fields for either.
REASONING_OFF_LEVELS = ("none", "default")

# Composer reasoning level -> thinking token budgets (Claude semantics; used
# by both the native Anthropic API and Bedrock Converse).
THINKING_BUDGETS = {"low": 1024, "medium": 4096, "high": 10000, "ultra": 32000}
THINKING_MIN_BUDGET = 1024
THINKING_HEADROOM = 4096  # max_tokens must exceed the thinking budget


def thinking_budget(level: str | None) -> int | None:
    """Composer level -> thinking budget. Off for none/default/unset;
    unknown future levels fall back to medium."""
    if not level or level in REASONING_OFF_LEVELS:
        return None
    return THINKING_BUDGETS.get(level, THINKING_BUDGETS["medium"])


def thinking_params(
    level: str | None, max_output_tokens: int | None = None
) -> tuple[int, int] | None:
    """Valid (budget_tokens, max_tokens) pair, or None when thinking is off.

    Providers require budget < max_tokens. The model's declared max output
    (when known) keeps the budget in range without capping long answers.
    """
    budget = thinking_budget(level)
    if budget is None:
        return None
    if max_output_tokens is None:
        return budget, budget + THINKING_HEADROOM
    if max_output_tokens <= THINKING_MIN_BUDGET:
        return None  # no room for thinking on this model
    budget = min(budget, max(THINKING_MIN_BUDGET, max_output_tokens - THINKING_HEADROOM))
    return budget, max_output_tokens


def reasoning_effort(level: str | None) -> str | None:
    """Composer level -> OpenAI-style effort, or None when thinking is off.

    OpenAI-compatible surfaces (native OpenAI, LiteLLM, OpenRouter, vLLM)
    accept minimal/low/medium/high. Composer-only levels clamp to high.
    """
    if not level or level in REASONING_OFF_LEVELS:
        return None
    if level in ("minimal", "low", "medium", "high"):
        return level
    return "high"


@dataclass
class DiscoveredModel:
    """Normalized model discovery entry.

    `endpoint_type` is the legacy mirror of `primary_endpoint`; adapters that
    know the real endpoint set fill `primary_endpoint`/`supported_endpoints`.
    """

    model_id: str
    name: str
    endpoint_type: str = "chat_completions"
    context_window: int | None = None
    max_output_tokens: int | None = None
    primary_endpoint: str | None = None
    supported_endpoints: list[str] = field(default_factory=list)
    # Repository intelligence filled in by the discovery services (API layer),
    # never by adapters. Default empty so adapter-level tests stay simple.
    suggested: dict = field(default_factory=dict)


@dataclass
class BaseProviderAdapter:
    credentials: dict
    model_id: str
    transport: httpx.AsyncBaseTransport | None = None
    timeout: float = 120.0
    # Composer-selected reasoning level (e.g. "low"/"medium"/"high"/None).
    # Adapters that must explicitly request thinking (Anthropic, Bedrock
    # Claude, OpenAI-style effort) read it; others ignore it. Never inspected
    # for model names.
    reasoning_level: str | None = None
    # Registered model's declared max output; lets thinking budgets clamp
    # without capping long answers. None = unknown.
    max_output_tokens: int | None = None
    # Prompt-cache plan (services/gateway/caching). None = caching unsupported
    # or not requested; adapters then send their default request body.
    prompt_cache: CachingPlan | None = None
    # Ask a chat endpoint for image output alongside text (Gemini
    # responseModalities). The gateway sets this from the registered model's
    # supports_image_generation flag; adapters that cannot do it ignore it.
    image_output: bool = False
    # Last non-chat provider usage payload (image generation reports token
    # usage); None when the provider reported none. Actual cost wins over
    # estimates when this is present.
    last_media_usage: dict | None = None
    # Per-request sampling controls from the unified envelope. Kept separate
    # from ``max_output_tokens`` (the model's declared capability used to
    # clamp thinking budgets): request limits never rewrite metadata.
    request_max_tokens: int | None = None
    request_temperature: float | None = None
    request_top_p: float | None = None
    request_stop: list[str] | None = None

    # Native wire support per media kind. Document text needs no wire support:
    # the gateway injects extracted text as plain content (supports_files=True).
    supports_vision: ClassVar[bool] = False
    supports_audio: ClassVar[bool] = False
    supports_video: ClassVar[bool] = False
    supports_files: ClassVar[bool] = True
    # Endpoint this adapter speaks. "supported_endpoints" advertises the full
    # set when one adapter class covers several (OpenAI audio does not).
    endpoint: ClassVar[str] = "chat_completions"
    supported_endpoints: ClassVar[frozenset[str]] = frozenset({"chat_completions"})

    def _client(self, **kwargs) -> httpx.AsyncClient:
        # Redirects stay off: every hop must pass egress validation explicitly.
        kwargs.setdefault("follow_redirects", False)
        return httpx.AsyncClient(transport=self.transport, timeout=self.timeout, **kwargs)

    def sampling_params(
        self,
        max_tokens: int | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
        stop: list[str] | None = None,
    ) -> tuple[int | None, float | None, float | None, list[str] | None]:
        """Effective per-call sampling controls (explicit args win over attrs)."""
        return (
            max_tokens if max_tokens is not None else self.request_max_tokens,
            temperature if temperature is not None else self.request_temperature,
            top_p if top_p is not None else self.request_top_p,
            stop if stop is not None else self.request_stop,
        )

    async def chat_stream(
        self,
        messages: list[ChatMessage],
        tools: list[dict] | None = None,
        tool_choice: Any = None,
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
        stop: list[str] | None = None,
    ) -> AsyncIterator[StreamChunk]:
        raise NotImplementedError
        yield  # make it an async generator for type checkers

    async def validate_credentials(self) -> tuple[bool, str, float]:
        """Live credential check. Returns (valid, message, latency_ms). Never raises."""
        raise NotImplementedError

    async def discover_models(self) -> list[DiscoveredModel]:
        """List models available to these credentials. Never raises."""
        raise NotImplementedError

    async def chat(
        self,
        messages: list[ChatMessage],
        tools: list[dict] | None = None,
        tool_choice: Any = None,
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
        top_p: float | None = None,
        stop: list[str] | None = None,
    ) -> ChatResult:
        """Non-streaming convenience built on chat_stream. No duplicate logic."""
        parts: list[str] = []
        usage = ChatResult(text="")
        params = inspect.signature(self.chat_stream).parameters
        kwargs: dict[str, Any] = {}
        if "tools" in params:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = tool_choice
        for key, value in (
            ("max_tokens", max_tokens),
            ("temperature", temperature),
            ("top_p", top_p),
            ("stop", stop),
        ):
            if key in params and value is not None:
                kwargs[key] = value
        if kwargs:
            stream = self.chat_stream(messages, **kwargs)
        else:  # pragma: no cover - legacy adapters without any passthrough
            stream = self.chat_stream(messages)
        async for chunk in stream:
            parts.append(chunk.delta)
            if chunk.prompt_tokens is not None:
                usage.prompt_tokens = chunk.prompt_tokens
            if chunk.completion_tokens is not None:
                usage.completion_tokens = chunk.completion_tokens
            if chunk.total_tokens is not None:
                usage.total_tokens = chunk.total_tokens
            if chunk.cache_read_tokens is not None:
                usage.cache_read_tokens = chunk.cache_read_tokens
            if chunk.cache_write_tokens is not None:
                usage.cache_write_tokens = chunk.cache_write_tokens
            if chunk.reasoning_tokens is not None:
                usage.reasoning_tokens = chunk.reasoning_tokens
            if getattr(chunk, "images", None):
                usage.images.extend(chunk.images)
            if chunk.finish_reason is not None:
                usage.finish_reason = chunk.finish_reason
            if chunk.tool_call_delta:
                _accumulate_tool_call(usage.tool_calls, chunk.tool_call_delta)
        for call in usage.tool_calls:
            call.pop("index", None)  # internal fragment-matching key only
        usage.text = "".join(parts)
        return usage

    # --- Non-chat endpoints (embeddings, images, audio, video) --------------
    # Adapters implement only what their endpoint supports; unsupported calls
    # fail explicitly with a provider error (never silently dropped).

    async def embed(self, inputs: list[str]) -> list[list[float]]:
        """Embedding vectors for each input. Unsupported on this endpoint."""
        raise ProviderError(f"{self.endpoint} does not support embeddings")

    async def generate_image(
        self,
        prompt: str,
        *,
        size: str = "1024x1024",
        quality: str = "low",
        image_bytes: bytes | None = None,
        **kwargs: Any,
    ) -> bytes:
        """Raw image bytes for one prompt. Unsupported on this endpoint."""
        raise ProviderError(f"{self.endpoint} does not support image generation")

    async def transcribe(self, audio: bytes, filename: str, mime_type: str) -> str:
        """Audio -> text. Unsupported on this endpoint."""
        raise ProviderError(f"{self.endpoint} does not support transcription")

    async def speak(self, text: str, *, voice: str = "alloy", response_format: str = "mp3") -> bytes:
        """Text -> audio bytes. Unsupported on this endpoint."""
        raise ProviderError(f"{self.endpoint} does not support speech")

    async def generate_video(
        self,
        prompt: str,
        *,
        size: str = "1280x720",
        seconds: str = "4",
        image: bytes | None = None,
        image_filename: str = "input_reference.png",
        image_mime: str = "image/png",
        poll_interval: float = 5.0,
        deadline: float = 900.0,
    ) -> bytes:
        """Text (optionally + reference image) -> video bytes. Unsupported here."""
        raise ProviderError(f"{self.endpoint} does not support video generation")


def _accumulate_tool_call(calls: list[dict[str, Any]], delta: dict[str, Any]) -> None:
    """Append one tool-call fragment to the normalized call list, in order."""
    call_id = delta.get("id")
    index = delta.get("index")
    entry = None
    for candidate in calls:
        if call_id and candidate.get("id") == call_id:
            entry = candidate
            break
        if not call_id and index is not None and candidate.get("index") == index:
            entry = candidate
            break
    if entry is None:
        entry = {"id": call_id or "", "name": delta.get("name") or "", "arguments": "", "index": index}
        calls.append(entry)
    if delta.get("id"):
        entry["id"] = delta["id"]
    if delta.get("name"):
        entry["name"] = delta["name"]
    entry["arguments"] += delta.get("arguments_delta") or ""


def sse_data_lines(text: str) -> list[str]:
    """Extract `data:` payloads from an SSE byte stream buffer."""
    out = []
    for line in text.splitlines():
        if line.startswith("data:"):
            payload = line[5:].strip()
            if payload and payload != "[DONE]":
                out.append(payload)
    return out


def _as_int(value) -> int | None:
    try:
        if value is None or isinstance(value, bool):
            return None
        return int(value)
    except (ValueError, TypeError):
        return None


def usage_extras(usage: dict) -> dict[str, int | None]:
    """Cache/reasoning tokens across OpenAI/Anthropic/Gemini usage shapes. Never raises."""
    try:
        prompt_details = usage.get("prompt_tokens_details") or usage.get("input_tokens_details") or {}
        completion_details = (
            usage.get("completion_tokens_details") or usage.get("output_tokens_details") or {}
        )
        return {
            "cache_read_tokens": _as_int(
                usage.get("cache_read_input_tokens")
                or usage.get("cacheReadInputTokens")
                or usage.get("cachedContentTokenCount")
                or prompt_details.get("cached_tokens")
            ),
            "cache_write_tokens": _as_int(
                usage.get("cache_creation_input_tokens")
                or usage.get("cacheWriteInputTokens")
            ),
            "reasoning_tokens": _as_int(
                usage.get("thoughtsTokenCount") or completion_details.get("reasoning_tokens")
            ),
        }
    except Exception:
        logger.exception("usage extras extraction failed")
        return {"cache_read_tokens": None, "cache_write_tokens": None, "reasoning_tokens": None}
