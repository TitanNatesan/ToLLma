"""KB retrieval probe (PY-02 split, cluster KB-RETRIEVAL).

Perm-filtered retrieval probe: thin wrapper over the 5-step retrieval
engine (services/kb/*). Default transports resolve via the service facade
at call time so facade-level seam overrides (tests) win; unpatched they
are the same objects. No behavior change vs the former monolithic service.
"""

from __future__ import annotations

import logging
import uuid
from typing import TYPE_CHECKING, Any, Awaitable, Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

import tollms.api.kb.kbs as _kbs
from tollms.core.exceptions import ValidationError
from tollms.models.embedding_models import EmbeddingModel
from tollms.models.kb import DOC_READY, KbChunk, KbDocument
from tollms.services.embedding_mappings.mapping import collection_name_for
from tollms.services.embeddings.errors import EmbeddingModelUnavailableError
from tollms.services.kb import retrieval as retrieval_engine
from tollms.services.kb.qdrant_store import HttpQdrantStore, QdrantStore

if TYPE_CHECKING:  # pragma: no cover
    from tollms.services.embeddings.client import EmbdClient

logger = logging.getLogger(__name__)


def _can_view_kb_content(db: Session, kb, user_id: uuid.UUID) -> bool:
    """Refs-only gate: owners and org roots see text; other members see text
    unless a zero-retention policy applies to the scope (then refs only)."""
    if kb.owner_user_id is not None:
        return True
    import tollms.api.orgs.common.guards as _org_guards

    _org, mem = _org_guards._member_org(db, kb.owner_org_id, user_id)
    if mem.is_root:
        return True
    from tollms.api.privacy.service import is_zero_retention

    return not is_zero_retention(
        db, user_id, org_id=kb.owner_org_id, data_category="kb_content")


def _default_qdrant_store() -> QdrantStore:
    """Production vector transport (tests monkeypatch this seam)."""
    return HttpQdrantStore()


def _embd_client():
    """embd service client (server-side internal token, never browsers)."""
    from tollms.api.kb import service as _svc

    return _svc.EmbdClient()


def _embd_model_id(model: Any) -> str:
    """embd deployment id for the wire: raw HF id in ``deployment_ref``.

    The registry ``model_key`` is the sanitized collection/identity key;
    embd only serves raw deployment ids (404 MODEL_NOT_FOUND otherwise).
    """
    return getattr(model, "deployment_ref", None) or model.model_key


def _check_dims(model: Any, vectors: Any) -> None:
    """Dims guard on the embed response. Malformed shapes and mismatches map
    to generic MODEL_UNAVAILABLE (503): upstream/config detail stays in
    server logs, never in client errors."""
    dims = getattr(model, "dimensions", None)
    if not isinstance(dims, int) or isinstance(dims, bool):
        logger.warning("kb embed: registry dims missing for %r",
                       getattr(model, "model_key", "?"))
        raise EmbeddingModelUnavailableError("embedding service unavailable")
    if not isinstance(vectors, list) or not vectors:
        logger.warning("kb embed: malformed embeddings shape from %r",
                       getattr(model, "model_key", "?"))
        raise EmbeddingModelUnavailableError("embedding service unavailable")
    for v in vectors:
        if not isinstance(v, list) or len(v) != dims:
            got = len(v) if isinstance(v, list) else type(v).__name__
            logger.warning("kb embed: dims %s != registry dims %s (%r)", got,
                           dims, getattr(model, "model_key", "?"))
            raise EmbeddingModelUnavailableError("embedding service unavailable")


def _default_embed_query(
    model: Any,
) -> Callable[[str], Awaitable[list[float]]]:
    """Production query embedder (pinned model, fail-closed without embd)."""
    from tollms.api.kb import service as _svc

    client = _svc._embd_client()

    async def _embed(query: str) -> list[float]:
        res = await client.embed_texts(_embd_model_id(model), [query], kind="query")
        _check_dims(model, res.get("embeddings"))
        return res["embeddings"][0]

    return _embed


def _default_embed_batch(
    model: Any,
) -> Callable[[list[str]], Awaitable[list[list[float]]]]:
    """Production document embedder (pinned model, fail-closed without embd)."""
    from tollms.api.kb import service as _svc

    client = _svc._embd_client()

    async def _embed(texts: list[str]) -> list[list[float]]:
        res = await client.embed_texts(_embd_model_id(model), texts, kind="document")
        _check_dims(model, res.get("embeddings"))
        return res["embeddings"]

    return _embed


def retrieve_test(
    db: Session, kb_id: uuid.UUID, user_id: uuid.UUID, *,
    query: str, top_k: int = 8, score_threshold: float | None = None,
    filters: dict[str, Any] | None = None,
    can_view_content: bool | None = None,
    store: QdrantStore | None = None,
    embed_query: Callable[[str], Awaitable[list[float]]] | None = None,
) -> dict:
    """Perm-filtered retrieval probe (thin wrapper over the 5-step engine).

    Owner scope + 404-oracle via :func:`kbs.get_kb`; authorized chunk-ID set and
    text come from PG rows (ready docs only); unknown filters 422 inside the
    engine. ``can_view_content=None`` applies the zero-retention refs-only
    gate; tests force it explicitly.
    """
    from tollms.api.kb import service as _svc

    kb = _kbs.get_kb(db, kb_id, user_id)
    if can_view_content is None:
        can_view_content = _can_view_kb_content(db, kb, user_id)
    model_row = db.get(EmbeddingModel, kb.embedding_model_id)
    if model_row is None:
        raise ValidationError("kb embedding model is not configured")
    model = model_row  # registry row: model_key/dimensions/metric/is_active
    collection = collection_name_for(model.model_key)
    tenant = _kbs._kb_tenant(kb)
    kb_ids = {str(kb.id)}

    async def authorized_chunks() -> dict[str, dict[str, Any]]:
        rows = db.execute(
            select(KbChunk.id, KbChunk.doc_id, KbChunk.chunk_no,
                   KbChunk.metadata_).join(
                       KbDocument, KbChunk.doc_id == KbDocument.id).where(
                           KbDocument.kb_id == kb.id,
                           KbDocument.status == DOC_READY)).all()
        out: dict[str, dict[str, Any]] = {}
        for cid, doc_id, chunk_no, meta in rows:
            meta = dict(meta or {})
            out[str(cid)] = {
                "doc_id": str(doc_id), "chunk_id": str(cid),
                "chunk_no": chunk_no, "page": meta.get("page_no"),
                "page_no": meta.get("page_no"), "section": meta.get("section"),
            }
        return out

    async def load_texts(ids: list[str]) -> dict[str, str]:
        if not ids:
            return {}
        rows = db.execute(
            select(KbChunk.id, KbChunk.chars).where(
                KbChunk.id.in_([uuid.UUID(i) for i in ids]))).all()
        return {str(cid): chars for cid, chars in rows}

    req = retrieval_engine.RetrievalRequest(
        query=query, kb_id=str(kb.id), top_k=top_k,
        score_threshold=score_threshold, filters=dict(filters or {}))
    res = _kbs._run_capped(retrieval_engine.retrieve_test(
        req, model=model, collection=collection, tenant=tenant, kb_ids=kb_ids,
        authorized_chunks=authorized_chunks, load_texts=load_texts,
        embed_query=embed_query or _svc._default_embed_query(model),
        store=store or _svc._default_qdrant_store(),
        can_view_content=can_view_content),
        _svc.RETRIEVE_PROBE_TIMEOUT_S, "retrieve-test probe")
    return {"kb_id": str(kb.id),
            "citations": [c.to_dict() for c in res.citations],
            "latency_ms": res.latency_ms, "model_key": res.model_key,
            "refs_only": res.refs_only}
