"""S3 internal seam: key-context compile for S1 (Stage 1, same-process).

Contract: INTER_SERVICE_CONTRACTS §8 (KeyContext + KeyPolicy + ModelPermission,
cache `CONTEXT_TTL_SECONDS = 30`, tombstones +60s). Thin wrapper over
`services.api_keys.keys.authenticate` — TTL, tombstone, 404-oracle and
fail-polarity semantics are the service's, unchanged.

Unknown/revoked key -> 404-oracle (S1 maps to 401 upstream, never 403);
disabled/expired/owner-blocked key -> 200 with context (S1 maps to 403).

# STAGE1-SEAM: same-process callers only. The HTTP cut (S1-06+) must add
X-Service-Name/Version caller checks per §3 and must NOT accept raw secrets
(credential_ref per ADR-11, pending human approval).
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from tollms.core.deps import get_db
from tollms.core.exceptions import NotFoundError, ValidationError
from tollms.models.api_key import ApiKey
from tollms.models.user import User
from tollms.services.api_keys import keys as key_engine

logger = logging.getLogger(__name__)

internal_router = APIRouter(prefix="/internal/v1", tags=["internal"])


class KeyPolicyOut(BaseModel):
    max_budget_usd: Decimal | None = None
    budget_reset_days: int | None = None
    expires_at: datetime | None = None
    rpm: int | None = None
    rph: int | None = None
    rpd: int | None = None
    tpm: int | None = None
    tpd: int | None = None
    daily_spend_limit: Decimal | None = None
    monthly_spend_limit: Decimal | None = None


class ModelPermissionOut(BaseModel):
    provider_id: uuid.UUID | None = None
    model_id: uuid.UUID | None = None
    enabled: bool = True
    max_budget: Decimal | None = None
    rpm: int | None = None
    tpm: int | None = None


class KeyContextOut(BaseModel):
    key_id: uuid.UUID
    user_id: uuid.UUID
    name: str
    key_prefix: str
    enabled: bool
    expires_at: datetime | None = None
    org_id: uuid.UUID | None = None
    policy: KeyPolicyOut = KeyPolicyOut()
    model_permissions: list[ModelPermissionOut] = []
    allow_rules: list[str] = []
    deny_rules: list[str] = []
    owner_is_active: bool = True
    owner_is_deleted: bool = False
    owner_pending_deletion: bool = False


def _serialize(ctx: key_engine.KeyContext) -> KeyContextOut:
    return KeyContextOut(
        key_id=ctx.key_id,
        user_id=ctx.user_id,
        name=ctx.name,
        key_prefix=ctx.key_prefix,
        enabled=ctx.enabled,
        expires_at=ctx.expires_at,
        org_id=ctx.org_id,
        policy=KeyPolicyOut(
            max_budget_usd=ctx.policy.max_budget_usd,
            budget_reset_days=ctx.policy.budget_reset_days,
            expires_at=ctx.policy.expires_at,
            rpm=ctx.policy.rpm,
            rph=ctx.policy.rph,
            rpd=ctx.policy.rpd,
            tpm=ctx.policy.tpm,
            tpd=ctx.policy.tpd,
            daily_spend_limit=ctx.policy.daily_spend_limit,
            monthly_spend_limit=ctx.policy.monthly_spend_limit,
        ),
        model_permissions=[
            ModelPermissionOut(
                provider_id=p.provider_id,
                model_id=p.model_id,
                enabled=p.enabled,
                max_budget=p.max_budget,
                rpm=p.rpm,
                tpm=p.tpm,
            )
            for p in ctx.model_permissions
        ],
        allow_rules=list(ctx.allow_rules),
        deny_rules=list(ctx.deny_rules),
        owner_is_active=ctx.owner_is_active,
        owner_is_deleted=ctx.owner_is_deleted,
        owner_pending_deletion=ctx.owner_pending_deletion,
    )


@internal_router.get("/key-context", response_model=KeyContextOut)
def read_key_context(
    db: Session = Depends(get_db),
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
) -> KeyContextOut:
    """Compile a key to its KeyContext (§8). 404-oracle when unknown."""
    raw = key_engine.parse_bearer(authorization, x_api_key)
    ctx = key_engine.authenticate(db, raw or "")
    if ctx is None:
        # 404-oracle: unknown, revoked (tombstoned) and org-lapsed keys are
        # indistinguishable here, exactly as on the public paths.
        raise NotFoundError("unknown key")
    return _serialize(ctx)


_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


class KeyHashIn(BaseModel):
    key_hash: str


@internal_router.post("/key-context", response_model=KeyContextOut | None)
def read_key_context_by_hash(body: KeyHashIn, db: Session = Depends(get_db)) -> KeyContextOut | None:
    """KeyContext by sha256 hash (Stage-2 form spoken by `services/clients/s3`).

    Hash-on-wire never moves raw secrets. Hit -> 200 context; miss ->
    200 null (the S1 client maps falsy to 401 upstream); malformed hash ->
    422. Tombstone, 30s TTL, org-liveness and owner-verdict semantics mirror
    `authenticate` exactly — same helpers, no parallel logic.
    """
    from tollms.services.cache.manager import cache_get_sync, cache_set_sync

    key_hash = (body.key_hash or "").strip().lower()
    if not _HASH_RE.fullmatch(key_hash):
        raise ValidationError("key_hash must be a sha256 hex digest")
    if key_engine._is_tombstoned(key_hash):  # noqa: SLF001 (S3-owned seam)
        return None
    cached = cache_get_sync(key_engine._cache_key(key_hash))  # noqa: SLF001
    if isinstance(cached, dict):
        try:
            ctx = key_engine._context_from_cache(cached)  # noqa: SLF001
        except Exception:
            logger.warning("internal key-context cache decode failed", exc_info=True)
        else:
            if ctx.org_id is not None and not key_engine._assignee_active(  # noqa: SLF001
                db, ctx.org_id, ctx.user_id
            ):
                return None
            return _serialize(ctx)
    key = db.scalar(
        select(ApiKey)
        .where(ApiKey.key_hash == key_hash, ApiKey.is_deleted.is_(False))
        .options(
            selectinload(ApiKey.policy),
            selectinload(ApiKey.ip_rules),
            selectinload(ApiKey.model_permissions),
        )
    )
    if key is None:
        return None
    owner = db.get(User, key.user_id)
    if owner is None:
        return None
    if key.org_id is not None and not key_engine._assignee_active(  # noqa: SLF001
        db, key.org_id, key.user_id
    ):
        return None
    ctx = key_engine.compile_context(key, owner)
    try:
        cache_set_sync(
            key_engine._cache_key(key_hash),  # noqa: SLF001
            key_engine._context_to_cache(ctx),  # noqa: SLF001
            ttl=key_engine.CONTEXT_TTL_SECONDS,
        )
    except Exception:
        logger.warning("internal key-context cache write failed", exc_info=True)
    return _serialize(ctx)
