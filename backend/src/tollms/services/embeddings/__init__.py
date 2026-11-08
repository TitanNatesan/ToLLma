"""Reusable embedding engine (registry-driven, provider-agnostic)."""

from tollms.services.embeddings.types import (  # noqa: F401
    EmbeddingAuthError,
    EmbeddingCapabilityError,
    EmbeddingDimensionError,
    EmbeddingError,
    EmbeddingKind,
    EmbeddingModality,
    EmbeddingModelInfo,
    EmbeddingModelNotFoundError,
    EmbeddingModelUnavailableError,
    MAX_BATCH,
    RegistryLike,
    l2_normalize,
    model_supports,
    normalize_embedding_error,
)
from tollms.services.embeddings.adapters import (  # noqa: F401
    ADAPTER_KINDS,
    AdapterHealth,
    AdapterMetadata,
    CustomEndpointEmbeddingAdapter,
    EmbeddingAdapter,
    OpenAICompatibleEmbeddingAdapter,
    build_adapter,
)
from tollms.services.embeddings.resolution import (  # noqa: F401
    resolve_embedding_model,
)
from tollms.services.embeddings.service import (  # noqa: F401
    EmbedResult,
    EmbeddingService,
)
