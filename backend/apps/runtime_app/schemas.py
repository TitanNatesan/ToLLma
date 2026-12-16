"""Versioned internal wire models (provider-runtime side of INTER_SERVICE_CONTRACTS.md).

Field-for-field mirror of ``docs/migration/contracts/*.schema.json`` for the
provider-runtime-owned contracts (§4 UnifiedProviderRequest, §5 ProviderStreamChunk,
§6 ProviderResponse, §7 ProviderError). Core chat/media shapes reuse the
canonical dataclasses (converted in ``wiring``); only the NEW envelope
fields (request_id, deadline_ms, credential_ref, service_identity,
idempotency_key) originate here.

``extra="ignore"`` everywhere: contract §1 — consumers ignore unknown
fields for forward compat within v1.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_IDEMPOTENCY_RE = re.compile(r"^[A-Za-z0-9:_\-.]{1,128}$")


class _Wire(BaseModel):
    model_config = ConfigDict(extra="ignore")


class CredentialRef(_Wire):
    """Opaque broker reference. Raw secrets NEVER ride this contract (ADR-11)."""

    ref: str = Field(min_length=1)
    expires_at: datetime


class MediaPartIn(_Wire):
    kind: str
    mime_type: str
    data_b64: str
    filename: str = ""


class ChatMessageIn(_Wire):
    role: str
    content: str
    media: list[MediaPartIn] = Field(default_factory=list)
    extra: dict[str, Any] = Field(default_factory=dict)


class UnifiedProviderRequest(_Wire):
    """gateway->provider-runtime POST /internal/v1/invoke body (contract §4)."""

    endpoint: str
    model_identifier: str = Field(min_length=1)
    messages: list[ChatMessageIn] = Field(default_factory=list)
    stream: bool = False
    system: str | None = None
    max_tokens: int | None = Field(default=None, gt=0)
    temperature: float | None = None
    top_p: float | None = None
    stop: list[str] | None = None
    tools: list[dict[str, Any]] | None = None
    tool_choice: Any = None
    reasoning_level: str | None = None
    prompt: str = ""
    media_options: dict[str, Any] = Field(default_factory=dict)
    raw: dict[str, Any] = Field(default_factory=dict)
    response_format: str = "openai"
    # Additive v1 fields: provider family + registered model metadata/caching
    # plan so the runtime can apply capability flags without model rows.
    provider_type: str | None = None
    model_metadata: dict[str, Any] = Field(default_factory=dict)
    prompt_cache: dict[str, Any] | None = None
    request_id: str = Field(min_length=1)
    deadline_ms: int = Field(ge=1)
    credential_ref: CredentialRef
    service_identity: str = Field(min_length=1)
    idempotency_key: str | None = Field(default=None, max_length=128)

    @field_validator("idempotency_key")
    @classmethod
    def _idempotency_shape(cls, value: str | None) -> str | None:
        if value is not None and not _IDEMPOTENCY_RE.match(value):
            raise ValueError("idempotency_key must match ^[A-Za-z0-9:_\\-.]{1,128}$")
        return value


class ProviderStreamChunkBody(_Wire):
    """provider-runtime->gateway SSE event payload (contract §5, verbatim StreamChunk)."""

    delta: str = ""
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    reasoning_tokens: int | None = None
    images: list = Field(default_factory=list)
    tool_call_delta: dict[str, Any] | None = None
    finish_reason: str | None = None


class MediaOutput(_Wire):
    kind: str
    mime_type: str
    data_b64: str
    filename: str = ""


class ProviderResponseBody(_Wire):
    """provider-runtime->gateway non-streaming result (contract §6 + additive)."""

    text: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    reasoning_tokens: int = 0
    images: list = Field(default_factory=list)
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    finish_reason: str | None = None
    # Additive endpoint fields (ignored by v1 chat consumers).
    embeddings: list[list[float]] | None = None
    media: list[MediaOutput] = Field(default_factory=list)
    media_usage: dict[str, Any] | None = None


class ProbeRequest(_Wire):
    """POST /internal/v1/probe body: exactly one credential carrier."""

    provider_type: str = Field(min_length=1)
    credentials: dict[str, Any] | None = None
    credential_ref: CredentialRef | None = None
    service_identity: str | None = None

    @model_validator(mode="after")
    def _one_carrier(self) -> ProbeRequest:
        if (self.credentials is None) == (self.credential_ref is None):
            raise ValueError("exactly one of credentials / credential_ref is required")
        return self


class ProbeModelInfo(_Wire):
    model_id: str
    name: str
    endpoint_type: str = "chat_completions"
    context_window: int | None = None
    max_output_tokens: int | None = None
    primary_endpoint: str | None = None
    supported_endpoints: list[str] = Field(default_factory=list)


class ProbeResponse(_Wire):
    valid: bool
    message: str
    latency_ms: float
    models: list[ProbeModelInfo] = Field(default_factory=list)
