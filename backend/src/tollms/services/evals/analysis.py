"""Run comparison + failure attribution. Pure functions, no I/O."""

from __future__ import annotations

from collections import Counter
from typing import Any


def compare_runs(base: dict[str, Any], candidate: dict[str, Any],
                 base_cases: list[dict[str, Any]] | None = None,
                 candidate_cases: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Aggregate deltas + per-case verdict flips (candidate vs base)."""
    out: dict[str, Any] = {
        "base": base, "candidate": candidate,
        "delta_pass_rate": (candidate.get("pass_rate") or 0.0)
        - (base.get("pass_rate") or 0.0),
        "delta_avg_score": (candidate.get("avg_score") or 0.0)
        - (base.get("avg_score") or 0.0),
        "verdict": "tie",
    }
    dp = out["delta_pass_rate"]
    out["verdict"] = "better" if dp > 0 else ("worse" if dp < 0 else "tie")
    if base_cases is not None and candidate_cases is not None:
        by_id = {c.get("item_id"): c for c in base_cases}
        flips = []
        for cand in candidate_cases:
            prev = by_id.get(cand.get("item_id"))
            if prev is None:
                continue
            if bool(prev.get("passed")) != bool(cand.get("passed")):
                flips.append({"item_id": cand.get("item_id"),
                              "base_passed": prev.get("passed"),
                              "candidate_passed": cand.get("passed")})
        out["flips"] = flips
        out["n_flips"] = len(flips)
    return out


def attribute_failures(failures: list[dict[str, Any]]) -> dict[str, Any]:
    """Attribution ledger: counts by error_code + top item ids per code."""
    counts: Counter[str] = Counter()
    examples: dict[str, list[Any]] = {}
    for fail in failures:
        code = str(fail.get("error_code") or "UNKNOWN")
        counts[code] += 1
        examples.setdefault(code, []).append(fail.get("item_id"))
    return {
        "total": len(failures),
        "by_code": dict(counts.most_common()),
        "examples": {k: v[:5] for k, v in examples.items()},
    }
