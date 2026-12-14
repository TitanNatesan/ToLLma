"""Gateway cell: caching-plan matrix per provider family (FUN-GTW-008 adj.).

Pure units — no DB, no network. Unsupported models stay byte-identical
(disabled plan); supported models get exactly one family strategy; helpers
only emit request changes for plans that need body cooperation.
"""

from tollms.services.adapters import caching


def test_unsupported_or_unknown_disables():
    for plan in (
        caching.plan("OPENAI", supported=False),
        caching.plan("ANTHROPIC_MESSAGES", supported=False),
        caching.plan("NOPE", supported=True),
        caching.plan(None, supported=True),
    ):
        assert plan.enabled is False and plan.strategy == "none"
        assert plan.request_change is False
        assert caching.openai_params(plan) == {}
        assert caching.anthropic_system(plan, "sys") == "sys"
        assert caching.bedrock_system(plan, [{"text": "s"}]) == [{"text": "s"}]


def test_openai_stable_key_ignores_conversation():
    a = caching.plan("openai", supported=True, provider_id="p", model_row_id="m",
                     conversation_id="c1")
    b = caching.plan("OPENAI", supported=True, provider_id="p", model_row_id="m",
                     conversation_id="c2")
    assert a.strategy == "openai" and a.enabled
    assert a.cache_key == b.cache_key == "tollma:oai:p:m"
    assert a.request_change is True
    assert caching.openai_params(a) == {"prompt_cache_key": "tollma:oai:p:m"}
    # Missing ids: still native prefix caching, just no routing key.
    keyless = caching.plan("OPENAI", supported=True)
    assert keyless.enabled and keyless.cache_key is None
    assert caching.openai_params(keyless) == {}


def test_custom_stays_implicit_noop():
    plan = caching.plan("CUSTOM", supported=True, provider_id="p", model_row_id="m")
    assert plan.enabled and plan.strategy == "implicit"
    assert plan.request_change is False  # strict servers: body untouched
    assert caching.openai_params(plan) == {}


def test_implicit_families():
    for family in ("GEMINI", "VERTEX_AI", "gemini"):
        plan = caching.plan(family, supported=True)
        assert plan.enabled and plan.strategy == "implicit"
        assert plan.request_change is False


def test_anthropic_breakpoints():
    plan = caching.plan("ANTHROPIC_MESSAGES", supported=True)
    assert plan.strategy == "anthropic" and plan.request_change
    system = caching.anthropic_system(plan, "be brief")
    assert system == [{"type": "text", "text": "be brief",
                       "cache_control": {"type": "ephemeral"}}]
    assert caching.anthropic_system(plan, "") == ""
    msgs = [{"role": "user", "content": "hi"}]
    out = caching.anthropic_messages(plan, msgs)
    assert out[0]["content"][0]["cache_control"] == {"type": "ephemeral"}
    assert caching.anthropic_messages(plan, []) == []
    # Non-anthropic plans pass content through untouched.
    other = caching.plan("OPENAI", supported=True)
    assert caching.anthropic_system(other, "s") == "s"
    assert caching.anthropic_messages(other, msgs) == msgs


def test_bedrock_claude_vs_other():
    claude = caching.plan("BEDROCK_CONVERSE", supported=True, model_id="anthropic.claude-x")
    assert claude.strategy == "bedrock" and claude.request_change
    blocks = caching.bedrock_system(claude, [{"text": "s"}])
    assert blocks[-1] == {"cachePoint": {"type": "default"}}
    assert caching.bedrock_messages(claude, [{"role": "user", "content": "t"}]) == [
        {"role": "user", "content": "t"}
    ]  # string content: no checkpoint block
    other = caching.plan("BEDROCK_CONVERSE", supported=True, model_id="amazon.nova-x")
    assert other.strategy == "implicit" and not other.request_change
    assert caching.bedrock_system(other, [{"text": "s"}]) == [{"text": "s"}]
    # Tool-carrying turns skip the checkpoint (Converse adjacency rule).
    tool_msgs = [{"role": "user",
                  "content": [{"toolUse": {"name": "t"}}]}]
    assert caching.bedrock_messages(claude, tool_msgs) == tool_msgs


def test_supports_prompt_caching_flags():
    from types import SimpleNamespace

    assert caching.supports_prompt_caching(SimpleNamespace(metadata_={"supports_prompt_caching": True}), None)
    assert not caching.supports_prompt_caching(SimpleNamespace(metadata_={}), None)
    assert caching.supports_prompt_caching(
        SimpleNamespace(metadata_={}),
        SimpleNamespace(supports_prompt_caching=True),
    )
    assert not caching.supports_prompt_caching(SimpleNamespace(metadata_={}), None)
