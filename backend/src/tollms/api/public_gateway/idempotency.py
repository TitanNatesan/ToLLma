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
import time
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from tollms.services.api_keys.keys import KeyContext
from tollms.services.gateway.costing import CostBreakdown, UsageTokens
from tollms.services.gateway.model_resolution import ResolvedModel, resolve_model
from tollms.services.gateway.unified import UnifiedRequest
from tollms.services.reliability import idempotency as idem_store


logger = logging.getLogger(__name__)


# Runtime-only aliases for _shared-owned types (annotations stay strings via
# `from __future__ import annotations`, so these never resolve at runtime).
# Real objects are reached via deferred `import _shared` inside functions.
_Prepared = Any
ClientMeta = Any
ChatOutcome = Any
MediaOutcome = Any
StreamResult = Any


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


def _stored_chat_outcome(
    prepared: _Prepared,
    *,
    text: str,
    usage: UsageTokens,
    total: int,
    breakdown: CostBreakdown,
    tool_calls: list[dict[str, Any]] | None,
    finish_reason: str | None,
    estimated: bool,
) -> dict[str, Any]:
    return {
        "kind": "chat",
        "text": text,
        "usage": {
            "prompt": usage.prompt, "completion": usage.completion,
            "cache_read": usage.cache_read, "cache_write": usage.cache_write,
            "reasoning": usage.reasoning,
        },
        "total": total,
        "cost": {
            "input": str(breakdown.input_cost), "output": str(breakdown.output_cost),
            "total": str(breakdown.total_cost),
            "cache_read": str(breakdown.cache_read_cost),
            "cache_write": str(breakdown.cache_write_cost),
            "reasoning": str(breakdown.reasoning_cost),
        },
        "tool_calls": [dict(call) for call in (tool_calls or [])],
        "finish_reason": finish_reason,
        "estimated": bool(estimated),
        "model_identifier": prepared.unified.model_identifier,
        "endpoint": prepared.unified.endpoint,
        "provider_label": prepared.provider_label,
        "model_label": prepared.model_label,
    }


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


def _rebuild_chat_outcome(stored: dict[str, Any], meta: ClientMeta) -> ChatOutcome:
    import tollms.api.public_gateway._shared as _sh

    usage_d = stored.get("usage") or {}
    usage = UsageTokens(
        prompt=int(usage_d.get("prompt") or 0),
        completion=int(usage_d.get("completion") or 0),
        cache_read=int(usage_d.get("cache_read") or 0),
        cache_write=int(usage_d.get("cache_write") or 0),
        reasoning=int(usage_d.get("reasoning") or 0),
    )
    cost_d = stored.get("cost") or {}
    breakdown = CostBreakdown(
        input_cost=Decimal(str(cost_d.get("input") or 0)),
        output_cost=Decimal(str(cost_d.get("output") or 0)),
        total_cost=Decimal(str(cost_d.get("total") or 0)),
        cache_read_cost=Decimal(str(cost_d.get("cache_read") or 0)),
        cache_write_cost=Decimal(str(cost_d.get("cache_write") or 0)),
        reasoning_cost=Decimal(str(cost_d.get("reasoning") or 0)),
    )
    return _sh.ChatOutcome(
        request_id=meta.request_id,
        model_identifier=str(stored.get("model_identifier") or ""),
        provider_label=str(stored.get("provider_label") or ""),
        text=str(stored.get("text") or ""),
        usage=usage,
        total_tokens=int(stored.get("total") or (usage.prompt + usage.completion)),
        breakdown=breakdown,
        latency_ms=0.0,
        estimated=bool(stored.get("estimated")),
        tool_calls=list(stored.get("tool_calls") or []),
        finish_reason=stored.get("finish_reason"),
    )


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


class _ReplayAdapter:
    """Re-emits a stored chat outcome as provider chunks (stream replays).

    Lets replays reuse the exact SSE frame builders with zero provider I/O.
    """

    def __init__(self, stored: dict[str, Any]) -> None:
        self._stored = stored
        self.max_output_tokens = None
        self.reasoning_level = None
        self.prompt_cache = None

    async def chat_stream(self, messages, tools=None, tool_choice=None):  # noqa: ANN001, ANN201
        from tollms.services.gateway.adapters.base import StreamChunk as _Chunk

        for position, call in enumerate(self._stored.get("tool_calls") or []):
            yield _Chunk(tool_call_delta={
                "index": position,
                "id": call.get("id") or f"call_{position}",
                "name": call.get("name") or "",
                "arguments_delta": call.get("arguments") or "",
            })
        text = self._stored.get("text") or ""
        if text:
            yield _Chunk(delta=text)
        usage = self._stored.get("usage") or {}
        yield _Chunk(
            delta="",
            prompt_tokens=int(usage.get("prompt") or 0),
            completion_tokens=int(usage.get("completion") or 0),
            total_tokens=int(self._stored.get("total") or 0),
        )


async def _replay_stored(
    db: Session,
    ctx: KeyContext,
    unified: UnifiedRequest,
    meta: ClientMeta,
    stored: dict[str, Any],
) -> ChatOutcome | MediaOutcome | StreamResult:
    """Rebuild a stored idempotent outcome with zero provider I/O and zero
    accounting touch (the winner's reservation + audit row stay the single
    record). Streaming replays re-emit the stored text as fresh SSE."""
    import tollms.api.public_gateway._shared as _sh

    outcome = idem_store.replay_response(stored)
    if unified.stream and unified.endpoint in _sh.CHAT_ENDPOINTS and outcome.get("kind") == "chat":
        resolved: ResolvedModel = resolve_model(
            db, unified.model_identifier, ctx.user_id, org_ids=_sh._caller_org_ids(db, ctx) or None,
        )
        provider, model = resolved.provider, resolved.model
        replayed = _sh._Prepared(
            ctx=ctx, meta=meta, unified=unified, provider=provider, model=model,
            adapter=_ReplayAdapter(outcome), messages=[], history_text="",
            started=time.monotonic(), is_replay=True,
        )
        replayed.org_cap = _sh._org_cap_usd(db, ctx)
        return _sh.StreamResult(iterator=_sh._stream_chat(replayed, db))
    if outcome.get("kind") == "media":
        return _rebuild_media_outcome(outcome, meta)
    return _rebuild_chat_outcome(outcome, meta)
