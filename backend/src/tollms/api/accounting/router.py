"""Canonical internal accounting endpoints (platform-owned).

`/internal/v1/accounting/{reserve,finalize,refund,snapshot}` delegate directly
to `services.accounting`. Thin transport layer only; no business logic here.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header
from sqlalchemy.orm import Session

from tollms.api.accounting.schemas import (
    AccountingFinalizeIn,
    AccountingFinalizeOut,
    AccountingRefundIn,
    AccountingReserveIn,
    AccountingReserveOut,
    AccountingSnapshotIn,
    AccountingSnapshotOut,
)
from tollms.api.internal_auth import normalize_request_id, require_gateway_service
from tollms.core.deps import get_db
from tollms.core.exceptions import ValidationError
from tollms.services import accounting as accounting_service

internal_router = APIRouter(prefix="/internal/v1/accounting", tags=["internal-accounting"])


def _finalize_out(result) -> AccountingFinalizeOut:
    return AccountingFinalizeOut(
        id=result.id,
        ledger_id=result.ledger_id,
        request_id=result.request_id,
        status=result.status,
        deduped=result.deduped,
        hold_id=result.hold_id,
        hold_status=result.hold_status,
        cost_micros=result.cost_micros,
        projection_id=result.projection_id,
        projection_target=result.projection_target,
        source=result.source,
        error=result.error,
    )


@internal_router.post("/reserve", response_model=AccountingReserveOut, status_code=201)
def reserve_accounting(
    body: AccountingReserveIn,
    _: None = Depends(require_gateway_service),
    db: Session = Depends(get_db),
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> AccountingReserveOut:
    header_rid = (normalize_request_id(x_request_id, required=True)
                  if x_request_id is not None else None)
    body_rid = normalize_request_id(body.request_id, required=True)
    if header_rid is not None and body_rid != header_rid:
        raise ValidationError("request_id must match X-Request-ID")
    result = accounting_service.reserve(
        db,
        request_id=body_rid,
        source=body.source,
        request_fingerprint=body.request_fingerprint,
        user_id=body.user_id,
        organization_id=body.organization_id,
        api_key_id=body.api_key_id,
        provider_id=body.provider_id,
        model_id=body.model_id,
        conversation_id=body.conversation_id,
        message_id=body.message_id,
        agent_run_id=body.agent_run_id,
        endpoint=body.endpoint,
        estimated_tokens=body.estimated_tokens,
        estimated_cost=body.estimated_cost_usd,
        estimated_micros=body.estimated_micros,
        ttl_seconds=body.ttl_seconds,
        run_id=body.run_id,
        provider_label=body.provider_label,
        model_label=body.model_label,
    )
    return AccountingReserveOut(**result.to_dict())


@internal_router.post("/finalize", response_model=AccountingFinalizeOut)
def finalize_accounting(
    body: AccountingFinalizeIn,
    _: None = Depends(require_gateway_service),
    db: Session = Depends(get_db),
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> AccountingFinalizeOut:
    header_rid = (normalize_request_id(x_request_id, required=True)
                  if x_request_id is not None else None)
    body_rid = normalize_request_id(body.request_id, required=True)
    if header_rid is not None and body_rid != header_rid:
        raise ValidationError("request_id must match X-Request-ID")
    result = accounting_service.finalize(
        db,
        request_id=body_rid,
        hold_id=body.hold_id,
        source=body.source,
        status=body.status,
        request_fingerprint=body.request_fingerprint,
        user_id=body.user_id,
        organization_id=body.organization_id,
        api_key_id=body.api_key_id,
        provider_id=body.provider_id,
        model_id=body.model_id,
        conversation_id=body.conversation_id,
        message_id=body.message_id,
        agent_run_id=body.agent_run_id,
        endpoint=body.endpoint,
        prompt_tokens=body.prompt_tokens,
        completion_tokens=body.completion_tokens,
        cache_read_tokens=body.cache_read_tokens,
        cache_write_tokens=body.cache_write_tokens,
        reasoning_tokens=body.reasoning_tokens,
        total_tokens=body.total_tokens,
        input_cost=body.input_cost_usd,
        output_cost=body.output_cost_usd,
        total_cost=body.total_cost_usd,
        cache_read_cost=body.cache_read_cost_usd,
        cache_write_cost=body.cache_write_cost_usd,
        reasoning_cost=body.reasoning_cost_usd,
        currency=body.currency,
        usage_estimated=body.usage_estimated,
        pricing_version=body.pricing_version,
        latency_ms=body.latency_ms,
        request_started_at=body.request_started_at,
        request_completed_at=body.request_completed_at,
        error_code=body.error_code,
        provider_label=body.provider_label,
        model_label=body.model_label,
        is_streaming=body.is_streaming,
        is_regeneration=body.is_regeneration,
        ip_address=body.ip_address,
        user_agent=body.user_agent,
        projection=body.projection,
        event_request_id=body.event_request_id,
        reason=body.reason,
        allow_request_id_mismatch=body.allow_request_id_mismatch,
    )
    return _finalize_out(result)


@internal_router.post("/refund", response_model=AccountingFinalizeOut)
def refund_accounting(
    body: AccountingRefundIn,
    _: None = Depends(require_gateway_service),
    db: Session = Depends(get_db),
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> AccountingFinalizeOut:
    header_rid = (normalize_request_id(x_request_id, required=True)
                  if x_request_id is not None else None)
    body_rid = normalize_request_id(body.request_id, required=True)
    if header_rid is not None and body_rid != header_rid:
        raise ValidationError("request_id must match X-Request-ID")
    result = accounting_service.refund(
        db,
        request_id=body_rid,
        hold_id=body.hold_id,
        reason=body.reason,
        source=body.source,
        projection=body.projection,
        request_fingerprint=body.request_fingerprint,
        event_request_id=body.event_request_id,
        allow_request_id_mismatch=body.allow_request_id_mismatch,
        user_id=body.user_id,
        organization_id=body.organization_id,
        api_key_id=body.api_key_id,
        provider_id=body.provider_id,
        model_id=body.model_id,
        conversation_id=body.conversation_id,
        message_id=body.message_id,
        agent_run_id=body.agent_run_id,
        endpoint=body.endpoint,
        provider_label=body.provider_label,
        model_label=body.model_label,
        latency_ms=body.latency_ms,
        error_code=body.error_code,
        is_streaming=body.is_streaming,
        is_regeneration=body.is_regeneration,
        ip_address=body.ip_address,
        user_agent=body.user_agent,
        request_started_at=body.request_started_at,
        request_completed_at=body.request_completed_at,
    )
    return _finalize_out(result)


@internal_router.post("/snapshot", response_model=AccountingSnapshotOut)
def snapshot_accounting(
    body: AccountingSnapshotIn,
    _: None = Depends(require_gateway_service),
    db: Session = Depends(get_db),
    x_request_id: str | None = Header(default=None, alias="X-Request-ID"),
) -> AccountingSnapshotOut:
    if x_request_id is not None:
        normalize_request_id(x_request_id, required=True)
    result = accounting_service.snapshot(
        db,
        scope_type=body.scope_type,
        scope_id=body.scope_id,
        since=body.since,
        until=body.until,
        include_holds=body.include_holds,
    )
    return AccountingSnapshotOut(**result.to_dict())
