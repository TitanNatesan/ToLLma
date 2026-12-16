"""Embedding registry CRUD (V2 Phase 3, 3.6; L1 owner scope).

Platform catalog + user/org BYOK rows: session-authenticated reads (platform
rows visible to all, owned rows to their owner only — 404 oracle
cross-owner); platform writes are platform-admin only, owned writes are
owner only. Rows are created via this API only (no hardcoded seed).
Deactivation (not delete) retires a model; hard delete is blocked while
mappings reference the row (409).
"""

from __future__ import annotations

import logging
import time
import uuid
from decimal import Decimal

from sqlalchemy import and_, or_, select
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
from tollms.services.embeddings.errors import (
    EmbeddingCapabilityError,
    EmbeddingDimensionError,
    EmbeddingModelUnavailableError,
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
from tollms.models.organization import Membership, MembershipState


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
        "owner_user_id": row.owner_user_id, "owner_org_id": row.owner_org_id,
        "provider_id": row.provider_id,
        "credential_secret_id": row.credential_secret_id,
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


def _is_platform(row: EmbeddingModel) -> bool:
    """Platform row: both owner columns NULL (admin-managed, server deploy)."""
    return row.owner_user_id is None and row.owner_org_id is None


def _member_org_ids(db: Session, user_id: uuid.UUID) -> list[uuid.UUID]:
    """Org ids where `user_id` holds ACTIVE membership (404-oracle reads)."""
    return list(
        db.scalars(
            select(Membership.org_id).where(
                Membership.user_id == user_id,
                Membership.is_deleted.is_(False),
                Membership.state == MembershipState.ACTIVE.value,
            )
        )
    )


def is_visible_to(db: Session, row: EmbeddingModel,
                  user_id: uuid.UUID) -> bool:
    """Pin/read gate: platform rows are visible to all; owned rows only to
    their owner (user match or ACTIVE org membership)."""
    if _is_platform(row):
        return True
    if row.owner_user_id is not None:
        return row.owner_user_id == user_id
    return row.owner_org_id in _member_org_ids(db, user_id)


def _require_owner(db: Session, row: EmbeddingModel,
                   user_id: uuid.UUID | None) -> None:
    """Owner-only write gate. Cross-owner (and anonymous) is a 404 oracle."""
    if user_id is None or not is_visible_to(db, row, user_id):
        raise NotFoundError("embedding model not found")
    if _is_platform(row):
        raise ForbiddenError(
            "platform embedding models are managed by platform admins")


def _validate_owned_refs(
    db: Session, *, owner_user_id: uuid.UUID | None,
    owner_org_id: uuid.UUID | None, provider_id: uuid.UUID | None,
    credential_secret_id: uuid.UUID | None, user_id: uuid.UUID,
) -> None:
    """Owned rows reference the owner's own provider credential: the provider
    (when set) must be visible to the caller and the vault secret must live
    in the row's exact scope. All mismatches are 404-oracle or 422."""
    if credential_secret_id is None:
        raise ValidationError(
            "owned embedding models require credential_secret_id")
    if provider_id is not None:
        from tollms.api.providers import service as providers_service

        providers_service.get_provider(db, provider_id, user_id)
    from tollms.api.agents import service as agents_service
    from tollms.services.secrets import resolution as secrets_engine

    secret = agents_service.get_secret(db, credential_secret_id, user_id)
    secrets_engine.assert_secret_scope(
        secret, owner_user_id=owner_user_id, owner_org_id=owner_org_id)


def create_model(db: Session, data: EmbeddingModelIn, *,
                 user_id: uuid.UUID | None = None,
                 is_admin: bool = False) -> dict:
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
    owner_user_id, owner_org_id = _resolve_owner_create(
        db, data, user_id, is_admin)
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
        owner_user_id=owner_user_id, owner_org_id=owner_org_id,
        provider_id=data.provider_id,
        credential_secret_id=data.credential_secret_id,
    )
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ConflictError(f"embedding model {data.model_key!r} is already registered") from None
    db.refresh(row)
    return _read(row)


def _resolve_owner_create(db: Session, data: EmbeddingModelIn,
                          user_id: uuid.UUID | None,
                          is_admin: bool) -> tuple:
    """Owner split for create: platform rows need admin; owned rows need a
    self-owned claim plus an in-scope provider credential."""
    owner_user_id, owner_org_id = data.owner_user_id, data.owner_org_id
    if owner_user_id is not None and owner_org_id is not None:
        raise ValidationError("set exactly one of owner_user_id, owner_org_id")
    if owner_user_id is None and owner_org_id is None:
        if not is_admin:
            raise ForbiddenError(
                "platform embedding models are managed by platform admins")
        if data.provider_id is not None or data.credential_secret_id is not None:
            raise ValidationError(
                "platform rows keep server-side deployment_ref; "
                "provider_id/credential_secret_id are for owned rows only")
        return None, None
    if user_id is None:
        raise ValidationError("owned rows require an authenticated caller")
    if owner_user_id is not None and owner_user_id != user_id:
        raise ValidationError("owner_user_id must be your own id")
    if owner_org_id is not None:
        from tollms.api.orgs.common.guards import _member_org

        _member_org(db, owner_org_id, user_id)  # 404-oracle for strangers
    _validate_owned_refs(
        db, owner_user_id=owner_user_id, owner_org_id=owner_org_id,
        provider_id=data.provider_id,
        credential_secret_id=data.credential_secret_id, user_id=user_id)
    return owner_user_id, owner_org_id


def list_models(db: Session, *, user_id: uuid.UUID | None = None,
                is_admin: bool = False) -> list[dict]:
    stmt = select(EmbeddingModel).order_by(EmbeddingModel.model_key)
    if user_id is not None and not is_admin:
        org_ids = _member_org_ids(db, user_id)
        visible: list = [
            and_(EmbeddingModel.owner_user_id.is_(None),
                 EmbeddingModel.owner_org_id.is_(None)),
            EmbeddingModel.owner_user_id == user_id,
        ]
        if org_ids:
            visible.append(EmbeddingModel.owner_org_id.in_(org_ids))
        stmt = stmt.where(or_(*visible))
    rows = list(db.scalars(stmt))
    return [_read(row) for row in rows]


def get_model(db: Session, model_id: uuid.UUID, *,
              user_id: uuid.UUID | None = None,
              is_admin: bool = False) -> dict:
    row = db.get(EmbeddingModel, model_id)
    if row is None:
        raise NotFoundError("embedding model not found")
    if user_id is not None and not is_admin \
            and not is_visible_to(db, row, user_id):
        raise NotFoundError("embedding model not found")
    return _read(row)


def get_model_by_key(db: Session, model_key: str) -> dict:
    row = db.scalar(select(EmbeddingModel).where(EmbeddingModel.model_key == model_key))
    if row is None:
        raise NotFoundError(f"embedding model {model_key!r} not found")
    return _read(row)


IDENTITY_FIELDS = ("dimensions", "metric", "encoding_format", "modalities",
                   "query_prefix", "doc_prefix", "normalize")


def patch_model(db: Session, model_id: uuid.UUID, data: EmbeddingModelPatch, *,
                user_id: uuid.UUID | None = None,
                is_admin: bool = False) -> dict:
    row = db.get(EmbeddingModel, model_id)
    if row is None:
        raise NotFoundError("embedding model not found")
    if _is_platform(row):
        if not is_admin:
            raise ForbiddenError(
                "platform embedding models are managed by platform admins")
    else:
        _require_owner(db, row, user_id)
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
    if _is_platform(row):
        if patch.get("provider_id") is not None \
                or patch.get("credential_secret_id") is not None:
            raise ValidationError(
                "platform rows keep server-side deployment_ref; "
                "provider_id/credential_secret_id are for owned rows only")
    elif (patch.get("provider_id") is not None
            or patch.get("credential_secret_id") is not None):
        new_provider = (patch["provider_id"] if patch.get("provider_id") is not None
                        else row.provider_id)
        new_secret = (patch["credential_secret_id"]
                      if patch.get("credential_secret_id") is not None
                      else row.credential_secret_id)
        assert user_id is not None  # _require_owner above 404s otherwise
        _validate_owned_refs(
            db, owner_user_id=row.owner_user_id, owner_org_id=row.owner_org_id,
            provider_id=new_provider, credential_secret_id=new_secret,
            user_id=user_id)
        if patch.get("provider_id") is not None:
            row.provider_id = patch["provider_id"]
        if patch.get("credential_secret_id") is not None:
            row.credential_secret_id = patch["credential_secret_id"]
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

def delete_model(db: Session, model_id: uuid.UUID, *,
                 user_id: uuid.UUID | None = None,
                 is_admin: bool = False) -> None:
    """Hard delete only when nothing references the row (else 409)."""
    row = db.get(EmbeddingModel, model_id)
    if row is None:
        raise NotFoundError("embedding model not found")
    if _is_platform(row):
        if not is_admin:
            raise ForbiddenError(
                "platform embedding models are managed by platform admins")
    else:
        _require_owner(db, row, user_id)
    if _has_refs(db, row.id):
        raise ConflictError(
            "embedding model has live mappings; deactivate via status instead")
    db.delete(row)
    db.commit()


def resolve_embedding_credentials(db: Session, model_id: uuid.UUID, *,
                                  actor_user_id: uuid.UUID) -> dict:
    """Executor-only credential resolution for one registry row.

    Platform rows are unchanged (server-side ``deployment_ref``, no secret).
    Owned rows resolve their vault secret via the secrets engine (material in
    memory only, audit event appended, never logged); cross-owner is a 404
    oracle. Returns material + pointers, never persists anything.
    """
    row = db.get(EmbeddingModel, model_id)
    if row is None:
        raise NotFoundError("embedding model not found")
    if _is_platform(row):
        return {"scope": "platform", "deployment_ref": row.deployment_ref,
                "provider_id": None, "material": None}
    _require_owner(db, row, actor_user_id)
    if row.credential_secret_id is None:
        raise ValidationError("owned embedding model has no credential")
    from tollms.services.secrets import resolution as secrets_engine

    material = secrets_engine.resolve_secret_material(
        db, secret_id=row.credential_secret_id, actor_user_id=actor_user_id,
        purpose={"action": "embedding",
                 "embedding_model_id": str(row.id)})
    return {"scope": ("org" if row.owner_org_id is not None else "user"),
            "provider_id": row.provider_id, "material": material}


logger = logging.getLogger(__name__)


async def test_embedding(
    db: Session,
    model_key: str,
    text: str,
    *,
    user_id: str | None = None,
    embd_client_factory=None,
) -> dict:
    """Session-authed single-text probe (provider UI "test embedding" button).

    Same path as real embeds: the probe goes through the separate ``embd``
    service over HTTP (``EmbdClient`` with the server-side internal token) —
    explicit selection, unknown keys 404, inactive/unverified 503,
    non-text-capable 422, never falling back to another space. Returns dims +
    latency only; vectors and ``deployment_ref`` never leave this function.

    Gates: session auth (router-level ``require_active_user``) + fixed char
    cap (schema) + per-user probe throttle (30/min, Valkey fixed-window: 429
    past the cap, 503 fail-closed when Valkey cannot be evaluated) +
    user-scope pool-cap check (fail-closed: an unreadable pool position
    denies with 503, a breached pool denies with 403) + usage log below.
    Full key-policy budget holds stay on the real generation path (gateway
    dispatch); this probe never spends it cannot see.
    """
    from tollms.core import rate_limit as rate_limit_engine
    from tollms.services.budgets import pools as pools_engine
    from tollms.services.cache import keys as cache_keys
    from tollms.services.embeddings.client import EmbdClient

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
    row = db.scalar(
        select(EmbeddingModel).where(EmbeddingModel.model_key == model_key))
    if row is None:
        raise NotFoundError(f"embedding model {model_key!r} not found")
    if user_id is not None:
        try:
            scope_uid = uuid.UUID(str(user_id))
        except (ValueError, AttributeError, TypeError):
            scope_uid = None
        if scope_uid is None or not is_visible_to(db, row, scope_uid):
            raise NotFoundError(f"embedding model {model_key!r} not found")
    if not row.is_active or row.dimensions is None:
        raise EmbeddingModelUnavailableError(
            f"embedding model {model_key!r} is not servable")
    modalities = row.modalities or ["text"]
    supports_text = "text" in modalities or bool(
        getattr(row, "supports_text_embeddings", False))
    if not supports_text:
        raise EmbeddingCapabilityError(
            f"embedding model {model_key!r} does not support text embeddings")
    from tollms.services.embeddings import executor as embedding_executor

    _ = EmbdClient  # local import seam kept for compatibility/monkeypatching
    client = embd_client_factory() if embd_client_factory else None
    start = time.perf_counter()
    try:
        vectors = await embedding_executor.embed_texts(
            db, row, [cleaned], kind="query", client=client)
    except EmbeddingDimensionError:
        logger.warning("embedding probe: dims mismatch for %r", model_key)
        raise EmbeddingModelUnavailableError("embedding service unavailable") from None
    latency_ms = (time.perf_counter() - start) * 1000
    # Shared executor already validated exact shape/registry dims.
    dims = len(vectors[0]) if vectors else None
    if not isinstance(dims, int) or isinstance(dims, bool):
        logger.warning("embedding probe: malformed shape from %r", model_key)
        raise EmbeddingModelUnavailableError("embedding service unavailable")
    if dims != row.dimensions:
        logger.warning("embedding probe: dims %s != registry dims %s (%r)",
                       dims, row.dimensions, model_key)
        raise EmbeddingModelUnavailableError("embedding service unavailable")
    # Usage log (audit trail for the session-gated probe; no PII beyond ids).
    logger.info(
        "embedding test user_id=%s model_key=%s dims=%d latency_ms=%.1f",
        user_id, model_key, dims, latency_ms,
    )
    return {"dims": dims, "latency_ms": latency_ms, "model_key": model_key}
