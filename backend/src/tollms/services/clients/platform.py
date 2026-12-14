"""gateway -> platform client: key-context, spend/budget gates, api-log ledger rows.

Ownership (§13, §8, §11): platform owns ``api_request_logs``, key validation, and
budget holds/pools. same-process runs the same engines in-process (identical
semantics); each function is marked with its target ``/internal/v1`` endpoint
for the HTTP-cut cutover.
"""

import logging
from decimal import Decimal
from typing import Any

from tollms.services.clients.transport import base_url, internal_post

logger = logging.getLogger(__name__)

KEY_CONTEXT_PATH = "/internal/v1/key-context"
LEDGER_APPEND_PATH = "/internal/v1/ledger-append"


def authenticate_key(db: Any, raw_key: str, *, deadline_ms: int | None = None) -> Any | None:
    """Resolve a raw bearer key to its ``KeyContext`` (401 oracle stays None).

    SEAM: ``GET /internal/v1/key-context`` (bulk, cached
    ``CONTEXT_TTL_SECONDS``; tombstones outlive cache at +60s — §8). Until platform
    deploys, the same-process engine below is authoritative.
    """
    from tollms.services.api_keys import keys as key_engine

    if base_url("platform") is not None:
        return _http_authenticate(raw_key, deadline_ms=deadline_ms)
    return key_engine.authenticate(db, raw_key)


def _http_authenticate(raw_key: str, *, deadline_ms: int | None = None) -> Any | None:
    """HTTP-cut transport. Unreached until platform deploys (no base URL in same-process)."""
    from tollms.services.api_keys import keys as key_engine
    from tollms.services.clients.transport import run_blocking

    body = run_blocking(
        internal_post(
            "platform", KEY_CONTEXT_PATH, request_id="key-context",
            payload={"key_hash": key_engine.hash_key(raw_key)},
            deadline_ms=deadline_ms,
        )
    )
    if not body:
        return None
    return _context_from_wire(body)


def _context_from_wire(body: dict) -> Any:
    """§8 KeyContext wire dict -> ``KeyContext``. Unknown fields ignored (§2)."""
    import uuid
    from datetime import datetime

    from tollms.services.api_keys.keys import KeyContext, KeyPolicy, ModelPermission

    policy = body.get("policy") or {}

    def _dt(value: Any) -> Any:
        if value is None:
            return None
        try:
            return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
        except ValueError:
            return None

    def _uuid(value: Any) -> Any:
        try:
            return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
        except (ValueError, TypeError, AttributeError):
            return None

    permissions = tuple(
        ModelPermission(
            provider_id=_uuid(item.get("provider_id")),
            model_id=_uuid(item.get("model_id")),
            enabled=bool(item.get("enabled", True)),
            max_budget=item.get("max_budget_usd"),
            rpm=item.get("rpm"),
            tpm=item.get("tpm"),
        )
        for item in (body.get("model_permissions") or [])
        if isinstance(item, dict)
    )
    return KeyContext(
        key_id=_uuid(body.get("key_id")),
        user_id=_uuid(body.get("user_id")),
        name=str(body.get("name") or ""),
        key_prefix=str(body.get("key_prefix") or ""),
        enabled=bool(body.get("enabled", True)),
        expires_at=_dt(body.get("expires_at")),
        policy=KeyPolicy(
            max_budget_usd=policy.get("max_budget_usd"),
            budget_reset_days=policy.get("budget_reset_days"),
            expires_at=_dt(policy.get("expires_at")),
            rpm=policy.get("rpm"), rph=policy.get("rph"), rpd=policy.get("rpd"),
            tpm=policy.get("tpm"), tpd=policy.get("tpd"),
            daily_spend_limit=policy.get("daily_spend_limit"),
            monthly_spend_limit=policy.get("monthly_spend_limit"),
        ),
        org_id=_uuid(body.get("org_id")),
        model_permissions=permissions,
        allow_rules=tuple(body.get("allow_rules") or ()),
        deny_rules=tuple(body.get("deny_rules") or ()),
        owner_is_active=bool(body.get("owner_is_active", True)),
        owner_is_deleted=bool(body.get("owner_is_deleted", False)),
        owner_pending_deletion=bool(body.get("owner_pending_deletion", False)),
    )


def check_pools(db: Any, ctx: Any, estimated_cost: Decimal) -> Any | None:
    """``(reason, pool_id)`` when a covering budget pool is breached, else None.

    SEAM: platform budget-pool check (no contract path yet — the holds API in
    §11 covers reserve/settle/refund; the read gate path is TBD by the platform
    owner, CUTOVER). CUTOVER-only: ignores PLATFORM_BASE_URL even when set — a
    startup warning is logged when the URL is set so the silent-ignore is
    visible. Same-process fallback below is today's ``check_pools``
    verbatim, including its fail-open-on-DB-error gate polarity.
    """
    from tollms.services.budgets import pools as budget_pools

    return budget_pools.check_pools(db, ctx, Decimal(str(estimated_cost or 0)))


def append_api_log(
    db: Any, entry: Any, *, deadline_ms: int | None = None,
    idempotency_key: str | None = None,
) -> None:
    """One ``api_request_logs`` row: metadata only, never payloads (§13).

    SEAM: ``POST /internal/v1/ledger-append`` with
    ``target=api_request_logs``. Same-process runs the ledger seam
    in-process (adopt-on-``request_id`` + ``ledger.persisted`` outbox, same
    savepoint-isolated commit-inside semantics as the engine); the verbatim
    ``log_request`` engine stays as the fallback. Never raises.
    """
    from tollms.services.gateway import api_logs as api_logs_engine

    if base_url("platform") is not None:
        _http_append_api_log(entry, deadline_ms=deadline_ms, idempotency_key=idempotency_key)
        return
    try:
        from tollms.services.ledger.seams import ledger_append

        row = dict(entry.__dict__) if not isinstance(entry, dict) else dict(entry)
        ledger_append(db, target="api_request_logs", request_id=row.get("request_id") or "", row=row)
    except Exception:
        logger.warning("platform append_api_log: ledger-append failed, direct fallback", exc_info=True)
        api_logs_engine.log_request(db, entry)


def _http_append_api_log(
    entry: Any, *, deadline_ms: int | None = None,
    idempotency_key: str | None = None,
) -> None:
    """HTTP-cut transport. Unreached until platform deploys (no base URL in same-process)."""
    from tollms.services.gateway.api_logs import ApiLogEntry

    row: dict[str, Any] = dict(entry.__dict__) if not isinstance(entry, dict) else dict(entry)
    if isinstance(entry, ApiLogEntry):
        row = {
            "request_id": entry.request_id,
            "api_key_id": str(entry.api_key_id) if entry.api_key_id else None,
            "user_id": str(entry.user_id) if entry.user_id else None,
            "org_id": str(entry.org_id) if entry.org_id else None,
            "provider": entry.provider,
            "model": entry.model,
            "endpoint": entry.endpoint,
            "status": entry.status,
            "error_code": entry.error_code,
            "latency_ms": entry.latency_ms,
            "cost": str(entry.cost) if entry.cost is not None else None,
            "input_tokens": entry.input_tokens,
            "output_tokens": entry.output_tokens,
            "cache_read_tokens": entry.cache_read_tokens,
            "cache_write_tokens": entry.cache_write_tokens,
            "reasoning_tokens": entry.reasoning_tokens,
            "total_tokens": entry.total_tokens,
            "ip_address": entry.ip_address,
            "user_agent": entry.user_agent,
            "is_streaming": entry.is_streaming,
            "usage_estimated": entry.usage_estimated,
        }
    awaitable = internal_post(
        "platform", LEDGER_APPEND_PATH, request_id=row.get("request_id") or "",
        payload={"target": "api_request_logs", "request_id": row.get("request_id"), "row": row},
        deadline_ms=deadline_ms, idempotency_key=idempotency_key,
    )
    from tollms.services.clients.transport import run_blocking

    run_blocking(awaitable)
