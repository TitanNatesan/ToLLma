"""Eval DTOs. No ORM imports. Extra fields forbidden (fail closed)."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

TargetType = Literal[
    "prompt_version", "agent_version", "retrieval_config",
    "model_behavior", "tool_execution", "ocr_quality",
    "retrieval_quality", "embedding_quality", "guardrail",
]


class DatasetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=128)
    owner_org_id: uuid.UUID | None = None


class DatasetRead(BaseModel):
    id: uuid.UUID
    name: str
    owner_user_id: uuid.UUID | None
    owner_org_id: uuid.UUID | None
    item_count: int = 0
    created_at: datetime | None = None
    updated_at: datetime | None = None


class DatasetList(BaseModel):
    items: list[DatasetRead]


class EvalItemCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input_ref: str = Field(min_length=1, max_length=4096)
    expected: dict[str, Any]


class EvalItemBulkCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[EvalItemCreate] = Field(min_length=1, max_length=500)


class EvalItemRead(BaseModel):
    id: uuid.UUID
    dataset_id: uuid.UUID
    input_ref: str
    expected: dict[str, Any]
    created_at: datetime | None = None


class EvalItemList(BaseModel):
    items: list[EvalItemRead]


class RunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_type: TargetType
    target_id: str = Field(min_length=1, max_length=512)
    model_id: str | None = Field(default=None, max_length=512)


class RunQueued(BaseModel):
    run_id: uuid.UUID
    status: str


class RunRead(BaseModel):
    id: uuid.UUID
    dataset_id: uuid.UUID
    target_type: str
    target_id: str
    model_id: uuid.UUID | None = None
    status: str
    aggregate: dict[str, Any] | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    finished_at: datetime | None = None


class RunList(BaseModel):
    items: list[RunRead]


class CaseResultRead(BaseModel):
    item_id: uuid.UUID | None = None
    passed: bool
    score: float
    error_code: str | None = None
    detail: dict[str, Any] | None = None
    latency_ms: float | None = None
    trace_id: str | None = None


class ResultList(BaseModel):
    run_id: uuid.UUID
    items: list[CaseResultRead]
    aggregate: dict[str, Any] | None = None


class ComparisonRead(BaseModel):
    base_run_id: uuid.UUID
    candidate_run_id: uuid.UUID
    delta_pass_rate: float
    delta_avg_score: float
    verdict: str
    flips: list[dict[str, Any]] | None = None
    n_flips: int | None = None


class FailureAnalysisRead(BaseModel):
    run_id: uuid.UUID
    total: int
    by_code: dict[str, int]
    examples: dict[str, list[str | None]]
