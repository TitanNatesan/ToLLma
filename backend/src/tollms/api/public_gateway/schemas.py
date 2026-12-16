"""Public gateway request schemas for the media edge.

Media payloads stay intentionally loose so provider extension fields pass
through to the translators and adapters; the translators own the semantic
validation with clear `ValidationError`s. Public LLM chat ingress is owned by
the Rust gateway.
"""

from pydantic import BaseModel, ConfigDict, Field


class _Loose(BaseModel):
    """Base for wire payloads: unknown fields are kept for pass-through."""

    model_config = ConfigDict(extra="allow")


class ImageGenerationRequest(_Loose):
    """POST /v1/images/generations."""

    model: str = Field(min_length=1)
    prompt: str = Field(min_length=1)
    size: str = "1024x1024"
    quality: str = "low"
    n: int = Field(default=1, ge=1, le=10)


class ImageEditRequest(ImageGenerationRequest):
    """POST /v1/images/edits (base64 image + prompt)."""

    image: str = Field(min_length=1)


class VideoGenerationRequest(_Loose):
    """POST /v1/videos/generations."""

    model: str = Field(min_length=1)
    prompt: str = Field(min_length=1)
    size: str = "1280x720"
    seconds: str | int | float | None = None
