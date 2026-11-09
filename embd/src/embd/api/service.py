"""embd application service: registry + engine wiring (thin orchestration)."""

from __future__ import annotations

import logging
import os

from embd.core.exceptions import InvalidConfigurationError

from embd.engine.adapters import (
    CustomEndpointEmbeddingAdapter,
    EmbeddingAdapter,
    OpenAICompatibleEmbeddingAdapter,
)
from embd.engine.service import EmbeddingService
from embd.engine.types import EmbeddingModelInfo, RegistryLike

logger = logging.getLogger(__name__)


class InMemoryRegistry(RegistryLike):
    """Registry stand-in until the embedding_models table lands (other owner).

    Same ``get``/``all`` surface the engine uses, so swapping to DB rows is
    a constructor change only — no engine edits.
    """

    def __init__(self, rows: list[dict] | None = None) -> None:
        self._rows = {r["model_key"]: EmbeddingModelInfo.from_mapping(r)
                      for r in (rows or [])}

    def get(self, model_key: str) -> EmbeddingModelInfo | None:
        return self._rows.get(model_key)

    def all(self) -> list[EmbeddingModelInfo]:
        return list(self._rows.values())

    def servable_keys(self) -> list[str]:
        return [k for k, r in self._rows.items()
                if r.is_active and r.dimensions is not None]


def default_adapter_factory(row: EmbeddingModelInfo) -> EmbeddingAdapter:
    """Adapter from operator env (provider/model config, never hardcoded).

    ``EMBD_ADAPTER_KIND``: ``openai-compatible`` | ``custom``;
    ``EMBD_ADAPTER_URL`` / ``EMBD_ADAPTER_KEY``: deployment connection.
    """
    kind = os.environ.get("EMBD_ADAPTER_KIND", "openai-compatible")
    base_url = os.environ.get("EMBD_ADAPTER_URL", "http://localhost:8002")
    api_key = os.environ.get("EMBD_ADAPTER_KEY")
    if kind == "openai-compatible":
        return OpenAICompatibleEmbeddingAdapter(base_url=base_url, api_key=api_key)
    if kind == "custom":
        return CustomEndpointEmbeddingAdapter(base_url=base_url, api_key=api_key)
    raise InvalidConfigurationError(f"unknown EMBD_ADAPTER_KIND: {kind!r} "
                                       f"(expected one of openai-compatible, custom)")


def build_engine(registry: RegistryLike, platform_default: str | None,
                 adapter_factory=None) -> EmbeddingService:
    return EmbeddingService(
        registry, adapter_factory or default_adapter_factory,
        platform_default=platform_default)
