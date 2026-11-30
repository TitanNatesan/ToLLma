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
from tollms.core.deps import get_db
from tollms.core.exceptions import ValidationError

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


def model_entry(db: Session, *, model_id: str, provider_type: str | None = None) -> dict[str, Any]:
    """In-process ModelEntry. Never raises on repository miss (fail-open)."""
    from tollms.models.registered_model import AIModel
    from tollms.services.gateway.costing import is_priced, prices_for_model, pricing_pin
    from tollms.services.model_repository.lookup import find_for_model, suggest_payload

    text = (model_id or "").strip()
    if not text:
        raise ValidationError("model_id is required")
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
    repo = None
    try:
        repo = find_for_model(db, provider_type, text)
    except Exception:
        logger.warning("model-entry repository lookup failed", exc_info=True)
        repo = None
    if model is None:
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


def pricing_snapshot(db: Session, *, model_id: str, provider_type: str | None = None) -> dict[str, Any]:
    """In-process PricingSnapshot for the same lookup."""
    from tollms.models.registered_model import AIModel
    from tollms.services.gateway.costing import is_priced, prices_for_model, pricing_pin
    from tollms.services.model_repository.lookup import find_for_model

    entry = model_entry(db, model_id=model_id, provider_type=provider_type)
    # Re-derive the PriceSet so the snapshot matches the cost engine exactly.
    model = db.scalar(select(AIModel).where(AIModel.model_id == entry["model_id"]).limit(1))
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
    entry = model_entry(db, model_id=label.strip(), provider_type=data.provider_type)
    snap = pricing_snapshot(db, model_id=label.strip(), provider_type=data.provider_type)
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
