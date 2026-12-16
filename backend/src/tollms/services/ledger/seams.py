"""Services-owned ledger + credential-broker seam implementations.

Same-process home of the internal seams the gateway clients call in-process:
ledger appends (``api_request_logs`` / ``request_logs`` / ``messages``),
prompt-log append, and the credential-broker mint/consume plus the
platform-owned provider-material read. Contracts: INTER_SERVICE_CONTRACTS
§§3-4, 8, 13 and the ledger/prompt-log/credential JSON schemas.

No FastAPI, no routers, no request/response models, no HTTP auth or N-01
caller gates here — those stay in the ``api`` internal modules, which are
thin wrappers over these implementations. This module imports only stdlib,
SQLAlchemy, ``tollms.core`` exceptions and ``tollms.services`` engines, so
the services -> api boundary holds.
"""

from __future__ import annotations

import logging
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.core.exceptions import NotFoundError, ServiceUnavailableError, ValidationError

logger = logging.getLogger(__name__)


def _dec(value: Any) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        raise ValidationError(f"invalid decimal value: {value!r}")


def _uuid(value: Any, field: str) -> uuid.UUID | None:
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError):
        raise ValidationError(f"invalid {field}: {value!r}") from None


def _dt(value: Any, field: str):
    """Datetime-or-ISO-string -> datetime. The HTTP-cut transport sends ISO
    strings; the engines (and today's drivers) use datetimes."""
    from datetime import datetime

    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value))
    except (ValueError, TypeError):
        raise ValidationError(f"invalid {field}: {value!r}") from None


def _uuid_or_none(value: Any) -> uuid.UUID | None:
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError):
        raise ValidationError(f"invalid uuid value: {value!r}") from None


def _usage_payload(request_id: str, row: dict[str, Any], entry: Any) -> dict[str, Any]:
    """UsageRecord-contract payload shape (retained for schema parity checks)."""
    return {
        "request_id": request_id,
        "key_id": str(row.get("api_key_id")) if row.get("api_key_id") else None,
        "user_id": str(row.get("user_id")) if row.get("user_id") else None,
        "org_id": str(row.get("org_id")) if row.get("org_id") else None,
        "provider": getattr(entry, "provider", None),
        "model": getattr(entry, "model", None),
        "tokens": {
            "prompt": int(row.get("prompt_tokens") or 0),
            "completion": int(row.get("completion_tokens") or 0),
            "total": int(row.get("total_tokens") or 0),
            "cache_read": int(row.get("cache_read_tokens") or 0),
            "cache_write": int(row.get("cache_write_tokens") or 0),
            "reasoning": int(row.get("reasoning_tokens") or 0),
        },
        "costs_usd": {
            "input": str(row.get("input_cost") or "0"),
            "output": str(row.get("output_cost") or "0"),
            "total": str(row.get("total_cost") or "0"),
        },
        "latency_ms": row.get("latency_ms"),
        "streaming": bool(row.get("is_streaming", False)),
        "estimated": bool(row.get("usage_estimated", False)),
    }


def _ledger_payload(target: str, request_id: str, row_id: str | None) -> dict[str, Any]:
    return {"target": target, "request_id": request_id, "row_id": row_id}


def _append_api_log(db: Session, *, request_id: str, row: dict[str, Any]) -> tuple[bool, str | None]:
    """Compatibility projection via canonical finalize (api_request_logs)."""
    from sqlalchemy import select

    from tollms.models.api_key import ApiRequestLog
    from tollms.services import accounting as accounting_service
    from tollms.services.accounting.projections import projection_request_id

    request_id = str(row.get("request_id") or request_id)
    result = accounting_service.finalize(
        db,
        request_id=request_id,
        source="public",
        status=str(row.get("status") or "success"),
        user_id=_uuid_or_none(row.get("user_id")),
        organization_id=_uuid_or_none(row.get("org_id") or row.get("organization_id")),
        api_key_id=_uuid_or_none(row.get("api_key_id")),
        provider_label=row.get("provider"),
        model_label=row.get("model"),
        endpoint=str(row.get("endpoint") or "chat"),
        prompt_tokens=row.get("input_tokens"),
        completion_tokens=row.get("output_tokens"),
        cache_read_tokens=row.get("cache_read_tokens"),
        cache_write_tokens=row.get("cache_write_tokens"),
        reasoning_tokens=row.get("reasoning_tokens"),
        total_tokens=row.get("total_tokens"),
        total_cost=_dec(row.get("cost", row.get("total_cost"))),
        error_code=row.get("error_code"),
        latency_ms=row.get("latency_ms"),
        is_streaming=bool(row.get("is_streaming", False)),
        usage_estimated=bool(row.get("usage_estimated", False)),
        ip_address=row.get("ip_address"),
        user_agent=row.get("user_agent"),
        projection="api_request_logs",
    )
    persisted = db.scalar(
        select(ApiRequestLog.id)
        .where(ApiRequestLog.request_id == projection_request_id(request_id, limit=64))
        .order_by(ApiRequestLog.created_at.desc())
        .limit(1)
    )
    row_id = str(persisted) if persisted is not None else (
        str(result.projection_id) if result.projection_id else (
            str(result.ledger_id) if result.ledger_id else None
        )
    )
    if row_id is None:
        raise ServiceUnavailableError("accounting projection was not persisted")
    return bool(result.deduped), row_id


def _append_request_log(db: Session, *, request_id: str, row: dict[str, Any]) -> tuple[bool, str | None]:
    """Compatibility projection via canonical finalize (request_logs)."""
    from tollms.models.request_log import RequestLog
    from tollms.services import accounting as accounting_service

    request_id = str(row.get("request_id") or request_id)
    provider_id = _uuid_or_none(row.get("provider_id"))
    model_id = _uuid_or_none(row.get("model_id"))
    provider_label = row.get("provider")
    model_label = row.get("model")
    if provider_id is not None and not provider_label:
        from tollms.models.provider import Provider

        provider = db.get(Provider, provider_id)
        if provider is not None:
            provider_label = provider.provider_type.value.lower()
    if model_id is not None and not model_label:
        from tollms.models.registered_model import AIModel

        model = db.get(AIModel, model_id)
        if model is not None:
            model_label = model.model_id or model.name
    result = accounting_service.finalize(
        db,
        request_id=request_id,
        source="internal_chat",
        status=str(row.get("status") or "success"),
        user_id=_uuid_or_none(row.get("user_id")),
        organization_id=_uuid_or_none(row.get("org_id") or row.get("organization_id")),
        api_key_id=_uuid_or_none(row.get("api_key_id")),
        provider_id=provider_id,
        model_id=model_id,
        conversation_id=_uuid_or_none(row.get("conversation_id")),
        message_id=_uuid_or_none(row.get("message_id")),
        endpoint=row.get("endpoint") or "chat",
        provider_label=provider_label,
        model_label=model_label,
        prompt_tokens=row.get("prompt_tokens", row.get("input_tokens")),
        completion_tokens=row.get("completion_tokens", row.get("output_tokens")),
        cache_read_tokens=row.get("cache_read_tokens"),
        cache_write_tokens=row.get("cache_write_tokens"),
        reasoning_tokens=row.get("reasoning_tokens"),
        total_tokens=row.get("total_tokens"),
        input_cost=_dec(row.get("input_cost")),
        output_cost=_dec(row.get("output_cost")),
        total_cost=_dec(row.get("total_cost")),
        error_code=row.get("error_code"),
        latency_ms=row.get("latency_ms"),
        request_started_at=_dt(row.get("request_started_at"), "request_started_at"),
        request_completed_at=_dt(row.get("request_completed_at"), "request_completed_at"),
        is_regeneration=bool(row.get("is_regeneration", False)),
        is_streaming=bool(row.get("is_streaming", False)),
        usage_estimated=bool(row.get("usage_estimated", False)),
        projection="request_logs",
    )
    message_id = _uuid_or_none(row.get("message_id"))
    persisted = None
    if message_id is not None:
        persisted = db.scalar(
            select(RequestLog.id).where(RequestLog.message_id == message_id).limit(1)
        )
    row_id = str(persisted) if persisted is not None else (
        str(result.projection_id) if result.projection_id else (
            str(result.ledger_id) if result.ledger_id else None
        )
    )
    if row_id is None:
        raise ServiceUnavailableError("accounting projection was not persisted")
    return bool(result.deduped), row_id


def ledger_append(
    db: Session,
    *,
    target: str,
    request_id: str,
    row: dict[str, Any],
) -> tuple[bool, str | None]:
    """Service-level append compatibility shim over canonical finalize.

    Returns (deduped, persisted_id). Failures propagate (no swallowed errors).
    ``messages`` target is retired: no production caller; use canonical
    finalize/messages persistence directly.
    """
    if target == "api_request_logs":
        return _append_api_log(db, request_id=request_id, row=dict(row))
    if target == "request_logs":
        return _append_request_log(db, request_id=request_id, row=dict(row))
    raise ValidationError(f"unknown ledger target: {target}")


def prompt_log_append(
    db: Session, *, payload: dict[str, Any],
) -> tuple[bool, str | None, bool]:
    """Append one delivery through the capture engine.

    Returns ``(deduped, row_id, stored)``. Adopts an existing (request_id,
    generation_id) row before writing, and re-adopts after a suppressed
    duplicate race, so the caller always gets the surviving row's id.
    Policy-disabled capture returns ``(False, None, False)``.
    """
    from tollms.models.prompt_logging import PromptLog
    from tollms.services.prompt_logging import capture as capture_engine

    request_id = str(payload.get("request_id") or "")
    generation_id = payload.get("generation_id")

    def _existing() -> str | None:
        if not request_id or generation_id is None:
            return None
        found = db.scalar(
            select(PromptLog.id)
            .where(
                PromptLog.request_id == request_id,
                PromptLog.generation_id == generation_id,
            )
            .limit(1)
        )
        return str(found) if found is not None else None

    found = _existing()
    if found is not None:
        return True, found, True
    row = capture_engine.capture_post(db, **payload)
    if row is not None:
        return False, str(row.id), True
    # None = policy skip OR a duplicate race the unique index rejected.
    found = _existing()
    if found is not None:
        return True, found, True
    return False, None, False


# --- Credential broker mint (ADR-11) ------------------------------------------
# Platform mints short-lived single-use per-request credential refs. The HTTP
# N-01 caller gates stay in the api layer; only the store mechanics live here.


CREDENTIAL_REF_PREFIX = "vault:s3-cred:"
CREDENTIAL_REF_TTL_SECONDS = 60
CREDREF_CACHE_PREFIX = "tollma:credref:"


def credref_cache_key(ref: str) -> str:
    """Valkey key for one minted ref."""
    return f"{CREDREF_CACHE_PREFIX}{ref}"


async def mint_credential_ref(
    provider_id: uuid.UUID | str, *, request_id: str, manager: Any = None,
) -> tuple[str, datetime]:
    """Generate a single-use ref and store ref->provider_id with 60s TTL.

    Fail-closed: a store write failure raises instead of handing out an
    unbacked ref. The single-use consume side lives in
    `apps.runtime_app.credentials.BrokerCredentialProvider` (same-process reads
    this same store same-process via atomic `consume_credential_ref`;
    CUTOVER is the platform redeem endpoint, same atomic semantics server-side).
    """
    from tollms.services.cache.manager import get_manager

    ref = f"{CREDENTIAL_REF_PREFIX}{secrets.token_hex(16)}"
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=CREDENTIAL_REF_TTL_SECONDS)
    ok = await (manager or get_manager()).set(
        credref_cache_key(ref),
        {"provider_id": str(provider_id), "request_id": request_id},
        ttl=CREDENTIAL_REF_TTL_SECONDS,
    )
    if not ok:
        raise ServiceUnavailableError("credential store unavailable")
    return ref, expires_at


async def consume_credential_ref(ref: str, *, manager: Any = None) -> dict | None:
    """Single-use atomic consume: server-side GETDEL fetches the ref binding
    and deletes it in one atomic step, so concurrent redeemers cannot both
    win (closes the get-then-delete TOCTOU). None when unknown, expired,
    already redeemed, or when the store is unreachable (fail-closed).
    Non-dict bindings are burned (deleted by GETDEL) and map to None, exactly
    as the old get-then-delete did — the caller never sees material twice."""
    from tollms.services.cache.manager import get_manager

    store = manager or get_manager()
    entry = await store.getdel(credref_cache_key(ref))
    return entry if isinstance(entry, dict) else None


def read_provider_material(db: Session, provider_id: uuid.UUID) -> tuple[dict, str]:
    """Platform-owned provider-row read + canonical decrypt (BE-09 seam).

    The providers table is platform-owned: provider-runtime same-process
    callers pass their session in, but the row read and the decrypt live
    here, never in ``apps.runtime_app``. HTTP callers use
    ``POST /internal/v1/credential/resolve`` (``provider:<uuid>`` refs) or
    ``/credential/redeem`` (broker refs) instead. Unknown/deleted provider
    -> NotFoundError (404-oracle); never logs material.
    """
    from tollms.models.provider import Provider
    from tollms.services.provider_health import decrypted_credentials

    provider = db.get(Provider, provider_id)
    if provider is None or provider.is_deleted:
        raise NotFoundError(f"provider {provider_id} not found")
    return dict(decrypted_credentials(provider)), provider.provider_type.value
