"""Distributed-trace engines (6.7): span recording + inspector reads.

ORM-agnostic: PG access via injected callables (Phase 4 pattern). Spans
carry refs only (ids, ``prompt_log_id``) — never content or secrets.
"""

from tollms.services.tracing.recorder import (  # noqa: F401
    SPAN_KINDS,
    ROOT_KINDS,
    SpanRecorder,
    TraceStore,
    sanitize_span,
)
from tollms.services.tracing.inspector import (  # noqa: F401
    SpanTree,
    build_tree,
    get_trace,
)
