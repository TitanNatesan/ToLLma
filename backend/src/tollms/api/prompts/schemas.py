"""Prompt library DTOs. Field names mirror the frontend contract (§3)."""

import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class TemplateIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = None
    variable_schema: dict | None = None
    owner_org_id: uuid.UUID | None = None


class TemplatePatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    is_archived: bool | None = None


class TemplateRead(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    variable_schema: dict | None
    owner_org_id: uuid.UUID | None
    is_archived: bool
    current_version_id: uuid.UUID | None
    current_version_no: int | None = None
    version_count: int | None = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class VersionIn(BaseModel):
    system_text: str | None = None
    user_template: str = Field(min_length=1)
    params: dict | None = None
    slot: str | None = Field(default=None, max_length=64)
    agent_version_id: uuid.UUID | None = None


class VersionRead(BaseModel):
    id: uuid.UUID
    template_id: uuid.UUID
    version_no: int
    system_text: str | None
    user_template: str
    params: dict | None
    slot: str | None
    agent_version_id: uuid.UUID | None
    sha256: str
    status: str
    published_at: datetime | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class PublishIn(BaseModel):
    version_no: int = Field(ge=1)


class ArchiveVersionIn(BaseModel):
    version_no: int = Field(ge=1)


class RenderIn(BaseModel):
    version_no: int | None = Field(default=None, ge=1)
    variables: dict[str, str] = Field(default_factory=dict)


class RenderOut(BaseModel):
    system_text: str
    user_text: str
    missing: list[str]


class TestIn(BaseModel):
    version_no: int | None = Field(default=None, ge=1)
    variables: dict[str, str] | None = None
    model_id: uuid.UUID | None = None


class TestOut(BaseModel):
    output: str
    tokens: dict[str, int]
    cost_usd: float
    prompt_log_id: uuid.UUID | None
    trace_id: str | None


class CompareIn(BaseModel):
    a_version_no: int = Field(ge=1)
    b_version_no: int = Field(ge=1)
    variables: dict[str, str] | None = None
    model_id: uuid.UUID | None = None


class CompareOut(BaseModel):
    a: TestOut
    b: TestOut


class AssociationIn(BaseModel):
    prompt_version_id: uuid.UUID
    agent_version_id: uuid.UUID
    slot: str = Field(default="default", min_length=1, max_length=64)


class AssociationRead(BaseModel):
    agent_version_id: uuid.UUID
    prompt_version_id: uuid.UUID
    template_id: uuid.UUID
    version_no: int
    slot: str
    version_status: str
    created_at: datetime


class SlotRenderIn(BaseModel):
    agent_version_id: uuid.UUID
    slot: str = Field(default="default", min_length=1, max_length=64)
    variables: dict[str, str] = Field(default_factory=dict)
