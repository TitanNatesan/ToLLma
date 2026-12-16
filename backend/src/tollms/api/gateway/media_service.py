"""In-app media surface: intent parsing, reference resolution, estimates.

Ownership: platform-workspace owns session/app chat, in-app streaming,
media/attachments, and pickers; the Rust gateway owns public LLM ingress.

PY-02 split 8 (GW-MEDIA). The implementations below are canonical in
tollms.api.gateway._shared (moved there by prior splits; frozen — this
module must not redefine them). This module is the forward import home:
it re-exports the canonical objects so media call sites have one stable
path, and service.py delegates through here to keep the legacy
``service.<name>`` surface (tests, public_gateway) working.

NOT moved here (already canonical elsewhere, do not re-move):
``_finalize_usage`` lives in tollms.api.gateway.chat_service.
"""

from tollms.api.gateway._shared import (
    IMAGE_DEFAULT_OPTIONS,
    IMAGE_MAX_COUNT,
    MEDIA_ENDPOINTS,
    VIDEO_DEFAULT_OPTIONS,
    _is_media_model,
    _MediaGenerationAdapter,
    _parse_image_intent,
    _parse_video_intent,
    _resolve_image_reference,
    _select_media_operation,
    caching_for_model,
    media_cost_estimate,
    media_options,
)

__all__ = [
    "IMAGE_DEFAULT_OPTIONS",
    "IMAGE_MAX_COUNT",
    "MEDIA_ENDPOINTS",
    "VIDEO_DEFAULT_OPTIONS",
    "_MediaGenerationAdapter",
    "_is_media_model",
    "_parse_image_intent",
    "_parse_video_intent",
    "_resolve_image_reference",
    "_select_media_operation",
    "caching_for_model",
    "media_cost_estimate",
    "media_options",
]
