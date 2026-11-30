"""Gateway attachment surface: assemble / transcribe / video fallback.

PY-02 split 8 (GW-ATTACH). The implementations below are canonical in
tollms.api.gateway._shared (moved there by prior splits; frozen — this
module must not redefine them). This module is the forward import home:
it re-exports the canonical objects so attachment call sites have one
stable path.

NOT moved here (already canonical elsewhere, do not re-move):
``_finalize_usage`` lives in tollms.api.gateway.chat_service.
"""

from tollms.api.gateway._shared import (
    _assemble_attachments,
    _transcribe_or_fail,
    _transcriber,
    _video_fallback,
)

__all__ = [
    "_assemble_attachments",
    "_transcribe_or_fail",
    "_transcriber",
    "_video_fallback",
]
