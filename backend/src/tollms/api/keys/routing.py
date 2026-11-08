"""Per-key routing config + deterministic selection with decision audit.

Thin feature service over `services/routing/selector.py`: owner-scoped
config CRUD, catalog assembly from the key allow-list + registered models,
and append-only `routing_decisions` writes. Never expands allow-lists and
never selects unauthorized models — the selector rejects overrides outside
the allow-list and the decision row records the rejection.
"""

from __future__ import annotations

import logging
import time
import uuid
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tollms.api.keys import service as key_service
from tollms.api.keys.schemas import RoutingConfigIn
from tollms.core.exceptions import ConflictError, ForbiddenError, ValidationError
from tollms.models.registered_model import AIModel
from tollms.models.routing import KeyRoutingConfig, RoutingDecision
from tollms.services.routing import selector as routing_selector

logger = logging.getLogger(__name__)

# AIModel capability flags the selector can filter on (V2 §1.5 + legacy).
_CAPABILITY_ATTRS = (
    "supports_text",
    "supports_vision",
    "supports_audio_input",
    "supports_audio_output",
    "supports_image_generation",
    "supports_video_generation",
    "supports_tool_calling",
    "supports_reasoning",
    "supports_embeddings",
    "supports_streaming",
    "supports_ocr_extraction",
    "supports_text_embeddings",
    "supports_multimodal_embeddings",
    "supports_reranking",
)


def get_routing(db: Session, key_id: uuid.UUID, user_id: uuid.UUID) -> KeyRoutingConfig | None:
    """Owner-scoped config read (org keys readable like the key itself)."""
    key_service.get_key_for_read(db, key_id, user_id)
    return db.scalar(
        select(KeyRoutingConfig).where(KeyRoutingConfig.api_key_id == key_id)
    )


def put_routing(
    db: Session, key_id: uuid.UUID, data: RoutingConfigIn, user_id: uuid.UUID
) -> KeyRoutingConfig:
    """Upsert the routing switch. Mutations stay personal-key scoped."""
    key = key_service.get_key(db, key_id, user_id)
    if data.strategy not in routing_selector.STRATEGIES:
        raise ValidationError(f"unknown strategy: {data.strategy!r}")
    if data.default_model is not None:
        _validate_pinned(db, key, data.default_model, user_id)
    row = db.scalar(select(KeyRoutingConfig).where(KeyRoutingConfig.api_key_id == key.id))
    values = data.model_dump()
    if row is None:
        row = KeyRoutingConfig(api_key_id=key.id, **values)
        db.add(row)
    else:
        for field, value in values.items():
            setattr(row, field, value)
    db.commit()
    db.refresh(row)
    logger.info("key routing updated: %s strategy=%s", key_id, row.strategy)
    return row


def _validate_pinned(db: Session, key, pinned: dict, user_id: uuid.UUID) -> None:
    """A pinned model must be visible to the caller AND inside the key's own
    allow-list (422 at put-time, never a silent fallback surprise).

    Keys with no permission rows are unrestricted (caller visibility is the
    only gate). Otherwise at least one enabled row must cover the pinned
    (provider_id, model_id); None dimensions stay wildcards. The resolve-time
    candidate check remains the safe fallback for rows deleted after pinning.
    """
    from tollms.api.keys.schemas import ModelPermissionIn

    provider_id = pinned.get("provider_id")
    model_id = pinned.get("model_id")
    if not provider_id or not model_id:
        raise ValidationError("default_model needs provider_id and model_id")
    try:
        key_service._validated_model_permissions(
            db,
            [ModelPermissionIn(provider_id=uuid.UUID(str(provider_id)),
                                model_id=uuid.UUID(str(model_id)))],
            user_id,
        )
    except (ValidationError, ValueError, AttributeError) as exc:
        raise ValidationError(f"unknown default model: {exc}") from exc
    perms = [perm for perm in (key.model_permissions or []) if perm.enabled]
    if not (key.model_permissions or []):
        return  # unrestricted key: visibility is the whole gate
    if not perms:
        raise ValidationError("default_model is outside this key's allow-list")
    for perm in perms:
        provider_ok = perm.provider_id is None or str(perm.provider_id) == str(provider_id)
        model_ok = perm.model_id is None or str(perm.model_id) == str(model_id)
        if provider_ok and model_ok:
            return
    raise ValidationError("default_model is outside this key's allow-list")


def _catalog(db: Session) -> list[AIModel]:
    return list(
        db.scalars(
            select(AIModel).where(AIModel.is_deleted.is_(False), AIModel.is_active.is_(True))
        )
    )


def _capabilities(model: AIModel) -> frozenset:
    return frozenset(attr for attr in _CAPABILITY_ATTRS if getattr(model, attr, False))


def resolve_route(
    db: Session,
    key_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    required_capabilities: tuple[str, ...] = (),
    override: dict | None = None,
    request_id: str | None = None,
) -> tuple[routing_selector.CatalogModel | None, RoutingDecision]:
    """Run the ordered selector for one key and persist the decision audit.

    Unknown capability names fail closed (422) — silently ignoring them would
    route to models that cannot serve the request.
    """
    key = key_service.get_key_for_read(db, key_id, user_id)
    unknown = sorted(set(required_capabilities or ()) - set(_CAPABILITY_ATTRS))
    if unknown:
        raise ValidationError(f"unknown capabilities: {', '.join(unknown)}")
    config = db.scalar(select(KeyRoutingConfig).where(KeyRoutingConfig.api_key_id == key.id))
    strategy = config.strategy if config and config.enabled else "cost"
    if config is not None and not config.enabled and override:
        raise ForbiddenError("routing is disabled for this key")

    ctx_allow = [
        routing_selector.AllowEntry(
            provider_id=str(p.provider_id) if p.provider_id else None,
            model_id=str(p.model_id) if p.model_id else None,
            enabled=p.enabled,
        )
        for p in (key.model_permissions or [])
    ]
    models = _catalog(db)
    catalog = [
        routing_selector.CatalogModel(
            provider_id=str(m.provider_id),
            model_id=str(m.id),
            input_price=m.input_price or Decimal("0"),
            output_price=m.output_price or Decimal("0"),
            context_window=m.context_window or 0,
            capabilities=_capabilities(m),
        )
        for m in models
    ]
    # Pinned default wins when it survives the filters (logged as pinned).
    pinned = dict(config.default_model) if config and config.default_model else None
    if pinned and not override:
        pinned.setdefault("strategy", "pinned")

    started = time.perf_counter()
    result = routing_selector.select(
        catalog, allow_list=ctx_allow,
        required_capabilities=frozenset(required_capabilities or ()),
        strategy=strategy, override=override,
    )
    if pinned and not override and result.selected is not None:
        pinned_match = next(
            (m for m in catalog
             if m.provider_id == str(pinned.get("provider_id"))
             and m.model_id == str(pinned.get("model_id"))), None,
        )
        if pinned_match is not None and any(
            c["model_id"] == pinned_match.model_id for c in result.candidates
        ):
            result.selected = pinned_match
            result.strategy_used = "pinned"
            result.reasons["pinned"] = dict(pinned)
    latency_ms = max(0, int((time.perf_counter() - started) * 1000))

    decision = RoutingDecision(
        api_key_id=key.id,
        request_id=request_id or f"route-{uuid.uuid4().hex}",
        candidates=result.candidates,
        excluded=result.excluded,
        selected_model=result.selected.model_id if result.selected else None,
        selected_provider=result.selected.provider_id if result.selected else None,
        strategy=result.strategy_used,
        override=dict(override) if override else None,
        reasons=result.reasons,
        latency_ms=latency_ms,
    )
    db.add(decision)
    try:
        db.commit()
    except IntegrityError:
        # Almost always uq_routing_decisions_request (same request_id retried).
        # The UQ is still request_id-global until the P3 migration scopes it
        # to (api_key_id, request_id); until then, fail closed with 409.
        db.rollback()
        raise ConflictError(
            f"duplicate routing decision for request {request_id!r}"
        ) from None
    db.refresh(decision)
    if result.selected is None:
        logger.info("routing: no model selected for key %s", key_id)
    return result.selected, decision


def maybe_audit_route(
    db: Session,
    key_id: uuid.UUID | None,
    user_id: uuid.UUID | None,
    *,
    provider_id,
    model_id,
    request_id: str | None,
) -> None:
    """Record one routing decision for live traffic. Never raises.

    Only keys with routing explicitly enabled are audited (everyone else
    keeps today's zero-write behavior). The requested model rides as the
    override so the allow-list gate re-validates it and the decision row
    records exactly what serving resolved; a rejection is audited, never
    served differently — serving behavior never changes here.
    """
    if key_id is None or user_id is None:
        return  # legacy keyless path: nothing to attribute
    try:
        config = db.scalar(
            select(KeyRoutingConfig).where(KeyRoutingConfig.api_key_id == key_id)
        )
        if config is None or not config.enabled:
            return
        resolve_route(
            db, key_id, user_id,
            request_id=request_id or f"route-{uuid.uuid4().hex}",
            override={"provider_id": str(provider_id), "model_id": str(model_id)},
        )
    except Exception:
        logger.warning("routing: live-traffic audit failed", exc_info=True)


def list_decisions(
    db: Session, key_id: uuid.UUID, user_id: uuid.UUID, *, limit: int = 50
) -> list[RoutingDecision]:
    """Owner-scoped decision audit trail (newest first)."""
    key_service.get_key_for_read(db, key_id, user_id)
    return list(
        db.scalars(
            select(RoutingDecision)
            .where(RoutingDecision.api_key_id == key_id)
            .order_by(RoutingDecision.created_at.desc())
            .limit(max(1, min(limit, 200)))
        )
    )

