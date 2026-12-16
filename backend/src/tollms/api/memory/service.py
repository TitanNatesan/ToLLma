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
from datetime import datetime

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
from tollms.models.organization import Membership, MembershipState, TeamMembership
from tollms.models.embedding_mappings import MemoryFactEmbedding
from tollms.models.embedding_models import EmbeddingModel
from tollms.models.memory import ACTIVE, AGENT, CORRECTED, DELETED, ORG, USER, MemoryFact
from tollms.services import memory_runtime
from tollms.services.embedding_mappings.mapping import (
    collection_name_for,
    queue_mapping,
)
from tollms.services.embeddings.errors import EmbeddingModelUnavailableError

logger = logging.getLogger(__name__)

_NOT_FOUND = "memory fact not found"


# --- scope auth (404-oracle, never 403) -------------------------------------


def _require_scope_access(
    db: Session, scope_type: str, scope_id: uuid.UUID, user_id: uuid.UUID,
    *, write: bool = False,
) -> None:
    """Read/write gate: the caller must own the scope. Strangers get 404.

    Writes to org scopes require organization-root authority; agent-scope
    writes require an owner/editor relationship (viewer/runner grants are
    read-only).
    """
    if scope_type == USER:
        if scope_id != user_id:
            raise NotFoundError(_NOT_FOUND)
        return
    if scope_type == ORG:
        if write:
            from tollms.services.orgs.membership import require_org_root

            require_org_root(db, scope_id, user_id, not_found=_NOT_FOUND)
        else:
            from tollms.api.orgs.common.guards import _member_org

            _member_org(db, scope_id, user_id)
        return
    agent = db.get(Agent, scope_id)
    if agent is None or agent.is_deleted:
        raise NotFoundError(_NOT_FOUND)
    _require_agent_visible(db, agent, user_id, write=write)


_GRANT_WRITE_ROLES = frozenset({"editor"})


def _user_team_ids(db: Session, user_id: uuid.UUID) -> list[uuid.UUID]:
    return list(
        db.scalars(
            select(TeamMembership.team_id)
            .join(Membership, Membership.id == TeamMembership.membership_id)
            .where(
                Membership.user_id == user_id,
                Membership.is_deleted.is_(False),
                Membership.state == MembershipState.ACTIVE.value,
            )
        )
    )


def _agent_grants_for(db: Session, agent_id: uuid.UUID,
                      user_id: uuid.UUID) -> list[AgentGrant]:
    """Direct + team grants for caller on one agent (team leg active only)."""
    clauses = [AgentGrant.grantee_user_id == user_id]
    team_ids = _user_team_ids(db, user_id)
    if team_ids:
        clauses.append(AgentGrant.grantee_team_id.in_(team_ids))
    return list(db.scalars(
        select(AgentGrant).where(
            AgentGrant.agent_id == agent_id,
            or_(*clauses),
        )
    ).all())


def _require_agent_visible(
    db: Session, agent: Agent, user_id: uuid.UUID, *, write: bool = False
) -> None:
    """Agent-scope visibility: personal owner, same-org member, or
    direct/team grantee. Writes require owner/org-root/editor (viewer and
    runner grants are read-only). Everyone else gets 404."""
    if agent.owner_user_id is not None:
        if agent.owner_user_id == user_id:
            return
    elif agent.owner_org_id is not None:
        from tollms.api.orgs.common.guards import _member_org

        if not write:
            try:
                _member_org(db, agent.owner_org_id, user_id)
                return
            except NotFoundError:
                pass
        else:
            from tollms.services.orgs.membership import require_org_root

            try:
                require_org_root(
                    db, agent.owner_org_id, user_id, not_found=_NOT_FOUND)
                return
            except NotFoundError:
                pass
    grants = _agent_grants_for(db, agent.id, user_id)
    if write:
        if any(g.role in _GRANT_WRITE_ROLES for g in grants):
            return
    elif grants:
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
    return memory_runtime.resolve_scope_model(db, scope_type, scope_id)


def _default_qdrant_store():
    return memory_runtime.default_qdrant_store()


def _default_embed_query(model, *, db: Session | None = None,
                         client=None):
    return memory_runtime.embed_query_for_model(db, model, client=client)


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


def _is_sensitive(fact: MemoryFact) -> bool:
    return bool((fact.provenance or {}).get("sensitive"))


def _audit_memory_mutation(db: Session, fact: MemoryFact, actor_user_id: uuid.UUID,
                           action: str, **target) -> None:
    """Stage org audit event for org-scoped memory mutations (same commit)."""
    if fact.scope_type != ORG:
        return
    from tollms.services.orgs.audit import audit as _audit

    _audit(db, fact.scope_id, actor_user_id, action,
           fact_id=str(fact.id), **target)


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


def _get_live(db: Session, fact_id: uuid.UUID, user_id: uuid.UUID,
              *, write: bool = False) -> MemoryFact:
    fact = db.get(MemoryFact, fact_id)
    if fact is None or fact.status == DELETED:
        raise NotFoundError(_NOT_FOUND)
    _require_scope_access(
        db, fact.scope_type, fact.scope_id, user_id, write=write)
    return fact


# --- CRUD ---------------------------------------------------------------------


def create_memory(db: Session, data: MemoryCreate, user_id: uuid.UUID) -> dict:
    if data.scope_type not in (USER, ORG, AGENT):
        raise ValidationError("unknown scope_type")
    _require_scope_access(
        db, data.scope_type, data.scope_id, user_id, write=True)
    if data.sensitive and not data.consent:
        raise ValidationError("sensitive facts require explicit consent")
    if data.agent_id is not None:
        agent = db.get(Agent, data.agent_id)
        if agent is None or agent.is_deleted:
            raise ValidationError("unknown agent_id")
        if data.scope_type == AGENT:
            in_scope = agent.id == data.scope_id
        elif data.scope_type == ORG:
            in_scope = agent.owner_org_id == data.scope_id
        else:
            in_scope = agent.owner_user_id == user_id
        if not in_scope:
            raise ValidationError("agent_id is outside the memory scope")
        _require_agent_visible(db, agent, user_id, write=False)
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
        _audit_memory_mutation(
            db, fact, user_id, "memory.created",
            scope_type=data.scope_type, sensitive=bool(data.sensitive))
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
    include_sensitive: bool = False, consent: bool = False,
) -> tuple[list[dict], str | None]:
    if scope_type not in (USER, ORG, AGENT):
        raise ValidationError("unknown scope_type")
    _require_scope_access(db, scope_type, scope_id, user_id)
    stmt = select(MemoryFact).where(
        MemoryFact.scope_type == scope_type,
        MemoryFact.scope_id == scope_id,
        MemoryFact.status != DELETED,
    )
    if not (include_sensitive and consent):
        sensitive = MemoryFact.provenance.op("->>")("sensitive")
        stmt = stmt.where(or_(sensitive.is_(None), sensitive != "true"))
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


def get_memory(db: Session, fact_id: uuid.UUID, user_id: uuid.UUID, *,
               include_sensitive: bool = False, consent: bool = False) -> dict:
    fact = _get_live(db, fact_id, user_id)
    if _is_sensitive(fact) and not (include_sensitive and consent):
        raise NotFoundError(_NOT_FOUND)
    return _read(fact)


def correct_memory(
    db: Session, fact_id: uuid.UUID, data: MemoryCorrectIn,
    user_id: uuid.UUID,
) -> dict:
    """Append the correction head; the old head flips to ``corrected``.
    Correcting anything but the active head is 422 (stale corrector loses)."""
    old = _get_live(db, fact_id, user_id, write=True)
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
        _audit_memory_mutation(
            db, new, user_id, "memory.corrected",
            supersedes_id=str(old.id),
            sensitive=bool((new.provenance or {}).get("sensitive")))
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
    fact = _get_live(db, fact_id, user_id, write=True)
    try:
        fact.status = DELETED
        _audit_memory_mutation(db, fact, user_id, "memory.deleted")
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
    db: Session, data: RecallPreviewIn, user_id: uuid.UUID, *,
    store=None, embed_query=None,
) -> dict:
    """Read-only preview for the agent builder / runtime recall helper.

    PG scope/auth + active/expiry/sensitive-consent gates run first; indexed
    mappings use vector recall via the generalized Qdrant store, while newly
    created facts without indexed mappings keep the lexical fallback.
    Zero-retention scopes return refs only (content=None); zero-retention org
    scopes without content-view permission remain refused outright.
    """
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
    def _embed_factory(model):
        try:
            return _default_embed_query(model, db=db)
        except TypeError:
            return _default_embed_query(model)

    out = memory_runtime.recall_memories(
        db, scope_type=data.scope_type, scope_id=data.scope_id,
        query=data.query, top_k=data.top_k,
        include_sensitive=data.include_sensitive, consent=data.consent,
        user_id=user_id,
        store=store if store is not None else _default_qdrant_store(),
        embed_query=embed_query,
        embed_query_factory=_embed_factory if embed_query is None else None,
        model_resolver=lambda scope_type, scope_id: resolve_memory_model(
            db, scope_type, scope_id),
    )
    hits = [
        RecallHit(
            fact_id=h["fact_id"], score=float(h["score"]),
            content=h.get("content"),
            importance=float(h.get("importance", 0.5)))
        for h in out.get("hits") or []
    ]
    return {"hits": hits, "refs_only": bool(out.get("refs_only"))}


# --- expiry sweeper (scheduler hook) ---------------------------------------------
# Canonical logic lives in services.memory_expiry (neutral engine shared
# with the jobs scheduler — services must never import tollms.api).


def sweep_expired_memory(db: Session, *, store=None) -> int:
    """Thin wrapper over the neutral expiry engine (API backwards-compat)."""
    from tollms.services.memory_expiry import sweep_expired_memory as _sweep

    return _sweep(db, store=store)


# --- re-embed + rollback (mapping-ledger moves, ADR-15) ---------------------------


def reembed_fact(
    db: Session, fact_id: uuid.UUID, user_id: uuid.UUID,
    to_model_id: uuid.UUID,
) -> dict:
    """Queue the fact's point in a second space (dual-write start). The old
    space stays live until cutover; rollback flips the new rows ``stale``."""
    fact = _get_live(db, fact_id, user_id, write=True)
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
        _audit_memory_mutation(
            db, fact, user_id, "memory.reembedded",
            embedding_model_id=str(target.id))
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
    fact = _get_live(db, fact_id, user_id, write=True)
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
        _audit_memory_mutation(
            db, fact, user_id, "memory.rolled_back",
            embedding_model_id=str(to_model_id))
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
