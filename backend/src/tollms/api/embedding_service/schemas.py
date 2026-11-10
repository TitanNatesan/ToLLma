"""Embedding-service management DTOs. Bearer tokens never appear here."""

import uuid
from typing import Any

from pydantic import BaseModel, Field


class ServiceConfigIn(BaseModel):
    model_id: str = Field(min_length=1, max_length=256)
    revision: str | None = Field(default=None, max_length=128)
    device: str | None = Field(default=None, max_length=64)
    precision: str | None = Field(default=None, max_length=32)
    batch_size: int | None = Field(default=None, gt=0)
    concurrency: int | None = Field(default=None, gt=0)
    normalize: bool | None = None


class SwitchIn(BaseModel):
    model_id: str = Field(min_length=1, max_length=256)
    revision: str | None = Field(default=None, min_length=1, max_length=64,
        pattern=r"^[A-Za-z0-9._-]{1,64}$")


class DownloadIn(BaseModel):
    model_id: str = Field(min_length=1, max_length=256)
    revision: str | None = Field(default=None, min_length=1, max_length=64,
        pattern=r"^[A-Za-z0-9._-]{1,64}$")


class BenchmarkIn(BaseModel):
    model_id: str | None = Field(default=None, max_length=256)
    texts: list[str] | None = Field(default=None, max_length=32)


class KBPinRead(BaseModel):
    model_key: str
    dimensions: int | None
    kb_count: int
    collections: list[str]


class ServiceStatusRead(BaseModel):
    embd: dict[str, Any]
    platform_default: str
    active_model: dict[str, Any]
    kb_pins: list[KBPinRead]
    catalog_error: str | None = None


class ServicePlanRead(BaseModel):
    model_id: str
    revision: str | None
    dimensions: int | None
    dimensions_source: str
    dimensions_changed: bool | None
    re_embedding_needed: bool
    affected_collections: list[str]
    device: str | None = None
    precision: str | None = None
    batch_size: int | None = None
    concurrency: int | None = None
    normalize: bool | None = None
    applied: bool = False


class SwitchRead(BaseModel):
    model_id: str
    revision: str | None
    dimensions: int
    registry_model_key: str
    registry_row_id: uuid.UUID
    platform_default: str
    previous_active: dict[str, Any]


class DownloadRead(BaseModel):
    result: dict[str, Any]


class DownloadsRead(BaseModel):
    result: dict[str, Any]


class BenchmarkRead(BaseModel):
    result: dict[str, Any]
