"""Agents + secrets business logic (V2 Phase 5, 5.1+5.4).

Owner scoping: personal rows bind the caller; org rows bind an org with an
ACTIVE caller membership (404-oracle otherwise). Agent versions are immutable:
updates happen only via status transitions (publish/rollback/archive).

Secrets are write-only material: plaintext enters once (create/rotate over
TLS) into Fernet ``secret_versions`` rows and is never returned. Reads expose
metadata + a fixed ``masked_hint`` sentinel only (never derived from the
material).
"""
from __future__ import annotations

import base64
import json
import logging
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tollms.api.agents.schemas import (
    AgentIn,
    AgentPatch,
    BindingsIn,
    GrantIn,
    RotateIn,
    SecretIn,
    SecretPatch,
    VersionIn,
)
from tollms.core import crypto
from tollms.core.exceptions import (
    ConflictError,
    NotFoundError,
    ValidationError,
)
from tollms.models.agents import (
    ARCHIVED,
    DRAFT,
    PUBLISHED,
    Agent,
    AgentGrant,
    AgentGuardrailBinding,
    AgentKbBinding,
    AgentRun,
    AgentStep,
    AgentToolBinding,
    AgentVersion,
)
from tollms.models.guardrail import GuardrailPolicy
from tollms.models.kb import KnowledgeBase
from tollms.models.organization import Membership, MembershipState, Team, TeamMembership
from tollms.models.secrets import Secret, SecretAccessEvent, SecretVersion
from tollms.models.tools import McpServer, Tool, ToolCredential

logger = logging.getLogger(__name__)

GRANT_RANK = {"viewer": 1, "runner": 1, "editor": 2}


def _require_org_root(db: Session, org_id: uuid.UUID, user_id: uuid.UUID,
                      not_found: str) -> None:
    from tollms.services.orgs.membership import require_org_root

    require_org_root(db, org_id, user_id, not_found=not_found)


def _audit_org(db: Session, owner_org_id: uuid.UUID | None,
               actor_user_id: uuid.UUID, action: str, **target) -> None:
    if owner_org_id is None:
        return
    from tollms.services.orgs.audit import audit as _audit

    _audit(db, owner_org_id, actor_user_id, action, **target)
REQUIRED_LIMIT_KEYS = (
    "max_iterations", "max_tool_calls", "max_cost_usd", "max_duration_s")


# --- scope ---------------------------------------------------------------

def _member_org_ids(db: Session, user_id: uuid.UUID) -> list[uuid.UUID]:
    return list(
        db.scalars(
            select(Membership.org_id).where(
                Membership.user_id == user_id,
                Membership.is_deleted.is_(False),
                Membership.state == MembershipState.ACTIVE.value,
            )
        )
    )


def _user_team_ids(db: Session, user_id: uuid.UUID) -> list[uuid.UUID]:
    return list(
        db.scalars(
            select(TeamMembership.team_id)
            .join(Membership,
                  Membership.id == TeamMembership.membership_id)
            .where(Membership.user_id == user_id,
                   Membership.is_deleted.is_(False),
                   Membership.state == MembershipState.ACTIVE.value)
        )
    )


def _scope_check_agent(db: Session, agent: Agent, user_id: uuid.UUID) -> None:
    if agent.owner_user_id is not None:
        if agent.owner_user_id == user_id:
            return
    elif agent.owner_org_id is not None:
        from tollms.api.orgs.common.guards import _member_org

        try:
            _member_org(db, agent.owner_org_id, user_id)
            return
        except NotFoundError:
            pass  # fall through to grant/visibility checks below
    if _user_grant(db, agent, user_id) is not None:
        return
    if (agent.visibility == "org" and agent.owner_org_id is not None
            and agent.owner_org_id in _member_org_ids(db, user_id)):
        return
    raise NotFoundError("agent not found")


def _user_grant(db: Session, agent: Agent, user_id: uuid.UUID) -> AgentGrant | None:
    direct = db.scalar(
        select(AgentGrant).where(AgentGrant.agent_id == agent.id,
                                 AgentGrant.grantee_user_id == user_id))
    if direct is not None:
        return direct
    team_ids = _user_team_ids(db, user_id)
    if not team_ids:
        return None
    return db.scalar(
        select(AgentGrant).where(AgentGrant.agent_id == agent.id,
                                 AgentGrant.grantee_team_id.in_(team_ids)))


def _best_grant_role(db: Session, agent: Agent,
                     user_id: uuid.UUID) -> str | None:
    """Highest grant role across direct + active-team grants (None if none)."""
    clauses = [AgentGrant.grantee_user_id == user_id]
    team_ids = _user_team_ids(db, user_id)
    if team_ids:
        clauses.append(AgentGrant.grantee_team_id.in_(team_ids))
    roles = list(db.scalars(
        select(AgentGrant.role).where(
            AgentGrant.agent_id == agent.id,
            or_(*clauses),
        )
    ).all())
    if not roles:
        return None
    return max(roles, key=lambda r: GRANT_RANK.get(r, 0))


def _require_role(db: Session, agent: Agent, user_id: uuid.UUID,
                  minimum: str) -> None:
    """Personal owner passes; org rows require org-root; grants pass at rank
    (editor >= viewer/runner). Plain org membership is not an edit grant."""
    if agent.owner_user_id == user_id:
        return
    if agent.owner_org_id is not None:
        try:
            _require_org_root(db, agent.owner_org_id, user_id, "agent not found")
            return
        except NotFoundError:
            pass
    role = _best_grant_role(db, agent, user_id)
    if role is not None and GRANT_RANK.get(role, 0) >= GRANT_RANK[minimum]:
        return
    raise NotFoundError("agent not found")


def _require_agent_owner(db: Session, agent: Agent, user_id: uuid.UUID) -> None:
    """Grant/delegation authority: personal owner or org root only."""
    if agent.owner_user_id is not None:
        if agent.owner_user_id == user_id:
            return
        raise NotFoundError("agent not found")
    _require_org_root(db, agent.owner_org_id, user_id, "agent not found")


def get_agent(db: Session, agent_id: uuid.UUID, user_id: uuid.UUID) -> Agent:
    agent = db.get(Agent, agent_id)
    if agent is None or agent.is_deleted:
        raise NotFoundError("agent not found")
    _scope_check_agent(db, agent, user_id)
    return agent


def _scope_check_secret(db: Session, secret: Secret,
                        user_id: uuid.UUID) -> None:
    if secret.owner_user_id is not None:
        if secret.owner_user_id != user_id:
            raise NotFoundError("secret not found")
        return
    from tollms.api.orgs.common.guards import _member_org

    _member_org(db, secret.owner_org_id, user_id)


def get_secret(db: Session, secret_id: uuid.UUID,
               user_id: uuid.UUID) -> Secret:
    secret = db.get(Secret, secret_id)
    if secret is None or secret.is_deleted:
        raise NotFoundError("secret not found")
    _scope_check_secret(db, secret, user_id)
    return secret


# --- pagination (cursor style, same as prompts/kb) ------------------------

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
    return base64.urlsafe_b64encode(
        f"{created_at.isoformat()}|{row_id}".encode()).decode()


def _page(stmt, db: Session, model, limit: int, cursor: str | None):
    decoded = _decode_cursor(cursor)
    if decoded is not None:
        created_at, row_id = decoded
        stmt = stmt.where((model.created_at < created_at)
                          | ((model.created_at == created_at)
                             & (model.id < row_id)))
    limit = min(max(limit, 1), 200)
    rows = list(db.scalars(
        stmt.order_by(model.created_at.desc(),
                      model.id.desc()).limit(limit + 1)))
    next_cursor = (_encode_cursor(rows[limit - 1].created_at,
                                  rows[limit - 1].id)
                   if len(rows) > limit else None)
    return rows[:limit], next_cursor


# --- agents ---------------------------------------------------------------

def _read_agent(db: Session, agent: Agent) -> dict:
    current_no = None
    if agent.active_version_id is not None:
        current = db.get(AgentVersion, agent.active_version_id)
        current_no = current.version_no if current is not None else None
    count = db.scalar(
        select(func.count(AgentVersion.id)).where(
            AgentVersion.agent_id == agent.id))
    return {
        "id": agent.id, "name": agent.name,
        "description": agent.description, "visibility": agent.visibility,
        "owner_org_id": agent.owner_org_id,
        "active_version_id": agent.active_version_id,
        "active_version_no": current_no, "version_count": count or 0,
        "created_at": agent.created_at, "updated_at": agent.updated_at,
    }


def create_agent(db: Session, data: AgentIn, user_id: uuid.UUID) -> dict:
    owner_user_id, owner_org_id = user_id, None
    if data.owner_org_id is not None:
        _require_org_root(db, data.owner_org_id, user_id, "organization not found")
        owner_user_id, owner_org_id = None, data.owner_org_id
    agent = Agent(owner_user_id=owner_user_id, owner_org_id=owner_org_id,
                  name=data.name.strip(), description=data.description,
                  visibility=data.visibility)
    db.add(agent)
    try:
        db.flush()
        _audit_org(db, owner_org_id, user_id, "agent.created",
                   agent_id=str(agent.id), name=agent.name)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ConflictError(
            "an agent with this name already exists in this scope") from None
    db.refresh(agent)
    return _read_agent(db, agent)


def list_agents(db: Session, user_id: uuid.UUID, *,
                owner_org_id: uuid.UUID | None = None,
                limit: int = 50, cursor: str | None = None):
    stmt = select(Agent).where(Agent.is_deleted.is_(False))
    if owner_org_id is not None:
        from tollms.api.orgs.common.guards import _member_org

        _member_org(db, owner_org_id, user_id)
        stmt = stmt.where(Agent.owner_org_id == owner_org_id)
    else:
        clauses = [Agent.owner_user_id == user_id]
        org_ids = _member_org_ids(db, user_id)
        if org_ids:
            clauses.append(Agent.owner_org_id.in_(org_ids))
        team_ids = _user_team_ids(db, user_id)
        grant_filter = (AgentGrant.grantee_user_id == user_id)
        if team_ids:
            grant_filter = grant_filter | AgentGrant.grantee_team_id.in_(team_ids)
        granted = select(AgentGrant.agent_id).where(grant_filter)
        clauses.append(Agent.id.in_(granted))
        stmt = stmt.where(or_(*clauses))
    rows, next_cursor = _page(stmt, db, Agent, limit, cursor)
    visible = []
    for row in rows:
        try:
            _scope_check_agent(db, row, user_id)
            visible.append(_read_agent(db, row))
        except NotFoundError:
            continue
    return visible, next_cursor


def patch_agent(db: Session, agent_id: uuid.UUID, data: AgentPatch,
                user_id: uuid.UUID) -> dict:
    agent = get_agent(db, agent_id, user_id)
    _require_role(db, agent, user_id, "editor")
    if agent.owner_user_id != user_id and agent.owner_org_id is None:
        raise NotFoundError("agent not found")
    if agent.owner_org_id is not None:
        from tollms.api.orgs.common.guards import _member_org

        _member_org(db, agent.owner_org_id, user_id)
    if data.name is not None and data.name.strip() != agent.name:
        published = db.scalar(
            select(func.count(AgentVersion.id)).where(
                AgentVersion.agent_id == agent.id,
                AgentVersion.status == PUBLISHED))
        if published:
            raise ValidationError(
                "rename is only allowed before the first publish")
        agent.name = data.name.strip()
    if data.description is not None:
        agent.description = data.description
    if data.visibility is not None:
        agent.visibility = data.visibility
    try:
        _audit_org(db, agent.owner_org_id, user_id, "agent.updated",
                   agent_id=str(agent.id), name=agent.name)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ConflictError(
            "an agent with this name already exists in this scope") from None
    db.refresh(agent)
    return _read_agent(db, agent)


def delete_agent(db: Session, agent_id: uuid.UUID,
                 user_id: uuid.UUID) -> None:
    agent = get_agent(db, agent_id, user_id)
    _require_agent_owner(db, agent, user_id)
    agent.is_deleted = True
    agent.deleted_at = datetime.now(timezone.utc)
    agent.deleted_by = user_id
    _audit_org(db, agent.owner_org_id, user_id, "agent.deleted",
               agent_id=str(agent.id), name=agent.name)
    db.commit()  # versions/runs retained (immutable history survives)


# --- versions -------------------------------------------------------------

def _validate_configs(data: VersionIn) -> None:
    mode = (data.agent_model_config or {}).get("mode")
    if mode not in ("explicit", "routing"):
        raise ValidationError(
            "model_config.mode must be 'explicit' or 'routing'")
    if mode == "explicit" and not (data.agent_model_config or {}).get("model_id"):
        raise ValidationError(
            "model_config.model_id is required for mode 'explicit'")
    missing = [k for k in REQUIRED_LIMIT_KEYS
               if not isinstance((data.execution_limits or {}).get(k),
                                 (int, float))]
    if missing:
        raise ValidationError(
            f"execution_limits missing keys: {', '.join(missing)}")


def _tool_scope_ok(tool: Tool, agent: Agent) -> bool:
    if tool.is_deleted:
        return False
    if agent.owner_user_id is not None:
        return tool.owner_user_id == agent.owner_user_id
    return tool.owner_org_id == agent.owner_org_id


def _validate_bindings(db: Session, agent: Agent,
                       bindings: BindingsIn | None) -> None:
    """Same-scope rule (ERD cross-cutting): personal binds personal, org
    binds same-org. Violations are 422; unknown ids are 404."""
    bindings = bindings or BindingsIn()
    for tool_id in bindings.tool_ids or []:
        tool = db.get(Tool, tool_id)
        if tool is None:
            raise NotFoundError("tool not found")
        if not _tool_scope_ok(tool, agent):
            raise ValidationError(
                "tool binding crosses owner scope")
    for kb_id in bindings.kb_ids or []:
        kb = db.get(KnowledgeBase, kb_id)
        if kb is None or kb.is_deleted:
            raise NotFoundError("knowledge base not found")
        if agent.owner_user_id is not None:
            ok = kb.owner_user_id == agent.owner_user_id
        else:
            ok = kb.owner_org_id == agent.owner_org_id
        if not ok:
            raise ValidationError("knowledge-base binding crosses owner scope")
    for policy_id in bindings.policy_ids or []:
        policy = db.get(GuardrailPolicy, policy_id)
        if policy is None or policy.is_deleted:
            raise NotFoundError("guardrail policy not found")
        if policy.user_id is None and policy.org_id is None:
            continue  # system template: bindable from any scope
        if agent.owner_user_id is not None:
            ok = policy.user_id == agent.owner_user_id
        else:
            ok = policy.org_id == agent.owner_org_id
        if not ok:
            raise ValidationError("guardrail binding crosses owner scope")


def _write_bindings(db: Session, version: AgentVersion,
                    bindings: BindingsIn | None) -> None:
    bindings = bindings or BindingsIn()
    for tool_id in dict.fromkeys(bindings.tool_ids or []):
        db.add(AgentToolBinding(agent_version_id=version.id, tool_id=tool_id))
    for kb_id in dict.fromkeys(bindings.kb_ids or []):
        db.add(AgentKbBinding(agent_version_id=version.id, kb_id=kb_id))
    for policy_id in dict.fromkeys(bindings.policy_ids or []):
        db.add(AgentGuardrailBinding(agent_version_id=version.id,
                                     policy_id=policy_id))


def _read_version(db: Session, version: AgentVersion) -> dict:
    return {
        "id": version.id, "agent_id": version.agent_id,
        "version_no": version.version_no,
        "instructions": version.instructions,
        "model_config": version.model_config,
        "memory_config": version.memory_config,
        "execution_limits": version.execution_limits,
        "status": version.status, "published_at": version.published_at,
        "created_at": version.created_at,
        "tool_ids": [b.tool_id for b in version.tool_bindings],
        "kb_ids": [b.kb_id for b in version.kb_bindings],
        "policy_ids": [b.policy_id for b in version.guardrail_bindings],
    }


def get_version_by_no(db: Session, agent: Agent,
                      version_no: int) -> AgentVersion:
    version = db.scalar(
        select(AgentVersion).where(AgentVersion.agent_id == agent.id,
                                   AgentVersion.version_no == version_no))
    if version is None:
        raise NotFoundError(f"agent version {version_no} not found")
    return version


def create_version(db: Session, agent_id: uuid.UUID, data: VersionIn,
                   user_id: uuid.UUID) -> dict:
    agent = get_agent(db, agent_id, user_id)
    _require_role(db, agent, user_id, "editor")
    _validate_configs(data)
    _validate_bindings(db, agent, data.bindings)
    if db.scalar(select(AgentVersion.id).where(
            AgentVersion.agent_id == agent.id,
            AgentVersion.status == DRAFT)) is not None:
        raise ConflictError(
            "an open draft already exists; publish or archive it first")
    max_no = db.scalar(select(func.max(AgentVersion.version_no)).where(
        AgentVersion.agent_id == agent.id)) or 0
    version = AgentVersion(
        agent_id=agent.id, version_no=max_no + 1,
        instructions=data.instructions,
        model_config=dict(data.agent_model_config),
        memory_config=dict(data.memory_config or {}),
        execution_limits=dict(data.execution_limits),
        status=DRAFT, created_by=user_id)
    db.add(version)
    db.flush()
    _write_bindings(db, version, data.bindings)
    try:
        _audit_org(db, agent.owner_org_id, user_id, "agent.version_created",
                   agent_id=str(agent.id), version_id=str(version.id),
                   version_no=version.version_no)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ConflictError("version write conflict; retry") from None
    db.refresh(version)
    return _read_version(db, version)


def list_versions(db: Session, agent_id: uuid.UUID, user_id: uuid.UUID, *,
                  limit: int = 50, cursor: str | None = None):
    agent = get_agent(db, agent_id, user_id)
    stmt = select(AgentVersion).where(AgentVersion.agent_id == agent.id)
    rows, next_cursor = _page(stmt, db, AgentVersion, limit, cursor)
    return [_read_version(db, row) for row in rows], next_cursor


def publish_version(db: Session, agent_id: uuid.UUID, version_no: int,
                    user_id: uuid.UUID) -> dict:
    """draft->published + pointer move; re-publishing a published row moves
    the pointer only (= rollback). Archived rows are terminal (422)."""
    agent = get_agent(db, agent_id, user_id)
    _require_role(db, agent, user_id, "editor")
    version = get_version_by_no(db, agent, version_no)
    if version.status == ARCHIVED:
        raise ValidationError("archived versions cannot be published")
    _validate_bindings(db, agent, BindingsIn(
        tool_ids=[b.tool_id for b in version.tool_bindings],
        kb_ids=[b.kb_id for b in version.kb_bindings],
        policy_ids=[b.policy_id for b in version.guardrail_bindings]))
    _validate_prompt_slots(db, version.id)
    if version.status == DRAFT:
        version.status = PUBLISHED
        version.published_at = datetime.now(timezone.utc)
    agent.active_version_id = version.id
    _audit_org(db, agent.owner_org_id, user_id, "agent.published",
               agent_id=str(agent.id), version_no=version.version_no)
    db.commit()
    db.refresh(agent)
    return _read_agent(db, agent)


def rollback_version(db: Session, agent_id: uuid.UUID, version_no: int,
                     user_id: uuid.UUID) -> dict:
    """Pointer move to an older published row; history untouched."""
    agent = get_agent(db, agent_id, user_id)
    _require_role(db, agent, user_id, "editor")
    version = get_version_by_no(db, agent, version_no)
    if version.status != PUBLISHED:
        raise ValidationError("rollback targets a published version")
    _validate_bindings(db, agent, BindingsIn(
        tool_ids=[b.tool_id for b in version.tool_bindings],
        kb_ids=[b.kb_id for b in version.kb_bindings],
        policy_ids=[b.policy_id for b in version.guardrail_bindings]))
    _validate_prompt_slots(db, version.id)
    agent.active_version_id = version.id
    _audit_org(db, agent.owner_org_id, user_id, "agent.rolled_back",
               agent_id=str(agent.id), version_no=version.version_no)
    db.commit()
    db.refresh(agent)
    return _read_agent(db, agent)


def archive_version(db: Session, agent_id: uuid.UUID, version_no: int,
                    user_id: uuid.UUID) -> dict:
    """published->archived (terminal). Clears the pointer when pointed here."""
    agent = get_agent(db, agent_id, user_id)
    _require_role(db, agent, user_id, "editor")
    version = get_version_by_no(db, agent, version_no)
    if version.status != PUBLISHED:
        raise ValidationError("only published versions can be archived")
    version.status = ARCHIVED
    if agent.active_version_id == version.id:
        agent.active_version_id = None
    _audit_org(db, agent.owner_org_id, user_id, "agent.archived",
               agent_id=str(agent.id), version_no=version.version_no)
    db.commit()
    db.refresh(version)
    return _read_version(db, version)




def _validate_prompt_slots(db: Session, agent_version_id: uuid.UUID) -> None:
    """Agent pre-publish gate for prompt slot bindings (PRM-05): every
    bound slot must still resolve to a live published prompt version.
    Shared contract: the ledger gate lives in services.prompts.execution
    so the agents API never imports the prompts API domain (PY-01 item 7)."""
    from tollms.services.prompts import execution as prompt_execution

    prompt_execution.validate_agent_slot_bindings(db, agent_version_id)

# --- grants ---------------------------------------------------------------

def create_grant(db: Session, agent_id: uuid.UUID, data: GrantIn,
                 user_id: uuid.UUID) -> dict:
    from tollms.models.user import User

    agent = get_agent(db, agent_id, user_id)
    _require_agent_owner(db, agent, user_id)
    if ((data.grantee_user_id is None) == (data.grantee_team_id is None)):
        raise ValidationError(
            "exactly one of grantee_user_id, grantee_team_id is required")
    if data.grantee_user_id is not None:
        if db.get(User, data.grantee_user_id) is None:
            raise NotFoundError("grantee user not found")
    else:
        team = db.get(Team, data.grantee_team_id)
        if team is None or team.is_deleted:
            raise NotFoundError("grantee team not found")
        if (agent.owner_org_id is not None
                and team.org_id != agent.owner_org_id):
            raise ValidationError("team grant must stay in the agent's org")
    grant = AgentGrant(agent_id=agent.id,
                       grantee_user_id=data.grantee_user_id,
                       grantee_team_id=data.grantee_team_id, role=data.role)
    db.add(grant)
    try:
        db.flush()
        _audit_org(db, agent.owner_org_id, user_id, "agent.grant_created",
                   agent_id=str(agent.id), grant_id=str(grant.id),
                   role=grant.role)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ConflictError("this grantee already has a grant") from None
    db.refresh(grant)
    return {"id": grant.id, "agent_id": grant.agent_id,
            "grantee_user_id": grant.grantee_user_id,
            "grantee_team_id": grant.grantee_team_id, "role": grant.role,
            "created_at": grant.created_at}


def list_grants(db: Session, agent_id: uuid.UUID,
                user_id: uuid.UUID) -> list[dict]:
    agent = get_agent(db, agent_id, user_id)
    rows = db.scalars(select(AgentGrant).where(
        AgentGrant.agent_id == agent.id).order_by(AgentGrant.created_at))
    return [{"id": g.id, "agent_id": g.agent_id,
             "grantee_user_id": g.grantee_user_id,
             "grantee_team_id": g.grantee_team_id, "role": g.role,
             "created_at": g.created_at} for g in rows]


def delete_grant(db: Session, agent_id: uuid.UUID, grant_id: uuid.UUID,
                 user_id: uuid.UUID) -> None:
    agent = get_agent(db, agent_id, user_id)
    _require_agent_owner(db, agent, user_id)
    grant = db.get(AgentGrant, grant_id)
    if grant is None or grant.agent_id != agent.id:
        raise NotFoundError("grant not found")
    _audit_org(db, agent.owner_org_id, user_id, "agent.grant_deleted",
               agent_id=str(agent.id), grant_id=str(grant.id))
    db.delete(grant)
    db.commit()


# --- runs / steps (inspector reads; the runtime agent fills rows) --------

def _read_run(run: AgentRun) -> dict:
    return {
        "id": run.id, "agent_id": run.agent_id,
        "agent_version_id": run.agent_version_id,
        "owner_org_id": run.owner_org_id,
        "initiated_by_user_id": run.initiated_by_user_id,
        "api_key_id": run.api_key_id, "conversation_id": run.conversation_id,
        "trace_id": run.trace_id, "status": run.status,
        "total_tokens": run.total_tokens,
        "total_cost_usd": float(run.total_cost_usd or 0),
        "latency_ms": run.latency_ms, "started_at": run.started_at,
        "finished_at": run.finished_at, "error_code": run.error_code,
        "attempts": getattr(run, "attempts", 0) or 0,
        "last_error": getattr(run, "last_error", None),
        "created_at": run.created_at,
    }


def get_run(db: Session, run_id: uuid.UUID, user_id: uuid.UUID) -> AgentRun:
    run = db.get(AgentRun, run_id)
    if run is None:
        raise NotFoundError("run not found")
    agent = db.get(Agent, run.agent_id)
    if agent is None or agent.is_deleted:
        raise NotFoundError("run not found")
    _scope_check_agent(db, agent, user_id)
    return run


def list_runs(db: Session, agent_id: uuid.UUID, user_id: uuid.UUID, *,
              status: str | None = None,
              limit: int = 50, cursor: str | None = None):
    agent = get_agent(db, agent_id, user_id)
    stmt = select(AgentRun).where(AgentRun.agent_id == agent.id)
    if status is not None:
        stmt = stmt.where(AgentRun.status == status)
    rows, next_cursor = _page(stmt, db, AgentRun, limit, cursor)
    return [_read_run(row) for row in rows], next_cursor


def list_steps(db: Session, run_id: uuid.UUID, user_id: uuid.UUID, *,
               limit: int = 50, cursor: str | None = None):
    run = get_run(db, run_id, user_id)
    stmt = select(AgentStep).where(AgentStep.run_id == run.id)
    rows, next_cursor = _page(stmt, db, AgentStep, limit, cursor)
    return [{
        "id": s.id, "run_id": s.run_id, "seq": s.seq, "kind": s.kind,
        "status": s.status, "prompt_log_id": s.prompt_log_id,
        "trace_id": s.trace_id, "latency_ms": s.latency_ms,
        "tokens": s.tokens,
        "cost_usd": float(s.cost_usd) if s.cost_usd is not None else None,
        "error_code": s.error_code, "created_at": s.created_at,
    } for s in rows], next_cursor


# --- secrets (write-only material) ----------------------------------------

def _encrypt_material(material: str) -> str:
    return crypto.encrypt(json.dumps({"material": material}))


def _decrypt_material(blob: str) -> str:
    try:
        payload = json.loads(crypto.decrypt(blob))
    except Exception as exc:
        raise ValidationError("secret material is unreadable") from exc
    material = payload.get("material") if isinstance(payload, dict) else None
    if not material:
        raise ValidationError("secret material is unreadable")
    return material


def _read_secret(secret: Secret) -> dict:
    # masked_hint is a fixed sentinel: deriving even a last-4 fragment means
    # decrypting live material in a metadata read path, so reads expose
    # nothing derived from the secret itself.
    return {
        "id": secret.id, "name": secret.name, "kind": secret.kind,
        "current_version_no": secret.current_version_no,
        "expires_at": secret.expires_at, "rotated_at": secret.rotated_at,
        "masked_hint": "****", "owner_org_id": secret.owner_org_id,
        "created_at": secret.created_at, "updated_at": secret.updated_at,
    }


def _require_secret_mutator(db: Session, secret: Secret,
                            user_id: uuid.UUID) -> None:
    if secret.owner_user_id is not None:
        if secret.owner_user_id != user_id:
            raise NotFoundError("secret not found")
        return
    _require_org_root(db, secret.owner_org_id, user_id, "secret not found")


def create_secret(db: Session, data: SecretIn,
                  user_id: uuid.UUID) -> dict:
    owner_user_id, owner_org_id = user_id, None
    if data.owner_org_id is not None:
        _require_org_root(db, data.owner_org_id, user_id,
                          "organization not found")
        owner_user_id, owner_org_id = None, data.owner_org_id
    secret = Secret(owner_user_id=owner_user_id, owner_org_id=owner_org_id,
                    name=data.name.strip(), kind=data.kind,
                    current_version_no=1, expires_at=data.expires_at,
                    created_by=user_id)
    db.add(secret)
    db.flush()
    from tollms.services.secrets.resolution import append_secret_version
    append_secret_version(db, secret, version_no=1,
                          encrypted_blob=_encrypt_material(data.material),
                          kek_id=crypto.current_kid(),
                          created_by=user_id)
    try:
        _audit_org(db, owner_org_id, user_id, "secret.created",
                   secret_id=str(secret.id), name=secret.name, kind=secret.kind)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ConflictError(
            "a secret with this name already exists in this scope") from None
    db.refresh(secret)
    return _read_secret(secret)


def list_secrets(db: Session, user_id: uuid.UUID, *,
                 owner_org_id: uuid.UUID | None = None,
                 limit: int = 50, cursor: str | None = None):
    stmt = select(Secret).where(Secret.is_deleted.is_(False))
    if owner_org_id is not None:
        from tollms.api.orgs.common.guards import _member_org

        _member_org(db, owner_org_id, user_id)
        stmt = stmt.where(Secret.owner_org_id == owner_org_id)
    else:
        org_ids = _member_org_ids(db, user_id)
        if org_ids:
            stmt = stmt.where((Secret.owner_user_id == user_id)
                              | (Secret.owner_org_id.in_(org_ids)))
        else:
            stmt = stmt.where(Secret.owner_user_id == user_id)
    rows, next_cursor = _page(stmt, db, Secret, limit, cursor)
    out = []
    for row in rows:
        try:
            _scope_check_secret(db, row, user_id)
            out.append(_read_secret(row))
        except NotFoundError:
            continue
    return out, next_cursor


def patch_secret(db: Session, secret_id: uuid.UUID, data: SecretPatch,
                 user_id: uuid.UUID) -> dict:
    secret = get_secret(db, secret_id, user_id)
    _require_secret_mutator(db, secret, user_id)
    if data.name is not None and data.name.strip() != secret.name:
        secret.name = data.name.strip()
    if data.expires_at is not None:
        secret.expires_at = data.expires_at
    try:
        _audit_org(db, secret.owner_org_id, user_id, "secret.updated",
                   secret_id=str(secret.id), name=secret.name)
        db.commit()
    except IntegrityError:
        db.rollback()
        raise ConflictError(
            "a secret with this name already exists in this scope") from None
    db.refresh(secret)
    return _read_secret(secret)


def delete_secret(db: Session, secret_id: uuid.UUID,
                  user_id: uuid.UUID) -> None:
    secret = get_secret(db, secret_id, user_id)
    _require_secret_mutator(db, secret, user_id)
    cred_refs = db.scalar(select(func.count(ToolCredential.id)).where(
        ToolCredential.secret_id == secret.id)) or 0
    server_refs = db.scalar(select(func.count(McpServer.id)).where(
        McpServer.secret_id == secret.id,
        McpServer.is_deleted.is_(False))) or 0
    # Audit history (secret_access_events) never blocks deletion: those rows
    # are append-only evidence and are retained after the soft delete.
    if cred_refs or server_refs:
        raise ConflictError(
            "secret is still referenced by a tool credential or server")
    secret.is_deleted = True
    secret.deleted_at = datetime.now(timezone.utc)
    secret.deleted_by = user_id
    _audit_org(db, secret.owner_org_id, user_id, "secret.deleted",
               secret_id=str(secret.id), name=secret.name)
    db.commit()  # versions retained for audit


def rotate_secret(db: Session, secret_id: uuid.UUID, data: RotateIn,
                  user_id: uuid.UUID) -> dict:
    secret = get_secret(db, secret_id, user_id)
    _require_secret_mutator(db, secret, user_id)
    max_no = db.scalar(select(func.max(SecretVersion.version_no)).where(
        SecretVersion.secret_id == secret.id)) or 0
    from tollms.services.secrets.resolution import append_secret_version
    append_secret_version(db, secret, version_no=max_no + 1,
                          encrypted_blob=_encrypt_material(data.material),
                          kek_id=crypto.current_kid(),
                          created_by=user_id)
    secret.current_version_no = max_no + 1
    secret.rotated_at = datetime.now(timezone.utc)
    db.flush()
    _log_access(db, secret, actor_user_id=user_id,
                purpose={"action": "rotate"})
    _audit_org(db, secret.owner_org_id, user_id, "secret.rotated",
               secret_id=str(secret.id), name=secret.name,
               version_no=secret.current_version_no)
    db.commit()
    db.refresh(secret)
    return _read_secret(secret)


def _log_access(db: Session, secret: Secret, *,
                actor_user_id: uuid.UUID | None,
                purpose: dict) -> SecretAccessEvent:
    """Executor-only resolution audit. Never carries material or args."""
    event = SecretAccessEvent(secret_id=secret.id,
                              actor_user_id=actor_user_id,
                              purpose=dict(purpose))
    db.add(event)
    return event


def log_secret_access(db: Session, secret_id: uuid.UUID, *,
                      actor_user_id: uuid.UUID | None,
                      purpose: dict) -> dict:
    """Runtime hook: the executor logs every in-memory resolution here."""
    secret = db.get(Secret, secret_id)
    if secret is None or secret.is_deleted:
        raise NotFoundError("secret not found")
    event = _log_access(db, secret, actor_user_id=actor_user_id,
                        purpose=purpose)
    db.commit()
    db.refresh(event)
    return {"id": event.id, "secret_id": event.secret_id,
            "actor_user_id": event.actor_user_id,
            "purpose": event.purpose, "created_at": event.created_at}


def resolve_secret_material(db: Session, secret_id: uuid.UUID, *,
                            actor_user_id: uuid.UUID | None,
                            purpose: dict) -> str:
    """Executor-only: decrypt the live version in memory + audit the read.

    The plaintext must be used and dropped — never persisted, logged, or
    embedded in rows, spans, or ``tool_invocations``."""
    secret = db.get(Secret, secret_id)
    if secret is None or secret.is_deleted:
        raise NotFoundError("secret not found")
    version = db.scalar(
        select(SecretVersion).where(
            SecretVersion.secret_id == secret.id,
            SecretVersion.version_no == secret.current_version_no))
    if version is None:
        raise NotFoundError("secret version not found")
    material = _decrypt_material(version.encrypted_blob)
    _log_access(db, secret, actor_user_id=actor_user_id, purpose=purpose)
    db.commit()
    return material


def list_access_events(db: Session, secret_id: uuid.UUID,
                       user_id: uuid.UUID, *,
                       limit: int = 50, cursor: str | None = None):
    secret = get_secret(db, secret_id, user_id)
    stmt = select(SecretAccessEvent).where(
        SecretAccessEvent.secret_id == secret.id)
    rows, next_cursor = _page(stmt, db, SecretAccessEvent, limit, cursor)
    return [{"id": e.id, "secret_id": e.secret_id,
             "actor_user_id": e.actor_user_id, "purpose": e.purpose,
             "created_at": e.created_at} for e in rows], next_cursor
