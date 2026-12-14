"""POST /internal/v1/invoke — gateway->provider-runtime provider execution (contract §4-§7).

Streaming: canonical ``adapter.chat_stream`` forwarded chunk-for-chunk as
SSE ``data:`` events (verbatim ``StreamChunk`` JSON, §5). provider-runtime adds nothing —
gateway applies the terminal-chunk convention and runs finalize exactly once.
Mid-stream failure => canonical ``interrupted`` envelope (§5); breaker is
fed success/failure exactly like the generation driver (no retries after
bytes may have been delivered).

Non-streaming: canonical ``dispatch.call_endpoint`` verbatim (breaker +
bounded pre-byte retry, §6) => ``ProviderResponse`` JSON.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, StreamingResponse

from tollms.core.exceptions import ModelUnavailableError, ValidationError
from tollms.models.registered_model import CHAT_ENDPOINTS
from tollms.services.adapters.dispatch import call_endpoint
from tollms.services.reliability import breaker as _breaker

from apps.runtime_app import auth as _auth
from apps.runtime_app.schemas import ProviderResponseBody, UnifiedProviderRequest
from apps.runtime_app.wiring import (
    apply_request_tuning,
    chat_stream_call,
    check_endpoint,
    interrupted_event,
    provider_error_payload,
    sse_data,
    to_canonical_messages,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["internal-s2"])


def _seam(request: Request, name: str):
    return getattr(request.app.state, name)


@router.post("/internal/v1/invoke", dependencies=[Depends(_auth.require_internal_auth)])
async def invoke(body: UnifiedProviderRequest, request: Request):
    _auth.require_service_identity(body.service_identity)
    endpoint = check_endpoint(body.endpoint)
    if body.stream and endpoint not in CHAT_ENDPOINTS:
        raise ValidationError(f"stream=true requires a chat endpoint (got {endpoint!r})")

    resolved = await _seam(request, "credential_provider").resolve(
        body.credential_ref, request_id=body.request_id, purpose="invoke",
    )
    adapter = _seam(request, "adapter_factory")(
        resolved.provider_type, endpoint, body.model_identifier, resolved.credentials,
    )
    apply_request_tuning(adapter, body)
    provider_key = resolved.provider_id or resolved.provider_type

    if body.stream:
        if not _breaker.allow(provider_key):
            status, payload = provider_error_payload(
                ModelUnavailableError(
                    f"provider {provider_key} temporarily unavailable (circuit open)"
                ),
                body.request_id,
            )
            return JSONResponse(status_code=status, content=payload)
        return StreamingResponse(
            _stream(adapter, body, provider_key),
            media_type="text/event-stream",
            headers={"X-Request-ID": body.request_id},
        )

    try:
        result = await _non_stream(adapter, body, endpoint, provider_key)
    except Exception as exc:  # classified envelope, never raw (§7)
        status, payload = provider_error_payload(exc, body.request_id)
        return JSONResponse(status_code=status, content=payload)
    if isinstance(result, JSONResponse):
        result.headers["X-Request-ID"] = body.request_id
        return result
    return JSONResponse(
        content=ProviderResponseBody(**result).model_dump(mode="json"),
        headers={"X-Request-ID": body.request_id},
    )


async def _non_stream(adapter, body: UnifiedProviderRequest, endpoint: str, provider_key: str):
    messages = to_canonical_messages(body)
    if endpoint in CHAT_ENDPOINTS:
        result = await call_endpoint(
            adapter, endpoint, provider_key=provider_key, messages=messages,
        )
        return {
            "text": result.text,
            "prompt_tokens": result.prompt_tokens,
            "completion_tokens": result.completion_tokens,
            "total_tokens": result.total_tokens,
            "cache_read_tokens": result.cache_read_tokens,
            "cache_write_tokens": result.cache_write_tokens,
            "reasoning_tokens": result.reasoning_tokens,
            "images": result.images,
            "tool_calls": result.tool_calls,
            "finish_reason": result.finish_reason,
        }
    if endpoint == "embeddings":
        inputs = [body.prompt] if body.prompt else [m.content for m in messages]
        if not any(text.strip() for text in inputs):
            raise ValidationError("embeddings requires prompt or non-empty messages")
        vectors = await call_endpoint(
            adapter, endpoint, provider_key=provider_key, inputs=inputs,
        )
        return JSONResponse(content={"embeddings": vectors})
    raise ValidationError(f"endpoint {endpoint!r} has no v1 invoke mapping")  # pragma: no cover


async def _stream(adapter, body: UnifiedProviderRequest, provider_key: str):
    messages = to_canonical_messages(body)
    try:
        stream = await chat_stream_call(adapter, messages, body.tools, body.tool_choice)
        async for chunk in stream:
            yield sse_data({
                "delta": chunk.delta,
                "prompt_tokens": chunk.prompt_tokens,
                "completion_tokens": chunk.completion_tokens,
                "total_tokens": chunk.total_tokens,
                "cache_read_tokens": chunk.cache_read_tokens,
                "cache_write_tokens": chunk.cache_write_tokens,
                "reasoning_tokens": chunk.reasoning_tokens,
                "images": chunk.images,
                "tool_call_delta": chunk.tool_call_delta,
                "finish_reason": chunk.finish_reason,
            })
    except Exception as exc:
        # CancelledError (client disconnect) propagates unwrapped: no error
        # event after partial bytes, matching the generation driver.
        _breaker.on_failure(provider_key, exc)
        logger.warning("s2 invoke stream failed: %s", exc)
        yield interrupted_event(body.request_id)
        return
    _breaker.on_success(provider_key)
