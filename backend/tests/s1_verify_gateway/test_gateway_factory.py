"""Gateway cell: factory endpoint-resolution matrix (FUN-GTW-007 adj.).

Pure units — no DB, no network. The provider family decides the adapter
class; the model's primary_endpoint wins, endpoint_type is the fallback,
and the provider default is last. Unsupported endpoints raise ProviderError
(never a silent text-only fallback).
"""

from types import SimpleNamespace

import pytest

from tollms.core.exceptions import ProviderError
from tollms.models.provider import ProviderType
from tollms.services.gateway import factory
from tollms.services.gateway.adapters.anthropic import AnthropicAdapter
from tollms.services.gateway.adapters.base import BaseProviderAdapter
from tollms.services.gateway.adapters.bedrock import BedrockAdapter
from tollms.services.gateway.adapters.gemini import GeminiAdapter
from tollms.services.gateway.adapters.openai import (
    CustomAdapter,
    OpenAIChatAdapter,
    OpenAIEmbeddingsAdapter,
    OpenAIImagesAdapter,
    OpenAIResponsesAdapter,
)


def _provider(ptype: ProviderType, name: str = "P") -> SimpleNamespace:
    return SimpleNamespace(provider_type=ptype, name=name)


def _model(primary=None, endpoint_type=None) -> SimpleNamespace:
    return SimpleNamespace(
        primary_endpoint=primary, endpoint_type=endpoint_type, model_id="m",
    )


def test_resolve_endpoint_precedence():
    p = _provider(ProviderType.OPENAI)
    # primary_endpoint wins over everything.
    assert factory.resolve_endpoint(p, _model("embeddings", "chat_completions")) == "embeddings"
    # endpoint_type wire fallback (models store "chat" style legacy values).
    assert factory.resolve_endpoint(p, _model(None, "chat_completions")) == "chat_completions"
    # provider default last.
    assert factory.resolve_endpoint(p, _model()) == "chat_completions"
    assert factory.resolve_endpoint(_provider(ProviderType.GEMINI), _model()) == "chat_completions"
    assert factory.resolve_endpoint(_provider(ProviderType.BEDROCK_CONVERSE), _model()) == "converse"
    assert factory.resolve_endpoint(_provider(ProviderType.ANTHROPIC_MESSAGES), _model()) == "messages"


@pytest.mark.parametrize(
    "ptype,expected",
    [
        (ProviderType.OPENAI, {"responses", "chat_completions", "embeddings",
                              "images/generations", "audio/transcriptions",
                              "audio/speech", "video/generations"}),
        (ProviderType.CUSTOM, {"responses", "chat_completions", "embeddings",
                               "images/generations", "audio/transcriptions",
                               "audio/speech", "video/generations"}),
        (ProviderType.GEMINI, {"chat_completions"}),
        (ProviderType.VERTEX_AI, {"chat_completions"}),
        (ProviderType.BEDROCK_CONVERSE, {"converse"}),
        (ProviderType.ANTHROPIC_MESSAGES, {"messages"}),
    ],
)
def test_supported_endpoints_per_family(ptype, expected):
    assert set(factory.provider_supported_endpoints(_provider(ptype))) == expected


def test_adapter_class_matrix():
    oai, custom = _provider(ProviderType.OPENAI), _provider(ProviderType.CUSTOM)
    assert factory.adapter_class(oai, "responses") is OpenAIResponsesAdapter
    assert factory.adapter_class(oai, "chat_completions") is OpenAIChatAdapter
    assert factory.adapter_class(oai, "embeddings") is OpenAIEmbeddingsAdapter
    assert factory.adapter_class(oai, "images/generations") is OpenAIImagesAdapter
    assert factory.adapter_class(custom, "chat_completions") is CustomAdapter
    # OpenAI-family rejects unknown endpoints (never silent wrong-shape).
    with pytest.raises(ProviderError):
        factory.adapter_class(oai, "converse")
    # Fixed-endpoint families: default + chat endpoints route, rest reject.
    assert factory.adapter_class(_provider(ProviderType.ANTHROPIC_MESSAGES), "messages") is AnthropicAdapter
    assert factory.adapter_class(_provider(ProviderType.GEMINI), "chat_completions") is GeminiAdapter
    assert factory.adapter_class(_provider(ProviderType.BEDROCK_CONVERSE), "converse") is BedrockAdapter
    for ptype, bad in (
        (ProviderType.ANTHROPIC_MESSAGES, "embeddings"),
        (ProviderType.GEMINI, "embeddings"),
        (ProviderType.BEDROCK_CONVERSE, "images/generations"),
    ):
        with pytest.raises(ProviderError):
            factory.adapter_class(_provider(ptype), bad)
    # Chat endpoints pass through on fixed families (endpoint-aware routing):
    # the family adapter handles any chat wire shape.
    assert factory.adapter_class(
        _provider(ProviderType.ANTHROPIC_MESSAGES), "converse"
    ) is AnthropicAdapter
    assert factory.adapter_class(
        _provider(ProviderType.BEDROCK_CONVERSE), "chat_completions"
    ) is BedrockAdapter
    assert issubclass(
        factory.adapter_class(_provider(ProviderType.ANTHROPIC_MESSAGES), "chat_completions"),
        BaseProviderAdapter,
    )


def test_build_adapter_offline_resolution():
    # No network: construction only resolves the class + timeout.
    adapter = factory.build_adapter(
        _provider(ProviderType.OPENAI), _model("responses"),
        {"api_key": "x"}, transport=None,
    )
    assert isinstance(adapter, OpenAIResponsesAdapter)
    adapter = factory.build_adapter(
        _provider(ProviderType.CUSTOM), _model("chat_completions"),
        {"api_key": "x"}, transport=None,
    )
    assert isinstance(adapter, CustomAdapter)
    with pytest.raises(ProviderError):
        factory.build_adapter(
            _provider(ProviderType.OPENAI), _model("converse"), {"api_key": "x"}
        )
