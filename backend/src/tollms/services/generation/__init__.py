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

S1-05 generation lifecycle (inter-service split, same-process):

* Who creates IDs: gateway creates the assistant message row first (QUEUED) and the
  row id IS the generation id (``generation_id == message.id``) — unchanged.
  HTTP-cut hands row creation to workspace (workspace owner of ``messages``); the
  equality invariant stays.
* State ownership: gateway owns the in-memory registry (``GenerationManager``) plus
  the Valkey session pointers (``generation:*``, ``GENERATION_TTL``); workspace will
  own the row status. The durable ``cancel_requested`` Valkey flag stays
  readable by whoever drives the stream.
* Cancel propagation: in-process ``cancel_event`` + durable Valkey
  ``cancel_requested`` flag (polled every ``CANCEL_POLL_EVERY_CHUNKS``);
  in-flight chunks may persist (documented). Client disconnect sets the flag
  and closes the provider-runtime stream; the driver finalizes via the ledger seam.
* Reattach: ``current_buffer`` + subscriber queues serve live deltas by
  ``generation_id``; refresh-after-terminal backfills from the workspace row.
* Restart: startup/shutdown sweep ``QUEUED/RUNNING -> FAILED``
  (``sweep_stale_running``); the gateway lifespan runs it, same as the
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
import uuid
from collections.abc import Callable
from typing import Protocol

from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select

from tollms.db.session import SessionLocal
from tollms.models.conversation import Conversation
from tollms.models.message import Message, MessageStatus
from tollms.models.request_log import RequestStatus
from tollms.services import request_logs as request_log_engine
from tollms.services import attachments as attachment_store
from tollms.services.cache import keys as cache_keys
from tollms.services.cache.manager import get_manager
from tollms.services.clients import workspace as workspace_client
from tollms.services.adapters.base import ChatResult
from tollms.services.gateway.costing import CostBreakdown
# NOTE: estimate_tokens is re-exported from tollms.services.tokens (canonical
# char/4 estimator); kept here so ``generation.estimate_tokens`` keeps working.
from tollms.services.tokens import estimate_tokens  # noqa: F401

from tollms.services.generation.driver import (
    GENERATION_TTL,  # noqa: F401
    CANCEL_POLL_EVERY_CHUNKS,  # noqa: F401
    FLUSH_EVERY_CHUNKS,  # noqa: F401
    FLUSH_EVERY_SECONDS,  # noqa: F401
    ActiveGeneration,  # noqa: F401
    DriverMixin,
    GenerationSpec,  # noqa: F401
    _GenerationCancelled,  # noqa: F401
    _accumulate,  # noqa: F401
    _aclose_quietly,  # noqa: F401
    _cancellable_stream,  # noqa: F401
    _observe_thinking,  # noqa: F401
    _task_done,
    _thinking_duration_ms,
    _utcnow,
)
from tollms.services.generation.finalize import (
    FinalizeMixin,
    TerminalWrite,
    _PriceHolder,  # noqa: F401
    _media_breakdown,  # noqa: F401
    _price_holder,  # noqa: F401
    _promptlog_status,  # noqa: F401
    _reconcile_key_policy,  # noqa: F401
    _terminal_payload,  # noqa: F401
)

logger = logging.getLogger(__name__)


SubscriberEvent = tuple[str, object]  # ("delta", str) | ("terminal", dict)


class PersistPort(Protocol):
    """Message-row persistence seam (S1-05 cut point).

    gateway owns the SSE session, buffers, and cancel signalling; the durable
    ``messages`` row belongs to workspace. same-process runs ``DbPersistPort`` in-process
    (same session, same commit boundaries as today). HTTP-cut replaces it with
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
    """Same-process port: today's ORM writes, verbatim (same-process live path)."""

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


class GenerationManager(DriverMixin, FinalizeMixin):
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
        """Get-or-create the per-conversation lock serializing spawns there."""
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
        """Start the driver task for `spec` and register it as active.

        Requires a running event loop (``asyncio.create_task``); registering
        replaces any prior entry for the same generation id."""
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
            # SEAM: workspace prompt-log-append (POST /internal/v1/prompt-log-append,
            # adopt on (request_id, generation_id)); same-process runs the seam
            # in-process (committed by the seam, fail-open); the verbatim
            # queue.enqueue_post engine stays as the fallback.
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
            # SEAM: workspace guardrail-eval (POST /internal/v1/guardrail-eval,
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

    def _log_request(self, db, spec, tokens, breakdown, latency_ms, status, estimated: bool = False) -> None:
        """One request-log row per finished generation (success/cancel/fail)."""
        status_map = {
            MessageStatus.COMPLETED: RequestStatus.SUCCESS,
            MessageStatus.CANCELLED: RequestStatus.CANCELLED,
            MessageStatus.FAILED: RequestStatus.FAILED,
        }
        cost = breakdown.legacy_triplet()
        # SEAM: workspace request_logs (POST /internal/v1/ledger-append,
        # target=request_logs) via the client; same-process runs the ledger
        # seam in-process (adopt + same-txn outbox), engine stays fallback.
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
            # The key request id keys the seam's money event (single money
            # authority per request_id); keyless runs derive it from the
            # generation identity inside the client.
            request_id=getattr(spec, "key_request_id", None),
        )

    def _invalidate_usage(self, spec: GenerationSpec) -> None:
        """Best-effort: drop cached usage totals and the owner's analytics
        aggregates after a terminal write. Never raises."""
        try:
            from tollms.services.cache.manager import cache_delete_sync, cache_invalidate_sync

            cache_delete_sync(cache_keys.usage_totals(spec.conversation_id, spec.user_id))
            # Dashboard caches are short-lived; clear the user's analytics
            # aggregates so the next visit reflects the finished generation.
            if spec.user_id is not None:
                cache_invalidate_sync(cache_keys.analytics_pattern(spec.user_id))
        except Exception:
            logger.warning("generation %s: usage invalidation failed", spec.generation_id, exc_info=True)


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
    """Best-effort ``updated_at`` bump (sidebar ordering). No-op when the
    conversation is gone; errors roll back and log instead of raising."""
    try:
        conv = db.get(Conversation, conversation_id)
        if conv is not None:
            conv.updated_at = _utcnow()
            db.commit()
    except Exception:
        db.rollback()
        logger.warning("conversation touch failed: %s", conversation_id, exc_info=True)


manager = GenerationManager()
