"""POST /internal/v1/invoke — gateway->provider-runtime provider execution.

Streaming: canonical adapter chat streams forwarded chunk-for-chunk as SSE
``data:`` events (verbatim ``StreamChunk`` JSON, §5). provider-runtime adds
nothing — gateway applies the terminal-chunk convention and runs finalize
exactly once. Mid-stream failure => canonical ``interrupted`` envelope (§5);
breaker is fed success/failure exactly like the generation driver (no retries
after bytes may have been delivered).

Non-streaming: canonical ``dispatch.call_endpoint`` (breaker + bounded
pre-byte retry, §6) through ``services.adapters.execution`` => typed
``ProviderResponse`` JSON covering chat/embeddings/images/audio/video.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, StreamingResponse

from tollms.api.internal_auth import normalize_request_id
from tollms.core.exceptions import ModelUnavailableError, ValidationError
from tollms.models.registered_model import CHAT_ENDPOINTS
from tollms.services.adapters import execution as _execution
from tollms.services.reliability import breaker as _breaker

from apps.runtime_app import auth as _auth
from apps.runtime_app.schemas import ProviderResponseBody, UnifiedProviderRequest
from apps.runtime_app.wiring import (
    apply_request_tuning,
    check_endpoint,
    interrupted_event,
    provider_error_payload,
    sse_data,
)

logger = logging.getLogger(__name__)

router = APIRouter(tags=["internal-s2"])


def _seam(request: Request, name: str):
    return getattr(request.app.state, name)


@router.post("/internal/v1/invoke", dependencies=[Depends(_auth.require_internal_auth)])
async def invoke(body: UnifiedProviderRequest, request: Request):
    _auth.require_service_identity(
        body.service_identity, request=request,
        allowed=_auth.INVOKE_ALLOWED_IDENTITIES, route="provider-runtime invoke",
    )
    # Validate/normalize inbound request-id header; body request_id remains
    # the contract correlation id echoed on responses. A present header must
    # be well-formed and agree with the body when both are supplied.
    raw_hdr_rid = request.headers.get("x-request-id")
    body_rid = normalize_request_id(body.request_id, required=True)
    if raw_hdr_rid is not None:
        header_rid = normalize_request_id(raw_hdr_rid, required=True)
        if body_rid != header_rid:
            raise ValidationError("request_id must match X-Request-ID")
    body.request_id = body_rid
    endpoint = check_endpoint(body.endpoint)
    if body.stream and endpoint not in CHAT_ENDPOINTS:
        raise ValidationError(f"stream=true requires a chat endpoint (got {endpoint!r})")

    resolved = await _seam(request, "credential_provider").resolve(
        body.credential_ref, request_id=body.request_id, purpose="invoke",
    )
    adapter = _seam(request, "adapter_factory")(
        resolved.provider_type, endpoint, body.model_identifier, resolved.credentials,
    )
    body_dict = body.model_dump(mode="python")
    body_dict["provider_type"] = body.provider_type or resolved.provider_type
    apply_request_tuning(adapter, body_dict)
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
            _stream(adapter, body_dict, provider_key, body.request_id),
            media_type="text/event-stream",
            headers={"X-Request-ID": body.request_id},
        )

    try:
        result = await _execution.run_unary(adapter, body_dict, provider_key)
    except Exception as exc:  # classified envelope, never raw (§7)
        status, payload = provider_error_payload(exc, body.request_id)
        return JSONResponse(status_code=status, content=payload)
    if endpoint == "embeddings":
        return JSONResponse(
            content={"embeddings": result.get("embeddings") or []},
            headers={"X-Request-ID": body.request_id},
        )
    response = ProviderResponseBody(**result)
    return JSONResponse(
        content=response.model_dump(mode="json"),
        headers={"X-Request-ID": body.request_id},
    )


async def _stream(adapter, body_dict: dict, provider_key: str, request_id: str):
    try:
        async for chunk in _execution.iter_chat_stream(adapter, body_dict):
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
        logger.warning("s2 invoke stream failed: %s", type(exc).__name__)
        yield interrupted_event(request_id)
        return
    _breaker.on_success(provider_key)
