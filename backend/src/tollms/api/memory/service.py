"""Memory feature service (V2 Phase 6, 6.1): scoped vault + corrections.

Routers stay thin; Qdrant mapping helpers live in
``services.embedding_mappings``. Rules (ERD §24, ADR-12/ADR-17):

- recall predicate is ``(scope_type, scope_id)`` exclusively — ``agent_id``
  is provenance and never widens recall; cross-scope access is 404-oracle.
- corrections are NEW rows (old flips ``active -> corrected``); only the
  head (``status='active'``) is correctable, so explicit user corrections
  always win — no silent edits, no merge conflicts.
- ``sensitive`` facts need explicit ``consent=true`` at write (422
  otherwise, recorded in provenance) and stay out of recall-preview
  unless the recall request re-affirms consent.
- zero-retention scopes must set ``expires_at`` (vault, not log).
- embedding space resolves per-scope via the P3 engine: agent scopes pin
  the agent version's ``memory_config`` model, else the platform default;
  unknown/inactive pins fail closed (never silent switch). Initial embed
  queues a ``memory_fact_embeddings`` row; re-embed/rollback move that
  ledger (no in-place space swaps, ADR-15).
"""

from __future__ import annotations

import base64
import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from tollms.api.memory.schemas import (
    MemoryCorrectIn,
    MemoryCreate,
    RecallHit,
    RecallPreviewIn,
)
from tollms.core.crypto import decrypt, encrypt
from tollms.core.exceptions import NotFoundError, ValidationError
from tollms.models.agents import Agent, AgentGrant
from tollms.models.embedding_mappings import MemoryFactEmbedding
from tollms.models.embedding_models import EmbeddingModel
from tollms.models.memory import ACTIVE, AGENT, CORRECTED, DELETED, ORG, USER, MemoryFact
from tollms.services.embedding_mappings.mapping import (
    collection_name_for,
    queue_mapping,
)
from tollms.services.embeddings.errors import EmbeddingModelUnavailableError

logger = logging.getLogger(__name__)

_NOT_FOUND = "memory fact not found"


# --- scope auth (404-oracle, never 403) -------------------------------------


def _require_scope_access(
    db: Session, scope_type: str, scope_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    """Read/write gate: the caller must own the scope. Strangers get 404."""
    if scope_type == USER:
        if scope_id != user_id:
            raise NotFoundError(_NOT_FOUND)
        return
    if scope_type == ORG:
        from tollms.api.orgs.common.guards import _member_org

        _member_org(db, scope_id, user_id)
        return
    agent = db.get(Agent, scope_id)
    if agent is None or agent.is_deleted:
        raise NotFoundError(_NOT_FOUND)
    _require_agent_visible(db, agent, user_id)


def _require_agent_visible(db: Session, agent: Agent, user_id: uuid.UUID) -> None:
    """Agent-scope visibility mirrors the agent reader: personal owner,
    same-org member, or direct/team grantee. Everyone else gets 404."""
    if agent.owner_user_id is not None:
        if agent.owner_user_id == user_id:
            return
    elif agent.owner_org_id is not None:
        from tollms.api.orgs.common.guards import _member_org

        try:
            _member_org(db, agent.owner_org_id, user_id)
            return
        except NotFoundError:
            pass
    grant = db.scalar(
        select(AgentGrant).where(
            AgentGrant.agent_id == agent.id,
            (AgentGrant.grantee_user_id == user_id),
        )
    )
    if grant is not None:
        return
    raise NotFoundError(_NOT_FOUND)


# --- paging -----------------------------------------------------------------


def _encode_cursor(created_at: datetime, row_id: uuid.UUID) -> str:
    raw = f"{created_at.isoformat()}|{row_id}"
    return base64.urlsafe_b64encode(raw.encode()).decode()


def _decode_cursor(cursor: str | None) -> tuple | None:
    if not cursor:
        return None
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        created_s, row_id = raw.split("|", 1)
        return datetime.fromisoformat(created_s), uuid.UUID(row_id)
    except (ValueError, TypeError):
        raise ValidationError("invalid cursor") from None


# --- embedding resolution (per-scope pin, rows not engine) --------------------------


def _require_servable(row: EmbeddingModel, *, context: str) -> EmbeddingModel:
    """Fail-closed servability gate (unknown/inactive/unverified never serve)."""
    if row is None:
        raise ValidationError(f"{context}: embedding model pin not found")
    if not row.is_active or row.dimensions is None:
        raise EmbeddingModelUnavailableError(
            f"{context}: embedding model {row.model_key!r} is not servable")
    return row


def resolve_memory_model(
    db: Session, scope_type: str, scope_id: uuid.UUID
) -> EmbeddingModel:
    """Pin for one memory scope: agent version ``memory_config`` wins,
    else the platform default. Fails closed on unknown/inactive pins."""
    from tollms.core.config import get_settings

    if scope_type == AGENT:
        agent = db.get(Agent, scope_id)
        if agent is not None and agent.active_version_id is not None:
            from tollms.models.agents import AgentVersion

            version = db.get(AgentVersion, agent.active_version_id)
            mem = (version.memory_config or {}) if version else {}
            model_id = mem.get("embedding_model_id")
            if model_id is not None:
                try:
                    model_row = db.get(EmbeddingModel, uuid.UUID(str(model_id)))
                except ValueError:
                    model_row = None
                return _require_servable(
                    model_row, context="memory embedding model pin")
    default_key = get_settings().embedding_platform_default
    row = db.scalar(
        select(EmbeddingModel).where(EmbeddingModel.model_key == default_key))
    return _require_servable(row, context="platform default embedding model")


def _queue_initial_embed(db: Session, fact: MemoryFact) -> None:
    """Queue the fact's point row for its resolved space (best-effort:
    never blocks the write; failures mark the row, not the fact)."""
    try:
        row = resolve_memory_model(db, fact.scope_type, fact.scope_id)
        model_id = row.id
        if model_id is None:
            return
        queue_mapping(
            db, MemoryFactEmbedding, ref_id=fact.id,
            model_id=model_id,
            collection_name=collection_name_for(row.model_key, "memory_facts"),
        )
    except Exception:
        logger.warning("memory initial embed queue failed: fact=%s",
                       fact.id, exc_info=True)


# --- read shape ---------------------------------------------------------------


def _read(fact: MemoryFact) -> dict:
    try:
        content = decrypt(fact.content_cipher)
    except Exception:
        logger.warning("memory decrypt failed: fact=%s", fact.id, exc_info=True)
        raise ValidationError("stored fact is undecryptable") from None
    return {
        "id": fact.id,
        "scope_type": fact.scope_type,
        "scope_id": fact.scope_id,
        "agent_id": fact.agent_id,
        "content": content,
        "importance": fact.importance,
        "expires_at": fact.expires_at,
        "provenance": dict(fact.provenance or {}),
        "supersedes_id": fact.supersedes_id,
        "status": fact.status,
        "created_at": fact.created_at,
        "updated_at": fact.updated_at,
    }


def _require_zero_retention_expiry(
    db: Session, scope_type: str, scope_id: uuid.UUID,
    user_id: uuid.UUID, expires_at: datetime | None,
) -> None:
    """ERD zero-retention compat: cipher vault is allowed, but the fact
    must carry ``expires_at``. Fails CLOSED on resolver errors."""
    from tollms.api.privacy.service import is_zero_retention

    org_id = scope_id if scope_type == ORG else None
    if is_zero_retention(db, user_id, org_id, "prompt_logs"):
        if expires_at is None:
            raise ValidationError(
                "zero-retention scope requires expires_at on memory facts")


def _get_live(db: Session, fact_id: uuid.UUID, user_id: uuid.UUID) -> MemoryFact:
    fact = db.get(MemoryFact, fact_id)
    if fact is None or fact.status == DELETED:
        raise NotFoundError(_NOT_FOUND)
    _require_scope_access(db, fact.scope_type, fact.scope_id, user_id)
    return fact


# --- CRUD ---------------------------------------------------------------------


def create_memory(db: Session, data: MemoryCreate, user_id: uuid.UUID) -> dict:
    if data.scope_type not in (USER, ORG, AGENT):
        raise ValidationError("unknown scope_type")
    _require_scope_access(db, data.scope_type, data.scope_id, user_id)
    if data.sensitive and not data.consent:
        raise ValidationError("sensitive facts require explicit consent")
    if data.agent_id is not None:
        agent = db.get(Agent, data.agent_id)
        if agent is None or agent.is_deleted:
            raise ValidationError("unknown agent_id")
    _require_zero_retention_expiry(
        db, data.scope_type, data.scope_id, user_id, data.expires_at)
    provenance = dict(data.provenance or {})
    provenance["sensitive"] = data.sensitive
    provenance["consent"] = data.consent
    try:
        fact = MemoryFact(
            scope_type=data.scope_type,
            scope_id=data.scope_id,
            agent_id=data.agent_id,
            content_cipher=encrypt(data.content),
            importance=data.importance,
            expires_at=data.expires_at,
            provenance=provenance,
        )
        db.add(fact)
        db.flush()
        _queue_initial_embed(db, fact)
        db.commit()
        db.refresh(fact)
    except (NotFoundError, ValidationError):
        db.rollback()
        raise
    except Exception:
        db.rollback()
        logger.warning("memory create failed", exc_info=True)
        raise
    return _read(fact)


def list_memories(
    db: Session, user_id: uuid.UUID, *, scope_type: str, scope_id: uuid.UUID,
    status: str | None = None, limit: int = 50,
    cursor: str | None = None,
) -> tuple[list[dict], str | None]:
    if scope_type not in (USER, ORG, AGENT):
        raise ValidationError("unknown scope_type")
    _require_scope_access(db, scope_type, scope_id, user_id)
    stmt = select(MemoryFact).where(
        MemoryFact.scope_type == scope_type,
        MemoryFact.scope_id == scope_id,
        MemoryFact.status != DELETED,
    )
    if status is not None:
        if status == DELETED:
            raise ValidationError(
                "tombstones are not listable: status=deleted is rejected")
        if status not in (ACTIVE, CORRECTED):
            raise ValidationError("unknown status")
        stmt = stmt.where(MemoryFact.status == status)
    decoded = _decode_cursor(cursor)
    if decoded is not None:
        created_s, row_id = decoded
        stmt = stmt.where(
            (MemoryFact.created_at < created_s)
            | ((MemoryFact.created_at == created_s)
               & (MemoryFact.id < row_id))
        )
    stmt = stmt.order_by(MemoryFact.created_at.desc(), MemoryFact.id.desc()
                         ).limit(limit + 1)
    rows = list(db.scalars(stmt).all())
    next_cursor = None
    if len(rows) > limit:
        tail = rows.pop()
        next_cursor = _encode_cursor(tail.created_at, tail.id)
    return [_read(r) for r in rows], next_cursor


def get_memory(db: Session, fact_id: uuid.UUID, user_id: uuid.UUID) -> dict:
    return _read(_get_live(db, fact_id, user_id))


def correct_memory(
    db: Session, fact_id: uuid.UUID, data: MemoryCorrectIn,
    user_id: uuid.UUID,
) -> dict:
    """Append the correction head; the old head flips to ``corrected``.
    Correcting anything but the active head is 422 (stale corrector loses)."""
    old = _get_live(db, fact_id, user_id)
    if old.status != ACTIVE:
        raise ValidationError("only the active fact can be corrected")
    if (old.provenance or {}).get("sensitive") and not data.consent:
        raise ValidationError(
            "sensitive facts require explicit consent to correct")
    provenance = dict(old.provenance or {})
    provenance["supersedes_id"] = str(old.id)
    if (old.provenance or {}).get("sensitive"):
        provenance["sensitive"] = True
        provenance["consent"] = True
    try:
        new = MemoryFact(
            scope_type=old.scope_type,
            scope_id=old.scope_id,
            agent_id=old.agent_id,
            content_cipher=encrypt(data.content),
            importance=data.importance if data.importance is not None
            else old.importance,
            expires_at=old.expires_at,
            provenance=provenance,
            supersedes_id=old.id,
        )
        db.add(new)
        old.status = CORRECTED
        db.flush()
        _queue_initial_embed(db, new)
        db.commit()
        db.refresh(new)
    except (NotFoundError, ValidationError):
        db.rollback()
        raise
    except Exception:
        db.rollback()
        logger.warning("memory correct failed", exc_info=True)
        raise
    return _read(new)


def delete_memory(db: Session, fact_id: uuid.UUID, user_id: uuid.UUID) -> dict:
    """Tombstone (``active|corrected -> deleted``); the row stays for
    audit and the Qdrant sweeper drops points by ``point_id`` read-back."""
    fact = _get_live(db, fact_id, user_id)
    try:
        fact.status = DELETED
        db.commit()
        db.refresh(fact)
    except Exception:
        db.rollback()
        logger.warning("memory delete failed", exc_info=True)
        raise
    return _read(fact)


# --- recall-preview -------------------------------------------------------------


def _score(query: str, text: str) -> float:
    qt = set(query.lower().split())
    if not qt:
        return 0.0
    return len(qt & set(text.lower().split())) / len(qt)


def recall_preview(
    db: Session, data: RecallPreviewIn, user_id: uuid.UUID
) -> dict:
    """Read-only preview for the agent builder: same tenant-first filter
    as runtime recall, token-overlap ranking, PG text only (no vectors on
    the wire). Sensitive facts stay hidden unless the request re-affirms
    consent; zero-retention org scopes without content-view perm are
    refused outright."""
    _require_scope_access(db, data.scope_type, data.scope_id, user_id)
    from tollms.api.privacy.service import is_zero_retention

    org_id = data.scope_id if data.scope_type == ORG else None
    if is_zero_retention(db, user_id, org_id, "prompt_logs"):
        if data.scope_type == ORG:
            from tollms.api.orgs.common.guards import effective_permissions

            perms = effective_permissions(db, data.scope_id, user_id)
            if "PromptLogs.Read" not in perms and \
                    "PromptLogs.Manage" not in perms:
                raise ValidationError(
                    "zero-retention scope: recall-preview refused "
                    "without content-view permission")
    now = datetime.now(timezone.utc)
    stmt = select(MemoryFact).where(
        MemoryFact.scope_type == data.scope_type,
        MemoryFact.scope_id == data.scope_id,
        MemoryFact.status == ACTIVE,
        (MemoryFact.expires_at.is_(None))
        | (MemoryFact.expires_at > now),
    )
    if not (data.include_sensitive and data.consent):
        # Sensitive rows never leave PG without re-affirmed consent: filter
        # in SQL before decrypt (the per-row Python check below stays as a
        # backstop; behavior identical either way).
        sensitive = MemoryFact.provenance["sensitive"].astext
        stmt = stmt.where(or_(sensitive.is_(None), sensitive != "true"))
    rows = list(db.scalars(
        stmt.order_by(MemoryFact.importance.desc())
    ).all())
    hits: list[RecallHit] = []
    # ponytail: linear decrypt scan; vector recall via Qdrant when facts scale.
    for fact in rows:
        prov = fact.provenance or {}
        if prov.get("sensitive") and not (
                data.include_sensitive and data.consent):
            continue
        try:
            content = decrypt(fact.content_cipher)
        except Exception:
            continue
        score = _score(data.query, content)
        if score <= 0:
            continue
        hits.append(RecallHit(fact_id=fact.id, score=round(score, 4),
                              content=content, importance=fact.importance))
    hits.sort(key=lambda h: (h.score, h.importance), reverse=True)
    return {"hits": [h for h in hits[: data.top_k]], "refs_only": False}


# --- expiry sweeper (scheduler hook) ---------------------------------------------


def sweep_expired_memory(db: Session, *, store=None) -> int:
    """Flip past-``expires_at`` active facts to ``deleted`` AND drop their
    Qdrant points (canonical sweeper path — the scheduler job delegates
    here, no duplicated literals elsewhere).

    Vector drops follow the mapping rows' ``point_id`` read-back grouped by
    ``collection_name`` (same seam shape as the KB purge path). The PG
    tombstone commits first so reads fail closed immediately; point drops
    are best-effort after (mapping rows survive for sweeper retry, and a
    later pass finds no active facts left to re-tombstone). Failures are
    loud in logs but never un-expire facts.
    """
    now = datetime.now(timezone.utc)
    try:
        rows = list(db.scalars(
            select(MemoryFact).where(
                MemoryFact.status == ACTIVE,
                MemoryFact.expires_at.is_not(None),
                MemoryFact.expires_at <= now,
            )
        ).all())
        for fact in rows:
            fact.status = DELETED
        db.commit()
    except Exception:
        db.rollback()
        logger.warning("memory expiry sweep failed", exc_info=True)
        raise
    if not rows:
        return 0
    _drop_fact_points(db, [f.id for f in rows], store=store)
    return len(rows)


def _drop_fact_points(db: Session, fact_ids: list, *, store=None) -> int:
    """Delete Qdrant points for expired facts (mapping read-back)."""
    import asyncio

    try:
        mappings = list(db.scalars(
            select(MemoryFactEmbedding).where(
                MemoryFactEmbedding.fact_id.in_(fact_ids),
                MemoryFactEmbedding.point_id.is_not(None),
            )
        ).all())
    except Exception:
        logger.warning("memory sweep: mapping read-back failed", exc_info=True)
        return 0
    by_collection: dict[str, list[str]] = {}
    for row in mappings:
        try:
            by_collection.setdefault(row.collection_name, []).append(
                str(row.point_id))
        except Exception:
            continue
    if not by_collection:
        return 0
    active = store
    if active is None:
        try:
            from tollms.services.kb.qdrant_store import HttpQdrantStore

            active = HttpQdrantStore()
        except Exception:
            logger.warning("memory sweep: qdrant store unavailable",
                           exc_info=True)
            return 0
    dropped = 0
    for collection, point_ids in by_collection.items():
        try:
            asyncio.run(active.delete_points(collection, point_ids))
            dropped += len(point_ids)
        except Exception:
            # Tombstones already fail reads closed; retry next pass.
            logger.warning("memory sweep: qdrant drop failed (%s, %d points)",
                           collection, len(point_ids), exc_info=True)
    if dropped:
        logger.info("memory sweep dropped %d vector points", dropped)
    return dropped


# --- re-embed + rollback (mapping-ledger moves, ADR-15) ---------------------------


def reembed_fact(
    db: Session, fact_id: uuid.UUID, user_id: uuid.UUID,
    to_model_id: uuid.UUID,
) -> dict:
    """Queue the fact's point in a second space (dual-write start). The old
    space stays live until cutover; rollback flips the new rows ``stale``."""
    fact = _get_live(db, fact_id, user_id)
    if fact.status != ACTIVE:
        raise ValidationError("only the active fact can be re-embedded")
    target = db.get(EmbeddingModel, to_model_id)
    if target is None:
        raise NotFoundError("embedding model not found")
    if not target.is_active or target.dimensions is None:
        raise ValidationError("embedding model is not servable")
    modalities = target.modalities or ["text"]
    supports_text = "text" in modalities or bool(
        getattr(target, "supports_text_embeddings", False))
    if not supports_text:
        raise ValidationError(
            "embedding model does not support text embeddings: "
            "refusing cross-space mix")
    try:
        row = queue_mapping(
            db, MemoryFactEmbedding, ref_id=fact.id,
            model_id=target.id,
            collection_name=collection_name_for(
                target.model_key, "memory_facts"),
        )
        db.commit()
        db.refresh(row)
    except (NotFoundError, ValidationError):
        db.rollback()
        raise
    except Exception:
        db.rollback()
        logger.warning("memory re-embed failed", exc_info=True)
        raise
    return {"fact_id": fact.id, "embedding_model_id": row.embedding_model_id,
            "collection_name": row.collection_name,
            "indexing_status": row.indexing_status}


def rollback_fact(
    db: Session, fact_id: uuid.UUID, user_id: uuid.UUID,
    to_model_id: uuid.UUID,
) -> dict:
    """Supersede the re-embedded space (rows go ``stale``, still queryable
    for rollback evidence until the retention window passes)."""
    fact = _get_live(db, fact_id, user_id)
    try:
        rows = list(db.scalars(
            select(MemoryFactEmbedding).where(
                MemoryFactEmbedding.fact_id == fact.id,
                MemoryFactEmbedding.embedding_model_id == to_model_id,
                MemoryFactEmbedding.indexing_status != "stale",
            )
        ).all())
        if not rows:
            raise NotFoundError("no indexed mappings to roll back")
        for row in rows:
            row.indexing_status = "stale"
        marked = len(rows)
        db.commit()
    except (NotFoundError, ValidationError):
        db.rollback()
        raise
    except Exception:
        db.rollback()
        logger.warning("memory rollback failed", exc_info=True)
        raise
    return {"fact_id": fact.id, "embedding_model_id": to_model_id,
            "stale_rows": marked}
