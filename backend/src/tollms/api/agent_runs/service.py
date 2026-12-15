"""Agent-run feature service: orchestration + validation over the engines.

Routers stay thin; provider I/O lives in ``services.agents.executor`` (via
the gateway seam) and ``services.gateway``. Raw SQL against the canonical
ERD columns — no ORM import on tables the models agent owns.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Callable

from sqlalchemy import text
from sqlalchemy.orm import Session

from tollms.core.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    TooManyRequestsError,
    ValidationError,
)
from tollms.services.agents import executor as executor_engine
from tollms.services.agents import retrieval as retrieval_engine
from tollms.services.agents.attribution import (
    check_can_run,
    has_runner_grant,
    table_exists,
)

logger = logging.getLogger(__name__)

# Deployment wiring seam: when set, invoke paths use these instead of
# resolving the gateway default. Tests inject fakes here; production leaves
# them None so every model call goes through the resolved gateway adapter.
DEFAULT_MODEL_CALL: Callable | None = None
DEFAULT_TOOL_CALL: Callable | None = None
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
            endpoint="agent_run", request_id=request_id)
    except (ForbiddenError, NotFoundError):
        raise
    except Exception:
        logger.warning("agent_runs: guardrail pre failed (fail-open)",
                       exc_info=True)


def _resolve_provider_model(db: Session, version: dict,
                              user_id: uuid.UUID | None,
                              org_id: uuid.UUID | None) -> tuple[Any, Any]:
    """Provider/model pair for a version (single gateway resolution path)."""
    from tollms.services.gateway.model_resolution import resolve_model

    model_config = dict(version.get("model_config") or {})
    identifier = model_config.get("model_id") or model_config.get("model")
    if not identifier:
        raise ValidationError("agent version has no model configured")
    org_ids = [org_id] if org_id is not None else None
    resolved = resolve_model(db, str(identifier), user_id, org_ids=org_ids)
    return resolved.provider, resolved.model


def _gateway_model_call(db: Session, version: dict,
                        user_id: uuid.UUID | None,
                        org_id: uuid.UUID | None) -> Callable:
    """Model seam bound to the resolved provider/model via the gateway."""
    from tollms.services.provider_credentials import decrypted_credentials

    provider, model = _resolve_provider_model(db, version, user_id, org_id)
    credentials = decrypted_credentials(provider)
    return executor_engine.build_gateway_model_call(provider, model, credentials)


def _public_spend_gate(db: Session, ctx: Any, provider: Any, model: Any,
                       run: dict, org_cap: Any) -> Callable[[Decimal], None]:
    """Per-step gate: shared key policy first, then the durable hold mirror."""
    from tollms.services.budgets import holds as holds_engine
    from tollms.services.gateway import key_policy as key_policy_engine

    scope_type = "org" if run["owner_org_id"] is not None else "user"
    scope_id = run["owner_org_id"] or run["owner_user_id"]
    step_no = {"n": 0}

    def _gate(total: Decimal) -> None:
        step_no["n"] += 1
        key_policy_engine.enforce_chat_policy(
            db, ctx, provider, model, 0, Decimal("0.01"),
            f"{run['trace_id']}:step{step_no['n']}", None, org_cap,
        )
        holds_engine.create_hold(
            db, scope_type=scope_type, scope_id=scope_id,
            amount_usd=Decimal("0.01"), api_key_id=getattr(ctx, "key_id", None),
            run_id=run["id"],
        )

    return _gate


def _session_spend_gate(db: Session, run: dict) -> Callable[[Decimal], None]:
    """Per-step pool-cap gate for session (keyless) runs.

    Mirrors the public gate's pool position without a key context: every
    billable step denies when a covering user/org pool is breached (the run
    then fails, same as the public budget path). Usage itself is recorded on
    the run ledger — the executor rolls tokens/cost into ``agent_runs`` per
    step — so there is deliberately no Valkey hold mirror here (no key to
    reserve against; session spend never touches the key ledgers).

    Fail-CLOSED: the pool position comes from ``check_pools_closed`` — a
    pool lookup that cannot be evaluated denies (503) instead of allowing
    unseen spend. The pre-existing fail-open in ``services.gateway.limits``
    (a Valkey outage allows public key-authed traffic) is deliberately
    untouched: accepted pre-existing risk for the key-authed plane, while
    these NEW V2 session paths never spend they cannot see.
    """
    from tollms.core.exceptions import ServiceUnavailableError

    from tollms.services.budgets import pools as pools_engine

    ids = {"key_id": None, "user_id": run["owner_user_id"],
           "org_id": run["owner_org_id"]}

    def _gate(total: Decimal) -> None:
        del total
        try:
            hit = pools_engine.check_pools_closed(
                db, estimated_cost=Decimal("0.01"), **ids)
        except ServiceUnavailableError:
            raise
        except Exception:
            logger.warning("agent_runs: session pool check failed (fail-closed)",
                           exc_info=True)
            raise ServiceUnavailableError("budget pool check unavailable") from None
        if hit is not None:
            raise TooManyRequestsError(hit[0])

    return _gate


def settle_run_holds(db: Session, run: dict, ctx: Any = None,
                     provider: Any = None, model: Any = None) -> None:
    """Close outstanding run holds, recording actuals exactly once.

    Per-step ``$0.01`` holds are enforcement reservations only: they all flip
    to refunded (durable audit; Valkey heals by TTL — same rule as the
    cancel/reconciler paths). Each refunded hold emits a ``hold.refunded``
    outbox event (MONEY-004), consistent with the internal-seam refunds. A
    succeeded run then reconciles its real totals through ONE
    ``reconcile_chat_usage`` call, so N steps total exactly 1x actuals
    instead of settling every hold with the full run totals (Nx).

    Tx ownership: ``holds.refund_hold`` owns its commit boundary (budget cell
    owns ``holds.py`` — not restructured here), so each outbox event follows
    in its own commit via ``append_best_effort`` (same two-commit window as
    the internal seam; crash between commits = terminal hold, lost event —
    the MONEY-002 accepted limitation). Same-tx join is forbidden without
    restructuring the holds engine.
    """
    if not table_exists(db, "budget_holds"):
        return
    try:
        from tollms.services.budgets import holds as holds_engine
        from tollms.services.gateway import key_policy as key_policy_engine
        from tollms.services.outbox import append as _outbox

        trace_id = run.get("trace_id")
        status = run.get("status")
        # Internal-seam refund reasons are cancel|fail|timeout|duplicate: map
        # the run outcome onto that enum (succeeded/parked holds are
        # superseded by the single actuals reconcile -> duplicate).
        if status == "cancelled":
            reason = "cancel"
        elif status == "failed":
            reason = "fail"
        else:
            reason = "duplicate"
        hold_ids = [row[0] for row in db.execute(text(
            "SELECT id FROM budget_holds WHERE run_id = :run AND status = 'held'"),
            {"run": run["id"]},
        ).all()]
        for hold_id in hold_ids:
            refunded = holds_engine.refund_hold(db, hold_id, ctx=None)
            if refunded is None or getattr(refunded, "status", None) != "refunded":
                continue
            # Deterministic per-hold request_id: distinct across the run's N
            # holds (the money-event partial UQ is on (request_id, type), so
            # a shared trace_id would collapse N refunds into one row), and
            # replay-safe (a re-refund adopts the existing row, never dupes).
            request_id = f"{trace_id}:hold:{refunded.id}"
            _outbox.append_best_effort(db, [{
                "aggregate": "hold",
                "aggregate_id": str(refunded.id),
                "type": "hold.refunded",
                "payload": {
                    "hold_id": str(refunded.id),
                    "scope_type": refunded.scope_type,
                    "scope_id": str(refunded.scope_id),
                    "amount_micros": refunded.amount_micros,
                    "status": refunded.status,
                    "request_id": request_id,
                    "reason": reason,
                    "run_id": str(run["id"]),
                    "trace_id": trace_id,
                },
                "request_id": request_id,
            }])
        if (run.get("status") == "succeeded" and ctx is not None
                and provider is not None and model is not None):
            key_policy_engine.reconcile_chat_usage(
                ctx, provider_id=provider.id, model_id=model.id,
                tokens=int(run.get("total_tokens") or 0),
                cost=Decimal(str(run.get("total_cost_usd") or 0)),
                request_id=run["trace_id"], org_cap=None,
            )
    except Exception:
        logger.warning("agent_runs: hold settlement failed", exc_info=True)


def _start_run(
    db: Session, *, agent: dict, version: dict, initiated_by: uuid.UUID,
    api_key_id: uuid.UUID | None, conversation_id: uuid.UUID | None,
    idempotency_key: str, trace_id: str, input_text: str,
    model_call: Callable | None, tool_call: Callable | None,
    spend_gate: Callable[[Decimal], None] | None = None,
    spend_gate_factory: Callable[[dict], Callable[[Decimal], None] | None] | None = None,
    grant_check: Callable[[], bool] | None = None,
) -> tuple[dict, bool]:
    """Invoke contract: callers authorize FIRST (``test_invoke`` runs
    ``check_can_run``; ``public_invoke`` runs the key-owner/grant checks, both
    404-oracle before any replay read), then ``create_run`` replays only
    within this agent's owner scope — a client key from another tenant can
    never resolve (or leak trace/cost from) a foreign run.

    Failure handling: if the spend gate, guardrail pre-check, or executor
    raises after the run row exists, the run is marked failed
    (``invocation_failed``) before the error re-raises; a failed status
    write is logged and swallowed so the original error still propagates."""
    run, replayed = executor_engine.create_run(
        db, agent_id=agent["id"], agent_version_id=version["id"],
        owner_user_id=agent["owner_user_id"], owner_org_id=agent["owner_org_id"],
        initiated_by_user_id=initiated_by, api_key_id=api_key_id,
        conversation_id=conversation_id, trace_id=trace_id,
        idempotency_key=idempotency_key,
    )
    if replayed:
        return run, True
    try:
        if spend_gate is None and spend_gate_factory is not None:
            spend_gate = spend_gate_factory(run)
        _guardrail_pre(db, input_text, run, trace_id)
        started = datetime.now(timezone.utc)
        finished = executor_engine.run_loop(
            db, run["id"], input_text, model_call=model_call,
            tool_call=tool_call, spend_gate=spend_gate, grant_check=grant_check,
        )
        latency_ms = int((datetime.now(timezone.utc) - started).total_seconds() * 1000)
        try:
            db.execute(text("UPDATE agent_runs SET latency_ms = :ms WHERE id = :id"),
                       {"ms": latency_ms, "id": run["id"]})
            db.commit()
        except Exception:
            db.rollback()
        return executor_engine.get_run(db, run["id"]) or finished, False
    except Exception:
        try:
            db.rollback()
            executor_engine.set_run_status(
                db, run["id"], "failed", error_code="invocation_failed",
                finished=True)
        except Exception:
            logger.warning("agent_runs: failed to mark run failed",
                           exc_info=True)
        raise


def test_invoke(
    db: Session, *, agent_id: uuid.UUID, user_id: uuid.UUID,
    team_ids: tuple = (), input_text: str,
    conversation_id: uuid.UUID | None = None,
    idempotency_key: str | None = None, version_no: int | None = None,
    model_call: Callable | None = None, tool_call: Callable | None = None,
) -> tuple[dict, bool]:
    """Session test-invoke: owner scope or runner grant, version caps enforced."""
    agent = get_agent(db, agent_id)
    if agent is None:
        raise NotFoundError("agent not found")
    check_can_run(db, agent, user_id, team_ids)
    version = resolve_version(db, agent, version_no, public=False)
    if conversation_id is not None:
        _check_conversation(db, conversation_id, user_id)
    key = idempotency_key or f"test-{uuid.uuid4().hex}"
    trace_id = f"tr_{uuid.uuid4().hex[:24]}"
    gateway_call = model_call or DEFAULT_MODEL_CALL
    if gateway_call is None:
        try:
            gateway_call = _gateway_model_call(
                db, version, user_id, agent.get("owner_org_id"))
        except (NotFoundError, ValidationError):
            raise
        except Exception:
            logger.warning("agent_runs: model seam setup failed", exc_info=True)
            raise ValidationError("agent model is not available") from None
    return _start_run(
        db, agent=agent, version=version, initiated_by=user_id,
        api_key_id=None, conversation_id=conversation_id,
        idempotency_key=key, trace_id=trace_id, input_text=input_text,
        model_call=gateway_call,
        tool_call=tool_call or DEFAULT_TOOL_CALL, spend_gate=None,
        spend_gate_factory=lambda run: _session_spend_gate(db, run),
        grant_check=None,
    )


def public_invoke(
    db: Session, *, agent_id: uuid.UUID, ctx: Any, input_text: str,
    conversation_id: uuid.UUID | None = None,
    idempotency_key: str | None = None,
    model_call: Callable | None = None, tool_call: Callable | None = None,
) -> tuple[dict, bool]:
    """Key-authed invoke: same enforcement chain as the gateway plane."""
    from tollms.services.gateway import key_policy as key_policy_engine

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
    if not has_runner_grant(
            db, agent["id"], key_user_id) and not _key_owner_matches(db, agent, ctx):
        raise NotFoundError("agent not found")
    version = resolve_version(db, agent, None, public=True)
    if conversation_id is not None:
        _check_conversation(db, conversation_id, key_user_id)
    key = idempotency_key or f"invoke-{uuid.uuid4().hex}"
    trace_id = f"tr_{uuid.uuid4().hex[:24]}"
    org_cap = key_policy_engine.org_cap_usd(db, ctx)
    gateway_call = model_call or DEFAULT_MODEL_CALL
    provider = model = None
    try:
        provider, model = _resolve_provider_model(
            db, version, key_user_id, agent.get("owner_org_id"))
    except (NotFoundError, ValidationError):
        if gateway_call is None or not ALLOW_UNRESOLVED_MODEL_FOR_TESTS:
            raise
        logger.warning("agent_runs: model unresolvable (test-only path)")
    except Exception as exc:
        if gateway_call is None or not ALLOW_UNRESOLVED_MODEL_FOR_TESTS:
            raise ValidationError(f"agent model is not available: {exc}") from exc
        logger.warning("agent_runs: model unresolvable (test-only path)")
    if gateway_call is None and provider is not None:
        from tollms.services.provider_credentials import decrypted_credentials

        gateway_call = executor_engine.build_gateway_model_call(
            provider, model, decrypted_credentials(provider))
    run, replayed = _start_run(
        db, agent=agent, version=version, initiated_by=key_user_id,
        api_key_id=getattr(ctx, "key_id", None),
        conversation_id=conversation_id, idempotency_key=key,
        trace_id=trace_id, input_text=input_text,
        model_call=gateway_call, tool_call=tool_call,
        spend_gate_factory=(
            lambda run: _public_spend_gate(db, ctx, provider, model, run, org_cap)
            if provider is not None else None),
        grant_check=None,
    )
    if not replayed:
        settle_run_holds(db, run, ctx, provider, model)
        run = executor_engine.get_run(db, run["id"]) or run
    return run, replayed


def _key_owner_matches(db: Session, agent: dict, ctx: Any) -> bool:
    """Key owner is the agent owner (personal key) or a live org member."""
    if agent.get("owner_user_id") is not None:
        return agent["owner_user_id"] == getattr(ctx, "user_id", None)
    if agent.get("owner_org_id") is not None:
        return getattr(ctx, "org_id", None) == agent["owner_org_id"]
    return False


def get_run_or_404(db: Session, run_id: uuid.UUID, user_id: uuid.UUID,
                   team_ids: tuple = ()) -> dict:
    """Inspector read: run owner scope or runner grant, else 404-oracle."""
    run = executor_engine.get_run(db, run_id)
    if run is None:
        raise NotFoundError("run not found")
    agent = get_agent(db, run["agent_id"])
    if agent is None:
        raise NotFoundError("run not found")
    if run.get("owner_user_id") is not None:
        if run["owner_user_id"] != user_id and not has_runner_grant(
                db, run["agent_id"], user_id, team_ids):
            raise NotFoundError("run not found")
    elif run.get("owner_org_id") is not None:
        check_can_run(db, agent, user_id, team_ids)
    return run


def list_steps_or_404(db: Session, run_id: uuid.UUID, user_id: uuid.UUID,
                      team_ids: tuple = ()) -> tuple[dict, list[dict]]:
    """Run + step ledger (refs only — steps never carry bodies)."""
    run = get_run_or_404(db, run_id, user_id, team_ids)
    return run, executor_engine.list_steps(db, run_id)


def cancel_or_404(db: Session, run_id: uuid.UUID, user_id: uuid.UUID,
                  team_ids: tuple = ()) -> dict:
    """Cancel a live run; terminal rows return untouched (idempotent)."""
    run = get_run_or_404(db, run_id, user_id, team_ids)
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
    get_run_or_404(db, row[0], user_id, team_ids)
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
