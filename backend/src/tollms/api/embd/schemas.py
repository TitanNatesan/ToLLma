"""embd internal API request/response DTOs. No ORM classes."""

from typing import Literal

from pydantic import BaseModel, Field


class EmbedIn(BaseModel):
    model_key: str = Field(min_length=1)
    inputs: list[str] = Field(min_length=1, max_length=128)
    kind: Literal["query", "document"] = "document"


class EmbedOut(BaseModel):
    model_key: str
    dimensions: int
    embeddings: list[list[float]]
    tokens: int = 0


class EmbeddingModelRead(BaseModel):
    model_key: str
    provider: str
    dimensions: int | None
    metric: str
    modalities: list[str]
    version: str
    is_active: bool


class HealthRead(BaseModel):
    status: str
    model_keys: list[str]


class ReadyRead(BaseModel):
    ready: bool
    model_keys: list[str]
    detail: str = ""
