"""Per-resource embedding config resolution for agent runs (V2 5.3).

One rule: never assume the same model across agent/user/KB. Each KB binding
resolves to its own pinned ``embedding_model_id`` and each memory scope to
its own pin; callers embed per pin and never share vectors across spaces
(ADR-04/ADR-15). Raw SQL against the canonical columns; missing tables read
as empty (agent without bindings runs on instructions alone).
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

from tollms.services.agents.attribution import table_exists

logger = logging.getLogger(__name__)


def resolve_agent_retrieval(db: Session, agent_version_id: uuid.UUID) -> dict:
    """KB pins + memory config for one agent version.

    Returns ``{"kb_pins": [{"kb_id", "embedding_model_id",
    "retrieval_override"}], "memory_config": {...}}``. Each pin keeps its own
    model: the executor embeds the query once per distinct pin, never once
    globally.
    """
    pins: list[dict] = []
    if table_exists(db, "agent_kb_bindings"):
        try:
            rows = db.execute(text(
                "SELECT b.kb_id, k.embedding_model_id, b.retrieval_override "
                "FROM agent_kb_bindings b JOIN knowledge_bases k "
                "ON k.id = b.kb_id WHERE b.agent_version_id = :version "
                "AND k.is_deleted = false"),
                {"version": agent_version_id},
            ).all()
            pins = [{
                "kb_id": row[0],
                "embedding_model_id": row[1],
                "retrieval_override": dict(row[2] or {}),
            } for row in rows]
        except Exception:
            logger.warning("agents: kb binding resolution failed", exc_info=True)
    memory_config: dict = {}
    if table_exists(db, "agent_versions"):
        try:
            row = db.execute(text(
                "SELECT memory_config FROM agent_versions WHERE id = :version"),
                {"version": agent_version_id},
            ).first()
            if row is not None and row[0]:
                memory_config = dict(row[0])
        except Exception:
            logger.warning("agents: memory config resolution failed", exc_info=True)
    return {"kb_pins": pins, "memory_config": memory_config}


def distinct_pins(resolved: dict) -> list[uuid.UUID]:
    """Distinct embedding models across all bound resources (embed once each)."""
    seen: list[uuid.UUID] = []
    for pin in resolved.get("kb_pins", []):
        model_id = pin.get("embedding_model_id")
        if model_id is not None and model_id not in seen:
            seen.append(model_id)
    mem_model = (resolved.get("memory_config") or {}).get("embedding_model_id")
    if mem_model is not None and mem_model not in seen:
        seen.append(mem_model)
    return seen
