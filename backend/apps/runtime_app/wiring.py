"""provider-runtime request wiring. No adapter logic lives here — only assembly.

Delegates to the canonical shared modules:
- ``tollms.services.adapters.execution`` (request tuning, unary/stream/probe)
- ``tollms.services.adapters.factory.build_adapter`` (routing + family timeouts)
- ``tollms.services.adapters.dispatch.call_endpoint`` (non-streaming, breaker+retry)
- ``services.reliability.breaker`` (allow/on_success/on_failure,
  interrupted_envelope, provider_timeout)
- ``core.exceptions.classify_provider_failure`` (error taxonomy)

Public payloads never reach runtime (``translators.py`` stays gateway-side).
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any

from tollms.core.exceptions import classify_provider_failure
from tollms.models.provider import ProviderType
from tollms.services.adapters import execution as _execution
from tollms.services.adapters.factory import build_adapter
from tollms.services.reliability import breaker as _breaker

from apps.runtime_app.schemas import UnifiedProviderRequest

AdapterFactory = Any  # (provider_type, endpoint, model_id, credentials) -> adapter
ProbeFn = Any  # async (provider_type_enum, credentials) -> (valid, msg, ms, [DiscoveredModel])


def parse_provider_type(value: str) -> ProviderType:
    return _execution.parse_provider_type(value)


def split_model_identifier(identifier: str) -> str:
    return _execution.split_model_identifier(identifier)


def check_endpoint(endpoint: str) -> str:
    return _execution.check_endpoint(endpoint)


def default_adapter_factory(
    provider_type_value: str,
    endpoint: str,
    model_identifier: str,
    credentials: dict,
    transport=None,
):
    return _execution.default_adapter_factory(
        provider_type_value, endpoint, model_identifier, credentials, transport
    )


def _as_dict(body: Any) -> dict[str, Any]:
    if isinstance(body, dict):
        return body
    if hasattr(body, "model_dump"):
        return body.model_dump(mode="python")
    return dict(vars(body))


def to_canonical_messages(body: UnifiedProviderRequest):
    return _execution.to_canonical_messages(_as_dict(body))


def apply_request_tuning(adapter, body) -> None:
    _execution.apply_request_tuning(adapter, _as_dict(body))


async def chat_stream_call(adapter, messages, tools, tool_choice):
    return await _execution.chat_stream_call(adapter, messages, tools, tool_choice)


def provider_error_payload(exc: BaseException, request_id: str) -> tuple[int, dict]:
    """Classify + envelope with the NEW additive raw-signal fields (§7)."""
    classified = classify_provider_failure(exc)
    status = getattr(classified, "status_code", 502)
    payload = classified.to_payload()
    provider_status: int | None = None
    provider_code: str | None = None
    for source in (exc, classified):
        if provider_code is None:
            code = getattr(source, "provider_code", None)
            if isinstance(code, str) and code:
                provider_code = code[:120]
        if provider_status is None:
            candidate = getattr(source, "provider_status", None)
            if isinstance(candidate, int):
                provider_status = candidate
    if provider_status is None:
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
    """Canonical draft validate+discover directly on adapters (no api import)."""
    return await _execution.run_probe(provider_type, credentials)


def default_probe_adapter_factory():
    """Adapter factory used by run_probe defaults (kept importable for tests)."""
    return build_adapter
