"""In-app non-streaming chat: run_chat + adoption helpers (platform-workspace).

Ownership: platform-workspace owns session/app chat, in-app streaming,
media/attachments, and pickers; the Rust gateway owns public LLM ingress.

Split out of tollms.api.gateway.service (PY-02 split 5: GW-CHAT +
GW-IDEM). run_chat (non-streaming orchestrator: policy gate, provider
call, single-commit persist of user + assistant rows) and its adoption
helpers (_adopted_response, _guardrail_post, _promptlog_capture,
_reconcile_chat_usage, _finalize_usage) are byte-identical moves —
service.py keeps thin same-signature delegates so existing import paths
(router, messages, prompts, tests) keep working.

Idempotency primitives (_client_fingerprint, _require_same_fingerprint,
_cross_key_clash, _audit_live_route) stay canonical in _shared: the stream
setup path (stream_service) uses the same helpers, so sharing keeps a
single definition (never duplicated).
"""

import logging
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import httpx
from sqlalchemy.orm import Session

from tollms.api.attachments import service as attachment_service
from tollms.api.attachments.schemas import AttachmentRead
from tollms.api.conversations import compaction as compaction_service
from tollms.api.conversations.schemas import ConversationCreate
from tollms.api.conversations.service import (
    add_message,
    create_conversation,
    find_assistant_by_client_key,
    get_conversation,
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
    _release_chat_reservation,
    _require_chat_key,
    _require_same_fingerprint,
    _resolve,
    _transcriber,
    caching_for_model,
    find_for_model,
    media_cost_estimate,
    media_options,
    org_attribution,
)
from tollms.api.gateway.schemas import ChatRequest, ChatResponse
from tollms.core.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    TooManyRequestsError,
    ValidationError,
    classify_provider_failure,
)
from tollms.models.message import MessageStatus, Role, TERMINAL_STATUSES
from tollms.models.provider import Provider
from tollms.models.registered_model import AIModel
from tollms.services.api_keys import keys as key_engine
from tollms.services.clients import provider_runtime as provider_runtime_client
from tollms.services.clients import workspace as workspace_client
from tollms.services.adapters.base import ChatMessage, ChatResult
from tollms.services import accounting as accounting_service
from tollms.services.gateway.costing import CostBreakdown, UsageTokens, finalize
from tollms.services.adapters.factory import adapter_context, build_adapter
from tollms.services.adapters.unified import UnifiedRequest
from tollms.services.generation.runs import make_generation_run
from tollms.services.observability.events import emit, incr_counter
from tollms.services.provider_credentials import decrypted_credentials, request_revalidation
from tollms.services.tokens import estimate_tokens


logger = logging.getLogger(__name__)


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
    """Guardrail post hook: audit-first, never raises, never touches Valkey
    usage counters. Returns the worst action; non-streaming callers withhold
    delivery when it is blocked (buffer_then_inspect only)."""
    try:
        # SEAM: workspace guardrail-eval (POST /internal/v1/guardrail-eval,
        # stage=post); same-process fallback is record_post_sync verbatim.
        return workspace_client.guardrail_post(
            db, text=text or "", user_id=user_id,
            org_id=org_attribution(db, provider, user_id),
            provider_id=provider.id, model_id=model.id, api_key_id=api_key_id,
            source="internal", endpoint="chat", request_id=request_id,
            generation_id=generation_id, allow_block=allow_block,
            action_text=action_text)
    except Exception:
        logger.warning("guardrail post hook failed", exc_info=True)
        return "allowed"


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
    """Prompt-log hook: immutable ledger write, fail-open always. Never raises,
    never touches Valkey usage counters, never logs content.

    Provenance resolves server-side from the ApiKey row (``key_provenance``
    stays None): a personal provider + org key logs to the key's org, and a
    provider-org-A + key-org-B mismatch attributes B — never the provider's
    org. Same rule as the streaming driver (generation.py passes None too).
    """
    try:
        from tollms.services.observability.spans import new_span, resolve_trace_id

        span = new_span(resolve_trace_id(conversation_id, generation_id, request_id))
        # SEAM: workspace prompt-log-append (POST /internal/v1/prompt-log-append,
        # adopt on (request_id, generation_id)); same-process runs the seam
        # in-process (committed by the seam, fail-open); the verbatim
        # synchronous capture is the only path (no in-memory queue).
        workspace_client.enqueue_promptlog(
            db, input_text=input_text, output_text=output_text, user_id=user_id,
            org_id=org_id, api_key_id=getattr(api_key, "id", None),
            key_provenance=None,
            provider_id=getattr(provider, "id", None),
            model_id=getattr(model, "id", None),
            conversation_id=conversation_id, endpoint="chat", source="internal",
            request_id=request_id, generation_id=generation_id, status=status,
            trace_id=span.trace_id,
            tokens=tokens, latency_ms=latency_ms, error_code=error_code,
            estimated=estimated, full_tokens=full_tokens,
            cost=({"input": cost.input_cost, "output": cost.output_cost,
                   "total": cost.total_cost} if (cost is not None and priced) else None),
            currency="USD" if (cost is not None and priced) else None,
            pricing_version=pricing_version if priced else None,
            finish_reason=finish_reason,
            status_message=status_message,
            allow_store=True)
    except Exception:
        logger.warning("promptlog hook failed (fail-open)", exc_info=True)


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
    """Legacy helper delegating to canonical accounting.finalize (success)."""
    del org_cap
    if ctx is None or request_id is None:
        return
    accounting_service.finalize(
        db,
        request_id=request_id,
        source="internal_chat",
        status="success",
        user_id=getattr(ctx, "user_id", None),
        organization_id=getattr(ctx, "org_id", None),
        api_key_id=getattr(ctx, "key_id", None),
        provider_id=provider.id,
        model_id=model.id,
        total_tokens=tokens.prompt + tokens.completion,
        prompt_tokens=tokens.prompt,
        completion_tokens=tokens.completion,
        cache_read_tokens=tokens.cache_read,
        cache_write_tokens=tokens.cache_write,
        reasoning_tokens=tokens.reasoning,
        input_cost=breakdown.input_cost,
        output_cost=breakdown.output_cost,
        total_cost=breakdown.total_cost,
        cache_read_cost=breakdown.cache_read_cost,
        cache_write_cost=breakdown.cache_write_cost,
        reasoning_cost=breakdown.reasoning_cost,
        usage_estimated=False,
        projection="none",
    )


def _finalize_usage(
    db: Session, provider, model, history_text: str, result: ChatResult
) -> tuple[UsageTokens, int, CostBreakdown, bool, str | None, bool]:
    """Deprecated shim over costing.finalize (kept for existing importers).

    New code calls finalize() directly; delegation is byte-identical.
    """
    # SEAM: workspace model-entry (POST /internal/v1/model-entry).
    repo = find_for_model(db, provider.provider_type.value, model.model_id)
    return finalize(history_text, result, model, repo)


def _adopted_response(db: Session, msg, user_id: uuid.UUID | None) -> ChatResponse:
    """Rebuild a chat response from a terminal assistant row (idempotent
    retry of a completed/failed send). Read-only: no new rows or usage."""
    from tollms.api.attachments.schemas import AttachmentRead as _AttachmentRead

    grouped = attachment_service.attachments_for_messages(db, [msg.id], user_id)
    attachments = [_AttachmentRead.model_validate(row) for row in grouped.get(msg.id, [])]
    return ChatResponse(
        conversation_id=msg.conversation_id, message_id=msg.id, content=msg.content or "",
        prompt_tokens=msg.prompt_tokens or 0, completion_tokens=msg.completion_tokens or 0,
        total_tokens=msg.total_tokens or ((msg.prompt_tokens or 0) + (msg.completion_tokens or 0)),
        cache_read_tokens=msg.cache_read_tokens or 0,
        cache_write_tokens=msg.cache_write_tokens or 0,
        reasoning_tokens=msg.reasoning_tokens or 0,
        input_cost=msg.input_cost or 0, output_cost=msg.output_cost or 0,
        total_cost=msg.total_cost or 0,
        cache_read_cost=msg.cache_read_cost or 0,
        cache_write_cost=msg.cache_write_cost or 0,
        reasoning_cost=msg.reasoning_cost or 0,
        usage_estimated=bool(msg.usage_estimated), latency_ms=msg.latency_ms or 0.0,
        attachments=attachments,
    )


async def run_chat(
    db: Session,
    data: ChatRequest,
    transport: httpx.AsyncBaseTransport | None = None,
    user_id: uuid.UUID | None = None,
    session_id: str | None = None,
    client_ip: str | None = None,
) -> ChatResponse:
    """Non-streaming chat. Persists user + assistant messages, usage, cost."""
    api_key = _require_chat_key(db, data.key_id, user_id)
    provider, model = _resolve(db, data.provider_id, data.model_id, user_id)
    _enforce_key_model(db, api_key, model.id)
    api_key_id = api_key.id if api_key is not None else None
    fingerprint = _client_fingerprint(data)
    if data.client_key:
        # Idempotent retry (header or body key): same key + same body adopts
        # the terminal row — no new rows, no provider I/O, no reservation.
        # Same key + different body 409s; same key under another key 409s.
        prior = find_assistant_by_client_key(db, user_id, data.client_key, api_key_id=api_key_id)
        if prior is None:
            _cross_key_clash(db, user_id, data)
        elif prior.status in TERMINAL_STATUSES:
            _require_same_fingerprint(prior, fingerprint, data.client_key)
            db.refresh(prior)
            logger.info(
                "gateway chat adopted by client_key: %s status=%s",
                prior.id, prior.status.value,
            )
            return _adopted_response(db, prior, user_id)
    start = time.monotonic()
    started_at = datetime.now(timezone.utc)
    # Pre-flight reservation id: the client idempotency key when present
    # (same-key retries/adoption stay idempotent); otherwise a fresh id per
    # request/generation. Never reuse a conversation id — its settled ledger
    # row would conflict on a second send in the same conversation.
    request_id = data.client_key or uuid.uuid4().hex
    _audit_live_route(
        db, api_key_id=api_key_id, user_id=user_id,
        provider_id=provider.id, model_id=model.id, request_id=request_id,
    )
    ctx: key_engine.KeyContext | None = None
    org_cap: Decimal | None = None
    accounting_recorded = False
    try:
        # Offline/test hook builds the local adapter; production rides the
        # canonical provider-runtime client over HTTP with a broker ref.
        offline = provider_runtime_client.offline()
        credentials = decrypted_credentials(provider) if offline else None
        if offline:
            adapter = build_adapter(provider, model, credentials, transport)
            adapter.reasoning_level = _adapter_reasoning_level(provider, model, data.reasoning_level)
            adapter.image_output = bool(model.supports_image_generation)
            adapter.max_output_tokens = model.max_output_tokens
            call_context = adapter
        else:
            adapter = None
            call_context = adapter_context(provider, model, model.primary_endpoint or "chat_completions")
            call_context.reasoning_level = _adapter_reasoning_level(provider, model, data.reasoning_level)
            call_context.image_output = bool(model.supports_image_generation)
            call_context.max_output_tokens = model.max_output_tokens
        transcriber = _transcriber(
            provider, credentials, adapter_factory=build_adapter, transport=transport,
        )
        rows = attachment_service.get_many(db, data.attachment_ids, user_id)
        texts, media = await _assemble_attachments(
            db, rows=rows, model=model, adapter=call_context,
            transcriber=transcriber, transport=transport, strict=True,
        )
        content = "\n\n".join([data.message, *texts]) if (data.message or texts) else ""
        # Summary-aware context: the latest summary substitutes covered history;
        # at >=80% of the model's window this compacts inline (once) first.
        ensured = await compaction_service.ensure_budget(
            db, conv_id=data.conversation_id, user_id=user_id,
            provider=provider, model=model, adapter=call_context,
            system=data.system,
            pending=ChatMessage(role="user", content=content, media=media),
        )
        history, history_text = ensured.history, ensured.history_text
        if ensured.compaction is not None:
            logger.info(
                "gateway chat auto-compacted: conv=%s summary=%s",
                data.conversation_id, ensured.compaction.summary_message_id,
            )
        if _is_media_model(model):
            media_est = media_cost_estimate(
                db, provider, model, model.primary_endpoint, media_options(model.primary_endpoint)
            )
            est_tokens, est_cost = estimate_tokens(history_text), media_est.estimated_cost
        else:
            est_tokens, est_cost = _chat_estimate(
                db, provider, model, history_text,
                compaction_service.media_reserve_for_messages(history),
            )
        # Policy gate BEFORE any row creation or provider I/O (raises on deny).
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
                db,
                ConversationCreate(
                    title=title, provider_id=provider.id, model_id=model.id
                ),
                user_id,
            )
            conv_id = conv.id
        else:
            conv = get_conversation(db, data.conversation_id, user_id)
            conv_id = conv.id
        prompt_cache = caching_for_model(db, provider, model, conv_id)
        call_context.prompt_cache = prompt_cache
        logger.info(
            "gateway chat: provider=%s model=%s conv=%s attachments=%d media=%d",
            provider.provider_type, model.model_id, conv_id, len(rows), len(media),
        )
        # SEAM: provider execution runs through the canonical provider-runtime
        # client; offline/test transport uses the injected local adapter hook.
        metadata = provider_runtime_client.model_metadata(model)
        cache_payload = provider_runtime_client.caching_payload(prompt_cache)
        unified = UnifiedRequest(
            endpoint=model.primary_endpoint or "chat_completions",
            model_identifier=f"{provider.provider_type.value.lower()}/{model.model_id}",
            messages=list(history),
            reasoning_level=getattr(call_context, "reasoning_level", None),
            provider_type=provider.provider_type.value,
            model_metadata=metadata,
            prompt_cache=cache_payload,
        )
        result = await provider_runtime_client.chat(
            adapter, history,
            provider_key=str(provider.id),
            request_id=request_id,
            unified=unified,
            provider_id=provider.id,
            provider_type=provider.provider_type.value,
            model_metadata=metadata,
            prompt_cache=cache_payload,
            offline_adapter_factory=(
                lambda pt, ep, mid, creds, t=None: build_adapter(provider, model, creds, t)
            ) if offline else None,
            offline_credentials=(lambda: credentials) if offline else None,
        )
        latency_ms = (time.monotonic() - start) * 1000
        # SEAM: workspace model-entry (POST /internal/v1/model-entry).
        repo = find_for_model(db, provider.provider_type.value, model.model_id)
        tokens, total, breakdown, estimated, price_pin, priced = finalize(
            "".join(m.content for m in history), result, model, repo
        )
        usage = (tokens.prompt, tokens.completion, total)
        cost = breakdown.legacy_triplet()
        extra_usage = (tokens.cache_read, tokens.cache_write, tokens.reasoning)
        extra_cost = (breakdown.cache_read_cost, breakdown.cache_write_cost, breakdown.reasoning_cost)
        # Post-provider persistence: the provider call above is complete, so
        # staging the remaining rows needs no external hold. Both message rows
        # stage via add_message(commit=False) and join ONE commit below with
        # the attachment links, guardrail withhold edit, run row, touch stamp
        # and request-log row (crash before it leaves no half-persisted
        # completion; crash after it is fully durable). `persist_inline_images`
        # runs post-commit (attachments cell owns its commits; failures skip
        # images only).
        user_msg = add_message(db, conv_id, Role.USER, data.message, provider_id=provider.id, model_id=model.id,
                    user_id=user_id, session_id=session_id, api_key_id=api_key_id, commit=False)
        for row in rows:
            attachment_service.link_to_message(db, row, conv_id, user_msg.id, commit=False)
        assistant = add_message(
            db, conv_id, Role.ASSISTANT, result.text,
            provider_id=provider.id, model_id=model.id, usage=usage, cost=cost,
            extra_usage=extra_usage, extra_cost=extra_cost, latency_ms=latency_ms,
            status=MessageStatus.COMPLETED, started_at=started_at,
            completed_at=datetime.now(timezone.utc),
            user_id=user_id, session_id=session_id, usage_estimated=estimated,
            api_key_id=api_key_id, client_key=data.client_key, commit=False,
        )
        if data.client_key:
            assistant.metadata_ = {
                **(assistant.metadata_ or {}), "client_fingerprint": fingerprint
            }
        # Guardrail post: audit-first; a blocked buffer_then_inspect verdict
        # withholds the text (usage/cost rows stand — the provider billed).
        # The edit folds into the single commit below (no separate commit).
        guard_action = _guardrail_post(
            db, text=result.text, user_id=user_id, provider=provider,
            model=model, api_key_id=api_key_id, generation_id=assistant.id,
            request_id=request_id, allow_block=True,
            action_text=result.text,
        )
        content = "[withheld by guardrail policy]" if guard_action == "blocked" else result.text
        if guard_action == "blocked" and assistant.content != content:
            assistant.content = content
        db.add(
            make_generation_run(
                message_id=assistant.id,
                user_id=user_id,
                api_key_id=api_key_id,
                provider_id=provider.id,
                model_id=model.id,
                content=content,
                status=MessageStatus.COMPLETED.value,
                is_active=True,
                prompt_tokens=tokens.prompt,
                completion_tokens=tokens.completion,
                total_tokens=tokens.prompt + tokens.completion,
                total_cost=cost[2],
                latency_ms=latency_ms,
            )
        )
        # Inline touch: `touch()` owns a commit in the conversations cell, so
        # stage the stamp here and let the single commit below persist it.
        conv.updated_at = datetime.now(timezone.utc)
        # Canonical accounting finalize (ledger + projection + outbox same tx).
        accounting_service.finalize(
            db,
            request_id=request_id,
            source="internal_chat",
            status="success",
            user_id=user_id,
            organization_id=org_attribution(db, provider, user_id),
            api_key_id=api_key_id,
            provider_id=provider.id,
            model_id=model.id,
            conversation_id=conv_id,
            message_id=assistant.id,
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
            pricing_version=price_pin if priced else None,
            latency_ms=latency_ms,
            request_started_at=started_at,
            request_completed_at=datetime.now(timezone.utc),
            provider_label=provider.provider_type.value.lower(),
            model_label=model.model_id,
            is_streaming=False,
            projection="request_logs",
        )
        accounting_recorded = True
        db.commit()
        image_rows = attachment_service.persist_inline_images(
            db,
            images=getattr(result, "images", []),
            conversation_id=conv_id,
            message_id=assistant.id,
            user_id=user_id,
            model_label=model.model_id,
        )
        attachments = [AttachmentRead.model_validate(row) for row in image_rows]
        # Guardrail rule: the post verdict above already withheld delivery
        # (buffer_then_inspect), so the ledger stores the same marker — never
        # the blocked text. Streaming paths instead capture delivered bytes.
        await _promptlog_capture(
            db, input_text=history_text, output_text=content, user_id=user_id,
            org_id=org_attribution(db, provider, user_id), api_key=api_key,
            provider=provider, model=model, conversation_id=conv_id,
            request_id=request_id, generation_id=assistant.id, status="completed",
            tokens={"prompt": tokens.prompt, "completion": tokens.completion},
            latency_ms=latency_ms, estimated=estimated,
            full_tokens={"total": total, "cache_read": tokens.cache_read,
                         "cache_write": tokens.cache_write, "reasoning": tokens.reasoning},
            cost=breakdown, priced=priced, pricing_version=price_pin,
            finish_reason=result.finish_reason)
        logger.info(
            "gateway chat done: conv=%s tokens=%s/%s cost=%s latency=%.0fms",
            conv_id, usage[0], usage[1], cost[2], latency_ms,
        )
        incr_counter("gateway.request", {"plane": "ui", "status": "success"})
        return ChatResponse(
            conversation_id=conv_id, message_id=assistant.id, content=content,
            prompt_tokens=usage[0], completion_tokens=usage[1], total_tokens=usage[2],
            cache_read_tokens=tokens.cache_read, cache_write_tokens=tokens.cache_write,
            reasoning_tokens=tokens.reasoning,
            input_cost=cost[0], output_cost=cost[1], total_cost=cost[2],
            cache_read_cost=breakdown.cache_read_cost, cache_write_cost=breakdown.cache_write_cost,
            reasoning_cost=breakdown.reasoning_cost,
            usage_estimated=estimated, latency_ms=latency_ms,
            attachments=attachments,
        )
    except ConflictError:
        # Sibling-version race lost after the gate: refund, keep the 409.
        _release_chat_reservation(ctx, provider, model, request_id, org_cap, db=db)
        raise
    except (NotFoundError, ValidationError, ForbiddenError, TooManyRequestsError):
        raise
    except Exception as e:
        logger.exception("gateway chat failed")
        incr_counter("gateway.request", {"plane": "ui", "status": "failed"})
        classified = classify_provider_failure(e)
        # Prompt-log failure record: input captured when the policy allows
        # (output empty, outcome marked failed). Never breaks propagation.
        await _promptlog_capture(
            db, input_text=locals().get("history_text") or data.message or "",
            output_text="", user_id=user_id,
            org_id=locals().get("failed_org_id"),
            api_key=locals().get("api_key"),
            provider=locals().get("provider"), model=locals().get("model"),
            conversation_id=locals().get("conv_id"),
            request_id=request_id, generation_id=None, status="failed",
            latency_ms=(time.monotonic() - start) * 1000,
            error_code=classified.code.value, status_message=str(e))
        # Durable failure record through canonical accounting (ledger + projection).
        if not accounting_recorded:
            accounting_service.finalize(
                db,
                request_id=request_id,
                source="internal_chat",
                status="failed",
                user_id=user_id,
                organization_id=org_attribution(db, provider, user_id),
                api_key_id=api_key_id,
                provider_id=getattr(provider, "id", None),
                model_id=getattr(model, "id", None),
                conversation_id=locals().get("conv_id"),
                endpoint="chat",
                error_code=classified.code.value,
                latency_ms=(time.monotonic() - start) * 1000,
                request_started_at=started_at,
                request_completed_at=datetime.now(timezone.utc),
                provider_label=provider.provider_type.value.lower(),
                model_label=model.model_id,
                is_streaming=False,
                projection="request_logs",
            )
        emit(
            "gateway.provider_error",
            code=classified.code.value,
            endpoint="chat",
            plane="ui",
        )
        incr_counter("gateway.provider_error", {"code": classified.code.value})
        # Failure-triggered revalidation: only INVALID_CREDENTIALS / TIMEOUT /
        # MODEL_UNAVAILABLE actually probe (throttled per provider). Never raises.
        try:
            await request_revalidation(db, provider.id, classified.code)
        except Exception:
            logger.warning("provider revalidation failed", exc_info=True)
        raise classified from e
