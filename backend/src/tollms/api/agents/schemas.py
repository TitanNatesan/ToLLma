"""Agents + secrets DTOs. Secret material is write-only: accepted on
create/rotate, never echoed — reads carry metadata + masked hint only."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


# --- agents -------------------------------------------------------------


class AgentIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = None
    visibility: str = Field(default="private", pattern="^(private|org)$")
    owner_org_id: uuid.UUID | None = None


class AgentPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    visibility: str | None = Field(default=None, pattern="^(private|org)$")


class AgentRead(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    visibility: str
    owner_org_id: uuid.UUID | None
    active_version_id: uuid.UUID | None
    active_version_no: int | None = None
    version_count: int | None = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class BindingsIn(BaseModel):
    tool_ids: list[uuid.UUID] = Field(default_factory=list)
    kb_ids: list[uuid.UUID] = Field(default_factory=list)
    policy_ids: list[uuid.UUID] = Field(default_factory=list)


class VersionIn(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    instructions: str = Field(min_length=1)
    agent_model_config: dict = Field(default_factory=dict,
                                     alias="model_config")
    memory_config: dict | None = None
    execution_limits: dict = Field(default_factory=dict)
    bindings: BindingsIn | None = None


class VersionRead(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: uuid.UUID
    agent_id: uuid.UUID
    version_no: int
    instructions: str
    agent_model_config: dict = Field(alias="model_config")
    memory_config: dict
    execution_limits: dict
    status: str
    published_at: datetime | None = None
    created_at: datetime
    tool_ids: list[uuid.UUID] = Field(default_factory=list)
    kb_ids: list[uuid.UUID] = Field(default_factory=list)
    policy_ids: list[uuid.UUID] = Field(default_factory=list)

    model_config = {"from_attributes": True}


class PublishIn(BaseModel):
    version_no: int = Field(ge=1)


class ArchiveIn(BaseModel):
    version_no: int = Field(ge=1)


class GrantIn(BaseModel):
    grantee_user_id: uuid.UUID | None = None
    grantee_team_id: uuid.UUID | None = None
    role: str = Field(pattern="^(viewer|editor|runner)$")


class GrantRead(BaseModel):
    id: uuid.UUID
    agent_id: uuid.UUID
    grantee_user_id: uuid.UUID | None
    grantee_team_id: uuid.UUID | None
    role: str
    created_at: datetime

    model_config = {"from_attributes": True}


# --- runs / steps (inspector reads; runtime fills) ----------------------


class RunRead(BaseModel):
    id: uuid.UUID
    agent_id: uuid.UUID
    agent_version_id: uuid.UUID
    owner_org_id: uuid.UUID | None
    initiated_by_user_id: uuid.UUID
    api_key_id: uuid.UUID | None
    conversation_id: uuid.UUID | None
    trace_id: str
    status: str
    total_tokens: int
    total_cost_usd: float
    latency_ms: int | None
    started_at: datetime | None
    finished_at: datetime | None
    error_code: str | None
    attempts: int = 0
    last_error: str | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class StepRead(BaseModel):
    id: uuid.UUID
    run_id: uuid.UUID
    seq: int
    kind: str
    status: str
    prompt_log_id: uuid.UUID | None
    trace_id: str | None
    latency_ms: int | None
    tokens: dict | None
    cost_usd: float | None
    error_code: str | None
    created_at: datetime

    model_config = {"from_attributes": True}


# --- secrets (write-only material; reads are metadata + hint) ----------


class SecretIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    kind: str = Field(pattern="^(provider|tool|mcp|integration)$")
    material: str = Field(min_length=1)
    expires_at: datetime | None = None
    owner_org_id: uuid.UUID | None = None


class SecretPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    expires_at: datetime | None = None


class SecretRead(BaseModel):
    id: uuid.UUID
    name: str
    kind: str
    current_version_no: int
    expires_at: datetime | None
    rotated_at: datetime | None
    masked_hint: str
    owner_org_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class RotateIn(BaseModel):
    material: str = Field(min_length=1)


class AccessEventRead(BaseModel):
    id: uuid.UUID
    secret_id: uuid.UUID
    actor_user_id: uuid.UUID | None
    purpose: dict
    created_at: datetime

    model_config = {"from_attributes": True}
