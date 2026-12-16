"""Wire schemas for `/internal/v1/accounting/*` (canonical accounting contract)."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from tollms.services.accounting.types import (
    REQUEST_ID_RE,
    RESERVED_BACKFILL_PREFIX,
)


class _Wire(BaseModel):
    model_config = ConfigDict(extra="ignore")


def _reject_reserved_request_id(value: str) -> str:
    if not isinstance(value, str) or not REQUEST_ID_RE.fullmatch(value):
        raise ValueError(
            "request_id must be 1..128 chars from [A-Za-z0-9._:-]"
        )
    if value.startswith(RESERVED_BACKFILL_PREFIX):
        raise ValueError(
            "request_id uses the reserved legacy canonical-backfill namespace"
        )
    return value


def _validate_event_request_id(value: str | None) -> str | None:
    if value is None:
        return None
    if not REQUEST_ID_RE.fullmatch(value):
        raise ValueError(
            "event_request_id must be 1..128 chars from [A-Za-z0-9._:-]"
        )
    return value


class AccountingReserveIn(_Wire):
    request_id: str = Field(min_length=1, max_length=128)
    source: str = Field(default="unknown", max_length=32)

    @field_validator("request_id")
    @classmethod
    def _validate_request_id(cls, value: str) -> str:
        return _reject_reserved_request_id(value)

    request_fingerprint: str | None = Field(default=None, max_length=128)
    user_id: uuid.UUID | None = None
    organization_id: uuid.UUID | None = None
    api_key_id: uuid.UUID | None = None
    provider_id: uuid.UUID | None = None
    model_id: uuid.UUID | None = None
    conversation_id: uuid.UUID | None = None
    message_id: uuid.UUID | None = None
    agent_run_id: uuid.UUID | None = None
    endpoint: str | None = Field(default=None, max_length=64)
    estimated_tokens: int = Field(default=0, ge=0)
    estimated_cost_usd: Decimal | None = Field(default=None, ge=0)
    estimated_micros: int | None = Field(default=None, ge=0)
    ttl_seconds: int = Field(default=300, ge=1)
    run_id: uuid.UUID | None = None
    provider_label: str | None = Field(default=None, max_length=128)
    model_label: str | None = Field(default=None, max_length=255)


class AccountingReserveOut(_Wire):
    hold_id: uuid.UUID | None = None
    status: str
    deduped: bool = False
    expires_at: datetime | None = None
    amount_micros: int = 0
    request_id: str
    scope_type: str | None = None
    scope_id: uuid.UUID | None = None


class AccountingFinalizeIn(_Wire):
    request_id: str = Field(min_length=1, max_length=128)
    hold_id: uuid.UUID | None = None

    @field_validator("request_id")
    @classmethod
    def _validate_request_id(cls, value: str) -> str:
        return _reject_reserved_request_id(value)
    source: str | None = Field(default=None, max_length=32)
    status: str = Field(default="success", max_length=24)
    request_fingerprint: str | None = Field(default=None, max_length=128)
    user_id: uuid.UUID | None = None
    organization_id: uuid.UUID | None = None
    api_key_id: uuid.UUID | None = None
    provider_id: uuid.UUID | None = None
    model_id: uuid.UUID | None = None
    conversation_id: uuid.UUID | None = None
    message_id: uuid.UUID | None = None
    agent_run_id: uuid.UUID | None = None
    endpoint: str | None = Field(default=None, max_length=64)
    prompt_tokens: int | None = Field(default=None, ge=0)
    completion_tokens: int | None = Field(default=None, ge=0)
    cache_read_tokens: int | None = Field(default=None, ge=0)
    cache_write_tokens: int | None = Field(default=None, ge=0)
    reasoning_tokens: int | None = Field(default=None, ge=0)
    total_tokens: int | None = Field(default=None, ge=0)
    input_cost_usd: Decimal | None = None
    output_cost_usd: Decimal | None = None
    total_cost_usd: Decimal | None = None
    cache_read_cost_usd: Decimal | None = None
    cache_write_cost_usd: Decimal | None = None
    reasoning_cost_usd: Decimal | None = None
    currency: str = Field(default="USD", max_length=8)
    usage_estimated: bool = False
    pricing_version: str | None = Field(default=None, max_length=128)
    latency_ms: float | None = None
    request_started_at: datetime | None = None
    request_completed_at: datetime | None = None
    error_code: str | None = Field(default=None, max_length=48)
    provider_label: str | None = Field(default=None, max_length=128)
    model_label: str | None = Field(default=None, max_length=255)
    is_streaming: bool = False
    is_regeneration: bool = False
    ip_address: str | None = Field(default=None, max_length=64)
    user_agent: str | None = None
    projection: Literal["api_request_logs", "request_logs", "none"] | None = None
    event_request_id: str | None = Field(default=None, max_length=128)
    reason: str | None = Field(default=None, max_length=64)
    allow_request_id_mismatch: bool = False

    @field_validator("event_request_id")
    @classmethod
    def _validate_event_request_id_field(cls, value: str | None) -> str | None:
        return _validate_event_request_id(value)


class AccountingFinalizeOut(_Wire):
    id: uuid.UUID | None = None
    ledger_id: uuid.UUID | None = None
    request_id: str
    status: str
    deduped: bool = False
    hold_id: uuid.UUID | None = None
    hold_status: str | None = None
    cost_micros: int | None = None
    projection_id: str | None = None
    projection_target: str | None = None
    source: str = "unknown"
    error: str | None = None


class AccountingRefundIn(_Wire):
    request_id: str = Field(min_length=1, max_length=128)
    hold_id: uuid.UUID | None = None

    @field_validator("request_id")
    @classmethod
    def _validate_request_id(cls, value: str) -> str:
        return _reject_reserved_request_id(value)
    reason: str = Field(default="cancel", max_length=64)
    request_fingerprint: str | None = Field(default=None, max_length=128)
    source: str | None = Field(default=None, max_length=32)
    event_request_id: str | None = Field(default=None, max_length=128)
    allow_request_id_mismatch: bool = False
    projection: Literal["api_request_logs", "request_logs", "none"] | None = None
    user_id: uuid.UUID | None = None
    organization_id: uuid.UUID | None = None
    api_key_id: uuid.UUID | None = None
    provider_id: uuid.UUID | None = None
    model_id: uuid.UUID | None = None
    conversation_id: uuid.UUID | None = None
    message_id: uuid.UUID | None = None
    agent_run_id: uuid.UUID | None = None
    endpoint: str | None = Field(default=None, max_length=64)
    provider_label: str | None = Field(default=None, max_length=128)
    model_label: str | None = Field(default=None, max_length=255)
    latency_ms: float | None = None
    error_code: str | None = Field(default=None, max_length=48)
    is_streaming: bool = False
    is_regeneration: bool = False
    ip_address: str | None = Field(default=None, max_length=64)
    user_agent: str | None = None
    request_started_at: datetime | None = None
    request_completed_at: datetime | None = None

    @field_validator("event_request_id")
    @classmethod
    def _validate_event_request_id_field(cls, value: str | None) -> str | None:
        return _validate_event_request_id(value)


class AccountingSnapshotIn(_Wire):
    scope_type: Literal["user", "org", "organization", "key", "agent", "provider", "model"]
    scope_id: uuid.UUID
    since: datetime | None = None
    until: datetime | None = None
    include_holds: bool = True


class AccountingSnapshotOut(_Wire):
    scope_type: str
    scope_id: uuid.UUID
    spent_micros: int
    spent_usd: str
    ledger_micros: int
    open_holds_micros: int
    since: datetime | None = None
    until: datetime | None = None
    include_holds: bool = True
    request_count: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    reasoning_tokens: int = 0
    extra: dict[str, Any] = Field(default_factory=dict)
