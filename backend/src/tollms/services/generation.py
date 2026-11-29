"""Backend-owned generation lifecycle.

The generation IS the assistant message row (generation_id == message id).
A background asyncio task drives the provider stream, persists chunks
progressively, and owns status transitions — the HTTP connection is only a
subscriber. Client disconnect never stops generation; refresh reattaches.

Valkey holds active-state pointers (fast lookup, cancel signalling);
PostgreSQL rows are the permanent source of truth. All Valkey access is
best-effort: a Valkey outage degrades to DB + in-process state, never an
error.

Single-process assumption: the task registry lives in memory. Horizontal
scale-out would need a worker handoff (documented, not implemented).

S1-05 generation lifecycle (inter-service split, Stage 1: same process):

* Who creates IDs: S1 creates the assistant message row first (QUEUED) and the
  row id IS the generation id (``generation_id == message.id``) — unchanged.
  Stage 2 hands row creation to S4 (workspace owner of ``messages``); the
  equality invariant stays.
* State ownership: S1 owns the in-memory registry (``GenerationManager``) plus
  the Valkey session pointers (``generation:*``, ``GENERATION_TTL``); S4 will
  own the row status. The durable ``cancel_requested`` Valkey flag stays
  readable by whoever drives the stream.
* Cancel propagation: in-process ``cancel_event`` + durable Valkey
  ``cancel_requested`` flag (polled every ``CANCEL_POLL_EVERY_CHUNKS``);
  in-flight chunks may persist (documented). Client disconnect sets the flag
  and closes the S2 stream; the driver finalizes via the ledger seam.
* Reattach: ``current_buffer`` + subscriber queues serve live deltas by
  ``generation_id``; refresh-after-terminal backfills from the S4 row.
* Restart: startup/shutdown sweep ``QUEUED/RUNNING -> FAILED``
  (``sweep_stale_running``); the S1 gateway lifespan runs it, same as the
  monolith.
* Exactly-once finalize: one terminal path per outcome (completed/cancelled/
  failed); replays adopt via the ``client_key`` unique index, never a second
  row; idempotent streams replay with zero accounting touch. Message-row
  writes go through ``PersistPort`` (same-process ``DbPersistPort`` now,
  ``POST /internal/v1/ledger-append`` with ``target=messages`` later).
"""

import asyncio
import logging
import threading
import time
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Protocol

from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select

from tollms.db.session import SessionLocal
from tollms.models.conversation import Conversation
from tollms.models.message import TERMINAL_STATUSES, Message, MessageStatus
from tollms.services.api_keys.keys import KeyContext
from tollms.services.cache import keys as cache_keys
from tollms.services.cache.manager import get_manager
from tollms.services.clients import provider_runtime as provider_runtime_client
from tollms.services.clients import workspace as workspace_client
from tollms.services.gateway import key_policy
from tollms.services.gateway.adapters.base import (
    THINK_CLOSE,
    THINK_OPEN,
    BaseProviderAdapter,
    ChatMessage,
    ChatResult,
)
from tollms.core.exceptions import classify_provider_failure
from tollms.models.message_history import GenerationRun
from tollms.models.request_log import RequestStatus
from tollms.services import request_logs as request_log_engine
from tollms.services import attachments as attachment_store
from tollms.services.gateway.costing import CostBreakdown, UsageTokens, calculate, is_priced, prices_for_model, pricing_pin

logger = logging.getLogger(__name__)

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


SubscriberEvent = tuple[str, object]  # ("delta", str) | ("terminal", dict)


@dataclass
class TerminalWrite:
    """Plain-data terminal payload for the message row (S4 ``messages`` row).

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


class PersistPort(Protocol):
    """Message-row persistence seam (S1-05 cut point).

    S1 owns the SSE session, buffers, and cancel signalling; the durable
    ``messages`` row belongs to S4. Stage 1 runs ``DbPersistPort`` in-process
    (same session, same commit boundaries as today). Stage 2 replaces it with
    an HTTP port: ``POST /internal/v1/ledger-append`` with
    ``target=messages`` — ``save_progress`` becomes upsert-by-generation-id,
    ``save_terminal`` the exactly-once finalize guarded by
    ``(request_id, idempotency_key)``. The manager (ordering, cache writes,
    breaker feeds, ledger fan-out) never changes across the cutover.
    """

    def save_progress(
        self, db, spec: GenerationSpec, content: str,
        terminal_status: MessageStatus | None,
    ) -> bool:
        """Progressive content flush. Commits (same boundary as today).

        Returns False when the row is gone (caller skips cache/ledger fan-out,
        exactly like today's early return).
        """
        ...  # noqa: E704

    def save_terminal(self, db, spec: GenerationSpec, terminal: TerminalWrite) -> bool:
        """Terminal message-row write. Joins the caller's commit (no commit).

        Returns False when the row is gone (caller skips run/log/commit,
        exactly like today's early return).
        """
        ...  # noqa: E704


class DbPersistPort(PersistPort):
    """Same-process port: today's ORM writes, verbatim (Stage 1 live path)."""

    def save_progress(self, db, spec, content, terminal_status) -> bool:
        row = db.get(Message, spec.generation_id)
        if row is None:
            return False
        row.content = content
        if terminal_status is not None:
            row.status = terminal_status
            row.completed_at = _utcnow()
        db.commit()
        return True

    def save_terminal(self, db, spec, terminal: TerminalWrite) -> bool:
        row = db.get(Message, spec.generation_id)
        if row is None:
            return False
        row.content = terminal.text
        row.status = terminal.status
        row.completed_at = _utcnow()
        row.error = terminal.error
        row.error_code = spec.error_code
        if spec.api_key_id is not None:
            # Re-attribute to the key that authorized this run (regeneration
            # passes a freshly validated key; initial runs stamp once).
            row.api_key_id = spec.api_key_id
        row.usage_estimated = terminal.estimated
        row.session_id = spec.session_id
        if spec.ttfb_ms is not None:
            row.ttfb_ms = spec.ttfb_ms
        thinking_ms = _thinking_duration_ms(spec)
        if thinking_ms is not None:
            row.thinking_ms = thinking_ms
        row.prompt_tokens, row.completion_tokens, row.total_tokens = (
            terminal.tokens.prompt, terminal.tokens.completion,
            terminal.tokens.prompt + terminal.tokens.completion,
        )
        row.cache_read_tokens, row.cache_write_tokens, row.reasoning_tokens = (
            terminal.tokens.cache_read, terminal.tokens.cache_write, terminal.tokens.reasoning,
        )
        row.input_cost, row.output_cost, row.total_cost = terminal.breakdown.legacy_triplet()
        row.cache_read_cost, row.cache_write_cost, row.reasoning_cost = (
            terminal.breakdown.cache_read_cost, terminal.breakdown.cache_write_cost,
            terminal.breakdown.reasoning_cost,
        )
        row.latency_ms = terminal.latency_ms
        return True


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


def _estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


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


class GenerationManager:
    """In-process registry + background driver. One module-level instance."""

    def __init__(self, session_factory: Callable = SessionLocal, persist: PersistPort | None = None) -> None:
        self._sessions = session_factory
        self._persist = persist or DbPersistPort()
        self._active: dict[uuid.UUID, ActiveGeneration] = {}
        self._conv_locks: dict[uuid.UUID, asyncio.Lock] = {}
        # Threading single-flight for the check-then-insert in
        # _spawn_sibling_assistant: asyncio locks don't serialize callers on
        # different event loops (threads), and a contended cross-loop acquire
        # never wakes. The guarded section is await-free (sync DB only), so a
        # threading lock is correct for same-loop and cross-thread callers.
        # Always acquired OUTSIDE conv_lock (never the reverse) — leaf lock.
        self._spawn_guards: dict[uuid.UUID, threading.Lock] = {}
        self._spawn_guards_meta = threading.Lock()

    # -- test seam ------------------------------------------------------
    def configure(self, session_factory: Callable) -> "GenerationManager":
        self._sessions = session_factory
        return self

    # -- registry -------------------------------------------------------
    def get(self, generation_id: uuid.UUID) -> ActiveGeneration | None:
        return self._active.get(generation_id)

    def conv_lock(self, conversation_id: uuid.UUID) -> asyncio.Lock:
        lock = self._conv_locks.get(conversation_id)
        if lock is None:
            lock = asyncio.Lock()
            self._conv_locks[conversation_id] = lock
        return lock

    def spawn_guard(self, conversation_id: uuid.UUID) -> threading.Lock:
        """Per-conversation single-flight guard (thread-safe, any loop)."""
        with self._spawn_guards_meta:
            lock = self._spawn_guards.get(conversation_id)
            if lock is None:
                lock = threading.Lock()
                self._spawn_guards[conversation_id] = lock
            return lock

    def is_active(self, conversation_id: uuid.UUID) -> uuid.UUID | None:
        for gen_id, active in self._active.items():
            if active.spec.conversation_id == conversation_id and not _task_done(active.task):
                return gen_id
        return None

    # -- Valkey active-state (best-effort) -------------------------------
    async def _cache_write_state(self, spec: GenerationSpec, status: str, content: str) -> None:
        try:
            manager = get_manager()
            await manager.set(
                cache_keys.generation(spec.generation_id),
                {
                    "generation_id": str(spec.generation_id),
                    "conversation_id": str(spec.conversation_id),
                    "message_id": str(spec.generation_id),
                    "user_id": str(spec.user_id) if spec.user_id else None,
                    "status": status,
                    "current_content": content,
                    "started_at": _utcnow().isoformat(),
                },
                ttl=GENERATION_TTL,
            )
            await manager.set(
                cache_keys.generation_by_conversation(spec.conversation_id),
                str(spec.generation_id),
                ttl=GENERATION_TTL,
            )
        except Exception:
            logger.warning("generation %s: active-state write failed", spec.generation_id, exc_info=True)

    async def _cache_clear_state(self, spec: GenerationSpec) -> None:
        try:
            manager = get_manager()
            await manager.delete(
                cache_keys.generation(spec.generation_id),
                cache_keys.generation_by_conversation(spec.conversation_id),
            )
        except Exception:
            logger.warning("generation %s: active-state clear failed", spec.generation_id, exc_info=True)

    async def _cache_cancel_requested(self, generation_id: uuid.UUID) -> bool:
        try:
            state = await get_manager().get(cache_keys.generation(generation_id))
            return isinstance(state, dict) and state.get("cancel_requested") is True
        except Exception:
            logger.warning("generation %s: cancel-flag read failed", generation_id, exc_info=True)
            return False

    async def request_cancel_flag(self, generation_id: uuid.UUID) -> None:
        """Durable cancel signal for whoever drives the stream (any process)."""
        try:
            manager = get_manager()
            key = cache_keys.generation(generation_id)
            state = await manager.get(key)
            if isinstance(state, dict):
                state["cancel_requested"] = True
                await manager.set(key, state, ttl=GENERATION_TTL)
        except Exception:
            logger.warning("generation %s: cancel-flag write failed", generation_id, exc_info=True)

    async def clear_all_cached_state(self) -> None:
        """Startup: active-state cache never survives a restart (tasks are gone)."""
        try:
            await get_manager().invalidate_pattern(cache_keys.section_pattern("generation"))
        except Exception:
            logger.warning("generation active-state sweep failed", exc_info=True)

    # -- subscribers -----------------------------------------------------
    def subscribe(self, generation_id: uuid.UUID) -> asyncio.Queue | None:
        active = self._active.get(generation_id)
        if active is None or _task_done(active.task):
            return None
        queue: asyncio.Queue = asyncio.Queue()
        active.subscribers.add(queue)
        return queue

    def unsubscribe(self, generation_id: uuid.UUID, queue: asyncio.Queue) -> None:
        active = self._active.get(generation_id)
        if active is not None:
            active.subscribers.discard(queue)

    def current_buffer(self, generation_id: uuid.UUID) -> str | None:
        """Exact emitted text, or None when no local driver exists."""
        active = self._active.get(generation_id)
        if active is None or _task_done(active.task):
            return None
        return "".join(active.parts)

    def _emit(self, active: ActiveGeneration, event: SubscriberEvent) -> None:
        for queue in list(active.subscribers):
            try:
                queue.put_nowait(event)
            except Exception:
                logger.warning("generation %s: subscriber emit failed", active.spec.generation_id, exc_info=True)

    # -- lifecycle --------------------------------------------------------
    def spawn(self, spec: GenerationSpec, session_factory: Callable | None = None) -> ActiveGeneration:
        active = ActiveGeneration(spec=spec, session_factory=session_factory)
        active.task = asyncio.create_task(self._run(active), name=f"generation-{spec.generation_id}")
        self._active[spec.generation_id] = active
        return active

    def session_factory(self) -> Callable:
        """Effective session factory for background work (test override or app)."""
        return self._sessions

    def shutdown_tasks(self, reason: str) -> list[asyncio.Task]:
        """Lifespan shutdown: every driver stops and persists FAILED.

        Only tasks owned by the calling loop are returned — entries from dead
        loops (tests) are dropped here; the sweep right after marks their rows.
        """
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        tasks: list[asyncio.Task] = []
        for active in list(self._active.values()):
            active.fail_reason = active.fail_reason or reason
            active.cancel_event.set()
            if active.task is not None and (running is None or active.task.get_loop() is running):
                tasks.append(active.task)
        return tasks

    async def _run(self, active: ActiveGeneration) -> None:
        spec = active.spec
        db = (active.session_factory or self._sessions)()
        parts: list[str] = active.parts
        result = ChatResult(text="")
        chunks_since_flush = 0
        last_flush = time.monotonic()
        terminal: dict | None = None
        ttfb_ms: float | None = None
        # STAGE1-SEAM: S2 invoke (SSE) via the client; same-process fallback
        # is today's direct adapter iteration verbatim (cancel propagates as
        # close + Valkey flag in _cancellable_stream, unchanged).
        provider_iter = provider_runtime_client.chat_stream(
            spec.adapter, spec.history, request_id=spec.key_request_id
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
        """Persist progressive content via the port, then S1 cache state.

        Never raises (stream must survive). Port owns the row + commit;
        the manager owns the S1 active-state cache write.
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

    def _breaker_key(self, spec: GenerationSpec) -> str | None:
        try:
            return str(spec.provider_id) if spec.provider_id is not None else None
        except Exception:
            return None

    def _breaker_done(self, spec: GenerationSpec, exc: BaseException | None) -> None:
        """Feed streaming outcomes into the breaker (no retries here: bytes
        may already be delivered). Never raises, never changes row handling."""
        try:
            from tollms.services.reliability import breaker as _breaker

            if exc is None:
                _breaker.on_success(self._breaker_key(spec))
            else:
                _breaker.on_failure(self._breaker_key(spec), exc)
        except Exception:
            logger.warning("generation %s: breaker record failed", spec.generation_id, exc_info=True)

    async def _finish_completed(self, db, spec: GenerationSpec, result: ChatResult) -> dict:
        tokens, breakdown, estimated, price_pin, priced = self._price(db, spec, result, partial=False)
        latency_ms = (datetime.now(timezone.utc) - self._started(db, spec)).total_seconds() * 1000
        await self._store_final(db, spec, result.text, tokens, breakdown, latency_ms, MessageStatus.COMPLETED, None, estimated,
                                finish_reason=result.finish_reason, pricing_version=price_pin, priced=priced)
        _reconcile_key_policy(spec, completed=True, result=result, tokens=tokens, breakdown=breakdown)
        self._breaker_done(spec, None)
        attachments = self._store_inline_images(db, spec, result)
        await self._cache_write_state(spec, MessageStatus.COMPLETED.value, result.text)
        self._invalidate_usage(spec)
        return _terminal_payload(spec, result, tokens, breakdown, estimated, MessageStatus.COMPLETED, latency_ms, attachments=attachments)

    async def _finish_cancelled(
        self, db, spec: GenerationSpec, active: ActiveGeneration, result: ChatResult, failed: bool = False
    ) -> dict:
        """User cancel (or shutdown): persist partial text, estimate usage."""
        reason = active.fail_reason
        status = MessageStatus.FAILED if failed or reason else MessageStatus.CANCELLED
        error = reason if failed else None
        tokens, breakdown, estimated, price_pin, priced = self._price(db, spec, result, partial=True)
        latency_ms = (datetime.now(timezone.utc) - self._started(db, spec)).total_seconds() * 1000
        await self._store_final(db, spec, result.text, tokens, breakdown, latency_ms, status, error, estimated,
                                finish_reason=result.finish_reason, pricing_version=price_pin, priced=priced)
        _reconcile_key_policy(spec, completed=False, result=result, tokens=tokens, breakdown=breakdown)
        await self._cache_write_state(spec, status.value, result.text)
        self._invalidate_usage(spec)
        return _terminal_payload(spec, result, tokens, breakdown, estimated, status, latency_ms, error)

    async def _finish_failed(self, db, spec: GenerationSpec, result: ChatResult, error: str) -> dict:
        classified = classify_provider_failure(RuntimeError(error))
        self._breaker_done(spec, RuntimeError(error))
        spec.error_code = classified.code.value
        tokens, breakdown, estimated, price_pin, priced = self._price(db, spec, result, partial=True)
        latency_ms = (datetime.now(timezone.utc) - self._started(db, spec)).total_seconds() * 1000
        await self._store_final(db, spec, result.text, tokens, breakdown, latency_ms, MessageStatus.FAILED, error, estimated,
                                finish_reason=result.finish_reason, pricing_version=price_pin, priced=priced)
        _reconcile_key_policy(spec, completed=False, result=result, tokens=tokens, breakdown=breakdown)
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
            prompt, completion = _estimate_tokens(spec.history_text), _estimate_tokens(result.text)
            estimated = True
        total = result.total_tokens or (prompt + completion)
        tokens = UsageTokens(
            prompt=prompt, completion=completion,
            cache_read=result.cache_read_tokens or 0,
            cache_write=result.cache_write_tokens or 0,
            reasoning=result.reasoning_tokens or 0,
        )
        try:
            # STAGE1-SEAM: S4 model-entry (GET /internal/v1/model-entry) via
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
            self._log_request(db, spec, tokens, breakdown, latency_ms, status, estimated)
            # Streaming delivery already happened, so the ledger captures the
            # actually-delivered bytes (honest audit) — never a withheld
            # marker. Only non-streaming buffer_then_inspect callers withhold.
            await self._promptlog_capture(
                db, spec, text, tokens,
                status=_promptlog_status(status, text),
                latency_ms=latency_ms, estimated=estimated,
                cost=breakdown if priced else None,
                pricing_version=pricing_version if priced else None,
                priced=priced,
                finish_reason=finish_reason,
                status_message=error if status == MessageStatus.FAILED else None)
            db.commit()
            # Guardrail post: streaming delivery cannot be withheld, so this is
            # audit-only (allow_block=False) — a blocked verdict is still
            # recorded with action=blocked, never downgraded.
            if status in (MessageStatus.COMPLETED, MessageStatus.CANCELLED) and (text or "").strip():
                self._guardrail_post(db, spec, text)
        except Exception:
            db.rollback()
            logger.warning("generation %s: final store failed", spec.generation_id, exc_info=True)

    async def _promptlog_capture(self, db, spec: GenerationSpec, text: str, tokens,
                             *, status: str, latency_ms: float | None,
                             estimated: bool = False,
                             cost: CostBreakdown | None = None,
                             pricing_version: str | None = None,
                             priced: bool = True,
                             finish_reason: str | None = None,
                             status_message: str | None = None) -> None:
        """Immutable ledger write for every terminal generation (completed,
        cancelled-partial, failed). Fail-open: never raises, never touches
        Valkey usage counters, never logs content."""
        try:
            from tollms.services.observability.spans import new_span, resolve_trace_id

            span = new_span(resolve_trace_id(spec.conversation_id, spec.generation_id))
            # STAGE1-SEAM: prompt-log ledger write moves behind ledger-append
            # when S4 defines its target (no contract yet); same-process
            # fallback below is today's enqueue_post verbatim.
            workspace_client.enqueue_promptlog(
                db, input_text=spec.history_text, output_text=text,
                user_id=spec.user_id, org_id=spec.org_id,
                api_key_id=spec.api_key_id, key_provenance=None,
                provider_id=spec.provider_id, model_id=spec.model_id,
                conversation_id=spec.conversation_id, endpoint="chat",
                source="internal", request_id=spec.key_request_id,
                generation_id=spec.generation_id, status=status,
                trace_id=span.trace_id,
                tokens={"prompt": tokens.prompt, "completion": tokens.completion},
                estimated=estimated,
                full_tokens={"total": tokens.prompt + tokens.completion,
                             "cache_read": tokens.cache_read,
                             "cache_write": tokens.cache_write,
                             "reasoning": tokens.reasoning},
                cost=({"input": cost.input_cost, "output": cost.output_cost,
                       "total": cost.total_cost} if (cost is not None and priced) else None),
                currency="USD" if (cost is not None and priced) else None,
                pricing_version=pricing_version if priced else None,
                finish_reason=finish_reason,
                status_message=status_message,
                latency_ms=latency_ms, error_code=spec.error_code,
                allow_store=True)
        except Exception:
            logger.warning("generation %s: promptlog hook failed",
                           spec.generation_id, exc_info=True)

    def _guardrail_post(self, db, spec: GenerationSpec, text: str) -> None:
        """Audit-only post hook. Never raises, never touches usage counters."""
        try:
            # STAGE1-SEAM: S4 guardrail-eval (POST /internal/v1/guardrail-eval,
            # stage=post) via the client; same-process fallback is verbatim.
            workspace_client.guardrail_post(
                db, text=text or "", user_id=spec.user_id, org_id=spec.org_id,
                provider_id=spec.provider_id, model_id=spec.model_id,
                api_key_id=spec.api_key_id, source="internal", endpoint="chat",
                request_id=spec.key_request_id, generation_id=spec.generation_id,
                allow_block=False)
        except Exception:
            logger.warning("generation %s: guardrail post hook failed",
                           spec.generation_id, exc_info=True)

    def _store_inline_images(self, db, spec: GenerationSpec, result: ChatResult) -> list:
        """Provider-returned chat images -> attachments on the message row.

        Text-only results skip untouched (byte-identical behavior).
        """
        images = getattr(result, "images", None) or []
        if not images:
            return []
        try:
            rows = attachment_store.persist_inline_images(
                db,
                images=images,
                conversation_id=spec.conversation_id,
                message_id=spec.generation_id,
                user_id=spec.user_id,
                model_label=spec.model_label,
            )
            return [attachment_store.attachment_card(row) for row in rows]
        except Exception:
            logger.warning(
                "generation %s: inline image persistence failed", spec.generation_id, exc_info=True
            )
            return []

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

    def _log_request(self, db, spec, tokens, breakdown, latency_ms, status, estimated: bool = False) -> None:
        """One request-log row per finished generation (success/cancel/fail)."""
        status_map = {
            MessageStatus.COMPLETED: RequestStatus.SUCCESS,
            MessageStatus.CANCELLED: RequestStatus.CANCELLED,
            MessageStatus.FAILED: RequestStatus.FAILED,
        }
        cost = breakdown.legacy_triplet()
        # STAGE1-SEAM: S4 request_logs (POST /internal/v1/ledger-append,
        # target=request_logs) via the client; same-process fallback below.
        workspace_client.append_request_log(
            db,
            request_log_engine.RequestLogEntry(
                user_id=spec.user_id,
                org_id=spec.org_id,
                api_key_id=spec.api_key_id,
                conversation_id=spec.conversation_id,
                message_id=spec.generation_id,
                provider_id=spec.provider_id,
                model_id=spec.model_id,
                request_started_at=getattr(spec, "request_started_at", None),
                request_completed_at=_utcnow(),
                latency_ms=latency_ms,
                prompt_tokens=tokens.prompt,
                completion_tokens=tokens.completion,
                total_tokens=tokens.prompt + tokens.completion,
                cache_read_tokens=tokens.cache_read,
                cache_write_tokens=tokens.cache_write,
                reasoning_tokens=tokens.reasoning,
                input_cost=cost[0],
                output_cost=cost[1],
                total_cost=cost[2],
                status=status_map.get(status, RequestStatus.SUCCESS),
                error_code=spec.error_code,
                is_regeneration=spec.is_regeneration,
                is_streaming=True,
                usage_estimated=estimated,
            ),
        )

    def _invalidate_usage(self, spec: GenerationSpec) -> None:
        try:
            from tollms.services.cache.manager import cache_delete_sync, cache_invalidate_sync

            cache_delete_sync(cache_keys.usage_totals(spec.conversation_id, spec.user_id))
            # Dashboard caches are short-lived; clear the user's analytics
            # aggregates so the next visit reflects the finished generation.
            if spec.user_id is not None:
                cache_invalidate_sync(cache_keys.analytics_pattern(spec.user_id))
        except Exception:
            logger.warning("generation %s: usage invalidation failed", spec.generation_id, exc_info=True)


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


class _GenerationCancelled(Exception):
    pass


def _task_done(task: asyncio.Task | None) -> bool:
    return task is None or task.done()


def _accumulate(result: ChatResult, chunk) -> None:
    if chunk.prompt_tokens is not None: result.prompt_tokens = chunk.prompt_tokens
    if chunk.completion_tokens is not None: result.completion_tokens = chunk.completion_tokens
    if chunk.total_tokens is not None: result.total_tokens = chunk.total_tokens
    if chunk.cache_read_tokens is not None: result.cache_read_tokens = chunk.cache_read_tokens
    if chunk.cache_write_tokens is not None: result.cache_write_tokens = chunk.cache_write_tokens
    if chunk.reasoning_tokens is not None: result.reasoning_tokens = chunk.reasoning_tokens
    if getattr(chunk, "images", None): result.images.extend(chunk.images)


async def _cancellable_stream(
    provider_iter: AsyncIterator,
    active: ActiveGeneration,
    manager: GenerationManager,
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


def _schema_missing(db, table_name: str) -> bool:
    """True only on a positive 'table absent' answer.

    Any probe failure (no bind, connection down, ...) returns False so the
    caller falls through to the normal query path, which reports the genuine
    error exactly as before. Never raises.
    """
    try:
        bind = db.get_bind()
        if bind is None:
            return False
        return not sa_inspect(bind).has_table(table_name)
    except Exception:
        return False


def sweep_stale_running(db, *, reason: str) -> int:
    """Startup/shutdown: anything left running/queued is dead — mark failed.

    Runs in the request/startup session. Returns rows marked.
    """
    if _schema_missing(db, Message.__tablename__):
        logger.info(
            "schema not ready (messages missing), "
            "skipping stale-generation sweep; will retry on next run"
        )
        return 0
    try:
        rows = list(
            db.scalars(
                select(Message).where(
                    Message.is_deleted.is_(False),
                    Message.status.in_([MessageStatus.QUEUED, MessageStatus.RUNNING]),
                )
            )
        )
        for row in rows:
            row.status = MessageStatus.FAILED
            row.completed_at = _utcnow()
            row.error = row.error or reason
        db.commit()
        if rows:
            logger.warning("swept %d stale running generations: %s", len(rows), reason)
        return len(rows)
    except Exception:
        db.rollback()
        logger.warning("stale generation sweep failed", exc_info=True)
        return 0


def touch_conversation(db, conversation_id: uuid.UUID) -> None:
    try:
        conv = db.get(Conversation, conversation_id)
        if conv is not None:
            conv.updated_at = _utcnow()
            db.commit()
    except Exception:
        db.rollback()
        logger.warning("conversation touch failed: %s", conversation_id, exc_info=True)


manager = GenerationManager()
