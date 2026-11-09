"""Model resolution: platform default → org → user → resource precedence.

Explicit config wins; selection NEVER silently switches. A requested key
that is missing or inactive fails clearly (404 / 503) instead of falling
back to another model — silent substitution would mix embedding spaces.
"""

from __future__ import annotations

from embd.engine.types import (
    EmbeddingCapabilityError,
    EmbeddingModality,
    EmbeddingModelInfo,
    EmbeddingModelNotFoundError,
    EmbeddingModelUnavailableError,
    RegistryLike,
    model_supports,
)


def resolve_embedding_model(
    registry: RegistryLike,
    *,
    platform_default: str | None,
    org_default: str | None = None,
    user_override: str | None = None,
    resource_pin: str | None = None,
    modality: EmbeddingModality = "text",
) -> EmbeddingModelInfo:
    """Pick the registry row for an embed call.

    Precedence (first non-empty wins): ``resource_pin`` (per-collection pin,
    e.g. ``knowledge_bases.embedding_model_id``) → ``user_override`` →
    ``org_default`` → ``platform_default``. Any explicitly named key that
    resolves to nothing raises ``EmbeddingModelNotFoundError``; an inactive
    row raises ``EmbeddingModelUnavailableError``. Missing capability for
    ``modality`` raises ``EmbeddingCapabilityError`` (422).
    """
    selected_key = (resource_pin or user_override or org_default
                    or platform_default)
    if not selected_key:
        # No explicit key and no EMBD_PLATFORM_DEFAULT: fail closed ("no
        # servable model") instead of falling back to a hardcoded default.
        raise EmbeddingModelUnavailableError(
            "no servable model: set an explicit model key or EMBD_PLATFORM_DEFAULT"
        )
    explicit = selected_key != platform_default or (
        resource_pin is not None or user_override is not None or org_default is not None
    )
    row = registry.get(selected_key)
    if row is None:
        raise EmbeddingModelNotFoundError(
            f"embedding model {selected_key!r} is not registered"
            + (" (explicit selection)" if explicit else " (platform default)")
        )
    if not row.is_active:
        raise EmbeddingModelUnavailableError(
            f"embedding model {selected_key!r} is registered but inactive"
        )
    if row.dimensions is None:
        raise EmbeddingModelUnavailableError(
            f"embedding model {selected_key!r} has unverified dimensions; "
            "resolve via /v1/models + health before serving embeds"
        )
    if not model_supports(row, modality):
        raise EmbeddingCapabilityError(
            f"embedding model {selected_key!r} does not support {modality} embeddings"
        )
    return row
