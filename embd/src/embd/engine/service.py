"""Embedding engine: resolve → capability-check → dispatch → verify dims."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from embd.engine.adapters import EmbeddingAdapter
from embd.engine.resolution import resolve_embedding_model
from embd.engine.types import (
    EmbeddingDimensionError,
    EmbeddingKind,
    EmbeddingModality,
    EmbeddingModelInfo,
    RegistryLike,
    l2_normalize,
)

logger = logging.getLogger(__name__)


@dataclass
class EmbedResult:
    model_key: str
    dimensions: int
    embeddings: list[list[float]]
    tokens: int = 0  # providers rarely report usage for embeds; best-effort


class EmbeddingService:
    """Stateless engine. Registry + adapter factory injected (DB or seed)."""

    def __init__(
        self,
        registry: RegistryLike,
        adapter_factory,  # (row: EmbeddingModelInfo) -> EmbeddingAdapter
        platform_default: str | None,
    ) -> None:
        self._registry = registry
        self._adapters = adapter_factory
        self._platform_default = platform_default

    async def embed_texts(
        self,
        inputs: list[str],
        *,
        kind: EmbeddingKind = "document",
        modality: EmbeddingModality = "text",
        org_default: str | None = None,
        user_override: str | None = None,
        resource_pin: str | None = None,
    ) -> EmbedResult:
        from embd.engine.types import EmbeddingError

        if not inputs:
            raise EmbeddingError("no inputs to embed")
        row = resolve_embedding_model(
            self._registry, platform_default=self._platform_default,
            org_default=org_default, user_override=user_override,
            resource_pin=resource_pin, modality=modality,
        )
        adapter: EmbeddingAdapter = self._adapters(row)
        adapter.require_flavor(modality)
        prefix = row.query_prefix if kind == "query" else row.doc_prefix
        prepared = [f"{prefix}{t}" if prefix and not t.startswith(prefix) else t
                    for t in inputs]
        try:
            vectors = await adapter.embed_batch(prepared, model=row.model_key, kind=kind)
        except EmbeddingError:
            raise
        except Exception as exc:  # adapter contract says normalized; backstop anyway
            logger.exception("embedding adapter leaked unnormalized error")
            raise EmbeddingError(str(exc)) from exc
        if (not isinstance(vectors, list) or not vectors
                or not all(isinstance(v, list) and v
                           and all(isinstance(x, (int, float)) for x in v)
                           for v in vectors)):
            # Malformed adapter payload (empty / ragged / non-numeric):
            # 503, never an IndexError/KeyError 500.
            logger.warning("embedding adapter %r returned malformed vectors",
                           row.model_key)
            from embd.engine.types import EmbeddingModelUnavailableError
            raise EmbeddingModelUnavailableError(
                f"embedding model {row.model_key!r} returned malformed output"
            )
        dims = len(vectors[0])
        if not isinstance(dims, int) or dims != row.dimensions:
            raise EmbeddingDimensionError(
                f"provider returned dims={dims} for {row.model_key!r}, "
                f"registry pins dims={row.dimensions}"
            )
        if row.normalize:
            vectors = [l2_normalize(v) for v in vectors]
        return EmbedResult(model_key=row.model_key, dimensions=dims, embeddings=vectors)
