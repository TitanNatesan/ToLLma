"""Gateway cell: translator edge inputs (FUN-ADP-007 / API-PUB-001..003).

Pure units — no DB, no Valkey. Every malformed shape must raise
ValidationError naming the field; every boundary value must clamp to the
documented allow-list. None of these may slip through to an adapter.
"""

import pytest

from tollms.core.exceptions import ValidationError
from tollms.services.adapters import translators


def test_body_must_be_object():
    for bad in (None, "x", 42, ["messages"]):
        with pytest.raises(ValidationError):
            translators.from_openai_chat(bad)
        with pytest.raises(ValidationError):
            translators.from_anthropic_messages(bad)
        with pytest.raises(ValidationError):
            translators.from_responses(bad)


def test_openai_chat_rejects_shapes():
    base = {"model": "m", "messages": [{"role": "user", "content": "hi"}]}
    with pytest.raises(ValidationError):  # missing model
        translators.from_openai_chat({"messages": base["messages"]})
    with pytest.raises(ValidationError):  # blank model
        translators.from_openai_chat({**base, "model": "  "})
    with pytest.raises(ValidationError):  # empty messages
        translators.from_openai_chat({**base, "messages": []})
    with pytest.raises(ValidationError):  # bool is not an int
        translators.from_openai_chat({**base, "max_tokens": True})
    with pytest.raises(ValidationError):  # bool is not a float
        translators.from_openai_chat({**base, "temperature": False})
    with pytest.raises(ValidationError):  # bad stop type
        translators.from_openai_chat({**base, "stop": [1, 2]})
    with pytest.raises(ValidationError):  # tools must be a list
        translators.from_openai_chat({**base, "tools": {"type": "function"}})
    with pytest.raises(ValidationError):  # tool entries must be objects
        translators.from_openai_chat({**base, "tools": ["x"]})
    with pytest.raises(ValidationError):  # message role required
        translators.from_openai_chat({**base, "messages": [{"content": "hi"}]})
    with pytest.raises(ValidationError):  # message must be an object
        translators.from_openai_chat({**base, "messages": ["hi"]})
    with pytest.raises(ValidationError):  # content block must be object
        translators.from_openai_chat(
            {**base, "messages": [{"role": "user", "content": [42]}]}
        )


def test_openai_chat_accepts_boundaries():
    out = translators.from_openai_chat(
        {
            "model": " m ",
            "messages": [{"role": "user", "content": "hi"}],
            "stream": True,
            "stop": "END",
            "max_completion_tokens": 7,
            "reasoning_level": " high ",
        }
    )
    assert out.model_identifier == "m"
    assert out.stream is True
    assert out.stop == ["END"]
    assert out.max_tokens == 7
    assert out.reasoning_level == "high"
    # reasoning_level must be a string, never a raw shape.
    with pytest.raises(ValidationError):
        translators.from_openai_chat(
            {"model": "m", "messages": [{"role": "user", "content": "hi"}],
             "reasoning_level": {"effort": "high"}}
        )


def test_anthropic_requires_positive_max_tokens():
    base = {"model": "m", "messages": [{"role": "user", "content": "hi"}]}
    for bad in (None, 0, -5):
        with pytest.raises(ValidationError):
            translators.from_anthropic_messages({**base, "max_tokens": bad})
    with pytest.raises(ValidationError):  # system wrong type
        translators.from_anthropic_messages({**base, "max_tokens": 5, "system": 42})
    out = translators.from_anthropic_messages(
        {**base, "max_tokens": 5, "stop_sequences": ["a", "b"]}
    )
    assert out.stop == ["a", "b"]
    with pytest.raises(ValidationError):  # stop_sequences element type
        translators.from_anthropic_messages(
            {**base, "max_tokens": 5, "stop_sequences": ["a", 1]}
        )


def test_responses_input_shapes():
    with pytest.raises(ValidationError):
        translators.from_responses({"model": "m"})
    with pytest.raises(ValidationError):
        translators.from_responses({"model": "m", "input": []})
    with pytest.raises(ValidationError):
        translators.from_responses({"model": "m", "input": "x", "instructions": 5})
    out = translators.from_responses({"model": "m", "input": "hello"})
    assert [m.content for m in out.messages] == ["hello"]
    out = translators.from_responses(
        {"model": "m", "input": ["hi", {"role": "user", "content": "yo"}]}
    )
    assert [m.content for m in out.messages] == ["hi", "yo"]


def test_media_allow_lists_clamp():
    good = {"model": "m", "prompt": "a cat"}
    assert translators.from_images(good, edits=False).media_options["size"] == "1024x1024"
    assert translators.from_videos(good).media_options["seconds"] == "4"
    with pytest.raises(ValidationError):
        translators.from_images({**good, "size": "9999x9999"}, edits=False)
    with pytest.raises(ValidationError):
        translators.from_images({**good, "quality": "ultra"}, edits=False)
    with pytest.raises(ValidationError):
        translators.from_images({**good, "n": 99}, edits=False)
    with pytest.raises(ValidationError):
        translators.from_images(good, edits=True)  # image required
    with pytest.raises(ValidationError):
        translators.from_videos({**good, "seconds": 7})
    with pytest.raises(ValidationError):
        translators.from_videos({**good, "seconds": True})
    edits = translators.from_images({**good, "image": "b64..."}, edits=True)
    assert edits.endpoint == "image_edits"
    vid = translators.from_videos({**good, "duration": 8})
    assert vid.media_options["seconds"] == "8"  # duration alias accepted
