"""Embedding/retrieval quality eval (6.6): Recall@K / Precision@K / MRR /
NDCG / latency / throughput / cost over fixtures; Qwen-default vs
configured-model comparison. Comparison NEVER auto-replaces a user model:
the output is a recommendation object with ``requires_explicit_opt_in``
always true and the pinned model untouched (caller mutates nothing).
"""

from __future__ import annotations

import math
from typing import Any


def _at_k(ranked: list[str], relevant: set[str], k: int) -> list[str]:
    return ranked[:max(0, k)]


def recall_at_k(ranked: list[str], relevant: set[str], k: int) -> float:
    if not relevant:
        return 1.0
    hit = len(set(_at_k(ranked, relevant, k)) & relevant)
    return hit / len(relevant)


def precision_at_k(ranked: list[str], relevant: set[str], k: int) -> float:
    top = _at_k(ranked, relevant, k)
    if not top:
        return 0.0
    return len(set(top) & relevant) / len(top)


def reciprocal_rank(ranked: list[str], relevant: set[str]) -> float:
    for i, doc_id in enumerate(ranked, 1):
        if doc_id in relevant:
            return 1.0 / i
    return 0.0


def ndcg_at_k(ranked: list[str], relevant: set[str], k: int) -> float:
    top = _at_k(ranked, relevant, k)
    dcg = sum(1.0 / math.log2(i + 2) for i, doc_id in enumerate(top)
              if doc_id in relevant)
    ideal = sum(1.0 / math.log2(i + 2) for i in range(min(len(relevant), len(top))))
    return dcg / ideal if ideal else 1.0


def evaluate_retrieval_case(ranked_ids: list[str], relevant_ids: list[str],
                            ks: tuple[int, ...] = (1, 5, 10),
                            latency_ms: float | None = None,
                            cost_usd: float | None = None) -> dict[str, Any]:
    """Per-case retrieval bundle for one fixture query."""
    relevant = set(relevant_ids)
    out: dict[str, Any] = {"mrr": reciprocal_rank(ranked_ids, relevant)}
    for k in ks:
        out[f"recall@{k}"] = recall_at_k(ranked_ids, relevant, k)
        out[f"precision@{k}"] = precision_at_k(ranked_ids, relevant, k)
        out[f"ndcg@{k}"] = ndcg_at_k(ranked_ids, relevant, k)
    if latency_ms is not None:
        out["latency_ms"] = latency_ms
    if cost_usd is not None:
        out["cost_usd"] = cost_usd
    out["passed"] = out.get("recall@5", 0.0) >= 0.5
    out["score"] = out["mrr"]
    return out


def _p50(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, len(ordered) // 2)]


def aggregate_retrieval(cases: list[dict[str, Any]],
                        elapsed_ms: float | None = None) -> dict[str, Any]:
    """Corpus rollup: mean metrics + latency p50/mean + throughput + cost."""
    n = len(cases)
    if not n:
        return {"n": 0, "pass_rate": 0.0}
    keys = [k for k in cases[0] if k.startswith(("recall@", "precision@",
                                                 "ndcg@", "mrr"))]
    agg: dict[str, Any] = {
        k: sum(c.get(k, 0.0) for c in cases) / n for k in keys}
    lat = [c["latency_ms"] for c in cases if c.get("latency_ms") is not None]
    if lat:
        agg["latency_mean_ms"] = sum(lat) / len(lat)
        agg["latency_p50_ms"] = _p50(lat)
    if elapsed_ms:
        agg["throughput_qps"] = n / (elapsed_ms / 1000.0) if elapsed_ms > 0 else 0.0
    costs = [c["cost_usd"] for c in cases if c.get("cost_usd") is not None]
    if costs:
        agg["total_cost_usd"] = sum(costs)
    agg["n"] = n
    agg["pass_rate"] = sum(1 for c in cases if c.get("passed")) / n
    return agg


def describe_model_slot(platform_default: str, configured: str | None) -> dict[str, str]:
    """Record which model served a run: platform default (Qwen) vs the
    caller-configured model. Read-only bookkeeping — never resolves or
    mutates the pin (resolution stays in the embeddings engine)."""
    return {"platform_default": platform_default,
            "configured": configured or platform_default,
            "served_by": "configured" if configured else "platform_default"}


def compare_models(baseline: dict[str, Any], candidate: dict[str, Any],
                   baseline_model: str, candidate_model: str,
                   metric: str = "mrr") -> dict[str, Any]:
    """Head-to-head on one aggregate metric. Returns a RECOMMENDATION —
    never touches any registry pin; applying it requires an explicit,
    separate opt-in call by the user (no auto-replace path exists here)."""
    delta = (candidate.get(metric) or 0.0) - (baseline.get(metric) or 0.0)
    return {
        "baseline_model": baseline_model,
        "candidate_model": candidate_model,
        "metric": metric,
        "baseline": baseline.get(metric),
        "candidate": candidate.get(metric),
        "delta": delta,
        "recommended_model": candidate_model if delta > 0 else baseline_model,
        "requires_explicit_opt_in": True,
        "auto_replace": False,
        "note": "recommendation only: user models are never auto-replaced; "
                "apply via an explicit model-pin change.",
    }
