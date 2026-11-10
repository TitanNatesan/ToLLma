"""Reusable embedding engine (manager-driven, model-agnostic)."""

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
    AdapterHealth,
    AdapterMetadata,
    EmbeddingAdapter,
    LocalQwen3VLEmbeddingAdapter,
    decode_image_b64,
)

from embd.engine.catalog import (  # noqa: F401
    CATALOG,
    DEFAULT_MODEL_ID,
    DEFAULT_REVISION,
    ModelSpec,
    get_spec,
)
from embd.engine.config import EmbdConfig, load_config  # noqa: F401
from embd.engine.manager import ActiveModel, ModelManager  # noqa: F401
