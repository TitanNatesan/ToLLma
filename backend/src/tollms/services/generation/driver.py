"""Streaming driver for background generations (GEN-DRIVER).

Module-level stream helpers plus ``DriverMixin`` (``_run``/``_flush``), mixed
into ``GenerationManager`` in ``tollms.services.generation``. Everything here
is a verbatim move from ``services/generation.py`` — ``self`` in the mixin
methods resolves via the manager at runtime, so bodies are byte-identical.
"""

import asyncio
import logging
import time
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from datetime import datetime, timezone
from decimal import Decimal

from tollms.models.message import MessageStatus
from tollms.services.api_keys.keys import KeyContext
from tollms.services.clients import provider_runtime as provider_runtime_client
from tollms.services.adapters.base import (
    THINK_CLOSE,
    THINK_OPEN,
    BaseProviderAdapter,
    ChatMessage,
    ChatResult,
)

logger = logging.getLogger(__name__)

if TYPE_CHECKING:  # pragma: no cover
    from tollms.services.generation import GenerationManager

GENERATION_TTL = 3600
FLUSH_EVERY_CHUNKS = 10
FLUSH_EVERY_SECONDS = 1.0
CANCEL_POLL_EVERY_CHUNKS = 25


@dataclass
class GenerationSpec:
    """Everything the background task needs. Plain data + built adapter."""

    generation_id: uuid.UUID
    conversation_id: uuid.UUID
    user_id: uuid.UUID | None
    adapter: BaseProviderAdapter
    history: list[ChatMessage]
    history_text: str
    # Pricing context (plain values; ORM rows stay in the request session).
    provider_type: str
    model_label: str
    input_price: str
    output_price: str
    cache_read_price: str
    cache_write_price: str
    # Auth session that started this generation (JWT sid) — durable per-session
    # usage/activity for the session-management UI.
    session_id: str | None = None
    # Regeneration + request-log identity (all optional; absent for legacy paths).
    run_id: uuid.UUID | None = None
    is_regeneration: bool = False
    provider_id: uuid.UUID | None = None
    model_id: uuid.UUID | None = None
    # Server-derived org attribution for the org usage ledger: the provider's
    # org when the caller holds ACTIVE membership there, else None (personal).
    # In-app generations carry no API key (api_key_id stays None in the log).
    org_id: uuid.UUID | None = None
    # Session-user key serving a keyed in-app generation (None = legacy keyless).
    api_key_id: uuid.UUID | None = None
    # Key-policy reservation (reserved pre-spawn by the gateway service, None =
    # legacy keyless). The driver reconciles Valkey with actual usage; the org
    # cap rides as str (plain values cross the request/driver boundary).
    key_ctx: KeyContext | None = None
    key_request_id: str | None = None
    key_org_cap: str | None = None
    error_code: str | None = None
    # Time to first streamed token (ms), measured by the driver.
    ttfb_ms: float | None = None
    # Normalized <think> span timing (set by the driver; persisted as
    # messages.thinking_ms — provider-agnostic because every adapter
    # normalizes reasoning into these spans).
    think_started_at: float | None = None
    think_ended_at: float | None = None
    # Media generations: rate-card cost (Decimal) replaces token pricing. The
    # driver prefers the adapter's actual provider-usage cost when it set one.
    media_cost: Decimal | None = None
    media_cost_source: str | None = None
    # Display names for the terminal payload (frontend shows them instead of
    # null). Plain values: ORM rows stay in the request session.
    provider_name: str | None = None
    model_name: str | None = None
    # Canonical runtime envelope (provider/model metadata, tuning, caching,
    # tools). Built by the gateway setup path; None only for legacy callers.
    unified: object | None = None


@dataclass
class ActiveGeneration:
    spec: GenerationSpec
    task: asyncio.Task | None = None
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    fail_reason: str | None = None
    subscribers: set[asyncio.Queue] = field(default_factory=set)
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    session_factory: Callable | None = None
    # Emitted text chunks (shared with the driver loop — no per-chunk copy).
    # Reattach snapshots join this (rare) instead of the DB (stale by a flush).
    parts: list = field(default_factory=list)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _observe_thinking(spec: GenerationSpec, delta: str) -> None:
    """Track normalized <think> span timing. Adapters emit THINK_OPEN/CLOSE
    as whole deltas, so substring checks are exact."""
    if spec.think_started_at is None and THINK_OPEN in delta:
        spec.think_started_at = time.monotonic()
    if (
        spec.think_started_at is not None
        and spec.think_ended_at is None
        and THINK_CLOSE in delta
    ):
        spec.think_ended_at = time.monotonic()


def _thinking_duration_ms(spec: GenerationSpec) -> int | None:
    """Reasoning phase duration. Interrupted reasoning (cancel/fail mid-think)
    ends at finalization time, so 'stopped after Xs' stays truthful."""
    if spec.think_started_at is None:
        return None
    end = spec.think_ended_at if spec.think_ended_at is not None else time.monotonic()
    return max(0, int((end - spec.think_started_at) * 1000))


class _GenerationCancelled(Exception):
    pass


def _task_done(task: asyncio.Task | None) -> bool:
    return task is None or task.done()


def _accumulate(result: ChatResult, chunk) -> None:
    """Fold one streamed chunk into the running result.

    Token counters are provider-reported cumulative totals, so the last
    non-None value overwrites (never adds); returned images accumulate."""
    if chunk.prompt_tokens is not None:
        result.prompt_tokens = chunk.prompt_tokens
    if chunk.completion_tokens is not None:
        result.completion_tokens = chunk.completion_tokens
    if chunk.total_tokens is not None:
        result.total_tokens = chunk.total_tokens
    if chunk.cache_read_tokens is not None:
        result.cache_read_tokens = chunk.cache_read_tokens
    if chunk.cache_write_tokens is not None:
        result.cache_write_tokens = chunk.cache_write_tokens
    if chunk.reasoning_tokens is not None:
        result.reasoning_tokens = chunk.reasoning_tokens
    if getattr(chunk, "images", None):
        result.images.extend(chunk.images)


async def _cancellable_stream(
    provider_iter: AsyncIterator,
    active: ActiveGeneration,
    manager: "GenerationManager",
    gen_id: uuid.UUID,
):
    """Yield provider chunks; abort promptly on cancel — including mid-fetch.

    A cancel during a hung provider read races the fetch against the cancel
    event, then closes the provider iterator so no further chunks arrive or
    persist. In-flight chunks already emitted may still persist (documented).
    """
    seen = 0
    pending: asyncio.Task | None = None
    while True:
        if active.cancel_event.is_set():
            if pending is not None:
                pending.cancel()
            await _aclose_quietly(provider_iter)
            raise _GenerationCancelled()
        if pending is None:
            pending = asyncio.ensure_future(provider_iter.__anext__())
        fetch: asyncio.Task = pending
        waiter = asyncio.ensure_future(active.cancel_event.wait())
        try:
            done, _ = await asyncio.wait({fetch, waiter}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            if not waiter.done():
                waiter.cancel()
        if waiter in done:
            fetch.cancel()
            try:
                await fetch
            except (asyncio.CancelledError, StopAsyncIteration):
                pass
            except Exception:
                logger.warning("generation %s: cancelled fetch raised", gen_id, exc_info=True)
            pending = None
            await _aclose_quietly(provider_iter)
            raise _GenerationCancelled()
        try:
            chunk = fetch.result()
        except StopAsyncIteration:
            return
        pending = None
        yield chunk
        seen += 1
        if seen % CANCEL_POLL_EVERY_CHUNKS == 0 and await manager._cache_cancel_requested(gen_id):
            await _aclose_quietly(provider_iter)
            raise _GenerationCancelled()


async def _aclose_quietly(provider_iter) -> None:
    aclose = getattr(provider_iter, "aclose", None)
    if aclose is not None:
        try:
            await aclose()
        except Exception:
            logger.warning("provider iterator close failed", exc_info=True)


class DriverMixin:
    """Streaming half of ``GenerationManager`` (verbatim ``_run``/``_flush``)."""

    async def _run(self, active: ActiveGeneration) -> None:
        spec = active.spec
        db = (active.session_factory or self._sessions)()
        parts: list[str] = active.parts
        result = ChatResult(text="")
        chunks_since_flush = 0
        last_flush = time.monotonic()
        terminal: dict | None = None
        ttfb_ms: float | None = None
        # SEAM: canonical provider-runtime client (HTTP SSE in production;
        # offline/test embedded transport otherwise). Media progress facades
        # are local orchestrators that call the runtime media endpoint per item.
        if getattr(spec.adapter, "local_orchestrator", False):
            provider_iter = provider_runtime_client.local_adapter_stream(
                spec.adapter, spec.history
            )
        else:
            provider_iter = provider_runtime_client.chat_stream(
                spec.adapter, spec.history,
                request_id=spec.key_request_id or str(spec.generation_id),
                unified=spec.unified,
                provider_id=spec.provider_id,
                provider_type=spec.provider_type,
                model_metadata=getattr(spec.unified, "model_metadata", None),
                prompt_cache=getattr(spec.unified, "prompt_cache", None),
            )
        run_wall = time.monotonic()
        try:
            try:
                await self._cache_write_state(spec, MessageStatus.RUNNING.value, "")
                async for chunk in _cancellable_stream(provider_iter, active, self, spec.generation_id):
                    if ttfb_ms is None and chunk.delta:
                        ttfb_ms = (time.monotonic() - run_wall) * 1000
                        spec.ttfb_ms = ttfb_ms
                    parts.append(chunk.delta)
                    _accumulate(result, chunk)
                    if chunk.delta:
                        _observe_thinking(spec, chunk.delta)
                        self._emit(active, ("delta", chunk.delta))
                    chunks_since_flush += 1
                    if chunks_since_flush >= FLUSH_EVERY_CHUNKS or (time.monotonic() - last_flush) >= FLUSH_EVERY_SECONDS:
                        await self._flush(db, spec, "".join(parts), active, terminal_status=None)
                        chunks_since_flush = 0
                        last_flush = time.monotonic()
                result.text = "".join(parts)
                terminal = await self._finish_completed(db, spec, result)
            except _GenerationCancelled:
                result.text = "".join(parts)
                terminal = await self._finish_cancelled(db, spec, active, result)
            except asyncio.CancelledError:
                # Host loop going away (shutdown/test end): persist what we
                # have as FAILED, then let cancellation propagate.
                result.text = "".join(parts)
                active.fail_reason = active.fail_reason or "generation interrupted"
                terminal = await self._finish_cancelled(db, spec, active, result, failed=True)
                raise
            except Exception as e:
                logger.exception("generation %s failed", spec.generation_id)
                result.text = "".join(parts)
                terminal = await self._finish_failed(db, spec, result, str(e))
        finally:
            # Registry cleanup + terminal broadcast run even when cancelled:
            # a dead entry would otherwise linger and break a later shutdown.
            await _aclose_quietly(provider_iter)
            db.close()
            if terminal is not None:
                self._emit(active, ("terminal", terminal))
                await self._cache_clear_state(spec)
                total_ms = (time.monotonic() - run_wall) * 1000
                logger.info(
                    "generation %s ended: status=%s chunks=%d chars=%d ttfb=%s total=%.0fms",
                    spec.generation_id, terminal.get("status"), len(parts), len(result.text),
                    f"{ttfb_ms:.0f}ms" if ttfb_ms is not None else "n/a", total_ms,
                )
            self._active.pop(spec.generation_id, None)

    async def _flush(
        self,
        db,
        spec: GenerationSpec,
        content: str,
        active: ActiveGeneration,
        terminal_status: MessageStatus | None,
    ) -> None:
        """Persist progressive content via the port, then gateway cache state.

        Never raises (stream must survive). Port owns the row + commit;
        the manager owns the gateway active-state cache write.
        """
        try:
            if not self._persist.save_progress(db, spec, content, terminal_status):
                return
            await self._cache_write_state(
                spec, terminal_status.value if terminal_status else MessageStatus.RUNNING.value, content
            )
        except Exception:
            db.rollback()
            logger.warning("generation %s: progress flush failed", spec.generation_id, exc_info=True)
