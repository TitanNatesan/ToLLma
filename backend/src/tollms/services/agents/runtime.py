"""Services-layer agent runtime wiring: model call, tool call, memory hook.

Moves the production default seams out of the API layer so the durable
worker can build real calls without importing ``tollms.api``. Tests can
inject callables at the worker/API seam; these are the production defaults.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Callable

from sqlalchemy.orm import Session

from tollms.core.exceptions import ValidationError
from tollms.models.provider import Provider
from tollms.models.registered_model import AIModel
from tollms.services.agents import executor as executor_engine
from tollms.services.tools import registry as registry_engine

logger = logging.getLogger(__name__)


def resolve_provider_model(
    db: Session, version: dict, user_id: uuid.UUID | None,
    org_id: uuid.UUID | None,
) -> tuple[Any, Any]:
    """Provider/model pair for a version (single gateway resolution path)."""
    from tollms.services.gateway.model_resolution import resolve_model

    model_config = dict(version.get("model_config") or {})
    identifier = model_config.get("model_id") or model_config.get("model")
    if not identifier:
        raise ValidationError("agent version has no model configured")
    org_ids = [org_id] if org_id is not None else None
    if user_id is None:
        raise ValidationError("agent run has no initiating user")
    resolved = resolve_model(db, str(identifier), user_id, org_ids=org_ids)
    return resolved.provider, resolved.model


def accounting_context(provider: Any, model: Any) -> dict[str, Any]:
    if provider is None or model is None:
        return {}
    return {
        "provider_id": getattr(provider, "id", None),
        "model_id": getattr(model, "id", None),
        "endpoint": getattr(model, "primary_endpoint", None) or "agent_chat",
        "provider_label": getattr(getattr(provider, "provider_type", None), "value", None),
        "model_label": getattr(model, "model_id", None),
    }


def gateway_model_call(
    db: Session, version: dict, user_id: uuid.UUID | None,
    org_id: uuid.UUID | None,
) -> Callable:
    """Model seam bound to the resolved provider/model via the gateway."""
    from tollms.services.clients import provider_runtime as provider_runtime_client
    from tollms.services.provider_credentials import decrypted_credentials

    provider, model = resolve_provider_model(db, version, user_id, org_id)
    credentials = (
        decrypted_credentials(provider)
        if provider_runtime_client.offline() else None
    )
    return executor_engine.build_gateway_model_call(provider, model, credentials)


def default_tool_call_builder(
    db: Session, run: dict, version: dict | None = None,
) -> Callable[[uuid.UUID, dict], dict]:
    """Real tool-call seam wired to the tools registry/MCP/approvals."""
    invoked_by = run.get("owner_user_id") or run["initiated_by_user_id"]
    agent_version_id = run.get("agent_version_id")

    def _endpoint_for(tool_id: uuid.UUID) -> str | None:
        from tollms.models.tools import Tool

        row = db.get(Tool, tool_id)
        return getattr(row, "endpoint", None) if row is not None else None

    return registry_engine.build_executor_tool_call(
        db,
        invoked_by=invoked_by,
        org_id=run.get("owner_org_id"),
        endpoint_for=_endpoint_for,
        agent_version_id=agent_version_id,
    )


def default_memory_hook(
    db: Session, run: dict, version: dict | None = None,
) -> Callable[..., Any] | None:
    """Agent run memory recall callback wired to the shared memory helper.

    Scope/config/consent are preserved: explicit ``memory_config`` scopes are
    validated against the run's owner/agent scope (never widened), default is
    the run agent's own agent-scope (or owner scope when no agent id), and
    sensitive facts require both ``include_sensitive`` and ``consent``. The
    callback returns refs only (fact_id/score/importance/scope), never fact
    content; the executor records only those refs on the memory step.
    """
    cfg = dict((version or {}).get("memory_config") or {})
    if cfg.get("enabled") is False or cfg.get("recall") is False:
        return None
    try:
        top_k = max(1, min(50, int(cfg.get("top_k") or 5)))
    except (TypeError, ValueError):
        top_k = 5
    include_sensitive = bool(cfg.get("include_sensitive"))
    consent = bool(cfg.get("consent"))

    agent_id = run.get("agent_id")
    owner_user_id = run.get("owner_user_id")
    owner_org_id = run.get("owner_org_id")
    actor_user_id = run.get("initiated_by_user_id") or owner_user_id

    def _uuid(value: Any) -> uuid.UUID | None:
        if value is None:
            return None
        try:
            return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
        except (ValueError, TypeError):
            return None

    candidates: list[tuple[str, uuid.UUID]] = []
    raw_scopes = cfg.get("scopes")
    if isinstance(raw_scopes, list):
        for entry in raw_scopes:
            if isinstance(entry, str):
                kind = entry.strip().lower()
                sid = {
                    "agent": _uuid(agent_id),
                    "user": _uuid(owner_user_id) or _uuid(actor_user_id),
                    "org": _uuid(owner_org_id),
                }.get(kind)
                if kind in ("agent", "user", "org") and sid is not None:
                    candidates.append((kind, sid))
            elif isinstance(entry, dict):
                kind = str(entry.get("scope_type") or "").strip().lower()
                sid = _uuid(entry.get("scope_id"))
                if kind in ("agent", "user", "org") and sid is not None:
                    candidates.append((kind, sid))
    elif cfg.get("scope_type") and cfg.get("scope_id"):
        kind = str(cfg.get("scope_type")).strip().lower()
        sid = _uuid(cfg.get("scope_id"))
        if kind in ("agent", "user", "org") and sid is not None:
            candidates.append((kind, sid))
    elif agent_id is not None:
        sid = _uuid(agent_id)
        if sid is not None:
            candidates.append(("agent", sid))
    elif owner_org_id is not None:
        sid = _uuid(owner_org_id)
        if sid is not None:
            candidates.append(("org", sid))
    elif owner_user_id is not None:
        sid = _uuid(owner_user_id)
        if sid is not None:
            candidates.append(("user", sid))

    allowed: list[tuple[str, uuid.UUID]] = []
    seen: set[tuple[str, str]] = set()
    allowed_users = {v for v in (_uuid(owner_user_id), _uuid(actor_user_id))
                     if v is not None}
    for kind, sid in candidates:
        if kind == "agent" and sid != _uuid(agent_id):
            continue
        if kind == "user" and sid not in allowed_users:
            continue
        if kind == "org" and sid != _uuid(owner_org_id):
            continue
        key = (kind, str(sid))
        if key not in seen:
            seen.add(key)
            allowed.append((kind, sid))
    if not allowed:
        return None

    def _recall(query: str) -> list[dict[str, Any]] | None:
        from tollms.services import memory_runtime

        items: list[dict[str, Any]] = []
        override_raw = cfg.get("embedding_model_id")
        override = _uuid(override_raw)
        for scope_type, scope_id in allowed:
            out = memory_runtime.recall_memories(
                db, scope_type=scope_type, scope_id=scope_id,
                query=query, top_k=top_k,
                include_sensitive=include_sensitive, consent=consent,
                user_id=_uuid(actor_user_id),
                model_override=override if scope_type == "agent" else None,
            )
            for hit in out.get("hits") or []:
                items.append({
                    "fact_id": str(hit["fact_id"]),
                    "score": float(hit.get("score") or 0.0),
                    "importance": float(hit.get("importance") or 0.0),
                    "scope_type": scope_type,
                    "scope_id": str(scope_id),
                    "refs_only": bool(out.get("refs_only")),
                })
        items.sort(key=lambda item: (item["score"], item["importance"]),
                   reverse=True)
        return items[:top_k] or None

    return _recall


def resolve_model_row(
    db: Session, model_id: uuid.UUID | None, *,
    owner_user_id: uuid.UUID | None, owner_org_id: uuid.UUID | None,
) -> tuple[Provider, AIModel] | None:
    """Resolve one registered model id within the run owner scope."""
    if model_id is None:
        return None
    model = db.get(AIModel, model_id)
    if model is None or model.is_deleted or not model.is_active:
        return None
    provider = db.get(Provider, model.provider_id)
    if provider is None or provider.is_deleted or not provider.is_active:
        return None
    if owner_org_id is not None:
        if provider.org_id != owner_org_id:
            return None
    elif owner_user_id is not None:
        if provider.org_id is not None or provider.user_id != owner_user_id:
            return None
    return provider, model


def resolve_model_identifier(
    db: Session, identifier: str, *,
    owner_user_id: uuid.UUID | None, owner_org_id: uuid.UUID | None,
) -> tuple[Provider, AIModel] | None:
    """Resolve a model UUID/model label within the owner scope (fail closed)."""
    text = (identifier or "").strip()
    if not text:
        return None
    try:
        found = resolve_model_row(
            db, uuid.UUID(text), owner_user_id=owner_user_id,
            owner_org_id=owner_org_id)
    except ValueError:
        found = None
    if found is not None:
        return found
    from sqlalchemy import and_, or_, select

    try:
        conditions = [
            Provider.is_deleted.is_(False),
            Provider.is_active.is_(True),
            AIModel.is_deleted.is_(False),
            AIModel.is_active.is_(True),
            or_(AIModel.model_id == text, AIModel.name == text),
        ]
        if owner_org_id is not None:
            conditions.append(Provider.org_id == owner_org_id)
        elif owner_user_id is not None:
            conditions.append(and_(
                Provider.org_id.is_(None), Provider.user_id == owner_user_id))
        else:
            return None
        rows = list(db.execute(
            select(Provider, AIModel).join(AIModel, AIModel.provider_id == Provider.id)
            .where(*conditions).limit(2)))
    except Exception:
        logger.warning("agent runtime model lookup failed", exc_info=True)
        return None
    if len(rows) != 1:
        return None
    return rows[0][0], rows[0][1]
