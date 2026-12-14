"""OpenAI chat tool_calls passthrough: translator -> adapter -> gateway."""

import asyncio
import json

import httpx
from fastapi.testclient import TestClient

from tollms.api.public_gateway import _shared as _pg_shared  # moved-home seam (identical: factory.build_adapter)
from tollms.services.adapters import translators
from tollms.services.adapters.base import ChatResult
from tollms.services.adapters.openai import OpenAIChatAdapter

TOOLS = [{"type": "function", "function": {"name": "get_weather", "parameters": {"type": "object"}}}]

TOOL_SSE = (
    'data: {"choices": [{"index": 0, "delta": {"role": "assistant", "content": null, '
    '"tool_calls": [{"index": 0, "id": "call_1", "type": "function", '
    '"function": {"name": "get_weather", "arguments": "{\\"city\\":"}}]}, "finish_reason": null}]}\n\n'
    'data: {"choices": [{"index": 0, "delta": {"role": "assistant", '
    '"tool_calls": [{"index": 0, "function": {"arguments": "\\"SF\\"}"}}]}, "finish_reason": null}]}\n\n'
    'data: {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]}\n\n'
    'data: {"choices": [{"delta": {}}], '
    '"usage": {"prompt_tokens": 9, "completion_tokens": 6, "total_tokens": 15}}\n\n'
    "data: [DONE]\n\n"
)


class _FakeToolAdapter:
    def __init__(self, calls: list) -> None:
        self._calls = calls

    async def chat(self, messages, tools=None, tool_choice=None):
        self._calls.append({"messages": messages, "tools": tools, "tool_choice": tool_choice})
        return ChatResult(
            text="",
            tool_calls=[{"id": "call_1", "name": "get_weather", "arguments": '{"city":"SF"}'}],
            finish_reason="tool_calls",
        )

    async def chat_stream(self, messages, tools=None, tool_choice=None):
        from tollms.services.adapters.base import StreamChunk

        yield StreamChunk(
            tool_call_delta={"index": 0, "id": "call_1", "name": "get_weather", "arguments_delta": '{"city":"SF"}'}
        )
        yield StreamChunk(finish_reason="tool_calls")
        yield StreamChunk(prompt_tokens=9, completion_tokens=6, total_tokens=15)


def _bind(monkeypatch, calls: list) -> None:
    monkeypatch.setattr(
        _pg_shared, "build_adapter", lambda *a, **k: _FakeToolAdapter(calls)
    )


def _make_key(client: TestClient) -> str:
    response = client.post("/api/v1/keys", json={"name": "openai tool key"})
    assert response.status_code == 201, response.text
    return response.json()["raw_key"]


def _auth(raw_key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {raw_key}"}


def test_translator_preserves_tool_calls_and_results() -> None:
    unified = translators.from_openai_chat(
        {
            "model": "openai/gpt",
            "tools": TOOLS,
            "tool_choice": "auto",
            "messages": [
                {"role": "user", "content": "weather?"},
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "get_weather", "arguments": '{"city":"SF"}'},
                        }
                    ],
                },
                {"role": "tool", "tool_call_id": "call_1", "content": "sunny"},
            ],
        }
    )
    assert unified.tools == TOOLS
    assert unified.tool_choice == "auto"
    assistant, result = unified.messages[1], unified.messages[2]
    assert assistant.extra["tool_calls"][0]["id"] == "call_1"
    assert result.role == "tool"
    assert result.extra["tool_call_id"] == "call_1"
    assert result.content == "sunny"


def test_adapter_sends_and_parses_tool_calls() -> None:
    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content))
        return httpx.Response(200, content=TOOL_SSE.encode())

    adapter = OpenAIChatAdapter(
        credentials={"api_key": "x"}, model_id="gpt", transport=httpx.MockTransport(handler)
    )
    unified = translators.from_openai_chat(
        {
            "model": "openai/gpt",
            "tools": TOOLS,
            "tool_choice": "auto",
            "messages": [{"role": "user", "content": "weather?"}],
        }
    )
    result = asyncio.run(
        adapter.chat(unified.as_chat_messages(), tools=unified.tools, tool_choice=unified.tool_choice)
    )
    assert len(captured) == 1
    assert captured[0]["tools"] == [{"type": "function", "function": {"name": "get_weather", "description": "", "parameters": {"type": "object"}}}]
    assert captured[0]["tool_choice"] == "auto"
    assert result.finish_reason == "tool_calls"
    assert result.tool_calls == [
        {"id": "call_1", "name": "get_weather", "arguments": '{"city":"SF"}'}
    ]


def test_normalize_cross_shape_tools() -> None:
    from tollms.services.adapters.openai import (
        _normalize_chat_tool_choice,
        _normalize_chat_tools,
        _normalize_responses_tool_choice,
        _normalize_responses_tools,
    )

    anthropic = [{"name": "w", "description": "d",
                  "input_schema": {"type": "object", "properties": {}}}]
    responses = [{"type": "function", "name": "w", "description": "d",
                  "parameters": {"type": "object"}}]
    chat = [{"type": "function", "function": {"name": "w", "description": "d",
                                             "parameters": {"type": "object"}}}]
    for shape, schema in ((anthropic, {"type": "object", "properties": {}}),
                          (responses, {"type": "object"}),
                          (chat, {"type": "object"})):
        norm = _normalize_chat_tools(shape)
        assert norm == [{"type": "function", "function": {
            "name": "w", "description": "d", "parameters": schema}}], shape
        rnorm = _normalize_responses_tools(shape)
        assert rnorm == [{"type": "function", "name": "w", "description": "d",
                          "parameters": schema}], shape
    assert _normalize_chat_tool_choice({"type": "any"}) == "required"
    assert _normalize_chat_tool_choice("any") == "required"
    assert _normalize_chat_tool_choice({"type": "tool", "name": "w"}) == {
        "type": "function", "function": {"name": "w"}}
    assert _normalize_responses_tool_choice("any") == "required"
    assert _normalize_responses_tool_choice({"type": "any"}) == {"type": "required"}
