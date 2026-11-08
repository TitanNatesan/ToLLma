"""Common embedding provider interface + adapters.

Interface (every adapter implements all of it):
- ``metadata`` — adapter identity + declared flavor capabilities.
- ``embed`` — one batch of vectors (query/document mode aware).
- ``health`` — live probe, never raises, never runs inference-heavy work.
- errors normalized via ``normalize_embedding_error``.

Adapters here: OpenAI-compatible ``/embeddings`` endpoint + generic
custom-endpoint adapter (self-hosted TEI/vLLM/custom shapes). No model ids
are hardcoded — model selection lives in the registry/resolution layer.
"""

from __future__ import annotations

import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Literal

import httpx

from tollms.services.embeddings.types import (
    EmbeddingKind,
    EmbeddingModality,
    normalize_embedding_error,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AdapterMetadata:
    name: str
    endpoint: str
    supports_text_embeddings: bool = True
    supports_multimodal_embeddings: bool = False


@dataclass(frozen=True)
class AdapterHealth:
    ok: bool
    latency_ms: float
    detail: str = ""


class EmbeddingAdapter(ABC):
    """Common provider interface. ``embed`` raises normalized EmbeddingError."""

    metadata: AdapterMetadata

    @abstractmethod
    async def embed(
        self, inputs: list[str], *, model: str, kind: EmbeddingKind = "document",
    ) -> list[list[float]]:
        """Vectors for each input, order-preserved. Unsupported flavors raise."""

    async def embed_batch(
        self, inputs: list[str], *, model: str, kind: EmbeddingKind = "document",
        max_batch: int = 128,
    ) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(inputs), max_batch):
            out.extend(await self.embed(inputs[i:i + max_batch], model=model, kind=kind))
        return out

    @abstractmethod
    async def health(self) -> AdapterHealth:
        """Liveness probe. Never raises; ``ok=False`` carries the detail."""

    def require_flavor(self, modality: EmbeddingModality) -> None:
        from tollms.services.embeddings.types import EmbeddingCapabilityError

        supported = (
            self.metadata.supports_multimodal_embeddings
            if modality == "multimodal" else self.metadata.supports_text_embeddings
        )
        if not supported:
            raise EmbeddingCapabilityError(
                f"adapter {self.metadata.name} does not support {modality} embeddings"
            )


class OpenAICompatibleEmbeddingAdapter(EmbeddingAdapter):
    """POST ``{base_url}/embeddings`` with ``{model, input}`` (OpenAI shape).

    Covers OpenAI, Azure-compat, Ollama/vLLM/LiteLLM providers and any
    self-hosted OpenAI-compatible endpoint. Multimodal inputs are out of
    scope for this shape — declare ``supports_multimodal_embeddings`` only
    when the deployment documents it.
    """

    def __init__(
        self,
        base_url: str = "https://api.openai.com/v1",
        api_key: str | None = None,
        extra_headers: dict[str, str] | None = None,
        timeout: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
        supports_multimodal_embeddings: bool = False,
        name: str = "openai-compatible",
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._extra_headers = extra_headers or {}
        self._timeout = timeout
        self._transport = transport
        self.metadata = AdapterMetadata(
            name=name, endpoint="embeddings",
            supports_multimodal_embeddings=supports_multimodal_embeddings,
        )

    def _headers(self) -> dict[str, str]:
        headers = dict(self._extra_headers)
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    async def embed(self, inputs: list[str], *, model: str,
                    kind: EmbeddingKind = "document") -> list[list[float]]:
        try:
            async with httpx.AsyncClient(
                transport=self._transport, timeout=self._timeout,
            ) as client:
                r = await client.post(
                    f"{self._base_url}/embeddings",
                    json={"model": model, "input": inputs}, headers=self._headers(),
                )
            if r.status_code >= 400:
                raise RuntimeError(f"provider error {r.status_code}: {r.text[:300]}")
            data = r.json().get("data") or []
            vecs = [item["embedding"] for item in data
                    if isinstance(item, dict) and item.get("embedding")]
            if len(vecs) != len(inputs):
                raise RuntimeError(
                    f"provider returned {len(vecs)} vectors for {len(inputs)} inputs")
            return vecs
        except Exception as exc:
            logger.warning("embedding request failed: %s", exc)
            raise normalize_embedding_error(exc) from exc

    async def health(self) -> AdapterHealth:
        start = time.monotonic()
        try:
            async with httpx.AsyncClient(
                transport=self._transport, timeout=5.0,
            ) as client:
                r = await client.get(f"{self._base_url}/models", headers=self._headers())
            ms = (time.monotonic() - start) * 1000
            if r.status_code >= 400:
                return AdapterHealth(ok=False, latency_ms=ms, detail=f"HTTP {r.status_code}")
            return AdapterHealth(ok=True, latency_ms=ms)
        except Exception as exc:
            return AdapterHealth(ok=False, latency_ms=(time.monotonic() - start) * 1000,
                                 detail=str(exc)[:200])


PayloadBuilder = Any  # ``(inputs, model, kind) -> dict`` callable


class CustomEndpointEmbeddingAdapter(EmbeddingAdapter):
    """Self-hosted/custom endpoint with configurable path + payload shape.

    Defaults speak a ``{model, inputs, kind}`` JSON body and read vectors
    from ``embeddings`` (or OpenAI-style ``data[].embedding``). Override via
    ``payload_builder`` / ``response_parser`` for exotic deployments.
    """

    def __init__(
        self,
        base_url: str,
        path: str = "/embed",
        api_key: str | None = None,
        headers: dict[str, str] | None = None,
        timeout: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
        supports_multimodal_embeddings: bool = False,
        name: str = "custom-endpoint",
        payload_builder: PayloadBuilder | None = None,
        response_parser: Any | None = None,
    ) -> None:
        self._url = base_url.rstrip("/") + path
        self._api_key = api_key
        self._headers = headers or {}
        self._timeout = timeout
        self._transport = transport
        self._payload_builder = payload_builder
        self._response_parser = response_parser or _default_parse
        self.metadata = AdapterMetadata(
            name=name, endpoint="embeddings",
            supports_multimodal_embeddings=supports_multimodal_embeddings,
        )

    async def embed(self, inputs: list[str], *, model: str,
                    kind: EmbeddingKind = "document") -> list[list[float]]:
        body = (
            self._payload_builder(inputs, model, kind)
            if self._payload_builder
            else {"model": model, "inputs": inputs, "kind": kind}
        )
        headers = dict(self._headers)
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        try:
            async with httpx.AsyncClient(
                transport=self._transport, timeout=self._timeout,
            ) as client:
                r = await client.post(self._url, json=body, headers=headers)
            if r.status_code >= 400:
                raise RuntimeError(f"provider error {r.status_code}: {r.text[:300]}")
            vecs = self._response_parser(r.json(), len(inputs))
            if len(vecs) != len(inputs):
                raise RuntimeError(
                    f"provider returned {len(vecs)} vectors for {len(inputs)} inputs")
            return vecs
        except Exception as exc:
            logger.warning("custom embedding request failed: %s", exc)
            raise normalize_embedding_error(exc) from exc

    async def health(self) -> AdapterHealth:
        start = time.monotonic()
        base = self._url.rsplit("/", 1)[0]
        try:
            async with httpx.AsyncClient(
                transport=self._transport, timeout=5.0,
            ) as client:
                # Prefer an explicit health path; fall back to base liveness.
                r = await client.get(f"{base}/health")
                if r.status_code == 404:
                    r = await client.get(base)
            ms = (time.monotonic() - start) * 1000
            return AdapterHealth(ok=r.status_code < 500, latency_ms=ms,
                                 detail="" if r.status_code < 500 else f"HTTP {r.status_code}")
        except Exception as exc:
            return AdapterHealth(ok=False, latency_ms=(time.monotonic() - start) * 1000,
                                 detail=str(exc)[:200])


def _default_parse(payload: dict, expected: int) -> list[list[float]]:
    if isinstance(payload.get("embeddings"), list):
        return payload["embeddings"]
    data = payload.get("data") or []
    return [item["embedding"] for item in data
            if isinstance(item, dict) and item.get("embedding")]


AdapterKind = Literal["openai-compatible", "custom"]
ADAPTER_KINDS: tuple[str, ...] = ("openai-compatible", "custom")


def build_adapter(kind: str, **kwargs: Any) -> EmbeddingAdapter:
    """Adapter factory. Unknown kinds raise — never silently substitute."""
    if kind == "openai-compatible":
        return OpenAICompatibleEmbeddingAdapter(**kwargs)
    if kind == "custom":
        return CustomEndpointEmbeddingAdapter(**kwargs)
    raise ValueError(f"unknown embedding adapter kind: {kind!r} "
                     f"(expected one of {ADAPTER_KINDS})")

