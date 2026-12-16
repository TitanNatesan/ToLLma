"""In-app stream lifecycle: setup, spawn, SSE drain, reattach, cancel, status.

Ownership: platform-workspace owns session/app chat, in-app streaming,
media/attachments, and pickers; the Rust gateway owns public LLM ingress.

Split out of tollms.api.gateway.service (PY-02 split 2: GW-SETUP +
GW-STREAM-LIFECYCLE). The single-commit/double-spawn guards and the
RUNNING-before-return contract are byte-identical moves — service.py keeps thin
same-signature delegates so existing import paths keep working.

Tree helpers (_nearest_user_ancestor, _spawn_sibling_assistant,
start_child_assistant, start_regeneration) live in tree_service and
reach the single-flight row helper here via _live_generation_row.
"""

import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal

import httpx
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tollms.api.attachments import service as attachment_service
from tollms.api.attachments.schemas import AttachmentRead
from tollms.api.conversations import compaction as compaction_service
from tollms.api.conversations.schemas import ConversationCreate
from tollms.api.conversations.service import (
    active_assistant_message,
    active_path,
    add_message,
    create_conversation,
    find_assistant_by_client_key,
    get_conversation,
    get_message,
    touch,
)
from tollms.api.gateway.schemas import (
    ActiveGenerationRead,
    ChatRequest,
    GenerationCancelRead,
    GenerationStarted,
)
from tollms.api.gateway._shared import (
    _adapter_reasoning_level,
    _assemble_attachments,
    _audit_live_route,
    _chat_estimate,
    _client_fingerprint,
    _cross_key_clash,
    _enforce_chat_key,
    _enforce_key_model,
    _guardrail_action_text,
    _is_media_model,
    _MediaGenerationAdapter,
    _parse_image_intent,
    _parse_video_intent,
    _release_chat_reservation,
    _require_chat_key,
    _require_same_fingerprint,
    _resolve,
    _resolve_image_reference,
    _select_media_operation,
    _transcriber,
    caching_for_model,
    media_cost_estimate,
    media_options,
    org_attribution,
)
from tollms.core.exceptions import ConflictError, NotFoundError
from tollms.models.message import Message, MessageStatus, Role, TERMINAL_STATUSES
from tollms.models.provider import Provider, ProviderType
from tollms.models.registered_model import AIModel
from tollms.services import generation as generation_engine
from tollms.services.api_keys import keys as key_engine
from tollms.services.gateway import attachments as attachment_engine
from tollms.services.adapters.base import BaseProviderAdapter, ChatMessage
from tollms.services.adapters.factory import adapter_context, build_adapter
from tollms.services.adapters.unified import UnifiedRequest
from tollms.services.clients import provider_runtime as provider_runtime_client
from tollms.services.generation import GenerationSpec
from tollms.services.generation.runs import make_generation_run
from tollms.services.cost_estimator import CostEstimate
from tollms.services.provider_credentials import decrypted_credentials
from tollms.services.reliability import breaker as reliability
from tollms.services.tokens import estimate_tokens

logger = logging.getLogger(__name__)


# Provider families whose image adapter speaks /images/edits.
_EDIT_CAPABLE_TYPES = frozenset({ProviderType.OPENAI, ProviderType.CUSTOM})

@dataclass
class _Setup:
    """Validated setup: rows not yet created, provider call not yet made."""

    conv_id: uuid.UUID
    provider: Provider
    model: AIModel
    adapter: BaseProviderAdapter
    rows: list
    history: list[ChatMessage]
    history_text: str
    media_endpoint: str | None = None
    media_options: dict | None = None
    media_cost: CostEstimate | None = None
    media_operation: str = "generate"
    media_prompt: str | None = None
    media_count: int = 1
    media_ref_id: uuid.UUID | None = None
    media_ref_message_id: uuid.UUID | None = None
    media_prior_excerpt: str = ""
    media_ref_bytes: bytes | None = None
    media_lineage: dict | None = None
    api_key_id: uuid.UUID | None = None
    # Key-policy reservation: enforced in _setup_generation, reconciled by the
    # generation driver with actual usage (None = legacy keyless path).
    request_id: str | None = None
    key_ctx: key_engine.KeyContext | None = None
    key_org_cap: Decimal | None = None
    unified: UnifiedRequest | None = None


async def _setup_generation(
    db: Session,
    data: ChatRequest,
    transport: httpx.AsyncBaseTransport | None,
    user_id: uuid.UUID | None,
    client_ip: str | None = None,
) -> _Setup:
    """Resolve, enforce key policy, create conv if needed, assemble history.

    Raises 404/422/403/429 before any row exists. Row creation happens after
    the policy gate (409 on active generation stays in start_generation under
    the conversation lock). Pre-existing conversations are validated up front;
    new ones are created only once the key policy allows the generation.
    """
    api_key = _require_chat_key(db, data.key_id, user_id)
    provider, model = _resolve(db, data.provider_id, data.model_id, user_id)
    _enforce_key_model(db, api_key, model.id)
    # Ownership check for a pre-existing conversation (no rows touched).
    if data.conversation_id is not None:
        get_conversation(db, data.conversation_id, user_id)
    # Offline/test hook builds the local adapter; production rides the
    # canonical provider-runtime client (HTTP with a broker credential_ref).
    offline = provider_runtime_client.offline()
    credentials = decrypted_credentials(provider) if offline else None
    if offline:
        adapter = build_adapter(provider, model, credentials, transport)
        adapter.reasoning_level = _adapter_reasoning_level(provider, model, data.reasoning_level)
        adapter.max_output_tokens = model.max_output_tokens
        adapter.image_output = bool(model.supports_image_generation)
        call_context = adapter
    else:
        adapter = None
        call_context = adapter_context(provider, model, model.primary_endpoint or "chat_completions")
        call_context.reasoning_level = _adapter_reasoning_level(provider, model, data.reasoning_level)
        call_context.max_output_tokens = model.max_output_tokens
        call_context.image_output = bool(model.supports_image_generation)
    transcriber = _transcriber(
        provider, credentials, adapter_factory=build_adapter, transport=transport,
    )
    rows = attachment_service.get_many(db, data.attachment_ids, user_id)
    # History/reference lookups use the existing conversation only; a new
    # conversation has no history by construction. Stored history is assembled
    # summary-aware inside the media/chat branches below.
    lookup_conv_id = data.conversation_id
    history: list[ChatMessage] = []
    media_endpoint = model.primary_endpoint if _is_media_model(model) else None
    media_opts: dict | None = None
    media_cost: CostEstimate | None = None
    operation, final_prompt, count = "generate", data.message, 1
    ref_id, ref_message_id, prior_excerpt, ref_bytes, lineage = None, None, "", None, {}
    if media_endpoint:
        # Media models take the prompt directly; long text history and document
        # text injection do not apply. Uploaded rows stay available as reference.
        media_opts = media_options(media_endpoint)
        operation, final_prompt, count = "generate", data.message, 1
        ref_id, ref_message_id, prior_excerpt, ref_bytes, lineage = None, None, "", None, {}
        if media_endpoint == "images/generations":
            # Prompt-only sends: no size/quality params are invented. The
            # count drives the per-image loop; everything else stays in the
            # prompt prose for the model to interpret. Cost is estimated on
            # the default rate-card tier and flagged estimated downstream.
            count, count_source = _parse_image_intent(data.message)
            media_opts = {}
            media_cost = media_cost_estimate(db, provider, model, media_endpoint, {"n": count})
            # Explicit uploads first, else the most recent prior image in this
            # conversation — history is resolved, not discarded.
            ref_row = next((row for row in rows if row.kind == "image"), None)
            if ref_row is None and lookup_conv_id is not None:
                # Active path only: sibling branches never leak reference
                # images into a generation on another branch.
                stored = active_path(db, lookup_conv_id, user_id)
                grouped = attachment_service.attachments_for_messages(
                    db, [m.id for m in stored], user_id
                )
                resolved = _resolve_image_reference(stored, grouped, user_id, lookup_conv_id)
                if resolved is not None:
                    ref_row, ref_message_id, prior_excerpt = resolved
            if ref_row is not None:
                try:
                    ref_bytes = attachment_engine.read_bytes(ref_row.storage_path)
                except Exception:
                    logger.warning("media reference unreadable, generating fresh: ref=%s", ref_row.id)
                    ref_row, ref_message_id, ref_bytes = None, None, None
            operation, final_prompt, note = _select_media_operation(
                supports_edit=provider.provider_type in _EDIT_CAPABLE_TYPES,
                has_reference=ref_row is not None,
                prior_excerpt=prior_excerpt,
                prompt=data.message,
            )
            ref_id = ref_row.id if ref_row is not None else None
            lineage = {"intent": {"count_source": count_source}}
            if ref_id is not None:
                lineage["reference_attachment_id"] = str(ref_id)
            if ref_message_id is not None:
                lineage["reference_message_id"] = str(ref_message_id)
            if prior_excerpt:
                lineage["prior_prompt_excerpt"] = prior_excerpt
            if note is not None:
                lineage["note"] = note
                if note == "edit_unsupported":
                    lineage["edit_unsupported"] = True
            logger.info(
                "gateway stream: media model %s endpoint=%s operation=%s count=%d ref=%s cost=%s",
                model.model_id, media_endpoint, operation, count, ref_id, media_cost.estimated_cost,
            )
        else:
            media_cost = media_cost_estimate(db, provider, model, media_endpoint, media_opts)
            seconds, seconds_source = _parse_video_intent(data.message)
            media_opts = {**media_opts, "seconds": seconds}
            # Image-to-video: explicit uploads first, else the most recent
            # prior image in this conversation — same rule as stills.
            ref_row = next((row for row in rows if row.kind == "image"), None)
            if ref_row is None and lookup_conv_id is not None:
                # Active path only: sibling branches never leak reference
                # images into a generation on another branch.
                stored = active_path(db, lookup_conv_id, user_id)
                grouped = attachment_service.attachments_for_messages(
                    db, [m.id for m in stored], user_id
                )
                resolved = _resolve_image_reference(stored, grouped, user_id, lookup_conv_id)
                if resolved is not None:
                    ref_row, ref_message_id, prior_excerpt = resolved
            if ref_row is not None:
                try:
                    ref_bytes = attachment_engine.read_bytes(ref_row.storage_path)
                except Exception:
                    logger.warning("media reference unreadable, generating fresh: ref=%s", ref_row.id)
                    ref_row, ref_message_id, ref_bytes = None, None, None
            ref_id = ref_row.id if ref_row is not None else None
            lineage = {"intent": {"seconds_source": seconds_source}}
            if ref_id is not None:
                lineage["reference_attachment_id"] = str(ref_id)
            if ref_message_id is not None:
                lineage["reference_message_id"] = str(ref_message_id)
            if rows:
                lineage.setdefault("reference_attachment_id", str(rows[0].id))
            logger.info(
                "gateway stream: media model %s endpoint=%s cost=%s",
                model.model_id, media_endpoint, media_cost.estimated_cost,
            )
        history = [ChatMessage(role="user", content=final_prompt)]
        texts, media = [], []
    else:
        texts, media = await _assemble_attachments(
            db, rows=rows, model=model, adapter=call_context,
            transcriber=transcriber, transport=transport, strict=True,
        )
        content = "\n\n".join([data.message, *texts]) if (data.message or texts) else ""
        # Summary-aware context with inline auto-compact (see run_chat).
        ensured = await compaction_service.ensure_budget(
            db, conv_id=lookup_conv_id, user_id=user_id,
            provider=provider, model=model, adapter=call_context,
            system=data.system,
            pending=ChatMessage(role="user", content=content, media=media),
        )
        history, history_text = ensured.history, ensured.history_text
        if ensured.compaction is not None:
            logger.info(
                "gateway stream auto-compacted: conv=%s summary=%s",
                lookup_conv_id, ensured.compaction.summary_message_id,
            )
        logger.info(
            "gateway stream: provider=%s model=%s conv=%s attachments=%d media=%d",
            provider.provider_type, model.model_id, lookup_conv_id, len(rows), len(media),
        )
    history_text = "".join(m.content for m in history)
    if media_endpoint is not None and media_cost is not None:
        est_tokens, est_cost = estimate_tokens(history_text), media_cost.estimated_cost
    else:
        est_tokens, est_cost = _chat_estimate(
            db, provider, model, history_text,
            compaction_service.media_reserve_for_messages(history),
        )
    # Policy gate BEFORE row creation (raises 404-oracle/403/429 on deny).
    # Attachment content prep above is not provider I/O for the generation
    # itself; the expensive call and every row happen strictly after this.
    # client_key retries keep their idempotent reservation id; unkeyed sends
    # need a unique id per request/generation (never the conversation id).
    request_id = data.client_key or uuid.uuid4().hex
    _audit_live_route(
        db, api_key_id=api_key.id if api_key is not None else None, user_id=user_id,
        provider_id=provider.id, model_id=model.id, request_id=request_id,
    )
    ctx, org_cap = _enforce_chat_key(
        db, api_key, provider, model,
        estimated_tokens=est_tokens, estimated_cost=est_cost,
        request_id=request_id, client_ip=client_ip,
        pre_text=history_text, pre_user_id=user_id,
        pre_action_text=_guardrail_action_text(history),
    )
    if data.conversation_id is None:
        title = data.message[:60] or (f"Attachment: {rows[0].filename}"[:60] if rows else "New conversation")
        conv = create_conversation(
            db, ConversationCreate(title=title, provider_id=provider.id, model_id=model.id),
            user_id,
        )
        conv_id = conv.id
    else:
        conv_id = data.conversation_id
    # Prompt caching is planned once the conversation id is known (OpenAI uses
    # it as the cache key). Disabled plans leave the request body untouched.
    prompt_cache = caching_for_model(db, provider, model, conv_id)
    call_context.prompt_cache = prompt_cache
    metadata = provider_runtime_client.model_metadata(model)
    cache_payload = provider_runtime_client.caching_payload(prompt_cache)
    unified = None
    if not media_endpoint:
        unified = UnifiedRequest(
            endpoint=model.primary_endpoint or "chat_completions",
            model_identifier=f"{provider.provider_type.value.lower()}/{model.model_id}",
            messages=list(history),
            stream=True,
            reasoning_level=getattr(call_context, "reasoning_level", None),
            provider_type=provider.provider_type.value,
            model_metadata=metadata,
            prompt_cache=cache_payload,
        )
    return _Setup(
        conv_id=conv_id, provider=provider, model=model, adapter=call_context,
        api_key_id=api_key.id if api_key is not None else None,
        rows=rows, history=history, history_text=history_text,
        unified=unified,
        media_endpoint=media_endpoint, media_options=media_opts, media_cost=media_cost,
        media_operation=operation, media_prompt=final_prompt, media_count=count,
        media_ref_id=ref_id, media_ref_message_id=ref_message_id,
        media_prior_excerpt=prior_excerpt, media_ref_bytes=ref_bytes,
        media_lineage=lineage or None,
        request_id=request_id, key_ctx=ctx, key_org_cap=org_cap,
    )


async def start_generation(
    db: Session,
    data: ChatRequest,
    transport: httpx.AsyncBaseTransport | None = None,
    user_id: uuid.UUID | None = None,
    session_factory=None,
    session_id: str | None = None,
    client_ip: str | None = None,
) -> GenerationStarted:
    """Synchronous setup + background spawn. The assistant row exists as
    RUNNING before this returns — the frontend never invents messages.

    Same client_key retries adopt the existing generation (terminal rows
    return as-is; no new rows, no new task). Concurrent same-conversation
    starts 409.
    """
    setup_start = time.monotonic()
    if data.client_key:
        fingerprint = _client_fingerprint(data)
        existing = find_assistant_by_client_key(
            db, user_id, data.client_key, api_key_id=data.key_id
        )
        if existing is None:
            _cross_key_clash(db, user_id, data)
        if existing is not None:
            _require_same_fingerprint(existing, fingerprint, data.client_key)
            db.refresh(existing)
            logger.info(
                "generation adopted by client_key: %s status=%s", existing.id, existing.status.value,
            )
            return GenerationStarted(
                conversation_id=existing.conversation_id,
                generation_id=existing.id,
                message_id=existing.id,
                status=existing.status.value,
            )
    setup = await _setup_generation(db, data, transport, user_id, client_ip)
    provider, model = setup.provider, setup.model
    conv_id = setup.conv_id
    started_at = datetime.now(timezone.utc)
    try:
        async with generation_engine.manager.conv_lock(conv_id):
            if generation_engine.manager.is_active(conv_id) is not None:
                raise ConflictError(f"conversation {conv_id} already has an active generation")
            if active_assistant_message(db, conv_id, user_id) is not None:
                raise ConflictError(f"conversation {conv_id} already has an active generation")
            user_msg = add_message(
                db, conv_id, Role.USER, data.message,
                provider_id=provider.id, model_id=model.id, user_id=user_id,
                session_id=session_id, api_key_id=setup.api_key_id,
            )
            for row in setup.rows:
                attachment_service.link_to_message(db, row, conv_id, user_msg.id, commit=False)
            assistant = add_message(
                db, conv_id, Role.ASSISTANT, "",
                provider_id=provider.id, model_id=model.id,
                status=MessageStatus.RUNNING, started_at=started_at,
                user_id=user_id, session_id=session_id,
                api_key_id=setup.api_key_id, client_key=data.client_key,
            )
            if data.client_key:
                assistant.metadata_ = {
                    **(assistant.metadata_ or {}),
                    "client_fingerprint": _client_fingerprint(data),
                }
            run = make_generation_run(
                message_id=assistant.id,
                user_id=user_id,
                api_key_id=setup.api_key_id,
                provider_id=provider.id,
                model_id=model.id,
                content="",
                status=MessageStatus.RUNNING.value,
                is_active=False,
            )
            db.add(run)
            db.commit()
            db.refresh(run)
            db.refresh(assistant)
            conversation_row = get_conversation(db, conv_id, user_id)
            # Eagerly created (route-first) conversations arrive without a model;
            # stamp the first used provider/model so settings/analytics stay accurate.
            if conversation_row.provider_id is None:
                conversation_row.provider_id = provider.id
            if conversation_row.model_id is None:
                conversation_row.model_id = model.id
            touch(db, conversation_row)
    except ConflictError:
        # Gate already reserved but no generation proceeds — refund so the
        # 409 leaves no phantom spend (fail-closed direction, not a bypass).
        db.rollback()
        _release_chat_reservation(setup.key_ctx, provider, model, setup.request_id, setup.key_org_cap, db=db)
        raise
    except IntegrityError:
        # Lost a same-key/in-flight race: adopt the winner, never duplicate.
        db.rollback()
        if data.client_key:
            winner = find_assistant_by_client_key(
                db, user_id, data.client_key, api_key_id=data.key_id
            )
            if winner is None and find_assistant_by_client_key(db, user_id, data.client_key) is not None:
                # Same (user, client_key) under another key: never adopt across keys.
                _release_chat_reservation(setup.key_ctx, provider, model, setup.request_id, setup.key_org_cap, db=db)
                raise ConflictError("client_key already used under a different API key")
            if winner is not None:
                _require_same_fingerprint(winner, _client_fingerprint(data), data.client_key)
                # Winner proceeds under its own reservation (same request_id
                # slot when the client_key matches); the duplicate INCR stays
                # reserved and is reconciled by the winner's finish path, so
                # nothing is released here.
                logger.info("generation race adopted by client_key: %s", winner.id)
                return GenerationStarted(
                    conversation_id=winner.conversation_id,
                    generation_id=winner.id,
                    message_id=winner.id,
                    status=winner.status.value,
                )
        if active_assistant_message(db, conv_id, user_id) is not None:
            _release_chat_reservation(setup.key_ctx, provider, model, setup.request_id, setup.key_org_cap, db=db)
            raise ConflictError(f"conversation {conv_id} already has an active generation")
        _release_chat_reservation(setup.key_ctx, provider, model, setup.request_id, setup.key_org_cap, db=db)
        raise
    except Exception:
        # Any other post-gate failure before spawn: refund the reservation.
        db.rollback()
        _release_chat_reservation(setup.key_ctx, provider, model, setup.request_id, setup.key_org_cap, db=db)
        raise
    spec = GenerationSpec(
        generation_id=assistant.id,
        conversation_id=conv_id,
        user_id=user_id,
        adapter=setup.adapter,
        history=setup.history,
        history_text=setup.history_text,
        unified=setup.unified,
        provider_type=provider.provider_type.value,
        model_label=model.model_id,
        provider_name=provider.name,
        model_name=model.name,
        input_price=str(model.input_price),
        output_price=str(model.output_price),
        cache_read_price=str(model.cache_read_price),
        cache_write_price=str(model.cache_write_price),
        session_id=session_id,
        provider_id=provider.id,
        model_id=model.id,
        org_id=org_attribution(db, provider, user_id),
        api_key_id=setup.api_key_id,
        run_id=run.id,
        key_ctx=setup.key_ctx,
        key_request_id=setup.request_id,
        key_org_cap=str(setup.key_org_cap) if setup.key_org_cap is not None else None,
    )
    if setup.media_endpoint:
        # Same pipeline, media driver: progress deltas + attachment persistence.
        spec.adapter = _MediaGenerationAdapter(
            model=model,
            adapter=setup.adapter,
            endpoint=setup.media_endpoint,
            conversation_id=conv_id,
            message_id=assistant.id,
            user_id=user_id,
            prompt=setup.media_prompt or data.message,
            provider_type=provider.provider_type.value,
            reference_attachment_id=setup.media_ref_id or (
                setup.rows[0].id if setup.media_endpoint == "video/generations" and setup.rows else None
            ),
            reference_bytes=setup.media_ref_bytes,
            operation=setup.media_operation,
            count=setup.media_count,
            lineage=setup.media_lineage,
            options=setup.media_options,
            cost_estimate=setup.media_cost,
            session_factory=session_factory or generation_engine.manager.session_factory(),
            provider=provider,
        )
        # Rate-card estimate is the runner's fallback; the adapter upgrades it
        # to actual provider usage when the endpoint reports usage.
        spec.media_cost = setup.media_cost.estimated_cost if setup.media_cost else None
        spec.media_cost_source = setup.media_cost.source if setup.media_cost else None
    generation_engine.manager.spawn(spec, session_factory=session_factory)
    logger.info(
        "generation started: %s conv=%s setup=%.0fms",
        assistant.id, conv_id, (time.monotonic() - setup_start) * 1000,
    )
    return GenerationStarted(
        conversation_id=conv_id, generation_id=assistant.id, message_id=assistant.id,
    )


async def _drain_to_sse(
    db: Session,
    generation_id: uuid.UUID,
    user_id: uuid.UUID | None,
    is_disconnected: Callable[[], Awaitable[bool]],
    snapshot: bool,
) -> AsyncIterator[str]:
    """Shared SSE body: meta (+snapshot) then live deltas until terminal.

    Disconnect only unsubscribes — the background generation keeps running.
    """
    msg = get_message(db, generation_id, user_id)
    db.refresh(msg)  # DB is truth; never trust a reused session's cache
    if msg.role != Role.ASSISTANT:
        raise NotFoundError(f"generation {generation_id} not found")
    if msg.status in TERMINAL_STATUSES:
        yield f"data: {json.dumps({'conversation_id': str(msg.conversation_id), 'generation_id': str(msg.id), 'message_id': str(msg.id), 'status': msg.status.value})}\n\n"
        if snapshot:
            yield f"data: {json.dumps({'content': msg.content, 'status': msg.status.value})}\n\n"
        if msg.status == MessageStatus.FAILED and (msg.content or "").strip():
            # Partial bytes were delivered before the failure: the client must
            # resume/replay instead of assuming a clean end.
            yield f"data: {json.dumps(reliability.interrupted_envelope(str(msg.id)))}\n\n"
        yield f"data: {json.dumps(_terminal_from_row(db, msg, _message_attachments(db, msg.id, user_id)))}\n\n"
        return
    # Subscribe + snapshot with no await between: the snapshot covers exactly
    # the deltas emitted before subscription — gapless by construction.
    queue = generation_engine.manager.subscribe(msg.id)
    buffered = generation_engine.manager.current_buffer(msg.id)
    if queue is None or buffered is None:
        # Task gone but row still running (crash between sweep and read):
        # fail it now so the client sees a terminal state, never a hang.
        generation_engine.sweep_stale_running(db, reason="generation process lost")
        db.refresh(msg)
        yield f"data: {json.dumps({'conversation_id': str(msg.conversation_id), 'generation_id': str(msg.id), 'message_id': str(msg.id), 'status': msg.status.value})}\n\n"
        if snapshot:
            yield f"data: {json.dumps({'content': msg.content, 'status': msg.status.value})}\n\n"
        yield f"data: {json.dumps(_terminal_from_row(db, msg, _message_attachments(db, msg.id, user_id)))}\n\n"
        return
    yield f"data: {json.dumps({'conversation_id': str(msg.conversation_id), 'generation_id': str(msg.id), 'message_id': str(msg.id), 'status': msg.status.value})}\n\n"
    if snapshot:
        yield f"data: {json.dumps({'content': buffered, 'status': msg.status.value})}\n\n"
    delivered = False
    try:
        while True:
            if await is_disconnected():
                return
            try:
                kind, payload = await asyncio.wait_for(queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                continue
            if kind == "delta":
                delivered = True
                yield f"data: {json.dumps({'delta': payload})}\n\n"
            elif kind == "terminal":
                if isinstance(payload, dict) and payload.get("status") == MessageStatus.FAILED.value and delivered:
                    yield f"data: {json.dumps(reliability.interrupted_envelope(str(msg.id)))}\n\n"
                yield f"data: {json.dumps(payload)}\n\n"
                return
    finally:
        generation_engine.manager.unsubscribe(msg.id, queue)


def _display_names(db, msg) -> tuple[str | None, str | None]:
    """(provider_name, model_name) for a message row. Never raises: unknown
    rows yield None and the caller falls back to a non-null placeholder."""
    provider_name, model_name = None, None
    try:
        if msg.provider_id is not None:
            provider = db.get(Provider, msg.provider_id)
            if provider is not None:
                provider_name = provider.name
        if msg.model_id is not None:
            model = db.get(AIModel, msg.model_id)
            if model is not None:
                model_name = model.name
    except Exception:
        logger.warning("terminal display-name lookup failed: %s", msg.id, exc_info=True)
    return provider_name, model_name


def _terminal_from_row(db, msg, attachments: list | None = None) -> dict:
    provider_name, model_name = _display_names(db, msg)
    return {
        "done": True,
        "generation_id": str(msg.id),
        "message_id": str(msg.id),
        "status": msg.status.value,
        "provider_name": provider_name or "Unknown",
        "model_name": model_name or "Unknown",
        "content": msg.content,
        **({"error": msg.error} if msg.error else {}),
        "usage": {
            "prompt_tokens": msg.prompt_tokens or 0,
            "completion_tokens": msg.completion_tokens or 0,
            "total_tokens": msg.total_tokens or ((msg.prompt_tokens or 0) + (msg.completion_tokens or 0)),
            "cache_read_tokens": msg.cache_read_tokens or 0,
            "cache_write_tokens": msg.cache_write_tokens or 0,
            "reasoning_tokens": msg.reasoning_tokens or 0,
        },
        "cost": {
            "input_cost": str(msg.input_cost or 0),
            "output_cost": str(msg.output_cost or 0),
            "total_cost": str(msg.total_cost or 0),
            "cache_read_cost": str(msg.cache_read_cost or 0),
            "cache_write_cost": str(msg.cache_write_cost or 0),
            "reasoning_cost": str(msg.reasoning_cost or 0),
        },
        "usage_estimated": bool(msg.usage_estimated),
        "latency_ms": msg.latency_ms,
        "attachments": [
            a.model_dump(mode="json") if hasattr(a, "model_dump") else a
            for a in (attachments or [])
        ],
    }


def _message_attachments(db, message_id, user_id) -> list:
    """Attachment reads for one message. Empty on any failure (never break SSE)."""
    try:
        grouped = attachment_service.attachments_for_messages(db, [message_id], user_id)
        return [AttachmentRead.model_validate(a) for a in grouped.get(message_id, [])]
    except Exception:
        logger.warning("terminal attachments lookup failed: %s", message_id, exc_info=True)
        return []


async def stream_events(
    db: Session,
    generation_id: uuid.UUID,
    user_id: uuid.UUID | None = None,
    is_disconnected: Callable[[], Awaitable[bool]] | None = None,
) -> AsyncIterator[str]:
    """Live SSE for the request that started the generation (no snapshot)."""
    async for raw in _drain_to_sse(db, generation_id, user_id, is_disconnected or _never_disconnected, snapshot=False):
        yield raw


async def reattach_events(
    db: Session,
    generation_id: uuid.UUID,
    user_id: uuid.UUID | None = None,
    is_disconnected: Callable[[], Awaitable[bool]] | None = None,
) -> AsyncIterator[str]:
    """Recovery SSE: current partial content first, then live deltas."""
    async for raw in _drain_to_sse(db, generation_id, user_id, is_disconnected or _never_disconnected, snapshot=True):
        yield raw


async def _never_disconnected() -> bool:
    return False


async def cancel_generation(
    db: Session,
    generation_id: uuid.UUID,
    user_id: uuid.UUID | None = None,
) -> GenerationCancelRead:
    """User stop: signal the driver, persist partial text, end CANCELLED.

    Idempotent — cancelling a terminal generation returns its status.
    """
    msg = get_message(db, generation_id, user_id)
    db.refresh(msg)  # DB is truth; never trust a reused session's cache
    if msg.role != Role.ASSISTANT:
        raise NotFoundError(f"generation {generation_id} not found")
    if msg.status in TERMINAL_STATUSES:
        return GenerationCancelRead(
            generation_id=msg.id, message_id=msg.id, status=msg.status.value,
        )
    active = generation_engine.manager.get(msg.id)
    if active is not None:
        active.cancel_event.set()
    await generation_engine.manager.request_cancel_flag(msg.id)
    logger.info("generation cancel requested: %s", msg.id)
    return GenerationCancelRead(generation_id=msg.id, message_id=msg.id, status=MessageStatus.CANCELLED.value)


def active_generation(
    db: Session,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID | None = None,
) -> ActiveGenerationRead | None:
    """Recovery lookup. None when nothing is running (frontend: refresh-from-DB)."""
    get_conversation(db, conversation_id, user_id)
    gen_id = generation_engine.manager.is_active(conversation_id)
    if gen_id is None:
        row = active_assistant_message(db, conversation_id, user_id)
        if row is None:
            return None
        gen_id = row.id
    msg = get_message(db, gen_id, user_id)
    db.refresh(msg)  # DB is truth; never trust a reused session's cache
    if msg.status in TERMINAL_STATUSES:
        return None
    return ActiveGenerationRead(
        generation_id=msg.id,
        message_id=msg.id,
        conversation_id=msg.conversation_id,
        status=msg.status.value,
        current_content=msg.content,
        started_at=msg.started_at,
    )


def generation_status(
    db: Session,
    generation_id: uuid.UUID,
    user_id: uuid.UUID | None = None,
) -> ActiveGenerationRead:
    """Single-generation lookup (running or terminal), ownership-checked."""
    msg = get_message(db, generation_id, user_id)
    db.refresh(msg)  # DB is truth; never trust a reused session's cache
    if msg.role != Role.ASSISTANT:
        raise NotFoundError(f"generation {generation_id} not found")
    return ActiveGenerationRead(
        generation_id=msg.id,
        message_id=msg.id,
        conversation_id=msg.conversation_id,
        status=msg.status.value,
        current_content=msg.content,
        started_at=msg.started_at,
    )


def generation_by_client_key(
    db: Session,
    client_key: str,
    user_id: uuid.UUID | None = None,
) -> ActiveGenerationRead:
    """Idempotency recovery: the generation a client_key send created (404 if
    unknown). Lets a tab that lost its response adopt instead of duplicating."""
    msg = find_assistant_by_client_key(db, user_id, client_key)
    if msg is None:
        raise NotFoundError(f"generation with client key {client_key} not found")
    return ActiveGenerationRead(
        generation_id=msg.id,
        message_id=msg.id,
        conversation_id=msg.conversation_id,
        status=msg.status.value,
        current_content=msg.content,
        started_at=msg.started_at,
    )


async def run_stream(
    db: Session,
    data: ChatRequest,
    transport: httpx.AsyncBaseTransport | None = None,
    user_id: uuid.UUID | None = None,
    session_factory=None,
) -> AsyncIterator[str]:
    """Start + stream to completion. Kept for non-HTTP drivers (tests, CLI)."""
    started = await start_generation(db, data, transport, user_id, session_factory)
    async for raw in stream_events(db, started.generation_id, user_id):
        yield raw


def _live_generation_row(
    db: Session, conv_id: uuid.UUID, user_id: uuid.UUID | None
) -> Message | None:
    """In-flight assistant row for regeneration single-flight adopt.

    The manager registry is checked first (cheap, same-process); the DB row
    is truth (covers cross-process drivers and rows orphaned by a crash).
    Ownership-scoped like everything else: foreign/stale ids never adopt.
    None when nothing is running.
    """
    gen_id = generation_engine.manager.is_active(conv_id)
    if gen_id is not None:
        row = db.get(Message, gen_id)
        if (
            row is not None
            and not row.is_deleted
            and row.conversation_id == conv_id
            and row.role == Role.ASSISTANT
            and row.status not in TERMINAL_STATUSES
            and (user_id is None or row.user_id == user_id)
        ):
            return row
    return active_assistant_message(db, conv_id, user_id)
