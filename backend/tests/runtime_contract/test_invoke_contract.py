"""Runtime /invoke contract tests: request/response shapes vs the JSON schemas.

Each test ties the wire layer to ``docs/migration/contracts/*.schema.json``
(structural assertions over the schema files themselves, so schema drift
fails loudly) plus the checked-in fixtures.
"""

import json
import os
from pathlib import Path

import pytest

from apps.runtime_app.schemas import (
    ProviderResponseBody,
    ProviderStreamChunkBody,
    UnifiedProviderRequest,
)
from apps.runtime_app.wiring import provider_error_payload

from .conftest import CANNED_CHUNKS, canned_result, invoke_body, sse_events  # noqa: F401

def _contracts_dir() -> Path:
    """Repo docs root, mount-agnostic.

    Honors TOLLMS_REPO_ROOT when set; otherwise tries /docs/migration/contracts,
    then ascends from this file until docs/migration/contracts exists (host
    checkout and /app-style container mounts alike), then /app/docs fallback;
    falls back to the legacy parents[3] layout.
    """
    override = os.environ.get("TOLLMS_REPO_ROOT")
    if override:
        return Path(override) / "docs" / "migration" / "contracts"
    abs_docs = Path("/docs/migration/contracts")
    if abs_docs.is_dir():
        return abs_docs
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "docs" / "migration" / "contracts"
        if candidate.is_dir():
            return candidate
    app_docs = Path("/app/docs/migration/contracts")
    if app_docs.is_dir():
        return app_docs
    return Path(__file__).resolve().parents[3] / "docs" / "migration" / "contracts"


CONTRACTS = _contracts_dir()


def _schema(name: str) -> dict:
    return json.loads((CONTRACTS / f"{name}.schema.json").read_text())


def _fixture(name: str) -> dict:
    return json.loads((CONTRACTS / "fixtures" / name).read_text())


def test_request_fields_cover_schema_required():
    schema = _schema("unified_provider_request")
    missing = [f for f in schema["required"] if f not in UnifiedProviderRequest.model_fields]
    assert not missing, f"InvokeBody missing contract fields: {missing}"


def test_request_fixtures_parse():
    for name in ("unified_provider_request.valid.json", "unified_provider_request.edge.json"):
        body = UnifiedProviderRequest(**_fixture(name))
        assert body.request_id and body.deadline_ms >= 1
    # edge fixture intentionally carries empty messages + zero usage shapes
    edge = UnifiedProviderRequest(**_fixture("unified_provider_request.edge.json"))
    assert edge.messages == []
    assert edge.stream is False


def test_idempotency_key_shape_rejected():
    with pytest.raises(Exception):
        UnifiedProviderRequest(**invoke_body(idempotency_key="has space!"))
    ok = UnifiedProviderRequest(**invoke_body(idempotency_key="chat-req-001"))
    assert ok.idempotency_key == "chat-req-001"


def test_response_fields_cover_schema():
    schema = _schema("provider_response")
    assert schema["required"] == ["text"]
    for prop in schema["properties"]:
        assert prop in ProviderResponseBody.model_fields, prop


def test_stream_fixture_sequence_validates_and_terminates():
    seq = json.loads((CONTRACTS / "fixtures" / "stream_chunk_sequence.valid.json").read_text())
    chunks = [ProviderStreamChunkBody(**c) for c in seq]
    assert "".join(c.delta for c in chunks) != ""
    terminal = chunks[-1]
    assert terminal.finish_reason is not None  # terminal convention (contract §5)
    assert terminal.prompt_tokens is not None and terminal.completion_tokens is not None


def test_error_envelope_matches_contract_schema():
    schema = _schema("provider_error")
    assert schema["required"] == ["success", "error", "request_id"]
    assert schema["properties"]["error"]["required"] == ["code", "message", "retryable", "timestamp"]
    status, payload = provider_error_payload(RuntimeError("boom"), "req-1")
    assert status == 502 and payload["success"] is False
    assert payload["request_id"] == "req-1"
    assert set(payload) == {"success", "error", "provider_status", "provider_code", "request_id"}
    assert payload["error"]["code"] in schema["properties"]["error"]["properties"]["code"]["enum"]
    assert isinstance(payload["error"]["retryable"], bool)


def test_invoke_non_streaming_returns_provider_response(runtime_client, auth_headers):
    body = invoke_body()
    resp = runtime_client.post("/internal/v1/invoke", json=body, headers=auth_headers)
    assert resp.status_code == 200, resp.text
    parsed = ProviderResponseBody(**resp.json())  # validates against §6
    assert parsed.text == "Hello world"
    assert (parsed.prompt_tokens, parsed.completion_tokens, parsed.total_tokens) == (5, 7, 12)
    assert parsed.finish_reason == "stop"


def test_invoke_wires_canonical_request_fields(runtime_client, auth_headers):
    body = invoke_body(reasoning_level="medium", max_tokens=64,
                       model_metadata={"max_output_tokens": 4096},
                       tools=[{"type": "function", "function": {"name": "f"}}])
    resp = runtime_client.post("/internal/v1/invoke", json=body, headers=auth_headers)
    assert resp.status_code == 200, resp.text
    seen = runtime_client.app.state.seen[-1]
    assert seen["provider_type"] == "OPENAI" and seen["endpoint"] == "chat_completions"
    adapter = seen["adapter"]
    assert adapter.reasoning_level == "medium"
    # Phase 2: request max_tokens is request-scoped; the model's declared
    # max_output_tokens (metadata) stays separate and is never overwritten.
    assert adapter.request_max_tokens == 64
    assert adapter.max_output_tokens == 4096
    assert adapter.timeout == pytest.approx(60.0)  # min(family 120s, deadline 60s)


def test_invoke_streaming_forwards_chunks_verbatim(runtime_client, auth_headers):
    resp = runtime_client.post("/internal/v1/invoke", json=invoke_body(stream=True),
                           headers=auth_headers)
    assert resp.status_code == 200, resp.text
    assert "text/event-stream" in resp.headers["content-type"]
    events = sse_events(resp.text)
    assert events and all(kind == "message" for kind, _ in events)
    chunks = [ProviderStreamChunkBody(**data) for _, data in events]  # validates §5
    assert "".join(c.delta for c in chunks) == "Hello world"
    terminal = chunks[-1]
    assert terminal.finish_reason == "stop" and terminal.total_tokens == 12


def test_invoke_midstream_failure_sends_interrupted_envelope(runtime_client, auth_headers):
    from .conftest import FakeCredentialProvider, make_adapter_factory, fake_probe_ok
    from apps.runtime_app.main import create_app
    from fastapi.testclient import TestClient

    seen: list = []
    factory = make_adapter_factory(seen, chunks=list(CANNED_CHUNKS), fail_after=1)
    app = create_app(credential_provider=FakeCredentialProvider(),
                     adapter_factory=factory, probe_fn=fake_probe_ok)
    with TestClient(app) as client:
        resp = client.post("/internal/v1/invoke", json=invoke_body(stream=True),
                           headers=auth_headers)
    assert resp.status_code == 200, resp.text
    events = sse_events(resp.text)
    assert events[0][0] == "message"  # first byte delivered before the failure
    kind, payload = events[-1]
    assert kind == "error"
    assert payload["event"] == "interrupted" and payload["code"] == "STREAM_INTERRUPTED"
    assert payload["retryable"] is True and payload["trace_id"]


def test_invoke_embeddings_passthrough(runtime_client, auth_headers):
    body = invoke_body(endpoint="embeddings", prompt="embed me")
    resp = runtime_client.post("/internal/v1/invoke", json=body, headers=auth_headers)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {"embeddings": [[0.1, 0.2, 0.3]]}


def test_invoke_unknown_endpoint_is_422(runtime_client, auth_headers):
    resp = runtime_client.post("/internal/v1/invoke",
                           json=invoke_body(endpoint="teleport"),
                           headers=auth_headers)
    assert resp.status_code == 422, resp.text
    assert resp.json()["error"]["code"] == "VALIDATION_ERROR"


def test_invoke_stream_on_non_chat_is_422(runtime_client, auth_headers):
    resp = runtime_client.post("/internal/v1/invoke",
                           json=invoke_body(endpoint="embeddings", stream=True, prompt="x"),
                           headers=auth_headers)
    assert resp.status_code == 422, resp.text


def test_invoke_auth_matrix(runtime_client, monkeypatch, auth_headers):
    body = invoke_body()
    no_auth = runtime_client.post("/internal/v1/invoke", json=body)
    assert no_auth.status_code == 401
    bad = runtime_client.post("/internal/v1/invoke", json=body,
                         headers={"Authorization": "Bearer wrong"})
    assert bad.status_code == 401
    monkeypatch.delenv("INTERNAL_SERVICE_TOKEN")
    unconfigured = runtime_client.post("/internal/v1/invoke", json=body, headers=auth_headers)
    assert unconfigured.status_code == 503  # fail closed, never open


def test_invoke_identity_gate_accepts_canonical_rejects_legacy(runtime_client, auth_headers):
    """Canonical gateway accepted; s1- legacy now 403 (canonical-only)."""
    resp = runtime_client.post("/internal/v1/invoke",
                               json=invoke_body(service_identity="gateway/0.1.0"),
                               headers=auth_headers)
    assert resp.status_code == 200, resp.text
    for bad_identity in ("s1-gateway/0.1.0", "evil/9.9"):
        resp = runtime_client.post("/internal/v1/invoke",
                               json=invoke_body(service_identity=bad_identity),
                               headers=auth_headers)
        assert resp.status_code == 403, (bad_identity, resp.text)
        assert resp.json()["error"]["code"] == "FORBIDDEN"


def test_health_endpoints_need_no_auth_or_db(runtime_client):
    live = runtime_client.get("/health/live")
    assert live.status_code == 200 and live.json()["status"] == "ok"
    ready = runtime_client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.json()["valkey"] in ("reachable", "bypass")


def test_invoke_non_stream_sets_request_id_header(runtime_client, auth_headers):
    """D4: non-stream invoke echoes X-Request-ID (parity with streaming)."""
    body = invoke_body(request_id="drift-req-1")
    resp = runtime_client.post("/internal/v1/invoke", json=body, headers=auth_headers)
    assert resp.status_code == 200, resp.text
    assert resp.headers.get("x-request-id") == "drift-req-1"


def test_invoke_embeddings_sets_request_id_header(runtime_client, auth_headers):
    """D4: embeddings passthrough (JSONResponse branch) also echoes the header."""
    body = invoke_body(endpoint="embeddings", prompt="embed me", request_id="drift-req-2")
    resp = runtime_client.post("/internal/v1/invoke", json=body, headers=auth_headers)
    assert resp.status_code == 200, resp.text
    assert resp.headers.get("x-request-id") == "drift-req-2"


def test_invoke_stream_sets_request_id_header(runtime_client, auth_headers):
    """D4 parity pin: streaming invoke already echoes X-Request-ID."""
    body = invoke_body(stream=True, request_id="drift-req-3")
    resp = runtime_client.post("/internal/v1/invoke", json=body, headers=auth_headers)
    assert resp.status_code == 200, resp.text
    assert resp.headers.get("x-request-id") == "drift-req-3"
