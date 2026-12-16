"""Prompt logging DTOs. No ORM imports; status/level/value strings are
validated in the service layer, not here."""

import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field


class SettingsUpdate(BaseModel):
    org_id: uuid.UUID | None = None
    enabled: bool = False
    mode: str = "global"
    key_ids: list[str] | None = Field(default=None, max_length=100)
    # Hierarchical enablement: per-key on/off/inherit (null). Absent
    # entries default to True for listed ids.
    key_states: dict[str, bool | None] | None = None
    capture_input: bool = False
    capture_output: bool = False
    retention_days: int | None = Field(default=None, ge=1, le=3650)


class KeyStateUpdate(BaseModel):
    # null resets to inherit (deletes the override row).
    enabled: bool | None = None


class SettingsRead(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID | None
    org_id: uuid.UUID | None
    enabled: bool
    mode: str
    capture_input: bool
    capture_output: bool
    retention_days: int | None
    version: int
    updated_by: uuid.UUID | None
    key_ids: list[str] = Field(default_factory=list)
    key_states: dict[str, bool | None] = Field(default_factory=dict)
    effective_summary: dict = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class LogMeta(BaseModel):
    id: uuid.UUID
    workspace_type: str
    user_id: uuid.UUID | None
    org_id: uuid.UUID | None
    api_key_id: uuid.UUID | None
    key_provenance: str
    match_source: str | None = None
    conversation_id: uuid.UUID | None
    provider_id: uuid.UUID | None
    model_id: uuid.UUID | None
    endpoint: str
    source: str
    request_id: str | None
    generation_id: uuid.UUID | None
    status: str
    input_chars: int
    output_chars: int
    prompt_tokens: int | None
    completion_tokens: int | None
    # Full usage accounting (NULL = unknown, never 0-filled). Costs are
    # Decimal (Pydantic serializes losslessly); NULL = unpriced.
    usage_estimated: bool | None = None
    total_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    reasoning_tokens: int | None = None
    input_cost: Decimal | None = None
    output_cost: Decimal | None = None
    total_cost: Decimal | None = None
    currency: str | None = None
    pricing_version: str | None = None
    trace_id: str | None = None
    session_key: str | None = None
    finish_reason: str | None = None
    model_params: dict | None = None
    level: str | None = None
    status_message: str | None = None
    latency_ms: float | None
    error_code: str | None
    policy_version: int
    content_expired: bool
    input_truncated: bool = False
    output_truncated: bool = False
    created_at: datetime
    expires_at: datetime | None
    # Derived conveniences: captured-body flags, latency alias, and the
    # wall-clock completion instant (created_at + latency when known).
    fields: list[str] = Field(default_factory=list)
    duration_ms: int | None = None
    completed_at: datetime | None = None
    key_name: str | None = None
    user_email: str | None = None
    provider_name: str | None = None
    model_name: str | None = None


class LogList(BaseModel):
    """Canonical GET /logs response envelope. The X-Next-Cursor response
    header still carries the cursor; frontends tolerate both."""

    items: list[LogMeta] = Field(default_factory=list)


class LogDetail(LogMeta):
    input_text: str | None = None
    output_text: str | None = None
    content_restricted: bool = False


class PurgeRequest(BaseModel):
    before: datetime | None = None


class PurgeResult(BaseModel):
    expired_count: int


class RetentionRead(BaseModel):
    default_days: int = 90
    effective_days: int | None = 90
    next_run: datetime
    # Legacy queue-health fields: synchronous capture has no queue, so
    # these are always zero/None (kept for response compatibility).
    queue_depth: int = 0
    last_error: str | None = None
    # Legacy drop counters: synchronous capture never queues/drops.
    dropped_full: int = 0
    dropped_error: int = 0
    duplicates: int = 0
    enqueued: int = 0
