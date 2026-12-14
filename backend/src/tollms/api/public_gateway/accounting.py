"""Public gateway accounting seam: rate cards, usage, ledger, prompt log.

Split out of ``public_gateway._shared`` (PY-02 split 6, full remediation):
verbatim moves, no logic change. This module depends only on models, core
and services — never back on ``_shared`` at module import time (deferred
``import _shared`` inside functions preserves the _shared.find_for_model /
_shared.log_request / _shared._deterministic_generation_id patch surface
and keeps the import direction acyclic). Same-package ONLY.
"""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from tollms.core.exceptions import ErrorCode, ServiceUnavailableError
from tollms.models.api_key import ApiRequestLog
from tollms.models.provider import Provider
from tollms.models.registered_model import AIModel
from tollms.services.api_keys.keys import KeyContext
from tollms.services.clients import workspace as workspace_client
from tollms.services.cost_estimator import (
    actual_image_cost,
    estimate_image_cost,
    estimate_video_cost,
    media_rate_card,
)
from tollms.services.gateway.api_logs import ApiLogEntry
from tollms.services.gateway.costing import CostBreakdown, UsageTokens
from tollms.services.adapters.unified import UnifiedRequest
from tollms.services.observability.events import incr_counter


logger = logging.getLogger(__name__)


# Runtime-only aliases for _shared-owned types (annotations stay strings via
# `from __future__ import annotations`, so these never resolve at runtime).
_Prepared = Any
ClientMeta = Any


def _media_rate_card_for(db: Session, provider: Provider, model: AIModel):
    import tollms.api.public_gateway._shared as _sh

    # SEAM: workspace model-entry (GET /internal/v1/model-entry).
    return media_rate_card(model, _sh.find_for_model(db, provider.provider_type.value, model.model_id))


def _record_usage(
    ctx: KeyContext,
    provider: Provider,
    model: AIModel,
    *,
    tokens: int,
    cost: Decimal,
    request_id: str | None = None,
    org_cap: Decimal | None = None,
) -> None:
    try:
        import tollms.api.public_gateway._shared as _sh

        # SEAM: route through _shared so the long-standing
        # _shared.record_usage mock point keeps working.
        _sh.record_usage(
            ctx,
            tokens=tokens,
            cost=cost,
            provider_id=provider.id,
            model_id=model.id,
            request_id=request_id,
            org_max_spend_usd=org_cap,
        )
    except Exception:
        logger.warning("public gateway: record_usage failed", exc_info=True)


def _release_reservation(prepared: _Prepared) -> None:
    """Refund the pre-flight reservation when a call ends with no billable usage."""
    _record_usage(
        prepared.ctx, prepared.provider, prepared.model,
        tokens=0, cost=Decimal(0), request_id=prepared.meta.request_id,
        org_cap=prepared.org_cap,
    )


async def _promptlog_capture(db: Session, prepared: _Prepared, *,
                       input_text: str | None, output_text: str | None,
                       status: str, error_code: str | None = None,
                       latency_ms: float | None = None,
                       tokens: UsageTokens | None = None,
                       estimated: bool | None = None,
                       total_tokens: int | None = None,
                       cost: CostBreakdown | None = None,
                       pricing_version: str | None = None,
                       priced: bool = True,
                       finish_reason: str | None = None,
                       status_message: str | None = None) -> None:
    """Prompt-log hook: immutable ledger write, fail-open always. Never raises,
    never touches Valkey usage counters, never logs content or raw keys."""
    try:
        import tollms.api.public_gateway._shared as _sh

        from tollms.services.observability.spans import new_span
        # SEAM: workspace prompt-log-append (POST /internal/v1/prompt-log-append,
        # adopt on (request_id, generation_id)); same-process runs the seam
        # in-process (committed by the seam, fail-open); the verbatim
        # queue.enqueue_post engine stays as the fallback.

        ctx = prepared.ctx
        unified = prepared.unified
        params = {
            k: v for k, v in {
                "temperature": unified.temperature,
                "max_tokens": unified.max_tokens,
                "top_p": unified.top_p,
                "stop": unified.stop,
            }.items() if v is not None
        }
        workspace_client.enqueue_promptlog(
            db, input_text=input_text, output_text=output_text,
            user_id=ctx.user_id, org_id=getattr(ctx, "org_id", None),
            api_key_id=ctx.key_id,
            key_provenance=("organization" if getattr(ctx, "org_id", None)
                            is not None else "personal"),
            provider_id=prepared.provider.id, model_id=prepared.model.id,
            conversation_id=None, endpoint=prepared.unified.endpoint,
            source="external", request_id=prepared.meta.request_id,
            generation_id=_sh._deterministic_generation_id(prepared.meta.request_id),
            trace_id=new_span(prepared.meta.request_id).trace_id,
            session_key=getattr(prepared.meta, "session_key", None),
            status=status,
            tokens=({"prompt": tokens.prompt, "completion": tokens.completion}
                    if tokens is not None else None),
            estimated=estimated,
            full_tokens=(
                {"total": total_tokens, "cache_read": tokens.cache_read,
                 "cache_write": tokens.cache_write, "reasoning": tokens.reasoning}
                if tokens is not None else None),
            cost=(
                {"input": cost.input_cost, "output": cost.output_cost,
                 "total": cost.total_cost} if (cost is not None and priced) else None),
            currency="USD" if (cost is not None and priced) else None,
            pricing_version=pricing_version if priced else None,
            finish_reason=finish_reason,
            model_params=params or None,
            status_message=status_message,
            latency_ms=latency_ms, error_code=error_code, allow_store=True)
    except Exception:
        logger.warning("public gateway promptlog hook failed", exc_info=True)


def _log_request(
    db: Session,
    ctx: KeyContext,
    meta: ClientMeta,
    unified: UnifiedRequest,
    *,
    status: str,
    provider_label: str | None = None,
    model_label: str | None = None,
    error_code: str | None = None,
    latency_ms: float | None = None,
    cost: Decimal | None = None,
    tokens: UsageTokens | None = None,
    total_tokens: int | None = None,
    is_streaming: bool = False,
    usage_estimated: bool = False,
    require_persisted: bool = False,
) -> None:
    """Billing ledger write. Success rows bill: pass require_persisted=True
    so a missing row fails closed (503) instead of succeeding with only a
    warning. Failure/cancel records stay best-effort (never mask the error
    they annotate) — callers leave the flag off. Raises ServiceUnavailableError
    (DATABASE_ERROR, retryable) on ledger failure.
    """
    import tollms.api.public_gateway._shared as _sh

    entry = ApiLogEntry(
        request_id=meta.request_id,
        api_key_id=ctx.key_id,
        user_id=ctx.user_id,
        # Server-derived attribution: the resolving key's org (None = personal).
        org_id=getattr(ctx, "org_id", None),
        provider=provider_label,
        model=model_label,
        endpoint=unified.endpoint,
        status=status,
        error_code=error_code,
        latency_ms=latency_ms,
        cost=cost,
        input_tokens=tokens.prompt if tokens else None,
        output_tokens=tokens.completion if tokens else None,
        cache_read_tokens=tokens.cache_read if tokens else None,
        cache_write_tokens=tokens.cache_write if tokens else None,
        reasoning_tokens=tokens.reasoning if tokens else None,
        total_tokens=total_tokens,
        ip_address=meta.ip_address,
        user_agent=meta.user_agent,
        is_streaming=is_streaming,
        usage_estimated=usage_estimated,
    )
    if require_persisted:
        # Fail-closed: log_request swallows internally, so confirm the row
        # before reporting success. Missing row (or unreadable ledger) ->
        # 503; the caller's except path refunds the still-held Valkey
        # reservation (0/0, reservation intact — ledger runs before Valkey
        # reconcile on success paths) and fails the idempotency claim.
        try:
            # SEAM: platform api_request_logs (POST /internal/v1/ledger-append,
            # target=api_request_logs) via _shared.log_request; same-process
            # runs the ledger seam in-process (adopt-on-request_id + outbox),
            # keeping the savepoint-isolated commit-inside semantics verbatim.
            _sh.log_request(db, entry)
            if db is None:
                # Tests-only db=None callers (mocked log_request): keep the
                # recorded write above, skip the verify read — no Session
                # to read back from. Production Session path below unchanged.
                return
            row = (
                db.query(ApiRequestLog.id)
                .filter(ApiRequestLog.request_id == entry.request_id)
                .first()
            )
            if row is None:
                raise ServiceUnavailableError(
                    "billing ledger unavailable", code=ErrorCode.DATABASE_ERROR,
                )
        except ServiceUnavailableError:
            raise
        except Exception as exc:
            raise ServiceUnavailableError(
                "billing ledger unavailable", code=ErrorCode.DATABASE_ERROR,
            ) from exc
    else:
        try:
            # SEAM: platform api_request_logs (POST /internal/v1/ledger-append,
            # target=api_request_logs) via _shared.log_request; same-process
            # runs the ledger seam in-process (adopt-on-request_id + outbox),
            # keeping the savepoint-isolated commit-inside semantics verbatim.
            _sh.log_request(db, entry)
        except Exception:
            logger.warning("public gateway: log_request failed", exc_info=True)
    # Metrics-only request counter per plane + status (fail-open; the DB row above is the record).
    incr_counter("gateway.request", {"plane": "public", "status": status})


def _usage_details(tokens: UsageTokens, total: int) -> dict[str, Any]:
    usage: dict[str, Any] = {
        "prompt_tokens": tokens.prompt,
        "completion_tokens": tokens.completion,
        "total_tokens": total,
    }
    if tokens.cache_read:
        usage["prompt_tokens_details"] = {"cached_tokens": tokens.cache_read}
    if tokens.reasoning:
        usage["completion_tokens_details"] = {"reasoning_tokens": tokens.reasoning}
    return usage


def _responses_usage_details(tokens: UsageTokens, total: int) -> dict[str, Any]:
    usage: dict[str, Any] = {
        "input_tokens": tokens.prompt,
        "output_tokens": tokens.completion,
        "total_tokens": total,
    }
    if tokens.cache_read:
        usage["input_tokens_details"] = {"cached_tokens": tokens.cache_read}
    if tokens.reasoning:
        usage["output_tokens_details"] = {"reasoning_tokens": tokens.reasoning}
    return usage


def _media_cost(
    db: Session, prepared: _Prepared, options: dict[str, Any], payloads: list[bytes]
) -> tuple[Decimal, bool]:
    """Terminal media costing: provider-reported actual first, rate-card fallback.

    Actual-first with estimated flag (False = provider usage, True = rate-card
    estimate) — never chat-token pricing. Only the returned cost is billed.
    """
    provider, model = prepared.provider, prepared.model
    if prepared.unified.endpoint == "videos":
        card = _media_rate_card_for(db, provider, model)
        estimate = estimate_video_cost(
            model_id=model.model_id,
            seconds=options.get("seconds"),
            size=options.get("size"),
            price_per_second=card.video_per_second,
        )
        return estimate.estimated_cost, True
    usage = getattr(prepared.adapter, "last_media_usage", None)
    count = max(1, len(payloads))
    if isinstance(usage, dict) and usage.get("output_tokens"):
        details = usage.get("input_tokens_details") or {}
        actual = actual_image_cost(
            model_id=model.model_id,
            input_tokens=usage.get("input_tokens"),
            output_tokens=usage.get("output_tokens"),
            text_input_tokens=details.get("text_tokens"),
            image_input_tokens=details.get("image_tokens"),
        )
        if actual is not None:
            return actual.estimated_cost * count, False
    card = _media_rate_card_for(db, provider, model)
    estimate = estimate_image_cost(
        model_id=model.model_id,
        quality=options.get("quality"),
        size=options.get("size"),
        count=count,
        low=card.image_low,
        medium=card.image_medium,
        high=card.image_high,
    )
    return estimate.estimated_cost, True
