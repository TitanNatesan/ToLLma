"""In-process conversation compaction entry (platform-workspace).

Workspace owns message rows, so compaction — which appends a
``Role.SUMMARY`` node and advances the leaf — stays in-process here.
Platform-workspace owns session/app chat; the Rust gateway owns public LLM
ingress. In-request ``ensure_budget`` auto-compact and manual UI compact
(``POST /api/v1/conversations/{id}/compact``) both stay in-process.

Thin wrapper over ``api.conversations.compaction.compact_request`` /
``compact_conversation`` (two-phase: snapshot under the conv lock, lock-free
summarizer LLM call via the selected model's own adapter). Thresholds, window
fallback (registered model -> repository match -> 422), and 409 stale-race
semantics are untouched.
"""

from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from tollms.api.conversations.schemas import CompactResponse
from tollms.core.exceptions import ValidationError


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
