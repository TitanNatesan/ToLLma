"""In-app gateway shared helpers: key policy, media intent, adapters, estimates.

Ownership: platform-workspace owns session/app chat, in-app streaming,
media/attachments, and pickers; the Rust gateway owns public LLM ingress.

Split out of tollms.api.gateway.service (full-remediation import-boundary
fix): stream_service and service both import from here. This module depends
only on models, core and services — never on service/stream_service — so
the import direction stays acyclic.
"""

import base64
import logging
import re
import uuid
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.api.attachments import service as attachment_service
from tollms.api.conversations.service import (
    client_fingerprint as _stored_client_fingerprint,
    find_assistant_by_client_key,
    set_message_metadata,
)
from tollms.api.gateway.schemas import ChatRequest
from tollms.core.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ProviderError,
    ValidationError,
)
from tollms.models.api_key import ApiKey
from tollms.models.message import Role
from tollms.models.provider import Provider, ProviderType
from tollms.models.registered_model import AIModel
from tollms.services.api_keys import keys as key_engine
from tollms.services.cache.manager import cache_get_sync, cache_set_sync
from tollms.services.clients import provider_runtime as provider_runtime_client
from tollms.services.clients import workspace as workspace_client
from tollms.services.cost_estimator import (
    CostEstimate,
    actual_image_cost,
    estimate_image_cost,
    estimate_video_cost,
    media_rate_card,
    video_resolution,
)
from tollms.services.gateway import attachments as attachment_engine
from tollms.services.adapters import caching as caching_engine
from tollms.services.gateway import key_policy
from tollms.services.adapters.base import (
    BaseProviderAdapter,
    ChatMessage,
    MediaPart,
    StreamChunk,
)
from tollms.services.adapters.unified import UnifiedRequest
from tollms.services.gateway.costing import UsageTokens, calculate, prices_for_model
from tollms.api.models.service import get_model
from tollms.services.provider_credentials import get_provider
from tollms.services.tokens import estimate_tokens

logger = logging.getLogger(__name__)

# Canonical workspace seam binding (gateway -> workspace model-entry).
# service.py re-exports this name to keep the long-standing test patch
# surface stable — patch _shared.find_for_model (all call sites route here).
find_for_model = workspace_client.find_model_entry


# Non-chat models still run through the conversation pipeline: the media
# adapter below streams progress as text deltas and stores the result as a
# conversation attachment, so images/videos get persistence, cancellation,
# regeneration and history for free.
MEDIA_ENDPOINTS = ("images/generations", "video/generations")


# Request defaults per media endpoint. Kept beside the adapter so the cost
# estimate and the provider call always describe the same generation.
IMAGE_DEFAULT_OPTIONS: dict = {"size": "1024x1024", "quality": "low"}
VIDEO_DEFAULT_OPTIONS: dict = {"size": "1280x720", "seconds": "4"}


# Upper bound for parsed image counts ("99 variations" clamps here).
IMAGE_MAX_COUNT = 10


# Provider families whose chat wire shape accepts thinkingConfig. The adapter
# still skips it when image_output is set (image models reject it); models
# without supports_reasoning stay off entirely (they 400 on the field).
_THINKING_CONFIG_TYPES = frozenset({ProviderType.GEMINI, ProviderType.VERTEX_AI})


_COUNT_RE = re.compile(r"(\d{1,2})\s*(?:variations?|versions?|images?|pictures?|copies|options?)\b")


def _parse_image_intent(text: str) -> tuple[int, str]:
    """(count, count_source) from free-form prompt text.

    No LLM call: "<n> variations"-style phrases fix the output count (the
    generation loop runs once per image; no `n` param is sent). Size, aspect,
    quality and all other technical properties stay in the prompt prose for
    the model to interpret — the backend never invents them.
    """
    lowered = (text or "").lower()
    count, count_source = 1, "default"
    match = _COUNT_RE.search(lowered)
    if match:
        count = max(1, min(int(match.group(1)), IMAGE_MAX_COUNT))
        count_source = "explicit"
    return count, count_source


def _parse_video_intent(text: str) -> tuple[str, str]:
    """(seconds, seconds_source) from free-form prompt text.

    No LLM call: an explicit "<n> second(s)" wins, clamped to a sane range;
    otherwise the model default applies. Unknown prose is left untouched.
    """
    lowered = (text or "").lower()
    seconds, seconds_source = VIDEO_DEFAULT_OPTIONS["seconds"], "default"
    match = re.search(r"(\d{1,2})\s*-?\s*seconds?", lowered)
    if match:
        seconds = str(max(1, min(int(match.group(1)), 60)))
        seconds_source = "explicit"
    return seconds, seconds_source


def _resolve_image_reference(messages, grouped, user_id, conv_id):
    """Most recent prior assistant-message image attachment in this conversation.

    Returns (row, reference_message_id, prior_prompt_excerpt) or None.
    Rows failing ownership (wrong user / wrong conversation) are skipped, never
    raised: a forged reference falls back to plain generation, never a 500.
    """
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if getattr(message.role, "value", message.role) != Role.ASSISTANT.value:
            continue
        candidates = [
            row
            for row in grouped.get(message.id, [])
            if row.kind == "image"
            and (user_id is None or row.user_id == user_id)
            and row.conversation_id == conv_id
        ]
        if not candidates:
            continue
        prior_prompt = next(
            (
                messages[j].content
                for j in range(index - 1, -1, -1)
                if getattr(messages[j].role, "value", messages[j].role) == Role.USER.value
            ),
            "",
        )
        return candidates[-1], message.id, (prior_prompt or "")[:120]
    return None


def _select_media_operation(*, supports_edit: bool, has_reference: bool, prior_excerpt: str, prompt: str):
    """(operation, final_prompt, note) for an image turn.

    Edit only when a reference exists AND the provider speaks /images/edits;
    otherwise generate, augmenting with the prior subject line when one exists.
    """
    if has_reference and supports_edit:
        return "edit", prompt, None
    if has_reference and prior_excerpt:
        return "generate", f"Same subject as: {prior_excerpt}. {prompt}", "edit_unsupported"
    if has_reference:
        return "generate", prompt, "edit_unsupported"
    return "generate", prompt, None


def _is_media_model(model) -> bool:
    return (getattr(model, "primary_endpoint", None) or "") in MEDIA_ENDPOINTS


def media_options(endpoint: str) -> dict:
    """Default request options for a media endpoint (single source of truth)."""
    return dict(IMAGE_DEFAULT_OPTIONS if endpoint == "images/generations" else VIDEO_DEFAULT_OPTIONS)


_UNSET = object()

# Memo slot on Session.info: the first repository resolution in a request is
# reused by estimate/cache/finalize with zero round-trips. Per-session state
# (never shared across requests); expire_on_commit=False keeps the memoized
# identity-map object usable after intermediate commits.
_REPO_INFO_KEY = "tollms.gateway.repo_entry"


def _repo_for(db: Session, provider_type: str, model_label: str, repo=_UNSET):
    """One repository resolution per session, shared by estimate/cache/finalize.

    The first call resolves via the module-global find_for_model (existing
    patch surface keeps working) and memos the entry on Session.info; later
    calls with the same (provider_type, model_label) reuse it with no I/O.
    An explicit repo (including None for a known miss) overrides and refreshes
    the memo. Sessions without a real info dict (e.g. Mock dbs in tests) skip
    the memo and resolve directly.
    """
    box = None
    try:
        info = getattr(db, "info", None)
        if isinstance(info, dict):
            slot = info.setdefault(_REPO_INFO_KEY, {})
            box = slot if isinstance(slot, dict) else None
    except Exception:
        box = None
    if repo is _UNSET:
        tag = (provider_type, model_label)
        if box is not None and tag in box:
            return box[tag]
        repo = find_for_model(db, provider_type, model_label)
    if box is not None:
        try:
            box[(provider_type, model_label)] = repo
        except Exception:
            pass
    return repo


def media_cost_estimate(db: Session, provider, model, endpoint: str, options: dict) -> CostEstimate:
    """Estimated cost for one media generation, honouring the media rate card.

    Reservation-only pre-flight figure (never persisted as billed); the media
    adapter upgrades it to actual provider usage when the endpoint reports it.
    """
    # SEAM: workspace model-entry (POST /internal/v1/model-entry).
    repo = _repo_for(db, provider.provider_type.value, model.model_id)
    card = media_rate_card(model, repo)
    if endpoint == "images/generations":
        return estimate_image_cost(
            model_id=model.model_id,
            quality=options.get("quality"),
            size=options.get("size"),
            count=int(options.get("n", 1) or 1),
            low=card.image_low,
            medium=card.image_medium,
            high=card.image_high,
        )
    return estimate_video_cost(
        model_id=model.model_id,
        seconds=options.get("seconds"),
        size=options.get("size"),
        price_per_second=card.video_per_second,
    )


def caching_for_model(db: Session, provider, model, conversation_id=None, repo=_UNSET) -> caching_engine.CachingPlan:
    """Provider-aware prompt-cache plan for a freshly built adapter.

    Unsupported models get a disabled plan, so the request body is unchanged.
    OpenAI keys are stable per (provider, model) — conversation_id is accepted
    for caller compat but never enters the key. Pass the setup-resolved repo
    to skip re-resolution (memoized per session either way).
    """
    if _is_media_model(model):
        return caching_engine.plan(provider.provider_type.value, supported=False)
    # SEAM: workspace model-entry (POST /internal/v1/model-entry).
    repo = _repo_for(db, provider.provider_type.value, model.model_id, repo)
    return caching_engine.plan(
        provider.provider_type.value,
        supported=caching_engine.supports_prompt_caching(model, repo),
        conversation_id=str(conversation_id) if conversation_id else None,
        model_id=model.model_id,
        provider_id=getattr(provider, "id", None),
        model_row_id=getattr(model, "id", None),
    )


class _MediaGenerationAdapter(BaseProviderAdapter):
    """Chat-adapter facade over a media endpoint (images/videos).

    The generation runner only calls `chat_stream`, so this adapter produces
    the same StreamChunk contract while emitting human-readable progress and
    linking the finished media to the assistant message. The facade itself is
    a local orchestrator; every provider call rides provider-runtime client.
    """

    local_orchestrator = True

    def __init__(
        self,
        *,
        model,
        adapter: BaseProviderAdapter,
        endpoint: str,
        conversation_id: uuid.UUID,
        message_id: uuid.UUID,
        user_id: uuid.UUID | None,
        prompt: str,
        provider_type: str,
        reference_attachment_id: uuid.UUID | None = None,
        reference_bytes: bytes | None = None,
        operation: str = "generate",
        count: int = 1,
        lineage: dict | None = None,
        options: dict | None = None,
        cost_estimate: CostEstimate | None = None,
        session_factory=None,
        provider=None,
        offline_adapter_factory=None,
        offline_credentials=None,
    ) -> None:
        super().__init__(credentials={}, model_id=model.model_id)
        self.model = model
        self.adapter = adapter
        self.media_endpoint = endpoint
        self.provider_type = provider_type
        self.conversation_id = conversation_id
        self.message_id = message_id
        self.user_id = user_id
        self.prompt = prompt
        self.reference_attachment_id = reference_attachment_id
        self.reference_bytes = reference_bytes
        self.operation = operation
        self.count = max(1, int(count or 1))
        self.lineage = dict(lineage or {})
        self.options = options if options is not None else media_options(endpoint)
        self.cost_estimate = cost_estimate
        if session_factory is None:
            from tollms.db.session import SessionLocal

            session_factory = SessionLocal
        self.session_factory = session_factory
        self.provider = provider
        self.provider_id = getattr(provider, "id", None)
        self.offline_adapter_factory = offline_adapter_factory
        self.offline_credentials = offline_credentials
        self.media_usage: dict = {}
        self.reasoning_level = None
        # Final cost used by the generation runner: actual provider usage when
        # the endpoint reports it, otherwise the rate-card estimate. Stays None
        # until the provider call succeeds, so cancelled/failed runs bill zero.
        self.final_cost: CostEstimate | None = None

    def _actual_cost(self, kind: str) -> CostEstimate | None:
        if kind != "image":
            return None
        usage = self.media_usage or getattr(self.adapter, "last_media_usage", None)
        if not isinstance(usage, dict):
            return None
        details = usage.get("input_tokens_details") or {}
        cost = actual_image_cost(
            model_id=self.model.model_id,
            input_tokens=usage.get("input_tokens"),
            output_tokens=usage.get("output_tokens"),
            text_input_tokens=details.get("text_tokens"),
            image_input_tokens=details.get("image_tokens"),
        )
        # Count loops as sequential one-image calls: usage covers one call.
        if cost is not None and self.count > 1:
            cost = replace(
                cost,
                estimated_cost=cost.estimated_cost * self.count,
                basis={**cost.basis, "count": self.count},
            )
        return cost

    async def chat_stream(self, messages) -> AsyncIterator[StreamChunk]:
        kind = "image" if self.media_endpoint == "images/generations" else "video"
        options = dict(self.options)
        endpoint = self.media_endpoint
        if kind == "image":
            # The endpoint records what actually happened: edits only when the
            # reference bytes made it here, otherwise plain generations.
            if self.operation == "edit" and self.reference_bytes is not None:
                endpoint = "images/edits"
                options["image_bytes"] = self.reference_bytes
        elif self.reference_attachment_id is not None:
            db = self.session_factory()
            try:
                reference, content = attachment_service.read_content(
                    db, self.reference_attachment_id, self.user_id
                )
            finally:
                db.close()
            options.update(
                image=content,
                image_filename=reference.filename,
                image_mime=reference.mime_type,
            )
        operation = "edit" if endpoint == "images/edits" else "generate"
        logger.info(
            "media generation: kind=%s operation=%s size=%s count=%d ref=%s",
            kind, operation, options.get("size"), self.count, self.reference_attachment_id,
        )
        yield StreamChunk(delta=f"Generating {kind}…\n")
        try:
            payloads = []
            for index in range(self.count):
                # Per-image progress so the UI can show one preview with a
                # "×N" badge instead of N stacked loaders. Only emitted for
                # multi-image runs; single generations keep the plain label.
                if kind == "image" and self.count > 1:
                    yield StreamChunk(delta=f"Generating image ({index + 1} of {self.count})…\n")
                unified = UnifiedRequest(
                    endpoint=(
                        "image_edits" if endpoint == "images/edits"
                        else ("videos" if kind == "video" else "images")
                    ),
                    model_identifier=f"{self.provider_type.lower()}/{self.model.model_id}",
                    prompt=self.prompt,
                    media_options=dict(options),
                    provider_type=self.provider_type,
                    model_metadata=provider_runtime_client.model_metadata(self.model),
                )
                payloads.append(
                    # SEAM: provider-runtime media invoke via the canonical client.
                    await provider_runtime_client.call_endpoint(
                        self.adapter, endpoint,
                        provider_key=str(self.provider_id) if self.provider_id else None,
                        request_id=uuid.uuid4().hex,
                        unified=unified,
                        provider_id=self.provider_id,
                        provider_type=self.provider_type,
                        model_metadata=provider_runtime_client.model_metadata(self.model),
                        offline_adapter_factory=self.offline_adapter_factory,
                        offline_credentials=self.offline_credentials,
                        media_usage_out=self.media_usage,
                    )
                )
        except Exception as exc:
            yield StreamChunk(delta=f"\nGeneration failed: {exc}")
            raise
        yield StreamChunk(delta="Uploading…\n")
        cost = self._actual_cost(kind) or self.cost_estimate
        self.final_cost = cost
        db = self.session_factory()
        try:
            filenames: list[str] = []
            for payload in payloads:
                filename = f"{self.model.model_id}-{uuid.uuid4().hex[:8]}.{'png' if kind == 'image' else 'mp4'}"
                attachment = attachment_service.upload_attachment(
                    db,
                    user_id=self.user_id,
                    filename=filename,
                    content_type="image/png" if kind == "image" else "video/mp4",
                    data=payload,
                )
                attachment_service.link_to_message(db, attachment, self.conversation_id, self.message_id)
                filenames.append(filename)
            metadata: dict = {
                "generation_type": kind,
                "generation_operation": operation,
                "status": "completed",
                "model": self.model.model_id,
                "provider": self.provider_type.lower(),
                "size": options.get("size"),
                "filename": filenames[0],
                **self.lineage,
            }
            if len(filenames) > 1:
                metadata["filenames"] = filenames
                metadata["count"] = len(filenames)
            if kind == "image":
                metadata["quality"] = options.get("quality")
            else:
                metadata["seconds"] = options.get("seconds")
                metadata["resolution"] = video_resolution(options.get("size"))
            if cost is not None:
                metadata["estimated_cost"] = str(cost.estimated_cost)
                metadata["cost_source"] = cost.source
                metadata["cost_estimated"] = cost.estimated
            set_message_metadata(db, self.message_id, metadata)
            db.commit()
        finally:
            db.close()
        for filename in filenames:
            yield StreamChunk(delta=f"Generated {kind}: {filename}")


def _resolve(db: Session, provider_id: uuid.UUID, model_id: uuid.UUID, user_id: uuid.UUID | None = None):
    provider = get_provider(db, provider_id, user_id)
    if not provider.is_active:
        raise ValidationError(f"provider {provider_id} is not active")
    model = get_model(db, model_id, user_id)
    if not model.is_active:
        raise ValidationError(f"model {model_id} is not active")
    if model.provider_id != provider.id:
        raise ValidationError("model does not belong to provider")
    return provider, model


def org_attribution(db: Session, provider: Provider, user_id: uuid.UUID | None) -> uuid.UUID | None:
    """Server-derived org for in-app generations on `provider`.

    Returns the provider's org only when it is org-scoped AND the caller
    holds ACTIVE membership there; otherwise None (personal traffic).
    Orthogonal to `api_key_id`: keyed session-chat rows carry both.
    """
    from tollms.models.organization import Membership, MembershipState

    org_id = getattr(provider, "org_id", None)
    if org_id is None or user_id is None:
        return None
    active = db.scalar(
        select(Membership.id).where(
            Membership.org_id == org_id,
            Membership.user_id == user_id,
            Membership.is_deleted.is_(False),
            Membership.state == MembershipState.ACTIVE.value,
        )
    )
    return org_id if active is not None else None


def _require_chat_key(db: Session, key_id: uuid.UUID | None, user_id: uuid.UUID | None) -> ApiKey | None:
    """Session-user key gate for in-app generations.

    Returns None for the legacy unscoped path (``key_id`` None + ``user_id``
    None: internal/service/test callers only — mirrors the ``user_id=None``
    unscoped convention in providers/models/conversations services).

    A session user without ``key_id`` gets 422 KEY_REQUIRED. Every other
    denial (unknown, wrong owner, cross-org, disabled, expired,
    soft-deleted, tombstoned, lapsed assignee membership) is a 404 oracle —
    same convention as ``get_provider`` — so key existence never leaks.
    """
    if key_id is None:
        if user_id is None:
            return None
        raise ValidationError(
            "KEY_REQUIRED: An API key is required to use chat. "
            "Select a key or create one first."
        )
    key = db.get(ApiKey, key_id)
    if key is None or key.is_deleted:
        raise NotFoundError("api key not found")
    if user_id is None or key.user_id != user_id:
        raise NotFoundError("api key not found")
    if key.org_id is not None:
        from tollms.models.organization import Membership, MembershipState

        active = db.scalar(
            select(Membership.id).where(
                Membership.org_id == key.org_id,
                Membership.user_id == user_id,
                Membership.is_deleted.is_(False),
                Membership.state == MembershipState.ACTIVE.value,
            )
        )
        if active is None:
            # Assigned key, but the assignee lost ACTIVE membership (also
            # covers org keys revoked via remove/suspend/leave).
            raise NotFoundError("api key not found")
    if not key.enabled:
        raise NotFoundError("api key not found")
    if _key_expired(key, datetime.now(timezone.utc)):
        raise NotFoundError("api key not found")
    tombstoned = key_engine.is_tombstoned(key.key_hash)
    if tombstoned is None or tombstoned:  # fail-closed: None = indeterminate read -> deny
        raise NotFoundError("api key not found")
    return key


def _key_expired(key: ApiKey, now: datetime) -> bool:
    """Expired via the key or its policy (mirrors _require_chat_key)."""
    moments = [key.expires_at]
    if key.policy is not None:
        moments.append(key.policy.expires_at)
    for moment in moments:
        if moment is None:
            continue
        m = moment if moment.tzinfo is not None else moment.replace(tzinfo=timezone.utc)
        if m <= now:
            return True
    return False


# Eligible-model set per API key: every chat/stream setup calls
# _enforce_key_model (2 SELECTs: live providers + live models). Cached as id
# strings for _ELIGIBLE_TTL_S. Revocation-by-disable/delete/expiry stays
# immediate via _require_chat_key's live row checks — only permission-row
# edits and provider/model deactivation lag up to the TTL. Those mutation
# sites (keys/service.put_model_permissions, provider/model deactivation)
# live outside this module, so invalidation here is TTL-only by design.
# Follow-up for the owning lane: promote the key to services/cache/keys.py
# and invalidate beside key_engine.invalidate_context(key_hash).
_ELIGIBLE_TTL_S = 60
_ELIGIBLE_CACHE_PREFIX = "tollma:gateway:eligible"


def _eligible_cache_key(key: ApiKey) -> str:
    return f"{_ELIGIBLE_CACHE_PREFIX}:{key.id}"


def _eligible_model_ids(db: Session, key: ApiKey) -> frozenset:
    """Cached id set backing _enforce_key_model. Misses rebuild from the
    uncached _eligible_models (single source of truth — same allow/deny)."""
    hit = cache_get_sync(_eligible_cache_key(key))
    if isinstance(hit, dict) and isinstance(hit.get("ids"), list):
        return frozenset(str(v) for v in hit["ids"])
    ids = frozenset(str(m.id) for m in _eligible_models(db, key, key.user_id))
    cache_set_sync(_eligible_cache_key(key), {"ids": sorted(ids)}, ttl=_ELIGIBLE_TTL_S)
    return ids


def _eligible_models(db: Session, key: ApiKey, user_id: uuid.UUID | None) -> list[AIModel]:
    """Models servable under `key`: allow-list ∩ provider live+active ∩
    model live+active. No permission ROWS at all means all live models in
    scope (documented intent: unrestricted); rows existing but ALL disabled
    means ZERO eligible models (deny-all). Scope is the caller's personal
    providers (personal key) or the key's org providers (org key).

    Provider delete/deactivate and model delete/disable need no allow-list
    cleanup: they fall out of eligibility here automatically. Rows for
    unavailable providers are retained but inert (documented limitation:
    provider deactivation has no row-pruning hook by design).
    """
    if key.org_id is None:
        scope = select(Provider).where(
            Provider.org_id.is_(None),
            Provider.user_id == key.user_id,
            Provider.is_deleted.is_(False),
            Provider.is_active.is_(True),
        )
    else:
        scope = select(Provider).where(
            Provider.org_id == key.org_id,
            Provider.is_deleted.is_(False),
            Provider.is_active.is_(True),
        )
    providers = {p.id for p in db.scalars(scope)}
    if not providers:
        return []
    models = list(
        db.scalars(
            select(AIModel)
            .where(
                AIModel.provider_id.in_(list(providers)),
                AIModel.is_deleted.is_(False),
                AIModel.is_active.is_(True),
            )
            .order_by(AIModel.created_at)
        )
    )
    if not key.model_permissions:
        return models
    perms = [perm for perm in key.model_permissions if perm.enabled]
    if not perms:
        return []
    return [
        m
        for m in models
        if any(
            (perm.provider_id is None or perm.provider_id == m.provider_id)
            and (perm.model_id is None or perm.model_id == m.id)
            for perm in perms
        )
    ]


def _enforce_key_model(db: Session, key: ApiKey | None, model_id: uuid.UUID) -> None:
    """Requested model must be in the key's eligible set, else 403."""
    if key is None:
        return
    if str(model_id) not in _eligible_model_ids(db, key):
        raise ForbiddenError(
            f"model_not_allowed: model {model_id} is not allowed for this API key"
        )


def _chat_estimate(
    db: Session, provider: Provider, model: AIModel, text: str, media_tokens: int = 0,
    repo=_UNSET,
) -> tuple[int, Decimal]:
    """Pre-flight estimate for the key policy: prompt tokens + shared pricing.

    Reservation-only: sizes the Valkey pre-flight hold and is never persisted
    as billed usage — terminal rows carry finalize() output reconciled via
    _reconcile_chat_usage. (estimate_chat_cost's estimated=False is
    intentional: it marks CostEstimate provenance, not billed usage.)

    ``media_tokens`` is the base-only reserve over assembled media parts
    (``compaction_service.media_reserve_for_messages``) — sizes are not
    available at this layer, so this is a floor, not the bytes-aware figure.
    """
    tokens = estimate_tokens(text) + max(0, media_tokens)
    # SEAM: workspace model-entry (POST /internal/v1/model-entry).
    repo = _repo_for(db, provider.provider_type.value, model.model_id, repo)
    cost = calculate(UsageTokens(prompt=tokens), prices_for_model(model, repo)).total_cost
    return tokens, cost


def _guardrail_action_text(history: list[ChatMessage]) -> str:
    """Tool-action corpus for the internal plane: user-role content only.

    In-app chat sends no tool definitions and history carries no invocation
    envelopes (ChatMessages are built with content only), so user content IS
    the action corpus. System prompts and assistant text are excluded —
    same attempted-ACTIONS semantics as the public plane.
    """
    return "\n".join(m.content for m in history
                      if (m.role or "").lower() == "user" and m.content)


def _enforce_chat_key(
    db: Session,
    api_key: ApiKey | None,
    provider: Provider,
    model: AIModel,
    *,
    estimated_tokens: int,
    estimated_cost: Decimal,
    request_id: str | None,
    client_ip: str | None,
    pre_text: str | None = None,
    pre_user_id: uuid.UUID | None = None,
    pre_action_text: str | None = None,
) -> tuple[key_engine.KeyContext | None, Decimal | None]:
    """Shared in-app key-policy gate. No-op on the legacy keyless path.

    Returns (ctx, org_cap) for usage reconciliation. Raises 404-oracle on
    bad/disabled/expired keys, 403/429 on policy denies — always BEFORE any
    row creation or provider I/O by the caller.
    """
    # Guardrail pre-check runs regardless of api_key (keyless calls pass
    # api_key_id=None): unpriced traffic is still inspected, and blocks raise
    # before any row creation or provider I/O by the caller.
    if pre_text is not None:
        try:
            # SEAM: workspace guardrail-eval (POST /internal/v1/guardrail-eval,
            # stage=pre); same-process fallback is check_pre_sync verbatim.
            workspace_client.guardrail_pre(
                db, text=pre_text, user_id=pre_user_id,
                provider_id=provider.id, model_id=model.id,
                api_key_id=api_key.id if api_key is not None else None,
                source="internal",
                endpoint="chat", request_id=request_id,
                action_text=pre_action_text,
            )
        except (ForbiddenError, NotFoundError, ValidationError):
            raise
        except Exception:
            logger.warning("guardrail pre-check hook failed (fail-open)", exc_info=True)
    if api_key is None:
        # Keyless traffic still reserves in canonical accounting so pools and
        # the usage ledger see every provider call (single authority) — when
        # a scope exists to attach the hold to. Legacy unscoped callers skip
        # the hold and finalize still records the ledger row.
        org_id = org_attribution(db, provider, pre_user_id)
        if request_id and (pre_user_id is not None or org_id is not None):
            from tollms.services import accounting

            accounting.reserve(
                db,
                request_id=request_id,
                source="internal_chat",
                user_id=pre_user_id,
                organization_id=org_id,
                provider_id=provider.id,
                model_id=model.id,
                endpoint=getattr(model, "primary_endpoint", None),
                estimated_tokens=max(0, int(estimated_tokens or 0)),
                estimated_cost=Decimal(str(estimated_cost or 0)),
                provider_label=provider.provider_type.value,
                model_label=model.model_id,
            )
        return None, None
    ctx = key_policy.chat_key_context(db, api_key)
    org_cap = key_policy.org_cap_usd(db, ctx)
    key_policy.enforce_chat_policy(
        db, ctx, provider, model,
        estimated_tokens, estimated_cost, request_id, client_ip, org_cap,
    )
    return ctx, org_cap


def _release_chat_reservation(
    ctx: key_engine.KeyContext | None,
    provider: Provider,
    model: AIModel,
    request_id: str | None,
    org_cap: Decimal | None,
    *,
    db: Session | None = None,
    reason: str = "cancel",
) -> None:
    """Release the canonical hold (zero-usage refund) on failure/cancel."""
    del ctx, provider, model, org_cap
    if not request_id:
        return
    from tollms.services import accounting

    owns = db is None
    session = db
    if session is None:
        from tollms.db.session import SessionLocal

        session = SessionLocal()
    try:
        accounting.refund(
            session,
            request_id=request_id,
            reason=reason,
            source="internal_chat",
            projection="none",
        )
    except Exception:
        logger.warning("gateway: reservation release failed for %s", request_id, exc_info=True)
    finally:
        if owns:
            session.close()


def validated_reasoning_level(model: AIModel, level: str | None) -> str | None:
    """Constrain a requested reasoning level to the model's catalog options.

    Mirrors the frontend gate (`capabilities.ts isReasoningValueValid`) so
    direct API callers cannot buy thinking the model doesn't offer: unknown
    levels collapse to None (off) instead of the adapter's medium/high
    fallback. Models without declared options keep legacy pass-through.
    """
    if not level:
        return None
    from tollms.services.adapters.base import REASONING_OFF_LEVELS

    if level in REASONING_OFF_LEVELS:
        return level  # explicit off survives every catalog option kind below
    options = (model.metadata_ or {}).get("reasoning_options")
    if not isinstance(options, list) or not options:
        return level  # unknown catalog state: legacy adapter clamping applies
    for entry in options:
        if not isinstance(entry, dict):
            continue
        kind = entry.get("type")
        if kind == "effort":
            values = [v for v in entry.get("values") or [] if isinstance(v, str)]
            if not values:
                continue
            return level if level in values else None
        if kind == "budget_tokens":
            minimum = entry.get("min")
            maximum = entry.get("max")
            try:
                n = int(str(level).strip())
            except (TypeError, ValueError):
                return None
            floor = int(minimum) if isinstance(minimum, (int, float)) and minimum >= 0 else 0
            ceiling = int(maximum) if isinstance(maximum, (int, float)) and maximum >= floor else None
            if n >= floor and (ceiling is None or n <= ceiling):
                return str(n)
            return None
        if kind == "toggle":
            default = entry.get("default")
            on_value = default if isinstance(default, str) and default else "on"
            return level if level == on_value else None
    return None


def _adapter_reasoning_level(provider: Provider, model: AIModel, level: str | None) -> str | None:
    """Reasoning level after the thinkingConfig capability gate.

    validated_reasoning_level passes legacy levels through when the catalog
    declares no reasoning_options; Gemini/Vertex models without
    supports_reasoning 400 on thinkingConfig, so they stay off. Other
    families pass through — their adapters decide what to request.
    """
    level = validated_reasoning_level(model, level)
    if provider.provider_type in _THINKING_CONFIG_TYPES and not model.supports_reasoning:
        return None
    return level


class _TranscriptionContext:
    """Runtime transcription target (no raw base_url/api_key plumbing)."""

    def __init__(self, provider, provider_type: str, *, credentials=None,
                 adapter_factory=None, transport=None):
        self.provider = provider
        self.provider_id = getattr(provider, "id", None)
        self.provider_type = provider_type
        self.offline_credentials = (lambda: dict(credentials)) if isinstance(credentials, dict) else None
        self.offline_adapter_factory = None
        if credentials is not None or adapter_factory is not None:
            factory = adapter_factory

            def _offline_factory(provider_type_value, endpoint, model_identifier, creds, t=None):
                from types import SimpleNamespace

                from tollms.services.adapters.factory import build_adapter as canonical_build

                shim = SimpleNamespace(
                    model_id="whisper-1",
                    primary_endpoint="audio/transcriptions",
                    endpoint_type="audio_transcriptions",
                )
                builder = factory or canonical_build
                return builder(provider, shim, creds or {}, t if t is not None else transport)

            self.offline_adapter_factory = _offline_factory


def _transcriber(provider, credentials: dict | None, *, adapter_factory=None, transport=None) -> _TranscriptionContext | None:
    """Runtime audio-transcription target for OpenAI-compatible providers."""
    match provider.provider_type:
        case ProviderType.OPENAI:
            return _TranscriptionContext(
                provider, provider.provider_type.value, credentials=credentials,
                adapter_factory=adapter_factory, transport=transport,
            )
        case ProviderType.CUSTOM:
            if isinstance(credentials, dict) and not credentials.get("base_url"):
                return None
            return _TranscriptionContext(
                provider, provider.provider_type.value, credentials=credentials,
                adapter_factory=adapter_factory, transport=transport,
            )
        case _:
            return None


async def _transcribe_via_runtime(ctx: _TranscriptionContext, data: bytes, filename: str, mime_type: str) -> str:
    unified = UnifiedRequest(
        endpoint="audio/transcriptions",
        model_identifier=f"{ctx.provider_type.lower()}/whisper-1",
        prompt="",
        media_options={
            "audio_b64": base64.b64encode(data).decode(),
            "filename": filename,
            "mime_type": mime_type or "audio/mpeg",
        },
        provider_type=ctx.provider_type,
    )
    return await provider_runtime_client.call_endpoint(
        adapter=None,
        endpoint="audio/transcriptions",
        provider_key=str(ctx.provider_id) if ctx.provider_id else None,
        request_id=uuid.uuid4().hex,
        unified=unified,
        provider_id=ctx.provider_id,
        provider_type=ctx.provider_type,
        offline_adapter_factory=ctx.offline_adapter_factory,
        offline_credentials=ctx.offline_credentials,
    )


def _doc_block(filename: str, text: str | None) -> str:
    body = (text or "").strip() or "(no extractable text)"
    return f'[Attached document "{filename}":\n{body}]'


def _media_part(kind: str, row, data: bytes) -> MediaPart:
    return MediaPart(
        kind=kind,
        mime_type=row.mime_type,
        data_b64=base64.b64encode(data).decode(),
        filename=row.filename,
    )


async def _assemble_attachments(
    db: Session,
    *,
    rows,
    model,
    adapter: BaseProviderAdapter,
    transcriber: tuple[str, str] | None,
    transport: httpx.AsyncBaseTransport | None,
    strict: bool,
) -> tuple[list[str], list[MediaPart]]:
    """Attachment rows -> injected text blocks + provider-bound media parts.

    The live user message uses strict=True (unsupported -> 422). History
    rebuilds use strict=False (best-effort: derived text always, media only
    when the current adapter renders it).
    """
    flags = attachment_engine.model_media_flags(model)
    texts: list[str] = []
    media: list[MediaPart] = []
    for row in rows:
        data = attachment_engine.read_bytes(row.storage_path)
        if row.kind == "document":
            if strict and not flags["files"]:
                raise ValidationError(f"model {model.model_id} does not support file attachments")
            texts.append(_doc_block(row.filename, row.extracted_text))
        elif row.kind == "image":
            if flags["vision"] and adapter.supports_vision:
                media.append(_media_part("image", row, data))
            elif strict:
                raise ValidationError(f"model {model.model_id} does not support images")
        elif row.kind == "audio":
            if flags["audio"] and adapter.supports_audio:
                media.append(_media_part("audio", row, data))
            elif strict:
                texts.append(await _transcribe_or_fail(row, data, transcriber, transport))
            elif row.extracted_text:
                texts.append(f'[Attached audio transcript "{row.filename}":\n{row.extracted_text}]')
        elif row.kind == "video":
            if flags["video"] and adapter.supports_video:
                media.append(_media_part("video", row, data))
            elif strict:
                fallback_texts, fallback_media = await _video_fallback(
                    row, data, model, adapter, transcriber, transport
                )
                texts.extend(fallback_texts)
                media.extend(fallback_media)
            elif row.extracted_text:
                texts.append(f'[Attached video transcript "{row.filename}":\n{row.extracted_text}]')
        else:
            raise ValidationError(f"unsupported attachment kind: {row.kind}")
    return texts, media


async def _transcribe_or_fail(row, data: bytes, transcriber: _TranscriptionContext | None, transport) -> str:
    if transcriber is None:
        raise ValidationError(
            "audio is not supported here and transcription is unavailable "
            "(upload to an OpenAI-compatible provider or use an audio-capable model)"
        )
    text = await _transcribe_via_runtime(transcriber, data, row.filename, row.mime_type)
    row.extracted_text = text  # persisted at link time; history reuses it
    return f'[Attached audio transcript "{row.filename}":\n{text}]'


async def _video_fallback(row, data: bytes, model, adapter, transcriber, transport) -> tuple[list[str], list[MediaPart]]:
    """Frames + transcript for video-less providers. Needs ffmpeg and/or a
    transcriber; otherwise a clear 422 (no silent drops)."""
    flags = attachment_engine.model_media_flags(model)
    texts: list[str] = []
    media: list[MediaPart] = []
    frame = attachment_engine.extract_video_frame(data)
    if frame is not None and flags["vision"] and adapter.supports_vision:
        media.append(MediaPart(kind="image", mime_type="image/jpeg",
                               data_b64=base64.b64encode(frame).decode(),
                               filename=f"{row.filename} [frame]"))
    transcript: str | None = None
    if transcriber is not None and (audio := attachment_engine.extract_video_audio(data)) is not None:
        try:
            transcript = await _transcribe_via_runtime(
                transcriber, audio, row.filename, "audio/wav",
            )
        except (ProviderError, ValidationError):
            logger.warning("video audio transcription failed for %s", row.id, exc_info=True)
    if transcript:
        row.extracted_text = transcript  # persisted at link time; history reuses it
        texts.append(f'[Attached video transcript "{row.filename}":\n{transcript}]')
    if not media and not texts:
        raise ValidationError(
            "video is not supported here (no native video, no ffmpeg frame extraction, "
            "no transcription path — use a video-capable model)"
        )
    return texts, media


def _client_fingerprint(data: ChatRequest) -> str:
    """Request fingerprint a client_key maps to (model + messages hash).

    Same key + same body adopts; same key + different body 409s instead of
    silently adopting a stale row.
    """
    import hashlib
    import json

    try:
        canonical = json.dumps(
            {
                "provider_id": str(data.provider_id),
                "model_id": str(data.model_id),
                "message": data.message or "",
                "system": data.system,
                "reasoning_level": data.reasoning_level,
                "attachment_ids": sorted(str(a) for a in (data.attachment_ids or [])),
            },
            sort_keys=True,
            default=str,
        )
    except Exception:
        canonical = f"{data.provider_id}|{data.model_id}|{data.message}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _require_same_fingerprint(prior, fingerprint: str, client_key: str) -> None:
    """Same key + different body is a 409, never a silent adopt.

    Rows stamped before fingerprints existed carry none and adopt as before.
    """
    stored = _stored_client_fingerprint(prior)
    if stored is not None and stored != fingerprint:
        raise ConflictError(f"client_key {client_key!r} already used for a different request")


def _cross_key_clash(db: Session, user_id: uuid.UUID | None, data: ChatRequest) -> None:
    """Same (user, client_key) under another API key: 409, never cross-adopt."""
    if find_assistant_by_client_key(db, user_id, data.client_key) is not None:  # type: ignore[arg-type]
        raise ConflictError("client_key already used under a different API key")


def _audit_live_route(
    db: Session, *, api_key_id, user_id, provider_id, model_id, request_id: str | None
) -> None:
    """Best-effort routing decision audit on live traffic (M2). Never raises.

    Runs between the allow-list and the budget gates: the selector + decision
    row observe every opted-in request without changing serving behavior.
    """
    try:
        from tollms.api.keys import routing as routing_service

        routing_service.maybe_audit_route(
            db, api_key_id, user_id,
            provider_id=provider_id, model_id=model_id, request_id=request_id,
        )
    except Exception:
        logger.warning("gateway: routing audit failed", exc_info=True)
