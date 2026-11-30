"""Registered-model read mapping: ORM -> ModelRead-compatible payload.

Single home for the mapping so the registry router, the scoped chat
picker (``chat_models_for_key``) and the org flows serialize identically.
``tollms.api.models.schemas.read_model`` delegates here (no duplication).
"""

from typing import Any


def read_model_payload(m: Any) -> dict[str, Any]:
    """Map one registered-model ORM row to its public read payload (no secrets)."""
    metadata = getattr(m, "metadata_", None)
    reasoning_options = (
        metadata.get("reasoning_options")
        if isinstance(metadata, dict)
        and isinstance(metadata.get("reasoning_options"), list)
        else None
    )
    return {
        "id": m.id,
        "provider_id": m.provider_id,
        "model_id": m.model_id,
        "name": m.name,
        "description": m.description,
        "endpoint_type": m.endpoint_type,
        "primary_endpoint": m.primary_endpoint,
        "supported_endpoints": list(m.supported_endpoints or []),
        "input_price": m.input_price,
        "output_price": m.output_price,
        "cache_read_price": m.cache_read_price,
        "cache_write_price": m.cache_write_price,
        "supports_text": m.supports_text,
        "supports_vision": m.supports_vision,
        "supports_audio_input": m.supports_audio_input,
        "supports_audio_output": m.supports_audio_output,
        "supports_image_generation": m.supports_image_generation,
        "supports_video_generation": m.supports_video_generation,
        "supports_tool_calling": m.supports_tool_calling,
        "supports_reasoning": m.supports_reasoning,
        "supports_embeddings": m.supports_embeddings,
        "supports_streaming": m.supports_streaming,
        "supports_ocr_extraction": bool(m.supports_ocr_extraction),
        "supports_text_embeddings": bool(m.supports_text_embeddings),
        "supports_multimodal_embeddings": bool(m.supports_multimodal_embeddings),
        "supports_reranking": bool(m.supports_reranking),
        "context_window": m.context_window,
        "max_output_tokens": m.max_output_tokens,
        "release_date": m.release_date,
        "repository_model_key": m.repository_model_key,
        "reasoning_options": reasoning_options,
        "metadata": metadata,
        "is_active": m.is_active,
        "created_at": m.created_at,
        "updated_at": m.updated_at,
    }
