"""Phase 2 reliability (2.3 + 2.4): breaker, bounded retry, idempotency, accounting.

Backend-only. No migrations, no new tables: breaker state is in-process,
idempotency rides Valkey, and every spend touch reuses ``limits.py``.
"""

import asyncio
import json
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.api.public_gateway import _shared as pg_service
from tollms.api.public_gateway import _shared as _pg_shared  # moved-home seam (identical: factory.build_adapter)
from tollms.core.exceptions import (
    ProviderError,
    TooManyRequestsError,
    ValidationError,
)
from tollms.models.api_key import ApiRequestLog
from tollms.services import gateway as _gateway_pkg  # noqa: F401
from tollms.services.api_keys import keys as key_engine
from tollms.services.cache import client as cache_client
from tollms.services.adapters import dispatch, translators
from tollms.services.adapters.base import ChatResult, StreamChunk
from tollms.services.reliability import breaker


def _run(coro):
    return asyncio.run(coro)


def _require_valkey() -> None:
    assert _run(cache_client.connect()) is True, "Valkey must be reachable"


@pytest.fixture(autouse=True)
def _clean_breaker():
    breaker.reset_for_tests()
    yield
    breaker.reset_for_tests()


# --- breaker: open / half-open / close ----------------------------------------


def test_breaker_opens_and_half_open_recovers(monkeypatch: pytest.MonkeyPatch) -> None:
    key = f"prov-{uuid.uuid4().hex}"
    assert breaker.allow(key) is True
    assert breaker.describe(key)["state"] == "closed"

    for _ in range(breaker.FAILURE_THRESHOLD):
        breaker.on_failure(key, TimeoutError("upstream timeout"))
    assert breaker.allow(key) is False
    assert breaker.describe(key)["open"] is True

    # TTL lapse admits exactly one half-open probe; success closes it.
    monkeypatch.setattr(breaker, "OPEN_TTL_SECONDS", 0.0)
    assert breaker.allow(key) is True
    assert breaker.describe(key)["state"] == "half-open"
    breaker.on_success(key)
    assert breaker.allow(key) is True
    assert breaker.describe(key)["state"] == "closed"


def test_breaker_ignores_client_errors() -> None:
    key = f"prov-{uuid.uuid4().hex}"
    for _ in range(breaker.FAILURE_THRESHOLD * 2):
        breaker.on_failure(key, ValidationError("bad input"))
    for _ in range(breaker.FAILURE_THRESHOLD * 2):
        breaker.on_failure(key, TooManyRequestsError("slow down"))
    assert breaker.allow(key) is True
    assert breaker.describe(key)["state"] == "closed"


def test_breaker_open_fails_closed_with_retryable_502() -> None:
    key = f"prov-{uuid.uuid4().hex}"
    for _ in range(breaker.FAILURE_THRESHOLD):
        breaker.on_failure(key, TimeoutError("t"))
    with pytest.raises(Exception) as excinfo:
        _run(breaker.guarded_call(lambda: _ok(), provider_key=key))
    assert "circuit open" in str(excinfo.value)


async def _ok():
    return "ok"


# --- retry classification ------------------------------------------------------


def test_retry_only_safe_errors() -> None:
    calls: list = []

    async def _flaky():
        calls.append(1)
        if len(calls) == 1:
            raise TimeoutError("upstream timeout")
        return "recovered"

    assert _run(breaker.run_with_retry(_flaky, base_delay=0)) == "recovered"
    assert len(calls) == 2


def test_retry_never_for_unsafe_errors() -> None:
    for error in (
        ProviderError("boom"),
        ValidationError("bad"),
        TooManyRequestsError("slow"),
    ):
        calls: list = []

        async def _fail():
            calls.append(1)
            raise error

        with pytest.raises(Exception):
            _run(breaker.run_with_retry(_fail, base_delay=0))
        assert len(calls) == 1, error


def test_retry_never_after_first_byte() -> None:
    calls: list = []

    async def _fail():
        calls.append(1)
        raise TimeoutError("mid-stream timeout")

    with pytest.raises(TimeoutError):
        _run(breaker.run_with_retry(_fail, base_delay=0, stream_started=True))
    assert len(calls) == 1


def test_dispatch_retries_retryable_then_succeeds() -> None:
    calls: list = []

    class _Fake:
        async def chat(self, messages):
            calls.append(1)
            if len(calls) == 1:
                raise TimeoutError("upstream timeout")
            return ChatResult(text="hi")

    out = _run(dispatch.call_endpoint(_Fake(), "chat_completions", messages=[], provider_key=None))
    assert out.text == "hi"
    assert len(calls) == 2


def test_dispatch_no_retry_unsafe() -> None:
    calls: list = []

    class _Fake:
        async def chat(self, messages):
            calls.append(1)
            raise ValidationError("bad input")

    with pytest.raises(ValidationError):
        _run(dispatch.call_endpoint(_Fake(), "chat_completions", messages=[], provider_key=None))
    assert len(calls) == 1


# --- public gateway harness -----------------------------------------------------


class _FakePublicAdapter:
    """Counting upstream double with fixed usage."""

    def __init__(self, calls: list, error=None, stream_error: bool = False) -> None:
        self._calls = calls
        self._error = error
        self._stream_error = stream_error

    async def chat(self, messages):
        self._calls.append(("chat", list(messages)))
        if self._error is not None:
            raise self._error
        return ChatResult(text="Hello world", prompt_tokens=10, completion_tokens=5, total_tokens=15)

    async def chat_stream(self, messages):
        self._calls.append(("stream", list(messages)))
        yield StreamChunk(delta="Hello")
        if self._error is not None and self._stream_error:
            raise self._error
        if self._error is not None and not self._stream_error:
            raise self._error
        yield StreamChunk(delta=" world", prompt_tokens=10, completion_tokens=5, total_tokens=15)


def _make_key(client: TestClient, **overrides):
    payload = {"name": "P2B key", **overrides}
    r = client.post("/api/v1/keys", json=payload)
    assert r.status_code == 201, r.text
    body = r.json()
    raw, kid = body["raw_key"], body["key"]["id"]
    # Capped budget so spend counters track (uncapped keys skip the ledger).
    cap = client.put(f"/api/v1/keys/{kid}/policy", json={"max_budget_usd": "1.00"})
    assert cap.status_code == 200, cap.text
    return raw, kid


def _auth(raw: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {raw}"}


def _setup(client: TestClient, db: Session, user_factory, provider_factory, model_factory, monkeypatch, adapter):
    user_factory()
    p = provider_factory("RelP")
    model_factory(p["id"])
    raw, kid = _make_key(client)
    monkeypatch.setattr(_pg_shared, "build_adapter", lambda *a, **k: adapter)
    ctx = key_engine.authenticate(db, raw)
    assert ctx is not None
    return p, raw, kid, ctx


def _unified(p) -> object:
    return translators.from_openai_chat(
        {"model": f"{p['name']}/mock-model", "messages": [{"role": "user", "content": "hi"}]}
    )


def _meta() -> object:
    return pg_service.ClientMeta(request_id=uuid.uuid4().hex)


def _pg_rows(db: Session, kid: str):
    return list(
        db.scalars(select(ApiRequestLog).where(ApiRequestLog.api_key_id == uuid.UUID(kid)))
    )


# --- idempotency: concurrent duplicates execute once ---------------------------


# --- stream replay + interrupt envelope ------------------------------------------


def _collect(iterator):
    frames: list = []

    async def _go():
        async for frame in iterator:
            frames.append(frame)

    _run(_go())
    return frames


def _data_payloads(frames):
    out = []
    for frame in frames:
        assert frame.startswith("data: "), frame
        payload = frame[len("data: "):].strip()
        if payload == "[DONE]":
            continue
        out.append(json.loads(payload))
    return out


def _unified_stream(p) -> object:
    return translators.from_openai_chat(
        {"model": f"{p['name']}/mock-model",
         "messages": [{"role": "user", "content": "hi"}], "stream": True}
    )


# --- kill-mid-request accounting balance -------------------------------------------


# --- reliability read endpoint --------------------------------------------------------


def test_reliability_endpoint_reports_breaker_and_health(
    client: TestClient, user_factory, provider_factory, model_factory,
) -> None:
    user_factory()
    p = provider_factory("RelHealth")
    model_factory(p["id"])
    r = client.get(f"/api/v1/providers/{p['id']}/reliability")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["provider_id"] == p["id"]
    assert body["breaker"]["state"] == "closed"
    assert body["breaker"]["open"] is False
    assert body["timeout_seconds"] == 120.0
    assert body["validation_status"] in ("unknown", "valid", "invalid")

    for _ in range(breaker.FAILURE_THRESHOLD):
        breaker.on_failure(p["id"], TimeoutError("t"))
    tripped = client.get(f"/api/v1/providers/{p['id']}/reliability")
    assert tripped.status_code == 200, tripped.text
    assert tripped.json()["breaker"]["open"] is True

    r = client.get(f"/api/v1/providers/{uuid.uuid4()}/reliability")
    assert r.status_code == 404, r.text


# --- internal gateway idempotency header -------------------------------------------------


def test_internal_gateway_idempotency_key_adopts(
    client: TestClient, db: Session, user_factory, provider_factory, model_factory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from tollms.api.gateway import chat_service  # canonical: run_chat reads chat_service.build_adapter

    user = user_factory()
    _uid = uuid.UUID(user["id"])
    p = provider_factory("IdemG")
    m = model_factory(p["id"])
    raw, kid = _make_key(client)

    class _FakeChat:
        async def chat(self, messages):
            return ChatResult(text="answer", prompt_tokens=3, completion_tokens=4)

    monkeypatch.setattr(chat_service, "build_adapter", lambda *a, **k: _FakeChat())
    body = {"provider_id": p["id"], "model_id": m["id"], "message": "hi", "key_id": kid}
    first = client.post("/api/v1/gateway/chat", json=body,
                        headers={"Idempotency-Key": "idem-g-1"})
    assert first.status_code == 200, first.text
    second = client.post("/api/v1/gateway/chat", json=body,
                         headers={"Idempotency-Key": "idem-g-1"})
    assert second.status_code == 200, second.text
    assert first.json()["message_id"] == second.json()["message_id"]
    assert first.json()["content"] == "answer"
