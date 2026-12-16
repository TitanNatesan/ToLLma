"""Neutral memory runtime: scope model resolution, Qdrant vector recall, lexical fallback.

Services layer (no ``tollms.api`` imports) shared by the memory API and the
agent run memory hook/worker. Authorization happens in PG BEFORE any vector
call:

1. Caller scope/auth is enforced by the feature service (API 404-oracle /
   agent hook owner-scoped config); this module only queries the single
   ``(scope_type, scope_id)`` predicate, active + non-expired facts, and the
   sensitive/consent gate in SQL (plus a Python backstop).
2. If any indexed mapping exists for authorized facts but the scope's pinned
   model is missing/inactive or Qdrant/embedding fails, recall fails closed
   (explicit error, never a silent model switch). If indexed mappings exist
   for a different model than the current pin, recall also fails closed.
3. If NO indexed mappings exist for authorized facts, lexical token-overlap
   fallback is preserved so newly created facts remain recallable before the
   durable worker indexes them (documented fallback, never used once indexed
   mappings exist).
4. Zero-retention scopes return refs only (``content=None``,
   ``refs_only=True``); content is decrypted in memory only for ranking and
   never logged/persisted.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from tollms.core.crypto import decrypt
from tollms.core.exceptions import (
    ApplicationException,
    ServiceUnavailableError,
    ValidationError,
)
from tollms.models.embedding_mappings import MemoryFactEmbedding
from tollms.models.embedding_models import EmbeddingModel
from tollms.models.memory import ACTIVE, AGENT, ORG, USER, MemoryFact
from tollms.services.embedding_mappings.mapping import collection_name_for
from tollms.services.embeddings import executor as embedding_executor
from tollms.services.embeddings.errors import EmbeddingModelUnavailableError
from tollms.services.kb.qdrant_store import (
    QdrantStore,
    check_memory_payload,
    check_space,
)

logger = logging.getLogger(__name__)


def default_qdrant_store() -> QdrantStore:
    from tollms.services.kb import qdrant_store as store_mod

    return store_mod.HttpQdrantStore()


def require_servable_model(row: EmbeddingModel | None, *, context: str) -> EmbeddingModel:
    if row is None:
        raise ValidationError(f"{context}: embedding model pin not found")
    if not row.is_active or row.dimensions is None:
        raise EmbeddingModelUnavailableError(
            f"{context}: embedding model {row.model_key!r} is not servable")
    return row


def resolve_scope_model(
    db: Session, scope_type: str, scope_id: uuid.UUID,
) -> EmbeddingModel:
    """Resolve one scope's servable embedding model pin (fail closed)."""
    from tollms.core.config import get_settings

    if scope_type == AGENT:
        from tollms.models.agents import Agent, AgentVersion

        agent = db.get(Agent, scope_id)
        if agent is not None and agent.active_version_id is not None:
            version = db.get(AgentVersion, agent.active_version_id)
            mem = (version.memory_config or {}) if version else {}
            model_id = mem.get("embedding_model_id")
            if model_id is not None:
                try:
                    row = db.get(EmbeddingModel, uuid.UUID(str(model_id)))
                except (ValueError, TypeError):
                    row = None
                return require_servable_model(
                    row, context="memory embedding model pin")
    default_key = get_settings().embedding_platform_default
    row = db.scalar(
        select(EmbeddingModel).where(EmbeddingModel.model_key == default_key))
    return require_servable_model(row, context="platform default embedding model")


def memory_collection_for(model: Any) -> str:
    return collection_name_for(model.model_key, "memory_facts")


def memory_payload(fact: MemoryFact, model: Any) -> dict[str, Any]:
    """Whitelisted memory point payload (no text, no secrets)."""
    return {
        "scope_type": fact.scope_type,
        "scope_id": str(fact.scope_id),
        "agent_id": str(fact.agent_id) if fact.agent_id is not None else None,
        "fact_id": str(fact.id),
        "embedding_model_id": model.model_key,
    }


def embed_query_for_model(
    db: Session | None, model: Any, *, client: Any = None,
) -> Callable[[str], Awaitable[list[float]]]:
    return embedding_executor.embed_query_factory(db, model, client=client)


def embed_document_for_model(
    db: Session | None, model: Any, *, client: Any = None,
) -> Callable[[list[str]], Awaitable[list[list[float]]]]:
    return embedding_executor.embed_batch_factory(
        db, model, kind="document", client=client)


def _zero_retention_policy(
    db: Session, *, user_id: uuid.UUID | None, org_id: uuid.UUID | None,
) -> bool:
    try:
        from tollms.models.privacy import RetentionPolicy

        conditions = [
            RetentionPolicy.is_deleted.is_(False),
            RetentionPolicy.zero_retention.is_(True),
            RetentionPolicy.data_category == "prompt_logs",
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
        return db.scalar(
            select(RetentionPolicy.id).where(*conditions, cond).limit(1)
        ) is not None
    except Exception:
        logger.warning("memory zero-retention check failed (fail-open)",
                       exc_info=True)
        return False


def _lexical_score(query: str, text: str) -> float:
    qt = set(query.lower().split())
    if not qt:
        return 0.0
    return len(qt & set(text.lower().split())) / len(qt)


def _run_sync(coro: Awaitable[Any]) -> Any:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def _authorized_facts(
    db: Session, *, scope_type: str, scope_id: uuid.UUID,
    include_sensitive: bool, consent: bool,
) -> list[MemoryFact]:
    now = datetime.now(timezone.utc)
    stmt = select(MemoryFact).where(
        MemoryFact.scope_type == scope_type,
        MemoryFact.scope_id == scope_id,
        MemoryFact.status == ACTIVE,
        (MemoryFact.expires_at.is_(None)) | (MemoryFact.expires_at > now),
    )
    if not (include_sensitive and consent):
        sensitive = MemoryFact.provenance["sensitive"].astext
        stmt = stmt.where(or_(sensitive.is_(None), sensitive != "true"))
    rows = list(db.scalars(
        stmt.order_by(MemoryFact.importance.desc(),
                      MemoryFact.created_at.desc())).all())
    if not (include_sensitive and consent):
        rows = [row for row in rows
                if not (row.provenance or {}).get("sensitive")]
    return rows


def _lexical_recall(
    facts: list[MemoryFact], query: str, *, top_k: int, refs_only: bool,
) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    # Documented fallback: PG-only lexical scan while no indexed vectors
    # exist for the authorized facts (newly created facts stay recallable).
    for fact in facts:
        try:
            content = decrypt(fact.content_cipher)
        except Exception:
            logger.warning("memory recall decrypt failed: fact=%s", fact.id,
                           exc_info=True)
            continue
        score = _lexical_score(query, content)
        if score <= 0:
            continue
        hits.append({
            "fact_id": fact.id, "score": round(score, 4),
            "content": None if refs_only else content,
            "importance": fact.importance,
        })
    hits.sort(key=lambda h: (h["score"], h["importance"]), reverse=True)
    return hits[: max(1, int(top_k))]


async def recall_memories_async(
    db: Session, *, scope_type: str, scope_id: uuid.UUID, query: str,
    top_k: int = 8, include_sensitive: bool = False, consent: bool = False,
    user_id: uuid.UUID | None = None, store: QdrantStore | None = None,
    embed_query: Callable[[str], Awaitable[list[float]]] | None = None,
    embed_query_factory: Callable[[EmbeddingModel], Callable[[str], Awaitable[list[float]]]] | None = None,
    refs_only: bool | None = None,
    model_override: uuid.UUID | None = None,
    model_resolver: Callable[[str, uuid.UUID], EmbeddingModel] | None = None,
) -> dict[str, Any]:
    """Vector recall when indexed mappings exist, else lexical fallback."""
    if scope_type not in (USER, ORG, AGENT):
        raise ValidationError("unknown scope_type")
    org_id = scope_id if scope_type == ORG else None
    if refs_only is None:
        refs_only = _zero_retention_policy(
            db, user_id=user_id, org_id=org_id)
    facts = _authorized_facts(
        db, scope_type=scope_type, scope_id=scope_id,
        include_sensitive=include_sensitive, consent=consent)
    if not facts:
        return {"hits": [], "refs_only": bool(refs_only), "mode": "lexical"}
    authorized_by_id = {str(f.id): f for f in facts}
    fact_ids = [f.id for f in facts]

    indexed_rows = list(db.scalars(
        select(MemoryFactEmbedding).where(
            MemoryFactEmbedding.fact_id.in_(fact_ids),
            MemoryFactEmbedding.indexing_status == "indexed",
        )).all())
    if not indexed_rows:
        return {
            "hits": _lexical_recall(
                facts, query, top_k=top_k, refs_only=bool(refs_only)),
            "refs_only": bool(refs_only), "mode": "lexical",
        }

    # Fail closed: indexed mappings exist, so resolve the pinned model and
    # never silently switch spaces.
    if model_override is not None:
        model = require_servable_model(
            db.get(EmbeddingModel, model_override),
            context="memory embedding model pin")
    elif model_resolver is not None:
        model = model_resolver(scope_type, scope_id)
    else:
        model = resolve_scope_model(db, scope_type, scope_id)
    indexed_for_model = [
        row for row in indexed_rows
        if row.embedding_model_id == model.id
    ]
    if not indexed_for_model:
        raise ValidationError(
            "memory recall: indexed mappings exist for another embedding "
            "model than the scope pin; refusing silent model switch")
    indexed_ids = {str(row.fact_id) for row in indexed_for_model}
    collection = memory_collection_for(model)
    active_store = store if store is not None else default_qdrant_store()
    try:
        if embed_query is not None:
            query_embedder = embed_query
        elif embed_query_factory is not None:
            query_embedder = embed_query_factory(model)
        else:
            query_embedder = embed_query_for_model(db, model)
        vector = await query_embedder(query)
    except ApplicationException:
        raise
    except Exception as exc:
        logger.warning("memory recall query embed failed: %s", type(exc).__name__)
        raise ServiceUnavailableError("memory recall unavailable") from exc
    try:
        check_space(collection, model, vector)
        try:
            result = await active_store.search(
                collection, vector, model=model, tenant=None,
                allowed_ids=indexed_ids, top_k=max(1, int(top_k)),
                kind="memory_facts", scope_type=scope_type,
                scope_id=str(scope_id))
        except TypeError:
            result = await active_store.search(
                collection, vector, model=model,
                tenant={"scope_type": scope_type, "scope_id": str(scope_id)},
                allowed_ids=indexed_ids, top_k=max(1, int(top_k)))
    except ApplicationException:
        raise
    except Exception as exc:
        logger.warning("memory recall vector search failed: %s", type(exc).__name__)
        raise ServiceUnavailableError("memory recall unavailable") from exc

    hits: list[dict[str, Any]] = []
    for point in result.points:
        payload = dict(point.payload or {})
        if not check_memory_payload(
                payload, scope_type=scope_type, scope_id=str(scope_id),
                allowed_ids=indexed_ids, model=model):
            logger.error("memory recall validation failed: index drift detected")
            raise ValidationError(
                "memory recall validation failed: index drift detected; "
                "request refused (fail-closed)")
        fact = authorized_by_id.get(str(payload.get("fact_id")))
        if fact is None:
            raise ValidationError(
                "memory recall validation failed: fact not authorized; "
                "request refused (fail-closed)")
        try:
            content = decrypt(fact.content_cipher)
        except Exception:
            logger.warning("memory recall decrypt failed: fact=%s", fact.id,
                           exc_info=True)
            continue
        hits.append({
            "fact_id": fact.id,
            "score": round(float(point.score), 4),
            "content": None if refs_only else content,
            "importance": fact.importance,
        })
    hits.sort(key=lambda h: (h["score"], h["importance"]), reverse=True)
    return {
        "hits": hits[: max(1, int(top_k))],
        "refs_only": bool(refs_only),
        "mode": "vector",
    }


def recall_memories(
    db: Session, *, scope_type: str, scope_id: uuid.UUID, query: str,
    top_k: int = 8, include_sensitive: bool = False, consent: bool = False,
    user_id: uuid.UUID | None = None, store: QdrantStore | None = None,
    embed_query: Callable[[str], Awaitable[list[float]]] | None = None,
    embed_query_factory: Callable[[EmbeddingModel], Callable[[str], Awaitable[list[float]]]] | None = None,
    refs_only: bool | None = None,
    model_override: uuid.UUID | None = None,
    model_resolver: Callable[[str, uuid.UUID], EmbeddingModel] | None = None,
) -> dict[str, Any]:
    return _run_sync(recall_memories_async(
        db, scope_type=scope_type, scope_id=scope_id, query=query,
        top_k=top_k, include_sensitive=include_sensitive, consent=consent,
        user_id=user_id, store=store, embed_query=embed_query,
        embed_query_factory=embed_query_factory, refs_only=refs_only,
        model_override=model_override, model_resolver=model_resolver))
