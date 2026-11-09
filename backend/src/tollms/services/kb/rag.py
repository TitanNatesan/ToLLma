"""RAG execution engine (V2 Phase 4, 4.8): KB selection → retrieve → guard.

Composes the retrieval engine with gateway/conversation execution:

* KB selection: resolve the agent-version bindings (or direct KB ids) to an
  authorized set; unbound/foreign KBs are dropped (never widened).
* Context assembly: score-ordered, token-budgeted selection with per-chunk
  guardrail screening (deterministic redaction of secret shapes; injected
  ``screen`` hook for policy blocks).
* Usage/cost attribution: retrieval tokens × registry ``price_per_million``
  → Decimal cost + span/event observability (ids only, never bodies).

No network, no DB here: retrieval/guardrail/cost inputs are injected, so
this engine unit-tests hermetically and the gateway wires real callables.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Awaitable, Callable

from tollms.core.exceptions import ValidationError
from tollms.services.kb.chunking import estimate_tokens
from tollms.services.kb.retrieval import Citation, RetrievalRequest
from tollms.services.observability import events as obs_events
from tollms.services.observability.spans import new_span

logger = logging.getLogger(__name__)

_D = Decimal


@dataclass(frozen=True)
class RagSelection:
    kb_ids: list[str]  # authorized, binding-narrowed KB set
    dropped: list[str] = field(default_factory=list)  # requested but not allowed


def select_kbs(
    requested: list[str],
    *,
    bound_kb_ids: set[str] | None,  # agent_version bindings; None = direct mode
    owned_kb_ids: set[str],  # PG-resolved scope set (step 1)
) -> RagSelection:
    """Narrow requested KBs to authorized ones (bindings ∩ ownership)."""
    allowed = (bound_kb_ids & owned_kb_ids) if bound_kb_ids is not None else owned_kb_ids
    wanted = list(dict.fromkeys(requested))  # dedupe, keep order
    kept = [k for k in wanted if k in allowed]
    dropped = [k for k in wanted if k not in allowed]
    if dropped:
        logger.info("rag dropped %d unauthorized KB requests", len(dropped))
    return RagSelection(kb_ids=kept, dropped=dropped)


@dataclass
class AssembledContext:
    text: str  # prompt-ready context block
    used: list[Citation]  # citations actually included (attribution)
    excluded: int  # citations dropped by budget/guardrails
    tokens: int  # estimated tokens in ``text``
    truncated: bool


def screen_text(text: str) -> str:
    """Deterministic guardrail: redact secret shapes from retrieved content."""
    from tollms.services.guardrails import deterministic as det_engine

    return det_engine.redact_text(text or "")


async def assemble_context(
    citations: list[Citation],
    texts: dict[str, str],
    *,
    max_tokens: int = 4000,
    screen: Callable[[str], Awaitable[str] | str] | None = None,
) -> AssembledContext:
    """Score-ordered, token-budgeted assembly with guardrail screening."""
    if max_tokens <= 0:
        raise ValidationError("max_tokens must be > 0")
    ordered = sorted(citations, key=lambda c: c.score, reverse=True)
    parts, used, excluded, tokens = [], [], 0, 0
    for cite in ordered:
        raw = texts.get(cite.chunk_id, "") or ""
        if not raw.strip():
            excluded += 1
            continue
        screened = screen(raw) if screen is not None else screen_text(raw)
        if hasattr(screened, "__await__"):
            screened = await screened  # type: ignore[no-redef]
        screened = (screened or "").strip()
        if not screened:
            excluded += 1  # policy-hooked or empty after screening
            continue
        cost = estimate_tokens(screened)
        if tokens + cost > max_tokens and used:
            excluded += len(ordered) - len(used) - excluded
            return AssembledContext(
                text="\n\n---\n\n".join(parts), used=used,
                excluded=excluded, tokens=tokens, truncated=True)
        header = f"[kb={cite.kb_id} doc={cite.doc_id} chunk={cite.chunk_id}]"
        parts.append(f"{header}\n{screened}")
        tokens += cost + estimate_tokens(header)
        used.append(cite)
    return AssembledContext(
        text="\n\n---\n\n".join(parts), used=used,
        excluded=excluded, tokens=tokens, truncated=False)


@dataclass(frozen=True)
class RagAttribution:
    model_key: str
    retrieval_tokens: int
    chunks_used: int
    chunks_excluded: int
    cost_usd: Decimal
    price_source: str  # "registry" | "unknown"


def attribute_usage(
    *, model_key: str, tokens: int, chunks_used: int, chunks_excluded: int,
    price_per_million: Any | None,
) -> RagAttribution:
    """Usage/cost attribution for one retrieval pass (Decimal, auditable)."""
    if price_per_million is None:
        return RagAttribution(model_key, tokens, chunks_used, chunks_excluded,
                              _D("0"), "unknown")
    try:
        cost = (_D(str(price_per_million)) * _D(tokens)) / _D(1_000_000)
    except Exception:
        cost = _D("0")
    return RagAttribution(model_key, tokens, chunks_used, chunks_excluded,
                          cost, "registry")


async def retrieve_and_assemble(
    requests: list[RetrievalRequest],
    *,
    retrieve_one: Callable[[RetrievalRequest], Awaitable[tuple[list[Citation], dict[str, str]]]],
    max_tokens: int = 4000,
    trace_id: str | None = None,
) -> tuple[AssembledContext, dict[str, Any]]:
    """Fan-out retrieval over selected KBs → one guarded, budgeted context."""
    span = new_span(trace_id)
    started = time.time()
    all_cites: list[Citation] = []
    all_texts: dict[str, str] = {}
    errors: list[str] = []
    for req in requests:
        try:
            cites, texts = await retrieve_one(req)
            all_cites.extend(cites)
            all_texts.update(texts)
        except Exception as exc:  # partial failure: one KB never kills RAG
            errors.append(f"{req.kb_id}: {str(exc)[:200]}")
            logger.warning("rag retrieval failed for kb %s: %s", req.kb_id, exc)
    # Dedupe by chunk (multi-KB overlap), keep best score.
    best: dict[str, Citation] = {}
    for c in all_cites:
        if c.chunk_id not in best or c.score > best[c.chunk_id].score:
            best[c.chunk_id] = c
    ctx = await assemble_context(list(best.values()), all_texts,
                                 max_tokens=max_tokens)
    latency_ms = (time.time() - started) * 1000.0
    try:
        obs_events.emit(
            "kb.rag_assembled", trace_id=span.trace_id,
            chunks_used=len(ctx.used), chunks_excluded=ctx.excluded,
            tokens=ctx.tokens, latency_ms=round(latency_ms, 1),
            errors=len(errors))
    except Exception:
        pass
    meta = {"trace_id": span.trace_id, "latency_ms": round(latency_ms, 1),
            "kb_errors": errors, "citations": [c.to_dict() for c in ctx.used]}
    return ctx, meta
