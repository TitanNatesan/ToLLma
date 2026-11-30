"""workspace internal summarize / compaction entry (same-process seam).

Contract §18 (generation lifecycle proposal): workspace owns message rows, so
compaction — which appends a ``Role.SUMMARY`` node and advances the leaf —
stays here. The gateway never compacts directly; in same-process the in-request
``ensure_budget`` auto-compact still runs in-process (same deployable), and
this endpoint covers explicit gateway-driven summarize calls (manual UI
compact keeps using ``POST /api/v1/conversations/{id}/compact`` unchanged).

No logic changes: this module is a thin HTTP + in-process wrapper over
``api.conversations.compaction.compact_request`` / ``compact_conversation``
(two-phase: snapshot under the conv lock, lock-free summarizer LLM call via
the selected model's own adapter — never a gateway round-trip, tripwire
preserved). Thresholds, window fallback (registered model -> repository
match -> 422), and 409 stale-race semantics are untouched.
"""

from __future__ import annotations

import logging
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from tollms.api.conversations.schemas import CompactResponse
from tollms.api.internal_auth import require_internal_auth
from tollms.core.deps import get_db
from tollms.core.exceptions import ValidationError

logger = logging.getLogger(__name__)

internal_router = APIRouter(prefix="/internal/v1", tags=["internal-compaction"])


class SummarizeRequest(BaseModel):
    conversation_id: uuid.UUID
    trigger: Literal["manual", "auto"] = "manual"
    system_for_estimate: str | None = None
    pending_text: str | None = None


async def summarize(
    db: Session,
    *,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID | None,
    trigger: str = "manual",
    system_for_estimate: str | None = None,
    pending_text: str | None = None,
) -> CompactResponse:
    """In-process compaction entry. Delegates verbatim to compaction."""
    from tollms.api.conversations import compaction as _compaction

    if trigger not in ("manual", "auto"):
        raise ValidationError(f"unknown summarize trigger: {trigger!r}")
    if trigger == "manual":
        # Manual path resolves the pair + window itself (422 when unknown).
        # Pending/system overrides are auto-path only; manual ignores them
        # (same as the existing POST /compact endpoint).
        _ = (system_for_estimate, pending_text)
        return await _compaction.compact_request(db, conversation_id, user_id)
    # Auto path needs the resolved pair: reuse the manual resolver, then run
    # one inline compact with min_ratio=None (auto edge, not the 20% floor).
    from tollms.api.conversations import service as _conv_service

    conv = _conv_service.get_conversation(db, conversation_id, user_id)
    rows = _conv_service.active_path(db, conversation_id, user_id)
    provider, model = _compaction._resolve_pair(db, conv, rows)
    window = _compaction.resolve_context_window(db, provider, model)
    if window is None:
        raise ValidationError("unknown context window: cannot auto-compact")
    adapter = _compaction._build_adapter(provider, model)
    return await _compaction.compact_conversation(
        db, conv_id=conversation_id, user_id=user_id, trigger="auto",
        provider=provider, model=model, adapter=adapter, window=window,
        min_ratio=None, system_for_estimate=system_for_estimate,
        pending_text=pending_text,
    )


@internal_router.post("/summarize", response_model=CompactResponse)
async def post_summarize(
    data: SummarizeRequest,
    _: None = Depends(require_internal_auth),
    db: Session = Depends(get_db),
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
    x_user_id: str | None = Header(default=None, alias="X-User-ID"),
) -> CompactResponse:
    if not x_request_id or not x_request_id.strip():
        raise ValidationError("X-Request-ID header is required")
    # X-User-ID is service-asserted: the gateway forwards the key-context
    # user_id resolved from the caller key, never raw client input. Missing
    # identity fails closed — user_id=None would skip the ownership check in
    # get_conversation/active_path (any-conversation IDOR).
    if not x_user_id or not x_user_id.strip():
        raise ValidationError("X-User-ID header is required")
    try:
        user_id = uuid.UUID(x_user_id.strip())
    except (ValueError, TypeError):
        raise ValidationError("invalid X-User-ID header") from None
    result = await summarize(
        db, conversation_id=data.conversation_id, user_id=user_id,
        trigger=data.trigger, system_for_estimate=data.system_for_estimate,
        pending_text=data.pending_text,
    )
    logger.info(
        "internal summarize conv=%s trigger=%s summary=%s",
        data.conversation_id, data.trigger, result.summary_message_id,
    )
    return result
