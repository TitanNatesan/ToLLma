"""Bounded-loop agent execution engine (V2 5.2 runtime).

ADR-08: plain executor loop, no orchestration framework. ADR-02:
single-process-safe — every transition persists a ``agent_runs`` /
``agent_steps`` row first, so cancel, restart-recovery, and approval resume
all re-enter from the same persisted state.

Provider path discipline: model calls go through the EXISTING gateway only
(``factory.build_adapter`` + ``dispatch.call_endpoint``). There is no second
provider engine here — the ``model_call`` seam defaults to that path and
tests inject fakes at the same boundary. Tool calls go through the injected
``tool_call`` seam (the tools abstraction owns transports); the executor
never dials HTTP/MCP itself.

Caps (ERD section 12 ``execution_limits``): max_iterations, max_tool_calls,
max_cost_usd, max_duration_s. Run-level spend additionally mirrors through
``budget_holds`` via the injected ``spend_gate`` (the api service wires the
real ``holds.acquire`` path; the engine enforces ``max_cost_usd`` itself
from the persisted rollup either way).
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Awaitable, Callable

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tollms.core.exceptions import ValidationError
from tollms.services.agents.attribution import (
    TERMINAL_STATUSES,
    assert_attribution_complete,
    has_runner_grant,
    table_exists,
)

logger = logging.getLogger(__name__)

DEFAULT_LIMITS = {
    "max_iterations": 10,
    "max_tool_calls": 10,
    "max_cost_usd": "1.00",
    "max_duration_s": 300,
}

TERMINAL_STEP_STATUSES = frozenset({"succeeded", "failed", "skipped"})


def parse_limits(raw: dict | None) -> dict:
    """Version ``execution_limits`` merged over safe defaults, validated."""
    limits = dict(DEFAULT_LIMITS)
    for key, value in (raw or {}).items():
        if key in limits:
            limits[key] = value
    try:
        iterations = max(1, int(limits["max_iterations"]))
        tool_calls = max(0, int(limits["max_tool_calls"]))
        duration = max(1, int(limits["max_duration_s"]))
        cost = Decimal(str(limits["max_cost_usd"]))
    except (ValueError, TypeError, ArithmeticError) as exc:
        raise ValidationError(f"invalid execution_limits: {exc}") from exc
    if cost <= 0:
        raise ValidationError("execution_limits.max_cost_usd must be > 0")
    return {
        "max_iterations": iterations,
        "max_tool_calls": tool_calls,
        "max_cost_usd": cost,
        "max_duration_s": duration,
    }


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _row_to_dict(row: Any, keys: list[str]) -> dict:
    if isinstance(row, dict):
        return {k: row.get(k) for k in keys}
    return {k: getattr(row, k, None) for k in keys}


RUN_KEYS = ["id", "agent_id", "agent_version_id", "owner_user_id",
            "owner_org_id", "initiated_by_user_id", "api_key_id",
            "conversation_id", "trace_id", "status", "idempotency_key",
            "total_tokens", "total_cost_usd", "latency_ms", "started_at",
            "finished_at", "error_code", "cancelled_by",
            "created_at", "updated_at"]

STEP_KEYS = ["id", "run_id", "seq", "kind", "status", "prompt_log_id",
             "trace_id", "latency_ms", "tokens", "cost_usd", "error_code",
             "created_at", "updated_at"]


def get_run(db: Session, run_id: uuid.UUID) -> dict | None:
    """One run row as a dict, or None (404-oracle by the caller)."""
    row = db.execute(text(
        "SELECT id, agent_id, agent_version_id, owner_user_id, owner_org_id, "
        "initiated_by_user_id, api_key_id, conversation_id, trace_id, status, "
        "idempotency_key, total_tokens, total_cost_usd, latency_ms, "
        "started_at, finished_at, error_code, cancelled_by, created_at, "
        "updated_at FROM agent_runs WHERE id = :id"),
        {"id": run_id},
    ).first()
    return None if row is None else dict(zip(RUN_KEYS, row))


def _scope_matches(run: dict, owner_user_id, owner_org_id) -> bool:
    """Owner-scope equality: personal (user set, org NULL) vs org.
    Personal and org scopes never equal each other."""
    if owner_user_id is not None:
        return (run.get("owner_user_id") == owner_user_id
                and run.get("owner_org_id") is None)
    if owner_org_id is not None:
        return (run.get("owner_org_id") == owner_org_id
                and run.get("owner_user_id") is None)
    return True


def get_run_by_key(
    db: Session, idempotency_key: str, *,
    agent_id: uuid.UUID | None = None,
    owner_user_id: uuid.UUID | None = None,
    owner_org_id: uuid.UUID | None = None,
    allow_unscoped: bool = False,
) -> dict | None:
    """Replay lookup for idempotent invoke.

    Lookup is by ``(agent_id, key)``; the owner scope is then enforced
    explicitly in Python (never a 500 on ownership change - a row from
    another scope is not a replay here, the caller gets the 404 oracle).
    Invoke paths pass ``agent_id`` + the agent's owner scope so one
    tenant's key can never resolve another tenant's run (trace/cost stay
    in-scope). Fully unscoped lookups require ``allow_unscoped=True``.
    """
    if (agent_id is None and owner_user_id is None and owner_org_id is None
            and not allow_unscoped):
        raise ValidationError(
            "unscoped run lookup requires allow_unscoped=True")
    query = ("SELECT id, agent_id, agent_version_id, owner_user_id, "
             "owner_org_id, initiated_by_user_id, api_key_id, conversation_id, "
             "trace_id, status, idempotency_key, total_tokens, total_cost_usd, "
             "latency_ms, started_at, finished_at, error_code, cancelled_by, "
             "created_at, updated_at FROM agent_runs WHERE idempotency_key = :key")
    params: dict = {"key": idempotency_key}
    if agent_id is not None:
        query += " AND agent_id = :agent"
        params["agent"] = agent_id
    row = db.execute(text(query), params).first()
    if row is None:
        return None
    run = dict(zip(RUN_KEYS, row))
    if not _scope_matches(run, owner_user_id, owner_org_id):
        return None  # another scope's row: not a replay here (404 oracle)
    return run


def _insert_run_row(
    db: Session, *, run_id: uuid.UUID, agent_id: uuid.UUID,
    agent_version_id: uuid.UUID, owner_user_id: uuid.UUID | None,
    owner_org_id: uuid.UUID | None, initiated_by_user_id: uuid.UUID,
    api_key_id: uuid.UUID | None, conversation_id: uuid.UUID | None,
    trace_id: str, store_key: str, now,
) -> None:
    db.execute(text(
        "INSERT INTO agent_runs (id, agent_version_id, agent_id, "
        "owner_user_id, owner_org_id, initiated_by_user_id, api_key_id, "
        "conversation_id, trace_id, status, idempotency_key, "
        "total_tokens, total_cost_usd, started_at, created_at, updated_at)"
        " VALUES (:id, :version, :agent, :owner_user, :owner_org, "
        ":initiated_by, :api_key, :conversation, :trace, 'queued', "
        ":key, 0, 0, :now, :now, :now)"),
        {"id": run_id, "version": agent_version_id, "agent": agent_id,
         "owner_user": owner_user_id, "owner_org": owner_org_id,
         "initiated_by": initiated_by_user_id, "api_key": api_key_id,
         "conversation": conversation_id, "trace": trace_id,
         "key": store_key, "now": now},
    )
    db.commit()


def create_run(
    db: Session,
    *,
    agent_id: uuid.UUID,
    agent_version_id: uuid.UUID,
    owner_user_id: uuid.UUID | None,
    owner_org_id: uuid.UUID | None,
    initiated_by_user_id: uuid.UUID,
    trace_id: str,
    idempotency_key: str,
    api_key_id: uuid.UUID | None = None,
    conversation_id: uuid.UUID | None = None,
) -> tuple[dict, bool]:
    """Insert a queued run. Replay-safe: ``uq_agent_runs_agent_key`` wins races.

    Scoped uniqueness (P1.4): the same client key in another agent's scope
    is a distinct row, never a replay — no derived-key fallback. Legacy
    derived rows (``::tenant=`` era) keep replaying as ordinary keys.

    Returns ``(run, replayed)``; ``replayed`` is True when the key already
    existed (no new row, no new side effects).
    """
    from tollms.services.agents.attribution import build_attribution

    attribution = build_attribution(
        agent_id=agent_id, agent_version_id=agent_version_id,
        owner_user_id=owner_user_id, owner_org_id=owner_org_id,
        initiated_by_user_id=initiated_by_user_id, trace_id=trace_id,
        idempotency_key=idempotency_key, api_key_id=api_key_id,
        conversation_id=conversation_id,
    )
    scope = {"agent_id": agent_id, "owner_user_id": owner_user_id,
             "owner_org_id": owner_org_id}
    existing = get_run_by_key(db, idempotency_key, **scope)
    if existing is not None:
        return existing, True
    run_id = uuid.uuid4()
    now = _utcnow()
    try:
        _insert_run_row(
            db, run_id=run_id, agent_id=agent_id,
            agent_version_id=agent_version_id, owner_user_id=owner_user_id,
            owner_org_id=owner_org_id, initiated_by_user_id=initiated_by_user_id,
            api_key_id=api_key_id, conversation_id=conversation_id,
            trace_id=trace_id, store_key=idempotency_key, now=now)
    except IntegrityError:
        # Racing twin committed first (same agent + key): replay it - but
        # only within this scope. A same-key row from another scope (agent
        # ownership changed since) is not a replay: 404-oracle, never a 500.
        db.rollback()
        existing = get_run_by_key(db, idempotency_key, **scope)
        if existing is None:
            from tollms.core.exceptions import NotFoundError

            raise NotFoundError("agent run not found") from None
        return existing, True
    run = get_run(db, run_id)
    assert run is not None
    assert_attribution_complete(run)
    return run, False


def list_steps(db: Session, run_id: uuid.UUID) -> list[dict]:
    """Persisted step ledger in seq order — the restart-recovery context."""
    rows = db.execute(text(
        "SELECT id, run_id, seq, kind, status, prompt_log_id, trace_id, "
        "latency_ms, tokens, cost_usd, error_code, created_at, updated_at "
        "FROM agent_steps WHERE run_id = :run ORDER BY seq"),
        {"run": run_id},
    ).all()
    steps = [dict(zip(STEP_KEYS, row)) for row in rows]
    for step in steps:
        step["tokens"] = _coerce_json(step.get("tokens"))
    return steps


def _coerce_json(value: Any) -> Any:
    if value is None or isinstance(value, dict):
        return value
    try:
        import json as _json

        return _json.loads(value)
    except (ValueError, TypeError):
        return None


def _next_seq(db: Session, run_id: uuid.UUID) -> int:
    top = db.execute(text(
        "SELECT COALESCE(MAX(seq), -1) FROM agent_steps WHERE run_id = :run"),
        {"run": run_id},
    ).scalar()
    return int(top) + 1


def append_step(
    db: Session, run_id: uuid.UUID, *, kind: str, trace_id: str | None = None,
) -> dict:
    """Persist a running step and hand back its row (state before side effects)."""
    step_id = uuid.uuid4()
    seq = _next_seq(db, run_id)
    now = _utcnow()
    db.execute(text(
        "INSERT INTO agent_steps (id, run_id, seq, kind, status, trace_id, "
        "created_at, updated_at) VALUES (:id, :run, :seq, :kind, 'running', "
        ":trace, :now, :now)"),
        {"id": step_id, "run": run_id, "seq": seq, "kind": kind,
         "trace": trace_id, "now": now},
    )
    db.commit()
    row = db.execute(text(
        "SELECT id, run_id, seq, kind, status, prompt_log_id, trace_id, "
        "latency_ms, tokens, cost_usd, error_code, created_at, updated_at "
        "FROM agent_steps WHERE id = :id"),
        {"id": step_id},
    ).first()
    return dict(zip(STEP_KEYS, row))


def finish_step(
    db: Session, step_id: uuid.UUID, *, status: str,
    tokens: dict | None = None, cost_usd: Decimal | None = None,
    latency_ms: int | None = None, error_code: str | None = None,
) -> None:
    """Terminal step transition. Rollups land on the run in the same pass."""
    if status not in TERMINAL_STEP_STATUSES:
        raise ValidationError(f"unknown step status: {status}")
    row = db.execute(text(
        "SELECT run_id FROM agent_steps WHERE id = :id"), {"id": step_id},
    ).first()
    if row is None:
        raise ValidationError("step not found")
    import json as _json

    db.execute(text(
        "UPDATE agent_steps SET status = :status, "
        "tokens = CAST(:tokens AS JSONB), "
        "cost_usd = :cost, latency_ms = :latency, error_code = :error, "
        "updated_at = :now WHERE id = :id"),
        {"status": status,
         "tokens": None if tokens is None else _json.dumps(dict(tokens)),
         "cost": None if cost_usd is None else str(cost_usd),
         "latency": latency_ms, "error": error_code,
         "now": _utcnow(), "id": step_id},
    )
    if tokens is not None or cost_usd is not None:
        added_tokens = int((tokens or {}).get("in", 0)) + int((tokens or {}).get("out", 0))
        db.execute(text(
            "UPDATE agent_runs SET total_tokens = total_tokens + :tokens, "
            "total_cost_usd = total_cost_usd + :cost, updated_at = :now "
            "WHERE id = :run"),
            {"tokens": added_tokens,
             "cost": str(cost_usd or 0), "now": _utcnow(), "run": row[0]},
        )
    db.commit()


def set_run_status(
    db: Session, run_id: uuid.UUID, status: str, *,
    error_code: str | None = None, finished: bool = False,
) -> dict | None:
    """Persist a run transition; terminal states stamp ``finished_at``."""
    run = get_run(db, run_id)
    if run is None or run["status"] in TERMINAL_STATUSES:
        return run
    finished_at = _utcnow() if (finished or status in TERMINAL_STATUSES) else None
    db.execute(text(
        "UPDATE agent_runs SET status = :status, error_code = :error, "
        "finished_at = COALESCE(:finished, finished_at), "
        "updated_at = :now WHERE id = :id"),
        {"status": status, "error": error_code, "finished": finished_at,
         "now": _utcnow(), "id": run_id},
    )
    db.commit()
    return get_run(db, run_id)


def run_open_holds_micros(db: Session, run_id: uuid.UUID) -> int:
    """Outstanding hold reservations for one run (micro-USD, audit-safe)."""
    if not table_exists(db, "budget_holds"):
        return 0
    try:
        total = db.execute(text(
            "SELECT COALESCE(SUM(amount_micros), 0) FROM budget_holds "
            "WHERE run_id = :run AND status = 'held'"), {"run": run_id},
        ).scalar()
        return int(total or 0)
    except Exception:
        logger.warning("executor: open-hold lookup failed", exc_info=True)
        return 0


def cancel_run(
    db: Session, run_id: uuid.UUID, cancelled_by: uuid.UUID | None = None,
) -> dict | None:
    """Cooperative cancel: terminal rows stay; live rows flip to cancelled.

    Open holds refund through the existing path (ctx=None: durable row flips,
    Valkey heals by TTL — same rule as the reconciler sweep). Each refunded
    hold emits a ``hold.refunded`` outbox event (MONEY-004), consistent with
    the internal-seam refunds.

    Tx ownership: ``holds.refund_hold`` owns its commit boundary (budget cell
    owns ``holds.py`` — not restructured here), so the outbox follows in its
    own commit via ``append_best_effort`` (same two-commit window as the
    internal seam; crash between commits = terminal hold, lost event — the
    MONEY-002 accepted limitation). Same-tx join is forbidden without
    restructuring the holds engine.
    """
    run = get_run(db, run_id)
    if run is None or run["status"] in TERMINAL_STATUSES:
        return run
    trace_id = run.get("trace_id")
    db.execute(text(
        "UPDATE agent_runs SET status = 'cancelled', cancelled_by = :by, "
        "finished_at = :now, updated_at = :now WHERE id = :id"),
        {"by": cancelled_by, "now": _utcnow(), "id": run_id},
    )
    db.commit()
    try:
        from tollms.services.budgets import holds as holds_engine
        from tollms.services.outbox import append as _outbox

        hold_ids = db.execute(text(
            "SELECT id FROM budget_holds WHERE run_id = :run AND status = 'held'"),
            {"run": run_id},
        ).all() if table_exists(db, "budget_holds") else []
        for (hold_id,) in hold_ids:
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
                    "reason": "cancel",
                    "run_id": str(run_id),
                    "trace_id": trace_id,
                },
                "request_id": request_id,
            }])
    except Exception:
        logger.warning("executor: cancel hold refund failed", exc_info=True)
    try:
        db.execute(text(
            "UPDATE agent_steps SET status = 'skipped', updated_at = :now "
            "WHERE run_id = :run AND status = 'running'"),
            {"now": _utcnow(), "run": run_id},
        )
        db.commit()
    except Exception:
        db.rollback()
    return get_run(db, run_id)


def build_context(
    db: Session, run_id: uuid.UUID, input_text: str, *,
    max_chars: int = 12000, tail_outputs: dict[int, str] | None = None,
) -> list[dict]:
    """Reconstruct the model context from persisted state (restart-safe).

    Steps persist refs only (ERD section 17 — no bodies), so the ledger
    carries seq/kind/status/tool identity while live tool outputs ride the
    in-process ``tail_outputs`` tail (lost on restart by design; the loop
    re-derives from the ledger, ADR-02).
    """
    steps = list_steps(db, run_id)
    ledger = " | ".join(
        f"#{s['seq']}:{s['kind']}:{s['status']}" for s in steps[-20:])
    messages: list[dict] = []
    if ledger:
        messages.append({"role": "system",
                         "content": f"prior steps (refs only): {ledger}"[:max_chars]})
    for seq, output in (tail_outputs or {}).items():
        messages.append({"role": "system", "content":
                         f"tool result #{seq}: {output}"[:max_chars]})
    messages.append({"role": "user", "content": input_text[:max_chars]})
    return messages


def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return asyncio.run(value)
    return value


def build_gateway_model_call(provider: Any, model: Any,
                             credentials: dict | None = None) -> Callable:
    """Default model seam: the EXISTING gateway, never a second engine."""
    from tollms.services.gateway import dispatch
    from tollms.services.gateway.adapters.base import ChatMessage
    from tollms.services.gateway.factory import build_adapter

    async def _call(messages: list[dict],
                    tools: list[dict] | None = None) -> dict:
        adapter = build_adapter(provider, model, credentials or {})
        chat_messages = [ChatMessage(role=m.get("role", "user"),
                                     content=m.get("content", ""))
                         for m in messages]
        result = await dispatch.call_endpoint(
            adapter, "chat_completions", messages=chat_messages)
        tokens = {"in": result.prompt_tokens, "out": result.completion_tokens}
        return {"text": result.text, "tool_calls": result.tool_calls,
                "tokens": tokens, "finish_reason": result.finish_reason}

    return _call


def caps_stop(run: dict, limits: dict, elapsed_s: float,
              tool_calls_used: int, iterations_used: int) -> str | None:
    """First breached cap name, else None. Checked every loop turn."""
    if iterations_used >= limits["max_iterations"]:
        return "max_iterations"
    if tool_calls_used >= limits["max_tool_calls"]:
        return "max_tool_calls"
    try:
        spent = Decimal(str(run.get("total_cost_usd") or 0))
    except ArithmeticError:
        spent = Decimal(0)
    if spent >= limits["max_cost_usd"]:
        return "max_cost_usd"
    if elapsed_s >= limits["max_duration_s"]:
        return "max_duration_s"
    return None


def _version_limits(db: Session, agent_version_id: uuid.UUID) -> dict:
    if not table_exists(db, "agent_versions"):
        return parse_limits(None)
    try:
        row = db.execute(text(
            "SELECT execution_limits FROM agent_versions WHERE id = :id"),
            {"id": agent_version_id},
        ).first()
        return parse_limits(dict(row[0] or {}) if row and row[0] else None)
    except ValidationError:
        raise
    except Exception:
        logger.warning("executor: limits lookup failed, using defaults",
                       exc_info=True)
        return parse_limits(None)


def _tool_bindings(db: Session, agent_version_id: uuid.UUID) -> dict[str, dict]:
    """Tool name -> binding (approval flags ride along for the park check)."""
    if not (table_exists(db, "agent_tool_bindings") and table_exists(db, "tools")):
        return {}
    try:
        rows = db.execute(text(
            "SELECT t.id, t.name, t.approval_required, t.risk "
            "FROM agent_tool_bindings b JOIN tools t ON t.id = b.tool_id "
            "WHERE b.agent_version_id = :version AND t.is_deleted = false"),
            {"version": agent_version_id},
        ).all()
        return {name: {"id": tool_id, "approval_required": bool(approval),
                       "risk": risk}
                for tool_id, name, approval, risk in rows}
    except Exception:
        logger.warning("executor: tool binding lookup failed", exc_info=True)
        return {}


def _approval_needed(binding: dict) -> bool:
    return bool(binding.get("approval_required")) or binding.get("risk") == "high"


def park_for_approval(
    db: Session, run_id: uuid.UUID, step_id: uuid.UUID,
    requested_by: uuid.UUID, *, tool_name: str = "",
) -> dict | None:
    """Park a run on a high-risk tool call. Returns the approval row.

    Decided policy (Q1 2026-11-09, status quo): resume re-prompts the model;
    the approved call is NOT re-executed (args persist as ``args_hash`` only,
    never plaintext). A model re-issuing the identical call parks again —
    approvers should expect re-park on re-issue. See QUESTIONS_FOR_USER.md.
    """
    approval_id = uuid.uuid4()
    now = _utcnow()
    db.execute(text(
        "INSERT INTO agent_approvals (id, run_id, step_id, status, "
        "requested_by, created_at, updated_at) VALUES (:id, :run, :step, "
        "'pending', :by, :now, :now)"),
        {"id": approval_id, "run": run_id, "step": step_id,
         "by": requested_by, "now": now},
    )
    db.execute(text(
        "UPDATE agent_steps SET status = 'succeeded', updated_at = :now "
        "WHERE id = :id"), {"now": now, "id": step_id},
    )
    db.commit()
    set_run_status(db, run_id, "awaiting_approval")
    row = db.execute(text(
        "SELECT id, run_id, step_id, status, requested_by, decided_by, "
        "expires_at, decision_note, created_at, updated_at FROM agent_approvals WHERE id = :id"),
        {"id": approval_id},
    ).first()
    keys = ["id", "run_id", "step_id", "status", "requested_by",
            "decided_by", "expires_at", "decision_note", "created_at", "updated_at"]
    logger.info("executor: run %s parked for approval (%s)", run_id, tool_name)
    return dict(zip(keys, row)) if row is not None else None


def list_pending_approvals(db: Session, run_id: uuid.UUID) -> list[dict]:
    """Pending approval rows for a run (resume gating)."""
    if not table_exists(db, "agent_approvals"):
        return []
    rows = db.execute(text(
        "SELECT id, run_id, step_id, status, requested_by, decided_by, "
        "expires_at, decision_note, created_at, updated_at FROM agent_approvals "
        "WHERE run_id = :run AND status = 'pending' ORDER BY created_at"),
        {"run": run_id},
    ).all()
    keys = ["id", "run_id", "step_id", "status", "requested_by",
            "decided_by", "expires_at", "decision_note", "created_at", "updated_at"]
    return [dict(zip(keys, row)) for row in rows]


_APPROVAL_KEYS = ["id", "run_id", "step_id", "status", "requested_by",
                 "decided_by", "expires_at", "decision_note", "created_at",
                 "updated_at"]


def list_approvals(db: Session, run_id: uuid.UUID,
                   status: str | None = None) -> list[dict]:
    """All approval rows for a run (pending + decided), optional status filter.

    Read surfacing for decided gates: ``decision_note`` rides along so the
    approve-with-comment round-trip is visible after the decision.
    """
    if not table_exists(db, "agent_approvals"):
        return []
    query = ("SELECT id, run_id, step_id, status, requested_by, decided_by, "
             "expires_at, decision_note, created_at, updated_at "
             "FROM agent_approvals WHERE run_id = :run")
    params: dict = {"run": run_id}
    if status is not None:
        query += " AND status = :status"
        params["status"] = status
    rows = db.execute(text(query + " ORDER BY created_at"),
                      params).all()
    return [dict(zip(_APPROVAL_KEYS, row)) for row in rows]


def get_approval(db: Session, approval_id: uuid.UUID) -> dict | None:
    """One approval row as a dict, or None."""
    if not table_exists(db, "agent_approvals"):
        return None
    row = db.execute(text(
        "SELECT id, run_id, step_id, status, requested_by, decided_by, "
        "expires_at, decision_note, created_at, updated_at "
        "FROM agent_approvals WHERE id = :id"),
        {"id": approval_id},
    ).first()
    return None if row is None else dict(zip(_APPROVAL_KEYS, row))


def decide_approval(
    db: Session, approval_id: uuid.UUID, *, approved: bool,
    decided_by: uuid.UUID | None = None, note: str | None = None,
) -> dict | None:
    """Approve/reject a parked gate. Approved runs return to queued for resume."""
    row = db.execute(text(
        "SELECT id, run_id, step_id, status FROM agent_approvals "
        "WHERE id = :id"), {"id": approval_id},
    ).first()
    if row is None:
        return None
    _, run_id, _, status = row
    if status != "pending":
        return get_run(db, run_id)
    db.execute(text(
        "UPDATE agent_approvals SET status = :status, decided_by = :by, "
        "decision_note = :note, updated_at = :now WHERE id = :id"),
        {"status": "approved" if approved else "rejected",
         "by": decided_by, "note": (note or "")[:2000] or None,
         "now": _utcnow(), "id": approval_id},
    )
    db.commit()
    if approved:
        set_run_status(db, run_id, "queued")
    else:
        set_run_status(db, run_id, "failed", error_code="approval_rejected",
                       finished=True)
    return get_run(db, run_id)


def run_loop(
    db: Session,
    run_id: uuid.UUID,
    input_text: str,
    *,
    limits: dict | None = None,
    model_call: Callable | None = None,
    tool_call: Callable | None = None,
    retrieve: Callable[[str], list[dict]] | None = None,
    spend_gate: Callable[[Decimal], None] | None = None,
    grant_check: Callable[[], bool] | None = None,
    started_monotonic: float | None = None,
) -> dict:
    """Drive one run to terminal (or parked). Re-entrant: resume continues
    from the persisted ledger, so cancel/restart/approval all funnel here."""
    run = get_run(db, run_id)
    if run is None:
        raise ValidationError("run not found")
    if run["status"] in TERMINAL_STATUSES:
        return run
    effective = _version_limits(db, run["agent_version_id"]) if limits is None else parse_limits(limits)
    if model_call is None:
        raise ValidationError("model_call seam is required (gateway or test fake)")
    set_run_status(db, run_id, "running")
    t0 = started_monotonic if started_monotonic is not None else time.monotonic()
    tail_outputs: dict[int, str] = {}
    bindings = _tool_bindings(db, run["agent_version_id"])
    while True:
        run = get_run(db, run_id)
        assert run is not None
        if run["status"] == "cancelled":
            return run
        if run["status"] == "awaiting_approval":
            return run
        steps = list_steps(db, run_id)
        iterations_used = sum(1 for s in steps if s["kind"] == "llm")
        tool_calls_used = sum(1 for s in steps if s["kind"] == "tool")
        elapsed = time.monotonic() - t0
        stop = caps_stop(run, effective, elapsed, tool_calls_used, iterations_used)
        if stop is not None:
            return set_run_status(db, run_id, "failed", error_code=stop, finished=True) or run
        if grant_check is not None:
            allowed = grant_check()
        else:
            allowed = has_runner_grant(db, run["agent_id"], run["initiated_by_user_id"])
            if run["owner_user_id"] is not None and run["owner_user_id"] == run["initiated_by_user_id"]:
                allowed = True
            elif run["owner_org_id"] is not None:
                allowed = True if allowed else _org_still_member(db, run)
        if not allowed:
            return set_run_status(db, run_id, "failed", error_code="grant_revoked",
                                  finished=True) or run
        if spend_gate is not None:
            try:
                spend_gate(Decimal(str(run.get("total_cost_usd") or 0)))
            except Exception as exc:
                code = getattr(exc, "code", None)
                error = code.value if code is not None else "budget_exceeded"
                return set_run_status(db, run_id, "failed", error_code=error,
                                      finished=True) or run
        messages = build_context(db, run_id, input_text, tail_outputs=tail_outputs)
        tool_specs = [{"name": name} for name in bindings]
        llm_step = append_step(db, run_id, kind="llm", trace_id=run["trace_id"])
        try:
            outcome = _maybe_await(model_call(messages, tool_specs or None))
        except Exception as exc:
            finish_step(db, llm_step["id"], status="failed",
                        error_code=getattr(getattr(exc, "code", None), "value", None) or "provider_error")
            return set_run_status(db, run_id, "failed", error_code="provider_error",
                                  finished=True) or run
        outcome = outcome or {}
        text_out = str(outcome.get("text") or "")
        tokens = outcome.get("tokens") or {}
        cost = outcome.get("cost")
        try:
            cost_dec = Decimal(str(cost)) if cost is not None else Decimal(0)
        except ArithmeticError:
            cost_dec = Decimal(0)
        norm_tokens = {"in": int(tokens.get("in", 0)), "out": int(tokens.get("out", 0))}
        requested = list(outcome.get("tool_calls") or [])
        if not requested:
            finish_step(db, llm_step["id"], status="succeeded",
                        tokens=norm_tokens, cost_usd=cost_dec)
            if _over_cost(db, run_id, effective):
                return set_run_status(db, run_id, "failed", error_code="max_cost_usd",
                                      finished=True) or run
            run = set_run_status(db, run_id, "succeeded", finished=True) or run
            try:
                from tollms.services.guardrails import enforcement as guardrail_engine

                guardrail_engine.record_post_sync(
                    db, text=text_out, user_id=run["owner_user_id"],
                    org_id=run["owner_org_id"], source="agent",
                    endpoint="agent_run", request_id=run["trace_id"])
            except Exception:
                logger.warning("executor: guardrail post failed (audit-only)",
                               exc_info=True)
            return run
        if tool_call is None:
            finish_step(db, llm_step["id"], status="failed", tokens=norm_tokens,
                        cost_usd=cost_dec, error_code="tool_unsupported")
            return set_run_status(db, run_id, "failed", error_code="tool_unsupported",
                                  finished=True) or run
        if tool_calls_used + len(requested) > effective["max_tool_calls"]:
            finish_step(db, llm_step["id"], status="failed", tokens=norm_tokens,
                        cost_usd=cost_dec, error_code="max_tool_calls")
            return set_run_status(db, run_id, "failed", error_code="max_tool_calls",
                                  finished=True) or run
        finish_step(db, llm_step["id"], status="succeeded",
                    tokens=norm_tokens, cost_usd=cost_dec)
        if _over_cost(db, run_id, effective):
            return set_run_status(db, run_id, "failed", error_code="max_cost_usd",
                                  finished=True) or run
        for call in requested:
            name = call.get("name") or ""
            binding = bindings.get(name)
            if binding is None:
                tool_step = append_step(db, run_id, kind="tool", trace_id=run["trace_id"])
                finish_step(db, tool_step["id"], status="failed", error_code="tool_not_bound")
                return set_run_status(db, run_id, "failed", error_code="tool_not_bound",
                                      finished=True) or run
            args = call.get("arguments") or {}
            if isinstance(args, str):
                import json as _json

                try:
                    args = _json.loads(args) if args.strip() else {}
                except ValueError:
                    args = {}
            tool_step = append_step(db, run_id, kind="tool", trace_id=run["trace_id"])
            if _approval_needed(binding) and table_exists(db, "agent_approvals"):
                park_for_approval(db, run_id, tool_step["id"],
                                  run["initiated_by_user_id"], tool_name=name)
                return get_run(db, run_id) or run
            try:
                result = _maybe_await(tool_call(binding["id"], args if isinstance(args, dict) else {}))
            except Exception:
                finish_step(db, tool_step["id"], status="failed", error_code="tool_error")
                return set_run_status(db, run_id, "failed", error_code="tool_error",
                                      finished=True) or run
            result = result or {}
            output = str(result.get("output") or "")[:4000]
            try:
                tool_cost = Decimal(str(result.get("cost") or 0))
            except ArithmeticError:
                tool_cost = Decimal(0)
            finish_step(db, tool_step["id"], status="succeeded", cost_usd=tool_cost)
            tail_outputs[tool_step["seq"]] = output
            if retrieve is not None:
                try:
                    hits = _maybe_await(retrieve(output or input_text)) or []
                except Exception:
                    hits = []
                if hits:
                    ret_step = append_step(db, run_id, kind="retrieval",
                                           trace_id=run["trace_id"])
                    finish_step(db, ret_step["id"], status="succeeded")


def _over_cost(db: Session, run_id: uuid.UUID, limits: dict) -> bool:
    """Post-step cost check: the spend lands with the step, so the cap must
    trip in the same turn (the pre-check only sees the prior rollup)."""
    try:
        total = db.execute(text(
            "SELECT total_cost_usd FROM agent_runs WHERE id = :id"),
            {"id": run_id},
        ).scalar()
        return Decimal(str(total or 0)) >= limits["max_cost_usd"]
    except Exception:
        logger.warning("executor: cost re-read failed", exc_info=True)
        return False


def _org_still_member(db: Session, run: dict) -> bool:
    """Org runs re-check membership per billable step (revocation stops run)."""
    if run.get("owner_org_id") is None:
        return False
    try:
        from sqlalchemy import select

        from tollms.models.organization import Membership, MembershipState

        hit = db.scalar(select(Membership.org_id).where(
            Membership.org_id == run["owner_org_id"],
            Membership.user_id == run["initiated_by_user_id"],
            Membership.is_deleted.is_(False),
            Membership.state == MembershipState.ACTIVE.value,
        ).limit(1))
        return hit is not None
    except Exception:
        logger.warning("executor: membership re-check failed (fail-closed)",
                       exc_info=True)
        return False


def recover_run(
    db: Session,
    run_id: uuid.UUID,
    input_text: str,
    **loop_kwargs: Any,
) -> dict | None:
    """Restart-recovery: stale running (or queued) runs resume from the ledger.

    Terminal rows return untouched; parked runs need an approval decision
    first (rejected/expired approvals already flipped them terminal).
    """
    run = get_run(db, run_id)
    if run is None or run["status"] in TERMINAL_STATUSES:
        return run
    if run["status"] == "awaiting_approval":
        pending = list_pending_approvals(db, run_id)
        if pending:
            return run
        set_run_status(db, run_id, "queued")
    return run_loop(db, run_id, input_text, **loop_kwargs)
