"""Legacy accounting projections written in the canonical finalize transaction.

``api_request_logs`` / ``request_logs`` remain compatibility read models; they
are never the financial authority. Rows are inserted directly (no commit) so
the canonical finalize transaction commits ledger + hold + projection + outbox
atomically.
"""

from __future__ import annotations

import hashlib
import logging
from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.models.accounting import UsageLedger
from tollms.models.api_key import ApiRequestLog
from tollms.models.request_log import RequestLog, RequestStatus
from tollms.services.gateway.api_logs import parse_client_meta
from tollms.services.request_logs import touch_key_last_used

logger = logging.getLogger(__name__)

PROJECTION_NONE = "none"
PROJECTION_API = "api_request_logs"
PROJECTION_REQUEST = "request_logs"


def projection_request_id(request_id: str, *, limit: int = 64) -> str:
    """Deterministic legacy-width id (api_request_logs.request_id is 64 chars)."""
    text = str(request_id or "")
    if len(text) <= limit:
        return text
    return text[: limit - 17] + ":" + hashlib.sha1(text.encode()).hexdigest()[:16]


def normalize_projection_status(status: str) -> str:
    low = (status or "success").lower()
    if low in ("completed", "partial", "refunded"):
        return "success"
    if low in ("error",):
        return "failed"
    return low


def default_projection_target(source: str) -> str | None:
    family = (source or "").lower()
    if family in ("public", "public_media", "public_chat"):
        return PROJECTION_API
    if family in ("internal_chat", "agent_step", "agent", "chat", "embedding", "embedding_probe"):
        return PROJECTION_REQUEST
    return None


def write_projection(
    db: Session,
    ledger: UsageLedger,
    *,
    target: str | None = None,
) -> tuple[str | None, str | None]:
    """Insert the compatibility projection in the caller's transaction.

    Returns ``(target, projection_row_id)``. Raises on persistence errors
    (fail closed: the canonical transaction must roll back).
    """
    chosen = target if target is not None else default_projection_target(ledger.source)
    if chosen in (None, "", PROJECTION_NONE):
        return None, None
    if chosen == PROJECTION_API:
        return PROJECTION_API, _write_api_log(db, ledger)
    if chosen == PROJECTION_REQUEST:
        return PROJECTION_REQUEST, _write_request_log(db, ledger)
    from tollms.core.exceptions import ValidationError

    raise ValidationError(f"unknown projection target: {chosen!r}")


def _write_api_log(db: Session, ledger: UsageLedger) -> str:
    request_id = projection_request_id(ledger.request_id, limit=64)
    existing = db.scalar(
        select(ApiRequestLog.id)
        .where(ApiRequestLog.request_id == request_id)
        .limit(1)
    )
    if existing is not None:
        row = db.get(ApiRequestLog, existing)
        if row is not None:
            meta = parse_client_meta(ledger.user_agent, ledger.ip_address)
            row.api_key_id = ledger.api_key_id
            row.user_id = ledger.user_id
            row.org_id = ledger.organization_id
            row.provider = ledger.provider_label
            row.model = ledger.model_label
            row.endpoint = ledger.endpoint or "chat"
            row.status = normalize_projection_status(ledger.status)
            row.error_code = ledger.error_code
            row.latency_ms = ledger.latency_ms
            row.cost = ledger.total_cost
            row.input_tokens = ledger.prompt_tokens
            row.output_tokens = ledger.completion_tokens
            row.cache_read_tokens = ledger.cache_read_tokens
            row.cache_write_tokens = ledger.cache_write_tokens
            row.reasoning_tokens = ledger.reasoning_tokens
            row.total_tokens = ledger.total_tokens
            row.ip_address = ledger.ip_address
            row.user_agent = ledger.user_agent
            row.device_type = ledger.device_type or meta["device_type"]
            row.platform = ledger.platform or meta["platform"]
            row.browser = ledger.browser or meta["browser"]
            row.country = ledger.country or meta["country"]
            row.city = ledger.city or meta["city"]
            row.region = ledger.region or meta["region"]
            row.is_streaming = bool(ledger.is_streaming)
            row.usage_estimated = bool(ledger.usage_estimated)
            db.flush()
            if normalize_projection_status(ledger.status) == "success":
                touch_key_last_used(db, ledger.api_key_id, completed_at=ledger.request_completed_at)
            return str(existing)
        return str(existing)
    meta = parse_client_meta(ledger.user_agent, ledger.ip_address)
    row = ApiRequestLog(
        request_id=request_id,
        api_key_id=ledger.api_key_id,
        user_id=ledger.user_id,
        org_id=ledger.organization_id,
        provider=ledger.provider_label,
        model=ledger.model_label,
        endpoint=ledger.endpoint or "chat",
        status=normalize_projection_status(ledger.status),
        error_code=ledger.error_code,
        latency_ms=ledger.latency_ms,
        cost=ledger.total_cost,
        input_tokens=ledger.prompt_tokens,
        output_tokens=ledger.completion_tokens,
        cache_read_tokens=ledger.cache_read_tokens,
        cache_write_tokens=ledger.cache_write_tokens,
        reasoning_tokens=ledger.reasoning_tokens,
        total_tokens=ledger.total_tokens,
        ip_address=ledger.ip_address,
        user_agent=ledger.user_agent,
        device_type=ledger.device_type or meta["device_type"],
        platform=ledger.platform or meta["platform"],
        browser=ledger.browser or meta["browser"],
        country=ledger.country or meta["country"],
        city=ledger.city or meta["city"],
        region=ledger.region or meta["region"],
        is_streaming=bool(ledger.is_streaming),
        usage_estimated=bool(ledger.usage_estimated),
        created_at=ledger.created_at,
        updated_at=ledger.updated_at,
    )
    db.add(row)
    db.flush()
    if normalize_projection_status(ledger.status) == "success":
        touch_key_last_used(db, ledger.api_key_id, completed_at=ledger.request_completed_at)
    return str(row.id)


def _write_request_log(db: Session, ledger: UsageLedger) -> str:
    status_raw = normalize_projection_status(ledger.status)
    try:
        status = RequestStatus(status_raw)
    except ValueError:
        status = RequestStatus.SUCCESS if status_raw == "success" else RequestStatus.FAILED
    if ledger.message_id is not None:
        existing = db.scalar(
            select(RequestLog.id).where(RequestLog.message_id == ledger.message_id).limit(1)
        )
        if existing is not None:
            row = db.get(RequestLog, existing)
            if row is not None:
                row.user_id = ledger.user_id
                row.org_id = ledger.organization_id
                row.api_key_id = ledger.api_key_id
                row.conversation_id = ledger.conversation_id
                row.provider_id = ledger.provider_id
                row.model_id = ledger.model_id
                row.request_started_at = ledger.request_started_at
                row.request_completed_at = ledger.request_completed_at
                row.latency_ms = ledger.latency_ms
                row.prompt_tokens = ledger.prompt_tokens
                row.completion_tokens = ledger.completion_tokens
                row.total_tokens = ledger.total_tokens
                row.cache_read_tokens = ledger.cache_read_tokens
                row.cache_write_tokens = ledger.cache_write_tokens
                row.reasoning_tokens = ledger.reasoning_tokens
                row.input_cost = ledger.input_cost
                row.output_cost = ledger.output_cost
                row.total_cost = ledger.total_cost
                row.status = status.value
                row.error_code = ledger.error_code
                row.is_regeneration = bool(ledger.is_regeneration)
                row.is_streaming = bool(ledger.is_streaming)
                row.usage_estimated = bool(ledger.usage_estimated)
                db.flush()
                if status == RequestStatus.SUCCESS:
                    touch_key_last_used(db, ledger.api_key_id, completed_at=ledger.request_completed_at)
                return str(existing)
            return str(existing)
    row = RequestLog(
        user_id=ledger.user_id,
        org_id=ledger.organization_id,
        api_key_id=ledger.api_key_id,
        conversation_id=ledger.conversation_id,
        message_id=ledger.message_id,
        provider_id=ledger.provider_id,
        model_id=ledger.model_id,
        request_started_at=ledger.request_started_at,
        request_completed_at=ledger.request_completed_at,
        latency_ms=ledger.latency_ms,
        prompt_tokens=ledger.prompt_tokens,
        completion_tokens=ledger.completion_tokens,
        total_tokens=ledger.total_tokens,
        cache_read_tokens=ledger.cache_read_tokens,
        cache_write_tokens=ledger.cache_write_tokens,
        reasoning_tokens=ledger.reasoning_tokens,
        input_cost=ledger.input_cost,
        output_cost=ledger.output_cost,
        total_cost=ledger.total_cost,
        status=status.value,
        error_code=ledger.error_code,
        is_regeneration=bool(ledger.is_regeneration),
        is_streaming=bool(ledger.is_streaming),
        usage_estimated=bool(ledger.usage_estimated),
        created_at=ledger.created_at,
        updated_at=ledger.updated_at,
    )
    db.add(row)
    db.flush()
    if status == RequestStatus.SUCCESS:
        touch_key_last_used(db, ledger.api_key_id, completed_at=ledger.request_completed_at)
    return str(row.id)
