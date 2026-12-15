"""Repository match/lookup engine: find, lookup, suggest, stats.

Reusable backend engine (services layer): pure queries over the repository
tables, consumed by the gateway cost engine, model registration, the mapping
engine, and the repository API feature service. Never raises on lookup paths.
"""

import logging
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tollms.models.model_repository import RepositoryModel, SyncRun
from tollms.services.cache import constants as cache_ttl
from tollms.services.cache import keys as cache_keys
from tollms.services.cache.manager import cache_delete_sync, cache_get_sync, cache_set_sync
from tollms.services.model_repository.canonical import canonicalize

logger = logging.getLogger(__name__)

# Gateway provider_type -> repository provider names (best effort; CUSTOM has no hint).
PROVIDER_HINTS = {
    "OPENAI": ("openai",),
    "ANTHROPIC_MESSAGES": ("anthropic",),
    "GEMINI": ("gemini", "google"),
    "VERTEX_AI": ("vertex_ai", "google"),
    "BEDROCK_CONVERSE": ("bedrock", "bedrock_converse"),
}


def _escape_like(text: str) -> str:
    """Escape LIKE wildcards so search text matches literally (%, _, \\)."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _cached_entry(db: Session, key: str) -> RepositoryModel | None | bool:
    """Resolve an entry-ID cache slot. Returns None (cached miss), the entry
    (cached hit), or False (no cache entry — query the database)."""
    hit = cache_get_sync(key)
    if not isinstance(hit, dict) or "id" not in hit:
        return False
    if hit["id"] is None:
        return None
    try:
        entry = db.get(RepositoryModel, uuid.UUID(str(hit["id"])))
    except (ValueError, AttributeError):
        entry = None
    if entry is None or entry.is_deleted:
        cache_delete_sync(key)
        return False
    return entry


def find_for_model(
    db: Session, provider_type: str | None, model_id: str
) -> RepositoryModel | None:
    """Best-effort repository match for a provider model. Never raises.

    Caches the matched entry id (or the miss) for cache_ttl.REPOSITORY_MODEL;
    sync invalidates the whole repository section, so deactivations propagate.
    """
    key = cache_keys.repository_match(provider_type, model_id)
    hit = _cached_entry(db, key)
    if hit is not False:
        return hit
    match = _find_for_model_uncached(db, provider_type, model_id)
    cache_set_sync(key, {"id": str(match.id) if match is not None else None}, ttl=cache_ttl.REPOSITORY_MODEL)
    return match


def _find_for_model_uncached(
    db: Session, provider_type: str | None, model_id: str
) -> RepositoryModel | None:
    """Best-effort repository match for a provider model. Never raises."""
    try:
        hints = PROVIDER_HINTS.get((provider_type or "").upper(), ())
        wanted = canonicalize(model_id).split("/")[-1]
        candidates = [f"{h}/{wanted}" for h in hints] + [wanted]
        for key in candidates:
            match = db.scalar(
                select(RepositoryModel).where(
                    RepositoryModel.model_key == key,
                    RepositoryModel.is_deleted.is_(False),
                )
            )
            if match is not None:
                return match
        # Fallback: one bounded candidate probe instead of a Python walk over
        # every active row. `%wanted%` is a superset of "canonical last segment
        # == wanted" (the segment survives verbatim in the raw id:
        # canonicalization only lowercases and folds separators outside it),
        # so the exact canonical check below keeps identical match semantics.
        # Ordered by model_key (deterministic) instead of scan order; the
        # normal single-match case resolves to the same row either way.
        if not wanted:
            return None
        like = f"%{_escape_like(wanted)}%"
        candidates = db.scalars(
            select(RepositoryModel)
            .where(
                RepositoryModel.is_active.is_(True),
                RepositoryModel.is_deleted.is_(False),
                RepositoryModel.provider_model_id.ilike(like, escape="\\"),
            )
            .order_by(RepositoryModel.model_key)
            .limit(50)
        )
        for entry in candidates:
            if canonicalize(entry.provider_model_id).split("/")[-1] == wanted:
                return entry
        return None
    except Exception:
        logger.exception("model repository: find_for_model failed")
        return None


def lookup(db: Session, query: str, provider_hint: str | None = None) -> RepositoryModel | None:
    """Best match for a user-typed model id (auto-populate). Prefers priced entries.

    Caches the matched entry id (or the miss) for cache_ttl.REPOSITORY_SEARCH.
    """
    key = cache_keys.repository_search(query, provider_hint)
    hit = _cached_entry(db, key)
    if hit is not False:
        return hit
    match = _lookup_uncached(db, query, provider_hint)
    cache_set_sync(key, {"id": str(match.id) if match is not None else None}, ttl=cache_ttl.REPOSITORY_SEARCH)
    return match


def _lookup_uncached(db: Session, query: str, provider_hint: str | None = None) -> RepositoryModel | None:
    """Best match for a user-typed model id (auto-populate). Prefers priced entries."""
    text = query.strip()
    if not text:
        return None
    hint = (provider_hint or "").strip().lower()
    keys = [f"{hint}/{text}"] if hint else []
    keys.append(text)
    tried = set()
    for raw in keys:
        key = canonicalize(raw)
        if key in tried:
            continue
        tried.add(key)
        match = db.scalar(
            select(RepositoryModel).where(
                RepositoryModel.model_key == key, RepositoryModel.is_deleted.is_(False)
            )
        )
        if match is not None:
            return match
    # LIKE wildcards (%, _, \\) match literally — user input is escaped.
    like = f"%{_escape_like(text)}%"
    rows = list(
        db.scalars(
            select(RepositoryModel)
            .where(
                RepositoryModel.is_deleted.is_(False),
                RepositoryModel.canonical_name.ilike(like, escape="\\")
                | RepositoryModel.display_name.ilike(like, escape="\\")
                | RepositoryModel.provider_model_id.ilike(like, escape="\\"),
            )
            .order_by(
                (RepositoryModel.provider_model_id == text).desc(),
                RepositoryModel.input_cost.is_(None),
                func.length(RepositoryModel.canonical_name),
            )
            .limit(5)
        )
    )
    return rows[0] if rows else None


# Upstream modality spellings that count as document input (v1 api.json uses
# the generic "pdf"; v2 MIME spellings are accepted for forward-compat).
_OCR_INPUT_MODALITIES = {"pdf", "document", "file"}


def _is_text_modality(modality: str) -> bool:
    return modality == "text" or modality.startswith("text/")


def _is_ocr_modality(modality: str) -> bool:
    mod = modality.lower()
    return mod in _OCR_INPUT_MODALITIES or "pdf" in mod


def _upstream_model_signals(entry: RepositoryModel) -> tuple[str | None, list[str]]:
    """Explicit upstream capability signals for one repository row.

    Returns (model_type, input_modalities), both from the persisted
    models.dev payload (raw_source_payload) so new upstream fields work
    without a schema change. Never fabricates: empty/unknown upstream
    inputs come back empty (no fallback to the row's per-modality columns,
    which describe text-generation capability, not embedding/OCR).
    """
    raw = getattr(entry, "raw_source_payload", None) or {}
    info = raw.get("modelsdev") or {}
    if not isinstance(info, dict):
        info = {}
    raw_type = info.get("type")
    model_type = str(raw_type).strip().lower() if isinstance(raw_type, str) and raw_type.strip() else None
    modalities = info.get("modalities") or {}
    inputs = (
        [str(m).lower() for m in (modalities.get("input") or []) if isinstance(m, str)]
        if isinstance(modalities, dict)
        else []
    )
    # Explicit only (matches the backfill migration): empty/unknown upstream
    # inputs stay empty so embedding/OCR/rerank flags default False. The
    # text-generation flag in suggest_payload still falls back to the row's
    # own chat columns — which never imply embedding/OCR capability.
    return model_type, inputs


def suggest_payload(entry: RepositoryModel) -> dict[str, Any]:
    """Map a repository entry to AIModel create fields. Prices converted per-token -> per-1M."""
    from decimal import Decimal as _Decimal

    from tollms.models.registered_model import endpoint_enum, endpoint_wire

    def per_1m(value: Any) -> str:
        if value is None:
            return "0"
        return f"{(_Decimal(value) * 1_000_000):.12f}"

    # Endpoint-aware: primary/supported endpoints are wire paths; the legacy
    # endpoint_type mirrors the primary for older readers.
    primary = endpoint_wire(entry.primary_endpoint) or endpoint_wire(entry.endpoint_type) or "chat_completions"
    supported = list(entry.supported_endpoints or [primary])
    if primary not in supported:
        supported.insert(0, primary)
    legacy = endpoint_enum(primary)
    endpoints = set(supported)
    chat_capable = bool(entry.supports_chat) or bool(endpoints & {"responses", "chat_completions", "messages", "converse"})
    model_type, upstream_inputs = _upstream_model_signals(entry)
    is_embedding = model_type == "embedding" or "embeddings" in endpoints
    return {
        "model_id": entry.provider_model_id,
        "name": entry.display_name or entry.provider_model_id,
        "description": entry.description,
        "endpoint_type": legacy.value if legacy else "chat_completions",
        "primary_endpoint": primary,
        "supported_endpoints": supported,
        "repository_model_key": entry.model_key,
        "input_price": per_1m(entry.input_cost),
        "output_price": per_1m(entry.output_cost),
        "cache_read_price": per_1m(entry.cache_read_cost),
        "cache_write_price": per_1m(entry.cache_write_cost),
        "supports_text": chat_capable and entry.supports_text_input and entry.supports_text_output,
        "supports_vision": entry.supports_vision_input,
        "supports_audio_input": entry.supports_audio_input or "audio/transcriptions" in endpoints,
        "supports_audio_output": entry.supports_audio_output or "audio/speech" in endpoints,
        "supports_image_generation": entry.supports_image_output or "images/generations" in endpoints,
        "supports_tool_calling": entry.supports_tool_calling,
        "supports_reasoning": entry.supports_reasoning,
        "supports_embeddings": entry.supports_embeddings or "embeddings" in endpoints or model_type == "embedding",
        "supports_streaming": entry.supports_streaming and chat_capable,
        # V2 §1.5 distinct flags (explicit upstream statements only; the
        # supports_*_input columns above are unchanged). supports_vision
        # already covers image-understanding input — no duplicate flag.
        "supports_ocr_extraction": any(_is_ocr_modality(m) for m in upstream_inputs),
        "supports_text_embeddings": is_embedding and bool(upstream_inputs) and all(
            _is_text_modality(m) for m in upstream_inputs
        ),
        "supports_multimodal_embeddings": is_embedding
        and any(not _is_text_modality(m) for m in upstream_inputs),
        "supports_reranking": model_type == "reranking",
        # Extended composer capabilities live in model metadata (no extra
        # columns): video/files/caching plus the media rate card the cost
        # estimator reads. Image generation is also a first-class flag below.
        "metadata": {
            key: value
            for key, value in {
                "supports_video_input": entry.supports_video_input,
                "supports_files": False,
                "supports_responses": entry.supports_responses,
                "supports_image_editing": entry.supports_image_editing,
                "supports_video_generation": entry.supports_video_generation,
                "supports_prompt_caching": entry.supports_prompt_caching,
                "image_low_price": str(entry.image_low_price) if entry.image_low_price is not None else None,
                "image_medium_price": str(entry.image_medium_price)
                if entry.image_medium_price is not None
                else None,
                "image_high_price": str(entry.image_high_price)
                if entry.image_high_price is not None
                else None,
                "video_price_per_second": str(entry.video_price_per_second)
                if entry.video_price_per_second is not None
                else None,
            }.items()
            if value is not None
        },
        "context_window": entry.context_window,
        "max_output_tokens": entry.max_output_tokens,
        "release_date": entry.release_date,
        "reasoning_options": getattr(entry, "reasoning_options", None),
    }


def stats(db: Session) -> dict[str, Any]:
    """Repository dashboard aggregates: totals over live rows, per-provider
    active counts (top 50), and the latest sync run (or None)."""
    # One table scan for all four aggregates (FILTER) instead of four separate
    # COUNT scans; by_provider and last_run stay as their own queries.
    not_deleted = RepositoryModel.is_deleted.is_(False)
    total, active, deprecated, providers = db.execute(
        select(
            func.count().filter(not_deleted),
            func.count().filter(not_deleted, RepositoryModel.is_active.is_(True)),
            func.count().filter(not_deleted, RepositoryModel.is_deprecated.is_(True)),
            func.count(func.distinct(RepositoryModel.provider)).filter(not_deleted),
        )
    ).one()
    by_provider = {
        row[0]: row[1]
        for row in db.execute(
            select(RepositoryModel.provider, func.count())
            .where(RepositoryModel.is_deleted.is_(False), RepositoryModel.is_active.is_(True))
            .group_by(RepositoryModel.provider)
            .order_by(func.count().desc())
            .limit(50)
        )
    }
    last_run = db.scalars(select(SyncRun).order_by(SyncRun.created_at.desc()).limit(1)).first()
    return {
        "total_models": total,
        "active_models": active,
        "deprecated_models": deprecated,
        "providers_count": providers,
        "by_provider": by_provider,
        "last_sync": None
        if last_run is None
        else {
            "id": last_run.id,
            "status": last_run.status,
            "started_at": last_run.started_at,
            "finished_at": last_run.finished_at,
            "models_created": last_run.models_created,
            "models_updated": last_run.models_updated,
            "models_deactivated": last_run.models_deactivated,
            "errors_count": last_run.errors_count,
        },
    }
