"""workspace internal model-entry (same-process seam).

Contract: INTER_SERVICE_CONTRACTS.md §9 (ModelEntry) + §10 (PricingSnapshot),
schemas model_entry.schema.json / pricing_snapshot.schema.json.

Source: ``AIModel`` (``models/registered_model.py``) merged with repository
intelligence (``services.model_repository.lookup.suggest_payload``,
per-token -> per-1M). Lookup is best-effort with the existing
``REPOSITORY_MODEL`` cache + sync invalidation — a miss falls back to
registered-model prices with pin ``registered-model`` and never blocks.
Fail-open to registered prices; ``priced=false`` lets downstream null money
(H1 NULL-when-unpriced, costing.py).

No logic changes: this module only re-exports the merge the gateway cost
engine already performs (``prices_for_model`` / ``pricing_pin`` /
``is_priced``) over HTTP + in-process helpers for the platform mount.
"""

from __future__ import annotations

import logging
import uuid
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, Header, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.api.internal_auth import require_internal_auth
from tollms.api.repository import service
from tollms.core.deps import get_db
from tollms.core.exceptions import NotFoundError, ValidationError

logger = logging.getLogger(__name__)

internal_router = APIRouter(prefix="/internal/v1", tags=["internal-model"])


class ModelEntryResponse(BaseModel):
    model_id: str
    name: str
    input_price: str
    output_price: str
    priced: bool
    provider_id: str | None = None
    provider_type: str | None = None
    primary_endpoint: str | None = None
    supported_endpoints: list[str] = Field(default_factory=list)
    cache_read_price: str | None = None
    cache_write_price: str | None = None
    context_window: int | None = None
    max_output_tokens: int | None = None
    repository_model_key: str | None = None
    pricing_pin: str | None = None
    capabilities: dict[str, bool] = Field(default_factory=dict)


class PricingSnapshotResponse(BaseModel):
    input: str
    output: str
    cache_read: str
    cache_write: str
    reasoning: str
    pricing_pin: str | None = None
    priced: bool


def _q(value: Decimal | None) -> str:
    try:
        return f"{Decimal(value or 0):.12f}"
    except Exception:
        return "0.000000000000"


def _prompt_caching(db: Session, model_id: str, provider_type: str | None) -> bool:
    """Explicit upstream prompt-caching flag, never inferred (lookup payload
    carries it in metadata; registered rows may carry it in metadata_)."""
    try:
        from tollms.services.model_repository.lookup import find_for_model, suggest_payload

        repo = find_for_model(db, provider_type, model_id)
        if repo is not None:
            payload = suggest_payload(repo)
            meta = payload.get("metadata") or {}
            if isinstance(meta, dict) and "supports_prompt_caching" in meta:
                return bool(meta["supports_prompt_caching"])
    except Exception:
        logger.warning("model-entry prompt-caching lookup failed", exc_info=True)
    return False


def _owner_scope(provider: Any) -> str:
    """Wire label of the owner that can see a row: ``org:<id>``,
    ``user:<id>`` (personal) or ``system`` when it carries neither."""
    org_id = getattr(provider, "org_id", None)
    if org_id is not None:
        return f"org:{org_id}"
    user_id = getattr(provider, "user_id", None)
    if user_id is not None:
        return f"user:{user_id}"
    return "system"


def _resolve_registered_model(
    db: Session,
    *,
    text: str,
    provider_type: str | None,
    user_id: uuid.UUID | None = None,
    org_ids: list[uuid.UUID] | None = None,
) -> Any | None:
    """AIModel for one label; None when nothing matches.

    Unscoped (``user_id`` None) is the historical global lookup verbatim.
    Scoped reuses the public gateway's owner visibility
    (``model_resolution.resolve_model`` / ``_row_visible``): a key resolves
    only models its owner can see, and an out-of-scope row is a 404 oracle
    exactly like the public edge (never falls back to a global row).
    """
    from tollms.models.registered_model import AIModel

    if user_id is not None:
        from tollms.services.gateway.model_resolution import _row_visible, resolve_model

        try:
            row_id = uuid.UUID(text)
        except (ValueError, AttributeError):
            row_id = None
        if row_id is not None:
            model = db.get(AIModel, row_id)
            if model is not None:
                provider = getattr(model, "provider", None)
                if provider is None or not _row_visible(provider, model, user_id, org_ids or None):
                    raise NotFoundError(f"model not found: {text}")
                return model
        return resolve_model(db, text, user_id, org_ids=org_ids or None).model

    model: AIModel | None = None
    try:
        model = db.get(AIModel, uuid.UUID(text))
    except (ValueError, AttributeError):
        model = None
    if model is None:
        model = db.scalar(select(AIModel).where(AIModel.model_id == text).limit(1))
    if model is None and provider_type:
        model = db.scalar(
            select(AIModel).join(AIModel.provider).where(AIModel.model_id == text).limit(1)
        )
    if model is None:
        # Hint-prefixed labels (``provider/model``) address the bare tail:
        # ``AIModel.model_id`` rows store the tail, and the edge
        # ``resolve_model`` splits hint/tail the same way. Exact full-label
        # rows keep priority — this tail fallback only runs on exact miss.
        from tollms.services.gateway.model_resolution import _split_hint

        _, tail = _split_hint(text)
        if tail != text:
            model = db.scalar(select(AIModel).where(AIModel.model_id == tail).limit(1))
            if model is None and provider_type:
                model = db.scalar(
                    select(AIModel).join(AIModel.provider).where(AIModel.model_id == tail).limit(1)
                )
    return model


def model_entry(
    db: Session, *, model_id: str, provider_type: str | None = None,
    user_id: uuid.UUID | None = None,
    org_ids: list[uuid.UUID] | None = None,
) -> dict[str, Any]:
    """In-process ModelEntry. Never raises on repository miss (fail-open).

    Optional ``user_id``/``org_ids`` switch the row lookup to the public
    gateway's owner scope (see ``_resolve_registered_model``); absent, this
    is the historical global lookup unchanged.
    """
    from tollms.services.gateway.costing import is_priced, prices_for_model, pricing_pin
    from tollms.services.model_repository.lookup import find_for_model, suggest_payload

    text = (model_id or "").strip()
    if not text:
        raise ValidationError("model_id is required")
    model = _resolve_registered_model(
        db, text=text, provider_type=provider_type, user_id=user_id, org_ids=org_ids,
    )
    repo = None
    try:
        repo = find_for_model(db, provider_type, text)
    except Exception:
        logger.warning("model-entry repository lookup failed", exc_info=True)
        repo = None
    if model is None:
        if user_id is not None:
            # Scoped resolution never falls back to an ownerless catalog row.
            raise NotFoundError(f"model not found: {text}")
        if repo is None:
            raise ValidationError(f"unknown model: {text!r}")
        # Repository-only fallback: suggest_payload already merges per-token
        # prices to per-1M strings.
        payload = suggest_payload(repo)
        priced = any(Decimal(payload[k]) != 0 for k in ("input_price", "output_price"))
        return {
            "model_id": payload["model_id"],
            "name": payload["name"],
            "input_price": payload["input_price"],
            "output_price": payload["output_price"],
            "priced": priced,
            "provider_id": None,
            "model_row_id": None,
            "owner_scope": "system",
            "provider_type": provider_type,
            "primary_endpoint": payload.get("primary_endpoint"),
            "supported_endpoints": list(payload.get("supported_endpoints") or []),
            "cache_read_price": payload.get("cache_read_price"),
            "cache_write_price": payload.get("cache_write_price"),
            "context_window": payload.get("context_window"),
            "max_output_tokens": payload.get("max_output_tokens"),
            "repository_model_key": payload.get("repository_model_key"),
            "pricing_pin": pricing_pin(repo),
            "capabilities": {
                k: bool(v)
                for k, v in payload.items()
                if k.startswith("supports_") and isinstance(v, bool)
            },
        }
    prices = prices_for_model(model, repo)
    pin = pricing_pin(repo)
    priced = is_priced(prices)
    provider = getattr(model, "provider", None)
    return {
        "model_id": model.model_id,
        "name": model.name,
        "input_price": _q(prices.input),
        "output_price": _q(prices.output),
        "priced": priced,
        "provider_id": str(model.provider_id),
        "model_row_id": str(model.id),
        "owner_scope": _owner_scope(provider),
        "provider_type": (getattr(getattr(provider, "provider_type", None), "value", None)
                          or str(getattr(provider, "provider_type", "") or "") or provider_type),
        "primary_endpoint": getattr(model, "primary_endpoint", None),
        "supported_endpoints": list(getattr(model, "supported_endpoints", None) or []),
        "cache_read_price": _q(prices.cache_read),
        "cache_write_price": _q(prices.cache_write),
        "context_window": getattr(model, "context_window", None),
        "max_output_tokens": getattr(model, "max_output_tokens", None),
        "repository_model_key": getattr(model, "repository_model_key", None),
        "pricing_pin": pin,
        "capabilities": {
            "supports_text": bool(getattr(model, "supports_text", False)),
            "supports_vision": bool(getattr(model, "supports_vision", False)),
            "supports_tool_calling": bool(getattr(model, "supports_tool_calling", False)),
            "supports_reasoning": bool(getattr(model, "supports_reasoning", False)),
            "supports_embeddings": bool(getattr(model, "supports_embeddings", False)),
            "supports_streaming": bool(getattr(model, "supports_streaming", False)),
        },
    }


def pricing_snapshot(
    db: Session, *, model_id: str, provider_type: str | None = None,
    user_id: uuid.UUID | None = None,
    org_ids: list[uuid.UUID] | None = None,
) -> dict[str, Any]:
    """In-process PricingSnapshot for the same lookup (same optional scope)."""
    from tollms.services.gateway.costing import is_priced, prices_for_model, pricing_pin
    from tollms.services.model_repository.lookup import find_for_model

    entry = model_entry(
        db, model_id=model_id, provider_type=provider_type,
        user_id=user_id, org_ids=org_ids,
    )
    # Re-derive the PriceSet so the snapshot matches the cost engine exactly.
    if user_id is None:
        from tollms.models.registered_model import AIModel

        model = db.scalar(select(AIModel).where(AIModel.model_id == entry["model_id"]).limit(1))
    else:
        # Scoped: resolve the same label the entry used, never a global row
        # from another owner.
        model = _resolve_registered_model(
            db, text=model_id.strip(), provider_type=provider_type,
            user_id=user_id, org_ids=org_ids,
        )
    repo = None
    try:
        repo = find_for_model(db, provider_type, model_id)
    except Exception:
        repo = None
    if model is not None:
        prices = prices_for_model(model, repo)
        pin: str | None = pricing_pin(repo)
        priced = is_priced(prices)
        return {
            "input": _q(prices.input), "output": _q(prices.output),
            "cache_read": _q(prices.cache_read), "cache_write": _q(prices.cache_write),
            "reasoning": _q(prices.reasoning), "pricing_pin": pin, "priced": priced,
        }
    return {
        "input": entry["input_price"], "output": entry["output_price"],
        "cache_read": entry.get("cache_read_price") or "0.000000000000",
        "cache_write": entry.get("cache_write_price") or "0.000000000000",
        "reasoning": "0.000000000000",
        "pricing_pin": entry.get("pricing_pin"), "priced": entry["priced"],
    }


@internal_router.get("/model-entry", response_model=ModelEntryResponse)
def get_model_entry(
    _: None = Depends(require_internal_auth),
    model_id: str = Query(min_length=1),
    provider_type: str | None = Query(default=None),
    db: Session = Depends(get_db),
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> ModelEntryResponse:
    if not x_request_id or not x_request_id.strip():
        raise ValidationError("X-Request-ID header is required")
    return ModelEntryResponse(**model_entry(db, model_id=model_id, provider_type=provider_type))


class ModelEntryPostRequest(BaseModel):
    """HTTP-cut transport shape spoken by services/clients/workspace.py
    (payload {"provider_type", "model"}). Same lookup, client-nested reply."""

    provider_type: str | None = None
    model: str | None = None
    model_id: str | None = None
    # Owner scope (optional, additive): the key owner's user id + its ACTIVE
    # org ids. Supplied -> the public gateway's visibility rules apply
    # (model_resolution); absent -> the historical global lookup unchanged.
    user_id: uuid.UUID | None = None
    org_ids: list[uuid.UUID] | None = None


@internal_router.post("/model-entry")
def post_model_entry(
    data: ModelEntryPostRequest,
    _: None = Depends(require_internal_auth),
    db: Session = Depends(get_db),
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> dict[str, Any]:
    if not x_request_id or not x_request_id.strip():
        raise ValidationError("X-Request-ID header is required")
    label = data.model or data.model_id
    if not label or not label.strip():
        raise ValidationError("model (or model_id) is required")
    if data.org_ids is not None and data.user_id is None:
        raise ValidationError("user_id is required when org_ids is supplied")
    entry = model_entry(
        db, model_id=label.strip(), provider_type=data.provider_type,
        user_id=data.user_id, org_ids=data.org_ids,
    )
    snap = pricing_snapshot(
        db, model_id=label.strip(), provider_type=data.provider_type,
        user_id=data.user_id, org_ids=data.org_ids,
    )
    # Flat contract fields + the nested envelope the gateway client reads
    # (.get("pricing"), .get("pricing_pin")). Additive on this POST route
    # only; the GET route stays byte-exact to model_entry.schema.json.
    return {
        **entry,
        "pricing": {
            "input": snap["input"], "output": snap["output"],
            "cache_read": snap["cache_read"], "cache_write": snap["cache_write"],
            "reasoning": snap["reasoning"],
        },
        "pricing_pin": snap["pricing_pin"],
        "priced": snap["priced"],
        "supports_prompt_caching": _prompt_caching(db, label.strip(), data.provider_type),
    }


@internal_router.get("/pricing-snapshot", response_model=PricingSnapshotResponse)
def get_pricing_snapshot(
    _: None = Depends(require_internal_auth),
    model_id: str = Query(min_length=1),
    provider_type: str | None = Query(default=None),
    db: Session = Depends(get_db),
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> PricingSnapshotResponse:
    if not x_request_id or not x_request_id.strip():
        raise ValidationError("X-Request-ID header is required")
    return PricingSnapshotResponse(**pricing_snapshot(db, model_id=model_id, provider_type=provider_type))


class ModelListRequest(BaseModel):
    """Owner scope the gateway sends for ``POST /internal/v1/model-list``.

    ``user_id`` is the key owner. Non-empty ``org_ids`` = org-scoped key
    (exactly those orgs); null or empty = personal key.
    """

    user_id: uuid.UUID
    org_ids: list[uuid.UUID] | None = None


class ModelListItem(BaseModel):
    provider_id: uuid.UUID
    provider_name: str
    model_row_id: uuid.UUID
    model_id: str
    name: str
    # Unix seconds, the unit /v1/models renders (`int(model.created_at.timestamp())`)
    # and rust CatalogModel.created_at (Option<i64>) parses.
    created_at: int


class ModelListResponse(BaseModel):
    items: list[ModelListItem]


@internal_router.post("/model-list", response_model=ModelListResponse)
def post_model_list(
    data: ModelListRequest,
    _: None = Depends(require_internal_auth),
    db: Session = Depends(get_db),
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> ModelListResponse:
    """Active provider/model rows the key owner can see (allow-list stays at the edge).

    Ordering: ``(provider_name, model_id)`` ascending -- the same order the
    Python ``GET /v1/models`` query uses; the gateway filters the key's
    allow-list and re-sorts on the same pair. A request missing ``user_id``
    (including ``org_ids`` without one) is a 422.
    """
    if not x_request_id or not x_request_id.strip():
        raise ValidationError("X-Request-ID header is required")
    return ModelListResponse(
        items=service.list_owner_models(db, user_id=data.user_id, org_ids=data.org_ids)
    )
