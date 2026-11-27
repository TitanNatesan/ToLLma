"""Backend-side embedding error taxonomy (HTTP-client view).

The execution engine lives in the separate ``embd`` service now; this module
carries only the error mapping the backend needs to interpret embd
responses. ``embd`` owns the identical taxonomy server-side; the wire
contract (status codes + error codes) is the source of truth.
"""

from __future__ import annotations

from typing import Literal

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
        if m is None:
            m = _re.search(r"embd error (\d{3})", text)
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
    if status is None and getattr(exc, "response", None) is None:
        name = type(exc).__name__.lower()
        if isinstance(exc, ConnectionError) or "connect" in name or "connect" in text:
            return EmbeddingModelUnavailableError(str(exc) or "embedding service unavailable")
    if status is not None and 500 <= int(status) < 600:
        return EmbeddingModelUnavailableError(str(exc))
    return EmbeddingError(str(exc))
