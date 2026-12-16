"""Exactly-once terminal path for background generations (GEN-FINALIZE).

``TerminalWrite``/price/terminal-payload helpers plus ``FinalizeMixin``
(``_finish_*``/``_started``/``_price``/``_store_final``/``_store_run``), mixed
into ``GenerationManager`` in ``tollms.services.generation``. Everything here
is a verbatim move from ``services/generation.py`` — ``self`` in the mixin
methods resolves via the manager at runtime, so bodies are byte-identical.
"""

import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

from tollms.core.exceptions import classify_provider_failure
from tollms.models.message import Message, MessageStatus
from tollms.models.message_history import GenerationRun
from tollms.services.clients import workspace as workspace_client
from tollms.services.gateway import key_policy
from tollms.services.adapters.base import ChatResult
from tollms.services.gateway.costing import CostBreakdown, UsageTokens, calculate, is_priced, prices_for_model, pricing_pin
from tollms.services.tokens import estimate_tokens

from tollms.services.generation.driver import ActiveGeneration, GenerationSpec, _utcnow

logger = logging.getLogger(__name__)


@dataclass
class TerminalWrite:
    """Plain-data terminal payload for the message row (workspace ``messages`` row).

    Everything ``PersistPort.save_terminal`` needs; the ORM row id comes from
    ``spec.generation_id`` (generation id == message id, unchanged).
    """

    text: str
    tokens: UsageTokens
    breakdown: CostBreakdown
    latency_ms: float
    status: MessageStatus
    error: str | None = None
    estimated: bool = False
    finish_reason: str | None = None
    pricing_version: str | None = None
    priced: bool = True


def _media_breakdown(spec: GenerationSpec, *, partial: bool = False):
    """(CostBreakdown, estimated) for media specs; None for token-priced runs.

    Actual provider usage (the adapter's ``final_cost``) always wins. Partial
    media content (cancel/failure before the media existed) bills nothing.
    Token-priced runs always fall through to the caller so provider-reported
    usage wins and estimates apply to partial content.
    """
    adapter_cost = getattr(getattr(spec, "adapter", None), "final_cost", None)
    if adapter_cost is not None:
        cost = Decimal(str(adapter_cost.estimated_cost))
        return CostBreakdown(output_cost=cost, total_cost=cost), bool(adapter_cost.estimated)
    if spec.media_cost is None:
        return None
    if partial:
        return CostBreakdown(), False
    cost = Decimal(str(spec.media_cost))
    return CostBreakdown(output_cost=cost, total_cost=cost), True


def _terminal_payload(spec, result, tokens, breakdown, estimated, status, latency_ms, error=None, attachments: list | None = None) -> dict:
    cost = breakdown.legacy_triplet()
    payload = {
        "done": True,
        "generation_id": str(spec.generation_id),
        "message_id": str(spec.generation_id),
        "status": status.value,
        "provider_name": spec.provider_name or spec.provider_type,
        "model_name": spec.model_name or spec.model_label,
        "usage": {
            "prompt_tokens": tokens.prompt, "completion_tokens": tokens.completion,
            "total_tokens": tokens.prompt + tokens.completion,
            "cache_read_tokens": tokens.cache_read, "cache_write_tokens": tokens.cache_write,
            "reasoning_tokens": tokens.reasoning,
        },
        "cost": {
            "input_cost": str(cost[0]), "output_cost": str(cost[1]), "total_cost": str(cost[2]),
            "cache_read_cost": str(breakdown.cache_read_cost),
            "cache_write_cost": str(breakdown.cache_write_cost),
            "reasoning_cost": str(breakdown.reasoning_cost),
        },
        "usage_estimated": estimated,
        "latency_ms": latency_ms,
        "attachments": list(attachments or []),
    }
    if error:
        payload["error"] = error
    if getattr(spec, "error_code", None):
        payload["error_code"] = spec.error_code
    return payload


class _PriceHolder:
    """Duck-typed model prices for prices_for_model (ORM rows stay put)."""

    def __init__(self, spec: GenerationSpec) -> None:
        def _dec(value: object) -> Decimal:
            try:
                return Decimal(str(value))
            except Exception:
                return Decimal(0)

        self.input_price = _dec(spec.input_price)
        self.output_price = _dec(spec.output_price)
        self.cache_read_price = _dec(spec.cache_read_price)
        self.cache_write_price = _dec(spec.cache_write_price)


def _price_holder(spec: GenerationSpec) -> _PriceHolder:
    return _PriceHolder(spec)


def _promptlog_status(status, text: str | None) -> str:
    """Terminal message status -> ledger status. Cancelled runs that produced
    text are partial; empty cancels stay cancelled."""
    from tollms.models.message import MessageStatus

    if status == MessageStatus.CANCELLED and (text or "").strip():
        return "partial"
    return {
        MessageStatus.COMPLETED: "completed",
        MessageStatus.CANCELLED: "cancelled",
        MessageStatus.FAILED: "failed",
    }.get(status, "failed")


def _reconcile_key_policy(spec: GenerationSpec, *, completed: bool, result: ChatResult, tokens, breakdown) -> None:
    """Swap the pre-spawn Valkey reservation for actual usage. Never raises.

    Completed token runs bill actuals (provider-reported or the text estimate,
    same as the public gateway). Failed/cancelled runs bill their estimated
    actuals when partial output exists (the provider bills server-side
    generation even when delivery fails), and release the reservation (0/0)
    only when nothing billable was produced. Media runs bill the adapter's
    actual cost (or the rate-card estimate) with zero tokens.
    """
    if spec.key_ctx is None or spec.key_request_id is None:
        return
    try:
        media = spec.media_cost is not None or getattr(
            getattr(spec, "adapter", None), "final_cost", None
        ) is not None
        if media:
            actual_tokens = 0
            actual_cost = breakdown.total_cost if completed else Decimal(0)
        elif completed or result.prompt_tokens or result.completion_tokens or result.total_tokens or result.text:
            actual_tokens = tokens.prompt + tokens.completion
            actual_cost = breakdown.total_cost
        else:
            actual_tokens, actual_cost = 0, Decimal(0)
        key_policy.reconcile_chat_usage(
            spec.key_ctx,
            provider_id=spec.provider_id,
            model_id=spec.model_id,
            tokens=actual_tokens,
            cost=actual_cost,
            request_id=spec.key_request_id,
            org_cap=Decimal(spec.key_org_cap) if spec.key_org_cap else None,
        )
    except Exception:
        logger.warning(
            "generation %s: key usage reconciliation failed", spec.generation_id, exc_info=True
        )


class FinalizeMixin:
    """Terminal-path half of ``GenerationManager`` (verbatim ``_finish_*`` etc.)."""

    async def _finish_completed(self, db, spec: GenerationSpec, result: ChatResult) -> dict:
        """Completed path: price provider-reported actuals, store the terminal
        row, reconcile the key reservation to actuals, feed breaker success,
        persist inline images, and refresh active-state/usage caches."""
        tokens, breakdown, estimated, price_pin, priced = self._price(db, spec, result, partial=False)
        latency_ms = (datetime.now(timezone.utc) - self._started(db, spec)).total_seconds() * 1000
        await self._store_final(db, spec, result.text, tokens, breakdown, latency_ms, MessageStatus.COMPLETED, None, estimated,
                                finish_reason=result.finish_reason, pricing_version=price_pin, priced=priced)
        self._breaker_done(spec, None)
        attachments = self._store_inline_images(db, spec, result)
        await self._cache_write_state(spec, MessageStatus.COMPLETED.value, result.text)
        self._invalidate_usage(spec)
        return _terminal_payload(spec, result, tokens, breakdown, estimated, MessageStatus.COMPLETED, latency_ms, attachments=attachments)

    async def _finish_cancelled(
        self, db, spec: GenerationSpec, active: ActiveGeneration, result: ChatResult, failed: bool = False
    ) -> dict:
        """User cancel (or shutdown/interruption) path: persist partial text
        with estimated usage; `failed=True` stores FAILED instead of
        CANCELLED and records the fail reason as the row error."""
        reason = active.fail_reason
        status = MessageStatus.FAILED if failed or reason else MessageStatus.CANCELLED
        error = reason if failed else None
        tokens, breakdown, estimated, price_pin, priced = self._price(db, spec, result, partial=True)
        latency_ms = (datetime.now(timezone.utc) - self._started(db, spec)).total_seconds() * 1000
        await self._store_final(db, spec, result.text, tokens, breakdown, latency_ms, status, error, estimated,
                                finish_reason=result.finish_reason, pricing_version=price_pin, priced=priced)
        await self._cache_write_state(spec, status.value, result.text)
        self._invalidate_usage(spec)
        return _terminal_payload(spec, result, tokens, breakdown, estimated, status, latency_ms, error)

    async def _finish_failed(self, db, spec: GenerationSpec, result: ChatResult, error: str) -> dict:
        """Failed path: classify the provider failure into `spec.error_code`,
        feed the breaker, price any partial output as estimated, store the
        FAILED terminal row, and reconcile the key reservation for it."""
        classified = classify_provider_failure(RuntimeError(error))
        self._breaker_done(spec, RuntimeError(error))
        spec.error_code = classified.code.value
        tokens, breakdown, estimated, price_pin, priced = self._price(db, spec, result, partial=True)
        latency_ms = (datetime.now(timezone.utc) - self._started(db, spec)).total_seconds() * 1000
        await self._store_final(db, spec, result.text, tokens, breakdown, latency_ms, MessageStatus.FAILED, error, estimated,
                                finish_reason=result.finish_reason, pricing_version=price_pin, priced=priced)
        await self._cache_write_state(spec, MessageStatus.FAILED.value, result.text)
        self._invalidate_usage(spec)
        return _terminal_payload(spec, result, tokens, breakdown, estimated, MessageStatus.FAILED, latency_ms, error)

    def _started(self, db, spec: GenerationSpec) -> datetime:
        try:
            row = db.get(Message, spec.generation_id)
            if row is not None and row.started_at is not None:
                return row.started_at
        except Exception:
            logger.warning("generation %s: started_at read failed", spec.generation_id, exc_info=True)
        return _utcnow()

    def _price(self, db, spec: GenerationSpec, result: ChatResult, *, partial: bool):
        """Provider usage wins; otherwise estimate from text (always estimated
        for partial/cancelled/failed content). Media generations use the
        media rate card instead of token pricing. Fourth element is the
        price valid-as-of pin for the ledger."""
        media = _media_breakdown(spec, partial=partial)
        if media is not None:
            breakdown, estimated = media
            return UsageTokens(), breakdown, estimated, "media-rate-card", True
        estimated = partial
        prompt, completion = result.prompt_tokens, result.completion_tokens
        if not prompt and not completion:
            if not (result.text or "").strip():
                prompt, completion, estimated = 0, 0, False
            else:
                prompt, completion = estimate_tokens(spec.history_text), estimate_tokens(result.text)
                estimated = True
        tokens = UsageTokens(
            prompt=prompt, completion=completion,
            cache_read=result.cache_read_tokens or 0,
            cache_write=result.cache_write_tokens or 0,
            reasoning=result.reasoning_tokens or 0,
        )
        try:
            # SEAM: workspace model-entry (POST /internal/v1/model-entry) via
            # the client; same-process fallback keeps pricing byte-identical.
            repo = workspace_client.find_model_entry(db, spec.provider_type, spec.model_label)
        except Exception:
            logger.warning("generation %s: repository pricing lookup failed", spec.generation_id, exc_info=True)
            repo = None
        prices = prices_for_model(_price_holder(spec), repo)
        breakdown = calculate(tokens, prices)
        return tokens, breakdown, estimated, pricing_pin(repo), is_priced(prices)

    async def _store_final(
        self, db, spec, text, tokens, breakdown, latency_ms, status, error, estimated: bool = False,
        finish_reason: str | None = None, pricing_version: str | None = None,
        priced: bool = True,
    ) -> None:
        """Terminal write: persist row/run -> prompt log -> canonical accounting
        finalize (ledger + compatibility projection + outbox in one tx).
        Failures propagate so a generation is never reported successful
        without a committed ledger row."""
        from tollms.services import accounting

        try:
            wrote = self._persist.save_terminal(
                db, spec,
                TerminalWrite(
                    text=text, tokens=tokens, breakdown=breakdown,
                    latency_ms=latency_ms, status=status, error=error,
                    estimated=estimated, finish_reason=finish_reason,
                    pricing_version=pricing_version, priced=priced,
                ),
            )
            if not wrote:
                return
            self._store_run(db, spec, text, tokens, breakdown, latency_ms, status, error)
            await self._promptlog_capture(
                db, spec, text, tokens,
                status=_promptlog_status(status, text),
                latency_ms=latency_ms, estimated=estimated,
                cost=breakdown if priced else None,
                pricing_version=pricing_version if priced else None,
                priced=priced,
                finish_reason=finish_reason,
                status_message=error if status == MessageStatus.FAILED else None)
            status_value = {
                MessageStatus.COMPLETED: "success",
                MessageStatus.CANCELLED: "cancelled",
                MessageStatus.FAILED: "failed",
            }.get(status, "failed")
            error_code = spec.error_code if status == MessageStatus.FAILED else None
            request_id = spec.key_request_id or f"generation:{spec.generation_id}"
            cost = breakdown.legacy_triplet()
            accounting.finalize(
                db,
                request_id=request_id,
                source="internal_chat",
                status=status_value,
                user_id=spec.user_id,
                organization_id=spec.org_id,
                api_key_id=spec.api_key_id,
                provider_id=spec.provider_id,
                model_id=spec.model_id,
                conversation_id=spec.conversation_id,
                message_id=spec.generation_id,
                endpoint="chat",
                prompt_tokens=tokens.prompt,
                completion_tokens=tokens.completion,
                cache_read_tokens=tokens.cache_read,
                cache_write_tokens=tokens.cache_write,
                reasoning_tokens=tokens.reasoning,
                total_tokens=tokens.prompt + tokens.completion,
                input_cost=cost[0] if priced else None,
                output_cost=cost[1] if priced else None,
                total_cost=cost[2] if priced else None,
                cache_read_cost=breakdown.cache_read_cost if priced else None,
                cache_write_cost=breakdown.cache_write_cost if priced else None,
                reasoning_cost=breakdown.reasoning_cost if priced else None,
                usage_estimated=estimated,
                pricing_version=pricing_version if priced else None,
                latency_ms=latency_ms,
                request_started_at=self._started(db, spec),
                request_completed_at=_utcnow(),
                error_code=error_code,
                provider_label=spec.provider_type.lower(),
                model_label=spec.model_label,
                is_streaming=True,
                is_regeneration=spec.is_regeneration,
                projection="request_logs",
            )
            db.commit()
            if status in (MessageStatus.COMPLETED, MessageStatus.CANCELLED) and (text or "").strip():
                self._guardrail_post(db, spec, text)
        except Exception:
            db.rollback()
            logger.warning("generation %s: final store failed", spec.generation_id, exc_info=True)
            raise

    def _store_run(
        self, db, spec, text, tokens, breakdown, latency_ms, status, error
    ) -> None:
        """Keep the regeneration history row in lockstep with the message."""
        if spec.run_id is None:
            return
        run = db.get(GenerationRun, spec.run_id)
        if run is None:
            return
        run.content = text
        run.status = status.value
        run.is_active = status == MessageStatus.COMPLETED
        run.prompt_tokens = tokens.prompt
        run.completion_tokens = tokens.completion
        run.total_tokens = tokens.prompt + tokens.completion
        run.total_cost = breakdown.legacy_triplet()[2]
        run.latency_ms = latency_ms
        run.error = error
