"""gateway -> workspace client: model-entry, ledger rows, guardrail eval, prompt-log capture.

Ownership (§13, §9, §10, §12, §14): workspace owns ``request_logs`` + ``messages``,
the model registry, and guardrail evaluation. same-process runs the same engines
in-process (identical semantics); each function is marked with its target
``/internal/v1`` endpoint for the HTTP-cut cutover.
"""

import logging
from typing import Any

from tollms.services.clients.transport import base_url, internal_post, run_blocking

logger = logging.getLogger(__name__)

MODEL_ENTRY_PATH = "/internal/v1/model-entry"
LEDGER_APPEND_PATH = "/internal/v1/ledger-append"
GUARDRAIL_EVAL_PATH = "/internal/v1/guardrail-eval"


def find_model_entry(db: Any, provider_type: str, model_label: str) -> Any | None:
    """Repository intelligence for one model (per-token prices, pin, flags).

    SEAM: ``GET /internal/v1/model-entry`` (§9; miss ⇒ gateway uses
    registered-model prices with pin ``registered-model``, never blocks — §9).
    Same-process fallback below is today's ``find_for_model`` verbatim.
    """
    from tollms.services.model_repository.lookup import find_for_model

    if base_url("workspace") is not None:
        return _http_model_entry(provider_type, model_label)
    return find_for_model(db, provider_type, model_label)


def _http_model_entry(provider_type: str, model_label: str) -> Any | None:
    """HTTP-cut transport. Unreached until workspace deploys (no base URL in same-process)."""
    from types import SimpleNamespace

    body = run_blocking(
        internal_post(
            "workspace", MODEL_ENTRY_PATH, request_id=f"model-entry:{model_label}",
            payload={"provider_type": provider_type, "model": model_label},
        )
    )
    if not body:
        return None
    pricing = body.get("pricing") or {}
    # Per-1M Decimal-as-string on the wire (§2, §10) -> per-token engine shape.
    try:
        scale = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0, "reasoning": 0}
        for field in scale:
            raw = pricing.get(field)
            scale[field] = float(raw) / 1_000_000 if raw is not None else None
    except (TypeError, ValueError):
        return None
    return SimpleNamespace(
        input_cost=scale["input"],
        output_cost=scale["output"],
        cache_read_cost=scale["cache_read"],
        cache_write_cost=scale["cache_write"],
        reasoning_cost=scale["reasoning"],
        supports_prompt_caching=bool(body.get("supports_prompt_caching", False)),
        updated_at=None,
        pricing_pin_hint=body.get("pricing_pin"),
    )


def append_request_log(db: Any, entry: Any) -> Any:
    """One ``request_logs`` row (success/cancel/fail, streaming or not — §13).

    SEAM: ``POST /internal/v1/ledger-append`` with
    ``target=request_logs``. Same-process fallback below is today's
    ``request_logs.record`` verbatim (caller owns the commit).
    """
    from tollms.services import request_logs as request_log_engine

    if base_url("workspace") is not None:
        _http_append("request_logs", _request_log_row(entry), entry)
        return None
    return request_log_engine.record(db, entry)


def _request_log_row(entry: Any) -> dict[str, Any]:
    status = getattr(entry, "status", "success")
    return {
        "user_id": str(entry.user_id) if entry.user_id else None,
        "org_id": str(entry.org_id) if entry.org_id else None,
        "api_key_id": str(entry.api_key_id) if entry.api_key_id else None,
        "conversation_id": str(entry.conversation_id) if entry.conversation_id else None,
        "message_id": str(entry.message_id) if entry.message_id else None,
        "provider_id": str(entry.provider_id) if entry.provider_id else None,
        "model_id": str(entry.model_id) if entry.model_id else None,
        "request_started_at": entry.request_started_at.isoformat() if entry.request_started_at else None,
        "request_completed_at": entry.request_completed_at.isoformat() if entry.request_completed_at else None,
        "latency_ms": entry.latency_ms,
        "prompt_tokens": entry.prompt_tokens,
        "completion_tokens": entry.completion_tokens,
        "total_tokens": entry.total_tokens,
        "cache_read_tokens": entry.cache_read_tokens,
        "cache_write_tokens": entry.cache_write_tokens,
        "reasoning_tokens": entry.reasoning_tokens,
        "input_cost": str(entry.input_cost) if entry.input_cost is not None else None,
        "output_cost": str(entry.output_cost) if entry.output_cost is not None else None,
        "total_cost": str(entry.total_cost) if entry.total_cost is not None else None,
        "status": getattr(status, "value", status),
        "error_code": entry.error_code,
        "is_regeneration": entry.is_regeneration,
        "is_streaming": entry.is_streaming,
        "usage_estimated": entry.usage_estimated,
    }


def _http_append(target: str, row: dict[str, Any], entry: Any) -> None:
    """HTTP-cut transport. Unreached until workspace deploys (no base URL in same-process)."""
    request_id = getattr(entry, "request_id", None) or str(
        getattr(entry, "message_id", "") or getattr(entry, "conversation_id", "")
    )
    run_blocking(
        internal_post(
            "workspace", LEDGER_APPEND_PATH, request_id=request_id,
            payload={"target": target, "request_id": request_id, "row": row},
        )
    )


def guardrail_pre(db: Any, *args: Any, **kwargs: Any) -> Any:
    """Pre-stage guardrail gate: blocks raise, warns log, failures fail per
    ``failure_action`` (§12). Never changes usage counters.

    SEAM: ``POST /internal/v1/guardrail-eval`` with ``stage=pre``.
    Same-process fallback below is today's ``check_pre_sync`` verbatim
    (bridge death fail-closes only when a blocking pre policy demands it).
    """
    from tollms.services.guardrails import enforcement as guardrail_enforcement

    if base_url("workspace") is not None:
        return _http_guardrail("pre", *args, **kwargs)
    return guardrail_enforcement.check_pre_sync(db, *args, **kwargs)


def guardrail_post(db: Any, *args: Any, **kwargs: Any) -> Any:
    """Post-stage guardrail audit: never raises, never withholds on streams,
    never touches usage counters (§12).

    SEAM: ``POST /internal/v1/guardrail-eval`` with ``stage=post``.
    Same-process fallback below is today's ``record_post_sync`` verbatim.
    """
    from tollms.services.guardrails import enforcement as guardrail_enforcement

    if base_url("workspace") is not None:
        return _http_guardrail("post", *args, **kwargs)
    return guardrail_enforcement.record_post_sync(db, *args, **kwargs)


def _http_guardrail(stage: str, *args: Any, **kwargs: Any) -> Any:
    """HTTP-cut transport. Unreached until workspace deploys (no base URL in same-process)."""
    payload = {"stage": stage}
    for key in (
        "text", "action_text", "user_id", "org_id", "provider_id", "model_id",
        "api_key_id", "source", "endpoint", "request_id", "generation_id",
        "allow_block",
    ):
        value = kwargs.get(key)
        if value is not None:
            payload[key] = str(value)
    body = run_blocking(
        internal_post(
            "workspace", GUARDRAIL_EVAL_PATH,
            request_id=str(kwargs.get("request_id") or "guardrail"),
            payload=payload,
        )
    )
    return body.get("action", "allowed")


def enqueue_promptlog(db: Any, **kwargs: Any) -> str | None:
    """Immutable prompt-log ledger write (fail-open, never content-logging).

    SEAM: the prompt-log write moves behind ``ledger-append`` when the
    workspace owner defines its target (no contract yet — CUTOVER). CUTOVER-only:
    ignores WORKSPACE_BASE_URL even when set — a startup warning is logged when
    the URL is set so the silent-ignore is visible. Same-process
    fallback below is today's ``queue.enqueue_post`` verbatim.
    """
    from tollms.services.prompt_logging import queue as promptlog_queue

    return promptlog_queue.enqueue_post(db, **kwargs)
