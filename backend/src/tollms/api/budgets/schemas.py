"""Budget pool/event DTOs. Money in USD decimals; spend math in micro-USD."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

ScopeType = Literal["user", "org", "key", "agent"]
Window = Literal["rolling", "calendar_month"]


class PoolIn(BaseModel):
    scope_type: ScopeType
    scope_id: uuid.UUID
    window: Window = "rolling"
    limit_usd: Decimal = Field(gt=0, le=Decimal("1000000000"))
    notify_at_pct: int = Field(default=80, ge=1, le=100)


class PoolPatch(BaseModel):
    limit_usd: Decimal | None = Field(default=None, gt=0, le=Decimal("1000000000"))
    notify_at_pct: int | None = Field(default=None, ge=1, le=100)


class PoolRead(BaseModel):
    id: uuid.UUID
    scope_type: str
    scope_id: uuid.UUID
    window: str
    limit_usd: Decimal
    notify_at_pct: int
    spent_micros: int = 0
    balance_micros: int = 0
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class PoolEventRead(BaseModel):
    id: uuid.UUID
    pool_id: uuid.UUID
    kind: str
    created_at: datetime

    model_config = {"from_attributes": True}
