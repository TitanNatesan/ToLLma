"""POST /internal/v1/probe — credential validation + model discovery.

Canonical path: ``services.adapters.execution.run_probe`` (validate via the
adapter, discover on success, zero persistence) + canonical
``sanitize_validation_message`` (probe errors never carry secret material).
Results are cached in Valkey (probe caching is provider-runtime's only cache use);
failures and successes both cache — mirroring ``check_provider``.

Secrets never land in Valkey: the key is a sha256 fingerprint and the value
holds only validity + discovered metadata. Inline ``credentials`` bodies are
used in memory for the probe and dropped; ``credential_ref`` bodies resolve
through the ``CredentialProvider`` seam (purpose=probe, audit-logged).
"""

from __future__ import annotations

import json
import logging

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from tollms.api.internal_auth import normalize_request_id
from tollms.core.exceptions import ValidationError
from tollms.services.cache import constants as cache_ttl
from tollms.services.cache.manager import get_manager
from tollms.core.sanitize import sanitize_validation_message

from apps.runtime_app import auth as _auth
from apps.runtime_app.schemas import ProbeRequest, ProbeResponse
from apps.runtime_app.wiring import default_probe_fn, parse_provider_type, probe_cache_key

logger = logging.getLogger(__name__)

router = APIRouter(tags=["internal-s2"])


@router.post("/internal/v1/probe", dependencies=[Depends(_auth.require_internal_auth)])
async def probe(body: ProbeRequest, request: Request):
    _auth.require_service_identity(
        body.service_identity, request=request,
        allowed=_auth.PROBE_ALLOWED_IDENTITIES, route="provider-runtime probe",
    )
    provider_type = parse_provider_type(body.provider_type)
    raw_rid = request.headers.get("x-request-id")
    request_id = (normalize_request_id(raw_rid, required=True)
                  if raw_rid is not None else normalize_request_id(None))

    if body.credential_ref is not None:
        resolved = await request.app.state.credential_provider.resolve(
            body.credential_ref, request_id=request_id, purpose="probe",
        )
        if resolved.provider_type != provider_type.value:
            raise ValidationError(
                f"credential ref backs {resolved.provider_type}, "
                f"not {provider_type.value}"
            )
        credentials, fingerprint = resolved.credentials, f"ref:{body.credential_ref.ref}"
    else:
        if not isinstance(body.credentials, dict) or not body.credentials:
            raise ValidationError("credentials must be a non-empty object")
        credentials = body.credentials
        fingerprint = "inline:" + json.dumps(credentials, sort_keys=True, default=str)

    cache_key = probe_cache_key(provider_type.value, fingerprint)
    manager = get_manager()
    hit = await manager.get(cache_key)
    if isinstance(hit, dict) and "valid" in hit:
        logger.info("s2 probe cache hit: %s", provider_type.value)
        content = ProbeResponse(**hit).model_dump(mode="json")
        if not content.get("valid", True):
            return JSONResponse(status_code=502, content=content)
        return content

    probe_fn = getattr(request.app.state, "probe_fn", None) or default_probe_fn
    valid, message, latency, discovered = await probe_fn(provider_type, credentials)
    message = sanitize_validation_message(message) or ""
    payload = {
        "valid": bool(valid),
        "message": message,
        "latency_ms": float(latency),
        "models": [
            {
                "model_id": d.model_id,
                "name": d.name or d.model_id,
                "endpoint_type": d.endpoint_type or "chat_completions",
                "context_window": d.context_window,
                "max_output_tokens": d.max_output_tokens,
                "primary_endpoint": d.primary_endpoint,
                "supported_endpoints": list(d.supported_endpoints or []),
            }
            for d in (discovered or [])
        ],
    }
    # Cache tolerant: a Valkey outage degrades to uncached probes, never 500.
    await manager.set(cache_key, payload, ttl=cache_ttl.VALIDATION)
    if not valid:
        return JSONResponse(status_code=502, content=payload)
    return ProbeResponse(**payload).model_dump(mode="json")
