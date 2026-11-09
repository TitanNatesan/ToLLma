"""Trace inspector DTOs. Read-only; spans carry refs, never bodies."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict


class TraceRead(BaseModel):
    model_config = ConfigDict(extra="forbid")

    trace_id: str
    scope_type: str
    scope_id: str
    root_kind: str
    status: str
    started_at: datetime | None = None
    finished_at: datetime | None = None


class TraceList(BaseModel):
    items: list[TraceRead]


class SpanNode(BaseModel):
    span: dict[str, Any]
    children: list["SpanNode"] = []

SpanNode.model_rebuild()


class TraceDetail(BaseModel):
    trace: TraceRead
    spans: list[SpanNode]
    span_count: int
