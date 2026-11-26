"""FUN-ADP-006 per-family usage-extraction matrix (cache + reasoning fields).

Asserts provider-native usage shapes map into usage_extras / StreamChunk /
ChatResult without loss, and unknown shapes degrade to None (never raise).
Fakes only: no network, no keys.
"""

import pytest

from tollms.services.gateway.adapters.base import (
    ChatMessage,
    StreamChunk,
    _accumulate_tool_call,
    _as_int,
    sse_data_lines,
    usage_extras,
)


@pytest.mark.parametrize(("payload", "expected"), [
    # OpenAI prompt_tokens_details.cached_tokens
    ({"prompt_tokens_details": {"cached_tokens": 120},
      "completion_tokens_details": {"reasoning_tokens": 7}},
     {"cache_read_tokens": 120, "cache_write_tokens": None, "reasoning_tokens": 7}),
    # Anthropic snake_case pair
    ({"cache_read_input_tokens": 50, "cache_creation_input_tokens": 60},
     {"cache_read_tokens": 50, "cache_write_tokens": 60, "reasoning_tokens": None}),
    # Bedrock camelCase pair
    ({"cacheReadInputTokens": 11, "cacheWriteInputTokens": 22},
     {"cache_read_tokens": 11, "cache_write_tokens": 22, "reasoning_tokens": None}),
    # Gemini cachedContent + thoughts
    ({"cachedContentTokenCount": 33, "thoughtsTokenCount": 44},
     {"cache_read_tokens": 33, "cache_write_tokens": None, "reasoning_tokens": 44}),
    # Input/output details aliases (anthropic-style nested)
    ({"input_tokens_details": {"cached_tokens": 5},
      "output_tokens_details": {"reasoning_tokens": 6}},
     {"cache_read_tokens": 5, "cache_write_tokens": None, "reasoning_tokens": 6}),
    # Unknown shape -> all None, never raises
    ({"prompt_tokens": 10}, {"cache_read_tokens": None, "cache_write_tokens": None, "reasoning_tokens": None}),
    ({}, {"cache_read_tokens": None, "cache_write_tokens": None, "reasoning_tokens": None}),
])
def test_usage_extras_matrix(payload, expected):
    assert usage_extras(payload) == expected


def test_as_int_never_raises_on_hostile_types():
    assert _as_int(None) is None
    assert _as_int(True) is None  # bools are not counters
    assert _as_int("12") == 12
    assert _as_int("nope") is None
    assert _as_int(object()) is None


def test_usage_extras_never_raises_on_non_dict_values():
    assert usage_extras({"prompt_tokens_details": "junk"})["cache_read_tokens"] is None


def test_chat_accumulates_cache_reasoning_and_tool_deltas():
    calls: list = []
    _accumulate_tool_call(calls, {"index": 0, "id": "c1", "name": "get", "arguments_delta": '{"a":'})
    _accumulate_tool_call(calls, {"index": 0, "id": "c1", "name": "get", "arguments_delta": "1}"})
    assert calls[0]["arguments"] == '{"a":1}'

    chunk = StreamChunk(delta="hi", prompt_tokens=10, completion_tokens=5,
                        total_tokens=15, cache_read_tokens=3,
                        cache_write_tokens=4, reasoning_tokens=6,
                        finish_reason="tool_calls")
    assert (chunk.cache_read_tokens, chunk.cache_write_tokens,
            chunk.reasoning_tokens, chunk.finish_reason) == (3, 4, 6, "tool_calls")


def test_sse_data_lines_skips_done_and_blanks():
    buf = 'data: {"a":1}\n\ndata: [DONE]\n: keep-alive\ndata: {"b":2}'
    assert sse_data_lines(buf) == ['{"a":1}', '{"b":2}']


def test_chat_message_defaults_are_sane():
    m = ChatMessage(role="user", content="hi")
    assert m.media == [] and m.extra == {}
