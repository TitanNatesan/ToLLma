"""Public gateway execution plane: stable re-export surface.

The implementation lives in the shared seam (``_shared``) — verbatim move,
no logic change. ``service`` delegates and existing ``execution.<name>``
importers keep working through these names. This module must never import
``service`` (the boundary runs one way: service/execution -> ``_shared``).
"""

from tollms.api.public_gateway._shared import (
    ChatOutcome,
    DeniedResult,
    MediaOutcome,
    StreamResult,
    _LimitsDenied,
    _STATUS_CODES,
    MEDIA_IDEM_MAX_BYTES,
    _absorb,
    _denied_result,
    _deny_event,
    _error_code,
    _execute_chat,
    _execute_media,
    _ip_allowed,
    _log_request,
    _media_cost,
    _pick_options,
    _provider_error_event,
    _responses_usage_details,
    _sse,
    _stream_chat,
    _tool_kwargs,
    _usage_details,
    execute_unified,
)
