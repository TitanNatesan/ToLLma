"""Shared prompt-execution contract (services home).

Canonical home of the agents<->prompts shared surface (PY-01 item 7):
``validate_agent_slot_bindings`` moved verbatim from
``tollms.api.prompts.service``; the agent-visibility predicates moved
verbatim from ``tollms.api.agents.service``. Both API domains depend
downward on this module and never import each other. Leaf: imports ONLY
models/*, core/*, sibling services leaves and stdlib. Never ``tollms.api``.
"""

from __future__ import annotations

import re
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.core.exceptions import NotFoundError, ValidationError
from tollms.models.agents import Agent, AgentGrant, AgentVersion
from tollms.models.organization import Membership, MembershipState, TeamMembership
from tollms.models.prompts import (
    PUBLISHED,
    PromptAssociation,
    PromptTemplate,
    PromptVersion,
)
from tollms.services.agents.membership import member_org_ids
from tollms.services.orgs.guards import member_org as _member_org

GRANT_RANK = {"viewer": 1, "runner": 1, "editor": 2}
# Duplicated by value in tollms.api.agents.service.GRANT_RANK: services
# cannot import api, so both maps must be kept in sync by hand.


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


def _scope_check_agent(db: Session, agent: Agent, user_id: uuid.UUID) -> None:
    """Visibility gate in order: personal owner, ACTIVE org member (org
    agents), direct/team grant, then org-wide visibility — else 404."""
    if agent.owner_user_id is not None:
        if agent.owner_user_id == user_id:
            return
    elif agent.owner_org_id is not None:
        try:
            _member_org(db, agent.owner_org_id, user_id)
            return
        except NotFoundError:
            pass  # fall through to grant/visibility checks below
    if _user_grant(db, agent, user_id) is not None:
        return
    if (agent.visibility == "org" and agent.owner_org_id is not None
            and agent.owner_org_id in member_org_ids(db, user_id)):
        return
    raise NotFoundError("agent not found")


def get_visible_agent(db: Session, agent_id: uuid.UUID, user_id: uuid.UUID) -> Agent:
    """404-oracle agent read (mirrors api.agents.service.get_agent scope)."""
    agent = db.get(Agent, agent_id)
    if agent is None or agent.is_deleted:
        raise NotFoundError("agent not found")
    _scope_check_agent(db, agent, user_id)
    return agent


def require_agent_role(db: Session, agent: Agent, user_id: uuid.UUID,
                       minimum: str) -> None:
    """Owner always passes; grants pass at rank (editor >= viewer/runner)."""
    if agent.owner_user_id == user_id:
        return
    if agent.owner_org_id is not None:
        try:
            _member_org(db, agent.owner_org_id, user_id)
            return
        except NotFoundError:
            pass
    grant = _user_grant(db, agent, user_id)
    if grant is not None and GRANT_RANK[grant.role] >= GRANT_RANK[minimum]:
        return
    raise NotFoundError("agent not found")


def require_agent_version_visible(
    db: Session, agent_version_id: uuid.UUID, user_id: uuid.UUID,
) -> AgentVersion:
    """404-oracle: the agent version must exist and its agent must be
    visible to the caller. Never 403, never leaks other scopes."""
    version = db.get(AgentVersion, agent_version_id)
    if version is None:
        raise NotFoundError("agent version not found")
    get_visible_agent(db, version.agent_id, user_id)
    return version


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


_VAR_RE = re.compile(r"\{\{\s*([A-Za-z0-9_.]+)\s*\}\}")


def _render_prompt_version(
    version: PromptVersion, variables: dict[str, str] | None,
) -> dict:
    variables = dict(variables or {})

    def _fill(text: str | None) -> str:
        if not text:
            return ""
        return _VAR_RE.sub(lambda m: variables.get(m.group(1), m.group(0)), text)

    names: list[str] = []
    for text in (version.system_text, version.user_template):
        for match in _VAR_RE.finditer(text or ""):
            name = match.group(1)
            if name not in names:
                names.append(name)
    missing = [n for n in names if not (variables.get(n) or "").strip()]
    return {
        "system_text": _fill(version.system_text),
        "user_text": _fill(version.user_template),
        "missing": missing,
    }


def render_live_agent_prompts(
    db: Session, agent_version_id: uuid.UUID,
    variables: dict[str, str] | None = None,
) -> list[dict]:
    """Render every live bound prompt slot for an agent version.

    Latest association per slot wins; superseded history is ignored. A slot
    whose bound version is no longer published or whose template is deleted
    is skipped (never widens execution with stale prompt content).
    """
    try:
        rows = list(db.scalars(
            select(PromptAssociation).where(
                PromptAssociation.agent_version_id == agent_version_id
            ).order_by(
                PromptAssociation.slot,
                PromptAssociation.created_at.desc(),
                PromptAssociation.id.desc(),
            )))
    except Exception:
        return []
    seen_slots: set[str] = set()
    rendered: list[dict] = []
    for row in rows:
        if row.slot in seen_slots:
            continue
        seen_slots.add(row.slot)
        try:
            version = db.get(PromptVersion, row.prompt_version_id)
            template = (db.get(PromptTemplate, version.template_id)
                        if version is not None else None)
        except Exception:
            continue
        if (version is None or template is None or template.is_deleted
                or version.status != PUBLISHED):
            continue
        out = _render_prompt_version(version, variables)
        rendered.append({
            "slot": row.slot,
            "prompt_version_id": version.id,
            "template_id": template.id,
            **out,
        })
    return rendered


def render_prompt_version(
    db: Session, prompt_version_id: uuid.UUID,
    variables: dict[str, str] | None = None,
) -> dict:
    """Render one immutable prompt version (used by eval/execution paths)."""
    version = db.get(PromptVersion, prompt_version_id)
    if version is None:
        raise NotFoundError("prompt version not found")
    template = db.get(PromptTemplate, version.template_id)
    if template is None or template.is_deleted:
        raise NotFoundError("prompt template not found")
    return _render_prompt_version(version, variables)
