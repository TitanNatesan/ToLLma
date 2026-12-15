"""Span recording engine (6.7). Refs only — never content/secrets.

Span kinds cover the full pipeline: request/agent/step/model/tool/OCR/
embedding/retrieval/guardrail + usage/cost/latency/error ledger spans.
PromptLog + Score linkage is preserved via ``prompt_log_id`` / score-name
refs (bodies stay in PromptLog, judgments in Score — never copied here).

DB CHECK (ck_spans_kind) stores this exact 13-kind vocabulary -- no
mapping at the store boundary (request stays request, step stays step).
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol

logger = logging.getLogger(__name__)

SPAN_KINDS = (
    "request", "agent", "step", "model", "tool", "ocr", "embedding",
    "retrieval", "guardrail", "usage", "cost", "latency", "error",
)
ROOT_KINDS = ("chat", "agent_run", "tool_invoke", "retrieval")
STATUSES = ("running", "succeeded", "failed")

# Substrings that must never appear in a span payload key. Fail-closed:
# a violating span is rejected, never silently stripped (stripping hides
# a producer bug that could leak the next field).
FORBIDDEN_KEY_PARTS = (
    "content", "body", "text", "payload", "secret", "password", "token",
    "api_key", "apikey", "prompt", "output", "input", "message",
    "authorization",
)


def sanitize_span(fields: dict[str, Any]) -> dict[str, Any]:
    """Reject spans carrying content/secrets; bound free-text sizes."""
    for key in fields:
        lowered = str(key).lower()
        if any(part in lowered for part in FORBIDDEN_KEY_PARTS):
            raise ValueError(
                f"span field {key!r} looks like content/secret: refs only")
    error = fields.get("error")
    if isinstance(error, str) and len(error) > 500:
        fields = {**fields, "error": error[:500]}
    return fields


class TraceStore(Protocol):
    """PG callable bundle owned by ``api/traces`` (raw SQL today)."""

    def insert_trace(self, trace: dict[str, Any]) -> None: ...
    def insert_span(self, span: dict[str, Any]) -> None: ...
    def finish_trace(self, trace_id: str, status: str) -> None: ...


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class SpanRecorder:
    """Thin validation + id-minting front-end over an injected store."""

    store: TraceStore

    def start_trace(self, *, scope_type: str, scope_id: str,
                    root_kind: str, trace_id: str | None = None) -> str:
        """Open a trace: validate scope/root kind, mint or normalize the
        trace id, insert the running header, and return the trace id."""
        if scope_type not in ("user", "org", "agent"):
            raise ValueError(f"bad scope_type {scope_type!r}")
        if root_kind not in ROOT_KINDS:
            raise ValueError(f"bad root_kind {root_kind!r}")
        tid = (trace_id or "").strip()[:128] or _new_id("tr")
        self.store.insert_trace({
            "trace_id": tid, "scope_type": scope_type, "scope_id": scope_id,
            "root_kind": root_kind, "status": "running",
            "started_at": _now()})
        return tid

    def record_span(self, trace_id: str, kind: str,
                    fields: dict[str, Any] | None = None, *,
                    parent_span_id: str | None = None,
                    span_id: str | None = None,
                    prompt_log_id: str | None = None) -> str:
        """Sanitize and insert one span; returns its span id. Float
        ``latency_ms`` coerces to the INT column. Insert failures log and
        re-raise so a broken store is visible to the caller."""
        if kind not in SPAN_KINDS:
            raise ValueError(f"bad span kind {kind!r}")
        clean = sanitize_span(dict(fields or {}))
        if isinstance(clean.get("latency_ms"), float):  # spans.latency_ms is INT
            clean["latency_ms"] = int(round(clean["latency_ms"]))
        sid = (span_id or "").strip()[:64] or _new_id("sp")
        now = _now()
        span = {"span_id": sid, "trace_id": trace_id,
                "parent_span_id": parent_span_id, "kind": kind,
                "started_at": now, "finished_at": now,
                **clean}
        if prompt_log_id is not None:
            span["prompt_log_id"] = prompt_log_id  # ref only, body stays put
        try:
            self.store.insert_span(span)
        except Exception as exc:
            logger.warning("span insert failed for %s: %s", trace_id, exc)
            raise
        return sid

    def finish_trace(self, trace_id: str, status: str) -> None:
        if status not in ("succeeded", "failed"):
            raise ValueError(f"bad terminal status {status!r}")
        self.store.finish_trace(trace_id, status)
