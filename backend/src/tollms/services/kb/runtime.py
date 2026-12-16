"""Services-layer KB runtime helpers: embeddings, Qdrant, retrieval, RAG.

Used by the durable agent/eval/KB workers without importing ``tollms.api``.
Production defaults are real (EmbdClient, HttpQdrantStore); tests patch the
module-level factory seams.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from typing import Any, Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.core.exceptions import ValidationError
from tollms.models.agents import Agent, AgentVersion
from tollms.models.embedding_models import EmbeddingModel
from tollms.models.kb import DOC_READY, KbChunk, KbDocument, KnowledgeBase
from tollms.models.organization import Membership, MembershipState
from tollms.services.embedding_mappings.mapping import collection_name_for
from tollms.services.embeddings import executor as embedding_executor
from tollms.services.kb import rag as rag_engine
from tollms.services.kb import retrieval as retrieval_engine
from tollms.services.kb.qdrant_store import HttpQdrantStore, QdrantStore

logger = logging.getLogger(__name__)

RETRIEVE_TIMEOUT_S = 120.0


def default_embd_client():
    from tollms.services.embeddings.client import EmbdClient

    return EmbdClient()


def default_qdrant_store() -> QdrantStore:
    return HttpQdrantStore()


def embd_model_id(model: Any) -> str:
    """embd wire id is deployment_ref or model_key (never bare key when ref)."""
    return embedding_executor.local_wire_model_id(model)


def check_dims(model: Any, vectors: Any) -> None:
    embedding_executor.check_dims(model, vectors)


def embed_texts_for_model(
    db: Session | None, model: Any, texts: list[str], *,
    kind: str = "document", client: Any = None,
) -> list[list[float]]:
    """Synchronous shared-executor call on the pinned model (fail-closed)."""
    return embedding_executor.embed_texts_sync(
        db, model, list(texts), kind=kind, client=client)


def embed_query_for_model(
    model: Any, *, db: Session | None = None, client: Any = None,
) -> Callable[[str], Awaitable[list[float]]]:
    return embedding_executor.embed_query_factory(db, model, client=client)


def embed_batch_for_model(
    model: Any, *, db: Session | None = None, client: Any = None,
) -> Callable[[list[str]], Awaitable[list[list[float]]]]:
    return embedding_executor.embed_batch_factory(
        db, model, kind="document", client=client)


def kb_tenant(kb: KnowledgeBase) -> dict[str, str]:
    if kb.owner_user_id is not None:
        return {"user_id": str(kb.owner_user_id), "org_id": ""}
    return {"org_id": str(kb.owner_org_id), "user_id": ""}


def _zero_retention_policy(
    db: Session, *, user_id: uuid.UUID | None, org_id: uuid.UUID | None,
    category: str,
) -> bool:
    try:
        from tollms.models.privacy import RetentionPolicy

        conditions = [
            RetentionPolicy.is_deleted.is_(False),
            RetentionPolicy.zero_retention.is_(True),
            RetentionPolicy.data_category == category,
        ]
        scopes = []
        if user_id is not None:
            scopes.append((RetentionPolicy.user_id == user_id)
                          & RetentionPolicy.org_id.is_(None))
        if org_id is not None:
            scopes.append(RetentionPolicy.org_id == org_id)
        if not scopes:
            return False
        cond = scopes[0]
        for extra in scopes[1:]:
            cond = cond | extra
        return db.scalar(select(RetentionPolicy.id).where(*conditions, cond).limit(1)) is not None
    except Exception:
        logger.warning("kb zero-retention check failed (fail-open)", exc_info=True)
        return False


def can_view_kb_content(db: Session, kb: KnowledgeBase,
                        user_id: uuid.UUID | None) -> bool:
    """Mirror retrieval-probe content gate without importing api."""
    if kb.owner_user_id is not None:
        return user_id is not None and kb.owner_user_id == user_id
    if kb.owner_org_id is None or user_id is None:
        return False
    try:
        member = db.scalar(select(Membership).where(
            Membership.org_id == kb.owner_org_id,
            Membership.user_id == user_id,
            Membership.is_deleted.is_(False),
            Membership.state == MembershipState.ACTIVE.value,
        ).limit(1))
    except Exception:
        return False
    if member is None:
        return False
    if getattr(member, "is_root", False):
        return True
    return not _zero_retention_policy(
        db, user_id=user_id, org_id=kb.owner_org_id, category="kb_content")


def _run_coro(coro: Awaitable[Any], timeout_s: float,
              step: str) -> Any:
    try:
        return asyncio.run(asyncio.wait_for(coro, timeout_s))
    except TimeoutError as exc:
        raise ValidationError(f"{step} timed out after {timeout_s:g}s") from exc


def _authorized_chunks(db: Session, kb_id: uuid.UUID) -> dict[str, dict[str, Any]]:
    rows = db.execute(
        select(KbChunk.id, KbChunk.doc_id, KbChunk.chunk_no, KbChunk.metadata_)
        .join(KbDocument, KbChunk.doc_id == KbDocument.id)
        .where(KbDocument.kb_id == kb_id,
               KbDocument.status == DOC_READY)).all()
    out: dict[str, dict[str, Any]] = {}
    for cid, doc_id, chunk_no, meta in rows:
        meta = dict(meta or {})
        out[str(cid)] = {
            "doc_id": str(doc_id), "chunk_id": str(cid), "chunk_no": chunk_no,
            "page": meta.get("page_no"), "page_no": meta.get("page_no"),
            "section": meta.get("section"),
        }
    return out


def _load_texts(db: Session, ids: list[str]) -> dict[str, str]:
    if not ids:
        return {}
    rows = db.execute(
        select(KbChunk.id, KbChunk.chars).where(
            KbChunk.id.in_([uuid.UUID(i) for i in ids]))).all()
    return {str(cid): chars for cid, chars in rows}


def _retrieval_params(kb: KnowledgeBase, *, top_k: int | None,
                      score_threshold: float | None,
                      filters: dict[str, Any] | None) -> tuple[int, Any, dict]:
    config = dict(kb.retrieval_config or {})
    effective_top_k = int(top_k if top_k is not None
                          else config.get("top_k", 8) or 8)
    effective_threshold = (
        score_threshold if score_threshold is not None
        else config.get("score_threshold"))
    effective_filters = dict(config.get("filters") or {})
    effective_filters.update(dict(filters or {}))
    return effective_top_k, effective_threshold, effective_filters


async def retrieve_kb_async(
    db: Session, kb: KnowledgeBase, query: str, *,
    user_id: uuid.UUID | None = None, top_k: int | None = None,
    score_threshold: float | None = None, filters: dict[str, Any] | None = None,
    can_view_content: bool | None = None, store: QdrantStore | None = None,
    embed_query: Callable[[str], Awaitable[list[float]]] | None = None,
    trace_id: str | None = None,
) -> dict[str, Any]:
    """Async form of one KB retrieval through the canonical 5-step engine."""
    model = db.get(EmbeddingModel, kb.embedding_model_id)
    if model is None:
        raise ValidationError("kb embedding model is not configured")
    if can_view_content is None:
        can_view_content = can_view_kb_content(db, kb, user_id)
    collection = collection_name_for(model.model_key)
    tenant = kb_tenant(kb)
    kb_ids = {str(kb.id)}
    effective_top_k, effective_threshold, effective_filters = _retrieval_params(
        kb, top_k=top_k, score_threshold=score_threshold, filters=filters)

    async def authorized_chunks() -> dict[str, dict[str, Any]]:
        return _authorized_chunks(db, kb.id)

    async def load_texts(ids: list[str]) -> dict[str, str]:
        return _load_texts(db, ids)

    req = retrieval_engine.RetrievalRequest(
        query=query, kb_id=str(kb.id), top_k=effective_top_k,
        score_threshold=effective_threshold, filters=effective_filters)
    if embed_query is None:
        try:
            embed_query = embed_query_for_model(model, db=db)
        except TypeError:
            embed_query = embed_query_for_model(model)
    res = await retrieval_engine.retrieve_test(
        req, model=model, collection=collection, tenant=tenant,
        kb_ids=kb_ids, authorized_chunks=authorized_chunks,
        load_texts=load_texts,
        embed_query=embed_query,
        store=store or default_qdrant_store(),
        can_view_content=bool(can_view_content), trace_id=trace_id)
    return {
        "kb_id": str(kb.id),
        "citations": [c.to_dict() for c in res.citations],
        "latency_ms": res.latency_ms,
        "model_key": res.model_key,
        "refs_only": res.refs_only,
    }


def retrieve_kb(
    db: Session, kb: KnowledgeBase, query: str, *,
    user_id: uuid.UUID | None = None, top_k: int | None = None,
    score_threshold: float | None = None, filters: dict[str, Any] | None = None,
    can_view_content: bool | None = None, store: QdrantStore | None = None,
    embed_query: Callable[[str], Awaitable[list[float]]] | None = None,
    trace_id: str | None = None,
) -> dict[str, Any]:
    """Sync wrapper over :func:`retrieve_kb_async` (worker/eval callers)."""
    return _run_coro(
        retrieve_kb_async(
            db, kb, query, user_id=user_id, top_k=top_k,
            score_threshold=score_threshold, filters=filters,
            can_view_content=can_view_content, store=store,
            embed_query=embed_query, trace_id=trace_id),
        RETRIEVE_TIMEOUT_S, "kb retrieval")


def retrieve_and_assemble_for_agent(
    db: Session, agent_version_id: uuid.UUID, query: str, *,
    actor_user_id: uuid.UUID | None, trace_id: str | None,
    max_tokens: int = 4000, store: QdrantStore | None = None,
    embed_query_factory: Callable[[Any], Callable[[str], Awaitable[list[float]]]] | None = None,
) -> dict[str, Any]:
    """Agent run-start KB retrieval: pins -> canonical retrieval -> RAG assembly.

    Returns refs-only metadata (never persisted chunk text); context text is
    returned for the in-memory model prompt only and is suppressed on
    zero-retention refs-only scopes.
    """
    from tollms.services.agents import retrieval as agent_retrieval

    resolved = agent_retrieval.resolve_agent_retrieval(db, agent_version_id)
    pins = resolved.get("kb_pins") or []
    if not pins:
        return {"context": "", "refs": [], "chunks": 0, "latency_ms": 0.0,
                "errors": [], "refs_only": False, "attribution": []}
    # PG-first KB selection (rag.select_kbs): bindings must be owned in the
    # agent's owner scope; never widen beyond bound ∩ owned.
    version_row = db.get(AgentVersion, agent_version_id)
    agent = db.get(Agent, version_row.agent_id) if version_row is not None else None
    if agent is None:
        return {"context": "", "refs": [], "chunks": 0, "latency_ms": 0.0,
                "errors": [], "refs_only": False, "attribution": []}
    owner_cond = (
        KnowledgeBase.owner_user_id == agent.owner_user_id
        if agent.owner_user_id is not None
        else KnowledgeBase.owner_org_id == agent.owner_org_id
    )
    owned_ids = {
        str(kb_id) for kb_id in db.scalars(
            select(KnowledgeBase.id).where(
                owner_cond, KnowledgeBase.is_deleted.is_(False)))
    }
    bound_ids = {str(pin["kb_id"]) for pin in pins if pin.get("kb_id")}
    selection = rag_engine.select_kbs(
        list(bound_ids), bound_kb_ids=bound_ids, owned_kb_ids=owned_ids)
    allowed_ids = set(selection.kb_ids)
    if selection.dropped:
        logger.info("agent retrieval dropped %d unowned KB bindings",
                    len(selection.dropped))
    requests: list[retrieval_engine.RetrievalRequest] = []
    kb_by_id: dict[str, KnowledgeBase] = {}
    for pin in pins:
        if str(pin.get("kb_id")) not in allowed_ids:
            continue
        try:
            kb_id = uuid.UUID(str(pin["kb_id"]))
        except (ValueError, TypeError):
            continue
        kb = db.get(KnowledgeBase, kb_id)
        if kb is None or kb.is_deleted:
            continue
        kb_by_id[str(kb.id)] = kb
        cfg = dict(kb.retrieval_config or {})
        cfg.update(dict(pin.get("retrieval_override") or {}))
        requests.append(retrieval_engine.RetrievalRequest(
            query=query, kb_id=str(kb.id),
            top_k=int(cfg.get("top_k", 8) or 8),
            score_threshold=cfg.get("score_threshold"),
            filters=dict(cfg.get("filters") or {})))
    if not requests:
        return {"context": "", "refs": [], "chunks": 0, "latency_ms": 0.0,
                "errors": [], "refs_only": False, "attribution": []}
    refs_only = False
    raw_refs: list[dict[str, Any]] = []
    errors: list[str] = []

    async def retrieve_one(req: retrieval_engine.RetrievalRequest):
        nonlocal refs_only
        kb = kb_by_id[req.kb_id]
        can_view = can_view_kb_content(db, kb, actor_user_id)
        out = await retrieve_kb_async(
            db, kb, req.query, user_id=actor_user_id, top_k=req.top_k,
            score_threshold=req.score_threshold, filters=req.filters,
            can_view_content=can_view, store=store,
            embed_query=(embed_query_factory(db.get(EmbeddingModel, kb.embedding_model_id))
                         if embed_query_factory is not None else None),
            trace_id=trace_id)
        if out.get("refs_only"):
            refs_only = True
        texts = {c["chunk_id"]: (c.get("text") or "")
                 for c in out["citations"] if c.get("text") is not None}
        cites = [
            retrieval_engine.Citation(
                kb_id=c["kb_id"], doc_id=c["doc_id"], chunk_id=c["chunk_id"],
                chunk_no=c.get("chunk_no"), score=float(c.get("score") or 0.0),
                page_no=c.get("page_no"), section=c.get("section"),
                text=c.get("text"))
            for c in out["citations"]
        ]
        for c in out["citations"]:
            raw_refs.append({k: v for k, v in c.items() if k != "text"})
        return cites, texts

    async def _assemble():
        return await rag_engine.retrieve_and_assemble(
            requests, retrieve_one=retrieve_one,
            max_tokens=max_tokens, trace_id=trace_id)

    try:
        ctx, meta = _run_coro(_assemble(), RETRIEVE_TIMEOUT_S, "kb rag")
    except Exception as exc:
        logger.warning("agent retrieval failed: %s", exc)
        errors.append(str(exc)[:200])
        return {"context": "", "refs": raw_refs, "chunks": 0,
                "latency_ms": 0.0, "errors": errors, "refs_only": refs_only,
                "attribution": []}
    errors.extend(meta.get("kb_errors") or [])
    refs = []
    seen: set[str] = set()
    for ref in raw_refs:
        cid = str(ref.get("chunk_id") or "")
        if cid and cid not in seen:
            seen.add(cid)
            refs.append(ref)
    context = "" if refs_only else (ctx.text or "")
    attribution: list[dict[str, Any]] = []
    try:
        counts: dict[str, dict[str, Any]] = {}
        for cite in ctx.used:
            kb = kb_by_id.get(str(cite.kb_id))
            if kb is None:
                continue
            model_row = db.get(EmbeddingModel, kb.embedding_model_id)
            key = model_row.model_key if model_row is not None else "unknown"
            entry = counts.setdefault(key, {
                "model_key": key, "chunks": 0,
                "price_per_million": (
                    model_row.price_per_million if model_row is not None else None),
            })
            entry["chunks"] += 1
        total_used = sum(entry["chunks"] for entry in counts.values())
        for entry in counts.values():
            tokens = (round(ctx.tokens * entry["chunks"] / total_used)
                      if total_used else 0)
            attr = rag_engine.attribute_usage(
                model_key=entry["model_key"], tokens=tokens,
                chunks_used=entry["chunks"], chunks_excluded=ctx.excluded,
                price_per_million=entry["price_per_million"])
            attribution.append({
                "model_key": attr.model_key,
                "retrieval_tokens": attr.retrieval_tokens,
                "chunks_used": attr.chunks_used,
                "chunks_excluded": attr.chunks_excluded,
                "cost_usd": str(attr.cost_usd),
                "price_source": attr.price_source,
            })
    except Exception:
        logger.warning("agent retrieval usage attribution failed", exc_info=True)
    return {
        "context": context,
        "refs": refs,
        "chunks": len(ctx.used),
        "latency_ms": float(meta.get("latency_ms") or 0.0),
        "errors": errors,
        "refs_only": refs_only,
        "attribution": attribution,
    }
