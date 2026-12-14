"""HTTP client for the internal embd service (stable internal API).

Used by gateway/workers. Internal Bearer auth (env-only secret), never a
user session. Error bodies map back onto the embedding error taxonomy.

Text path is POST /v1/embeddings (``embed_texts``); the legacy
``embed()`` wrapper delegates to it for compat during the transition.
Admin calls (download/switch/benchmark) carry the same server-side token.
"""

from __future__ import annotations

import os
from typing import Any

import httpx
import logging

from tollms.core.config import get_settings
from tollms.services.clients.transport import pooled_client
from tollms.services.embeddings.errors import (
    EmbeddingKind,
    EmbeddingModelNotFoundError,
    EmbeddingModelUnavailableError,
    normalize_embedding_error,
)

logger = logging.getLogger(__name__)


def _base_url() -> str:
    # Single slot: Settings owns canonical EMBEDDING_BASE_URL + legacy
    # EMBD_URL fallback via AliasChoices — no second winner here.
    return get_settings().embedding_base_url.rstrip("/")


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
    """Thin wrapper over POST /v1/embeddings + /v1/embed-image, /v1/models,
    /v1/status and the /v1/admin/* surface (server-side token only)."""

    def __init__(self, base_url: str | None = None, token: str | None = None,
                 timeout: float = 300.0,
                 transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._base_url = (base_url or _base_url()).rstrip("/")
        self._token = token if token is not None else _token()
        self._timeout = timeout
        self._transport = transport

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token}"} if self._token else {}

    async def _get(self, path: str) -> Any:
        if self._transport is not None:
            # Test-only path: MockTransport injection (tester-owned tests).
            async with httpx.AsyncClient(
                transport=self._transport, timeout=self._timeout,
            ) as client:
                r = await client.get(f"{self._base_url}{path}", headers=self._headers())
        else:
            r = await pooled_client().get(
                f"{self._base_url}{path}", headers=self._headers(), timeout=self._timeout
            )
        if r.status_code == 401:
            raise EmbeddingModelUnavailableError("embd internal auth rejected (401)")
        if r.status_code >= 400:
            # Upstream bodies never reach callers: generic code, detail in logs.
            logger.warning("embd %s error %s: %s", path, r.status_code,
                           r.text[:500])
            raise normalize_embedding_error(
                RuntimeError(f"embd error {r.status_code}"))
        return r.json()

    async def _post(self, path: str, payload: dict[str, Any],
                    model_key: str) -> dict:
        try:
            if self._transport is not None:
                # Test-only path: MockTransport injection (tester-owned tests).
                async with httpx.AsyncClient(
                    transport=self._transport, timeout=self._timeout,
                ) as client:
                    r = await client.post(
                        f"{self._base_url}{path}",
                        json=payload, headers=self._headers(),
                    )
            else:
                r = await pooled_client().post(
                    f"{self._base_url}{path}",
                    json=payload, headers=self._headers(), timeout=self._timeout,
                )
        except Exception as exc:
            raise normalize_embedding_error(exc) from exc
        if r.status_code == 404:
            logger.warning("embd model %r not found", model_key)
            raise EmbeddingModelNotFoundError(
                f"embedding model {model_key!r} not found")
        if r.status_code >= 400:
            logger.warning("embd %s error %s: %s", path, r.status_code,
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

    async def embed_texts(self, model: str, inputs: list[str],
                          kind: EmbeddingKind = "document") -> dict:
        """Embed texts via POST /v1/embeddings (queries use kind="query",
        chunk indexing uses kind="document")."""
        return await self._post("/v1/embeddings",
                                {"model": model, "input": inputs, "kind": kind},
                                model)

    async def embed(self, model_key: str, inputs: list[str],
                    kind: EmbeddingKind = "document") -> dict:
        """Legacy entrypoint: delegates to POST /v1/embeddings (compat)."""
        return await self.embed_texts(model_key, inputs, kind=kind)

    async def embed_image(self, model_key: str, images_b64: list[str],
                      instruction: str | None = None) -> dict:
        """Joint text-image space: POST /v1/embed-image (same taxonomy)."""
        body: dict[str, Any] = {"model_key": model_key,
                                "images_b64": images_b64}
        if instruction is not None:
            body["instruction"] = instruction
        try:
            if self._transport is not None:
                # Test-only path: MockTransport injection (tester-owned tests).
                async with httpx.AsyncClient(
                    transport=self._transport, timeout=self._timeout,
                ) as client:
                    r = await client.post(
                        f"{self._base_url}/v1/embed-image",
                        json=body, headers=self._headers(),
                    )
            else:
                r = await pooled_client().post(
                    f"{self._base_url}/v1/embed-image",
                    json=body, headers=self._headers(), timeout=self._timeout,
                )
        except Exception as exc:
            raise normalize_embedding_error(exc) from exc
        if r.status_code == 404:
            logger.warning("embd model %r not found", model_key)
            raise EmbeddingModelNotFoundError(
                f"embedding model {model_key!r} not found")
        if r.status_code >= 400:
            logger.warning("embd embed-image error %s: %s", r.status_code,
                           r.text[:500])
            raise normalize_embedding_error(
                RuntimeError(f"embd error {r.status_code}"))
        try:
            out = r.json()
        except ValueError as exc:
            logger.warning("embd returned non-JSON", exc_info=True)
            raise EmbeddingModelUnavailableError(
                "embedding service unavailable") from exc
        _check_wire_shape(out, model_key)
        return out

    async def get_status(self) -> Any:
        """Live embd status (active model, dims, lifecycle, capabilities)."""
        return await self._get("/v1/status")

    async def models(self) -> Any:
        return await self._get("/v1/models")

    async def list_models(self) -> Any:
        """Embd model catalog (model_id, revision, dims, downloaded,
        capabilities). Same Bearer token, server-side only."""
        return await self._get("/v1/models")

    async def admin_download(self, model_id: str,
                             revision: str | None = None) -> Any:
        payload: dict[str, Any] = {"model_id": model_id}
        if revision is not None:
            payload["revision"] = revision
        return await self._admin_post("/v1/admin/download", payload)

    async def admin_downloads(self) -> Any:
        return await self._get("/v1/admin/downloads")

    async def admin_switch(self, model_id: str,
                           revision: str | None = None) -> Any:
        payload: dict[str, Any] = {"model_id": model_id}
        if revision is not None:
            payload["revision"] = revision
        return await self._admin_post("/v1/admin/switch", payload)

    async def admin_benchmark(self, payload: dict[str, Any] | list[str]) -> Any:
        body: dict[str, Any] = (
            {"texts": list(payload)} if isinstance(payload, list)
            else dict(payload))
        if "inputs" in body and "texts" not in body:
            body["texts"] = body.pop("inputs")
        body.pop("model", None)
        body.pop("inputs", None)
        return await self._admin_post("/v1/admin/benchmark", body)

    async def _admin_post(self, path: str, payload: dict[str, Any]) -> Any:
        try:
            if self._transport is not None:
                # Test-only path: MockTransport injection (tester-owned tests).
                async with httpx.AsyncClient(
                    transport=self._transport, timeout=self._timeout,
                ) as client:
                    r = await client.post(
                        f"{self._base_url}{path}",
                        json=payload, headers=self._headers(),
                    )
            else:
                r = await pooled_client().post(
                    f"{self._base_url}{path}",
                    json=payload, headers=self._headers(), timeout=self._timeout,
                )
        except Exception as exc:
            raise normalize_embedding_error(exc) from exc
        if r.status_code == 401:
            raise EmbeddingModelUnavailableError("embd internal auth rejected (401)")
        if r.status_code == 404:
            logger.warning("embd admin %s unknown model: %s", path,
                           str(payload)[:200])
            raise EmbeddingModelNotFoundError("embedding model not found")
        if r.status_code >= 400:
            logger.warning("embd %s error %s: %s", path, r.status_code,
                           r.text[:500])
            raise normalize_embedding_error(
                RuntimeError(f"embd error {r.status_code}"))
        try:
            return r.json()
        except ValueError as exc:
            logger.warning("embd returned non-JSON", exc_info=True)
            raise EmbeddingModelUnavailableError(
                "embedding service unavailable") from exc

    async def health(self) -> Any:
        return await self._get("/health")

    async def ready(self) -> Any:
        return await self._get("/ready")
