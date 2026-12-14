"""Streaming terminal usage: provider usage reaches SSE clients, ledger stays exactly-once."""

import asyncio
import json
import time
import uuid

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from tollms.api.gateway import service as gateway_service
from tollms.api.gateway.schemas import ChatRequest
from tollms.api.public_gateway import _shared as pg_service
from tollms.models.message import Message
from tollms.models.provider import Provider
from tollms.models.registered_model import AIModel
from tollms.models.request_log import RequestLog
from tollms.services.api_keys import keys as key_engine
from tollms.services.adapters.base import ChatMessage, StreamChunk

OPENAI_CACHE_SSE = (
    'data: {"choices": [{"delta": {"content": "Hello"}}]}\n\n'
    'data: {"choices": [{"delta": {"content": " world"}}]}\n\n'
    'data: {"choices": [{"delta": {}}], "usage": {"prompt_tokens": 100, "completion_tokens": 20,'
    ' "total_tokens": 120, "prompt_tokens_details": {"cached_tokens": 60}}}\n\n'
    "data: [DONE]\n\n"
)


def _transport(body: str) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=body.encode())

    return httpx.MockTransport(handler)


def _request(provider_id: str, model_id: str) -> ChatRequest:
    return ChatRequest(
        provider_id=uuid.UUID(provider_id), model_id=uuid.UUID(model_id), message="hi"
    )


def _run(coro):
    return asyncio.run(coro)


def _sse_data(frame: str):
    for line in frame.splitlines():
        if line.startswith("data:"):
            payload = line[5:].strip()
            if payload and payload != "[DONE]":
                return json.loads(payload)
    return None


class _CacheAdapter:
    """Upstream double replaying terminal cache/reasoning tokens."""

    async def chat_stream(self, messages):
        yield StreamChunk(delta="Hello")
        yield StreamChunk(
            delta=" world",
            prompt_tokens=100,
            completion_tokens=20,
            total_tokens=120,
            cache_read_tokens=60,
            cache_write_tokens=10,
            reasoning_tokens=7,
        )


def _prepared(db: Session, raw: str, provider_id: str, unified):
    ctx = key_engine.authenticate(db, raw)
    assert ctx is not None
    provider = db.get(Provider, uuid.UUID(provider_id))
    model = db.scalar(
        select(AIModel).where(AIModel.provider_id == uuid.UUID(provider_id))
    )
    assert provider is not None and model is not None
    meta = pg_service.ClientMeta(request_id=f"usage-{uuid.uuid4().hex[:8]}")
    return pg_service._Prepared(
        ctx=ctx,
        meta=meta,
        unified=unified,
        provider=provider,
        model=model,
        adapter=_CacheAdapter(),
        messages=[ChatMessage(role="user", content="hi")],
        history_text="hi",
        started=time.monotonic(),
    )


def _make_key(client: TestClient) -> tuple[str, str]:
    r = client.post("/api/v1/keys", json={"name": "Stream usage key"})
    assert r.status_code == 201, r.text
    return r.json()["raw_key"], r.json()["key"]["id"]


def test_internal_terminal_row_carries_cache_usage(
    db: Session, provider_factory, model_factory
) -> None:
    p = provider_factory("TermCacheP")
    m = model_factory(p["id"])
    result = _run(
        gateway_service.run_chat(
            db, _request(p["id"], m["id"]), _transport(OPENAI_CACHE_SSE)
        )
    )
    assert result.cache_read_tokens == 60
    terminal = gateway_service._terminal_from_row(
        db, db.get(Message, result.message_id)
    )
    assert terminal["done"] is True
    assert terminal["usage"]["cache_read_tokens"] == 60
    assert terminal["usage"]["prompt_tokens"] == 100
    assert terminal["cost"]["total_cost"] != "0"


def test_internal_reattach_terminal_carries_usage(
    db: Session, provider_factory, model_factory
) -> None:
    p = provider_factory("ReattachP")
    m = model_factory(p["id"])
    result = _run(
        gateway_service.run_chat(
            db, _request(p["id"], m["id"]), _transport(OPENAI_CACHE_SSE)
        )
    )

    async def collect():
        return [
            json.loads(raw[6:])
            async for raw in gateway_service.stream_events(db, result.message_id)
        ]

    events = _run(collect())
    assert events[0]["status"] == "completed"
    terminal = events[-1]
    assert terminal["done"] is True
    assert terminal["usage"]["prompt_tokens"] == 100
    assert terminal["usage"]["cache_read_tokens"] == 60


def test_internal_live_stream_terminal_carries_usage(
    db: Session, provider_factory, model_factory
) -> None:
    p = provider_factory("LiveP")
    m = model_factory(p["id"])

    async def collect():
        return [
            json.loads(raw[6:])
            async for raw in gateway_service.run_stream(
                db, _request(p["id"], m["id"]), _transport(OPENAI_CACHE_SSE)
            )
        ]

    events = _run(collect())
    terminal = events[-1]
    assert terminal["done"] is True
    assert terminal["usage"] == {
        "prompt_tokens": 100,
        "completion_tokens": 20,
        "total_tokens": 120,
        "cache_read_tokens": 60,
        "cache_write_tokens": 0,
        "reasoning_tokens": 0,
    }
    logs = db.scalars(
        select(RequestLog).where(RequestLog.message_id == terminal["message_id"])
    ).all()
    assert len(logs) == 1
    assert logs[0].cache_read_tokens == 60
