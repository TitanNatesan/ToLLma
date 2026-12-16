"""Durable agent-run worker: row-claimed execution, recovery, resume.

The API enqueue paths persist encrypted input and return ``queued``; this
services-layer worker claims rows with ``FOR UPDATE SKIP LOCKED``, runs the
guardrail pre-check + executor loop + terminal accounting, and lands the
final state. Stale ``running`` rows are reclaimed with bounded attempts;
approval decisions requeue and resume from the persisted encrypted input.
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from sqlalchemy import text
from sqlalchemy.orm import Session

from tollms.services.agents import executor as executor_engine
from tollms.services.agents import runtime as agent_runtime
from tollms.services.agents.attribution import table_exists

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
STALE_AFTER_S = 600
WORKER_CLAIM_LIMIT = 5

# Injectable test seams (production leaves these None -> real gateway/tools).
DEFAULT_MODEL_CALL: Callable | None = None
DEFAULT_TOOL_CALL: Callable | None = None
DEFAULT_RETRIEVE: Callable | None = None
DEFAULT_MEMORY_HOOK: Callable | None = None

_seams_lock = threading.Lock()
_run_seams: dict[uuid.UUID, dict[str, Any]] = {}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def register_seams(
    run_id: uuid.UUID, *, model_call: Callable | None = None,
    tool_call: Callable | None = None, retrieve: Callable | None = None,
    memory_hook: Callable | None = None,
) -> None:
    """Bind in-process test overrides to one queued run (never persisted)."""
    with _seams_lock:
        _run_seams[uuid.UUID(str(run_id))] = {
            "model_call": model_call, "tool_call": tool_call,
            "retrieve": retrieve, "memory_hook": memory_hook,
        }


def clear_seams(run_id: uuid.UUID | None = None) -> None:
    with _seams_lock:
        if run_id is None:
            _run_seams.clear()
        else:
            _run_seams.pop(uuid.UUID(str(run_id)), None)


def _seams_for(run_id: Any) -> dict[str, Any]:
    try:
        key = uuid.UUID(str(run_id))
    except (ValueError, TypeError):
        return {}
    with _seams_lock:
        return dict(_run_seams.get(key) or {})


def _coerce_json(value: Any) -> Any:
    if isinstance(value, (dict, list)) or value is None:
        return value
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def _version_row(db: Session, version_id: uuid.UUID) -> dict | None:
    if not table_exists(db, "agent_versions"):
        return None
    row = db.execute(text(
        "SELECT id, agent_id, version_no, instructions, model_config, "
        "memory_config, execution_limits, status, published_at, "
        "created_by, created_at FROM agent_versions WHERE id = :id"),
        {"id": version_id}).mappings().first()
    if row is None:
        return None
    out = dict(row)
    for key in ("model_config", "memory_config", "execution_limits"):
        out[key] = _coerce_json(out.get(key)) or {}
    return out


def reclaim_stalled(
    db: Session, *, now: datetime | None = None,
    stale_after_s: int = STALE_AFTER_S,
    max_attempts: int = MAX_ATTEMPTS,
) -> int:
    """Startup/periodic recovery: stale running -> queued (bounded) or failed.

    Queued rows already at the attempt cap are failed as exhausted. Terminal
    rows keep no persisted input (scrub pass runs here too).
    """
    moment = now or _utcnow()
    cutoff = moment - timedelta(seconds=max(0, stale_after_s))
    stale = list(db.execute(text(
        "SELECT id, attempts FROM agent_runs "
        "WHERE status = 'running' "
        "AND COALESCE(heartbeat_at, updated_at) < :cutoff"),
        {"cutoff": cutoff}).mappings().all())
    exhausted = list(db.execute(text(
        "SELECT id FROM agent_runs "
        "WHERE status = 'queued' AND attempts >= :cap"),
        {"cap": max_attempts}).mappings().all())
    recovered = 0
    for row in stale:
        attempts = int(row["attempts"] or 0)
        if attempts >= max_attempts:
            db.execute(text(
                "UPDATE agent_runs SET status = 'failed', "
                "error_code = COALESCE(error_code, 'worker_attempts_exhausted'), "
                "last_error = 'worker restart recovery: attempts exhausted', "
                "finished_at = COALESCE(finished_at, :now), "
                "heartbeat_at = NULL, input_cipher = NULL, updated_at = :now "
                "WHERE id = :id AND status = 'running'"),
                {"now": moment, "id": row["id"]})
        else:
            db.execute(text(
                "UPDATE agent_runs SET status = 'queued', "
                "heartbeat_at = NULL, "
                "last_error = 'worker restart recovery', updated_at = :now "
                "WHERE id = :id AND status = 'running'"),
                {"now": moment, "id": row["id"]})
        recovered += 1
    for row in exhausted:
        db.execute(text(
            "UPDATE agent_runs SET status = 'failed', "
            "error_code = COALESCE(error_code, 'worker_attempts_exhausted'), "
            "last_error = 'attempts exhausted', "
            "finished_at = COALESCE(finished_at, :now), "
            "input_cipher = NULL, updated_at = :now "
            "WHERE id = :id AND status = 'queued'"),
            {"now": moment, "id": row["id"]})
        recovered += 1
    if (table_exists(db, "agent_approvals")
            and table_exists(db, "agent_runs")):
        orphaned = list(db.execute(text(
            "SELECT r.id FROM agent_runs r "
            "WHERE r.status = 'awaiting_approval' AND NOT EXISTS ("
            "  SELECT 1 FROM agent_approvals a "
            "  WHERE a.run_id = r.id AND a.status = 'pending')"
        )).mappings().all())
        for row in orphaned:
            db.execute(text(
                "UPDATE agent_runs SET status = 'queued', "
                "last_error = 'worker restart recovery: no pending approval', "
                "heartbeat_at = NULL, updated_at = :now "
                "WHERE id = :id AND status = 'awaiting_approval'"),
                {"now": moment, "id": row["id"]})
            recovered += 1
    if recovered:
        db.commit()
        logger.info("agent worker reclaimed %d stalled/exhausted runs", recovered)
    try:
        executor_engine.scrub_terminal_run_inputs(db)
    except Exception:
        logger.warning("agent worker terminal input scrub failed", exc_info=True)
    return recovered


def claim_due_runs(
    db: Session, *, limit: int = WORKER_CLAIM_LIMIT,
    max_attempts: int = MAX_ATTEMPTS, now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Atomically claim queued runs (queued -> running, attempts + 1)."""
    moment = now or _utcnow()
    rows = db.execute(text(
        "UPDATE agent_runs SET status = 'running', attempts = attempts + 1, "
        "started_at = COALESCE(started_at, :now), heartbeat_at = :now, "
        "last_error = NULL, updated_at = :now "
        "WHERE id IN ("
        "  SELECT id FROM agent_runs WHERE status = 'queued' "
        "  AND attempts < :cap ORDER BY created_at, id LIMIT :n "
        "  FOR UPDATE SKIP LOCKED"
        ") AND status = 'queued' AND attempts < :cap "
        "RETURNING id, agent_id, agent_version_id, owner_user_id, "
        "owner_org_id, initiated_by_user_id, api_key_id, conversation_id, "
        "trace_id, idempotency_key, input_cipher, attempts, started_at, "
        "created_at"),
        {"now": moment, "cap": max_attempts, "n": max(1, limit)}
    ).mappings().all()
    claimed = [dict(row) for row in rows]
    if claimed:
        db.commit()
        logger.info("agent worker claimed %d runs", len(claimed))
    return claimed


def _resolve_model_and_acct(
    db: Session, claimed: dict, version: dict,
) -> dict[str, Any]:
    actor = claimed.get("owner_user_id") or claimed.get("initiated_by_user_id")
    provider, model = agent_runtime.resolve_provider_model(
        db, version, actor, claimed.get("owner_org_id"))
    return agent_runtime.accounting_context(provider, model)


def _default_model_call(
    db: Session, claimed: dict, version: dict, acct: dict,
) -> Callable:
    actor = claimed.get("owner_user_id") or claimed.get("initiated_by_user_id")
    provider, model = agent_runtime.resolve_provider_model(
        db, version, actor, claimed.get("owner_org_id"))
    from tollms.services.clients import provider_runtime as provider_runtime_client
    from tollms.services.provider_credentials import decrypted_credentials

    credentials = (
        decrypted_credentials(provider)
        if provider_runtime_client.offline() else None
    )
    acct.update(agent_runtime.accounting_context(provider, model))
    return executor_engine.build_gateway_model_call(provider, model, credentials)


def _retrieval_plan(
    db: Session, claimed: dict, version: dict,
) -> tuple[dict | None, Callable | None]:
    try:
        from tollms.services.agents import retrieval as retrieval_engine
        from tollms.services.kb import runtime as kb_runtime

        resolved = retrieval_engine.resolve_agent_retrieval(
            db, uuid.UUID(str(claimed["agent_version_id"])))
    except Exception:
        logger.warning("agent worker: retrieval resolution failed", exc_info=True)
        return None, None
    pins = resolved.get("kb_pins") or []
    if not pins:
        return None, None
    actor = claimed.get("owner_user_id") or claimed.get("initiated_by_user_id")
    trace_id = claimed.get("trace_id")

    def _run(query: str) -> dict:
        return kb_runtime.retrieve_and_assemble_for_agent(
            db, uuid.UUID(str(claimed["agent_version_id"])), query,
            actor_user_id=actor, trace_id=trace_id)

    meta = _run(claimed.get("_input_text") or "")

    def _retrieve_tool_output(query: str) -> list[dict]:
        return _run(query).get("refs") or []

    return meta, _retrieve_tool_output


def _latency_sweep(db: Session, run_id: uuid.UUID) -> None:
    try:
        run = executor_engine.get_run(db, run_id)
        if run is None or run.get("latency_ms") is not None:
            return
        started = run.get("started_at")
        finished = run.get("finished_at")
        if started is None or finished is None:
            return
        ms = max(0, int((finished - started).total_seconds() * 1000))
        db.execute(text(
            "UPDATE agent_runs SET latency_ms = :ms, updated_at = :now "
            "WHERE id = :id"),
            {"ms": ms, "now": _utcnow(), "id": run_id})
        db.commit()
    except Exception:
        db.rollback()
        logger.warning("agent worker: latency update failed", exc_info=True)


def execute_claimed_run(
    db: Session, claimed: dict, *,
    model_call: Callable | None = None,
    tool_call: Callable | None = None,
    retrieve: Callable | None = None,
    memory_hook: Callable | None = None,
    max_attempts: int = MAX_ATTEMPTS,
) -> tuple[str, dict | None]:
    """Execute one claimed run. Returns (outcome_status, run_dict)."""
    run_id = uuid.UUID(str(claimed["id"]))
    version = _version_row(db, uuid.UUID(str(claimed["agent_version_id"])))
    if version is None:
        executor_engine.set_run_status(
            db, run_id, "failed", error_code="invocation_failed",
            finished=True, last_error="agent version not found")
        return "failed", executor_engine.get_run(db, run_id)
    input_text = executor_engine.decrypt_run_input(claimed.get("input_cipher"))
    if input_text is None:
        executor_engine.set_run_status(
            db, run_id, "failed", error_code="input_missing",
            finished=True, last_error="run input is missing or expired")
        return "failed", executor_engine.get_run(db, run_id)
    if memory_hook is None:
        memory_hook = (
            DEFAULT_MEMORY_HOOK or _seams_for(run_id).get("memory_hook")
            or agent_runtime.default_memory_hook(db, claimed, version)
        )
    acct: dict[str, Any] = {}
    try:
        model_override = (
            model_call or _seams_for(run_id).get("model_call")
            or DEFAULT_MODEL_CALL
        )
        if model_override is None:
            model_callable = _default_model_call(db, claimed, version, acct)
        else:
            model_callable = model_override
            try:
                acct.update(_resolve_model_and_acct(db, claimed, version))
            except Exception:
                pass
        tool_override = (
            tool_call or _seams_for(run_id).get("tool_call")
            or DEFAULT_TOOL_CALL
        )
        tool_callable = (
            tool_override if tool_override is not None
            else agent_runtime.default_tool_call_builder(db, claimed, version)
        )
        retrieve_override = (
            retrieve or _seams_for(run_id).get("retrieve") or DEFAULT_RETRIEVE
        )
        claimed["_input_text"] = input_text
        if retrieve_override is not None:
            retrieval_meta = executor_engine.retrieval_payload_from_callback(
                retrieve_override, input_text,
                trace_id=claimed.get("trace_id"))
            retrieve_callable = retrieve_override
        else:
            retrieval_meta, retrieve_callable = _retrieval_plan(
                db, claimed, version)
        finished = executor_engine.recover_run(
            db, run_id, input_text,
            model_call=model_callable,
            tool_call=tool_callable,
            retrieve=retrieve_callable,
            retrieval=retrieval_meta if retrieval_meta and (
                retrieval_meta.get("refs") or retrieval_meta.get("chunks")
                or retrieval_meta.get("errors")
            ) else None,
            memory_hook=memory_hook,
            accounting_context=acct,
        )
        _latency_sweep(db, run_id)
        status = str((finished or {}).get("status") or "failed")
        return status, executor_engine.get_run(db, run_id)
    except Exception as exc:
        db.rollback()
        logger.warning("agent worker run %s crashed: %s", run_id,
                       type(exc).__name__, exc_info=True)
        try:
            now = _utcnow()
            db.execute(text(
                "UPDATE agent_steps SET status = 'failed', updated_at = :now "
                "WHERE run_id = :run AND status = 'running'"),
                {"now": now, "run": run_id})
            db.execute(text(
                "UPDATE agent_runs SET status = 'failed', "
                "error_code = COALESCE(error_code, 'invocation_failed'), "
                "last_error = :err, finished_at = COALESCE(finished_at, :now), "
                "heartbeat_at = NULL, input_cipher = NULL, updated_at = :now "
                "WHERE id = :id"),
                {"err": executor_engine._safe_error_message(exc),
                 "now": now, "id": run_id})
            db.commit()
        except Exception:
            db.rollback()
            logger.warning("agent worker failure transition failed",
                           exc_info=True)
        return "failed", executor_engine.get_run(db, run_id)


def run_pass(
    db: Session, *, limit: int = WORKER_CLAIM_LIMIT,
    max_attempts: int = MAX_ATTEMPTS,
    model_call: Callable | None = None,
    tool_call: Callable | None = None,
    retrieve: Callable | None = None,
) -> dict[str, int]:
    """One durable pass: reclaim stale, claim queued, execute."""
    report = {"reclaimed": 0, "claimed": 0, "succeeded": 0, "failed": 0,
              "awaiting_approval": 0, "cancelled": 0, "requeued": 0}
    report["reclaimed"] = reclaim_stalled(db, max_attempts=max_attempts)
    claimed = claim_due_runs(db, limit=limit, max_attempts=max_attempts)
    report["claimed"] = len(claimed)
    for row in claimed:
        status, _run = execute_claimed_run(
            db, row, model_call=model_call, tool_call=tool_call,
            retrieve=retrieve, max_attempts=max_attempts)
        if status in report:
            report[status] += 1
        else:
            report["failed"] += 1
    return report


def startup_recover(db: Session) -> dict[str, int]:
    """Consumer startup: immediately recover stale runs + expired approvals."""
    reclaimed = reclaim_stalled(db, stale_after_s=0)
    expired = 0
    try:
        from tollms.services.tools import approvals as approvals_engine

        expired = approvals_engine.sweep_expired_approvals(db)
    except Exception:
        logger.warning("agent worker startup approval sweep failed",
                       exc_info=True)
    return {"reclaimed": reclaimed, "approvals_expired": expired}
