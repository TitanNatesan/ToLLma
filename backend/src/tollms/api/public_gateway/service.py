"""Public API gateway core: key auth, policy checks, routing, usage, logging.

The public surface (``/v1/*``) never creates conversations or messages: each
request resolves its model through `model_resolution`, is authorized against
the API key policy (`services.api_keys.keys` + `services.gateway.limits`),
routes through the shared provider adapters, and lands in `api_request_logs`
(exactly one row per request, success, stream or failure).
"""

import uuid
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from tollms.api.public_gateway._shared import (
    # Canonical seam bindings (workspace/platform clients live in _shared;
    # patch _shared.<name> — these are the same objects).
    find_for_model,
    log_request,
    # Request preparation + idempotency + guardrail + costing seam (verbatim
    # in _shared; same objects, no logic change).
    ClientMeta,
    _Prepared,
    CHAT_ENDPOINTS,
    ENDPOINT_CAPABILITY,
    _REASONING_OFF_LEVELS,
    _prompt_tokens,
    _media_rate_card_for,
    _estimated_cost,
    _finalize_usage,
    _org_cap_usd,
    _audit_route,
    _record_usage,
    _release_reservation,
    _require_capability,
    _reasoning_requested,
    _require_chat_capabilities,
    _caller_org_ids,
    _prepare,
    _guardrail_invocation_parts,
    _guardrail_action_text,
    _guardrail_post_action_text,
    _guardrail_text,
    _guardrail_pre,
    _guardrail_post,
    _deterministic_generation_id,
    _promptlog_capture,
    _idem_fingerprint,
    _stored_chat_outcome,
    _stored_media_outcome,
    _idem_complete,
    _idem_fail,
    _rebuild_chat_outcome,
    _rebuild_media_outcome,
    _ReplayAdapter,
    _replay_stored,
)
from tollms.core.deps import get_db
from tollms.core.exceptions import (
    AccountPendingDeletionError,
    AuthenticationError,
    ForbiddenError,
)
from tollms.core.sessions import client_meta as _request_client_meta
from tollms.core.sessions import gateway_client_ip
from tollms.models.provider import Provider
from tollms.models.registered_model import AIModel
from tollms.services.api_keys.keys import KeyContext, authenticate, parse_bearer
# Test patch surface: same module object _shared uses, so module-attr patches
# (e.g. key_policy_engine.postgres_deny) keep affecting preparation.
from tollms.services.gateway import key_policy as key_policy_engine
from tollms.services.gateway import translators as translators
from tollms.services.gateway.adapters.base import ChatResult, StreamChunk
from tollms.services.gateway.costing import UsageTokens
# Re-exported for the long-standing test patch surface (canonical home: services.gateway.factory).
from tollms.services.gateway.factory import build_adapter
from tollms.services.gateway.unified import UnifiedRequest as UnifiedRequest
# Re-exported for the long-standing test patch surface (canonical home: services.tokens).
from tollms.services.tokens import estimate_tokens

# Shared-seam re-exports: outcome types + constants live in _shared (the same
# objects execution.py re-exports). Lazy attribute keeps the `service.<name>`
# identity (isinstance/except/construction) without an import cycle.
_SHARED_REEXPORTS = frozenset({
    "ChatOutcome", "MediaOutcome", "StreamResult", "DeniedResult",
    "_LimitsDenied", "MEDIA_IDEM_MAX_BYTES", "_STATUS_CODES",
})


def __getattr__(name: str):
    if name in _SHARED_REEXPORTS:
        import tollms.api.public_gateway._shared as _shared

        return getattr(_shared, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# --- request metadata ------------------------------------------------------------------


def client_meta(request: Request) -> ClientMeta:
    """Build ClientMeta from the incoming request (never trusted for auth)."""
    info = _request_client_meta(request)
    try:
        session_key = (request.headers.get("x-tollma-session-key") or "")[:128] or None
    except Exception:
        session_key = None
    return ClientMeta(
        request_id=uuid.uuid4().hex,
        ip_address=info.get("ip") or None,
        user_agent=info.get("user_agent") or None,
        session_key=session_key,
    )


def policy_client_ip(request: Request) -> str | None:
    """Policy-grade client IP for key checks (XFF only behind a trusted peer)."""
    return gateway_client_ip(request) or None


# --- execution delegates (implementation lives in _shared) ---


def _denied_result(decision) -> "DeniedResult":
    """Leave-behind delegate: implementation lives in _shared.py (verbatim, no logic change)."""
    from tollms.api.public_gateway._shared import _denied_result as _impl
    return _impl(decision)


# --- auth dependency ------------------------------------------------------------------


def _ip_allowed(ctx: KeyContext, ip_text: str | None) -> bool:
    """Leave-behind delegate: implementation lives in _shared.py (verbatim, no logic change)."""
    from tollms.api.public_gateway._shared import _ip_allowed as _impl
    return _impl(ctx, ip_text)


def _deny_event(*,
    reason: str,
    key_prefix: str | None = None,
    endpoint: str | None = None,
    retry_after: bool = False,
    status_code: int | None = None,) -> None:
    """Leave-behind delegate: implementation lives in _shared.py (verbatim, no logic change)."""
    from tollms.api.public_gateway._shared import _deny_event as _impl
    return _impl(reason=reason, key_prefix=key_prefix, endpoint=endpoint, retry_after=retry_after, status_code=status_code)


def _provider_error_event(*,
    code: str, endpoint: str | None, key_prefix: str | None = None) -> None:
    """Leave-behind delegate: implementation lives in _shared.py (verbatim, no logic change)."""
    from tollms.api.public_gateway._shared import _provider_error_event as _impl
    return _impl(code=code, endpoint=endpoint, key_prefix=key_prefix)


def api_key_required(request: Request, db: Session = Depends(get_db)) -> KeyContext:
    """Authenticate `Authorization: Bearer` / `x-api-key` into a KeyContext."""
    raw = parse_bearer(request.headers.get("authorization"), request.headers.get("x-api-key"))
    if not raw:
        _deny_event(reason="auth", status_code=401)
        raise AuthenticationError("missing API key")
    ctx = authenticate(db, raw)
    if ctx is None:
        _deny_event(reason="auth", status_code=401)
        raise AuthenticationError("invalid API key")
    if ctx.owner_is_deleted or not ctx.owner_is_active:
        _deny_event(reason="owner", key_prefix=ctx.key_prefix, status_code=403)
        raise ForbiddenError("API key owner account is disabled")
    if ctx.owner_pending_deletion:
        _deny_event(reason="pending", key_prefix=ctx.key_prefix, status_code=403)
        raise AccountPendingDeletionError("Account scheduled for deletion.")
    if not ctx.enabled:
        _deny_event(reason="disabled", key_prefix=ctx.key_prefix, status_code=403)
        raise ForbiddenError("API key is disabled")
    if ctx.is_expired():
        _deny_event(reason="expired", key_prefix=ctx.key_prefix, status_code=403)
        raise ForbiddenError("API key is expired")
    if not _ip_allowed(ctx, policy_client_ip(request)):
        _deny_event(reason="ip", key_prefix=ctx.key_prefix, status_code=403)
        raise ForbiddenError("request blocked by API key IP rules")
    return ctx


# --- logging / usage helpers ------------------------------------------------------------------


def _error_code(exc: BaseException) -> str:
    """Leave-behind delegate: implementation lives in _shared.py (verbatim, no logic change)."""
    from tollms.api.public_gateway._shared import _error_code as _impl
    return _impl(exc)


def _log_request(db: Session,
    ctx: KeyContext,
    meta: ClientMeta,
    unified: UnifiedRequest,
    *,
    status: str,
    provider_label: str | None = None,
    model_label: str | None = None,
    error_code: str | None = None,
    latency_ms: float | None = None,
    cost: Decimal | None = None,
    tokens: UsageTokens | None = None,
    total_tokens: int | None = None,
    is_streaming: bool = False,
    usage_estimated: bool = False,
    require_persisted: bool = False,) -> None:
    """Leave-behind delegate: implementation lives in _shared.py (verbatim, no logic change)."""
    from tollms.api.public_gateway._shared import _log_request as _impl
    return _impl(db, ctx, meta, unified, status=status, provider_label=provider_label, model_label=model_label, error_code=error_code, latency_ms=latency_ms, cost=cost, tokens=tokens, total_tokens=total_tokens, is_streaming=is_streaming, usage_estimated=usage_estimated, require_persisted=require_persisted)


# --- execution delegates, dispatch (implementation lives in _shared) ---


async def execute_unified(db: Session,
    ctx: KeyContext,
    unified: UnifiedRequest,
    meta: ClientMeta,
    idempotency_key: str | None = None,) -> "ChatOutcome | MediaOutcome | StreamResult | DeniedResult":
    """Leave-behind delegate: implementation lives in _shared.py (verbatim, no logic change)."""
    from tollms.api.public_gateway._shared import execute_unified as _impl
    return await _impl(db, ctx, unified, meta, idempotency_key)


def _tool_kwargs(method: Any, unified: UnifiedRequest) -> dict[str, Any]:
    """Leave-behind delegate: implementation lives in _shared.py (verbatim, no logic change)."""
    from tollms.api.public_gateway._shared import _tool_kwargs as _impl
    return _impl(method, unified)


async def _execute_chat(db: Session, prepared: _Prepared) -> "ChatOutcome":
    """Leave-behind delegate: implementation lives in _shared.py (verbatim, no logic change)."""
    from tollms.api.public_gateway._shared import _execute_chat as _impl
    return await _impl(db, prepared)


def _pick_options(method: Any, options: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any]:
    """Leave-behind delegate: implementation lives in _shared.py (verbatim, no logic change)."""
    from tollms.api.public_gateway._shared import _pick_options as _impl
    return _impl(method, options, keys)


async def _execute_media(db: Session, prepared: _Prepared) -> "MediaOutcome":
    """Leave-behind delegate: implementation lives in _shared.py (verbatim, no logic change)."""
    from tollms.api.public_gateway._shared import _execute_media as _impl
    return await _impl(db, prepared)


def _media_cost(db: Session, prepared: _Prepared, options: dict[str, Any], payloads: list[bytes]) -> tuple[Decimal, bool]:
    """Leave-behind delegate: implementation lives in _shared.py (verbatim, no logic change)."""
    from tollms.api.public_gateway._shared import _media_cost as _impl
    return _impl(db, prepared, options, payloads)


# --- streaming ------------------------------------------------------------------


def _sse(payload: dict, event: str | None = None) -> str:
    """Leave-behind delegate: implementation lives in _shared.py (verbatim, no logic change)."""
    from tollms.api.public_gateway._shared import _sse as _impl
    return _impl(payload, event)


def _absorb(target: ChatResult, chunk: StreamChunk) -> None:
    """Leave-behind delegate: implementation lives in _shared.py (verbatim, no logic change)."""
    from tollms.api.public_gateway._shared import _absorb as _impl
    return _impl(target, chunk)


def _usage_details(tokens: UsageTokens, total: int) -> dict[str, Any]:
    """Leave-behind delegate: implementation lives in _shared.py (verbatim, no logic change)."""
    from tollms.api.public_gateway._shared import _usage_details as _impl
    return _impl(tokens, total)


def _responses_usage_details(tokens: UsageTokens, total: int) -> dict[str, Any]:
    """Leave-behind delegate: implementation lives in _shared.py (verbatim, no logic change)."""
    from tollms.api.public_gateway._shared import _responses_usage_details as _impl
    return _impl(tokens, total)


def _stream_chat(prepared: _Prepared,
    db: Session,
    on_complete: Any = None,
    on_error: Any = None,) -> AsyncIterator[str]:
    """Leave-behind delegate: implementation lives in _shared.py (verbatim, no logic change)."""
    from tollms.api.public_gateway._shared import _stream_chat as _impl
    return _impl(prepared, db, on_complete, on_error)


# --- model listing ------------------------------------------------------------------


def key_identity(db: Session, ctx: KeyContext) -> dict:
    """Identity + budget snapshot for `GET /v1/me`. No provider I/O."""
    from tollms.services.gateway.limits import current_spend

    models = list_public_models(db, ctx)
    return {
        "object": "api_key",
        "id": ctx.key_prefix,
        "name": ctx.name,
        "enabled": ctx.enabled,
        "models": [f"{provider.name}/{model.model_id}" for provider, model in models],
        "model_count": len(models),
        "spend_usd": str(current_spend(ctx)),
        "budget_usd": str(ctx.policy.max_budget_usd) if ctx.policy.max_budget_usd is not None else None,
    }


def list_public_models(db: Session, ctx: KeyContext) -> list[tuple[Provider, AIModel]]:
    """Active models the key is allowed to call: the assignee's personal rows
    (personal key) or exactly the key's own org rows (org key)."""
    from sqlalchemy import and_

    if ctx.org_id is not None:
        scope = (Provider.org_id == ctx.org_id)
    else:
        scope = and_(Provider.org_id.is_(None), Provider.user_id == ctx.user_id)
    rows = db.execute(
        select(Provider, AIModel)
        .join(AIModel, AIModel.provider_id == Provider.id)
        .where(
            scope,
            Provider.is_deleted.is_(False),
            Provider.is_active.is_(True),
            AIModel.is_deleted.is_(False),
            AIModel.is_active.is_(True),
        )
        .order_by(Provider.name, AIModel.model_id)
    )
    return [
        (provider, model)
        for provider, model in rows
        if ctx.model_allowed(provider.id, model.id)
    ]
