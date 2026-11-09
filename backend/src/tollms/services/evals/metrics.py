"""Per-case scoring + run rollups. Pure functions, no I/O."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

# 6.4 targets. DB CHECK (ck_eval_runs_target_type) stores all nine.
TARGET_TYPES = (
    "prompt_version",
    "agent_version",
    "retrieval_config",
    "model_behavior",
    "tool_execution",
    "ocr_quality",
    "retrieval_quality",
    "embedding_quality",
    "guardrail",
)


@dataclass(frozen=True)
class CaseScore:
    passed: bool
    score: float  # 0.0..1.0
    detail: dict[str, Any]


def _num(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def score_case(expected: dict[str, Any], actual: Any) -> CaseScore:
    """Score one item. ``expected`` carries the assertion, e.g.
    ``{"match": "exact", "value": "hi"}``,
    ``{"match": "contains", "value": "hi"}``,
    ``{"match": "gte", "value": 0.8}`` (actual numeric),
    ``{"match": "judge", "score": 0.9, "passed": true}`` (LLM-judge verdict
    supplied by the caller — never fabricated here).
    Unknown shapes fail closed (score 0, passed False)."""
    match = expected.get("match", "exact")
    if match == "exact":
        ok = (actual == expected.get("value"))
        return CaseScore(ok, 1.0 if ok else 0.0, {"match": match})
    if match == "contains":
        ok = str(expected.get("value", "")) in str(actual or "")
        return CaseScore(ok, 1.0 if ok else 0.0, {"match": match})
    if match == "gte":
        got, want = _num(actual), _num(expected.get("value"))
        if got is None or want is None or want == 0:
            return CaseScore(False, 0.0, {"match": match, "error": "non-numeric"})
        score = max(0.0, min(1.0, got / want))
        return CaseScore(got >= want, score, {"match": match, "got": got})
    if match == "judge":
        score = _num(expected.get("score"))
        if score is None:
            return CaseScore(False, 0.0, {"match": match, "error": "no judge score"})
        score = max(0.0, min(1.0, score))
        return CaseScore(bool(expected.get("passed", score >= 0.5)), score,
                         {"match": match})
    return CaseScore(False, 0.0, {"match": str(match), "error": "unknown-match"})


def aggregate(scores: list[CaseScore]) -> dict[str, Any]:
    """Run rollup: ``{pass_rate, avg_score, n}`` (ERD §29 aggregate shape)."""
    n = len(scores)
    if not n:
        return {"pass_rate": 0.0, "avg_score": 0.0, "n": 0}
    passed = sum(1 for s in scores if s.passed)
    return {
        "pass_rate": passed / n,
        "avg_score": sum(s.score for s in scores) / n,
        "n": n,
    }
