"""External gateway + guardrails: disabled guardrails never block tool calls.

No policies are configured here, so the pre/post hooks pass everything
through; the test locks that tools flow end to end in that state and that
the pre-check scan text includes tool definitions and arguments.
"""

from fastapi.testclient import TestClient

from tollms.api.public_gateway import _shared as gateway_service
from tollms.services.adapters import translators
from tollms.services.adapters.base import ChatResult

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "city weather",
            "parameters": {"type": "object", "properties": {"city": {"type": "string"}}},
        },
    }
]


class _FakeToolAdapter:
    def __init__(self, calls: list) -> None:
        self._calls = calls

    async def chat(self, messages, tools=None, tool_choice=None):
        self._calls.append({"messages": messages, "tools": tools, "tool_choice": tool_choice})
        return ChatResult(text="sunny", prompt_tokens=9, completion_tokens=3, total_tokens=12)

    async def chat_stream(self, messages, tools=None, tool_choice=None):  # pragma: no cover
        raise NotImplementedError


def _make_key(client: TestClient) -> str:
    response = client.post("/api/v1/keys", json={"name": "guardrail tool key"})
    assert response.status_code == 201, response.text
    return response.json()["raw_key"]


def _auth(raw_key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {raw_key}"}


def test_guardrail_pre_text_covers_tools() -> None:
    """Pre-check scan text includes definitions, names, and arguments."""
    unified = translators.from_openai_chat(
        {
            "model": "m",
            "tools": TOOLS,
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
            ],
        }
    )
    text = gateway_service._guardrail_text(unified)
    assert "weather?" in text
    assert "tool:get_weather" in text
    assert "city weather" in text
    assert "tool_call:get_weather" in text
    assert "SF" in text


def test_guardrail_pre_text_covers_anthropic_blocks() -> None:
    unified = translators.from_anthropic_messages(
        {
            "model": "m",
            "max_tokens": 8,
            "tools": [{"name": "get_weather", "input_schema": {"type": "object"}}],
            "messages": [
                {
                    "role": "assistant",
                    "content": [
                        {"type": "tool_use", "id": "toolu_1", "name": "get_weather", "input": {"city": "SF"}}
                    ],
                }
            ],
        }
    )
    text = gateway_service._guardrail_text(unified)
    assert "tool:get_weather" in text
    assert "tool_call:get_weather" in text
    assert "SF" in text


class _FakeNoToolsAdapter:
    """Bedrock/Gemini-shaped: chat declares no tools param (text-only)."""

    async def chat(self, messages):
        return ChatResult(text="sunny", prompt_tokens=9, completion_tokens=3, total_tokens=12)

    async def chat_stream(self, messages):  # pragma: no cover
        raise NotImplementedError


class _FakeBaseChatNoStreamToolsAdapter:
    """Real-world Gemini shape: inherits base.chat (declares tools kwargs)
    but chat_stream is text-only. Non-streaming must still 403, not silently
    succeed — base.chat forwards tools only when chat_stream supports them."""

    async def chat(self, messages, tools=None, tool_choice=None):
        if tools:
            raise AssertionError("tools must be rejected before reaching the adapter")
        return ChatResult(text="sunny", prompt_tokens=9, completion_tokens=3, total_tokens=12)

    async def chat_stream(self, messages):  # pragma: no cover
        raise NotImplementedError
