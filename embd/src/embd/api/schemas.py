"""embd internal API request/response DTOs. No ORM classes."""

from typing import Annotated, Literal

from pydantic import BaseModel, Field

# Per-item ceiling: ~8k-token model window x ~2 chars/token headroom ~=
# 16k chars, rounded down to 15000. The count cap (128) alone still admits
# 128 unbounded strings -> pre-inference OOM / worker hold; the total-byte
# guard in the router covers multibyte blowup on top of this.
MAX_INPUT_CHARS = 15000


class EmbedIn(BaseModel):
    """Legacy contract (kept, not removed): maps onto the same engine."""

    model_key: str = Field(min_length=1)
    inputs: list[Annotated[str, Field(max_length=MAX_INPUT_CHARS)]] = Field(
        min_length=1, max_length=128)
    kind: Literal["query", "document"] = "document"


class EmbedImageIn(BaseModel):
    model_key: str = Field(min_length=1)
    images_b64: list[str] = Field(min_length=1, max_length=32)
    instruction: str | None = Field(default=None, max_length=2000)


class EmbedOut(BaseModel):
    model_key: str
    dimensions: int
    embeddings: list[list[float]]
    tokens: int = 0


class EmbeddingsIn(BaseModel):
    model: str | None = Field(default=None, min_length=1)
    input: list[Annotated[str, Field(max_length=MAX_INPUT_CHARS)]] = Field(
        min_length=1, max_length=128)
    kind: Literal["query", "document"] = "document"


class EmbeddingsOut(BaseModel):
    model: str
    revision: str
    dimensions: int
    embeddings: list[list[float]]
    usage: dict = Field(default_factory=dict)
    request_id: str = ""
    took_ms: float = 0.0


class AdminModelIn(BaseModel):
    model_id: str = Field(min_length=1)
    revision: str | None = Field(
        default=None, min_length=1, max_length=64,
        pattern=r"^[A-Za-z0-9._-]{1,64}$")


class BenchmarkIn(BaseModel):
    texts: list[Annotated[str, Field(max_length=MAX_INPUT_CHARS)]] = Field(
        min_length=1, max_length=32)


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
