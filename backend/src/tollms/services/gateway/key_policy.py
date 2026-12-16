"""Shared API-key policy enforcement backed by canonical accounting.

Money caps, model caps, org caps and budget pools are enforced in ONE place:
``services.accounting.reserve`` (PostgreSQL usage_ledger actuals + durable
budget_holds). Valkey/limits only handles operational rate-limit windows
(``include_money=False``). ``reconcile_chat_usage`` delegates to canonical
``accounting.finalize`` (zero usage -> refund).
"""

import ipaddress
import logging
import uuid
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tollms.core.exceptions import (
    AccountPendingDeletionError,
    ApplicationException,
    ForbiddenError,
    NotFoundError,
    TooManyRequestsError,
)
from tollms.models.accounting import UsageLedger
from tollms.models.api_key import ApiKey
from tollms.services.api_keys.keys import KeyContext, compile_context
from tollms.services.gateway import limits

logger = logging.getLogger(__name__)


# --- IP rules (shared by public + in-app) -------------------------------------


def _match_network(address: ipaddress.IPv4Address | ipaddress.IPv6Address, cidr: str) -> bool:
    try:
        network = ipaddress.ip_network(cidr, strict=False)
    except ValueError:
        return False
    try:
        return address in network
    except TypeError:
        return False


def ip_allowed(ctx: KeyContext, ip_text: str | None) -> bool:
    """Deny rules win; empty rules allow all. Fail-closed on bad/missing IP."""
    if not ctx.allow_rules and not ctx.deny_rules:
        return True
    if not ip_text:
        logger.warning("key policy: missing client ip for key %s; denying", ctx.key_prefix)
        return False
    try:
        address = ipaddress.ip_address(ip_text)
    except ValueError:
        logger.warning("key policy: unparseable client ip for key %s; denying", ctx.key_prefix)
        return False
    if any(_match_network(address, rule) for rule in ctx.deny_rules):
        return False
    if not ctx.allow_rules:
        return True
    return any(_match_network(address, rule) for rule in ctx.allow_rules)


# --- context / caps ------------------------------------------------------------


def chat_key_context(db: Session, api_key: ApiKey) -> KeyContext:
    from tollms.models.user import User

    owner = db.get(User, api_key.user_id) if api_key.user_id is not None else None
    return compile_context(api_key, owner)


def org_cap_usd(db: Session, ctx: KeyContext) -> Decimal | None:
    """Live org spend cap for keyed requests (None = personal/uncapped)."""
    org_id = getattr(ctx, "org_id", None)
    if org_id is None:
        return None
    try:
        from tollms.models.organization import Organization

        org = db.get(Organization, org_id)
        if org is None or org.is_deleted:
            return None
        return org.max_spend
    except Exception:
        logger.warning("key policy: org cap lookup failed", exc_info=True)
        return None


# --- canonical ledger reads (compat names kept) -------------------------------


def _window_start(days: int | None, now: datetime) -> datetime | None:
    if days is None or days <= 0:
        return None
    epoch = int(now.timestamp())
    return datetime.fromtimestamp(epoch - epoch % (int(days) * 86400), tz=timezone.utc)


def postgres_spend(db: Session, key_id, *, since: datetime | None = None) -> Decimal:
    """Canonical usage_ledger spend for one key since `since` (all-time None).

    Raises on DB errors (fail-closed callers). Kept as a compatibility read
    helper; enforcement itself uses canonical accounting.
    """
    stmt = select(func.coalesce(func.sum(UsageLedger.total_cost), 0)).where(
        UsageLedger.api_key_id == key_id
    )
    if since is not None:
        stmt = stmt.where(UsageLedger.created_at >= since)
    total = db.scalar(stmt)
    return Decimal(str(total or 0))


def postgres_deny(db: Session, ctx: KeyContext, estimated_cost: Decimal) -> tuple[str, int | None] | None:
    """Compatibility read-only cap check over canonical usage_ledger.

    Production enforcement calls ``accounting.reserve`` directly; this helper
    remains for existing callers/tests and fails closed on DB errors.
    """
    return _deny_over_postgres(db, ctx, estimated_cost, datetime.now(timezone.utc))


def _deny_over_postgres(
    db: Session, ctx: KeyContext, estimated_cost: Decimal, now: datetime
) -> tuple[str, int | None] | None:
    from tollms.services.gateway.limits import (
        _seconds_until_utc_day_end,
        _seconds_until_utc_month_end,
    )

    policy = ctx.policy
    candidates: list[tuple[Decimal | None, datetime | None, str, int | None]] = [
        (policy.max_budget_usd, _window_start(policy.budget_reset_days, now), "budget", None),
        (policy.daily_spend_limit, now.replace(hour=0, minute=0, second=0, microsecond=0),
         "daily_spend", _seconds_until_utc_day_end(now)),
        (policy.monthly_spend_limit, now.replace(day=1, hour=0, minute=0, second=0, microsecond=0),
         "monthly_spend", _seconds_until_utc_month_end(now)),
    ]
    for limit, since, reason, retry_after in candidates:
        if limit is None:
            continue
        try:
            spent = postgres_spend(db, ctx.key_id, since=since)
        except Exception:
            logger.warning(
                "key policy: spend lookup failed; denying key %s on %s",
                ctx.key_id, reason, exc_info=True,
            )
            return reason, retry_after
        if spent + Decimal(str(estimated_cost)) > Decimal(str(limit)):
            return reason, retry_after
    return None


# --- main gate -------------------------------------------------------------------


def enforce_chat_policy(
    db: Session,
    ctx: KeyContext,
    provider,
    model,
    estimated_tokens: int,
    estimated_cost: Decimal,
    request_id: str | None,
    client_ip: str | None,
    org_cap: Decimal | None,
) -> None:
    """Ordered key-policy gate; money enforcement is canonical accounting.reserve.

    Order: owner -> enabled/expired -> IP -> model allow-list -> accounting
    reserve (money caps + pools + durable hold) -> rate-limit windows (Valkey,
    money excluded). Denials raise existing 403/404/429 errors.
    """
    from tollms.services import accounting
    from tollms.services.observability.events import incr_counter

    def _deny(reason: str) -> None:
        incr_counter("gateway.denied", {"reason": reason})

    if ctx.owner_is_deleted or not ctx.owner_is_active:
        _deny("owner")
        raise ForbiddenError("API key owner account is disabled")
    if ctx.owner_pending_deletion:
        _deny("owner")
        raise AccountPendingDeletionError("Account scheduled for deletion.")
    if not ctx.enabled:
        _deny("disabled")
        raise NotFoundError("api key not found")
    if ctx.is_expired():
        _deny("expired")
        raise NotFoundError("api key not found")
    if not ip_allowed(ctx, client_ip):
        _deny("ip")
        raise ForbiddenError("ip_blocked: request blocked by API key IP rules")
    if not ctx.model_allowed(provider.id, model.id):
        _deny("model")
        raise ForbiddenError(f"model_not_allowed: model {model.id} is not allowed for this API key")

    rid = request_id or f"policy:{uuid.uuid4().hex}"
    try:
        accounting.reserve(
            db,
            request_id=rid,
            source="gateway",
            user_id=ctx.user_id,
            organization_id=getattr(ctx, "org_id", None),
            api_key_id=ctx.key_id,
            provider_id=getattr(provider, "id", None),
            model_id=getattr(model, "id", None),
            endpoint=getattr(model, "primary_endpoint", None),
            estimated_tokens=max(0, int(estimated_tokens or 0)),
            estimated_cost=Decimal(str(estimated_cost or 0)),
            provider_label=getattr(getattr(provider, "provider_type", None), "value", None),
            model_label=getattr(model, "model_id", None),
        )
    except TooManyRequestsError:
        _deny("pool")
        raise
    except ForbiddenError:
        _deny("budget")
        raise
    except ApplicationException:
        raise

    decision = limits.check_request(
        ctx,
        provider_id=provider.id,
        model_id=model.id,
        estimated_tokens=max(0, int(estimated_tokens or 0)),
        estimated_cost=Decimal(str(estimated_cost or 0)),
        request_id=rid,
        org_max_spend_usd=None,
        include_money=False,
    )
    if not decision.allowed:
        reason = decision.reason or "rate_limited"
        try:
            accounting.refund(
                db, request_id=rid, reason="cancel", source="gateway", projection="none"
            )
        except Exception:
            logger.warning("key policy: reservation release after rate denial failed", exc_info=True)
        _deny(reason)
        if decision.status_code == 429:
            raise TooManyRequestsError(reason, retry_after=decision.retry_after)
        raise ForbiddenError(reason)


def reconcile_chat_usage(
    ctx: KeyContext | None,
    *,
    provider_id,
    model_id,
    tokens: int,
    cost: Decimal,
    request_id: str | None,
    org_cap: Decimal | None,
    db: Session | None = None,
    status: str | None = None,
    source: str = "internal_chat",
    projection: str | None = "none",
    error_code: str | None = None,
    usage_estimated: bool = False,
    pricing_version: str | None = None,
) -> None:
    """Legacy reconciliation seam delegating to canonical accounting finalize.

    Zero usage releases the hold (refund). Callers with full usage detail
    should call ``services.accounting.finalize`` directly; this wrapper keeps
    the historical signature working and surfaces failures (never reports
    success without committed accounting).
    """
    if ctx is None or request_id is None:
        return
    from tollms.services import accounting

    total_cost = Decimal(str(cost or 0))
    token_count = max(0, int(tokens or 0))
    chosen_status = status or ("success" if (token_count > 0 or total_cost > 0) else "cancelled")
    owns = db is None
    session = db
    if session is None:
        from tollms.db.session import SessionLocal

        session = SessionLocal()
    try:
        accounting.finalize(
            session,
            request_id=request_id,
            source=source,
            status=chosen_status,
            user_id=getattr(ctx, "user_id", None),
            organization_id=getattr(ctx, "org_id", None),
            api_key_id=getattr(ctx, "key_id", None),
            provider_id=provider_id,
            model_id=model_id,
            total_tokens=token_count,
            total_cost=total_cost,
            usage_estimated=usage_estimated,
            pricing_version=pricing_version,
            error_code=error_code,
            projection=projection,
            reason="cancel" if chosen_status == "cancelled" else None,
            is_refund=chosen_status in ("cancelled", "failed") and token_count <= 0 and total_cost <= 0,
        )
    finally:
        if owns:
            session.close()
        del org_cap
