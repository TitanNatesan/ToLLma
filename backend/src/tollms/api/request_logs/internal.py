"""workspace internal ledger-append (same-process seam).

Contract: docs/migration/architecture/INTER_SERVICE_CONTRACTS.md §13 +
docs/migration/contracts/ledger_append.schema.json.

Targets route to the owning service; gateway never opens PG to owner tables.
In same-process (one Python deployable) all three targets live in-process:

- ``api_request_logs`` -> platform engine ``services.gateway.api_logs.log_request``
  (imported read-only; owned by the platform sibling).
- ``request_logs`` -> ``services.request_logs.record`` (this side owns it).
- ``messages`` -> messages-triplet finalize (mirrors the field mapping in
  ``services.generation._store_final``; that module is NOT edited — the
  gateway sibling owns it. See REQUESTS in the S1-04 report).

Idempotency (no new tables, no new migrations):

- ``api_request_logs``: best-effort check-then-adopt on indexed ``request_id``.
  The public path never dedupes (it inserts unconditionally); only this
  internal path adopts. Concurrent duplicates can still double-append —
  tracked as a known risk for S1-06 (outbox).
- ``request_logs``: ``RequestLog`` has no ``request_id`` column, so the
  envelope ``request_id`` maps to the generation identity: adopt when a row
  with the same ``message_id`` already exists (same rule the generation
  driver relies on — one row per finished generation).
- ``messages``: adopt when the row is already terminal
  (``models.message.TERMINAL_STATUSES``); same-key creation races keep
  failing on ``ix_messages_client_key`` (existing dedupe, untouched).

Transactional: one row per call, single owner commit. ``api_request_logs``
commits inside ``log_request`` (existing behavior, kept); the other two
targets commit here. Append failures never poison the caller's tx: the
handler rolls back and returns 500 (gateway fails closed on unlogged success).
"""

from __future__ import annotations

import logging
import uuid
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.api.internal_auth import require_internal_auth
from tollms.core.deps import get_db
from tollms.core.exceptions import NotFoundError, ValidationError
from tollms.services.outbox import append as _outbox

logger = logging.getLogger(__name__)

internal_router = APIRouter(prefix="/internal/v1", tags=["internal-ledger"])


def _require_request_id(x_request_id: str | None) -> str:
    if not x_request_id or not x_request_id.strip():
        raise ValidationError("X-Request-ID header is required")
    return x_request_id.strip()


def _check_idempotency_shape(idempotency_key: str | None) -> str | None:
    if idempotency_key is None:
        return None
    from tollms.services.reliability import idempotency as _idem

    return _idem.normalize_key(idempotency_key)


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


class LedgerAppendRequest(BaseModel):
    target: Literal["api_request_logs", "request_logs", "messages"]
    request_id: str = Field(min_length=1, max_length=128)
    idempotency_key: str | None = Field(default=None, max_length=128)
    row: dict[str, Any]


class LedgerAppendResponse(BaseModel):
    ok: bool = True
    target: str
    request_id: str
    deduped: bool = False
    id: str | None = None


def ledger_append(
    db: Session,
    *,
    target: str,
    request_id: str,
    row: dict[str, Any],
) -> tuple[bool, str | None]:
    """Service-level append. Returns (deduped, row_id). Caller owns commit
    except the api_request_logs branch (existing engine commits itself)."""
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
    from tollms.models.request_log import RequestLog, RequestStatus
    from tollms.services import request_logs as _engine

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
    return False, str(saved.id)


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


@internal_router.post("/ledger-append", response_model=LedgerAppendResponse)
def post_ledger_append(
    data: LedgerAppendRequest,
    _: None = Depends(require_internal_auth),
    db: Session = Depends(get_db),
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> LedgerAppendResponse:
    header_rid = _require_request_id(x_request_id)
    # Envelope request_id must match the transport header (end-to-end §3).
    if data.request_id != header_rid:
        raise ValidationError("envelope request_id must match X-Request-ID")
    # Fail-closed consistency: a row-carried request_id must agree with the
    # envelope instead of being silently adopted (contract §3).
    row_rid = data.row.get("request_id")
    if row_rid is not None and str(row_rid) != data.request_id:
        raise ValidationError("row request_id must match envelope request_id")
    _check_idempotency_shape(idempotency_key if idempotency_key is not None else data.idempotency_key)
    try:
        deduped, row_id = ledger_append(db, target=data.target, request_id=data.request_id, row=data.row)
    except (ValidationError, NotFoundError):
        try:
            db.rollback()
        except Exception:
            pass
        raise
    except Exception:
        try:
            db.rollback()
        except Exception:
            pass
        logger.warning("ledger-append target=%s failed", data.target, exc_info=True)
        raise
    return LedgerAppendResponse(target=data.target, request_id=data.request_id, deduped=deduped, id=row_id)
