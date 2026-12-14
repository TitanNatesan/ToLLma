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
from tollms.services.outbox import append as _outbox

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


def _usage_payload(request_id: str, row: dict[str, Any], entry: Any) -> dict[str, Any]:
    """usage.recorded payload per the UsageRecord contract (Decimal-as-string).

    Only the ``request_logs`` branch emits this (single money authority per
    request_id — the partial UQ would otherwise adopt across ledgers). The
    ``api_request_logs`` branch is metadata-only and emits ledger.persisted.
    """
    tokens = {
        "prompt": int(row.get("prompt_tokens") or 0),
        "completion": int(row.get("completion_tokens") or 0),
        "total": int(row.get("total_tokens") or 0),
        "cache_read": int(row.get("cache_read_tokens") or 0),
        "cache_write": int(row.get("cache_write_tokens") or 0),
        "reasoning": int(row.get("reasoning_tokens") or 0),
    }
    costs = {
        "input": str(row.get("input_cost") or "0"),
        "output": str(row.get("output_cost") or "0"),
        "total": str(row.get("total_cost") or "0"),
    }
    return {
        "request_id": request_id,
        "key_id": str(row.get("api_key_id")) if row.get("api_key_id") else None,
        "user_id": str(row.get("user_id")) if row.get("user_id") else None,
        "org_id": str(row.get("org_id")) if row.get("org_id") else None,
        "provider": getattr(entry, "provider", None),
        "model": getattr(entry, "model", None),
        "tokens": tokens,
        "costs_usd": costs,
        "latency_ms": row.get("latency_ms"),
        "streaming": bool(row.get("is_streaming", False)),
        "estimated": bool(row.get("usage_estimated", False)),
    }


def _ledger_payload(target: str, request_id: str, row_id: str | None) -> dict[str, Any]:
    return {"target": target, "request_id": request_id, "row_id": row_id}


def ledger_append(
    db: Session,
    *,
    target: str,
    request_id: str,
    row: dict[str, Any],
) -> tuple[bool, str | None]:
    """Service-level append. Returns (deduped, row_id).

    Every branch commits itself — the seam owns the commit, never the
    caller (the caller must not assume the append joins its transaction).
    deduped=True is adopt-not-conflict: the surviving id is returned and
    no new money event is staged."""
    if target == "api_request_logs":
        return _append_api_log(db, request_id=request_id, row=dict(row))
    if target == "request_logs":
        return _append_request_log(db, request_id=request_id, row=dict(row))
    if target == "messages":
        return _append_message_triplet(db, request_id=request_id, row=dict(row))
    raise ValidationError(f"unknown ledger target: {target}")


def _append_api_log(db: Session, *, request_id: str, row: dict[str, Any]) -> tuple[bool, str | None]:
    from tollms.models.api_key import ApiRequestLog
    from tollms.services.gateway import api_logs as _api_logs

    row.setdefault("request_id", request_id)
    existing = db.scalar(select(ApiRequestLog.id).where(ApiRequestLog.request_id == row["request_id"]).limit(1))
    if existing is not None:
        return True, str(existing)
    try:
        entry = _api_logs.ApiLogEntry(
            request_id=str(row["request_id"]),
            api_key_id=_uuid(row.get("api_key_id"), "api_key_id"),
            user_id=_uuid(row.get("user_id"), "user_id"),
            provider=row.get("provider"),
            model=row.get("model"),
            endpoint=str(row.get("endpoint") or "chat"),
            status=str(row.get("status") or "success"),
            error_code=row.get("error_code"),
            latency_ms=row.get("latency_ms"),
            cost=_dec(row.get("cost")),
            input_tokens=row.get("input_tokens"),
            output_tokens=row.get("output_tokens"),
            cache_read_tokens=row.get("cache_read_tokens"),
            cache_write_tokens=row.get("cache_write_tokens"),
            reasoning_tokens=row.get("reasoning_tokens"),
            total_tokens=row.get("total_tokens"),
            ip_address=row.get("ip_address"),
            user_agent=row.get("user_agent"),
            is_streaming=bool(row.get("is_streaming", False)),
            org_id=_uuid(row.get("org_id"), "org_id"),
            usage_estimated=bool(row.get("usage_estimated", False)),
        )
    except TypeError as exc:
        raise ValidationError(f"invalid api_request_logs row: {exc}") from exc
    # Existing engine: savepoint-isolated, never raises, commits itself.
    _api_logs.log_request(db, entry)
    saved = db.scalar(
        select(ApiRequestLog.id).where(ApiRequestLog.request_id == entry.request_id).order_by(ApiRequestLog.created_at.desc()).limit(1)
    )
    # Outbox follows in its own commit (the engine owns its commit boundary;
    # kept per "no transaction restructuring"). Ledger.persisted only — this
    # branch is metadata-only; money authority stays with request_logs
    # (single usage.recorded per request_id under the partial UQ).
    _outbox.append_best_effort(db, [{
        "aggregate": "api_request_log",
        "aggregate_id": str(saved) if saved is not None else entry.request_id,
        "type": "ledger.persisted",
        "payload": _ledger_payload(
            "api_request_logs", request_id, str(saved) if saved is not None else None),
        "request_id": request_id,
    }])
    return False, str(saved) if saved is not None else None


def _append_request_log(db: Session, *, request_id: str, row: dict[str, Any]) -> tuple[bool, str | None]:
    from tollms.models.outbox import OutboxEvent
    from tollms.models.request_log import RequestLog, RequestStatus
    from tollms.services import request_logs as _engine

    # Money-level replay: a usage.recorded already exists for this
    # request_id (cross-ledger replay or a message_id-less repeat), so this
    # call moves no new money even though it stages its own audit row. The
    # outbox savepoint-adopt below keeps money-once; report the replay.
    money_replay = db.scalar(
        select(OutboxEvent.id)
        .where(OutboxEvent.request_id == request_id, OutboxEvent.type == "usage.recorded")
        .limit(1)
    ) is not None

    message_id = _uuid(row.get("message_id"), "message_id")
    if message_id is not None:
        existing = db.scalar(select(RequestLog.id).where(RequestLog.message_id == message_id).limit(1))
        if existing is not None:
            return True, str(existing)
    status_raw = str(row.get("status") or "success").lower()
    try:
        status = RequestStatus(status_raw)
    except ValueError:
        raise ValidationError(f"invalid request_logs status: {status_raw!r}") from None
    try:
        entry = _engine.RequestLogEntry(
            user_id=_uuid(row.get("user_id"), "user_id"),
            org_id=_uuid(row.get("org_id"), "org_id"),
            api_key_id=_uuid(row.get("api_key_id"), "api_key_id"),
            conversation_id=_uuid(row.get("conversation_id"), "conversation_id"),
            message_id=message_id,
            provider_id=_uuid(row.get("provider_id"), "provider_id"),
            model_id=_uuid(row.get("model_id"), "model_id"),
            request_started_at=_dt(row.get("request_started_at"), "request_started_at"),
            request_completed_at=_dt(row.get("request_completed_at"), "request_completed_at"),
            latency_ms=row.get("latency_ms"),
            prompt_tokens=row.get("prompt_tokens"),
            completion_tokens=row.get("completion_tokens"),
            total_tokens=row.get("total_tokens"),
            cache_read_tokens=row.get("cache_read_tokens"),
            cache_write_tokens=row.get("cache_write_tokens"),
            reasoning_tokens=row.get("reasoning_tokens"),
            input_cost=_dec(row.get("input_cost")),
            output_cost=_dec(row.get("output_cost")),
            total_cost=_dec(row.get("total_cost")),
            status=status,
            error_code=row.get("error_code"),
            is_regeneration=bool(row.get("is_regeneration", False)),
            is_streaming=bool(row.get("is_streaming", False)),
            usage_estimated=bool(row.get("usage_estimated", False)),
        )
    except TypeError as exc:
        raise ValidationError(f"invalid request_logs row: {exc}") from exc
    saved = _engine.record(db, entry)
    # Same-transaction outbox: usage.recorded (single money authority per
    # request_id — the partial UQ adopts cross-ledger replays) +
    # ledger.persisted. Joins the owner commit below; failures roll back.
    _outbox.append_event(
        db, aggregate="request", aggregate_id=request_id, type="usage.recorded",
        payload=_usage_payload(request_id, row, entry), request_id=request_id,
    )
    _outbox.append_event(
        db, aggregate="request_log", aggregate_id=str(saved.id), type="ledger.persisted",
        payload=_ledger_payload("request_logs", request_id, str(saved.id)),
        request_id=request_id,
    )
    db.commit()
    logger.info("ledger-append request_logs request_id=%s message_id=%s", request_id, message_id)
    return money_replay, str(saved.id)


def _append_message_triplet(db: Session, *, request_id: str, row: dict[str, Any]) -> tuple[bool, str | None]:
    from tollms.models.message import TERMINAL_STATUSES, Message, MessageStatus

    for key in ("generation_id", "conversation_id", "status"):
        if not row.get(key):
            raise ValidationError(f"messages triplet missing required field: {key}")
    try:
        gid = uuid.UUID(str(row["generation_id"]))
    except (ValueError, TypeError):
        raise ValidationError(f"invalid generation_id: {row.get('generation_id')!r}") from None
    msg = db.get(Message, gid)
    if msg is None:
        raise NotFoundError(f"generation {gid} not found")
    if str(msg.conversation_id) != str(row["conversation_id"]):
        raise ValidationError("messages triplet conversation_id does not match the row")
    status_raw = str(row["status"]).upper()
    try:
        status = MessageStatus[status_raw]
    except KeyError:
        raise ValidationError(f"invalid messages status: {status_raw!r}") from None
    if status not in TERMINAL_STATUSES:
        raise ValidationError(f"messages triplet status must be terminal, got {status_raw}")
    if msg.status in TERMINAL_STATUSES:
        # Exactly-once adopt: the terminal path already ran (same rule as
        # generation finalize — one terminal path per outcome).
        return True, str(msg.id)
    # Field mapping mirrors services.generation._store_final (no content
    # overwrite — the triplet carries accounting only, never text).
    msg.status = status
    msg.prompt_tokens = row.get("prompt_tokens")
    msg.completion_tokens = row.get("completion_tokens")
    total = row.get("total_tokens")
    if total is None and msg.prompt_tokens is not None and msg.completion_tokens is not None:
        total = msg.prompt_tokens + msg.completion_tokens
    msg.total_tokens = total
    msg.cache_read_tokens = row.get("cache_read_tokens")
    msg.cache_write_tokens = row.get("cache_write_tokens")
    msg.reasoning_tokens = row.get("reasoning_tokens")
    msg.input_cost = _dec(row.get("input_cost_usd"))
    msg.output_cost = _dec(row.get("output_cost_usd"))
    msg.total_cost = _dec(row.get("total_cost_usd"))
    msg.latency_ms = row.get("latency_ms")
    msg.usage_estimated = bool(row.get("usage_estimated", False))
    msg.error_code = row.get("error_code")
    meta = dict(msg.metadata_ or {})
    pricing = dict(meta.get("pricing") or {})
    if row.get("pricing_version") is not None:
        pricing["version"] = row.get("pricing_version")
    pricing["priced"] = bool(row.get("priced", False))
    pricing["request_id"] = request_id
    meta["pricing"] = pricing
    msg.metadata_ = meta
    # Same-transaction outbox: ledger.persisted only (usage already counted
    # via the request_logs branch; the triplet is the accounting mirror).
    # Joins the owner commit below; failures roll back.
    _outbox.append_event(
        db, aggregate="message", aggregate_id=str(msg.id), type="ledger.persisted",
        payload=_ledger_payload("messages", request_id, str(msg.id)),
        request_id=request_id,
    )
    db.commit()
    logger.info("ledger-append messages generation_id=%s status=%s", gid, status_raw)
    return False, str(msg.id)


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
