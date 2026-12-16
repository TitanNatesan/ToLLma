"""Tools + MCP server DTOs. Field names mirror the tools table."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


# --- tools -----------------------------------------------------------------


class ToolIn(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    name: str = Field(min_length=1, max_length=200)
    kind: str = Field(pattern="^(http|mcp)$")
    schema_: dict = Field(default_factory=lambda: {"type": "object"},
                          alias="schema")
    timeout_s: int = Field(default=30, ge=1, le=600)
    max_concurrency: int = Field(default=5, ge=1, le=100)
    risk: str = Field(default="low", pattern="^(low|high)$")
    approval_required: bool = False
    mcp_server_id: uuid.UUID | None = None
    endpoint: str | None = Field(default=None, max_length=2000)
    owner_org_id: uuid.UUID | None = None


class ToolPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    timeout_s: int | None = Field(default=None, ge=1, le=600)
    max_concurrency: int | None = Field(default=None, ge=1, le=100)
    risk: str | None = Field(default=None, pattern="^(low|high)$")
    approval_required: bool | None = None
    endpoint: str | None = Field(default=None, max_length=2000)


class ToolRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: uuid.UUID
    name: str
    kind: str
    schema_: dict = Field(alias="schema")
    timeout_s: int
    max_concurrency: int
    risk: str
    approval_required: bool
    has_credential: bool = False
    endpoint: str | None = None
    mcp_server_id: uuid.UUID | None
    owner_org_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class CredentialIn(BaseModel):
    secret_id: uuid.UUID


class TestInvokeIn(BaseModel):
    args: dict = Field(default_factory=dict)
    endpoint: str | None = None


class InvocationRead(BaseModel):
    tool_id: uuid.UUID
    status: str
    output: str | None = None
    approval_id: uuid.UUID | None = None
    latency_ms: int | None = None
    error_code: str | None = None


# --- mcp servers ------------------------------------------------------------


class McpServerIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    base_url: str = Field(min_length=1, max_length=2000)
    transport: str = Field(pattern="^(sse|streamable-http)$")
    secret_id: uuid.UUID | None = None
    timeout_s: int = Field(default=30, ge=1, le=600)
    owner_org_id: uuid.UUID | None = None


class McpServerPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    base_url: str | None = Field(default=None, min_length=1, max_length=2000)
    timeout_s: int | None = Field(default=None, ge=1, le=600)


class McpServerRead(BaseModel):
    model_config = ConfigDict(from_attributes=True, populate_by_name=True)

    id: uuid.UUID
    name: str
    base_url: str
    transport: str
    has_secret: bool = False
    timeout_s: int
    owner_org_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class DiscoveredToolRead(BaseModel):
    tool_id: uuid.UUID
    name: str
    kind: str = "mcp"


class ApprovalDecisionIn(BaseModel):
    comment: str | None = Field(default=None, max_length=2000)
