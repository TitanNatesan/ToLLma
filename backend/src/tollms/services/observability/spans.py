"""Request/span correlation helper (V2 Phase 1.4).

Minimal correlation for gateway + generation paths: ``new_span`` mints a
(trace_id, span_id, started_at) triple used for log correlation only. Spans
never touch PromptLog/Score schemas — ``trace_id`` flows through the
existing column — and never carry content or secrets (ids only, safe for
``observability.events.emit``: neither ``trace_id`` nor ``span_id`` matches
the secret-field blocklist).

Trace-id convention: **trace_id == request_id for new code** — the public
gateway mints both from one ``uuid4().hex`` per request
(``ClientMeta.request_id`` -> ``trace_id``). Legacy internal rows keep their
historical fallback (``conversation_id or generation_id [or request_id]``)
verbatim: values are preserved, never migrated, so ledger queries by
trace_id keep working.
"""

import time
import uuid
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Span:
    """Log-only correlation triple. ``started_at`` is wall-clock time."""

    trace_id: str
    span_id: str
    started_at: float

    def elapsed_ms(self) -> float:
        """Ms since span start. Never raises (logs only)."""
        try:
            return (time.time() - self.started_at) * 1000.0
        except Exception:
            return 0.0

    def fields(self) -> dict[str, str]:
        """emit-safe id fields (trace_id/span_id carry no secrets)."""
        return {"trace_id": self.trace_id, "span_id": self.span_id}


def new_span(trace_id: str | None = None) -> Span:
    """Mint a span. Empty/None trace_id mints a fresh hex (new-request
    convention: pass the request_id explicitly so trace_id == request_id).
    Never raises; never logs."""
    clean = (trace_id or "").strip()[:128]
    return Span(
        trace_id=clean or uuid.uuid4().hex,
        span_id=uuid.uuid4().hex[:16],
        started_at=time.time(),
    )


def resolve_trace_id(*candidates: Any) -> str | None:
    """First truthy candidate as str (request_id first for new code), else
    None. Mirrors the historical ``str(a or b or ...)`` chains so ledger
    call sites keep their exact stored values while routing through one
    documented helper."""
    for candidate in candidates:
        if candidate:
            return str(candidate)[:128]
    return None
