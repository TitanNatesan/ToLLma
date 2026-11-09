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


def get_trace(fetch_trace, fetch_spans, trace_id: str) -> dict[str, Any] | None:
    """Fetch header + spans via injected callables, return tree (or None)."""
    trace = fetch_trace(trace_id)
    if trace is None:
        return None
    spans = fetch_spans(trace_id)
    return {"trace": trace,
            "spans": [n.to_dict() for n in build_tree(list(spans))],
            "span_count": len(spans)}
