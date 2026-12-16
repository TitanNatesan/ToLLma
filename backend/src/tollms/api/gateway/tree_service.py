"""In-app tree/regeneration: sibling insert + spawn + adopt (platform-workspace).

Ownership: platform-workspace owns session/app chat, in-app streaming,
media/attachments, and pickers; the Rust gateway owns public LLM ingress.

Split out of tollms.api.gateway.service (PY-02 split 5: GW-TREE).
_nearest_user_ancestor, _build_chat_adapter, _estimate_and_gate,
_spawn_sibling_assistant, start_child_assistant and start_regeneration are
byte-identical moves — service.py keeps thin same-signature delegates so
existing import paths (messages, prompts, tests) keep working.

Terminal/SSE row helpers (_display_names, _terminal_from_row,
_message_attachments) stay canonical in stream_service (moved there in
split 2): shared by the stream drain, so they are not duplicated here.
The single-flight row helper is reached via stream_service
(_live_generation_row); the import direction stays acyclic.
"""

import logging
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import httpx
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tollms.api.conversations import compaction as compaction_service
from tollms.api.conversations.service import add_message, get_message
from tollms.api.gateway._shared import (
    _adapter_reasoning_level,
    _chat_estimate,
    _enforce_chat_key,
    _enforce_key_model,
    _guardrail_action_text,
    _is_media_model,
    _MediaGenerationAdapter,
    _release_chat_reservation,
    _require_chat_key,
    _resolve,
    caching_for_model,
    media_cost_estimate,
    media_options,
    org_attribution,
)
from tollms.api.gateway.schemas import GenerationStarted
from tollms.api.gateway.stream_service import _live_generation_row
from tollms.core.exceptions import ConflictError, ValidationError
from tollms.models.message import Message, MessageStatus, Role, TERMINAL_STATUSES
from tollms.models.provider import Provider
from tollms.models.registered_model import AIModel
from tollms.services import generation as generation_engine
from tollms.services.adapters.base import BaseProviderAdapter, ChatMessage
from tollms.services.adapters.factory import adapter_context, build_adapter
from tollms.services.adapters.unified import UnifiedRequest
from tollms.services.clients import provider_runtime as provider_runtime_client
from tollms.services.generation import GenerationSpec
from tollms.services.generation.runs import make_generation_run
from tollms.services.provider_credentials import decrypted_credentials
from tollms.services.tokens import estimate_tokens


logger = logging.getLogger(__name__)


def _nearest_user_ancestor(
    db: Session, assistant: Message, user_id: uuid.UUID | None
) -> Message | None:
    """Prompt that produced an assistant node: nearest live USER ancestor.

    Ancestors only — no conversation-global fallback (a time-ordered
    stranger from another branch is never the prompt). None when the chain
    yields no user; the caller raises ValidationError.
    """
    seen, node, guard = {assistant.id}, assistant, 0
    while node.parent_message_id is not None and guard < 10_000:
        nxt = db.get(Message, node.parent_message_id)
        if (
            nxt is None
            or nxt.conversation_id != assistant.conversation_id
            or nxt.id in seen
        ):
            break
        if nxt.role == Role.USER and not nxt.is_deleted:
            return nxt
        seen.add(nxt.id)
        node, guard = nxt, guard + 1
    return None


def _build_chat_adapter(
    db: Session,
    provider: Provider,
    model: AIModel,
    transport: httpx.AsyncBaseTransport | None,
    reasoning_level: str | None,
) -> BaseProviderAdapter:
    """Provider adapter for a chat turn; media generations wrap it later.

    Offline/test hook builds the local adapter (module-level ``build_adapter``
    patch seam); production returns a credential-free descriptor and execution
    rides the canonical provider-runtime client.
    """
    level = _adapter_reasoning_level(provider, model, reasoning_level)
    if provider_runtime_client.offline():
        credentials = decrypted_credentials(provider)
        adapter = build_adapter(provider, model, credentials, transport)
    else:
        adapter = adapter_context(provider, model, model.primary_endpoint or "chat_completions")
    adapter.reasoning_level = level
    adapter.max_output_tokens = model.max_output_tokens
    adapter.image_output = bool(model.supports_image_generation)
    return adapter


def _estimate_and_gate(
    db: Session,
    api_key,
    provider: Provider,
    model: AIModel,
    history: list[ChatMessage],
    history_text: str,
    user_id: uuid.UUID | None,
    client_ip: str | None,
) -> tuple[str, object, Decimal | None]:
    """Pre-flight estimate + key-policy reservation BEFORE row creation."""
    if _is_media_model(model):
        regen_est_cost = media_cost_estimate(
            db, provider, model, model.primary_endpoint,
            {} if model.primary_endpoint == "images/generations"
            else media_options(model.primary_endpoint),
        ).estimated_cost
        est_tokens, est_cost = estimate_tokens(history_text), regen_est_cost
    else:
        est_tokens, est_cost = _chat_estimate(
            db, provider, model, history_text,
            compaction_service.media_reserve_for_messages(history),
        )
    request_id = uuid.uuid4().hex
    ctx, org_cap = _enforce_chat_key(
        db, api_key, provider, model,
        estimated_tokens=est_tokens, estimated_cost=est_cost,
        request_id=request_id, client_ip=client_ip,
        pre_text=history_text, pre_user_id=user_id,
        pre_action_text=_guardrail_action_text(history),
    )
    return request_id, ctx, org_cap


async def _spawn_sibling_assistant(
    db: Session,
    *,
    conv_id: uuid.UUID,
    parent_id: uuid.UUID | None,
    prompt_msg: Message,
    provider: Provider,
    model: AIModel,
    adapter: BaseProviderAdapter,
    api_key_id: uuid.UUID | None,
    user_id: uuid.UUID | None,
    history: list[ChatMessage],
    history_text: str,
    request_id: str,
    ctx,
    org_cap: Decimal | None,
    session_factory=None,
    session_id: str | None,
) -> Message:
    """Insert one RUNNING assistant sibling and drive it (Rules A/B).

    The new node shares the regenerated node's parent, takes the next
    sibling version, and becomes the active leaf. Prior siblings keep
    their content, status, and generation runs; the new row's runs start
    from generation 1. The driver finalizes THIS row (never in place).

    Single-flight: a concurrent caller loses here and ADOPTS the in-flight
    row (returned as-is) instead of duplicating it or 409ing — rapid
    double-regenerate settles on exactly one new sibling. The loser's
    reservation is refunded (nothing was created under it).
    """
    prompt_cache = caching_for_model(db, provider, model, conv_id)
    adapter.prompt_cache = prompt_cache
    metadata = provider_runtime_client.model_metadata(model)
    cache_payload = provider_runtime_client.caching_payload(prompt_cache)
    unified = UnifiedRequest(
        endpoint=model.primary_endpoint or "chat_completions",
        model_identifier=f"{provider.provider_type.value.lower()}/{model.model_id}",
        messages=list(history),
        stream=True,
        reasoning_level=getattr(adapter, "reasoning_level", None),
        provider_type=provider.provider_type.value,
        model_metadata=metadata,
        prompt_cache=cache_payload,
    )
    started_at = datetime.now(timezone.utc)
    try:
        # Threading guard first (cross-thread/cross-loop single-flight; the
        # section is await-free), asyncio lock inside (ordering vs sends and
        # compaction on this loop). Never the reverse — leaf-lock discipline.
        with generation_engine.manager.spawn_guard(conv_id):
            async with generation_engine.manager.conv_lock(conv_id):
                live = _live_generation_row(db, conv_id, user_id)
                if live is not None:
                    _release_chat_reservation(ctx, provider, model, request_id, org_cap, db=db)
                    logger.info(
                        "regeneration adopted in-flight run: %s conv=%s", live.id, conv_id,
                    )
                    return live
                assistant = add_message(
                    db, conv_id, Role.ASSISTANT, "",
                    provider_id=provider.id, model_id=model.id,
                    status=MessageStatus.RUNNING, started_at=started_at,
                    user_id=user_id, session_id=session_id, api_key_id=api_key_id,
                    parent_message_id=parent_id, use_active_leaf=False,
                )
                run = make_generation_run(
                    message_id=assistant.id,
                    user_id=user_id,
                    api_key_id=api_key_id,
                    provider_id=provider.id,
                    model_id=model.id,
                    content="",
                    status=MessageStatus.RUNNING.value,
                    is_active=False,
                )
                db.add(run)
                db.commit()
                db.refresh(assistant)
                db.refresh(run)
    except ConflictError:
        # Gate already reserved but no generation proceeds — refund so the
        # 409 leaves no phantom spend (fail-closed direction, not a bypass).
        _release_chat_reservation(ctx, provider, model, request_id, org_cap, db=db)
        raise
    except IntegrityError:
        # Lost an in-flight race (cross-process, or a sibling-version clash
        # under the same parent): a live generation now exists — adopt it
        # rather than duplicating or 409ing (sibling versions stay gapless).
        db.rollback()
        _release_chat_reservation(ctx, provider, model, request_id, org_cap, db=db)
        live = _live_generation_row(db, conv_id, user_id)
        if live is not None:
            logger.info(
                "regeneration adopted in-flight run after conflict: %s conv=%s",
                live.id, conv_id,
            )
            return live
        raise
    except Exception:
        # Any other post-gate failure before spawn: refund the reservation.
        db.rollback()
        _release_chat_reservation(ctx, provider, model, request_id, org_cap, db=db)
        raise

    spec = GenerationSpec(
        generation_id=assistant.id,
        conversation_id=conv_id,
        user_id=user_id,
        adapter=adapter,
        history=history,
        history_text=history_text,
        unified=unified,
        provider_type=provider.provider_type.value,
        model_label=model.model_id,
        provider_name=provider.name,
        model_name=model.name,
        input_price=str(model.input_price),
        output_price=str(model.output_price),
        cache_read_price=str(model.cache_read_price),
        cache_write_price=str(model.cache_write_price),
        session_id=session_id,
        run_id=run.id,
        is_regeneration=True,
        provider_id=provider.id,
        model_id=model.id,
        org_id=org_attribution(db, provider, user_id),
        api_key_id=api_key_id,
        key_ctx=ctx,
        key_request_id=request_id,
        key_org_cap=str(org_cap) if org_cap is not None else None,
    )
    if _is_media_model(model):
        # Retry/regenerate reuses the prompt text, no duplicate rows.
        # Image retries stay prompt-only (no invented size/quality); video
        # keeps its duration default.
        regen_endpoint = model.primary_endpoint
        regen_options = (
            {} if regen_endpoint == "images/generations" else media_options(regen_endpoint)
        )
        regen_cost = media_cost_estimate(db, provider, model, regen_endpoint, regen_options)
        spec.adapter = _MediaGenerationAdapter(
            model=model,
            adapter=adapter,
            endpoint=regen_endpoint,
            conversation_id=conv_id,
            message_id=assistant.id,
            user_id=user_id,
            prompt=prompt_msg.content,
            provider_type=provider.provider_type.value,
            operation="generate",
            lineage={"intent": {"count_source": "default"}}
            if regen_endpoint == "images/generations"
            else None,
            options=regen_options,
            cost_estimate=regen_cost,
            session_factory=session_factory or generation_engine.manager.session_factory(),
            provider=provider,
        )
        spec.media_cost = regen_cost.estimated_cost
        spec.media_cost_source = regen_cost.source
    generation_engine.manager.spawn(spec, session_factory=session_factory)
    logger.info(
        "regeneration started: message=%s run=%s number=%s model=%s",
        assistant.id, run.id, run.generation_number, model.model_id,
    )
    return assistant


async def start_child_assistant(
    db: Session,
    *,
    prompt_msg: Message,
    parent_id: uuid.UUID | None,
    user_id: uuid.UUID | None = None,
    provider_id: uuid.UUID | None = None,
    model_id: uuid.UUID | None = None,
    key_id: uuid.UUID | None = None,
    reasoning_level: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    session_factory=None,
    session_id: str | None = None,
    client_ip: str | None = None,
) -> Message:
    """Shared regenerate/edit driver: resolve, gate, insert sibling, spawn.

    Key + allow-list gates run before any row exists (422 KEY_REQUIRED for
    session users without a key, 404 oracle on bad keys, 403 off-allow-list);
    the policy reservation gates before the assistant row is created.
    """
    api_key = _require_chat_key(db, key_id, user_id)
    provider, model = _resolve(db, provider_id, model_id, user_id)
    _enforce_key_model(db, api_key, model.id)
    adapter = _build_chat_adapter(db, provider, model, transport, reasoning_level)
    chain_rows = compaction_service.chain_rows_through(db, prompt_msg, user_id)
    if not chain_rows:
        raise ValidationError("no conversation history to regenerate from")
    # Summary-aware regeneration context with inline auto-compact.
    ensured = await compaction_service.ensure_budget(
        db, conv_id=prompt_msg.conversation_id, user_id=user_id,
        provider=provider, model=model, adapter=adapter,
        stored_rows=chain_rows,
    )
    history, history_text = ensured.history, ensured.history_text
    if ensured.compaction is not None:
        logger.info(
            "gateway regenerate auto-compacted: conv=%s summary=%s",
            prompt_msg.conversation_id, ensured.compaction.summary_message_id,
        )
    request_id, ctx, org_cap = _estimate_and_gate(
        db, api_key, provider, model, history, history_text, user_id, client_ip
    )
    return await _spawn_sibling_assistant(
        db, conv_id=prompt_msg.conversation_id, parent_id=parent_id,
        prompt_msg=prompt_msg, provider=provider, model=model, adapter=adapter,
        api_key_id=api_key.id if api_key is not None else None,
        user_id=user_id, history=history, history_text=history_text,
        request_id=request_id, ctx=ctx, org_cap=org_cap,
        session_factory=session_factory, session_id=session_id,
    )


async def start_regeneration(
    db: Session,
    message_id: uuid.UUID,
    *,
    user_id: uuid.UUID | None = None,
    provider_id: uuid.UUID | None = None,
    model_id: uuid.UUID | None = None,
    key_id: uuid.UUID | None = None,
    reasoning_level: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    session_factory=None,
    session_id: str | None = None,
    client_ip: str | None = None,
) -> GenerationStarted:
    """Regenerate as a NEW assistant sibling under the same prompt (Rule A).

    The target row is never reset: prior siblings (including FAILED and
    CANCELLED) stay visible, and the new row's generation runs start from
    1. Key-gated exactly like chat send: a session user without `key_id`
    gets 422 KEY_REQUIRED, and the requested model must sit in the key's
    allow-list (403 otherwise).

    Single-flight: when the conversation already has an in-flight run
    (rapid double-regenerate), the second caller adopts it — same ids,
    HTTP 200 — instead of inserting a duplicate or 409ing.
    """
    assistant = get_message(db, message_id, user_id)
    if assistant.role != Role.ASSISTANT:
        raise ValidationError("only assistant messages can be regenerated")
    live = _live_generation_row(db, assistant.conversation_id, user_id)
    if live is not None:
        logger.info(
            "regeneration adopted in-flight run at entry: %s conv=%s",
            live.id, assistant.conversation_id,
        )
        return GenerationStarted(
            conversation_id=live.conversation_id, generation_id=live.id,
            message_id=live.id, status=live.status.value,
        )
    if assistant.status not in TERMINAL_STATUSES:
        raise ConflictError("message is still generating")

    prompt_msg = _nearest_user_ancestor(db, assistant, user_id)
    if prompt_msg is None:
        raise ValidationError("no user message to regenerate from")

    target_provider_id = provider_id or assistant.provider_id
    target_model_id = model_id or assistant.model_id
    if target_provider_id is None or target_model_id is None:
        raise ValidationError("message has no model to regenerate with")
    sibling = await start_child_assistant(
        db, prompt_msg=prompt_msg, parent_id=assistant.parent_message_id,
        user_id=user_id, provider_id=target_provider_id, model_id=target_model_id,
        key_id=key_id, reasoning_level=reasoning_level, transport=transport,
        session_factory=session_factory, session_id=session_id, client_ip=client_ip,
    )
    return GenerationStarted(
        conversation_id=sibling.conversation_id, generation_id=sibling.id, message_id=sibling.id
    )
