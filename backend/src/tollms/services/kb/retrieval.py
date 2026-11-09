"""KB retrieval engine (V2 Phase 4, 4.6/4.7): PG-first 5-step protocol.

ADR-17, exact order — client input is NEVER trusted as authorization:

1. Resolve authorized scope in PG (caller passes ``kb_ids`` already scoped
   by the feature service via ``knowledge_bases.owner_*`` + bindings).
2. Resolve the authorized chunk-ID set in PG (injected ``authorized_chunks``
   callable: ``SELECT id FROM kb_chunks WHERE doc_id IN (ready docs)``).
   Client filters (``page``, ``section``, ``doc_id``) may only NARROW this
   set; unknown keys → 422, never passed through.
3. Build the Qdrant filter server-side (tenant predicate + ID allow-list +
   model pin). The query embedding uses the KB's PINNED model
   (``resource_pin`` — never silent switch; mismatch → 422 via the store).
4. Validate results: membership + tenant match, else drop + security
   counter + fail the request closed (PG/Qdrant drift is never served).
5. Serve text from PG only (injected ``load_texts``) — never from payload.

``retrieve_test`` is the service behind
``POST /api/v1/kb/{id}/retrieve-test`` (perm-filtered: zero-retention
scopes need content-view perm or get refs only). Router wiring belongs to
the KB API scope; this function is the complete business logic.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from tollms.core.exceptions import ValidationError
from tollms.services.embeddings.types import EmbeddingModelInfo
from tollms.services.kb.qdrant_store import (
    QdrantStore, SearchResult, check_payload,
)
from tollms.services.observability import events as obs_events

logger = logging.getLogger(__name__)

# Client filters may only narrow within the PG-resolved set (step 2).
ALLOWED_FILTERS = frozenset({"page", "section", "doc_id"})
MAX_TOP_K = 50


@dataclass(frozen=True)
class RetrievalRequest:
    query: str
    kb_id: str
    top_k: int = 8
    score_threshold: float | None = None
    filters: dict[str, Any] = field(default_factory=dict)


@dataclass
class Citation:
    kb_id: str
    doc_id: str
    chunk_id: str
    chunk_no: int | None
    score: float
    page_no: int | None = None
    section: str | None = None
    text: str | None = None  # refs-only when content is not permitted

    def to_dict(self) -> dict[str, Any]:
        return {"kb_id": self.kb_id, "doc_id": self.doc_id,
                "chunk_id": self.chunk_id, "chunk_no": self.chunk_no,
                "score": self.score, "page_no": self.page_no,
                "section": self.section, "text": self.text}


@dataclass
class RetrievalResult:
    citations: list[Citation]
    latency_ms: float
    model_key: str
    refs_only: bool = False


def validate_filters(filters: dict[str, Any] | None) -> dict[str, Any]:
    """Unknown client filter keys → 422 (never passed to Qdrant)."""
    filters = dict(filters or {})
    unknown = sorted(set(filters) - ALLOWED_FILTERS)
    if unknown:
        raise ValidationError(
            f"unknown retrieval filters: {unknown}; allowed: "
            f"{sorted(ALLOWED_FILTERS)} (filters narrow only, never widen)")
    return {k: v for k, v in filters.items() if v is not None}


async def retrieve(
    req: RetrievalRequest,
    *,
    model: EmbeddingModelInfo,  # KB's PINNED model (resource_pin resolved by caller)
    collection: str,
    tenant: dict[str, str],  # e.g. {"user_id": ...} or {"org_id": ...}
    kb_ids: set[str],  # step 1: PG-resolved authorized KB set (must contain kb)
    authorized_chunks: Callable[[], Awaitable[dict[str, dict[str, Any]]]],
    # step 2+5: PG callables → {chunk_id: {doc_id, chunk_no, page, section}}
    # and {chunk_id: text}; narrowing filters applied inside PG by the caller.
    load_texts: Callable[[list[str]], Awaitable[dict[str, str]]],
    embed_query: Callable[[str], Awaitable[list[float]]],
    store: QdrantStore,
    trace_id: str | None = None,
) -> RetrievalResult:
    """Run the 5-step protocol; fail closed on any authz anomaly."""
    started = time.time()
    if not req.query.strip():
        raise ValidationError("query must not be empty")
    if req.kb_id not in kb_ids:
        # 404-oracle: cross-scope KB reads look like "not found", never 403.
        raise ValidationError(f"knowledge base {req.kb_id} not found")
    filters = validate_filters(req.filters)
    top_k = max(1, min(int(req.top_k or 8), MAX_TOP_K))

    # Step 2: authorized chunk-ID set from PG (server-side authz boundary).
    authorized = await authorized_chunks()
    if filters:
        authorized = {
            cid: meta for cid, meta in authorized.items()
            if all(str(meta.get(k) or "") == str(v) for k, v in filters.items())}
    if not authorized:
        return RetrievalResult(citations=[], latency_ms=_ms(started),
                               model_key=model.model_key)

    # Step 3: embed with the pinned model + search with the server filter.
    # The store enforces dims/pin (cross-space → 422, never silent switch).
    vector = await embed_query(req.query)
    from tollms.services.kb.qdrant_store import check_space

    check_space(collection, model, vector)
    allowed_ids = set(authorized)
    raw: SearchResult = await store.search(
        collection, vector, model=model, tenant=tenant,
        allowed_ids=allowed_ids, top_k=top_k,
        score_threshold=req.score_threshold)

    # Step 4: validate every point (membership + tenant); drift fails closed.
    valid = [p for p in raw.points
             if check_payload(p.payload, tenant=tenant,
                              allowed_ids=allowed_ids, model=model)]
    dropped = len(raw.points) - len(valid)
    if dropped:
        try:
            obs_events.incr_counter(
                "kb.retrieval.drift_dropped",
                {"kb_id": req.kb_id, "dropped": dropped})
        except Exception:
            pass
        logger.error("kb retrieval drift: %s/%s points failed validation",
                     dropped, len(raw.points))
        raise ValidationError(
            "retrieval validation failed: index drift detected; "
            "request refused (fail-closed)")

    # Step 5: text from PG only.
    texts = await load_texts([p.payload["chunk_id"] for p in valid])
    citations = []
    for p in valid:
        cid = str(p.payload["chunk_id"])
        meta = authorized.get(cid, {})
        text = texts.get(cid)
        if text is None:
            # PG row gone but point live: treat as unauthorized (fail-closed
            # read; the sweeper removes the orphan).
            logger.error("kb retrieval orphan point for vanished chunk %s", cid)
            raise ValidationError(
                "retrieval validation failed: chunk text missing; "
                "request refused (fail-closed)")
        citations.append(Citation(
            kb_id=req.kb_id, doc_id=str(p.payload.get("doc_id") or ""),
            chunk_id=cid, chunk_no=meta.get("chunk_no"), score=p.score,
            page_no=meta.get("page_no"), section=meta.get("section"),
            text=text))
    try:
        obs_events.emit(
            "kb.retrieval", trace_id=trace_id or "",
            kb_id=req.kb_id, citations=len(citations), model=model.model_key)
    except Exception:
        pass
    return RetrievalResult(citations=citations, latency_ms=_ms(started),
                           model_key=model.model_key)


def _ms(started: float) -> float:
    return (time.time() - started) * 1000.0


async def retrieve_test(
    req: RetrievalRequest,
    *,
    model: EmbeddingModelInfo,
    collection: str,
    tenant: dict[str, str],
    kb_ids: set[str],
    authorized_chunks: Callable[[], Awaitable[dict[str, dict[str, Any]]]],
    load_texts: Callable[[list[str]], Awaitable[dict[str, str]]],
    embed_query: Callable[[str], Awaitable[list[float]]],
    store: QdrantStore,
    can_view_content: bool = True,  # perm gate (zero-retention scopes)
    trace_id: str | None = None,
) -> RetrievalResult:
    """Perm-filtered retrieval probe for ``POST /api/v1/kb/{id}/retrieve-test``.

    Same 5-step path as ``retrieve``; callers WITHOUT content-view perm on a
    zero-retention scope get refs only (ids/scores, ``text=None``) — bodies
    are never written to logs, spans, or eval items there (ERD §zero-retention).
    """
    if not can_view_content:
        async def _refs_only(ids: list[str]) -> dict[str, str]:
            return {cid: "" for cid in ids}

        res = await retrieve(
            req, model=model, collection=collection, tenant=tenant,
            kb_ids=kb_ids,
            authorized_chunks=authorized_chunks, load_texts=_refs_only,
            embed_query=embed_query, store=store, trace_id=trace_id)
        for c in res.citations:
            c.text = None
        res.refs_only = True
        return res
    return await retrieve(
        req, model=model, collection=collection, tenant=tenant,
        kb_ids=kb_ids, authorized_chunks=authorized_chunks,
        load_texts=load_texts, embed_query=embed_query, store=store,
        trace_id=trace_id)
