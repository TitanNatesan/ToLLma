"""Embedding engine contracts.

Builds against the PROPOSED ``embedding_models`` registry contract (ERD §10):
``model_key, provider, dimensions, metric, modalities, query_prefix,
doc_prefix, normalize, version, is_active``. Rows are consumed duck-typed
(``from_mapping``) so this engine works with the future ORM table AND with
plain dicts/seeds today — no hard dependency on another agent's model file.

Capability flags ``supports_text_embeddings`` / ``supports_multimodal_embeddings``
mirror ``AIModel`` (``models/registered_model.py``); when a row carries them
explicitly they win, otherwise they derive from ``modalities``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from tollms.core.exceptions import (
    ApplicationException,
    ErrorCode,
    ValidationError,
)

EmbeddingKind = Literal["query", "document"]
EmbeddingModality = Literal["text", "multimodal"]

MAX_BATCH = 128  # contract cap for POST /v1/embed


class EmbeddingError(ApplicationException):
    code = ErrorCode.PROVIDER_ERROR
    status_code = 502
    retryable = True


class EmbeddingModelNotFoundError(EmbeddingError):
    """Unknown model_key. Never falls back — explicit config wins, fail clearly."""

    code = ErrorCode.MODEL_NOT_FOUND
    status_code = 404
    retryable = False


class EmbeddingModelUnavailableError(EmbeddingError):
    """Known row but inactive/unreachable. Fail closed, never silently switch."""

    code = ErrorCode.MODEL_UNAVAILABLE
    status_code = 503


class EmbeddingCapabilityError(ValidationError):
    """Row/adapter lacks the required embedding flavor. 422, never fabricate."""

    code = ErrorCode.MODEL_NOT_CAPABLE


class EmbeddingAuthError(EmbeddingError):
    code = ErrorCode.INVALID_CREDENTIALS
    status_code = 502
    retryable = False


class EmbeddingDimensionError(EmbeddingError):
    """Provider dims != registry dims is a server bug (contract: 500)."""

    code = ErrorCode.PROVIDER_ERROR
    status_code = 500
    retryable = False


def normalize_embedding_error(exc: BaseException) -> EmbeddingError:
    """Map adapter/transport failures onto the embedding error taxonomy."""
    if isinstance(exc, EmbeddingError):
        return exc
    text = str(exc).lower()
    status = getattr(getattr(exc, "response", None), "status_code", None)
    if status is None:
        import re as _re  # local: module has no other regex need
        m = _re.search(r"provider error (\d{3})", text)
        status = int(m.group(1)) if m else None
    if status in (401, 403) or "unauthorized" in text or "invalid api key" in text:
        return EmbeddingAuthError(str(exc))
    if status == 404 or "model not found" in text or "does not exist" in text:
        return EmbeddingModelNotFoundError(str(exc))
    if status == 429 or "rate limit" in text:
        retryable = EmbeddingError("rate limited", retryable=True)
        retryable.code = ErrorCode.RATE_LIMITED
        retryable.status_code = 429
        return retryable  # type: ignore[return-value]
    if isinstance(exc, TimeoutError) or "timeout" in text or "timed out" in text:
        err = EmbeddingError(str(exc) or "embedding timeout")
        err.code = ErrorCode.TIMEOUT
        return err
    if status is not None and 500 <= int(status) < 600:
        return EmbeddingModelUnavailableError(str(exc))
    return EmbeddingError(str(exc))


@dataclass(frozen=True)
class EmbeddingModelInfo:
    """Runtime view of one ``embedding_models`` registry row (ERD §10)."""

    model_key: str
    provider: str = "local"
    dimensions: int | None = None  # None = UNVERIFIED, must not serve embeds
    metric: str = "cosine"
    modalities: tuple[str, ...] = ("text",)
    query_prefix: str = ""
    doc_prefix: str = ""
    normalize: bool = True
    version: str = "1"
    is_active: bool = True
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_mapping(cls, row: Any) -> "EmbeddingModelInfo":
        get = row.get if isinstance(row, dict) else lambda k, d=None: getattr(row, k, d)
        modalities = get("modalities", ("text",)) or ("text",)
        return cls(
            model_key=get("model_key"),
            provider=get("provider", "local"),
            dimensions=get("dimensions"),
            metric=get("metric", "cosine"),
            modalities=tuple(modalities),
            query_prefix=get("query_prefix", "") or "",
            doc_prefix=get("doc_prefix", "") or "",
            normalize=bool(get("normalize", True)),
            version=str(get("version", "1")),
            is_active=bool(get("is_active", True)),
            extra={k: get(k) for k in ("supports_text_embeddings", "supports_multimodal_embeddings")
                   if get(k) is not None},
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_key": self.model_key, "provider": self.provider,
            "dimensions": self.dimensions, "metric": self.metric,
            "modalities": list(self.modalities), "version": self.version,
            "is_active": self.is_active,
        }


def model_supports(row: EmbeddingModelInfo, flavor: EmbeddingModality) -> bool:
    """Capability check: explicit ``supports_*`` flags win, else ``modalities``."""
    flag = row.extra.get(f"supports_{flavor}_embeddings")
    if flag is not None:
        return bool(flag)
    return flavor in row.modalities


def l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0:
        return vec
    return [v / norm for v in vec]


class RegistryLike(Protocol):
    """Minimal registry surface the engine needs (DB table or in-memory seed)."""

    def get(self, model_key: str) -> EmbeddingModelInfo | None: ...
    def all(self) -> list[EmbeddingModelInfo]: ...
