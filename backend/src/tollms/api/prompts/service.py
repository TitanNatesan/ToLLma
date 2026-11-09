"""Prompt library business logic (V2 Phase 3, 3.1).

Owner scoping: personal rows bind the caller; org rows bind an org with an
ACTIVE caller membership (404-oracle otherwise). Versions are immutable:
updates happen only via status transitions (publish/archive), never edits.

Test/compare execute one non-streaming generation through the gateway's
enforcement chain (key policy + guardrails + usage reconcile + prompt-log
capture) — never a direct provider call. Render is local substitution only.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tollms.api.prompts.schemas import (
    ArchiveVersionIn,
    PublishIn,
    RenderIn,
    TemplateIn,
    TemplatePatch,
    TestIn,
    VersionIn,
)
from tollms.core.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from tollms.models.organization import Membership
from tollms.models.prompts import (
    ARCHIVED,
    DRAFT,
    PUBLISHED,
    PromptAssociation,
    PromptTemplate,
    PromptVersion,
)

logger = logging.getLogger(__name__)

_VAR_RE = re.compile(r"\{\{\s*([A-Za-z0-9_.]+)\s*\}\}")


# --- scope ---------------------------------------------------------------

def _member_org_ids(db: Session, user_id: uuid.UUID) -> list[uuid.UUID]:
    return list(
        db.scalars(
            select(Membership.org_id).where(
                Membership.user_id == user_id,
                Membership.is_deleted.is_(False),
                Membership.state == "ACTIVE",
            )
        )
    )


def _scope_check(db: Session, template: PromptTemplate, user_id: uuid.UUID) -> None:
    if template.owner_user_id is not None:
        if template.owner_user_id != user_id:
            raise NotFoundError("prompt not found")
        return
    from tollms.api.orgs.common.guards import _member_org

    try:
        _member_org(db, template.owner_org_id, user_id)
    except Exception as exc:
        if isinstance(exc, NotFoundError):
            raise
        raise NotFoundError("prompt not found") from exc


def _require_prompt_editor(
    db: Session, template: PromptTemplate, user_id: uuid.UUID,
) -> None:
    """Write gate mirroring ``agents._require_role(..., "editor")`` and
    ``tools._require_tool_editor``: the personal owner passes, any ACTIVE
    org member passes, everyone else gets the 404-oracle. Reads stay
    member-visible via :func:`_scope_check`; every mutation calls this."""
    if template.owner_user_id is not None:
        if template.owner_user_id != user_id:
            raise NotFoundError("prompt not found")
        return
    from tollms.api.orgs.common.guards import _member_org

    try:
        _member_org(db, template.owner_org_id, user_id)
    except Exception as exc:
        if isinstance(exc, NotFoundError):
            raise
        raise NotFoundError("prompt not found") from exc


def get_template(db: Session, template_id: uuid.UUID, user_id: uuid.UUID) -> PromptTemplate:
    template = db.get(PromptTemplate, template_id)
    if template is None or template.is_deleted:
        raise NotFoundError("prompt not found")
    _scope_check(db, template, user_id)
    return template


def get_version_by_no(db: Session, template: PromptTemplate, version_no: int) -> PromptVersion:
    version = db.scalar(
        select(PromptVersion).where(
            PromptVersion.template_id == template.id,
            PromptVersion.version_no == version_no,
        )
    )
    if version is None:
        raise NotFoundError(f"prompt version {version_no} not found")
    return version


def read_template(db: Session, template: PromptTemplate) -> dict:
    current_no = None
    if template.current_version_id is not None:
        current = db.get(PromptVersion, template.current_version_id)
        current_no = current.version_no if current is not None else None
    count = db.scalar(
        select(func.count(PromptVersion.id)).where(
            PromptVersion.template_id == template.id
        )
    )
    return {
        "id": template.id, "name": template.name,
        "description": template.description,
        "variable_schema": template.variable_schema,
        "owner_org_id": template.owner_org_id,
        "is_archived": template.is_archived,
        "current_version_id": template.current_version_id,
        "current_version_no": current_no,
        "version_count": count or 0,
        "created_at": template.created_at, "updated_at": template.updated_at,
    }


def read_version(version: PromptVersion) -> dict:
    return {
        "id": version.id, "template_id": version.template_id,
        "version_no": version.version_no, "system_text": version.system_text,
        "user_template": version.user_template, "params": version.params,
        "slot": version.slot, "agent_version_id": version.agent_version_id,
        "sha256": version.sha256, "status": version.status,
        "published_at": version.published_at, "created_at": version.created_at,
    }


def _decode_cursor(cursor: str | None):
    if not cursor:
        return None
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        created_s, row_id = raw.split("|", 1)
        return datetime.fromisoformat(created_s), uuid.UUID(row_id)
    except (ValueError, TypeError):
        raise ValidationError("invalid cursor") from None


def _encode_cursor(created_at: datetime, row_id: uuid.UUID) -> str:
    return base64.urlsafe_b64encode(f"{created_at.isoformat()}|{row_id}".encode()).decode()


def _page(stmt, db: Session, model, limit: int, cursor: str | None):
    decoded = _decode_cursor(cursor)
    if decoded is not None:
        created_at, row_id = decoded
        stmt = stmt.where((model.created_at < created_at)
                          | ((model.created_at == created_at) & (model.id < row_id)))
    limit = min(max(limit, 1), 200)
    rows = list(db.scalars(
        stmt.order_by(model.created_at.desc(), model.id.desc()).limit(limit + 1)))
    next_cursor = (_encode_cursor(rows[limit - 1].created_at, rows[limit - 1].id)
                   if len(rows) > limit else None)
    return rows[:limit], next_cursor


# --- templates -----------------------------------------------------------

def create_template(db: Session, data: TemplateIn, user_id: uuid.UUID) -> dict:
    owner_user_id, owner_org_id = user_id, None
    if data.owner_org_id is not None:
        from tollms.api.orgs.common.guards import _member_org

        _member_org(db, data.owner_org_id, user_id)
        owner_user_id, owner_org_id = None, data.owner_org_id
    template = PromptTemplate(
        owner_user_id=owner_user_id, owner_org_id=owner_org_id,
        name=data.name.strip(), description=data.description,
        variable_schema=dict(data.variable_schema or {}),
    )
    db.add(template)
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise ConflictError("a prompt with this name already exists in this scope") from None
    db.refresh(template)
    return read_template(db, template)


def list_templates(
    db: Session, user_id: uuid.UUID, *, owner_org_id: uuid.UUID | None = None,
    archived: bool | None = None, limit: int = 50, cursor: str | None = None,
):
    stmt = select(PromptTemplate).where(PromptTemplate.is_deleted.is_(False))
    if owner_org_id is not None:
        from tollms.api.orgs.common.guards import _member_org

        _member_org(db, owner_org_id, user_id)
        stmt = stmt.where(PromptTemplate.owner_org_id == owner_org_id)
    else:
        stmt = stmt.where(
            (PromptTemplate.owner_user_id == user_id)
            | (PromptTemplate.owner_org_id.in_(_member_org_ids(db, user_id)))
        )
    if archived is None:
        stmt = stmt.where(PromptTemplate.is_archived.is_(False))
    else:
        stmt = stmt.where(PromptTemplate.is_archived.is_(bool(archived)))
    rows, next_cursor = _page(stmt, db, PromptTemplate, limit, cursor)
    return [read_template(db, row) for row in rows], next_cursor


def patch_template(
    db: Session, template_id: uuid.UUID, data: TemplatePatch, user_id: uuid.UUID,
) -> dict:
    template = get_template(db, template_id, user_id)
    _require_prompt_editor(db, template, user_id)
    if data.name is not None and data.name.strip() != template.name:
        published = db.scalar(
            select(func.count(PromptVersion.id)).where(
                PromptVersion.template_id == template.id,
                PromptVersion.status == PUBLISHED,
            )
        )
        if published:
            raise ValidationError("rename is only allowed before the first publish")
        template.name = data.name.strip()
    if data.description is not None:
        template.description = data.description
    if data.is_archived is not None:
        template.is_archived = data.is_archived
        if data.is_archived:
            template.current_version_id = None
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise ConflictError("a prompt with this name already exists in this scope") from None
    db.refresh(template)
    return read_template(db, template)


def delete_template(db: Session, template_id: uuid.UUID, user_id: uuid.UUID) -> None:
    template = get_template(db, template_id, user_id)
    _require_prompt_editor(db, template, user_id)
    template.is_deleted = True
    # LOW: clear the live pointer like the archive-patch path does, so a
    # restored row can never point at a version from its deleted lifetime.
    template.current_version_id = None
    template.deleted_at = datetime.now(timezone.utc)
    template.deleted_by = user_id
    db.commit()  # versions retained (immutable history survives the template)


# --- versions ------------------------------------------------------------

def _content_sha(system_text: str | None, user_template: str, params: dict) -> str:
    canonical = json.dumps(
        {"s": system_text or "", "u": user_template, "p": params or {}},
        sort_keys=True, separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def create_version(
    db: Session, template_id: uuid.UUID, data: VersionIn, user_id: uuid.UUID,
) -> dict:
    template = get_template(db, template_id, user_id)
    _require_prompt_editor(db, template, user_id)
    if data.agent_version_id is not None:
        _require_agent_version_visible(db, data.agent_version_id, user_id)
    if db.scalar(
        select(PromptVersion.id).where(
            PromptVersion.template_id == template.id,
            PromptVersion.status == DRAFT,
        )
    ) is not None:
        raise ConflictError("an open draft already exists; publish or archive it first")
    params = dict(data.params or {})
    sha = _content_sha(data.system_text, data.user_template, params)
    if db.scalar(
        select(PromptVersion.id).where(
            PromptVersion.template_id == template.id, PromptVersion.sha256 == sha
        )
    ) is not None:
        raise ConflictError("identical content already exists as a version")
    max_no = db.scalar(
        select(func.max(PromptVersion.version_no)).where(
            PromptVersion.template_id == template.id
        )
    ) or 0
    version = PromptVersion(
        template_id=template.id, version_no=max_no + 1,
        system_text=data.system_text, user_template=data.user_template,
        params=params, slot=data.slot, agent_version_id=data.agent_version_id,
        sha256=sha, status=DRAFT, created_by=user_id,
    )
    db.add(version)
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise ConflictError("version write conflict; retry") from None
    db.refresh(version)
    return read_version(version)


def list_versions(
    db: Session, template_id: uuid.UUID, user_id: uuid.UUID,
    *, limit: int = 50, cursor: str | None = None,
):
    template = get_template(db, template_id, user_id)
    stmt = select(PromptVersion).where(PromptVersion.template_id == template.id)
    rows, next_cursor = _page(stmt, db, PromptVersion, limit, cursor)
    return [read_version(row) for row in rows], next_cursor


def publish_version(
    db: Session, template_id: uuid.UUID, data: PublishIn, user_id: uuid.UUID,
) -> dict:
    """draft->published + pointer move; re-publishing a published row moves
    the pointer only (= rollback). Archived rows are terminal (422)."""
    template = get_template(db, template_id, user_id)
    _require_prompt_editor(db, template, user_id)
    version = get_version_by_no(db, template, data.version_no)
    if version.status == ARCHIVED:
        raise ValidationError("archived versions cannot be published")
    if version.status == DRAFT:
        version.status = PUBLISHED
        version.published_at = datetime.now(timezone.utc)
    template.current_version_id = version.id
    template.is_archived = False
    db.commit()
    db.refresh(template)
    return read_template(db, template)


def rollback_version(
    db: Session, template_id: uuid.UUID, data: PublishIn, user_id: uuid.UUID,
) -> dict:
    """Pointer move to an older published row; history untouched."""
    template = get_template(db, template_id, user_id)
    _require_prompt_editor(db, template, user_id)
    version = get_version_by_no(db, template, data.version_no)
    if version.status != PUBLISHED:
        raise ValidationError("rollback targets a published version")
    template.current_version_id = version.id
    db.commit()
    db.refresh(template)
    return read_template(db, template)


def archive_version(
    db: Session, template_id: uuid.UUID, data: ArchiveVersionIn, user_id: uuid.UUID,
) -> dict:
    """published->archived (terminal). Clears the pointer when it pointed here."""
    template = get_template(db, template_id, user_id)
    _require_prompt_editor(db, template, user_id)
    version = get_version_by_no(db, template, data.version_no)
    if version.status != PUBLISHED:
        raise ValidationError("only published versions can be archived")
    version.status = ARCHIVED
    if template.current_version_id == version.id:
        template.current_version_id = None
    db.commit()
    return read_version(version)


# --- render --------------------------------------------------------------

def _placeholders(*texts: str | None) -> list[str]:
    seen: list[str] = []
    for text in texts:
        if not text:
            continue
        for match in _VAR_RE.finditer(text):
            name = match.group(1)
            if name not in seen:
                seen.append(name)
    return seen


def render_prompt(
    db: Session, template_id: uuid.UUID, user_id: uuid.UUID, data: RenderIn,
) -> dict:
    template = get_template(db, template_id, user_id)
    if data.version_no is not None:
        version = get_version_by_no(db, template, data.version_no)
    elif template.current_version_id is not None:
        version = db.get(PromptVersion, template.current_version_id)
        if version is None:
            raise NotFoundError("current prompt version not found")
    else:
        raise ValidationError("this prompt has no versions yet")
    variables = dict(data.variables or {})
    names = _placeholders(version.system_text, version.user_template)
    missing = [n for n in names if not (variables.get(n) or "").strip()]
    schema = template.variable_schema or {}
    required = schema.get("required") if isinstance(schema, dict) else None
    if isinstance(required, list):
        unmet = [n for n in required if n in names and n in missing]
        if unmet:
            raise ValidationError(f"missing required variables: {', '.join(unmet)}")

    rendered = _render_version(version, variables)
    return {
        "system_text": rendered["system_text"],
        "user_text": rendered["user_text"],
        "missing": missing,
    }


# --- agent slot bindings (PromptAssociation ledger) ------------------------

def _normalize_slot(slot: str | None) -> str:
    name = (slot or "default").strip()
    if not name:
        raise ValidationError("slot must not be blank")
    if len(name) > 64:
        raise ValidationError("slot must be at most 64 characters")
    return name


def _require_agent_version_visible(
    db: Session, agent_version_id: uuid.UUID, user_id: uuid.UUID,
):
    """404-oracle: the agent version must exist and its agent must be
    visible to the caller. Never 403, never leaks other scopes."""
    from tollms.api.agents import service as agent_service
    from tollms.models.agents import AgentVersion

    version = db.get(AgentVersion, agent_version_id)
    if version is None:
        raise NotFoundError("agent version not found")
    agent_service.get_agent(db, version.agent_id, user_id)
    return version


def _live_bound_version(
    db: Session, agent_version_id: uuid.UUID, slot: str,
) -> tuple[PromptVersion, PromptTemplate]:
    """Latest binding for one agent-version slot, fail-closed: the bound
    version must still be published and its template must still be live."""
    row = db.scalar(
        select(PromptAssociation)
        .where(PromptAssociation.agent_version_id == agent_version_id,
               PromptAssociation.slot == slot)
        .order_by(PromptAssociation.created_at.desc(),
                  PromptAssociation.id.desc())
    )
    if row is None:
        raise NotFoundError("no prompt bound to this agent slot")
    version = db.get(PromptVersion, row.prompt_version_id)
    if version is None:
        raise ValidationError(
            f"agent slot '{slot}' references an unknown prompt version")
    template = db.get(PromptTemplate, version.template_id)
    if template is None or template.is_deleted:
        raise ValidationError(
            f"agent slot '{slot}' references an unknown prompt template")
    if version.status != PUBLISHED:
        raise ValidationError(
            f"agent slot '{slot}' is bound to an unpublished prompt version")
    return version, template


def bind_agent_slot(
    db: Session, *, prompt_version_id: uuid.UUID,
    agent_version_id: uuid.UUID, slot: str | None, user_id: uuid.UUID,
) -> dict:
    """Bind one published prompt version to one agent-version slot.

    Unknown version/agent ids are 404 (oracle); unpublished versions and
    cross-scope templates are 422/404. Re-binding the same triple conflicts;
    binding a newer version appends a ledger row and the latest wins."""
    name = _normalize_slot(slot)
    version = db.get(PromptVersion, prompt_version_id)
    if version is None:
        raise NotFoundError("prompt version not found")
    if version.status != PUBLISHED:
        raise ValidationError(
            "only published prompt versions can be bound to an agent slot")
    template = get_template(db, version.template_id, user_id)
    _require_prompt_editor(db, template, user_id)
    agent_version = _require_agent_version_visible(db, agent_version_id, user_id)
    from tollms.api.agents import service as agent_service

    agent_service._require_role(
        db, agent_service.get_agent(db, agent_version.agent_id, user_id),
        user_id, "editor")
    if db.scalar(
        select(PromptAssociation.id).where(
            PromptAssociation.agent_version_id == agent_version_id,
            PromptAssociation.prompt_version_id == version.id,
            PromptAssociation.slot == name,
        )
    ) is not None:
        raise ConflictError("this prompt version is already bound to the slot")
    row = PromptAssociation(
        agent_version_id=agent_version_id,
        prompt_version_id=version.id, slot=name,
    )
    db.add(row)
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise ConflictError("slot binding write conflict; retry") from None
    db.refresh(row)
    return {
        "agent_version_id": row.agent_version_id,
        "prompt_version_id": row.prompt_version_id,
        "template_id": template.id, "version_no": version.version_no,
        "slot": row.slot, "version_status": version.status,
        "created_at": row.created_at,
    }


def resolve_agent_slot(
    db: Session, agent_version_id: uuid.UUID, slot: str | None,
    user_id: uuid.UUID,
) -> dict:
    """Resolve one agent-version slot to its live bound version (read-only)."""
    name = _normalize_slot(slot)
    _require_agent_version_visible(db, agent_version_id, user_id)
    version, template = _live_bound_version(db, agent_version_id, name)
    _scope_check(db, template, user_id)
    return {
        "agent_version_id": agent_version_id,
        "prompt_version_id": version.id,
        "template_id": template.id, "version_no": version.version_no,
        "slot": name, "version_status": version.status,
        "created_at": version.created_at,
    }


def render_agent_slot(
    db: Session, agent_version_id: uuid.UUID, slot: str | None,
    variables: dict[str, str] | None, user_id: uuid.UUID,
) -> dict:
    """Render the live bound version for one agent-version slot."""
    name = _normalize_slot(slot)
    _require_agent_version_visible(db, agent_version_id, user_id)
    version, template = _live_bound_version(db, agent_version_id, name)
    _scope_check(db, template, user_id)
    return _render_version(version, variables)


def validate_agent_slot_bindings(db: Session, agent_version_id: uuid.UUID) -> None:
    """Agent pre-publish gate: the LIVE binding per slot (latest created
    per ``(agent_version_id, slot)``) must still resolve to a published
    version. Superseded history rows are ignored, never deleted — the
    ledger stays append-only. Unknown/deleted templates fail the publish."""
    rows = list(db.scalars(
        select(PromptAssociation).where(
            PromptAssociation.agent_version_id == agent_version_id
        ).order_by(PromptAssociation.slot,
                   PromptAssociation.created_at.desc(),
                   PromptAssociation.id.desc())))
    seen: set[str] = set()
    for row in rows:
        if row.slot in seen:
            continue  # superseded history: validated only at its own time
        seen.add(row.slot)
        version = db.get(PromptVersion, row.prompt_version_id)
        template = (db.get(PromptTemplate, version.template_id)
                    if version is not None else None)
        if (version is None or template is None or template.is_deleted
                or version.status != PUBLISHED):
            raise ValidationError(
                f"agent slot '{row.slot}' references an unknown or "
                "unpublished prompt template")


def _render_version(version: PromptVersion,
                    variables: dict[str, str] | None) -> dict:
    variables = dict(variables or {})

    def _fill(text: str | None) -> str:
        if not text:
            return ""
        return _VAR_RE.sub(
            lambda m: variables.get(m.group(1), m.group(0)), text)

    names = _placeholders(version.system_text, version.user_template)
    missing = [n for n in names if not (variables.get(n) or "").strip()]
    return {
        "system_text": _fill(version.system_text),
        "user_text": _fill(version.user_template),
        "missing": missing,
    }


# --- gateway-billed test/compare -----------------------------------------

async def run_prompt_test(
    db: Session, template_id: uuid.UUID, user_id: uuid.UUID, data: TestIn,
) -> dict:
    """Render + one gateway-gated generation. Key policy, budgets and
    guardrails enforce BEFORE any provider I/O; usage reconciles after."""
    from tollms.api.gateway import service as gateway_service
    from tollms.api.keys import service as key_service
    from tollms.api.models.service import get_model
    from tollms.models.registered_model import CHAT_ENDPOINTS
    from tollms.services.gateway.adapters.base import ChatMessage
    from tollms.services.gateway import dispatch as dispatch_engine
    from tollms.services.gateway.costing import UsageTokens, calculate, prices_for_model
    from tollms.services.model_repository.lookup import find_for_model
    from tollms.services.observability.spans import resolve_trace_id
    from tollms.models.prompt_logging import PromptLog

    rendered = render_prompt(db, template_id, user_id,
                             RenderIn(version_no=data.version_no,
                                      variables=dict(data.variables or {})))
    if rendered["missing"]:
        raise ValidationError(
            f"missing variables: {', '.join(rendered['missing'])}")
    key = key_service.ensure_primary_key(db, user_id)
    if data.model_id is not None:
        model = get_model(db, data.model_id, user_id)
    else:
        eligible = gateway_service._eligible_models(db, key, user_id)
        if not eligible:
            raise ValidationError("no models available for prompt tests")
        model = eligible[0]
    provider, model = gateway_service._resolve(db, model.provider_id, model.id, user_id)
    gateway_service.validate_key_for_model(db, key.id, user_id, model.id)
    history = [ChatMessage(role="user", content=rendered["user_text"])]
    if rendered["system_text"]:
        history.insert(0, ChatMessage(role="system", content=rendered["system_text"]))
    history_text = "\n".join(m.content for m in history)
    endpoint = model.primary_endpoint or model.endpoint_type  # str-enum compares by value
    if endpoint not in CHAT_ENDPOINTS:
        raise ValidationError("prompt tests require a chat-capable model")
    request_id, ctx, org_cap = gateway_service._estimate_and_gate(
        db, key, provider, model, history, history_text, user_id, None,
    )
    try:
        adapter = gateway_service._build_chat_adapter(db, provider, model, None, None)
        result = await dispatch_engine.call_endpoint(
            adapter, endpoint, messages=history)
    except Exception:
        gateway_service._release_chat_reservation(ctx, provider, model, request_id, org_cap)
        raise
    action = gateway_service._guardrail_post(
        db, text=result.text, user_id=user_id, provider=provider, model=model,
        api_key_id=key.id, request_id=request_id, allow_block=True,
    )
    if action == "blocked":
        gateway_service._release_chat_reservation(ctx, provider, model, request_id, org_cap)
        raise ForbiddenError("prompt test blocked by guardrail")
    tokens = UsageTokens(
        prompt=result.prompt_tokens or max(1, len(history_text) // 4),
        completion=result.completion_tokens,
    )
    repo = find_for_model(db, provider.provider_type.value, model.model_id)
    breakdown = calculate(tokens, prices_for_model(model, repo))
    await gateway_service._promptlog_capture(
        db, input_text=history_text, output_text=result.text,
        user_id=user_id, org_id=None, api_key=key, provider=provider,
        model=model, conversation_id=None, request_id=request_id,
        generation_id=None, status="succeeded",
        tokens={"input": tokens.prompt, "output": tokens.completion},
        cost=breakdown,
    )
    gateway_service._reconcile_chat_usage(
        db, ctx, provider, model, tokens, breakdown, request_id, org_cap)
    row = db.scalar(select(PromptLog).where(PromptLog.request_id == request_id))
    return {
        "output": result.text,
        "tokens": {"in": tokens.prompt, "out": tokens.completion},
        "cost_usd": float(breakdown.total_cost),
        "prompt_log_id": row.id if row is not None else None,
        "trace_id": resolve_trace_id(request_id),
    }


async def run_prompt_compare(
    db: Session, template_id: uuid.UUID, user_id: uuid.UUID,
    a_version_no: int, b_version_no: int,
    variables: dict[str, str] | None, model_id,
) -> dict:
    if a_version_no == b_version_no:
        raise ValidationError("compare requires two different versions")
    a = await run_prompt_test(
        db, template_id, user_id,
        TestIn(version_no=a_version_no, variables=variables, model_id=model_id))
    b = await run_prompt_test(
        db, template_id, user_id,
        TestIn(version_no=b_version_no, variables=variables, model_id=model_id))
    return {"a": a, "b": b}


