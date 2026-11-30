"""DUP-03 token-heuristic unification vectors (tester-owned).

Locks the single canonical estimator (backend/src/tollms/services/tokens.py:12,22):
``max(1, len(text or "") // 4)`` — codepoints, not bytes; ``None``/empty map to 1
(never 0, never a crash). Estimates only: actual provider usage counters always
win and every caller falls back solely when both counters are missing.

Coverage:
- shared ASCII/CJK/emoji/empty/None vectors with locked literal outputs;
- codepoint (not byte) semantics, with the byte-vs-codepoint divergence
  documented in comments (Rust ``.len()`` counts UTF-8 bytes — do NOT assert
  Rust behavior here);
- delegation spot-checks: no legacy ``_estimate_tokens`` remains and every
  call site (chunking re-export, rag, costing, generation, internal gateway
  split (chat/stream/tree/_shared), public gateway, compaction, prompts)
  shares the canonical object, with
  behavioral equivalence where the wrapper is pure.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest

from tollms.services.tokens import estimate_tokens as canonical


# ---------------------------------------------------------------------------
# Shared vectors: (label, text, locked expected output)
# ---------------------------------------------------------------------------
VECTORS: list[tuple[str, str | None, int]] = [
    ("none", None, 1),
    ("empty", "", 1),
    ("one-ascii", "a", 1),
    ("three-ascii", "abc", 1),
    ("four-ascii", "abcd", 1),  # 4 // 4 == 1 (floor, not ceil)
    ("five-ascii", "abcde", 1),  # 5 // 4 == 1
    ("seven-ascii", "abcdefg", 1),  # 7 // 4 == 1
    ("eight-ascii", "abcdefgh", 2),
    ("hello-world", "Hello, world!", 3),  # len 13 -> 13 // 4 == 3
    ("hundred-ascii", "x" * 100, 25),
    ("spaces-not-stripped", "    ", 1),  # len counts raw chars; no strip
    ("one-cjk", "\u3042", 1),
    ("four-cjk", "\u3042" * 4, 1),  # 4 codepoints -> 1 ...
    ("eight-cjk", "\u3042" * 8, 2),
    ("cjk-word", "\u65e5\u672c\u8a9e", 1),  # len 3 -> 1
    ("one-emoji", "\U0001f600", 1),
    ("four-emoji", "\U0001f600" * 4, 1),  # 4 codepoints -> 1 ...
    ("eight-emoji", "\U0001f600" * 8, 2),
    ("mixed", "ab\u3042\U0001f600", 1),  # len 4 -> 1
]


@pytest.mark.parametrize(("label", "text", "expected"), VECTORS)
def test_canonical_vectors_locked(label: str, text: str | None, expected: int) -> None:
    assert canonical(text) == expected, label  # backend/src/tollms/services/tokens.py:22


def test_canonical_matches_documented_formula() -> None:
    """Pin the tokens.py:12,22 shape: max(1, len(text or "") // 4)."""
    samples: list[str | None] = [None, "", "a", "abcd", "abcdefgh", "\u3042" * 5, "\U0001f600" * 9]
    for text in samples:
        assert canonical(text) == max(1, len(text or "") // 4)


def test_none_and_empty_never_zero_or_crash() -> None:
    assert canonical(None) == 1
    assert canonical("") == 1
    assert canonical(None) >= 1 and canonical("") >= 1


def test_floor_not_ceil() -> None:
    assert canonical("abcde") == 1  # 5 // 4, not ceil(5 / 4) == 2
    assert canonical("abcdefg") == 1  # 7 // 4, not ceil == 2
    assert canonical("abcdefgh") == 2


def test_codepoint_not_byte_semantics() -> None:
    # Python len() counts codepoints: one CJK/emoji char is 1 char ...
    assert len("\u3042") == 1
    assert len("\U0001f600") == 1
    # ... but multiple UTF-8 bytes each (3 and 4 respectively).
    assert len("\u3042".encode("utf-8")) == 3
    assert len("\U0001f600".encode("utf-8")) == 4
    # NOTE (byte-vs-codepoint divergence): "x" * 4 emoji are 4 codepoints but
    # 16 UTF-8 bytes. The canonical estimator follows codepoints (16 bytes //
    # 4 == 4 would be the byte answer). Rust `.len()` counts bytes and would
    # therefore diverge here — do NOT assert Rust behavior in this file.
    assert len(("\U0001f600" * 4).encode("utf-8")) == 16
    assert canonical("\U0001f600" * 4) == 1  # codepoint answer, not 4
    assert len(("\u3042" * 4).encode("utf-8")) == 12
    assert canonical("\u3042" * 4) == 1  # codepoint answer, not 3


# ---------------------------------------------------------------------------
# Delegation: one canonical object, no legacy private estimator
# ---------------------------------------------------------------------------
def test_no_legacy_private_estimator() -> None:
    import tollms.api.conversations.compaction as compaction
    import tollms.api.gateway.chat_service as gateway_chat_service
    import tollms.api.gateway.service as gateway_service
    import tollms.api.gateway.stream_service as gateway_stream_service
    import tollms.api.gateway.tree_service as gateway_tree_service
    import tollms.api.gateway._shared as gateway_shared
    import tollms.api.prompts.service as prompts_service
    import tollms.api.public_gateway.service as public_gateway_service
    import tollms.services.gateway.costing as costing
    import tollms.services.generation as generation
    import tollms.services.kb.chunking as chunking
    import tollms.services.kb.rag as rag

    for module in (
        costing,
        generation,
        gateway_service,
        gateway_chat_service,
        gateway_stream_service,
        gateway_tree_service,
        gateway_shared,
        public_gateway_service,
        compaction,
        prompts_service,
        chunking,
        rag,
    ):
        assert not hasattr(module, "_estimate_tokens"), module.__name__


def test_all_call_sites_share_canonical_object() -> None:
    """Import-level equivalence: every call site binds the canonical fn."""
    import tollms.api.conversations.compaction as compaction
    import tollms.api.gateway.chat_service as gateway_chat_service
    import tollms.api.gateway.service as gateway_service
    import tollms.api.gateway.stream_service as gateway_stream_service
    import tollms.api.gateway.tree_service as gateway_tree_service
    import tollms.api.gateway._shared as gateway_shared
    import tollms.api.prompts.service as prompts_service
    import tollms.api.public_gateway.service as public_gateway_service
    import tollms.services.gateway.costing as costing
    import tollms.services.generation as generation
    import tollms.services.kb.chunking as chunking
    import tollms.services.kb.rag as rag

    assert chunking.estimate_tokens is canonical  # T1 re-export
    assert rag.estimate_tokens is canonical  # transitive via chunking
    assert costing.estimate_tokens is canonical
    assert generation.estimate_tokens is canonical
    assert gateway_chat_service.estimate_tokens is canonical  # split home (was service.py)
    assert gateway_stream_service.estimate_tokens is canonical  # split home (was service.py)
    assert gateway_tree_service.estimate_tokens is canonical  # split home (was service.py)
    assert gateway_shared.estimate_tokens is canonical  # split home (was service.py)
    assert public_gateway_service.estimate_tokens is canonical
    assert compaction.estimate_tokens is canonical
    assert prompts_service.estimate_tokens is canonical


def test_compaction_wrapper_delegates() -> None:
    import tollms.api.conversations.compaction as compaction

    for _label, text, expected in VECTORS:
        assert compaction.estimate_text_tokens(text) == expected
        assert compaction.estimate_text_tokens(text) == canonical(text)  # compaction.py:200


def test_compaction_assembled_uses_canonical() -> None:
    import tollms.api.conversations.compaction as compaction

    system, summary = "abcd", "abcdefgh"  # lens 4 and 8
    tails = ["abc", "abcdefg"]  # lens 3 and 7
    pending = "ab"
    estimated, count = compaction.estimate_assembled(
        system=system, summary_text=summary, tail_contents=tails, pending_text=pending
    )
    joined = "".join([system, summary, *tails, pending])
    expected_count = 1 + 1 + len(tails) + 1
    assert count == expected_count
    # compaction.py:228: canonical on the joined segments + framing + media.
    assert estimated == canonical(joined) + compaction.PER_MESSAGE_OVERHEAD_TOKENS * expected_count


def test_public_gateway_prompt_tokens_delegates() -> None:
    import tollms.api.public_gateway.service as public_gateway_service
    from tollms.services.gateway.adapters.base import ChatMessage
    from tollms.services.gateway.unified import UnifiedRequest

    unified = UnifiedRequest(
        endpoint="chat_completions",
        model_identifier="test/model",
        system="abcd",
        messages=[ChatMessage(role="user", content="abcdefgh")],
    )
    joined = "\n".join(m.content for m in unified.as_chat_messages())
    assert public_gateway_service._prompt_tokens(unified) == canonical(joined) == 3


def _zero_price_model() -> SimpleNamespace:
    return SimpleNamespace(
        input_price=Decimal(0),
        output_price=Decimal(0),
        cache_read_price=Decimal(0),
        cache_write_price=Decimal(0),
    )


def _usage_stub(**overrides: object) -> SimpleNamespace:
    base: dict[str, object] = {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "reasoning_tokens": 0,
        "text": "",
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_costing_finalize_falls_back_only_when_both_counters_missing() -> None:
    """Never-billed invariant: estimate fills in solely when BOTH are missing."""
    import tollms.services.gateway.costing as costing

    history_text = "abcd"  # canonical -> 1
    result = _usage_stub(text="abcdefgh")  # canonical -> 2
    tokens, total, _breakdown, estimated, _pin, _priced = costing.finalize(
        history_text, result, _zero_price_model(), None
    )
    assert estimated is True
    assert (tokens.prompt, tokens.completion) == (canonical(history_text), canonical("abcdefgh")) == (1, 2)
    assert total == 3


def test_costing_finalize_provider_counters_win() -> None:
    """Actual provider usage always wins over the estimate."""
    import tollms.services.gateway.costing as costing

    result = _usage_stub(prompt_tokens=10, completion_tokens=20, text="abcdefgh")
    tokens, total, _breakdown, estimated, _pin, _priced = costing.finalize(
        "abcd", result, _zero_price_model(), None
    )
    assert estimated is False
    assert (tokens.prompt, tokens.completion, total) == (10, 20, 30)
