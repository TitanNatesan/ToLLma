"""HTTP client for the internal embd service (stable internal API).

Used by gateway/workers. Internal Bearer auth (env-only secret), never a
user session. Error bodies map back onto the embedding error taxonomy.
"""

from __future__ import annotations

import os
from typing import Any

import httpx
import logging

from tollms.services.embeddings.errors import (
    EmbeddingKind,
    EmbeddingModelNotFoundError,
    EmbeddingModelUnavailableError,
    normalize_embedding_error,
)

logger = logging.getLogger(__name__)


def _base_url() -> str:
    return os.environ.get("EMBD_URL", "http://embd:8002").rstrip("/")


def _token() -> str | None:
    return os.environ.get("INTERNAL_EMBED_TOKEN") or None


def _check_wire_shape(body: Any, model_key: str) -> None:
    """Validate the embd wire response: embeddings list + int dims.

    Malformed payloads map to 503 (never a KeyError/TypeError 500); the raw
    shape stays in server logs only.
    """
    embeddings = body.get("embeddings") if isinstance(body, dict) else None
    dims = body.get("dimensions") if isinstance(body, dict) else None
    if (not isinstance(embeddings, list) or not embeddings
            or not all(isinstance(v, list) and v
                       and all(isinstance(x, (int, float)) for x in v)
                       for v in embeddings)
            or not isinstance(dims, int) or isinstance(dims, bool)):
        logger.warning("embd model %r returned malformed shape: %r",
                       model_key, str(body)[:500])
        raise EmbeddingModelUnavailableError("embedding service unavailable")


class EmbdClient:
    """Thin wrapper over POST /v1/embed, GET /v1/models, /health, /ready."""

    def __init__(self, base_url: str | None = None, token: str | None = None,
                 timeout: float = 60.0,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._base_url = (base_url or _base_url()).rstrip("/")
        self._token = token if token is not None else _token()
        self._timeout = timeout
        self._transport = transport

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"} if self._token else {}

    async def _get(self, path: str) -> Any:
        async with httpx.AsyncClient(
            transport=self._transport, timeout=self._timeout,
        ) as client:
            r = await client.get(f"{self._base_url}{path}", headers=self._headers())
        if r.status_code == 401:
            raise EmbeddingModelUnavailableError("embd internal auth rejected (401)")
        if r.status_code >= 400:
            # Upstream bodies never reach callers: generic code, detail in logs.
            logger.warning("embd %s error %s: %s", path, r.status_code,
                           r.text[:500])
            raise normalize_embedding_error(
                RuntimeError(f"embd error {r.status_code}"))
        return r.json()

    async def embed(self, model_key: str, inputs: list[str],
                    kind: EmbeddingKind = "document") -> dict:
        try:
            async with httpx.AsyncClient(
                transport=self._transport, timeout=self._timeout,
            ) as client:
                r = await client.post(
                    f"{self._base_url}/v1/embed",
                    json={"model_key": model_key, "inputs": inputs, "kind": kind},
                    headers=self._headers(),
                )
        except Exception as exc:
            raise normalize_embedding_error(exc) from exc
        if r.status_code == 404:
            logger.warning("embd model %r not found", model_key)
            raise EmbeddingModelNotFoundError(
                f"embedding model {model_key!r} not found")
        if r.status_code >= 400:
            logger.warning("embd embed error %s: %s", r.status_code,
                           r.text[:500])
            raise normalize_embedding_error(
                RuntimeError(f"embd error {r.status_code}"))
        try:
            body = r.json()
        except ValueError as exc:
            logger.warning("embd returned non-JSON", exc_info=True)
            raise EmbeddingModelUnavailableError(
                "embedding service unavailable") from exc
        _check_wire_shape(body, model_key)
        return body

    async def models(self) -> Any:
        return await self._get("/v1/models")

    async def health(self) -> Any:
        return await self._get("/health")

    async def ready(self) -> Any:
        return await self._get("/ready")
