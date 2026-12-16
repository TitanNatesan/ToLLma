"""Agent-run DTOs. Transport shapes only; no ORM imports."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field


class InvokeIn(BaseModel):
    input: str = Field(min_length=1, max_length=32000)
    conversation_id: uuid.UUID | None = None
    idempotency_key: str | None = Field(default=None, max_length=128)
    version_no: int | None = None


class RunOut(BaseModel):
    id: uuid.UUID
    agent_id: uuid.UUID
    agent_version_id: uuid.UUID
    owner_user_id: uuid.UUID | None = None
    owner_org_id: uuid.UUID | None = None
    initiated_by_user_id: uuid.UUID
    api_key_id: uuid.UUID | None = None
    conversation_id: uuid.UUID | None = None
    trace_id: str
    status: str
    idempotency_key: str
    total_tokens: int = 0
    total_cost_usd: Decimal = Decimal(0)
    latency_ms: int | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    error_code: str | None = None
    cancelled_by: uuid.UUID | None = None
    attempts: int = 0
    heartbeat_at: datetime | None = None
    last_error: str | None = None
    replayed: bool = False


class StepOut(BaseModel):
    id: uuid.UUID
    run_id: uuid.UUID
    seq: int
    kind: str
    status: str
    trace_id: str | None = None
    latency_ms: int | None = None
    tokens: dict | None = None
    cost_usd: Decimal | None = None
    error_code: str | None = None


class ApprovalOut(BaseModel):
    id: uuid.UUID
    run_id: uuid.UUID
    step_id: uuid.UUID | None = None
    status: str
    requested_by: uuid.UUID
    decided_by: uuid.UUID | None = None
    decision_note: str | None = None
    expires_at: datetime | None = None


class ApprovalDecisionIn(BaseModel):
    comment: str | None = Field(default=None, max_length=2000)


class TestInvokeIn(InvokeIn):
    agent_id: uuid.UUID
