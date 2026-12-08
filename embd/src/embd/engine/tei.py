"""Minimal TEI (text-embeddings-inference) HTTP client.

TEI serves the OpenAI-compatible ``POST /v1/embeddings`` plus ``GET /health``
on an internal-only port. Only TEXT embeddings for BERT-compatible catalog
models are routed here (see ``ModelSpec.tei_compatible``); image/multimodal
and non-compatible models stay on the local sentence-transformers runtime.
"""

from __future__ import annotations

import logging

import httpx

from embd.engine.types import (
    EmbeddingError,
    EmbeddingModelUnavailableError,
    normalize_embedding_error,
)

logger = logging.getLogger(__name__)

_TIMEOUT = httpx.Timeout(30.0, connect=3.0)
_MAX_BODY = 200  # error-body excerpt cap (never a full upstream dump)


class TeiClient:
    """Thin async client; every failure maps onto the embedding taxonomy."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")

    async def health(self) -> bool:
        """Liveness probe. Never raises; False carries the reason in logs."""
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                resp = await client.get(f"{self.base_url}/health")
            return resp.status_code == 200
        except Exception as exc:  # noqa: BLE001 - probe must never raise
            logger.debug("TEI health probe failed: %s", exc)
            return False

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """One batch of vectors, order-preserved (sorted by response index)."""
        try:
            async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
                resp = await client.post(f"{self.base_url}/v1/embeddings",
                                         json={"input": texts})
        except Exception as exc:  # connect/timeout: the sidecar is unavailable
            raise EmbeddingModelUnavailableError(
                f"TEI unreachable at {self.base_url}: {exc}") from exc
        if resp.status_code != 200:
            body = resp.text[:_MAX_BODY]
            if resp.status_code >= 500:
                raise EmbeddingModelUnavailableError(
                    f"TEI error {resp.status_code}: {body}")
            # 4xx: reuse the shared taxonomy exactly like the ST path
            # (429 rate limit, 401/403 auth, 404 model, else provider error).
            raise normalize_embedding_error(httpx.HTTPStatusError(
                f"TEI rejected input ({resp.status_code}): {body}",
                request=resp.request, response=resp))
        try:
            rows = sorted(resp.json().get("data") or [],
                          key=lambda row: row.get("index", 0))
            vecs = [[float(x) for x in row["embedding"]] for row in rows]
        except Exception as exc:  # malformed body: never fabricate vectors
            raise EmbeddingError(f"TEI returned an invalid response: {exc}") from exc
        if len(vecs) != len(texts):
            raise EmbeddingError(
                f"TEI returned {len(vecs)} vectors for {len(texts)} inputs")
        return vecs
