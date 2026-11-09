"""KB retrieval eval harness (V2 Phase 4, 4.10): fixtures, no GraphRAG.

Lexical/vector retrieval quality on fixed fixtures: Recall@K, Precision@K,
MRR, citation accuracy (returned citations that are actually relevant), and
latency (mean/p50). Explicitly NOT GraphRAG (deferred per ADR-05): no
multi-hop traversal, no graph scoring — fixtures with multi-hop items are
rejected so they can trigger the revisit instead of silently scoring zero.

``score_one`` is pure (no I/O): the harness takes an injected ``retrieve``
callable returning ordered chunk-id lists, so evals run against fakes,
Qdrant-backed stores, or future API wiring unchanged.
"""

from __future__ import annotations

import logging
import statistics
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from tollms.core.exceptions import ValidationError

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class EvalItem:
    query: str
    relevant_chunk_ids: frozenset[str]
    multi_hop: bool = False  # rejected: GraphRAG deferred (ADR-05)

    def __post_init__(self) -> None:
        if not self.query.strip():
            raise ValidationError("eval item query must not be empty")
        if not self.relevant_chunk_ids:
            raise ValidationError("eval item needs at least one relevant chunk")


@dataclass
class ItemScore:
    query: str
    k: int
    recall_at_k: float
    precision_at_k: float
    reciprocal_rank: float
    citation_accuracy: float
    latency_ms: float
    returned: list[str] = field(default_factory=list)


@dataclass
class EvalReport:
    k: int
    n: int
    recall_at_k: float
    precision_at_k: float
    mrr: float
    citation_accuracy: float
    latency_mean_ms: float
    latency_p50_ms: float
    items: list[ItemScore] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "k": self.k, "n": self.n,
            "recall_at_k": round(self.recall_at_k, 4),
            "precision_at_k": round(self.precision_at_k, 4),
            "mrr": round(self.mrr, 4),
            "citation_accuracy": round(self.citation_accuracy, 4),
            "latency_mean_ms": round(self.latency_mean_ms, 2),
            "latency_p50_ms": round(self.latency_p50_ms, 2),
        }


def score_one(item: EvalItem, returned: list[str], k: int,
              latency_ms: float) -> ItemScore:
    """Pure per-item scoring (no I/O)."""
    if item.multi_hop:
        raise ValidationError(
            "multi-hop eval items require GraphRAG (deferred, ADR-05); "
            "not scored as retrieval")
    top = returned[:max(1, k)]
    hits = [cid for cid in top if cid in item.relevant_chunk_ids]
    denom = len(item.relevant_chunk_ids)
    recall = len(set(hits)) / denom if denom else 0.0
    precision = len(hits) / len(top) if top else 0.0
    rr = 0.0
    for rank, cid in enumerate(top, start=1):
        if cid in item.relevant_chunk_ids:
            rr = 1.0 / rank
            break
    cited = set(top) & set(item.relevant_chunk_ids)
    citation_acc = len(cited) / len(set(top)) if top else 0.0
    return ItemScore(query=item.query, k=k, recall_at_k=recall,
                     precision_at_k=precision, reciprocal_rank=rr,
                     citation_accuracy=citation_acc, latency_ms=latency_ms,
                     returned=list(top))


async def run_eval(
    items: list[EvalItem],
    retrieve: Callable[[str], Awaitable[list[str]]],
    *,
    k: int = 5,
) -> EvalReport:
    """Run fixtures through ``retrieve`` (query → ordered chunk ids)."""
    if not items:
        raise ValidationError("eval needs at least one fixture item")
    if k <= 0:
        raise ValidationError("k must be > 0")
    scored: list[ItemScore] = []
    for item in items:
        started = time.time()
        try:
            returned = await retrieve(item.query)
        except Exception as exc:
            logger.warning("eval retrieve failed for %r: %s", item.query, exc)
            returned = []
        scored.append(score_one(item, list(returned), k,
                                (time.time() - started) * 1000.0))
    n = len(scored)
    lat = [s.latency_ms for s in scored]
    return EvalReport(
        k=k, n=n,
        recall_at_k=sum(s.recall_at_k for s in scored) / n,
        precision_at_k=sum(s.precision_at_k for s in scored) / n,
        mrr=sum(s.reciprocal_rank for s in scored) / n,
        citation_accuracy=sum(s.citation_accuracy for s in scored) / n,
        latency_mean_ms=sum(lat) / n,
        latency_p50_ms=statistics.median(lat),
        items=scored)
