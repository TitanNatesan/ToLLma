"""Phase 6 tracing (6.7): hermetic recorder/inspector/API tests.

Refs only: no content or secrets ever flow through spans. Live PG reads
stay behind a BLOCKED skip.
"""

import uuid

import pytest
from fastapi.testclient import TestClient

from tollms.api.traces import service as trace_service
from tollms.services.tracing import (
    SpanRecorder,
    build_tree,
    get_trace,
    sanitize_span,
)


# --- recorder engine ---

class _MemTraceStore:
    def __init__(self):
        self.traces = {}
        self.spans = []
        self.finished = {}

    def insert_trace(self, trace):
        self.traces[trace["trace_id"]] = trace

    def insert_span(self, span):
        self.spans.append(span)

    def finish_trace(self, trace_id, status):
        self.finished[trace_id] = status


def test_recorder_full_span_vocabulary():
    store = _MemTraceStore()
    rec = SpanRecorder(store)
    tid = rec.start_trace(scope_type="user", scope_id=str(uuid.uuid4()),
                          root_kind="agent_run")
    parent = None
    for kind in ("request", "agent", "step", "model", "tool", "ocr",
                 "embedding", "retrieval", "guardrail", "usage", "cost",
                 "latency"):
        parent = rec.record_span(tid, kind, {"latency_ms": 1.5},
                                 parent_span_id=parent)
    err = rec.record_span(tid, "error", {"error": "boom",
                                         "error_code": "PROVIDER_ERROR"})
    assert err and len(store.spans) == 13
    rec.finish_trace(tid, "failed")
    assert store.finished[tid] == "failed"


def test_recorder_rejects_content_and_secrets():
    store = _MemTraceStore()
    rec = SpanRecorder(store)
    tid = rec.start_trace(scope_type="user", scope_id="u", root_kind="chat")
    for bad in ("content", "request_body", "api_key", "secret",
                "auth_token", "prompt", "output", "input_text"):
        with pytest.raises(ValueError):
            rec.record_span(tid, "model", {bad: "x"})
    assert store.spans == []  # rejected, never stored
    # refs are fine, incl. PromptLog/Score linkage ids
    sid = rec.record_span(tid, "model", {"latency_ms": 2.0},
                          prompt_log_id=str(uuid.uuid4()))
    assert store.spans[0]["span_id"] == sid
    assert "prompt_log_id" in store.spans[0]


def test_recorder_rejects_bad_enums():
    rec = SpanRecorder(_MemTraceStore())
    with pytest.raises(ValueError):
        rec.start_trace(scope_type="team", scope_id="x", root_kind="chat")
    with pytest.raises(ValueError):
        rec.start_trace(scope_type="user", scope_id="x", root_kind="nap")
    tid = rec.start_trace(scope_type="user", scope_id="x", root_kind="chat")
    with pytest.raises(ValueError):
        rec.record_span(tid, "telepathy", {})
    with pytest.raises(ValueError):
        rec.finish_trace(tid, "paused")


def test_sanitize_truncates_long_errors():
    out = sanitize_span({"error": "x" * 900, "kind_note": "ok"})
    assert len(out["error"]) == 500


# --- inspector ---

def test_build_tree_parents_and_orphans():
    spans = [
        {"span_id": "root", "parent_span_id": None},
        {"span_id": "child", "parent_span_id": "root"},
        {"span_id": "orphan", "parent_span_id": "ghost"},
    ]
    roots = build_tree(spans)
    assert {r.span["span_id"] for r in roots} == {"root", "orphan"}
    assert roots[0].children[0].span["span_id"] == "child"


def test_get_trace_none_and_assembled():
    assert get_trace(lambda t: None, lambda t: [], "missing") is None
    detail = get_trace(lambda t: {"trace_id": "t"},
                       lambda t: [{"span_id": "s", "parent_span_id": None}],
                       "t")
    assert detail["span_count"] == 1 and detail["spans"][0]["span"]["span_id"] == "s"


# --- API service (hermetic fake store) ---

class _FakeTraceStore:
    def __init__(self):
        self.traces = [{
            "trace_id": "tr_1", "scope_type": "user",
            "scope_id": uuid.uuid4(), "root_kind": "chat",
            "status": "succeeded", "started_at": None, "finished_at": None}]
        self.spans = [{"span_id": "sp_1", "trace_id": "tr_1",
                       "parent_span_id": None, "kind": "model",
                       "latency_ms": 5.0}]

    def list_traces(self, scope_type, scope_id, status, limit):
        return [t for t in self.traces
                if t["scope_type"] == scope_type and t["scope_id"] == scope_id
                and (status is None or t["status"] == status)][:limit]

    def fetch_trace(self, scope_type, scope_id, trace_id):
        return next((t for t in self.list_traces(scope_type, scope_id, None, 50)
                     if t["trace_id"] == trace_id), None)

    def fetch_spans(self, scope_type, scope_id, trace_id):
        # Mirror the production scope JOIN: spans surface only through a
        # trace in the requested scope.
        if self.fetch_trace(scope_type, scope_id, trace_id) is None:
            return []
        return [s for s in self.spans if s["trace_id"] == trace_id]


def _kw(store):
    return {"store": store, "membership": lambda c, o: None}


def test_trace_service_list_get_and_oracles():
    from tollms.core.exceptions import NotFoundError, ValidationError

    store = _FakeTraceStore()
    me = store.traces[0]["scope_id"]
    rows = trace_service.list_traces(None, me, "user", me, **_kw(store))
    assert len(rows) == 1 and rows[0]["trace_id"] == "tr_1"
    detail = trace_service.get_trace(None, me, "user", me, "tr_1",
                                     **_kw(store))
    assert detail["span_count"] == 1
    assert detail["spans"][0]["children"] == []
    with pytest.raises(NotFoundError):  # cross-user: 404 oracle
        trace_service.get_trace(None, uuid.uuid4(), "user", me, "tr_1",
                                **_kw(store))
    with pytest.raises(NotFoundError):  # unknown id: 404
        trace_service.get_trace(None, me, "user", me, "nope", **_kw(store))
    with pytest.raises(ValidationError):
        trace_service.list_traces(None, me, "team", me, **_kw(store))
    with pytest.raises(ValidationError):
        trace_service.list_traces(None, me, "user", me, status="paused",
                                  **_kw(store))


# --- routers (hermetic) ---

def test_traces_router_reads(monkeypatch):
    import types

    from tollms.core.deps import get_db
    from tollms.core.security import require_active_user
    from apps.platform_app.main import app

    fake = _FakeTraceStore()
    me = fake.traces[0]["scope_id"]
    monkeypatch.setattr(trace_service, "PgTraceStore", lambda db: fake)
    app.dependency_overrides[get_db] = lambda: object()
    # personal scope defaults to the caller: stub IS the trace owner
    app.dependency_overrides[require_active_user] = lambda: types.SimpleNamespace(id=me)
    try:
        with TestClient(app) as client:
            r = client.get("/api/v1/traces",
                           params={"scope_type": "user",
                                   "scope_id": str(me)})
            assert r.status_code == 200, r.text
            assert r.json()["items"][0]["trace_id"] == "tr_1"
            r = client.get("/api/v1/traces/tr_1",
                           params={"scope_type": "user",
                                   "scope_id": str(me)})
            assert r.status_code == 200, r.text
            assert r.json()["span_count"] == 1
            r = client.get("/api/v1/traces/nope",
                           params={"scope_type": "user",
                                   "scope_id": str(me)})
            assert r.status_code == 404
    finally:
        app.dependency_overrides.clear()


@pytest.mark.skip(reason="BLOCKED: live PG trace reads need the sibling-owned "
                         "traces/spans tables — never fabricated.")
def test_live_trace_reads_blocked():
    raise AssertionError("must stay skipped until tables land")
