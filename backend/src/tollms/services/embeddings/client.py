"""HTTP client for the internal embd service (stable internal API).

Used by gateway/workers. Internal Bearer auth (env-only secret), never a
user session. Error bodies map back onto the embedding error taxonomy.
"""

from __future__ import annotations

import os
from typing import Any

import httpx

from tollms.services.embeddings.errors import (
    EmbeddingKind,
    EmbeddingModelNotFoundError,
    EmbeddingModelUnavailableError,
    normalize_embedding_error,
)


def _base_url() -> str:
    return os.environ.get("EMBD_URL", "http://embd:8002").rstrip("/")


def _token() -> str | None:
    return os.environ.get("INTERNAL_EMBED_TOKEN") or None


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
            raise normalize_embedding_error(
                RuntimeError(f"embd error {r.status_code}: {r.text[:300]}"))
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
            raise EmbeddingModelNotFoundError(r.text[:300])
        if r.status_code >= 400:
            raise normalize_embedding_error(
                RuntimeError(f"embd error {r.status_code}: {r.text[:300]}"))
        return r.json()

    async def models(self) -> Any:
        return await self._get("/v1/models")

    async def health(self) -> Any:
        return await self._get("/health")

    async def ready(self) -> Any:
        return await self._get("/ready")
