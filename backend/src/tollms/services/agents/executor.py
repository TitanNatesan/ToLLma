"""Bounded-loop agent execution engine (V2 5.2 runtime).

ADR-08: plain executor loop, no orchestration framework. ADR-02:
single-process-safe — every transition persists a ``agent_runs`` /
``agent_steps`` row first, so cancel, restart-recovery, and approval resume
all re-enter from the same persisted state.

Provider path discipline: model calls go through the canonical
provider-runtime client only (``services.clients.provider_runtime``). There
is no second provider engine here — the ``model_call`` seam defaults to that
path and tests inject fakes at the same boundary. Tool calls go through the
injected ``tool_call`` seam (the tools abstraction owns transports); the
executor never dials HTTP/MCP itself.

Caps (ERD section 12 ``execution_limits``): max_iterations, max_tool_calls,
max_cost_usd, max_duration_s. Run-level spend additionally mirrors through
``budget_holds`` via the injected ``spend_gate`` (the api service wires the
real ``holds.acquire`` path; the engine enforces ``max_cost_usd`` itself
from the persisted rollup either way).
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Callable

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
            "finished_at", "error_code", "cancelled_by", "attempts",
            "heartbeat_at", "last_error", "created_at", "updated_at"]

_RUN_SELECT = (
    "SELECT id, agent_id, agent_version_id, owner_user_id, owner_org_id, "
    "initiated_by_user_id, api_key_id, conversation_id, trace_id, status, "
    "idempotency_key, total_tokens, total_cost_usd, latency_ms, started_at, "
    "finished_at, error_code, cancelled_by, attempts, heartbeat_at, "
    "last_error, created_at, updated_at FROM agent_runs"
)

STEP_KEYS = ["id", "run_id", "seq", "kind", "status", "prompt_log_id",
             "trace_id", "latency_ms", "tokens", "cost_usd", "error_code",
             "created_at", "updated_at"]


def get_run(db: Session, run_id: uuid.UUID) -> dict | None:
    """One run row as a dict, or None (404-oracle by the caller)."""
    row = db.execute(
        text(f"{_RUN_SELECT} WHERE id = :id"), {"id": run_id}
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
    query = f"{_RUN_SELECT} WHERE idempotency_key = :key"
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


def encrypt_run_input(input_text: str) -> str:
    """Encrypt run input at rest using the platform crypto helper."""
    from tollms.core.crypto import encrypt

    return encrypt(input_text or "")


def decrypt_run_input(cipher: str | None) -> str | None:
    if not cipher:
        return None
    try:
        from tollms.core.crypto import decrypt

        return decrypt(cipher)
    except Exception:
        logger.warning("executor: run input decrypt failed")
        return None


def get_run_input_cipher(db: Session, run_id: uuid.UUID) -> str | None:
    row = db.execute(text(
        "SELECT input_cipher FROM agent_runs WHERE id = :id"),
        {"id": run_id}).first()
    return None if row is None else row[0]


def scrub_run_input(db: Session, run_id: uuid.UUID) -> None:
    """Clear persisted input once a run reaches a terminal state."""
    try:
        db.execute(text(
            "UPDATE agent_runs SET input_cipher = NULL, updated_at = :now "
            "WHERE id = :id AND input_cipher IS NOT NULL"),
            {"id": run_id, "now": _utcnow()})
        db.commit()
    except Exception:
        db.rollback()
        logger.warning("executor: input scrub failed", exc_info=True)


def scrub_terminal_run_inputs(db: Session) -> int:
    """Retention/cleanup pass: scrub any input left on terminal rows."""
    try:
        result = db.execute(text(
            "UPDATE agent_runs SET input_cipher = NULL, updated_at = :now "
            "WHERE status IN ('cancelled', 'succeeded', 'failed') "
            "AND input_cipher IS NOT NULL"),
            {"now": _utcnow()})
        db.commit()
        return int(result.rowcount or 0)
    except Exception:
        db.rollback()
        logger.warning("executor: terminal input scrub failed", exc_info=True)
        return 0


def _insert_run_row(
    db: Session, *, run_id: uuid.UUID, agent_id: uuid.UUID,
    agent_version_id: uuid.UUID, owner_user_id: uuid.UUID | None,
    owner_org_id: uuid.UUID | None, initiated_by_user_id: uuid.UUID,
    api_key_id: uuid.UUID | None, conversation_id: uuid.UUID | None,
    trace_id: str, store_key: str, now, input_cipher: str | None = None,
) -> None:
    db.execute(text(
        "INSERT INTO agent_runs (id, agent_version_id, agent_id, "
        "owner_user_id, owner_org_id, initiated_by_user_id, api_key_id, "
        "conversation_id, trace_id, status, idempotency_key, "
        "input_cipher, attempts, total_tokens, total_cost_usd, "
        "started_at, created_at, updated_at)"
        " VALUES (:id, :version, :agent, :owner_user, :owner_org, "
        ":initiated_by, :api_key, :conversation, :trace, 'queued', "
        ":key, :input_cipher, 0, 0, 0, :now, :now, :now)"),
        {"id": run_id, "version": agent_version_id, "agent": agent_id,
         "owner_user": owner_user_id, "owner_org": owner_org_id,
         "initiated_by": initiated_by_user_id, "api_key": api_key_id,
         "conversation": conversation_id, "trace": trace_id,
         "key": store_key, "now": now, "input_cipher": input_cipher},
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
    input_text: str | None = None,
    input_cipher: str | None = None,
) -> tuple[dict, bool]:
    """Insert a queued run. Replay-safe: ``uq_agent_runs_agent_key`` wins races.

    Scoped uniqueness (P1.4): the same client key in another agent's scope
    is a distinct row, never a replay — no derived-key fallback. Legacy
    derived rows (``::tenant=`` era) keep replaying as ordinary keys.

    Returns ``(run, replayed)``; ``replayed`` is True when the key already
    existed (no new row, no new side effects).
    """
    from tollms.services.agents.attribution import build_attribution

    build_attribution(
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
    if input_cipher is None and input_text is not None:
        input_cipher = encrypt_run_input(input_text)
    try:
        _insert_run_row(
            db, run_id=run_id, agent_id=agent_id,
            agent_version_id=agent_version_id, owner_user_id=owner_user_id,
            owner_org_id=owner_org_id, initiated_by_user_id=initiated_by_user_id,
            api_key_id=api_key_id, conversation_id=conversation_id,
            trace_id=trace_id, store_key=idempotency_key, now=now,
            input_cipher=input_cipher)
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
    prompt_log_id: uuid.UUID | None = None,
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
        "prompt_log_id = COALESCE(:prompt_log_id, prompt_log_id), "
        "updated_at = :now WHERE id = :id"),
        {"status": status,
         "tokens": None if tokens is None else _json.dumps(dict(tokens)),
         "cost": None if cost_usd is None else str(cost_usd),
         "latency": latency_ms, "error": error_code,
         "prompt_log_id": prompt_log_id,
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
    last_error: str | None = None,
) -> dict | None:
    """Persist a run transition; terminal states stamp ``finished_at`` and
    scrub the persisted input."""
    run = get_run(db, run_id)
    if run is None or run["status"] in TERMINAL_STATUSES:
        return run
    now = _utcnow()
    terminal = bool(finished or status in TERMINAL_STATUSES)
    finished_at = now if terminal else None
    db.execute(text(
        "UPDATE agent_runs SET status = :status, error_code = :error, "
        "last_error = COALESCE(:last_error, last_error), "
        "finished_at = COALESCE(:finished, finished_at), "
        "heartbeat_at = CASE WHEN :terminal THEN heartbeat_at ELSE :now END, "
        "input_cipher = CASE WHEN :terminal THEN NULL ELSE input_cipher END, "
        "updated_at = :now WHERE id = :id"),
        {"status": status, "error": error_code, "last_error": last_error,
         "finished": finished_at, "terminal": terminal,
         "now": now, "id": run_id},
    )
    db.commit()
    if terminal:
        _trace_finish(db, run.get("trace_id") or "", status)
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

    Tx ownership: each refund delegates to canonical ``accounting.refund``,
    which stages the terminal hold transition and ``hold.refunded`` outbox
    event in the same transaction (no best-effort money-event append).
    """
    run = get_run(db, run_id)
    if run is None or run["status"] in TERMINAL_STATUSES:
        return run
    trace_id = run.get("trace_id")
    now = _utcnow()
    db.execute(text(
        "UPDATE agent_runs SET status = 'cancelled', cancelled_by = :by, "
        "finished_at = :now, input_cipher = NULL, updated_at = :now "
        "WHERE id = :id"),
        {"by": cancelled_by, "now": now, "id": run_id},
    )
    try:
        db.execute(text(
            "UPDATE agent_approvals SET status = 'expired', updated_at = :now "
            "WHERE run_id = :run AND status = 'pending'"),
            {"now": now, "run": run_id})
    except Exception:
        logger.warning("executor: approval expiry on cancel failed", exc_info=True)
    db.commit()
    try:
        from tollms.services import accounting

        rows = db.execute(text(
            "SELECT id, request_id, source FROM budget_holds "
            "WHERE run_id = :run AND status = 'held'"),
            {"run": run_id},
        ).all() if table_exists(db, "budget_holds") else []
        for hold_id, hold_request_id, hold_source in rows:
            event_rid = f"{trace_id}:hold:{hold_id}"
            rid = hold_request_id or event_rid
            accounting.refund(
                db,
                request_id=rid,
                hold_id=hold_id,
                reason="cancel",
                source=hold_source,
                allow_request_id_mismatch=True,
                event_request_id=event_rid,
            )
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
    _trace_finish(db, trace_id or "", "failed")
    return get_run(db, run_id)


def _trim_messages(messages: list[dict], max_chars: int) -> list[dict]:
    """Bound context without dropping structural tool-call/result pairing."""
    out: list[dict] = []
    for message in messages:
        item = dict(message)
        content = item.get("content")
        if isinstance(content, str) and len(content) > max_chars:
            item["content"] = content[:max_chars]
        out.append(item)
    return out


def _version_instructions(db: Session, agent_version_id: uuid.UUID) -> str:
    if not table_exists(db, "agent_versions"):
        return ""
    try:
        row = db.execute(text(
            "SELECT instructions FROM agent_versions WHERE id = :id"),
            {"id": agent_version_id}).first()
        return str(row[0] or "") if row is not None else ""
    except Exception:
        logger.warning("executor: instructions lookup failed", exc_info=True)
        return ""


def _rendered_prompt_system(
    db: Session, agent_version_id: uuid.UUID, input_text: str,
) -> tuple[str, str | None]:
    try:
        from tollms.services.prompts import execution as prompt_execution

        rendered = prompt_execution.render_live_agent_prompts(
            db, agent_version_id,
            variables={
                "input": input_text, "query": input_text,
                "text": input_text, "message": input_text,
                "user_input": input_text,
            })
    except Exception:
        logger.warning("executor: prompt slot render failed", exc_info=True)
        return "", None
    system_parts = [r["system_text"] for r in rendered if r.get("system_text")]
    default = next((r for r in rendered
                    if r.get("slot") == "default" and r.get("user_text")), None)
    if default is None:
        default = next((r for r in rendered if r.get("user_text")), None)
    user_text = default["user_text"] if default is not None else None
    return "\n\n".join(system_parts), user_text


def build_context(
    db: Session, run_id: uuid.UUID, input_text: str, *,
    max_chars: int = 12000, tail_outputs: dict[int, str] | None = None,
    instructions: str | None = None,
    retrieval_context: str | None = None,
    user_text: str | None = None,
) -> list[dict]:
    """Reconstruct the model context from persisted state (restart-safe).

    Instructions, rendered prompt-slot system text, optional KB context and
    prior step refs are system messages; tool calls/results in the active
    loop travel as proper assistant ``tool_calls`` and ``tool`` role
    messages (never system messages).
    """
    del tail_outputs
    steps = list_steps(db, run_id)
    system_parts: list[str] = []
    if instructions:
        system_parts.append(instructions[:max_chars])
    if retrieval_context:
        system_parts.append(
            "Retrieved knowledge base context:\n" + retrieval_context[:max_chars])
    if steps:
        ledger = " | ".join(
            f"#{s['seq']}:{s['kind']}:{s['status']}" for s in steps[-20:])
        if ledger:
            system_parts.append(f"prior steps (refs only): {ledger}"[:max_chars])
    messages: list[dict] = []
    if system_parts:
        messages.append({"role": "system",
                         "content": "\n\n".join(system_parts)[:max_chars]})
    messages.append({"role": "user",
                     "content": (user_text if user_text is not None else input_text)[:max_chars]})
    return messages


def _safe_error_message(exc: BaseException) -> str:
    try:
        from tollms.core.sanitize import sanitize_validation_message

        cleaned = sanitize_validation_message(str(exc))
        if cleaned:
            return cleaned[:500]
    except Exception:
        pass
    return type(exc).__name__


def touch_heartbeat(db: Session, run_id: uuid.UUID) -> None:
    """Best-effort worker heartbeat (stale-running recovery window)."""
    try:
        now = _utcnow()
        db.execute(text(
            "UPDATE agent_runs SET heartbeat_at = :now, updated_at = :now "
            "WHERE id = :id AND status = 'running'"),
            {"now": now, "id": run_id})
        db.commit()
    except Exception:
        db.rollback()


def _trace_start(db: Session, run: dict) -> None:
    if not table_exists(db, "traces"):
        return
    try:
        db.execute(text(
            "INSERT INTO traces (trace_id, scope_type, scope_id, root_kind, "
            "status, started_at, created_at) VALUES (:tid, 'agent', :aid, "
            "'agent_run', 'running', :now, :now) "
            "ON CONFLICT (trace_id) DO NOTHING"),
            {"tid": run["trace_id"], "aid": run["agent_id"],
             "now": _utcnow()})
        db.commit()
    except Exception:
        db.rollback()
        logger.debug("executor: trace start failed", exc_info=True)


def _trace_finish(db: Session, trace_id: str, status: str) -> None:
    if not trace_id or not table_exists(db, "traces"):
        return
    try:
        db.execute(text(
            "UPDATE traces SET status = :status, finished_at = :now "
            "WHERE trace_id = :tid"),
            {"status": "succeeded" if status == "succeeded" else "failed",
             "now": _utcnow(), "tid": trace_id})
        db.commit()
    except Exception:
        db.rollback()
        logger.debug("executor: trace finish failed", exc_info=True)


def _trace_span(
    db: Session, trace_id: str, kind: str, *,
    latency_ms: int | None = None, tokens: dict | None = None,
    cost_usd: Decimal | None = None, error_code: str | None = None,
) -> None:
    if not trace_id or not table_exists(db, "spans"):
        return
    try:
        now = _utcnow()
        db.execute(text(
            "INSERT INTO spans (id, span_id, trace_id, kind, latency_ms, "
            "tokens, cost_usd, error_code, started_at, finished_at) "
            "VALUES (:id, :sid, :tid, :kind, :latency, "
            "CAST(:tokens AS JSONB), :cost, :error, :now, :now)"),
            {"id": uuid.uuid4(), "sid": f"sp_{uuid.uuid4().hex[:16]}",
             "tid": trace_id, "kind": kind, "latency": latency_ms,
             "tokens": None if tokens is None else json.dumps(tokens),
             "cost": str(cost_usd) if cost_usd is not None else None,
             "error": error_code, "now": now})
        db.commit()
    except Exception:
        db.rollback()
        logger.debug("executor: span insert failed", exc_info=True)


def _guardrail_common(run: dict, acct: dict | None) -> dict:
    acct = acct or {}
    return {
        "user_id": run.get("owner_user_id") or run.get("initiated_by_user_id"),
        "org_id": run.get("owner_org_id"),
        "api_key_id": run.get("api_key_id"),
        "provider_id": acct.get("provider_id"),
        "model_id": acct.get("model_id"),
        "source": "agent",
        "endpoint": "agent_run",
        "request_id": run.get("trace_id"),
        "agent_version_id": run.get("agent_version_id"),
    }


def guardrail_pre_sync(
    db: Session, run: dict, input_text: str, *, acct: dict | None = None,
) -> None:
    """Agent pre-stage guardrail gate (blocks raise ForbiddenError)."""
    from tollms.services.guardrails import enforcement as guardrail_engine

    guardrail_engine.check_pre_sync(
        db, text=input_text[:32000], **_guardrail_common(run, acct))


def guardrail_post_sync(
    db: Session, run: dict, text_out: str, *, acct: dict | None = None,
) -> None:
    """Agent terminal/post guardrail audit (never raises)."""
    try:
        from tollms.services.guardrails import enforcement as guardrail_engine

        guardrail_engine.record_post_sync(
            db, text=text_out[:32000], **_guardrail_common(run, acct))
    except Exception:
        logger.warning("executor: guardrail post failed (audit-only)",
                       exc_info=True)


def _capture_prompt_log(
    db: Session, run: dict, step_id: uuid.UUID, messages: list[dict], *,
    output_text: str, usage: dict, tokens: dict, cost: dict | None,
    latency_ms: float | None, status: str, error_code: str | None,
    acct: dict | None,
) -> uuid.UUID | None:
    """Best-effort PromptLog capture with a step ref (policy/zero-retention aware)."""
    try:
        from tollms.services.prompt_logging.capture import capture_post

        lines: list[str] = []
        for message in messages:
            role = str(message.get("role") or "")
            content = str(message.get("content") or "")
            if message.get("tool_calls"):
                content = f"{content} [tool_calls]".strip()
            if content:
                lines.append(f"{role}: {content}")
        acct = acct or {}
        row = capture_post(
            db,
            input_text="\n".join(lines),
            output_text=output_text,
            user_id=run.get("owner_user_id") or run.get("initiated_by_user_id"),
            org_id=run.get("owner_org_id"),
            api_key_id=run.get("api_key_id"),
            provider_id=acct.get("provider_id"),
            model_id=acct.get("model_id"),
            conversation_id=run.get("conversation_id"),
            endpoint="agent_run",
            source="internal",
            request_id=f"{run['trace_id']}:llm:{step_id}",
            status=status,
            tokens={"prompt": int(tokens.get("in", 0) or 0),
                    "completion": int(tokens.get("out", 0) or 0)},
            full_tokens={
                "total": int(usage.get("total_tokens") or 0),
                "cache_read": int(usage.get("cache_read_tokens") or 0),
                "cache_write": int(usage.get("cache_write_tokens") or 0),
                "reasoning": int(usage.get("reasoning_tokens") or 0),
            },
            latency_ms=latency_ms,
            error_code=error_code,
            trace_id=run.get("trace_id"),
            session_key=(str(run.get("conversation_id"))
                         if run.get("conversation_id") else None),
            cost=cost,
            currency="USD" if cost and cost.get("total") is not None else None,
            allow_store=True,
        )
        return row.id if row is not None else None
    except Exception:
        logger.warning("executor: promptlog capture failed (fail-open)",
                       exc_info=True)
        return None


def _record_retrieval_step(
    db: Session, run: dict, retrieval: dict,
) -> None:
    if not isinstance(retrieval, dict):
        return
    try:
        existing = [s for s in list_steps(db, run["id"])
                    if s["kind"] == "retrieval"]
        if existing:
            return
        refs = [
            {k: v for k, v in dict(ref).items() if k != "text"}
            for ref in (retrieval.get("refs") or [])
            if isinstance(ref, dict)
        ]
        step = append_step(db, run["id"], kind="retrieval",
                           trace_id=run["trace_id"])
        finish_step(
            db, step["id"], status="succeeded",
            tokens={"chunks": int(retrieval.get("chunks") or 0),
                    "refs": refs},
            latency_ms=int(float(retrieval.get("latency_ms") or 0) or 0),
        )
        _trace_span(
            db, run["trace_id"], "retrieval",
            latency_ms=int(float(retrieval.get("latency_ms") or 0) or 0),
            tokens={"chunks": int(retrieval.get("chunks") or 0)})
    except Exception:
        logger.warning("executor: retrieval step record failed", exc_info=True)


def retrieval_payload_from_callback(
    callback: Callable, query: str, *, trace_id: str | None = None,
) -> dict:
    """Normalize an injected retrieve callback result into retrieval metadata."""
    del trace_id
    started = time.monotonic()
    try:
        raw = _maybe_await(callback(query))
    except Exception as exc:
        logger.warning("executor: retrieve callback failed (fail-open)",
                       exc_info=True)
        return {"context": "", "refs": [], "chunks": 0,
                "latency_ms": (time.monotonic() - started) * 1000.0,
                "errors": [_safe_error_message(exc)], "refs_only": False}
    if isinstance(raw, dict):
        refs = [
            {k: v for k, v in dict(r).items() if k != "text"}
            for r in (raw.get("refs") or raw.get("citations") or [])
            if isinstance(r, dict)
        ]
        context = str(raw.get("context") or raw.get("text") or "")
        return {
            "context": context,
            "refs": refs,
            "chunks": int(raw.get("chunks") or len(refs)),
            "latency_ms": float(raw.get("latency_ms") or
                                (time.monotonic() - started) * 1000.0),
            "errors": list(raw.get("errors") or []),
            "refs_only": bool(raw.get("refs_only", not context and bool(refs))),
        }
    if isinstance(raw, list):
        refs = []
        texts = []
        for entry in raw:
            if isinstance(entry, dict):
                refs.append({k: v for k, v in entry.items() if k != "text"})
                if entry.get("text"):
                    texts.append(str(entry["text"]))
            else:
                texts.append(str(entry))
        return {
            "context": "\n".join(texts), "refs": refs,
            "chunks": len(raw),
            "latency_ms": (time.monotonic() - started) * 1000.0,
            "errors": [], "refs_only": not texts and bool(refs),
        }
    return {"context": "", "refs": [], "chunks": 0,
            "latency_ms": (time.monotonic() - started) * 1000.0,
            "errors": [], "refs_only": False}


def _tool_specs(bindings: dict[str, dict]) -> list[dict] | None:
    specs: list[dict] = []
    for name, binding in bindings.items():
        schema = binding.get("schema_") if isinstance(binding.get("schema_"), dict) else {}
        if not schema:
            schema = {"type": "object"}
        description = (schema.get("description")
                       or binding.get("description") or f"Invoke tool {name}")
        if isinstance(description, str):
            description = description[:1000]
        specs.append({
            "name": name,
            "description": description,
            "input_schema": schema,
            "parameters": schema,
            "type": "function",
            "function": {
                "name": name,
                "description": description,
                "parameters": schema,
            },
        })
    return specs or None


def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return asyncio.run(value)
    return value


def build_gateway_model_call(provider: Any, model: Any,
                             credentials: dict | None = None) -> Callable:
    """Default model seam: canonical provider-runtime client, never a second engine.

    Offline/test transport uses the injected module adapter factory hook;
    production rides provider-runtime HTTP with a broker credential_ref.
    """
    import uuid

    from tollms.services.adapters.base import ChatMessage
    from tollms.services.adapters.unified import UnifiedRequest
    from tollms.services.clients import provider_runtime as provider_runtime_client

    provider_type = getattr(getattr(provider, "provider_type", None), "value", None) or str(
        getattr(provider, "provider_type", "OPENAI")
    )
    metadata = provider_runtime_client.model_metadata(model)
    provider_id = getattr(provider, "id", None)
    offline = provider_runtime_client.offline()

    def _offline_factory(_pt, _ep, _mid, creds, transport=None):
        from tollms.services.adapters import factory as factory_mod

        return factory_mod.build_adapter(provider, model, creds or {}, transport)

    def _offline_credentials():
        if credentials is not None:
            return dict(credentials)
        from tollms.services.provider_credentials import decrypted_credentials

        return decrypted_credentials(provider)

    async def _call(messages: list[dict],
                    tools: list[dict] | None = None,
                    tool_choice: Any = None,
                    **extra: Any) -> dict:
        chat_messages: list[ChatMessage] = []
        for m in messages:
            if isinstance(m, dict):
                role = m.get("role", "user")
                content = m.get("content", "")
                msg_extra = dict(m.get("extra") or {})
                for key in ("tool_calls", "function_call", "tool_call_id", "name",
                            "call_id", "blocks", "response_item"):
                    if m.get(key) is not None:
                        msg_extra.setdefault(key, m[key])
            else:
                role, content, msg_extra = "user", str(m), {}
            chat_messages.append(ChatMessage(role=role, content=content, extra=msg_extra))
        endpoint = getattr(model, "primary_endpoint", None) or "chat_completions"
        unified = UnifiedRequest(
            endpoint=endpoint,
            model_identifier=f"{str(provider_type).lower()}/{getattr(model, 'model_id', '')}",
            messages=chat_messages,
            tools=tools,
            tool_choice=tool_choice,
            provider_type=str(provider_type),
            model_metadata=metadata,
            raw=dict(extra or {}),
        )
        request_id = str(extra.get("request_id") or uuid.uuid4().hex)
        result = await provider_runtime_client.chat(
            None, chat_messages,
            provider_key=str(provider_id) if provider_id is not None else None,
            request_id=request_id,
            unified=unified,
            provider_id=provider_id,
            provider_type=str(provider_type),
            model_metadata=metadata,
            offline_adapter_factory=_offline_factory if offline else None,
            offline_credentials=_offline_credentials if offline else None,
        )
        tokens = {"in": result.prompt_tokens, "out": result.completion_tokens}
        usage = {
            "prompt_tokens": result.prompt_tokens,
            "completion_tokens": result.completion_tokens,
            "total_tokens": result.total_tokens,
            "cache_read_tokens": result.cache_read_tokens,
            "cache_write_tokens": result.cache_write_tokens,
            "reasoning_tokens": result.reasoning_tokens,
        }
        cost: str | None = None
        costs: dict[str, str | None] = {
            "input_cost": None,
            "output_cost": None,
            "cache_read_cost": None,
            "cache_write_cost": None,
            "reasoning_cost": None,
        }
        try:
            from tollms.services.gateway.costing import (
                UsageTokens,
                calculate,
                is_priced,
                prices_for_model,
            )

            prices = prices_for_model(model, None)
            if is_priced(prices):
                breakdown = calculate(
                    UsageTokens(
                        prompt=result.prompt_tokens,
                        completion=result.completion_tokens,
                        cache_read=result.cache_read_tokens,
                        cache_write=result.cache_write_tokens,
                        reasoning=result.reasoning_tokens,
                    ),
                    prices,
                )
                cost = str(breakdown.total_cost)
                costs = {
                    "input_cost": str(breakdown.input_cost),
                    "output_cost": str(breakdown.output_cost),
                    "cache_read_cost": str(breakdown.cache_read_cost),
                    "cache_write_cost": str(breakdown.cache_write_cost),
                    "reasoning_cost": str(breakdown.reasoning_cost),
                }
        except Exception:
            cost = None
        return {
            "text": result.text,
            "tool_calls": result.tool_calls,
            "tokens": tokens,
            "usage": usage,
            "cost": cost,
            "finish_reason": result.finish_reason,
            **costs,
        }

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
    """Tool name -> binding (schema/endpoint/approval flags ride along)."""
    if not (table_exists(db, "agent_tool_bindings") and table_exists(db, "tools")):
        return {}
    try:
        rows = db.execute(text(
            "SELECT t.id, t.name, t.approval_required, t.risk, t.schema_, "
            "t.endpoint FROM agent_tool_bindings b "
            "JOIN tools t ON t.id = b.tool_id "
            "WHERE b.agent_version_id = :version AND t.is_deleted = false"),
            {"version": agent_version_id},
        ).all()
        out: dict[str, dict] = {}
        for tool_id, name, approval, risk, schema, endpoint in rows:
            schema_val = _coerce_json(schema)
            out[name] = {
                "id": tool_id, "approval_required": bool(approval),
                "risk": risk, "schema_": schema_val if isinstance(schema_val, dict) else {},
                "endpoint": endpoint,
            }
        return out
    except Exception:
        logger.warning("executor: tool binding lookup failed", exc_info=True)
        return {}


def _approval_needed(binding: dict) -> bool:
    return bool(binding.get("approval_required")) or binding.get("risk") == "high"


def park_for_approval(
    db: Session, run_id: uuid.UUID, step_id: uuid.UUID,
    requested_by: uuid.UUID, *, tool_name: str = "",
    ttl_s: int | None = None,
) -> dict | None:
    """Park a run on a high-risk tool call. Returns the approval row.

    Decided policy (Q1 2026-11-09, status quo): resume re-prompts the model;
    the approved call is NOT re-executed (args persist as ``args_hash`` only,
    never plaintext). A model re-issuing the identical call parks again —
    approvers should expect re-park on re-issue. See QUESTIONS_FOR_USER.md.
    """
    approval_id = uuid.uuid4()
    now = _utcnow()
    try:
        from tollms.services.tools.approvals import APPROVAL_TTL_S
    except Exception:
        APPROVAL_TTL_S = 3600
    ttl = APPROVAL_TTL_S if ttl_s is None else int(ttl_s)
    expires_at = now + timedelta(seconds=max(1, ttl))
    db.execute(text(
        "INSERT INTO agent_approvals (id, run_id, step_id, status, "
        "requested_by, expires_at, created_at, updated_at) VALUES (:id, :run, "
        ":step, 'pending', :by, :expires, :now, :now)"),
        {"id": approval_id, "run": run_id, "step": step_id,
         "by": requested_by, "expires": expires_at, "now": now},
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
        db.execute(text(
            "UPDATE agent_runs SET attempts = 0, last_error = NULL, "
            "heartbeat_at = NULL, updated_at = :now WHERE id = :id"),
            {"now": _utcnow(), "id": run_id})
        db.commit()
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
    retrieval: dict | None = None,
    memory_hook: Callable | None = None,
    spend_gate: Callable[[Decimal], None] | None = None,
    grant_check: Callable[[], bool] | None = None,
    started_monotonic: float | None = None,
    accounting_context: dict | None = None,
    guardrail_pre_checked: bool = False,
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
    touch_heartbeat(db, run_id)
    _trace_start(db, run)
    acct = dict(accounting_context or {})
    if not guardrail_pre_checked:
        try:
            guardrail_pre_sync(db, get_run(db, run_id) or run, input_text, acct=acct)
        except Exception as exc:
            from tollms.core.exceptions import ForbiddenError
            if isinstance(exc, ForbiddenError):
                _trace_span(db, run["trace_id"], "guardrail",
                            error_code="guardrail_blocked")
                _trace_finish(db, run["trace_id"], "failed")
                return set_run_status(
                    db, run_id, "failed", error_code="guardrail_blocked",
                    finished=True, last_error=_safe_error_message(exc)) or run
            logger.warning("executor: guardrail pre failed (fail-open)",
                           exc_info=True)
    bindings = _tool_bindings(db, run["agent_version_id"])
    tool_specs = _tool_specs(bindings)
    instructions = _version_instructions(db, run["agent_version_id"])
    prompt_sys, slot_user = _rendered_prompt_system(
        db, run["agent_version_id"], input_text)
    system_prompt = "\n\n".join(p for p in (instructions, prompt_sys) if p)
    user_content = slot_user if slot_user else input_text
    if retrieval is None and retrieve is not None:
        retrieval = retrieval_payload_from_callback(
            retrieve, input_text, trace_id=run.get("trace_id"))
    if retrieval is not None and (
            retrieval.get("refs") or retrieval.get("chunks")
            or retrieval.get("errors") or retrieval.get("context")):
        _record_retrieval_step(db, run, retrieval)
    if memory_hook is not None:
        try:
            memory_items = _maybe_await(memory_hook(input_text))
        except Exception:
            logger.warning("executor: memory hook failed (fail-open)",
                           exc_info=True)
            memory_items = None
        if memory_items is not None:
            try:
                existing_memory = [
                    st for st in list_steps(db, run_id) if st["kind"] == "memory"
                ]
                if not existing_memory:
                    count = (len(memory_items) if isinstance(memory_items, (list, tuple))
                             else 1)
                    refs: list[dict] = []
                    if isinstance(memory_items, (list, tuple)):
                        for item in memory_items:
                            if not isinstance(item, dict):
                                continue
                            ref = {
                                k: item.get(k) for k in (
                                    "fact_id", "score", "importance",
                                    "scope_type", "scope_id", "refs_only")
                                if k in item
                            }
                            if ref:
                                refs.append(ref)
                    mstep = append_step(db, run_id, kind="memory",
                                        trace_id=run["trace_id"])
                    tokens = {"items": count}
                    if refs:
                        tokens["refs"] = refs
                    finish_step(db, mstep["id"], status="succeeded",
                                tokens=tokens)
            except Exception:
                logger.warning("executor: memory step record failed", exc_info=True)
    conversation = build_context(
        db, run_id, input_text, instructions=system_prompt,
        retrieval_context=(retrieval or {}).get("context")
        if isinstance(retrieval, dict) else None,
        user_text=user_content,
    )
    t0 = started_monotonic if started_monotonic is not None else time.monotonic()
    while True:
        run = get_run(db, run_id)
        assert run is not None
        if run["status"] == "cancelled":
            _trace_finish(db, run["trace_id"], "failed")
            return run
        if run["status"] == "awaiting_approval":
            return run
        touch_heartbeat(db, run_id)
        steps = list_steps(db, run_id)
        iterations_used = sum(1 for s in steps if s["kind"] == "llm")
        tool_calls_used = sum(1 for s in steps if s["kind"] == "tool")
        elapsed = time.monotonic() - t0
        stop = caps_stop(run, effective, elapsed, tool_calls_used, iterations_used)
        if stop is not None:
            _trace_finish(db, run["trace_id"], "failed")
            return set_run_status(db, run_id, "failed", error_code=stop,
                                  finished=True) or run
        if grant_check is not None:
            allowed = grant_check()
        else:
            allowed = has_runner_grant(db, run["agent_id"], run["initiated_by_user_id"])
            if run["owner_user_id"] is not None and run["owner_user_id"] == run["initiated_by_user_id"]:
                allowed = True
            elif run["owner_org_id"] is not None:
                allowed = True if allowed else _org_still_member(db, run)
        if not allowed:
            _trace_finish(db, run["trace_id"], "failed")
            return set_run_status(db, run_id, "failed", error_code="grant_revoked",
                                  finished=True) or run
        if spend_gate is not None:
            try:
                spend_gate(Decimal(str(run.get("total_cost_usd") or 0)))
            except Exception as exc:
                code = getattr(exc, "code", None)
                error = code.value if code is not None else "budget_exceeded"
                _trace_finish(db, run["trace_id"], "failed")
                return set_run_status(db, run_id, "failed", error_code=error,
                                      finished=True) or run
        messages = _trim_messages(conversation, 12000)
        llm_step = append_step(db, run_id, kind="llm", trace_id=run["trace_id"])
        step_rid = f"{run['trace_id']}:llm:{llm_step['id']}"
        from tollms.services import accounting as accounting_engine

        try:
            accounting_engine.reserve(
                db,
                request_id=step_rid,
                source="agent_step",
                user_id=run.get("owner_user_id"),
                organization_id=run.get("owner_org_id"),
                api_key_id=run.get("api_key_id"),
                provider_id=acct.get("provider_id"),
                model_id=acct.get("model_id"),
                conversation_id=run.get("conversation_id"),
                agent_run_id=run["id"],
                endpoint=acct.get("endpoint") or "agent_chat",
                estimated_tokens=0,
                estimated_cost=Decimal(str(acct.get("estimated_cost_usd", "0.01"))),
                provider_label=acct.get("provider_label"),
                model_label=acct.get("model_label"),
            )
        except Exception as exc:
            code = getattr(getattr(exc, "code", None), "value", None) or "budget_exceeded"
            finish_step(db, llm_step["id"], status="failed", error_code=code)
            _trace_finish(db, run["trace_id"], "failed")
            return set_run_status(db, run_id, "failed", error_code=code,
                                  finished=True, last_error=_safe_error_message(exc)) or run
        model_started = time.monotonic()
        model_started_at = _utcnow()
        try:
            outcome = _maybe_await(model_call(messages, tool_specs or None))
        except Exception as exc:
            err_code = getattr(getattr(exc, "code", None), "value", None) or "provider_error"
            latency_ms_f = (time.monotonic() - model_started) * 1000
            try:
                accounting_engine.finalize(
                    db,
                    request_id=step_rid,
                    source="agent_step",
                    status="failed",
                    user_id=run.get("owner_user_id"),
                    organization_id=run.get("owner_org_id"),
                    api_key_id=run.get("api_key_id"),
                    provider_id=acct.get("provider_id"),
                    model_id=acct.get("model_id"),
                    conversation_id=run.get("conversation_id"),
                    agent_run_id=run["id"],
                    endpoint=acct.get("endpoint") or "agent_chat",
                    error_code=err_code,
                    latency_ms=latency_ms_f,
                    request_started_at=model_started_at,
                    provider_label=acct.get("provider_label"),
                    model_label=acct.get("model_label"),
                    projection="request_logs",
                )
            except Exception:
                logger.warning("executor: step failure accounting failed", exc_info=True)
            prompt_log_id = _capture_prompt_log(
                db, run, llm_step["id"], messages, output_text="", usage={},
                tokens={}, cost=None, latency_ms=latency_ms_f, status="failed",
                error_code=err_code, acct=acct)
            finish_step(db, llm_step["id"], status="failed", error_code=err_code,
                        latency_ms=int(latency_ms_f), prompt_log_id=prompt_log_id)
            _trace_span(db, run["trace_id"], "model",
                        latency_ms=int(latency_ms_f), error_code=err_code)
            _trace_finish(db, run["trace_id"], "failed")
            return set_run_status(
                db, run_id, "failed", error_code="provider_error",
                finished=True, last_error=_safe_error_message(exc)) or run
        latency_ms = (time.monotonic() - model_started) * 1000
        latency_int = int(latency_ms)
        outcome = outcome or {}
        text_out = str(outcome.get("text") or "")
        tokens = outcome.get("tokens") or {}
        usage = outcome.get("usage") or {}
        cost = outcome.get("cost")
        try:
            cost_dec = Decimal(str(cost)) if cost is not None else None
        except ArithmeticError:
            cost_dec = None
        prompt_tokens = int(usage.get("prompt_tokens", tokens.get("in", 0)) or 0)
        completion_tokens = int(usage.get("completion_tokens", tokens.get("out", 0)) or 0)
        total_tokens = int(
            usage.get("total_tokens") or (prompt_tokens + completion_tokens)
        )
        norm_tokens = {"in": prompt_tokens, "out": completion_tokens}
        try:
            accounting_engine.finalize(
                db,
                request_id=step_rid,
                source="agent_step",
                status="success",
                user_id=run.get("owner_user_id"),
                organization_id=run.get("owner_org_id"),
                api_key_id=run.get("api_key_id"),
                provider_id=acct.get("provider_id"),
                model_id=acct.get("model_id"),
                conversation_id=run.get("conversation_id"),
                agent_run_id=run["id"],
                endpoint=acct.get("endpoint") or "agent_chat",
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cache_read_tokens=int(usage.get("cache_read_tokens") or 0),
                cache_write_tokens=int(usage.get("cache_write_tokens") or 0),
                reasoning_tokens=int(usage.get("reasoning_tokens") or 0),
                total_tokens=total_tokens,
                input_cost=outcome.get("input_cost"),
                output_cost=outcome.get("output_cost"),
                total_cost=cost_dec,
                cache_read_cost=outcome.get("cache_read_cost"),
                cache_write_cost=outcome.get("cache_write_cost"),
                reasoning_cost=outcome.get("reasoning_cost"),
                usage_estimated=bool(outcome.get("usage_estimated", False)),
                latency_ms=latency_ms,
                request_started_at=model_started_at,
                provider_label=acct.get("provider_label"),
                model_label=acct.get("model_label"),
                projection="request_logs",
            )
        except Exception as exc:
            code = getattr(getattr(exc, "code", None), "value", None) or "accounting_error"
            finish_step(db, llm_step["id"], status="failed", error_code=code)
            _trace_finish(db, run["trace_id"], "failed")
            return set_run_status(db, run_id, "failed", error_code=code,
                                  finished=True, last_error=_safe_error_message(exc)) or run
        cost_dict = None
        if cost_dec is not None or outcome.get("input_cost") is not None:
            cost_dict = {
                "input": outcome.get("input_cost"),
                "output": outcome.get("output_cost"),
                "total": cost_dec,
            }
        prompt_log_id = _capture_prompt_log(
            db, run, llm_step["id"], messages, output_text=text_out,
            usage=usage, tokens=norm_tokens, cost=cost_dict,
            latency_ms=latency_ms, status="completed", error_code=None, acct=acct)
        current = get_run(db, run_id)
        if current is not None and current["status"] == "cancelled":
            finish_step(db, llm_step["id"], status="succeeded",
                        tokens=norm_tokens,
                        cost_usd=cost_dec if cost_dec is not None else Decimal(0),
                        latency_ms=latency_int, prompt_log_id=prompt_log_id)
            _trace_span(db, run["trace_id"], "model", latency_ms=latency_int,
                        tokens=norm_tokens, cost_usd=cost_dec)
            _trace_finish(db, run["trace_id"], "failed")
            return current
        requested = list(outcome.get("tool_calls") or [])
        if not requested:
            finish_step(db, llm_step["id"], status="succeeded",
                        tokens=norm_tokens,
                        cost_usd=cost_dec if cost_dec is not None else Decimal(0),
                        latency_ms=latency_int, prompt_log_id=prompt_log_id)
            _trace_span(db, run["trace_id"], "model", latency_ms=latency_int,
                        tokens=norm_tokens, cost_usd=cost_dec)
            if _over_cost(db, run_id, effective):
                _trace_finish(db, run["trace_id"], "failed")
                return set_run_status(db, run_id, "failed", error_code="max_cost_usd",
                                      finished=True) or run
            run = set_run_status(db, run_id, "succeeded", finished=True) or run
            guardrail_post_sync(db, run, text_out, acct=acct)
            _trace_finish(db, run["trace_id"], "succeeded")
            return run
        if tool_call is None:
            finish_step(db, llm_step["id"], status="failed", tokens=norm_tokens,
                        cost_usd=cost_dec if cost_dec is not None else Decimal(0),
                        latency_ms=latency_int, error_code="tool_unsupported",
                        prompt_log_id=prompt_log_id)
            _trace_finish(db, run["trace_id"], "failed")
            return set_run_status(db, run_id, "failed", error_code="tool_unsupported",
                                  finished=True) or run
        if tool_calls_used + len(requested) > effective["max_tool_calls"]:
            finish_step(db, llm_step["id"], status="failed", tokens=norm_tokens,
                        cost_usd=cost_dec if cost_dec is not None else Decimal(0),
                        latency_ms=latency_int, error_code="max_tool_calls",
                        prompt_log_id=prompt_log_id)
            _trace_finish(db, run["trace_id"], "failed")
            return set_run_status(db, run_id, "failed", error_code="max_tool_calls",
                                  finished=True) or run
        finish_step(db, llm_step["id"], status="succeeded",
                    tokens=norm_tokens,
                    cost_usd=cost_dec if cost_dec is not None else Decimal(0),
                    latency_ms=latency_int, prompt_log_id=prompt_log_id)
        _trace_span(db, run["trace_id"], "model", latency_ms=latency_int,
                    tokens=norm_tokens, cost_usd=cost_dec)
        if _over_cost(db, run_id, effective):
            _trace_finish(db, run["trace_id"], "failed")
            return set_run_status(db, run_id, "failed", error_code="max_cost_usd",
                                  finished=True) or run
        normalized_calls: list[dict] = []
        for call in requested:
            if not isinstance(call, dict):
                continue
            call_id = str(call.get("id") or f"call_{uuid.uuid4().hex[:12]}")
            function = call.get("function") if isinstance(call.get("function"), dict) else {}
            name = str(call.get("name") or function.get("name") or "")
            raw_args = call.get("arguments")
            if raw_args is None:
                raw_args = function.get("arguments")
            if isinstance(raw_args, str):
                arg_str = raw_args
                try:
                    args_obj = json.loads(raw_args) if raw_args.strip() else {}
                except ValueError:
                    args_obj = {}
            elif isinstance(raw_args, dict):
                args_obj = dict(raw_args)
                arg_str = json.dumps(args_obj, default=str)
            else:
                args_obj = {}
                arg_str = "{}"
            if not isinstance(args_obj, dict):
                args_obj = {}
            normalized_calls.append({
                "id": call_id, "name": name, "arguments": args_obj,
                "argument_str": arg_str,
            })
        conversation.append({
            "role": "assistant",
            "content": text_out,
            "tool_calls": [
                {"id": c["id"], "type": "function",
                 "function": {"name": c["name"],
                              "arguments": c["argument_str"]}}
                for c in normalized_calls
            ],
        })
        for call in normalized_calls:
            current = get_run(db, run_id)
            if current is not None and current["status"] == "cancelled":
                _trace_finish(db, run["trace_id"], "failed")
                return current
            name = call["name"]
            binding = bindings.get(name)
            if binding is None:
                tool_step = append_step(db, run_id, kind="tool",
                                        trace_id=run["trace_id"])
                finish_step(db, tool_step["id"], status="failed",
                            error_code="tool_not_bound")
                _trace_finish(db, run["trace_id"], "failed")
                return set_run_status(db, run_id, "failed", error_code="tool_not_bound",
                                      finished=True) or run
            args = call["arguments"]
            tool_step = append_step(db, run_id, kind="tool",
                                    trace_id=run["trace_id"])
            if _approval_needed(binding) and table_exists(db, "agent_approvals"):
                park_for_approval(db, run_id, tool_step["id"],
                                  run["initiated_by_user_id"], tool_name=name)
                return get_run(db, run_id) or run
            try:
                result = _maybe_await(tool_call(binding["id"], args))
            except Exception as exc:
                finish_step(db, tool_step["id"], status="failed",
                            error_code="tool_error")
                _trace_span(db, run["trace_id"], "tool",
                            error_code="tool_error")
                _trace_finish(db, run["trace_id"], "failed")
                return set_run_status(
                    db, run_id, "failed", error_code="tool_error",
                    finished=True, last_error=_safe_error_message(exc)) or run
            result = result or {}
            output = str(result.get("output") or "")[:4000]
            try:
                tool_cost = Decimal(str(result.get("cost") or 0))
            except ArithmeticError:
                tool_cost = Decimal(0)
            finish_step(db, tool_step["id"], status="succeeded",
                        cost_usd=tool_cost, prompt_log_id=None)
            _trace_span(db, run["trace_id"], "tool", cost_usd=tool_cost)
            conversation.append({
                "role": "tool",
                "tool_call_id": call["id"],
                "name": name,
                "content": output,
            })
            if retrieve is not None:
                try:
                    hits = _maybe_await(retrieve(output or input_text)) or []
                except Exception:
                    hits = []
                if hits:
                    ret_step = append_step(db, run_id, kind="retrieval",
                                           trace_id=run["trace_id"])
                    refs = [
                        {k: v for k, v in h.items() if k != "text"}
                        for h in hits if isinstance(h, dict)
                    ]
                    finish_step(db, ret_step["id"], status="succeeded",
                                tokens={"hits": len(hits), "refs": refs})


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
    input_text: str | None = None,
    **loop_kwargs: Any,
) -> dict | None:
    """Restart-recovery: stale running (or queued) runs resume from the ledger.

    Terminal rows return untouched; parked runs need an approval decision
    first (rejected/expired approvals already flipped them terminal). When
    ``input_text`` is omitted it is decrypted from the persisted run input.
    """
    run = get_run(db, run_id)
    if run is None or run["status"] in TERMINAL_STATUSES:
        return run
    if run["status"] == "awaiting_approval":
        pending = list_pending_approvals(db, run_id)
        if pending:
            return run
        set_run_status(db, run_id, "queued")
    if input_text is None:
        input_text = decrypt_run_input(get_run_input_cipher(db, run_id))
    if input_text is None:
        raise ValidationError("run input is missing or expired")
    return run_loop(db, run_id, input_text, **loop_kwargs)
