"""Workspace cell: trace redaction gaps — write-time gate strictness.

The read-side scrub (``scrub_span`` allowlist) and lowercase rejections are
covered in ``test_tracing_p6``; untested is the write-time gate's
case-insensitivity plus the latency coercion in the same path:

* ``FORBIDDEN_KEY_PARTS`` matching lowercases keys, so ``API_KEY``,
  ``Content``, ``AUTHORIZATION`` and ``X-Token`` variants are rejected —
  a producer cannot smuggle bodies past the gate with capitalization;
* ``latency_ms`` floats are coerced to int (DB column type), error text is
  truncated, and clean ref fields pass through untouched.
"""

from __future__ import annotations

import uuid

import pytest

from tollms.services.tracing import SpanRecorder, sanitize_span


class _MemTraceStore:
    def __init__(self):
        self.spans = []

    def insert_trace(self, trace):
        pass

    def insert_span(self, span):
        self.spans.append(span)

    def finish_trace(self, trace_id, status):
        pass


def test_sanitize_rejects_case_variant_content_keys() -> None:
    for bad in ("API_KEY", "Content", "AUTHORIZATION", "X-Token",
                "Secret", "INPUT_MESSAGES", "Payload", "apiKey", "PassWord"):
        with pytest.raises(ValueError, match="content/secret"):
            sanitize_span({bad: "x"})
    # Clean ref fields pass through byte-identical (prompt_log_id rides the
    # record_span kwarg, never the gated fields dict — it contains "prompt").
    clean = {"latency_ms": 3, "error_code": "TIMEOUT", "kind_note": "ok"}
    assert sanitize_span(dict(clean)) == clean


def test_recorder_coerces_latency_and_truncates_errors() -> None:
    store = _MemTraceStore()
    rec = SpanRecorder(store)
    tid = rec.start_trace(scope_type="user", scope_id=str(uuid.uuid4()),
                          root_kind="chat")
    sid = rec.record_span(tid, "model", {"latency_ms": 2.6,
                                        "error": "y" * 900,
                                        "error_code": "PROVIDER_ERROR"})
    assert store.spans[0]["span_id"] == sid
    assert store.spans[0]["latency_ms"] == 3
    assert isinstance(store.spans[0]["latency_ms"], int)
    assert len(store.spans[0]["error"]) == 500
    # A rejected span stores nothing, even after clean spans landed.
    with pytest.raises(ValueError):
        rec.record_span(tid, "model", {"Message": "smuggled"})
    assert len(store.spans) == 1
