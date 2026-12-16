"""Agent-run feature service: orchestration + validation over the engines.

Routers stay thin; provider I/O lives in ``services.agents.executor`` (via
the gateway seam) and ``services.gateway``. Raw SQL against the canonical
ERD columns — no ORM import on tables the models agent owns.
"""

from __future__ import annotations

import logging
import uuid
from decimal import Decimal
from typing import Any, Callable

from sqlalchemy import text
from sqlalchemy.orm import Session

from tollms.core.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from tollms.services.agents import executor as executor_engine
from tollms.services.agents import retrieval as retrieval_engine
from tollms.services.agents import runtime as agent_runtime
from tollms.services.agents import worker as agent_worker
from tollms.services.agents.attribution import (
    check_can_run,
    has_runner_grant,
    table_exists,
)

logger = logging.getLogger(__name__)

# Deployment wiring seam: tests inject fakes here; production leaves model
# calls to the resolved gateway adapter and tool calls to the real registry
# builder (wired by default below — never a production None gap).
DEFAULT_MODEL_CALL: Callable | None = None
DEFAULT_TOOL_CALL: Callable | None = agent_runtime.default_tool_call_builder
# Test-only escape hatch for the fail-closed unresolvable-model path in
# ``public_invoke`` (M-fake-gate). Production leaves this False: an agent
# whose model cannot be resolved never runs, even when a model_call seam is
# injected. Tests covering invoke plumbing with mock models set it True via
# monkeypatch instead of silently running without a spend gate.
ALLOW_UNRESOLVED_MODEL_FOR_TESTS = False

AGENT_KEYS = ["id", "owner_user_id", "owner_org_id", "name", "active_version_id"]

VERSION_KEYS = ["id", "agent_id", "version_no", "instructions",
                "model_config", "memory_config", "execution_limits",
                "status", "published_at", "created_by", "created_at"]


def get_agent(db: Session, agent_id: uuid.UUID) -> dict | None:
    """One agent row, or None. Soft-deleted rows read as missing."""
    if not table_exists(db, "agents"):
        return None
    try:
        row = db.execute(text(
            "SELECT id, owner_user_id, owner_org_id, name, active_version_id "
            "FROM agents WHERE id = :id AND is_deleted = false"),
            {"id": agent_id},
        ).first()
    except Exception:
        logger.warning("agent_runs: agent lookup failed", exc_info=True)
        return None
    return None if row is None else dict(zip(AGENT_KEYS, row))


def get_version(db: Session, version_id: uuid.UUID) -> dict | None:
    """One agent version row, or None."""
    if not table_exists(db, "agent_versions"):
        return None
    try:
        row = db.execute(text(
            "SELECT id, agent_id, version_no, instructions, model_config, "
            "memory_config, execution_limits, status, published_at, "
            "created_by, created_at FROM agent_versions WHERE id = :id"),
            {"id": version_id},
        ).first()
    except Exception:
        logger.warning("agent_runs: version lookup failed", exc_info=True)
        return None
    return None if row is None else dict(zip(VERSION_KEYS, row))


def resolve_version(db: Session, agent: dict, version_no: int | None,
                    *, public: bool) -> dict:
    """Version pin or the published pointer. Drafts test; public needs published."""
    if version_no is not None:
        row = db.execute(text(
            "SELECT id, agent_id, version_no, instructions, model_config, "
            "memory_config, execution_limits, status, published_at, "
            "created_by, created_at FROM agent_versions "
            "WHERE agent_id = :agent AND version_no = :no"),
            {"agent": agent["id"], "no": version_no},
        ).first()
        if row is None:
            raise NotFoundError("agent version not found")
        version = dict(zip(VERSION_KEYS, row))
    else:
        pointer = agent.get("active_version_id")
        if pointer is None:
            raise ConflictError("agent has no published version")
        version = get_version(db, pointer)
        if version is None:
            raise NotFoundError("agent version not found")
    if version["agent_id"] != agent["id"]:
        raise NotFoundError("agent version not found")
    if version["status"] == "archived":
        raise ConflictError("agent version is archived")
    if public and version["status"] != "published":
        raise ConflictError("agent version is not published")
    return version


def _check_conversation(db: Session, conversation_id: uuid.UUID,
                        user_id: uuid.UUID) -> None:
    row = db.execute(text(
        "SELECT user_id FROM conversations WHERE id = :id"),
        {"id": conversation_id},
    ).first()
    if row is None or row[0] != user_id:
        raise NotFoundError("conversation not found")


def _guardrail_pre(db: Session, input_text: str, run: dict,
                   request_id: str) -> None:
    """Deterministic pre-check; blocks raise, engine errors fail open."""
    try:
        from tollms.services.guardrails import enforcement as guardrail_engine

        guardrail_engine.check_pre_sync(
            db, text=input_text[:32000],
            user_id=run["owner_user_id"], org_id=run["owner_org_id"],
            api_key_id=run.get("api_key_id"), source="agent",
            endpoint="agent_run", request_id=request_id,
            agent_version_id=run.get("agent_version_id"))
    except (ForbiddenError, NotFoundError):
        raise
    except Exception:
        logger.warning("agent_runs: guardrail pre failed (fail-open)",
                       exc_info=True)


def _resolve_provider_model(db: Session, version: dict,
                              user_id: uuid.UUID | None,
                              org_id: uuid.UUID | None) -> tuple[Any, Any]:
    """Provider/model pair for a version (single gateway resolution path)."""
    return agent_runtime.resolve_provider_model(db, version, user_id, org_id)


def _gateway_model_call(db: Session, version: dict,
                        user_id: uuid.UUID | None,
                        org_id: uuid.UUID | None) -> Callable:
    """Model seam bound to the resolved provider/model via the gateway."""
    return agent_runtime.gateway_model_call(db, version, user_id, org_id)


def _accounting_context(provider: Any, model: Any) -> dict[str, Any]:
    """Per-step accounting context (provider/model attribution)."""
    return agent_runtime.accounting_context(provider, model)


def _tool_seam(tool_call: Callable | None) -> Callable | None:
    if tool_call is not None:
        return tool_call
    if DEFAULT_TOOL_CALL is not agent_runtime.default_tool_call_builder:
        return DEFAULT_TOOL_CALL
    return None


def _model_seam(model_call: Callable | None) -> Callable | None:
    return model_call if model_call is not None else DEFAULT_MODEL_CALL


def _start_run(
    db: Session, *, agent: dict, version: dict, initiated_by: uuid.UUID,
    api_key_id: uuid.UUID | None, conversation_id: uuid.UUID | None,
    idempotency_key: str, trace_id: str, input_text: str,
    model_call: Callable | None, tool_call: Callable | None,
    spend_gate: Callable[[Decimal], None] | None = None,
    spend_gate_factory: Callable[[dict], Callable[[Decimal], None] | None] | None = None,
    grant_check: Callable[[], bool] | None = None,
    accounting_context: dict | None = None,
    retrieve: Callable | None = None,
    memory_hook: Callable | None = None,
) -> tuple[dict, bool]:
    """Persist encrypted input + create a queued run; never executes here.

    Callers authorize first (owner/runner/key scope) and validate the run's
    model wiring before this point. Guardrails, provider calls and tool
    execution happen asynchronously in the platform durable worker.
    """
    del spend_gate, spend_gate_factory, grant_check, accounting_context
    run, replayed = executor_engine.create_run(
        db, agent_id=agent["id"], agent_version_id=version["id"],
        owner_user_id=agent["owner_user_id"], owner_org_id=agent["owner_org_id"],
        initiated_by_user_id=initiated_by, api_key_id=api_key_id,
        conversation_id=conversation_id, trace_id=trace_id,
        idempotency_key=idempotency_key, input_text=input_text,
    )
    if replayed:
        return run, True
    if agent.get("owner_org_id") is not None:
        try:
            from tollms.services.orgs.audit import audit as _audit

            _audit(db, agent["owner_org_id"], initiated_by, "agent.run_started",
                   run_id=str(run["id"]), agent_id=str(agent["id"]))
            db.commit()
        except Exception:
            db.rollback()
            logger.warning("agent_runs: org run audit write failed", exc_info=True)
    seam_model = _model_seam(model_call)
    seam_tool = _tool_seam(tool_call)
    if seam_model is not None or seam_tool is not None or retrieve is not None or memory_hook is not None:
        agent_worker.register_seams(
            run["id"], model_call=seam_model, tool_call=seam_tool,
            retrieve=retrieve, memory_hook=memory_hook)
    return run, False


def _active_org_member(db: Session, org_id: uuid.UUID,
                       user_id: uuid.UUID) -> bool:
    """Fail-closed ACTIVE org membership probe for run/agent access."""
    try:
        from sqlalchemy import select as sa_select

        from tollms.models.organization import Membership, MembershipState

        hit = db.scalar(sa_select(Membership.id).where(
            Membership.org_id == org_id,
            Membership.user_id == user_id,
            Membership.is_deleted.is_(False),
            Membership.state == MembershipState.ACTIVE.value,
        ).limit(1))
        return hit is not None
    except Exception:
        logger.warning("agent_runs: org membership check failed (fail-closed)",
                       exc_info=True)
        return False


def _require_org_root_or_runner(db: Session, agent: dict, user_id: uuid.UUID,
                                team_ids: tuple) -> None:
    """Org test-invoke is high-risk: org-root or runner grant only."""
    from tollms.services.orgs.membership import require_org_root

    try:
        require_org_root(db, agent["owner_org_id"], user_id,
                         not_found="agent not found")
        return
    except NotFoundError:
        pass
    if has_runner_grant(db, agent["id"], user_id, team_ids):
        return
    raise NotFoundError("agent not found")


def test_invoke(
    db: Session, *, agent_id: uuid.UUID, user_id: uuid.UUID,
    team_ids: tuple = (), input_text: str,
    conversation_id: uuid.UUID | None = None,
    idempotency_key: str | None = None, version_no: int | None = None,
    model_call: Callable | None = None, tool_call: Callable | None = None,
    retrieve: Callable | None = None, memory_hook: Callable | None = None,
) -> tuple[dict, bool]:
    """Session test-invoke: authorize + validate model, then queue (202)."""
    agent = get_agent(db, agent_id)
    if agent is None:
        raise NotFoundError("agent not found")
    if agent.get("owner_org_id") is not None:
        _require_org_root_or_runner(db, agent, user_id, team_ids)
    else:
        check_can_run(db, agent, user_id, team_ids)
    version = resolve_version(db, agent, version_no, public=False)
    if conversation_id is not None:
        _check_conversation(db, conversation_id, user_id)
    key = idempotency_key or f"test-{uuid.uuid4().hex}"
    trace_id = f"tr_{uuid.uuid4().hex[:24]}"
    model_override = _model_seam(model_call)
    if model_override is None:
        try:
            _gateway_model_call(db, version, user_id, agent.get("owner_org_id"))
        except (NotFoundError, ValidationError):
            raise
        except Exception:
            logger.warning("agent_runs: model seam setup failed", exc_info=True)
            raise ValidationError("agent model is not available") from None
    return _start_run(
        db, agent=agent, version=version, initiated_by=user_id,
        api_key_id=None, conversation_id=conversation_id,
        idempotency_key=key, trace_id=trace_id, input_text=input_text,
        model_call=model_override, tool_call=_tool_seam(tool_call),
        retrieve=retrieve, memory_hook=memory_hook,
    )


def public_invoke(
    db: Session, *, agent_id: uuid.UUID, ctx: Any, input_text: str,
    conversation_id: uuid.UUID | None = None,
    idempotency_key: str | None = None,
    model_call: Callable | None = None, tool_call: Callable | None = None,
    retrieve: Callable | None = None, memory_hook: Callable | None = None,
) -> tuple[dict, bool]:
    """Key-authed invoke: authorize + validate model, then queue (202)."""
    agent = get_agent(db, agent_id)
    if agent is None:
        raise NotFoundError("agent not found")
    key_user_id = getattr(ctx, "user_id", None)
    if key_user_id is None:
        raise NotFoundError("agent not found")
    if agent.get("owner_user_id") is not None:
        if agent["owner_user_id"] != key_user_id:
            raise NotFoundError("agent not found")
    elif agent.get("owner_org_id") is not None:
        if getattr(ctx, "org_id", None) != agent["owner_org_id"]:
            raise NotFoundError("agent not found")
        if not _active_org_member(db, agent["owner_org_id"], key_user_id):
            raise NotFoundError("agent not found")
    else:
        raise NotFoundError("agent not found")
    if not has_runner_grant(
            db, agent["id"], key_user_id) and not _key_owner_matches(db, agent, ctx):
        raise NotFoundError("agent not found")
    version = resolve_version(db, agent, None, public=True)
    if conversation_id is not None:
        _check_conversation(db, conversation_id, key_user_id)
    key = idempotency_key or f"invoke-{uuid.uuid4().hex}"
    trace_id = f"tr_{uuid.uuid4().hex[:24]}"
    model_override = _model_seam(model_call)
    provider = model = None
    try:
        provider, model = _resolve_provider_model(
            db, version, key_user_id, agent.get("owner_org_id"))
    except (NotFoundError, ValidationError):
        if model_override is None or not ALLOW_UNRESOLVED_MODEL_FOR_TESTS:
            raise
        logger.warning("agent_runs: model unresolvable (test-only path)")
    except Exception as exc:
        if model_override is None or not ALLOW_UNRESOLVED_MODEL_FOR_TESTS:
            raise ValidationError(f"agent model is not available: {exc}") from exc
        logger.warning("agent_runs: model unresolvable (test-only path)")
    if model_override is None and provider is not None:
        try:
            _gateway_model_call(db, version, key_user_id, agent.get("owner_org_id"))
        except (NotFoundError, ValidationError):
            raise
        except Exception:
            logger.warning("agent_runs: model seam setup failed", exc_info=True)
            raise ValidationError("agent model is not available") from None
    return _start_run(
        db, agent=agent, version=version, initiated_by=key_user_id,
        api_key_id=getattr(ctx, "key_id", None),
        conversation_id=conversation_id, idempotency_key=key,
        trace_id=trace_id, input_text=input_text,
        model_call=model_override, tool_call=_tool_seam(tool_call),
        retrieve=retrieve, memory_hook=memory_hook,
        accounting_context=_accounting_context(provider, model),
    )


def _key_owner_matches(db: Session, agent: dict, ctx: Any) -> bool:
    """Key owner is the agent owner (personal key) or a live org member."""
    if agent.get("owner_user_id") is not None:
        return agent["owner_user_id"] == getattr(ctx, "user_id", None)
    if agent.get("owner_org_id") is not None:
        return getattr(ctx, "org_id", None) == agent["owner_org_id"]
    return False


def get_run_or_404(db: Session, run_id: uuid.UUID, user_id: uuid.UUID,
                   team_ids: tuple = ()) -> dict:
    """Inspector read: run owner scope or runner grant, else 404-oracle.

    Fail closed unless attribution is complete and agrees with the agent's
    owner scope: ownerless runs and mismatched agent/run scopes are hidden.
    """
    run = executor_engine.get_run(db, run_id)
    if run is None:
        raise NotFoundError("run not found")
    owner_uid = run.get("owner_user_id")
    owner_oid = run.get("owner_org_id")
    if (owner_uid is None) == (owner_oid is None):
        raise NotFoundError("run not found")
    agent = get_agent(db, run["agent_id"])
    if agent is None:
        raise NotFoundError("run not found")
    if owner_uid is not None:
        if (agent.get("owner_user_id") != owner_uid
                or agent.get("owner_org_id") is not None):
            raise NotFoundError("run not found")
        if owner_uid != user_id and not has_runner_grant(
                db, run["agent_id"], user_id, team_ids):
            raise NotFoundError("run not found")
    else:
        if (agent.get("owner_org_id") != owner_oid
                or agent.get("owner_user_id") is not None):
            raise NotFoundError("run not found")
        if not _active_org_member(db, owner_oid, user_id) and not has_runner_grant(
                db, run["agent_id"], user_id, team_ids):
            raise NotFoundError("run not found")
    return run


def authorize_approval_decider(db: Session, run: dict, user_id: uuid.UUID,
                               team_ids: tuple = ()) -> None:
    """Approval decisions on org runs require org-root (fail-closed).

    Personal runs were already scoped by get_run_or_404 (owner or runner);
    org runs additionally require organization-root authority so ordinary
    members cannot approve high-risk tool calls.
    """
    if run.get("owner_org_id") is None:
        return
    from tollms.services.orgs.membership import require_org_root

    require_org_root(db, run["owner_org_id"], user_id,
                     not_found="run not found")


def list_steps_or_404(db: Session, run_id: uuid.UUID, user_id: uuid.UUID,
                      team_ids: tuple = ()) -> tuple[dict, list[dict]]:
    """Run + step ledger (refs only — steps never carry bodies)."""
    run = get_run_or_404(db, run_id, user_id, team_ids)
    return run, executor_engine.list_steps(db, run_id)


def cancel_or_404(db: Session, run_id: uuid.UUID, user_id: uuid.UUID,
                  team_ids: tuple = ()) -> dict:
    """Cancel a live run; terminal rows return untouched (idempotent)."""
    run = get_run_or_404(db, run_id, user_id, team_ids)
    if run.get("owner_org_id") is not None:
        authorize_approval_decider(db, run, user_id, team_ids)
    updated = executor_engine.cancel_run(db, run["id"], cancelled_by=user_id)
    if updated is None:
        raise NotFoundError("run not found")
    return updated


def decide_or_404(db: Session, approval_id: uuid.UUID, user_id: uuid.UUID,
                  *, approved: bool, note: str | None = None,
                  team_ids: tuple = ()) -> dict:
    """Approval decision + resume. Reject parks the run terminal."""
    row = db.execute(text(
        "SELECT run_id FROM agent_approvals WHERE id = :id"),
        {"id": approval_id},
    ).first() if table_exists(db, "agent_approvals") else None
    if row is None:
        raise NotFoundError("approval not found")
    run_scope = get_run_or_404(db, row[0], user_id, team_ids)
    authorize_approval_decider(db, run_scope, user_id, team_ids)
    from tollms.services.tools import approvals as approvals_engine

    run = approvals_engine.decide(
        db, approval_id=approval_id, decider_user_id=user_id,
        approved=approved, note=note,
        is_admin=approvals_engine.is_platform_admin(db, user_id))
    if run is None:
        raise NotFoundError("approval not found")
    return run


def retrieval_for_version(db: Session,
                          agent_version_id: uuid.UUID) -> dict:
    """Inspector hook: per-resource embedding pins for one version (5.3)."""
    return retrieval_engine.resolve_agent_retrieval(db, agent_version_id)


def caller_team_ids(db: Session, user_id: uuid.UUID) -> tuple:
    """Team ids behind a session caller (agent grant team checks)."""
    try:
        from sqlalchemy import select

        from tollms.models.organization import Membership, MembershipState, TeamMembership

        membership_ids = select(Membership.id).where(
            Membership.user_id == user_id,
            Membership.is_deleted.is_(False),
            Membership.state == MembershipState.ACTIVE.value,
        )
        return tuple(db.scalars(select(TeamMembership.team_id).where(
            TeamMembership.team_id.is_not(None),
            TeamMembership.membership_id.in_(membership_ids),
        )).all())
    except Exception:
        logger.warning("agent_runs: team lookup failed", exc_info=True)
        return ()


def pending_for_run(db: Session, run_id: uuid.UUID) -> list[dict]:
    """Pending approval rows for a run (inspector + SSE)."""
    return executor_engine.list_pending_approvals(db, run_id)


def list_approvals_or_404(db: Session, run_id: uuid.UUID, user_id: uuid.UUID,
                          team_ids: tuple = (),
                          status: str | None = None) -> list[dict]:
    """All approval rows for a run incl. decided ones (decision_note read)."""
    run = get_run_or_404(db, run_id, user_id, team_ids)
    return executor_engine.list_approvals(db, run["id"], status=status)


def get_approval_or_404(db: Session, approval_id: uuid.UUID,
                        user_id: uuid.UUID,
                        team_ids: tuple = ()) -> dict:
    """One approval row in the caller's run scope, else 404-oracle."""
    approval = executor_engine.get_approval(db, approval_id)
    if approval is None:
        raise NotFoundError("approval not found")
    get_run_or_404(db, approval["run_id"], user_id, team_ids)
    return approval
