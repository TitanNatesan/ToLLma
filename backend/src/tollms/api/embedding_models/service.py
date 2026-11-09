"""Embedding registry CRUD (V2 Phase 3, 3.6).

Global platform catalog: session-authenticated read-all; rows are created
via this API only (no hardcoded seed). Deactivation (not delete) retires a
model; hard delete is blocked while mappings reference the row (409).
"""

from __future__ import annotations

import logging
import time
import uuid
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tollms.api.embedding_models.schemas import EmbeddingModelIn, EmbeddingModelPatch
from tollms.core.config import get_settings
from tollms.core.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from tollms.models.embedding_mappings import (
    KbChunkEmbedding,
    KbEmbeddingMigration,
    MemoryFactEmbedding,
)
from tollms.models.embedding_models import (
    ACTIVE,
    DEPRECATED,
    DISABLED,
    EmbeddingModel,
)


VALID_PROVIDERS = ("local", "external")
VALID_METRICS = ("cosine", "dot")
VALID_ENCODINGS = ("float", "base64")
VALID_SCOPES = ("platform", "org")
VALID_STATUSES = (ACTIVE, DEPRECATED, DISABLED)


def platform_default_key() -> str:
    """Platform default model key, resolved from config (never a seed)."""
    return get_settings().embedding_platform_default


def _read(row: EmbeddingModel) -> dict:
    return {
        "id": row.id, "model_key": row.model_key, "provider": row.provider,
        "version": row.version, "deployment_ref": row.deployment_ref,
        "dimensions": row.dimensions, "modalities": list(row.modalities or []),
        "metric": row.metric, "encoding_format": row.encoding_format,
        "query_prefix": row.query_prefix, "doc_prefix": row.doc_prefix,
        "normalize": row.normalize, "max_input_chars": row.max_input_chars,
        "max_batch": row.max_batch, "scope": row.scope, "status": row.status,
        "is_active": row.is_active,
        "price_per_million": row.price_per_million,
        "created_at": row.created_at, "updated_at": row.updated_at,
    }


def _validate_modalities(value: list[str] | None) -> list[str]:
    if not value:
        raise ValidationError("modalities must list at least one modality")
    for entry in value:
        if not isinstance(entry, str) or not entry.strip():
            raise ValidationError(f"invalid modality: {entry!r}")
    return [entry.strip() for entry in value]


def create_model(db: Session, data: EmbeddingModelIn) -> dict:
    if data.provider not in VALID_PROVIDERS:
        raise ValidationError(f"unknown provider: {data.provider!r}")
    if data.metric not in VALID_METRICS:
        raise ValidationError(f"unknown metric: {data.metric!r}")
    if data.encoding_format not in VALID_ENCODINGS:
        raise ValidationError(f"unknown encoding_format: {data.encoding_format!r}")
    if data.scope not in VALID_SCOPES:
        raise ValidationError(f"unknown scope: {data.scope!r}")
    if data.status not in VALID_STATUSES:
        raise ValidationError(f"unknown status: {data.status!r}")
    if data.status == ACTIVE and data.dimensions is None:
        raise ValidationError("activating a model requires verified dimensions")
    row = EmbeddingModel(
        model_key=data.model_key.strip(), provider=data.provider,
        version=data.version, deployment_ref=data.deployment_ref,
        dimensions=data.dimensions,
        modalities=_validate_modalities(data.modalities or ["text"]),
        metric=data.metric, encoding_format=data.encoding_format,
        query_prefix=data.query_prefix, doc_prefix=data.doc_prefix,
        normalize=data.normalize, max_input_chars=data.max_input_chars,
        max_batch=data.max_batch, scope=data.scope, status=data.status,
        price_per_million=data.price_per_million,
    )
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ConflictError(f"embedding model {data.model_key!r} is already registered") from None
    db.refresh(row)
    return _read(row)


def list_models(db: Session) -> list[dict]:
    rows = list(db.scalars(select(EmbeddingModel).order_by(EmbeddingModel.model_key)))
    return [_read(row) for row in rows]


def get_model(db: Session, model_id: uuid.UUID) -> dict:
    row = db.get(EmbeddingModel, model_id)
    if row is None:
        raise NotFoundError("embedding model not found")
    return _read(row)


def get_model_by_key(db: Session, model_key: str) -> dict:
    row = db.scalar(select(EmbeddingModel).where(EmbeddingModel.model_key == model_key))
    if row is None:
        raise NotFoundError(f"embedding model {model_key!r} not found")
    return _read(row)


IDENTITY_FIELDS = ("dimensions", "metric", "encoding_format", "modalities",
                   "query_prefix", "doc_prefix", "normalize")


def patch_model(db: Session, model_id: uuid.UUID, data: EmbeddingModelPatch) -> dict:
    row = db.get(EmbeddingModel, model_id)
    if row is None:
        raise NotFoundError("embedding model not found")
    patch = data.model_dump(exclude_unset=True)
    if _identity_changed(row, patch) and _has_refs(db, row.id):
        raise ConflictError(
            "embedding identity is immutable once mappings exist; "
            "register a new model and move traffic via the "
            "dual-write/cutover migration flow instead")
    for field in ("metric", "encoding_format", "scope", "status"):
        if patch.get(field) is None:
            continue
        valid = {"metric": VALID_METRICS, "encoding_format": VALID_ENCODINGS,
                 "scope": VALID_SCOPES, "status": VALID_STATUSES}[field]
        if patch[field] not in valid:
            raise ValidationError(f"unknown {field}: {patch[field]!r}")
        setattr(row, field, patch[field])
    if "modalities" in patch and patch["modalities"] is not None:
        row.modalities = _validate_modalities(patch["modalities"])
    for field in ("deployment_ref", "dimensions", "query_prefix", "doc_prefix",
                  "normalize", "max_input_chars", "max_batch", "price_per_million"):
        if field in patch and patch[field] is not None:
            setattr(row, field, patch[field])
    if row.status == ACTIVE and row.dimensions is None:
        raise ValidationError("activating a model requires verified dimensions")
    db.commit()
    db.refresh(row)
    return _read(row)


def _has_refs(db: Session, model_id: uuid.UUID) -> bool:
    """True when any embedding space or migration references this model."""
    return (
        db.scalar(select(KbChunkEmbedding.id).where(
            KbChunkEmbedding.embedding_model_id == model_id)) is not None
        or db.scalar(select(MemoryFactEmbedding.id).where(
            MemoryFactEmbedding.embedding_model_id == model_id)) is not None
        or db.scalar(select(KbEmbeddingMigration.id).where(
            (KbEmbeddingMigration.from_model_id == model_id)
            | (KbEmbeddingMigration.to_model_id == model_id))) is not None
    )


def _identity_changed(row: EmbeddingModel, patch: dict) -> bool:
    """True when the patch alters the embedding space identity."""
    for field in IDENTITY_FIELDS:
        if field not in patch or patch[field] is None:
            continue
        current = getattr(row, field)
        wanted = patch[field]
        if field == "modalities":
            wanted, current = list(wanted), list(current or [])
        if wanted != current:
            return True
    return False

def delete_model(db: Session, model_id: uuid.UUID) -> None:
    """Hard delete only when nothing references the row (else 409)."""
    row = db.get(EmbeddingModel, model_id)
    if row is None:
        raise NotFoundError("embedding model not found")
    if _has_refs(db, row.id):
        raise ConflictError(
            "embedding model has live mappings; deactivate via status instead")
    db.delete(row)
    db.commit()


logger = logging.getLogger(__name__)


async def test_embedding(
    db: Session,
    model_key: str,
    text: str,
    *,
    user_id: str | None = None,
    adapter_factory=None,
) -> dict:
    """Session-authed single-text probe (provider UI "test embedding" button).

    Same path as real embeds: DB rows seed an InMemoryRegistry and
    ``EmbeddingService`` resolves via ``resource_pin`` (explicit selection —
    unknown keys 404, inactive/unverified 503, non-text-capable 422, never
    falling back to another space). Returns dims + latency only; vectors and
    ``deployment_ref`` never leave this function.

    Gates: session auth (router-level ``require_active_user`` — rows are a
    platform-global catalog with no owner column, so the read perm IS an
    active session, same as list/get) + fixed char cap (schema) + per-user
    probe throttle (30/min, Valkey fixed-window: 429 past the cap, 503
    fail-closed when Valkey cannot be evaluated) + user-scope pool-cap check
    (fail-closed: an unreadable pool position denies with 503, a breached
    pool denies with 403) + usage log below. Full key-policy budget holds
    stay on the real generation path (gateway dispatch); this probe never
    spends it cannot see.
    """
    from tollms.api.embd import service as embd_service
    from tollms.core import rate_limit as rate_limit_engine
    from tollms.services.budgets import pools as pools_engine
    from tollms.services.cache import keys as cache_keys
    from tollms.services.embeddings.service import EmbeddingService

    await rate_limit_engine.check_fixed_window(
        key=cache_keys.auth_rate_limit("embd_probe", str(user_id or "anon")),
        limit=30, window_seconds=60, scope="embd_probe")
    if user_id is not None:
        try:
            probe_uid = uuid.UUID(str(user_id))
        except (ValueError, AttributeError, TypeError):
            probe_uid = None
        if probe_uid is not None:
            try:
                hit = pools_engine.check_pools_closed(
                    db, user_id=probe_uid, estimated_cost=Decimal("0.01"))
            except Exception:
                logger.warning("embedding probe: pool check failed (fail-closed)",
                               exc_info=True)
                from tollms.core.exceptions import ServiceUnavailableError

                raise ServiceUnavailableError(
                    "budget pool check unavailable") from None
            if hit is not None:
                raise ForbiddenError(hit[0])

    cleaned = text.strip()
    if not cleaned:
        raise ValidationError("text must not be blank")
    registry = embd_service.InMemoryRegistry(list_models(db))
    engine = EmbeddingService(
        registry,
        adapter_factory or embd_service.default_adapter_factory,
        platform_default=platform_default_key(),
    )
    start = time.perf_counter()
    result = await engine.embed_texts([cleaned], kind="query", resource_pin=model_key)
    latency_ms = (time.perf_counter() - start) * 1000
    # Usage log (audit trail for the session-gated probe; no PII beyond ids).
    logger.info(
        "embedding test user_id=%s model_key=%s dims=%d latency_ms=%.1f",
        user_id, result.model_key, result.dimensions, latency_ms,
    )
    return {"dims": result.dimensions, "latency_ms": latency_ms,
            "model_key": result.model_key}
