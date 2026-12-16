"""Unified in-app gateway: route -> stream -> usage/cost -> persist. All adapters behave the same.

Ownership: platform-workspace owns session/app chat, in-app streaming,
media/attachments, and pickers; the Rust gateway owns public LLM ingress.

Streaming is backend-owned: POST /stream creates the user + assistant rows
(assistant starts RUNNING) and spawns a background generation task. The HTTP
connection only subscribes to progress events — disconnects never stop the
generation, and refresh reattaches to it.

Split layout (PY-02): stream lifecycle lives in stream_service,
non-streaming chat in chat_service (run_chat + adoption),
tree/regeneration in tree_service (siblings + regen), the key
policy surface in policy_service (key gate + key picker), and the
media/attachment surface in media_service + attachments.
This module keeps thin same-signature delegates so existing import paths
(router, messages, prompts, tests) keep working.
"""

import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from decimal import Decimal
from typing import TYPE_CHECKING

import httpx
from sqlalchemy.orm import Session

# Re-exported for the long-standing test patch surface (canonical home:
# tollms.api.conversations.service).
from tollms.api.conversations.service import get_message as get_message
from tollms.api.gateway._shared import (
    # Re-exported for the long-standing test patch surface (canonical home:
    # tollms.api.gateway._shared, itself bound to workspace.find_model_entry).
    find_for_model as find_for_model,
    _cross_key_clash as _cross_key_clash,
    _eligible_models as _eligible_models,
    _enforce_key_model as _enforce_key_model,
    _key_expired as _key_expired,
    _release_chat_reservation as _release_chat_reservation,
    _require_chat_key as _require_chat_key,
    _require_same_fingerprint as _require_same_fingerprint,
    _resolve as _resolve,
    validated_reasoning_level as validated_reasoning_level,
)
from tollms.api.gateway.media_service import (
    IMAGE_MAX_COUNT as IMAGE_MAX_COUNT,
    _parse_image_intent as _parse_image_intent,
    _parse_video_intent as _parse_video_intent,
    _resolve_image_reference as _resolve_image_reference,
    _select_media_operation as _select_media_operation,
    caching_for_model as caching_for_model,
)
from tollms.api.models.schemas import ModelRead
from tollms.models.api_key import ApiKey
from tollms.models.message import Message
from tollms.models.provider import Provider
from tollms.models.registered_model import AIModel
from tollms.services.api_keys import keys as key_engine
from tollms.services.adapters.base import BaseProviderAdapter, ChatMessage, ChatResult
from tollms.services.gateway.costing import CostBreakdown, UsageTokens
# Re-exported for the long-standing test patch surface (canonical home: services.adapters.factory).
from tollms.services.adapters.factory import build_adapter as build_adapter
from tollms.services.reliability.idempotency import normalize_key as normalize_key
from tollms.api.gateway.schemas import (
    ActiveGenerationRead,
    ChatKeyRead,
    ChatRequest,
    ChatResponse,
    GenerationCancelRead,
    GenerationStarted,
)

if TYPE_CHECKING:
    from tollms.api.gateway import stream_service


logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Policy delegates (PY-02 split 7). Canonical implementations live in
# tollms.api.gateway.policy_service; these same-signature passthroughs keep
# existing import paths (router, messages, prompts, tests) working.
# ---------------------------------------------------------------------------


def validate_key_for_model(
    db: Session, key_id: uuid.UUID | None, user_id: uuid.UUID | None, model_id: uuid.UUID
) -> ApiKey | None:
    """Delegate to policy_service (canonical implementation)."""
    from tollms.api.gateway import policy_service as _policy_service

    return _policy_service.validate_key_for_model(db, key_id, user_id, model_id)


def chat_keys(db: Session, user_id: uuid.UUID) -> list[ChatKeyRead]:
    """Delegate to policy_service (canonical implementation)."""
    from tollms.api.gateway import policy_service as _policy_service

    return _policy_service.chat_keys(db, user_id)


def chat_models_for_key(
    db: Session, key_id: uuid.UUID, user_id: uuid.UUID
) -> list[ModelRead]:
    """Delegate to policy_service (canonical implementation)."""
    from tollms.api.gateway import policy_service as _policy_service

    return _policy_service.chat_models_for_key(db, key_id, user_id)


# ---------------------------------------------------------------------------
# Chat delegates (PY-02 split 5). Canonical implementations live in
# tollms.api.gateway.chat_service; these same-signature passthroughs keep
# existing import paths (router, messages, prompts, tests) working.
# ---------------------------------------------------------------------------


def _guardrail_post(
    db: Session,
    *,
    text: str,
    user_id: uuid.UUID | None,
    provider: Provider,
    model: AIModel,
    api_key_id: uuid.UUID | None,
    generation_id: uuid.UUID | None = None,
    request_id: str | None = None,
    allow_block: bool = False,
    action_text: str | None = None,
) -> str:
    """Delegate to chat_service (canonical implementation)."""
    from tollms.api.gateway import chat_service as _chat_service

    return _chat_service._guardrail_post(
        db, text=text, user_id=user_id, provider=provider, model=model,
        api_key_id=api_key_id, generation_id=generation_id,
        request_id=request_id, allow_block=allow_block, action_text=action_text,
    )


async def _promptlog_capture(
    db: Session,
    *,
    input_text: str | None,
    output_text: str | None,
    user_id: uuid.UUID | None,
    org_id: uuid.UUID | None,
    api_key,
    provider,
    model,
    conversation_id: uuid.UUID | None,
    request_id: str | None,
    generation_id: uuid.UUID | None,
    status: str,
    tokens=None,
    latency_ms: float | None = None,
    error_code: str | None = None,
    estimated: bool | None = None,
    full_tokens=None,
    cost: CostBreakdown | None = None,
    priced: bool = True,
    pricing_version: str | None = None,
    finish_reason: str | None = None,
    status_message: str | None = None,
) -> None:
    """Delegate to chat_service (canonical implementation)."""
    from tollms.api.gateway import chat_service as _chat_service

    await _chat_service._promptlog_capture(
        db, input_text=input_text, output_text=output_text, user_id=user_id,
        org_id=org_id, api_key=api_key, provider=provider, model=model,
        conversation_id=conversation_id, request_id=request_id,
        generation_id=generation_id, status=status, tokens=tokens,
        latency_ms=latency_ms, error_code=error_code, estimated=estimated,
        full_tokens=full_tokens, cost=cost, priced=priced,
        pricing_version=pricing_version, finish_reason=finish_reason,
        status_message=status_message,
    )


def _reconcile_chat_usage(
    db: Session,
    ctx: key_engine.KeyContext | None,
    provider: Provider,
    model: AIModel,
    tokens: UsageTokens,
    breakdown: CostBreakdown,
    request_id: str | None,
    org_cap: Decimal | None,
) -> None:
    """Delegate to chat_service (canonical implementation)."""
    from tollms.api.gateway import chat_service as _chat_service

    _chat_service._reconcile_chat_usage(
        db, ctx, provider, model, tokens, breakdown, request_id, org_cap,
    )


def _finalize_usage(
    db: Session, provider, model, history_text: str, result: ChatResult
) -> tuple[UsageTokens, int, CostBreakdown, bool, str | None, bool]:
    """Delegate to chat_service (canonical implementation)."""
    from tollms.api.gateway import chat_service as _chat_service

    return _chat_service._finalize_usage(db, provider, model, history_text, result)


def _adopted_response(db: Session, msg, user_id: uuid.UUID | None) -> ChatResponse:
    """Delegate to chat_service (canonical implementation)."""
    from tollms.api.gateway import chat_service as _chat_service

    return _chat_service._adopted_response(db, msg, user_id)


async def run_chat(
    db: Session,
    data: ChatRequest,
    transport: httpx.AsyncBaseTransport | None = None,
    user_id: uuid.UUID | None = None,
    session_id: str | None = None,
    client_ip: str | None = None,
) -> ChatResponse:
    """Delegate to chat_service (canonical implementation)."""
    from tollms.api.gateway import chat_service as _chat_service

    return await _chat_service.run_chat(db, data, transport, user_id, session_id, client_ip)


# ---------------------------------------------------------------------------
# Tree delegates (PY-02 split 5). Canonical implementations live in
# tollms.api.gateway.tree_service; these same-signature passthroughs keep
# existing import paths (messages, prompts, tests) working.
# ---------------------------------------------------------------------------


def _nearest_user_ancestor(
    db: Session, assistant: Message, user_id: uuid.UUID | None
) -> Message | None:
    """Delegate to tree_service (canonical implementation)."""
    from tollms.api.gateway import tree_service as _tree_service

    return _tree_service._nearest_user_ancestor(db, assistant, user_id)


def _build_chat_adapter(
    db: Session,
    provider: Provider,
    model: AIModel,
    transport: httpx.AsyncBaseTransport | None,
    reasoning_level: str | None,
) -> BaseProviderAdapter:
    """Delegate to tree_service (canonical implementation)."""
    from tollms.api.gateway import tree_service as _tree_service

    return _tree_service._build_chat_adapter(db, provider, model, transport, reasoning_level)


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
    """Delegate to tree_service (canonical implementation)."""
    from tollms.api.gateway import tree_service as _tree_service

    return _tree_service._estimate_and_gate(
        db, api_key, provider, model, history, history_text, user_id, client_ip
    )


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
    """Delegate to tree_service (canonical implementation)."""
    from tollms.api.gateway import tree_service as _tree_service

    return await _tree_service._spawn_sibling_assistant(
        db, conv_id=conv_id, parent_id=parent_id, prompt_msg=prompt_msg,
        provider=provider, model=model, adapter=adapter, api_key_id=api_key_id,
        user_id=user_id, history=history, history_text=history_text,
        request_id=request_id, ctx=ctx, org_cap=org_cap,
        session_factory=session_factory, session_id=session_id,
    )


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
    """Delegate to tree_service (canonical implementation)."""
    from tollms.api.gateway import tree_service as _tree_service

    return await _tree_service.start_child_assistant(
        db, prompt_msg=prompt_msg, parent_id=parent_id, user_id=user_id,
        provider_id=provider_id, model_id=model_id, key_id=key_id,
        reasoning_level=reasoning_level, transport=transport,
        session_factory=session_factory, session_id=session_id, client_ip=client_ip,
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
    """Delegate to tree_service (canonical implementation)."""
    from tollms.api.gateway import tree_service as _tree_service

    return await _tree_service.start_regeneration(
        db, message_id, user_id=user_id, provider_id=provider_id,
        model_id=model_id, key_id=key_id, reasoning_level=reasoning_level,
        transport=transport, session_factory=session_factory,
        session_id=session_id, client_ip=client_ip,
    )


# ---------------------------------------------------------------------------
# Stream-lifecycle delegates (PY-02 split 2). Canonical implementations live in
# tollms.api.gateway.stream_service; these same-signature passthroughs keep
# existing import paths (router, messages, tests) working.
# ---------------------------------------------------------------------------


async def _setup_generation(
    db: Session,
    data: ChatRequest,
    transport: httpx.AsyncBaseTransport | None,
    user_id: uuid.UUID | None,
    client_ip: str | None = None,
) -> "stream_service._Setup":
    """Delegate to stream_service (canonical implementation)."""
    from tollms.api.gateway import stream_service as _stream_service

    return await _stream_service._setup_generation(db, data, transport, user_id, client_ip)


async def start_generation(
    db: Session,
    data: ChatRequest,
    transport: httpx.AsyncBaseTransport | None = None,
    user_id: uuid.UUID | None = None,
    session_factory=None,
    session_id: str | None = None,
    client_ip: str | None = None,
) -> GenerationStarted:
    """Delegate to stream_service (canonical implementation)."""
    from tollms.api.gateway import stream_service as _stream_service

    return await _stream_service.start_generation(
        db, data, transport, user_id, session_factory, session_id, client_ip
    )


async def _drain_to_sse(
    db: Session,
    generation_id: uuid.UUID,
    user_id: uuid.UUID | None,
    is_disconnected: Callable[[], Awaitable[bool]],
    snapshot: bool,
) -> AsyncIterator[str]:
    """Delegate to stream_service (canonical implementation)."""
    from tollms.api.gateway import stream_service as _stream_service

    async for raw in _stream_service._drain_to_sse(
        db, generation_id, user_id, is_disconnected, snapshot
    ):
        yield raw


def _display_names(db, msg) -> tuple[str | None, str | None]:
    """Delegate to stream_service (canonical implementation)."""
    from tollms.api.gateway import stream_service as _stream_service

    return _stream_service._display_names(db, msg)


def _terminal_from_row(db, msg, attachments: list | None = None) -> dict:
    """Delegate to stream_service (canonical implementation)."""
    from tollms.api.gateway import stream_service as _stream_service

    return _stream_service._terminal_from_row(db, msg, attachments)


def _message_attachments(db, message_id, user_id) -> list:
    """Delegate to stream_service (canonical implementation)."""
    from tollms.api.gateway import stream_service as _stream_service

    return _stream_service._message_attachments(db, message_id, user_id)


async def stream_events(
    db: Session,
    generation_id: uuid.UUID,
    user_id: uuid.UUID | None = None,
    is_disconnected: Callable[[], Awaitable[bool]] | None = None,
) -> AsyncIterator[str]:
    """Delegate to stream_service (canonical implementation)."""
    from tollms.api.gateway import stream_service as _stream_service

    async for raw in _stream_service.stream_events(db, generation_id, user_id, is_disconnected):
        yield raw


async def reattach_events(
    db: Session,
    generation_id: uuid.UUID,
    user_id: uuid.UUID | None = None,
    is_disconnected: Callable[[], Awaitable[bool]] | None = None,
) -> AsyncIterator[str]:
    """Delegate to stream_service (canonical implementation)."""
    from tollms.api.gateway import stream_service as _stream_service

    async for raw in _stream_service.reattach_events(db, generation_id, user_id, is_disconnected):
        yield raw


async def _never_disconnected() -> bool:
    """Delegate to stream_service (canonical implementation)."""
    from tollms.api.gateway import stream_service as _stream_service

    return await _stream_service._never_disconnected()


async def cancel_generation(
    db: Session,
    generation_id: uuid.UUID,
    user_id: uuid.UUID | None = None,
) -> GenerationCancelRead:
    """Delegate to stream_service (canonical implementation)."""
    from tollms.api.gateway import stream_service as _stream_service

    return await _stream_service.cancel_generation(db, generation_id, user_id)


def active_generation(
    db: Session,
    conversation_id: uuid.UUID,
    user_id: uuid.UUID | None = None,
) -> ActiveGenerationRead:
    """Delegate to stream_service (canonical implementation)."""
    from tollms.api.gateway import stream_service as _stream_service

    return _stream_service.active_generation(db, conversation_id, user_id)


def generation_status(
    db: Session,
    generation_id: uuid.UUID,
    user_id: uuid.UUID | None = None,
) -> ActiveGenerationRead:
    """Delegate to stream_service (canonical implementation)."""
    from tollms.api.gateway import stream_service as _stream_service

    return _stream_service.generation_status(db, generation_id, user_id)


def generation_by_client_key(
    db: Session,
    client_key: str,
    user_id: uuid.UUID | None = None,
) -> ActiveGenerationRead:
    """Delegate to stream_service (canonical implementation)."""
    from tollms.api.gateway import stream_service as _stream_service

    return _stream_service.generation_by_client_key(db, client_key, user_id)


async def run_stream(
    db: Session,
    data: ChatRequest,
    transport: httpx.AsyncBaseTransport | None = None,
    user_id: uuid.UUID | None = None,
    session_factory=None,
) -> AsyncIterator[str]:
    """Delegate to stream_service (canonical implementation)."""
    from tollms.api.gateway import stream_service as _stream_service

    async for raw in _stream_service.run_stream(db, data, transport, user_id, session_factory):
        yield raw


def _live_generation_row(
    db: Session, conv_id: uuid.UUID, user_id: uuid.UUID | None
) -> Message | None:
    """Delegate to stream_service (canonical implementation)."""
    from tollms.api.gateway import stream_service as _stream_service

    return _stream_service._live_generation_row(db, conv_id, user_id)
