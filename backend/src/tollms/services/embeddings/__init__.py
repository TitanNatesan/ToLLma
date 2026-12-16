"""Backend view of the embedding plane: HTTP client only.

Execution lives in the separate ``embd`` service; the engine modules moved
there. Import the client from here, never engine internals.
"""

from tollms.services.embeddings.client import EmbdClient
from tollms.services.embeddings.executor import (
    embed_batch_factory,
    embed_query,
    embed_query_factory,
    embed_texts,
    embed_texts_sync,
)
from tollms.services.embeddings.errors import (
    EmbeddingAuthError,
    EmbeddingCapabilityError,
    EmbeddingDimensionError,
    EmbeddingError,
    EmbeddingKind,
    EmbeddingModality,
    EmbeddingModelNotFoundError,
    EmbeddingModelUnavailableError,
    MAX_BATCH,
    normalize_embedding_error,
)

__all__ = [
    "EmbdClient",
    "EmbeddingAuthError",
    "EmbeddingCapabilityError",
    "EmbeddingDimensionError",
    "EmbeddingError",
    "EmbeddingKind",
    "EmbeddingModality",
    "EmbeddingModelNotFoundError",
    "EmbeddingModelUnavailableError",
    "MAX_BATCH",
    "normalize_embedding_error",
    "embed_texts",
    "embed_texts_sync",
    "embed_query",
    "embed_query_factory",
    "embed_batch_factory",
]
