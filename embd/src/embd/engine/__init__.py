"""Reusable embedding engine (registry-driven, provider-agnostic)."""

from embd.engine.types import (  # noqa: F401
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
from embd.engine.adapters import (  # noqa: F401
    ADAPTER_KINDS,
    AdapterHealth,
    AdapterMetadata,
    CustomEndpointEmbeddingAdapter,
    EmbeddingAdapter,
    OpenAICompatibleEmbeddingAdapter,
    build_adapter,
)
from embd.engine.resolution import (  # noqa: F401
    resolve_embedding_model,
)
from embd.engine.service import (  # noqa: F401
    EmbedResult,
    EmbeddingService,
)
