"""platform internal seam: key-context compile (POST by hash, same-process).

Contract: INTER_SERVICE_CONTRACTS §8 (KeyContext + KeyPolicy + ModelPermission,
cache `CONTEXT_TTL_SECONDS = 30`, tombstones +60s). Thin wrapper over
`services.api_keys.keys.authenticate` — TTL, tombstone, 404-oracle and
fail-polarity semantics are the service's, unchanged.

Unknown/revoked key -> 404-oracle (gateway maps to 401 upstream, never 403);
disabled/expired/owner-blocked key -> 200 with context (gateway maps to 403).

# SEAM: same-process callers only. N-01 caller checks done
(gateway-only mint, provider-runtime-only redeem/resolve; 403 otherwise;
CUTOVER remainder is mTLS only) and must NOT accept raw secrets
(credential_ref per ADR-11, pending human approval).
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from tollms.api.internal_auth import (
    GATEWAY_SERVICE,
    PROVIDER_RUNTIME_SERVICE,
    identity_allowed,
    normalize_request_id,
    require_gateway_service,
    require_provider_runtime_service,
)
from tollms.core.deps import get_db
from tollms.api.keys.schemas import CredentialRedeemIn, CredentialRedeemOut
from tollms.core.exceptions import (
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from tollms.models.api_key import ApiKey
from tollms.models.user import User
from tollms.services.api_keys import keys as key_engine
from tollms.services.ledger.seams import (
    CREDENTIAL_REF_PREFIX as CREDENTIAL_REF_PREFIX,
    CREDENTIAL_REF_TTL_SECONDS as CREDENTIAL_REF_TTL_SECONDS,
    CREDREF_CACHE_PREFIX as CREDREF_CACHE_PREFIX,
    consume_credential_ref,
    credref_cache_key as credref_cache_key,
    mint_credential_ref,
    read_provider_material,
)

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
    org_max_spend_usd: Decimal | None = None


def _serialize(ctx: key_engine.KeyContext, db: Session) -> KeyContextOut:
    # Live org spend cap, read per request exactly like `key_policy.org_cap_usd`
    # (None for personal keys or uncapped orgs; fail-open on lookup error).
    from tollms.services.gateway.key_policy import org_cap_usd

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
        org_max_spend_usd=org_cap_usd(db, ctx),
    )


_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


class KeyHashIn(BaseModel):
    key_hash: str


@internal_router.post("/key-context", response_model=KeyContextOut | None)
def read_key_context_by_hash(
    body: KeyHashIn,
    _: None = Depends(require_gateway_service),
    db: Session = Depends(get_db),
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> KeyContextOut | None:
    """KeyContext by sha256 hash (HTTP-cut form spoken by `services/clients/platform`).

    Hash-on-wire never moves raw secrets. Hit -> 200 context; miss ->
    200 null (the gateway client maps falsy to 401 upstream); malformed hash ->
    422. Tombstone, 30s TTL, org-liveness and owner-verdict semantics mirror
    `authenticate` exactly — same helpers, no parallel logic.
    """
    from tollms.services.cache.manager import cache_get_sync, cache_set_sync

    if x_request_id is not None:
        normalize_request_id(x_request_id, required=True)
    key_hash = (body.key_hash or "").strip().lower()
    if not _HASH_RE.fullmatch(key_hash):
        raise ValidationError("key_hash must be a sha256 hex digest")
    tombstoned = key_engine._is_tombstoned(key_hash)  # noqa: SLF001 (platform-owned seam)
    if tombstoned is None or tombstoned:  # fail-closed: None = indeterminate read -> deny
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
            return _serialize(ctx, db)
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
    return _serialize(ctx, db)


# --- N-01 caller allow-list (CLOSES the any-holder-mint gap; no mTLS, no
# insecure fallback) -----------------------------------------------------------
# Prefix shape mirrors the provider-runtime invoke gate
# (apps/runtime_app/auth.py: gateway only); the broker side
# splits it by route: only gateway callers may mint, only provider-runtime
# callers may redeem/resolve. Missing or unknown X-Service-Name -> 403
# (distinct from 401 bad-token / 503 unconfigured, which
# `require_internal_auth` raises first — it stays the earlier Depends).
MINT_CALLERS = frozenset({GATEWAY_SERVICE})
CREDENTIAL_CALLERS = frozenset({PROVIDER_RUNTIME_SERVICE})
# Legacy names kept for import compatibility; semantics are exact service names.
MINT_CALLER_PREFIXES = tuple(sorted(MINT_CALLERS))
CREDENTIAL_CALLER_PREFIXES = tuple(sorted(CREDENTIAL_CALLERS))


def _check_caller(identity: str | None, *, allowed: tuple[str, ...] | frozenset[str],
                  route: str) -> None:
    if not identity_allowed(identity, allowed):
        raise ForbiddenError(
            f"{route} caller must identify as one of "
            f"{sorted(allowed)} (got {identity!r})"
        )


async def require_mint_caller(
    x_service_name: str | None = Header(default=None),
) -> None:
    """N-01: `/credential-mint` accepts gateway callers only (403 otherwise)."""
    _check_caller(x_service_name, allowed=MINT_CALLERS, route="credential-mint")


async def require_credential_caller(
    x_service_name: str | None = Header(default=None),
) -> None:
    """N-01: redeem/resolve accept provider-runtime callers only (403 otherwise)."""
    _check_caller(
        x_service_name, allowed=CREDENTIAL_CALLERS,
        route="credential redeem/resolve",
    )


class CredentialMintIn(BaseModel):
    provider_id: uuid.UUID
    request_id: str = Field(min_length=1)
    purpose: str = Field(min_length=1)


class CredentialMintOut(BaseModel):
    credential_ref: str
    expires_at: datetime


@internal_router.post("/credential-mint", response_model=CredentialMintOut)
async def mint_credential(
    body: CredentialMintIn,
    _: None = Depends(require_gateway_service),
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> CredentialMintOut:
    """Mint one single-use credential ref (60s TTL). Gateway callers only
    (N-01: `X-Service-Name: gateway*`, else 403). Purpose-only
    audit log: never secret material, never the ref value."""
    header_rid = (normalize_request_id(x_request_id, required=True)
                  if x_request_id is not None else None)
    body_rid = normalize_request_id(body.request_id, required=True)
    if header_rid is not None and body_rid != header_rid:
        raise ValidationError("request_id must match X-Request-ID")
    ref, expires_at = await mint_credential_ref(
        body.provider_id, request_id=body_rid,
    )
    logger.info(
        "credential.mint request_id=%s purpose=%s", body.request_id, body.purpose,
    )
    return CredentialMintOut(credential_ref=ref, expires_at=expires_at)


@internal_router.post("/credential/redeem", response_model=CredentialRedeemOut)
async def redeem_credential(
    body: CredentialRedeemIn,
    _: None = Depends(require_provider_runtime_service),
    db: Session = Depends(get_db),
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> CredentialRedeemOut:
    """Redeem one single-use credential ref (atomic GETDEL, request-bound).

    Miss (unknown/expired/already-redeemed/store-down) -> 404; request
    binding mismatch -> 403 (caller identity mismatch -> 403 via the N-01 gate
    below, before the store is touched). On hit the provider row is read and its
    credentials decrypted server-side via the canonical path. Purpose-only
    audit log: never secret material, never args, never the ref value.
    Auth is `require_internal_auth` plus the N-01 provider-runtime caller
    gate (`X-Service-Name: provider-runtime*`, else 403; CUTOVER
    remainder is mTLS only).
    """
    header_rid = (normalize_request_id(x_request_id, required=True)
                  if x_request_id is not None else None)
    body_rid = normalize_request_id(body.request_id, required=True)
    if header_rid is not None and body_rid != header_rid:
        raise ValidationError("request_id must match X-Request-ID")
    raw = (body.credential_ref or "").strip()
    entry = await consume_credential_ref(raw)
    if entry is None:
        raise NotFoundError("credential ref unknown, expired, or already redeemed")
    if entry.get("request_id") != body_rid:
        raise ForbiddenError("credential ref bound to a different request")
    try:
        provider_id = uuid.UUID(str(entry.get("provider_id")))
    except ValueError:
        raise ValidationError("malformed credential binding") from None
    credentials, provider_type = read_provider_material(db, provider_id)
    logger.info(
        "credential.redeem request_id=%s purpose=%s provider_type=%s",
        body.request_id, body.purpose, provider_type,
    )
    return CredentialRedeemOut(
        credentials=credentials,
        provider_type=provider_type,
        provider_id=str(provider_id),
    )


class CredentialResolveIn(BaseModel):
    """Platform resolve request (mirrors the runtime HTTP client payload)."""

    provider_id: uuid.UUID
    request_id: str = Field(min_length=1)
    purpose: str = Field(min_length=1)


class CredentialResolveOut(BaseModel):
    """Resolved material + provider identity (runtime maps 404/410 to NotFound)."""

    credentials: dict
    provider_type: str
    provider_id: str


@internal_router.post("/credential/resolve", response_model=CredentialResolveOut)
def resolve_credential(
    body: CredentialResolveIn,
    _: None = Depends(require_provider_runtime_service),
    db: Session = Depends(get_db),
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> CredentialResolveOut:
    """Resolve one ``provider:<uuid>`` ref to material server-side (BE-09 seam).

    Lets provider-runtime stop reading the providers table directly: the row
    read and canonical decrypt run here, platform-side. Unknown/deleted
    provider -> 404; purpose-only audit log (never material, never args).
    Auth is `require_internal_auth` plus the N-01 provider-runtime caller
    gate (`X-Service-Name: provider-runtime*`, else 403; CUTOVER
    remainder is mTLS only).
    """
    header_rid = (normalize_request_id(x_request_id, required=True)
                  if x_request_id is not None else None)
    body_rid = normalize_request_id(body.request_id, required=True)
    if header_rid is not None and body_rid != header_rid:
        raise ValidationError("request_id must match X-Request-ID")
    credentials, provider_type = read_provider_material(db, body.provider_id)
    logger.info(
        "credential.resolve request_id=%s purpose=%s provider_type=%s",
        body.request_id, body.purpose, provider_type,
    )
    return CredentialResolveOut(
        credentials=credentials,
        provider_type=provider_type,
        provider_id=str(body.provider_id),
    )
