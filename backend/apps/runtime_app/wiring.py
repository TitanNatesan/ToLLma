"""provider-runtime request wiring. No adapter logic lives here — only assembly.

Canonical modules owned here (verbatim copies of the gateway originals):
- ``tollms.services.adapters.factory.build_adapter`` (routing + family timeouts)
- ``tollms.services.adapters.dispatch.call_endpoint`` (non-streaming, breaker+retry)
- ``tollms.services.adapters.unified / adapters.base`` (ChatMessage/MediaPart shapes,
  ``as_chat_messages`` system prepend, ``_accumulate`` via ``adapter.chat``)
- ``services.reliability.breaker`` (allow/on_success/on_failure,
  interrupted_envelope, provider_timeout)
- ``core.exceptions.classify_provider_failure`` (error taxonomy)
- ``services.provider_health.sanitize_validation_message`` (probe scrub)

CUTOVER Phase 1 landed: ``services/gateway/adapters/**`` + ``factory.py`` +
``dispatch.py`` copied verbatim with gateway-internal imports rewritten to this
package (plus ``caching.py``/``unified.py`` closure); the gateway originals stay
until Phase 3 deletes them after review. ``translators.py`` stays gateway-side
(public payloads never reach runtime) and ``provider_health`` stays shared.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import logging
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

from tollms.core.exceptions import (
    ApplicationException,
    ValidationError,
    classify_provider_failure,
)
from tollms.models.provider import Provider, ProviderType
from tollms.models.registered_model import CHAT_ENDPOINTS
from tollms.services.adapters.base import ChatMessage, MediaPart
from tollms.services.adapters.factory import build_adapter
from tollms.services.adapters.unified import UnifiedRequest
from tollms.services.reliability import breaker as _breaker

from apps.runtime_app.schemas import UnifiedProviderRequest

logger = logging.getLogger(__name__)

# v1 invoke scope: chat streams/collects + embeddings passthrough. Binary
# endpoints (images/video/speech/transcriptions, image edits) have no JSON
# carrier on this contract version -> 422 with a named reason (see invoke).
V1_NON_CHAT_ENDPOINTS = frozenset({"embeddings"})
SUPPORTED_ENDPOINTS = frozenset(set(CHAT_ENDPOINTS) | V1_NON_CHAT_ENDPOINTS)

AdapterFactory = Any  # (provider_type, endpoint, model_id, credentials) -> adapter
ProbeFn = Any  # async (provider_type_enum, credentials) -> (valid, msg, ms, [DiscoveredModel])


def parse_provider_type(value: str) -> ProviderType:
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
            f"endpoint {endpoint!r} is not supported by S2 v1 "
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
    provider_type = parse_provider_type(provider_type_value)
    provider = Provider(
        name="s2-transient", provider_type=provider_type, credentials_encrypted="",
    )
    model = SimpleNamespace(
        model_id=split_model_identifier(model_identifier),
        primary_endpoint=endpoint,  # request endpoint wins (factory prefers it)
        endpoint_type=endpoint,
        supports_image_generation=False,
        max_output_tokens=None,
    )
    return build_adapter(provider, model, credentials or {}, transport)


def to_canonical_messages(body: UnifiedProviderRequest) -> list[ChatMessage]:
    """Pydantic wire messages -> canonical dataclasses (system prepended)."""
    unified = UnifiedRequest(
        endpoint=body.endpoint,
        model_identifier=body.model_identifier,
        messages=[
            ChatMessage(
                role=m.role, content=m.content,
                media=[MediaPart(kind=p.kind, mime_type=p.mime_type,
                                 data_b64=p.data_b64, filename=p.filename)
                       for p in m.media],
                extra=dict(m.extra),
            )
            for m in body.messages
        ],
        system=body.system,
    )
    return unified.as_chat_messages()


def apply_request_tuning(adapter, body: UnifiedProviderRequest) -> None:
    """Reasoning level + deadline cap. Mirrors the gateway's adapter setup."""
    adapter.reasoning_level = body.reasoning_level
    if body.max_tokens is not None:
        adapter.max_output_tokens = body.max_tokens
    family_timeout = float(getattr(adapter, "timeout", 120.0) or 120.0)
    adapter.timeout = min(family_timeout, body.deadline_ms / 1000.0)


async def chat_stream_call(adapter, messages, tools, tool_choice):
    """chat_stream with the canonical legacy-adapter fallback (base.py:218)."""
    if "tools" in inspect.signature(adapter.chat_stream).parameters:
        return adapter.chat_stream(messages, tools=tools, tool_choice=tool_choice)
    return adapter.chat_stream(messages)  # pragma: no cover - legacy adapters


def provider_error_payload(exc: BaseException, request_id: str) -> tuple[int, dict]:
    """Classify + envelope with the NEW additive raw-signal fields (§7)."""
    classified = classify_provider_failure(exc)
    status = getattr(classified, "status_code", 502)
    payload = classified.to_payload()
    provider_status: int | None = None
    provider_code: str | None = None
    response = getattr(exc, "response", None)
    raw_status = getattr(response, "status_code", None)
    if isinstance(raw_status, int):
        provider_status = raw_status
    else:
        for attr in ("status_code", "status", "code"):
            candidate = getattr(exc, attr, None)
            if isinstance(candidate, int):
                provider_status = candidate
                break
            if isinstance(candidate, str) and candidate and provider_code is None:
                provider_code = candidate[:120]
    payload["provider_status"] = provider_status
    payload["provider_code"] = provider_code
    payload["request_id"] = request_id
    return status, payload


def sse_data(payload: dict) -> str:
    return f"data: {json.dumps(payload, default=str)}\n\n"


def sse_error(payload: dict) -> str:
    return f"event: error\ndata: {json.dumps(payload, default=str)}\n\n"


def interrupted_event(request_id: str) -> str:
    return sse_error(_breaker.interrupted_envelope(trace_id=request_id))


def probe_cache_key(provider_type_value: str, fingerprint_source: str) -> str:
    digest = hashlib.sha256(
        f"{provider_type_value.lower()}|{fingerprint_source}".encode()
    ).hexdigest()[:32]
    return f"tollma:s2:probe:{digest}"  # tollma: prefix => suite flush stays hermetic


def utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def default_probe_fn(provider_type: ProviderType, credentials: dict):
    """Canonical draft validate+discover (no persistence, no repo mapping)."""
    from tollms.api.providers.service import draft_validate

    valid, message, latency, discovered = await draft_validate(
        provider_type, credentials, transport=None, db=None,
    )
    return valid, message, latency, discovered
