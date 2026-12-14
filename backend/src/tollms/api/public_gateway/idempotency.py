"""Public gateway idempotency seam: fingerprints, claims, stored outcomes, replays.

Split out of ``public_gateway._shared`` (PY-02 split 6, full remediation):
verbatim moves, no logic change. This module depends only on models, core
and services — never back on ``_shared`` at module import time (deferred
``import _shared`` inside functions preserves the patch surface and keeps
the import direction acyclic). Same-package ONLY; cross-domain private
imports stay banned.
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from tollms.core.exceptions import ValidationError

from tollms.services.api_keys.keys import KeyContext
from tollms.services.adapters.unified import UnifiedRequest
from tollms.services.reliability import idempotency as idem_store


logger = logging.getLogger(__name__)


# Runtime-only aliases for _shared-owned types (annotations stay strings via
# `from __future__ import annotations`, so these never resolve at runtime).
# Real objects are reached via deferred `import _shared` inside functions.
_Prepared = Any
ClientMeta = Any
MediaOutcome = Any


MEDIA_IDEM_MAX_BYTES = 256 * 1024

_STATUS_CODES = {
    401: "UNAUTHENTICATED",
    403: "FORBIDDEN",
    404: "NOT_FOUND",
    409: "CONFLICT",
    422: "VALIDATION_ERROR",
    429: "RATE_LIMITED",
}


def _idem_fingerprint(unified: UnifiedRequest) -> str:
    """Request shape the idempotency key maps to (endpoint + model + body)."""
    messages = [
        {
            "role": message.role,
            "content": message.content,
            "media": [
                {"kind": part.kind, "mime": part.mime_type, "len": len(part.data_b64)}
                for part in message.media
            ],
            "extra": message.extra,
        }
        for message in unified.messages
    ]
    return idem_store.fingerprint({
        "endpoint": unified.endpoint,
        "model": unified.model_identifier,
        "stream": unified.stream,
        "system": unified.system,
        "max_tokens": unified.max_tokens,
        "temperature": unified.temperature,
        "top_p": unified.top_p,
        "stop": unified.stop,
        "tools": unified.tools,
        "tool_choice": unified.tool_choice,
        "reasoning_level": unified.reasoning_level,
        "prompt": unified.prompt,
        "media_options": unified.media_options,
        "response_format": unified.response_format,
        "messages": messages,
        "raw": unified.raw,
    })


def _stored_media_outcome(prepared: _Prepared, outcome: MediaOutcome) -> dict[str, Any]:
    import base64 as _b64

    return {
        "kind": "media",
        "payloads_b64": [_b64.b64encode(payload).decode("ascii") for payload in outcome.payloads],
        "is_video": outcome.is_video,
        "cost": str(outcome.cost),
        "estimated": outcome.estimated,
        "model_identifier": prepared.unified.model_identifier,
        "endpoint": outcome.endpoint,
        "provider_label": prepared.provider_label,
        "model_label": prepared.model_label,
    }


async def _idem_complete(prepared: _Prepared, outcome: dict[str, Any]) -> None:
    """Store the winner's outcome for replays. No-op without a claim. Never raises."""
    try:
        claim = getattr(prepared, "idem", None)
        if claim is None or getattr(prepared, "is_replay", False):
            return
        await idem_store.complete(
            claim.redis_key, {"fingerprint": claim.fingerprint, "outcome": outcome}
        )
    except Exception:
        logger.warning("public gateway: idempotency store failed", exc_info=True)


async def _idem_fail(prepared: _Prepared) -> None:
    """Mark the claim failed so a retry executes fresh. Never raises."""
    try:
        claim = getattr(prepared, "idem", None)
        if claim is None:
            return
        await idem_store.fail(claim.redis_key)
    except Exception:
        logger.warning("public gateway: idempotency fail-mark failed", exc_info=True)


async def _idem_wait(claim: Any) -> dict[str, Any]:
    """Wait for a concurrent winner's stored outcome (no replay here).

    Thin wrapper over ``idem_store.wait_for_result`` so the dispatch site in
    ``_shared.execute_unified`` can delegate without touching the store
    directly. Returns the stored outcome dict; raises
    ``conflict_in_progress`` (409) when no result arrives in time. Never
    replays — the caller decides via ``_replay_stored``.
    """
    stored = await idem_store.wait_for_result(claim.redis_key)
    if stored is None:
        raise idem_store.conflict_in_progress()
    return stored


def _rebuild_media_outcome(stored: dict[str, Any], meta: ClientMeta) -> MediaOutcome:
    import base64 as _b64

    import tollms.api.public_gateway._shared as _sh

    return _sh.MediaOutcome(
        request_id=meta.request_id,
        model_identifier=str(stored.get("model_identifier") or ""),
        provider_label=str(stored.get("provider_label") or ""),
        endpoint=str(stored.get("endpoint") or ""),
        payloads=[_b64.b64decode(item) for item in (stored.get("payloads_b64") or [])],
        is_video=bool(stored.get("is_video")),
        cost=Decimal(str(stored.get("cost") or 0)),
        estimated=bool(stored.get("estimated")),
        latency_ms=0.0,
    )


async def _replay_stored(
    db: Session,
    ctx: KeyContext,
    unified: UnifiedRequest,
    meta: ClientMeta,
    stored: dict[str, Any],
) -> MediaOutcome:
    """Rebuild a stored media outcome with zero provider I/O and zero
    accounting touch (the winner's reservation + audit row stay the single
    record). (B1 chat execution was removed: the Rust gateway owns chat now;
    only media replays here.)"""
    outcome = idem_store.replay_response(stored)
    if outcome.get("kind") == "media":
        return _rebuild_media_outcome(outcome, meta)
    raise ValidationError(f"unsupported stored outcome kind: {outcome.get('kind')!r}")
