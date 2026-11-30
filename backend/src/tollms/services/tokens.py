"""Canonical token estimator (DUP-03 unification).

Single owner for the char/4 fallback used across KB chunking, gateway
costing, generation pricing, compaction budgeting, and prompt tests.
Estimates only — never billed: actual provider usage counters always win
and every caller falls back to this solely when both counters are missing.
"""

from __future__ import annotations


def estimate_tokens(text: str | None) -> int:
    """Char/4 floor estimate (codepoints, not bytes; tokenizer arrives later).

    ``len()`` counts Python codepoints, so CJK/emoji each count 1 per char
    (UTF-8 byte length would inflate them). ``None``/empty maps to 1 — never
    0, never a crash (strictly more fail-safe; non-None behavior unchanged).
    Pure floor approximation: unbiased for English prose, skews high for
    CJK/emoji-heavy text, which is the safe direction for compaction
    budgeting (over-estimating keeps context under the window).
    """
    return max(1, len(text or "") // 4)
