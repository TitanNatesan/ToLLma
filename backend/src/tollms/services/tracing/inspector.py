"""Trace inspector reads (6.7). Pure assembly over injected fetch callables."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class SpanTree:
    span: dict[str, Any]
    children: list["SpanTree"] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {"span": self.span,
                "children": [c.to_dict() for c in self.children]}


def build_tree(spans: list[dict[str, Any]]) -> list[SpanTree]:
    """Assemble parent_span_id forest. Orphans attach at root (never drop)."""
    nodes = {s["span_id"]: SpanTree(span=s) for s in spans
             if s.get("span_id")}
    roots: list[SpanTree] = []
    for node in nodes.values():
        parent = node.span.get("parent_span_id")
        if parent and parent in nodes and parent != node.span["span_id"]:
            nodes[parent].children.append(node)
        else:
            roots.append(node)
    return roots


# Read-side redaction (defense in depth): only these refs may leave via
# the inspector. Bodies live in PromptLog — a legacy/dirty row carrying
# content keys never survives this filter, even if the write-time
# ``sanitize_span`` gate was bypassed.
SAFE_SPAN_KEYS = frozenset({
    "span_id", "trace_id", "parent_span_id", "kind", "latency_ms",
    "tokens", "cost_usd", "error_code", "prompt_log_id",
    "started_at", "finished_at",
})


def scrub_span(span: dict[str, Any]) -> dict[str, Any]:
    """Project one span onto the safe ref columns (drop body-ish keys)."""
    return {k: v for k, v in span.items() if k in SAFE_SPAN_KEYS}


def get_trace(fetch_trace, fetch_spans, trace_id: str) -> dict[str, Any] | None:
    """Fetch header + spans via injected callables, return tree (or None)."""
    trace = fetch_trace(trace_id)
    if trace is None:
        return None
    spans = [scrub_span(dict(s)) for s in fetch_spans(trace_id)]
    return {"trace": trace,
            "spans": [n.to_dict() for n in build_tree(list(spans))],
            "span_count": len(spans)}
