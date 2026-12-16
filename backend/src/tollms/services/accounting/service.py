"""Canonical accounting service: PostgreSQL ledger + durable holds are the
single financial authority.

Lifecycle:

* ``reserve`` — transactional, idempotent by ``request_id`` + deterministic
  payload fingerprint; serializes affected scopes with PostgreSQL advisory
  xact locks, checks key/model/org caps and budget pools against canonical
  usage_ledger actuals + open budget_holds, inserts a ``held`` BudgetHold.
* ``finalize`` — transactional/idempotent; locks hold, validates request_id /
  fingerprint / payload, inserts or updates one usage_ledger row, flips the
  hold settled/refunded, writes legacy projection rows and outbox events in
  the SAME transaction, then invalidates Valkey derived caches best-effort.
* ``refund`` — zero-usage finalize alias; never touches a settled hold; a later
  billable finalize supersedes an earlier zero refund without double billing.
* ``snapshot`` — authoritative windowed sums from usage_ledger (+ open holds
  where requested). DB errors propagate (never fail-open zero).
* ``expire`` — row-locked held -> expired sweep (race-safe).

Nothing here uses Valkey for money authority/retry/breaker semantics.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from tollms.core.exceptions import (
    ApplicationException,
    ConflictError,
    ErrorCode,
    ForbiddenError,
    NotFoundError,
    ServiceUnavailableError,
    TooManyRequestsError,
    ValidationError,
)
from tollms.models.accounting import UsageLedger
from tollms.models.api_key import ApiKey
from tollms.models.budgets import (
    SCOPES,
    BudgetEvent,
    BudgetHold,
    BudgetPool,
)
from tollms.models.outbox import OutboxEvent
from tollms.models.organization import Organization
from tollms.services.accounting.money import (
    as_decimal,
    decimal_str,
    micros_to_usd_str,
    usd_to_micros,
)
from tollms.services.accounting.projections import write_projection
from tollms.services.accounting.types import (
    REQUEST_ID_RE,
    RESERVED_BACKFILL_PREFIX,
    ExpireResult,
    FinalizeResult,
    ReserveResult,
    SnapshotResult,
)

logger = logging.getLogger(__name__)

DEFAULT_HOLD_TTL_SECONDS = 300
_TERMINAL_HOLD_STATUSES = ("settled", "refunded", "expired")
_BILLABLE_STATUSES = ("success", "partial", "completed")


def _validate_request_id(request_id: Any) -> str:
    text = str(request_id or "")
    if not text or len(text) > 128:
        raise ValidationError("request_id is required (max 128 chars)")
    if not REQUEST_ID_RE.fullmatch(text):
        raise ValidationError(
            "request_id must be 1..128 chars from [A-Za-z0-9._:-]"
        )
    if text.startswith(RESERVED_BACKFILL_PREFIX):
        raise ValidationError(
            "request_id uses the reserved legacy canonical-backfill namespace"
        )
    return text


def _validate_event_request_id(event_request_id: Any) -> str | None:
    if event_request_id is None:
        return None
    if (not isinstance(event_request_id, str)
            or not REQUEST_ID_RE.fullmatch(event_request_id)):
        raise ValidationError(
            "event_request_id must be 1..128 chars from [A-Za-z0-9._:-]"
        )
    return event_request_id


# ---------------------------------------------------------------------------
# Locking / fingerprint / scope helpers
# ---------------------------------------------------------------------------


def _advisory_int(value: str) -> int:
    digest = hashlib.sha256(value.encode("utf-8")).digest()
    raw = int.from_bytes(digest[:8], "big", signed=False)
    return raw - (1 << 64) if raw >= (1 << 63) else raw


def _dialect_name(db: Session) -> str:
    try:
        bind = db.get_bind()
        return str(getattr(getattr(bind, "dialect", None), "name", ""))
    except Exception:
        return ""


def _lock_advisory(db: Session, *values: Any) -> None:
    if _dialect_name(db) != "postgresql":
        return
    keys = sorted({_advisory_int(str(v)) for v in values if v is not None and str(v)})
    if not keys:
        return
    for key in keys:
        db.execute(select(func.pg_advisory_xact_lock(key)))


def _norm_dec(value: Decimal | None) -> str | None:
    if value is None:
        return None
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def request_payload_fingerprint(
    *,
    source: str | None,
    user_id: Any = None,
    organization_id: Any = None,
    api_key_id: Any = None,
    provider_id: Any = None,
    model_id: Any = None,
    conversation_id: Any = None,
    message_id: Any = None,
    agent_run_id: Any = None,
    endpoint: str | None = None,
    estimated_micros: int = 0,
    estimated_tokens: int = 0,
    run_id: Any = None,
    legacy_scope_type: str | None = None,
    legacy_scope_id: Any = None,
) -> str:
    parts = [
        "v1",
        str(source or ""),
        str(user_id or ""),
        str(organization_id or ""),
        str(api_key_id or ""),
        str(provider_id or ""),
        str(model_id or ""),
        str(conversation_id or ""),
        str(message_id or ""),
        str(agent_run_id or ""),
        str(endpoint or ""),
        str(int(estimated_micros or 0)),
        str(int(estimated_tokens or 0)),
        str(run_id or ""),
        str(legacy_scope_type or ""),
        str(legacy_scope_id or ""),
    ]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def _resolve_scopes(
    *,
    legacy_scope_type: str | None,
    legacy_scope_id: uuid.UUID | None,
    user_id: uuid.UUID | None,
    organization_id: uuid.UUID | None,
    api_key_id: uuid.UUID | None,
    agent_run_id: uuid.UUID | None,
    run_id: uuid.UUID | None,
) -> tuple[str, uuid.UUID, dict[str, uuid.UUID | None]]:
    if legacy_scope_type is not None:
        if legacy_scope_type not in SCOPES or legacy_scope_id is None:
            raise ValidationError(f"unknown scope_type: {legacy_scope_type!r}")
        if legacy_scope_type == "user":
            user_id = user_id or legacy_scope_id
        elif legacy_scope_type == "org":
            organization_id = organization_id or legacy_scope_id
        elif legacy_scope_type == "key":
            # Do not blind-copy an arbitrary scope_id into the FK column;
            # _reserve_impl resolves it only when an ApiKey row exists.
            pass
        primary = (legacy_scope_type, legacy_scope_id)
    elif api_key_id is not None:
        primary = ("key", api_key_id)
    elif organization_id is not None:
        primary = ("org", organization_id)
    elif user_id is not None:
        primary = ("user", user_id)
    elif agent_run_id is not None:
        primary = ("agent", agent_run_id)
    elif run_id is not None:
        primary = ("agent", run_id)
    else:
        raise ValidationError("accounting reserve requires a scope")
    return primary[0], primary[1], {
        "user_id": user_id,
        "organization_id": organization_id,
        "api_key_id": api_key_id,
        "agent_run_id": agent_run_id,
        "run_id": run_id,
    }


def _scope_filter(scope_type: str, scope_id: uuid.UUID):
    normalized = "org" if scope_type == "organization" else scope_type
    if normalized == "user":
        return UsageLedger.user_id == scope_id
    if normalized == "org":
        return UsageLedger.organization_id == scope_id
    if normalized == "key":
        return UsageLedger.api_key_id == scope_id
    if normalized == "agent":
        return UsageLedger.agent_run_id == scope_id
    if normalized == "provider":
        return UsageLedger.provider_id == scope_id
    if normalized == "model":
        return UsageLedger.model_id == scope_id
    raise ValidationError(f"unknown scope_type: {scope_type!r}")


def _hold_scope_filter(scope_type: str, scope_id: uuid.UUID):
    normalized = "org" if scope_type == "organization" else scope_type
    if normalized == "user":
        return or_(
            (BudgetHold.scope_type == "user") & (BudgetHold.scope_id == scope_id),
            BudgetHold.user_id == scope_id,
        )
    if normalized == "org":
        return or_(
            (BudgetHold.scope_type == "org") & (BudgetHold.scope_id == scope_id),
            BudgetHold.organization_id == scope_id,
        )
    if normalized == "key":
        return or_(
            (BudgetHold.scope_type == "key") & (BudgetHold.scope_id == scope_id),
            BudgetHold.api_key_id == scope_id,
        )
    if normalized == "agent":
        return or_(
            (BudgetHold.scope_type == "agent") & (BudgetHold.scope_id == scope_id),
            BudgetHold.run_id == scope_id,
        )
    if normalized == "provider":
        return BudgetHold.provider_id == scope_id
    if normalized == "model":
        return BudgetHold.model_id == scope_id
    raise ValidationError(f"unknown scope_type: {scope_type!r}")


def _window_bounds(since: datetime | None, until: datetime | None):
    conds = []
    if since is not None:
        conds.append(UsageLedger.created_at >= since)
    if until is not None:
        conds.append(UsageLedger.created_at < until)
    return conds


def ledger_spent_decimal(
    db: Session,
    *,
    scope_type: str,
    scope_id: uuid.UUID,
    since: datetime | None = None,
    until: datetime | None = None,
) -> Decimal:
    filters = [_scope_filter(scope_type, scope_id), *_window_bounds(since, until)]
    value = db.scalar(
        select(func.coalesce(func.sum(UsageLedger.total_cost), 0)).where(*filters)
    )
    return Decimal(str(value or 0))


def ledger_spent_micros(
    db: Session,
    *,
    scope_type: str,
    scope_id: uuid.UUID,
    since: datetime | None = None,
    until: datetime | None = None,
) -> int:
    return usd_to_micros(
        ledger_spent_decimal(
            db, scope_type=scope_type, scope_id=scope_id, since=since, until=until
        )
    )


def open_holds_micros(
    db: Session,
    *,
    scope_type: str,
    scope_id: uuid.UUID,
    since: datetime | None = None,
    until: datetime | None = None,
) -> int:
    filters = [BudgetHold.status == "held", _hold_scope_filter(scope_type, scope_id)]
    if since is not None:
        filters.append(BudgetHold.created_at >= since)
    if until is not None:
        filters.append(BudgetHold.created_at < until)
    value = db.scalar(
        select(func.coalesce(func.sum(BudgetHold.amount_micros), 0)).where(*filters)
    )
    return int(value or 0)


def _scoped_spend_micros(
    db: Session,
    *,
    scope_type: str,
    scope_id: uuid.UUID,
    since: datetime | None = None,
    until: datetime | None = None,
) -> int:
    return ledger_spent_micros(
        db, scope_type=scope_type, scope_id=scope_id, since=since, until=until
    ) + open_holds_micros(
        db, scope_type=scope_type, scope_id=scope_id, since=since, until=until
    )


def _key_combo_spend_micros(
    db: Session,
    *,
    api_key_id: uuid.UUID | None,
    provider_id: uuid.UUID | None,
    model_id: uuid.UUID | None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> int:
    """Key+provider+model spend: ledger actuals + open holds (model caps)."""
    if api_key_id is None:
        return 0
    ledger_filters = [
        UsageLedger.api_key_id == api_key_id,
        *_window_bounds(since, until),
    ]
    if provider_id is not None:
        ledger_filters.append(UsageLedger.provider_id == provider_id)
    else:
        ledger_filters.append(UsageLedger.provider_id.is_(None))
    if model_id is not None:
        ledger_filters.append(UsageLedger.model_id == model_id)
    else:
        ledger_filters.append(UsageLedger.model_id.is_(None))
    ledger_total = db.scalar(
        select(func.coalesce(func.sum(UsageLedger.total_cost), 0)).where(*ledger_filters)
    )
    hold_filters = [
        BudgetHold.status == "held",
        BudgetHold.api_key_id == api_key_id,
    ]
    if provider_id is not None:
        hold_filters.append(BudgetHold.provider_id == provider_id)
    else:
        hold_filters.append(BudgetHold.provider_id.is_(None))
    if model_id is not None:
        hold_filters.append(BudgetHold.model_id == model_id)
    else:
        hold_filters.append(BudgetHold.model_id.is_(None))
    if since is not None:
        hold_filters.append(BudgetHold.created_at >= since)
    if until is not None:
        hold_filters.append(BudgetHold.created_at < until)
    holds_total = db.scalar(
        select(func.coalesce(func.sum(BudgetHold.amount_micros), 0)).where(*hold_filters)
    )
    return usd_to_micros(Decimal(str(ledger_total or 0))) + int(holds_total or 0)


def _period_start(days: int | None, now: datetime) -> datetime | None:
    if days is None or int(days) <= 0:
        return None
    epoch = int(now.timestamp())
    return datetime.fromtimestamp(epoch - epoch % (int(days) * 86400), tz=timezone.utc)


def _seconds_until_utc_day_end(now: datetime) -> int:
    tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(1, int((tomorrow - now).total_seconds()))


def _seconds_until_utc_month_end(now: datetime) -> int:
    if now.month == 12:
        first = now.replace(
            year=now.year + 1, month=1, day=1, hour=0, minute=0, second=0, microsecond=0
        )
    else:
        first = now.replace(month=now.month + 1, day=1, hour=0, minute=0, second=0, microsecond=0)
    return max(1, int((first - now).total_seconds()))


def _key_cap_checks(
    db: Session,
    *,
    api_key_id: uuid.UUID | None,
    provider_id: uuid.UUID | None,
    model_id: uuid.UUID | None,
    organization_id: uuid.UUID | None,
    estimate_micros: int,
    now: datetime,
) -> list[tuple[str, str, int, int | None]]:
    """Return denial candidates as (reason, scope, limit_micros, retry_after)."""
    checks: list[tuple[str, str, int, int | None]] = []
    key = db.get(ApiKey, api_key_id) if api_key_id is not None else None
    policy = key.policy if key is not None else None
    if policy is not None:
        budget_since = _period_start(policy.budget_reset_days, now)
        if policy.max_budget_usd is not None:
            spent = _scoped_spend_micros(
                db, scope_type="key", scope_id=api_key_id or key.id, since=budget_since
            )
            checks.append(("budget", "key", spent + estimate_micros, usd_to_micros(policy.max_budget_usd), None))
        if policy.daily_spend_limit is not None:
            day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
            spent = _scoped_spend_micros(db, scope_type="key", scope_id=key.id, since=day_start)
            checks.append((
                "daily_spend", "key", spent + estimate_micros,
                usd_to_micros(policy.daily_spend_limit), _seconds_until_utc_day_end(now),
            ))
        if policy.monthly_spend_limit is not None:
            month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            spent = _scoped_spend_micros(db, scope_type="key", scope_id=key.id, since=month_start)
            checks.append((
                "monthly_spend", "key", spent + estimate_micros,
                usd_to_micros(policy.monthly_spend_limit), _seconds_until_utc_month_end(now),
            ))
        override = None
        for perm in (getattr(key, "model_permissions", None) or []):
            if not getattr(perm, "enabled", False):
                continue
            if perm.provider_id is not None and perm.provider_id != provider_id:
                continue
            if perm.model_id is not None and perm.model_id != model_id:
                continue
            override = perm
            break
        if override is not None and override.max_budget is not None:
            spent = _key_combo_spend_micros(
                db, api_key_id=key.id, provider_id=provider_id, model_id=model_id,
                since=budget_since,
            )
            checks.append((
                "model_budget", "key_model", spent + estimate_micros,
                usd_to_micros(override.max_budget), None,
            ))
    if organization_id is not None:
        org = db.get(Organization, organization_id)
        if org is not None and not org.is_deleted and org.max_spend is not None:
            spent = _scoped_spend_micros(
                db, scope_type="org", scope_id=organization_id, since=None
            )
            checks.append((
                "org_budget", "org", spent + estimate_micros,
                usd_to_micros(org.max_spend), None,
            ))
    return checks


def _pool_window_since(pool: BudgetPool, now: datetime) -> datetime | None:
    if pool.window == "calendar_month":
        return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return None


def _check_pools_for_reserve(
    db: Session,
    *,
    api_key_id: uuid.UUID | None,
    user_id: uuid.UUID | None,
    organization_id: uuid.UUID | None,
    estimate_micros: int,
    now: datetime,
) -> None:
    from tollms.services.budgets import pools as pool_engine

    pools = pool_engine.matching_pools(
        db, key_id=api_key_id, user_id=user_id, org_id=organization_id
    )
    for pool in sorted(pools, key=lambda p: (p.scope_type, str(p.scope_id))):
        since = _pool_window_since(pool, now)
        spent = _scoped_spend_micros(
            db, scope_type=pool.scope_type, scope_id=pool.scope_id, since=since
        )
        if spent + estimate_micros > usd_to_micros(pool.limit_usd):
            event = BudgetEvent(pool_id=pool.id, kind="threshold_exceeded")
            db.add(event)
            db.commit()
            raise TooManyRequestsError(
                f"pool_limit_exceeded:{pool.scope_type}", retry_after=None
            )


# ---------------------------------------------------------------------------
# Derived cache invalidation (best-effort, after commit)
# ---------------------------------------------------------------------------


def _invalidate_derived_cache(
    *,
    api_key_id: uuid.UUID | None,
    organization_id: uuid.UUID | None,
) -> None:
    try:
        from tollms.services.cache.manager import cache_invalidate_sync

        specs: list[str] = []
        if api_key_id is not None:
            specs.append(f"tollma:apilim:{api_key_id}:spend:*")
            specs.append(f"tollma:apilim:{api_key_id}:model:*:spend:*")
            specs.append(f"tollma:apilim:{api_key_id}:overbudget")
        if organization_id is not None:
            specs.append(f"tollma:apilim:{organization_id}:org-spend")
        if specs:
            cache_invalidate_sync(*specs)
    except Exception:
        logger.debug("accounting: derived cache invalidation failed", exc_info=True)


# ---------------------------------------------------------------------------
# Reserve
# ---------------------------------------------------------------------------


def reserve(
    db: Session,
    *,
    request_id: str,
    source: str = "unknown",
    user_id: uuid.UUID | None = None,
    organization_id: uuid.UUID | None = None,
    api_key_id: uuid.UUID | None = None,
    provider_id: uuid.UUID | None = None,
    model_id: uuid.UUID | None = None,
    conversation_id: uuid.UUID | None = None,
    message_id: uuid.UUID | None = None,
    agent_run_id: uuid.UUID | None = None,
    endpoint: str | None = None,
    estimated_tokens: int = 0,
    estimated_cost: Decimal | float | int | str | None = None,
    estimated_micros: int | None = None,
    ttl_seconds: int = DEFAULT_HOLD_TTL_SECONDS,
    run_id: uuid.UUID | None = None,
    request_fingerprint: str | None = None,
    legacy_scope_type: str | None = None,
    legacy_scope_id: uuid.UUID | None = None,
    provider_label: str | None = None,
    model_label: str | None = None,
    now: datetime | None = None,
) -> ReserveResult:
    request_id = _validate_request_id(request_id)
    moment = now or datetime.now(timezone.utc)
    try:
        return _reserve_impl(
            db,
            request_id=request_id,
            source=source,
            user_id=user_id,
            organization_id=organization_id,
            api_key_id=api_key_id,
            provider_id=provider_id,
            model_id=model_id,
            conversation_id=conversation_id,
            message_id=message_id,
            agent_run_id=agent_run_id,
            endpoint=endpoint,
            estimated_tokens=int(estimated_tokens or 0),
            estimated_cost=estimated_cost,
            estimated_micros=estimated_micros,
            ttl_seconds=max(1, int(ttl_seconds or DEFAULT_HOLD_TTL_SECONDS)),
            run_id=run_id,
            request_fingerprint=request_fingerprint,
            legacy_scope_type=legacy_scope_type,
            legacy_scope_id=legacy_scope_id,
            provider_label=provider_label,
            model_label=model_label,
            now=moment,
        )
    except ApplicationException:
        try:
            db.rollback()
        except Exception:
            pass
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        raise ServiceUnavailableError(
            "accounting ledger unavailable", code=ErrorCode.DATABASE_ERROR
        ) from exc


def _reserve_impl(
    db: Session,
    *,
    request_id: str,
    source: str,
    user_id: uuid.UUID | None,
    organization_id: uuid.UUID | None,
    api_key_id: uuid.UUID | None,
    provider_id: uuid.UUID | None,
    model_id: uuid.UUID | None,
    conversation_id: uuid.UUID | None,
    message_id: uuid.UUID | None,
    agent_run_id: uuid.UUID | None,
    endpoint: str | None,
    estimated_tokens: int,
    estimated_cost: Any,
    estimated_micros: int | None,
    ttl_seconds: int,
    run_id: uuid.UUID | None,
    request_fingerprint: str | None,
    legacy_scope_type: str | None,
    legacy_scope_id: uuid.UUID | None,
    provider_label: str | None,
    model_label: str | None,
    now: datetime,
) -> ReserveResult:
    primary_type, primary_id, scopes = _resolve_scopes(
        legacy_scope_type=legacy_scope_type, legacy_scope_id=legacy_scope_id,
        user_id=user_id, organization_id=organization_id, api_key_id=api_key_id,
        agent_run_id=agent_run_id, run_id=run_id,
    )
    user_id = scopes["user_id"]
    organization_id = scopes["organization_id"]
    api_key_id = scopes["api_key_id"]
    agent_run_id = scopes["agent_run_id"]
    if (
        legacy_scope_type == "key"
        and api_key_id is None
        and legacy_scope_id is not None
        and db.get(ApiKey, legacy_scope_id) is not None
    ):
        api_key_id = legacy_scope_id

    micros = (
        int(estimated_micros) if estimated_micros is not None
        else usd_to_micros(estimated_cost)
    )
    if micros < 0:
        raise ValidationError("estimated cost must be >= 0")
    fingerprint = request_fingerprint or request_payload_fingerprint(
        source=source,
        user_id=user_id,
        organization_id=organization_id,
        api_key_id=api_key_id,
        provider_id=provider_id,
        model_id=model_id,
        conversation_id=conversation_id,
        message_id=message_id,
        agent_run_id=agent_run_id,
        endpoint=endpoint,
        estimated_micros=micros,
        estimated_tokens=estimated_tokens,
        run_id=run_id,
        legacy_scope_type=legacy_scope_type,
        legacy_scope_id=legacy_scope_id,
    )
    _lock_advisory(
        db,
        f"reserve:{request_id}",
        f"scope:key:{api_key_id}" if api_key_id else None,
        f"scope:user:{user_id}" if user_id else None,
        f"scope:org:{organization_id}" if organization_id else None,
        f"scope:model:{api_key_id}:{provider_id}:{model_id}" if api_key_id else None,
    )
    existing = db.scalar(
        select(BudgetHold).where(BudgetHold.request_id == request_id).with_for_update()
    )
    if existing is not None:
        if (
            existing.request_fingerprint is not None
            and request_fingerprint is not None
            and existing.request_fingerprint != request_fingerprint
        ):
            raise ConflictError("request_id already exists with a different payload")
        if existing.request_fingerprint is not None and existing.request_fingerprint != fingerprint:
            raise ConflictError("request_id already exists with a different payload")
        return ReserveResult(
            hold_id=existing.id,
            status=existing.status,
            deduped=True,
            expires_at=existing.expires_at,
            amount_micros=existing.amount_micros,
            request_id=request_id,
            scope_type=existing.scope_type,
            scope_id=existing.scope_id,
        )

    for reason, _scope, spent_plus_est, limit_micros, retry_after in _key_cap_checks(
        db,
        api_key_id=api_key_id,
        provider_id=provider_id,
        model_id=model_id,
        organization_id=organization_id,
        estimate_micros=micros,
        now=now,
    ):
        if spent_plus_est > limit_micros:
            raise ForbiddenError(reason, retry_after=retry_after)

    _check_pools_for_reserve(
        db,
        api_key_id=api_key_id,
        user_id=user_id,
        organization_id=organization_id,
        estimate_micros=micros,
        now=now,
    )

    hold = BudgetHold(
        scope_type=primary_type,
        scope_id=primary_id,
        api_key_id=api_key_id,
        run_id=run_id,
        amount_micros=micros,
        request_id=request_id,
        request_fingerprint=fingerprint,
        source=source,
        user_id=user_id,
        organization_id=organization_id,
        provider_id=provider_id,
        model_id=model_id,
        estimated_tokens=estimated_tokens or None,
        status="held",
        expires_at=now + timedelta(seconds=ttl_seconds),
    )
    try:
        with db.begin_nested():
            db.add(hold)
            db.flush()
        db.commit()
        db.refresh(hold)
    except IntegrityError:
        db.rollback()
        existing = db.scalar(
            select(BudgetHold).where(BudgetHold.request_id == request_id)
        )
        if existing is None:
            raise
        if existing.request_fingerprint and existing.request_fingerprint != fingerprint:
            raise ConflictError("request_id already exists with a different payload") from None
        return ReserveResult(
            hold_id=existing.id,
            status=existing.status,
            deduped=True,
            expires_at=existing.expires_at,
            amount_micros=existing.amount_micros,
            request_id=request_id,
            scope_type=existing.scope_type,
            scope_id=existing.scope_id,
        )
    _invalidate_derived_cache(api_key_id=api_key_id, organization_id=organization_id)
    logger.info(
        "accounting.reserve request_id=%s hold=%s scope=%s:%s micros=%d",
        request_id, hold.id, primary_type, primary_id, micros,
    )
    return ReserveResult(
        hold_id=hold.id,
        status=hold.status,
        deduped=False,
        expires_at=hold.expires_at,
        amount_micros=hold.amount_micros,
        request_id=request_id,
        scope_type=hold.scope_type,
        scope_id=hold.scope_id,
    )


# ---------------------------------------------------------------------------
# Finalize / refund
# ---------------------------------------------------------------------------


def _normalize_status(status: str | None) -> str:
    low = (status or "success").lower()
    if low in ("completed", "ok"):
        return "success"
    if low == "error":
        return "failed"
    if low in ("success", "failed", "cancelled", "partial", "regenerated"):
        return low
    if low in ("refund", "refunded"):
        return "cancelled"
    return low


def _is_billable(status: str, tokens_total: int | None, total_cost: Decimal | None) -> bool:
    if status in _BILLABLE_STATUSES:
        return True
    if tokens_total is not None and tokens_total > 0:
        return True
    return total_cost is not None and total_cost > 0


def _int_or_none(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ValidationError(f"invalid token count: {value!r}") from None


def _normalize_tokens(
    *,
    prompt_tokens: Any,
    completion_tokens: Any,
    cache_read_tokens: Any,
    cache_write_tokens: Any,
    reasoning_tokens: Any,
    total_tokens: Any,
) -> dict[str, int | None]:
    out = {
        "prompt_tokens": _int_or_none(prompt_tokens),
        "completion_tokens": _int_or_none(completion_tokens),
        "cache_read_tokens": _int_or_none(cache_read_tokens),
        "cache_write_tokens": _int_or_none(cache_write_tokens),
        "reasoning_tokens": _int_or_none(reasoning_tokens),
        "total_tokens": _int_or_none(total_tokens),
    }
    if out["total_tokens"] is None and (
        out["prompt_tokens"] is not None or out["completion_tokens"] is not None
    ):
        out["total_tokens"] = (out["prompt_tokens"] or 0) + (out["completion_tokens"] or 0)
    return out


def _existing_signature(row: UsageLedger) -> tuple:
    return (
        row.source,
        row.status,
        str(row.user_id or ""),
        str(row.organization_id or ""),
        str(row.api_key_id or ""),
        str(row.provider_id or ""),
        str(row.model_id or ""),
        str(row.conversation_id or ""),
        str(row.message_id or ""),
        str(row.agent_run_id or ""),
        row.endpoint or "",
        _norm_dec(row.input_cost),
        _norm_dec(row.output_cost),
        _norm_dec(row.total_cost),
        _norm_dec(row.cache_read_cost),
        _norm_dec(row.cache_write_cost),
        _norm_dec(row.reasoning_cost),
        row.prompt_tokens,
        row.completion_tokens,
        row.cache_read_tokens,
        row.cache_write_tokens,
        row.reasoning_tokens,
        row.total_tokens,
        bool(row.usage_estimated),
        row.error_code or "",
        row.pricing_version or "",
    )


def _incoming_signature(**kw: Any) -> tuple:
    return (
        kw["source"],
        kw["status"],
        str(kw["user_id"] or ""),
        str(kw["organization_id"] or ""),
        str(kw["api_key_id"] or ""),
        str(kw["provider_id"] or ""),
        str(kw["model_id"] or ""),
        str(kw["conversation_id"] or ""),
        str(kw["message_id"] or ""),
        str(kw["agent_run_id"] or ""),
        kw["endpoint"] or "",
        _norm_dec(kw["input_cost"]),
        _norm_dec(kw["output_cost"]),
        _norm_dec(kw["total_cost"]),
        _norm_dec(kw["cache_read_cost"]),
        _norm_dec(kw["cache_write_cost"]),
        _norm_dec(kw["reasoning_cost"]),
        kw["tokens"]["prompt_tokens"],
        kw["tokens"]["completion_tokens"],
        kw["tokens"]["cache_read_tokens"],
        kw["tokens"]["cache_write_tokens"],
        kw["tokens"]["reasoning_tokens"],
        kw["tokens"]["total_tokens"],
        bool(kw["usage_estimated"]),
        kw["error_code"] or "",
        kw["pricing_version"] or "",
    )


def _is_zero_refund_ledger(row: UsageLedger, hold: BudgetHold | None) -> bool:
    if hold is None or hold.status != "refunded":
        return False
    if row.status not in ("cancelled", "failed"):
        return False
    if (row.total_cost not in (None, Decimal(0))) or (
        row.input_cost not in (None, Decimal(0))
    ) or (row.output_cost not in (None, Decimal(0))):
        return False
    return not any(
        (value or 0) > 0
        for value in (
            row.prompt_tokens,
            row.completion_tokens,
            row.cache_read_tokens,
            row.cache_write_tokens,
            row.reasoning_tokens,
            row.total_tokens,
        )
    )


def _usage_event_payload(ledger: UsageLedger) -> dict[str, Any]:
    return {
        "request_id": ledger.request_id,
        "key_id": str(ledger.api_key_id) if ledger.api_key_id else None,
        "user_id": str(ledger.user_id) if ledger.user_id else None,
        "org_id": str(ledger.organization_id) if ledger.organization_id else None,
        "provider": ledger.provider_label,
        "model": ledger.model_label,
        "source": ledger.source,
        "status": ledger.status,
        "tokens": {
            "prompt": int(ledger.prompt_tokens or 0),
            "completion": int(ledger.completion_tokens or 0),
            "total": int(ledger.total_tokens or 0),
            "cache_read": int(ledger.cache_read_tokens or 0),
            "cache_write": int(ledger.cache_write_tokens or 0),
            "reasoning": int(ledger.reasoning_tokens or 0),
        },
        "costs_usd": {
            "input": decimal_str(ledger.input_cost),
            "output": decimal_str(ledger.output_cost),
            "total": decimal_str(ledger.total_cost),
        },
        "latency_ms": ledger.latency_ms,
        "streaming": bool(ledger.is_streaming),
        "estimated": bool(ledger.usage_estimated),
    }


def _stage_outbox(
    db: Session,
    *,
    ledger: UsageLedger,
    hold: BudgetHold | None,
    hold_transitioned: bool,
    hold_event_request_id: str,
    reason: str | None,
    projection_target: str | None,
    projection_id: str | None,
) -> None:
    from tollms.services.outbox.append import append_event

    append_event(
        db,
        aggregate="usage_ledger",
        aggregate_id=str(ledger.id),
        type="usage.recorded",
        payload=_usage_event_payload(ledger),
        request_id=ledger.request_id,
    )
    if hold is not None and hold.status in ("settled", "refunded") and (
        hold_transitioned or hold_event_request_id
    ):
        event_type = "hold.settled" if hold.status == "settled" else "hold.refunded"
        payload: dict[str, Any] = {
            "hold_id": str(hold.id),
            "scope_type": hold.scope_type,
            "scope_id": str(hold.scope_id),
            "amount_micros": hold.amount_micros,
            "status": hold.status,
            "request_id": hold_event_request_id,
            "tokens": hold.actual_tokens,
            "actual_cost_usd": (
                micros_to_usd_str(hold.actual_cost_micros)
                if hold.actual_cost_micros is not None else None
            ),
        }
        if hold.run_id is not None:
            payload["run_id"] = str(hold.run_id)
        if reason is not None:
            payload["reason"] = reason
        append_event(
            db,
            aggregate="hold",
            aggregate_id=str(hold.id),
            type=event_type,
            payload=payload,
            request_id=hold_event_request_id,
        )
    append_event(
        db,
        aggregate="usage_ledger",
        aggregate_id=str(ledger.id),
        type="ledger.persisted",
        payload={
            "target": projection_target or "usage_ledger",
            "request_id": ledger.request_id,
            "row_id": projection_id or str(ledger.id),
        },
        request_id=ledger.request_id,
    )


def _drop_unpublished_money_events(db: Session, request_id: str) -> None:
    """Superseding a zero-refund row must replace its unpublished money events."""
    rows = list(
        db.scalars(
            select(OutboxEvent).where(
                OutboxEvent.request_id == request_id,
                OutboxEvent.type.in_(("usage.recorded", "hold.refunded")),
                OutboxEvent.published_at.is_(None),
            )
        )
    )
    for row in rows:
        db.delete(row)
    if rows:
        db.flush()


def finalize(
    db: Session,
    *,
    request_id: str,
    hold_id: uuid.UUID | None = None,
    source: str | None = None,
    status: str = "success",
    user_id: uuid.UUID | None = None,
    organization_id: uuid.UUID | None = None,
    api_key_id: uuid.UUID | None = None,
    provider_id: uuid.UUID | None = None,
    model_id: uuid.UUID | None = None,
    conversation_id: uuid.UUID | None = None,
    message_id: uuid.UUID | None = None,
    agent_run_id: uuid.UUID | None = None,
    endpoint: str | None = None,
    prompt_tokens: Any = None,
    completion_tokens: Any = None,
    cache_read_tokens: Any = None,
    cache_write_tokens: Any = None,
    reasoning_tokens: Any = None,
    total_tokens: Any = None,
    input_cost: Any = None,
    output_cost: Any = None,
    total_cost: Any = None,
    cache_read_cost: Any = None,
    cache_write_cost: Any = None,
    reasoning_cost: Any = None,
    currency: str = "USD",
    usage_estimated: bool = False,
    pricing_version: str | None = None,
    latency_ms: float | None = None,
    request_started_at: datetime | None = None,
    request_completed_at: datetime | None = None,
    error_code: str | None = None,
    provider_label: str | None = None,
    model_label: str | None = None,
    is_streaming: bool = False,
    is_regeneration: bool = False,
    ip_address: str | None = None,
    user_agent: str | None = None,
    projection: str | None = None,
    request_fingerprint: str | None = None,
    event_request_id: str | None = None,
    allow_request_id_mismatch: bool = False,
    reason: str | None = None,
    is_refund: bool = False,
    now: datetime | None = None,
) -> FinalizeResult:
    request_id = _validate_request_id(request_id)
    event_request_id = _validate_event_request_id(event_request_id)
    moment = now or datetime.now(timezone.utc)
    try:
        return _finalize_impl(
            db,
            request_id=request_id,
            hold_id=hold_id,
            source=source,
            status=status,
            user_id=user_id,
            organization_id=organization_id,
            api_key_id=api_key_id,
            provider_id=provider_id,
            model_id=model_id,
            conversation_id=conversation_id,
            message_id=message_id,
            agent_run_id=agent_run_id,
            endpoint=endpoint,
            tokens=_normalize_tokens(
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cache_read_tokens=cache_read_tokens,
                cache_write_tokens=cache_write_tokens,
                reasoning_tokens=reasoning_tokens,
                total_tokens=total_tokens,
            ),
            input_cost=as_decimal(input_cost),
            output_cost=as_decimal(output_cost),
            total_cost=as_decimal(total_cost),
            cache_read_cost=as_decimal(cache_read_cost),
            cache_write_cost=as_decimal(cache_write_cost),
            reasoning_cost=as_decimal(reasoning_cost),
            currency=currency or "USD",
            usage_estimated=bool(usage_estimated),
            pricing_version=pricing_version,
            latency_ms=latency_ms,
            request_started_at=request_started_at,
            request_completed_at=request_completed_at or moment,
            error_code=error_code,
            provider_label=provider_label,
            model_label=model_label,
            is_streaming=bool(is_streaming),
            is_regeneration=bool(is_regeneration),
            ip_address=ip_address,
            user_agent=user_agent,
            projection=projection,
            request_fingerprint=request_fingerprint,
            event_request_id=event_request_id,
            allow_request_id_mismatch=allow_request_id_mismatch,
            reason=reason,
            is_refund=is_refund,
            now=moment,
        )
    except ApplicationException:
        try:
            db.rollback()
        except Exception:
            pass
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        raise ServiceUnavailableError(
            "accounting finalize unavailable", code=ErrorCode.DATABASE_ERROR
        ) from exc


def _finalize_impl(
    db: Session,
    *,
    request_id: str,
    hold_id: uuid.UUID | None,
    source: str | None,
    status: str,
    user_id: uuid.UUID | None,
    organization_id: uuid.UUID | None,
    api_key_id: uuid.UUID | None,
    provider_id: uuid.UUID | None,
    model_id: uuid.UUID | None,
    conversation_id: uuid.UUID | None,
    message_id: uuid.UUID | None,
    agent_run_id: uuid.UUID | None,
    endpoint: str | None,
    tokens: dict[str, int | None],
    input_cost: Decimal | None,
    output_cost: Decimal | None,
    total_cost: Decimal | None,
    cache_read_cost: Decimal | None,
    cache_write_cost: Decimal | None,
    reasoning_cost: Decimal | None,
    currency: str,
    usage_estimated: bool,
    pricing_version: str | None,
    latency_ms: float | None,
    request_started_at: datetime | None,
    request_completed_at: datetime,
    error_code: str | None,
    provider_label: str | None,
    model_label: str | None,
    is_streaming: bool,
    is_regeneration: bool,
    ip_address: str | None,
    user_agent: str | None,
    projection: str | None,
    request_fingerprint: str | None,
    event_request_id: str | None,
    allow_request_id_mismatch: bool,
    reason: str | None,
    is_refund: bool,
    now: datetime,
) -> FinalizeResult:
    _lock_advisory(
        db,
        f"finalize:{request_id}",
        f"hold:{hold_id}" if hold_id else None,
    )
    hold: BudgetHold | None = None
    if hold_id is not None:
        hold = db.scalar(
            select(BudgetHold).where(BudgetHold.id == hold_id).with_for_update()
        )
        if hold is None:
            raise NotFoundError(f"hold {hold_id} not found")
    else:
        hold = db.scalar(
            select(BudgetHold).where(BudgetHold.request_id == request_id).with_for_update()
        )

    ledger_request_id = request_id
    hold_event_rid = event_request_id or request_id
    if hold is not None:
        if hold.request_id and hold.request_id != request_id:
            if not allow_request_id_mismatch:
                raise ConflictError("request_id does not match the hold binding")
            ledger_request_id = hold.request_id
        if (
            request_fingerprint is not None
            and hold.request_fingerprint is not None
            and request_fingerprint != hold.request_fingerprint
        ):
            raise ConflictError("request_fingerprint does not match the hold")
        if request_fingerprint is not None and hold.request_fingerprint is None:
            hold.request_fingerprint = request_fingerprint
        source = source or hold.source or "unknown"
        user_id = user_id if user_id is not None else hold.user_id
        organization_id = organization_id if organization_id is not None else hold.organization_id
        api_key_id = api_key_id if api_key_id is not None else hold.api_key_id
        provider_id = provider_id if provider_id is not None else hold.provider_id
        model_id = model_id if model_id is not None else hold.model_id
        if hold.scope_type == "user" and user_id is None:
            user_id = hold.scope_id
        elif hold.scope_type == "org" and organization_id is None:
            organization_id = hold.scope_id
        elif hold.scope_type == "key" and api_key_id is None:
            if db.get(ApiKey, hold.scope_id) is not None:
                api_key_id = hold.scope_id
    else:
        source = source or "unknown"

    _lock_advisory(
        db,
        f"scope:key:{api_key_id}" if api_key_id else None,
        f"scope:user:{user_id}" if user_id else None,
        f"scope:org:{organization_id}" if organization_id else None,
    )

    existing = db.scalar(
        select(UsageLedger).where(UsageLedger.request_id == ledger_request_id).with_for_update()
    )
    normalized_status = _normalize_status(status)
    if is_refund:
        if hold is not None and hold.status == "settled":
            if existing is not None:
                return _result_from_ledger(existing, hold, deduped=True)
            return FinalizeResult(
                id=None, ledger_id=None, request_id=ledger_request_id,
                status="settled", deduped=True, hold_id=hold.id,
                hold_status="settled", source=source,
            )
        if hold is not None and hold.status == "expired":
            return FinalizeResult(
                id=existing.id if existing is not None else None,
                ledger_id=existing.id if existing is not None else None,
                request_id=ledger_request_id, status="expired", deduped=True,
                hold_id=hold.id, hold_status="expired", source=source,
            )
        if existing is not None:
            return _result_from_ledger(existing, hold, deduped=True)
        # Refund is a zero-usage finalize.
        normalized_status = "cancelled" if (reason in (None, "cancel", "duplicate")) else "failed"
        status = normalized_status
        tokens = _normalize_tokens(
            prompt_tokens=None, completion_tokens=None, cache_read_tokens=None,
            cache_write_tokens=None, reasoning_tokens=None, total_tokens=None,
        )
        input_cost = output_cost = total_cost = Decimal(0)
        cache_read_cost = cache_write_cost = reasoning_cost = None
        usage_estimated = False

    billable = _is_billable(normalized_status, tokens["total_tokens"], total_cost)
    superseded = False
    if existing is not None:
        if is_refund:
            return _result_from_ledger(existing, hold, deduped=True)
        incoming_sig = _incoming_signature(
            source=source, status=normalized_status, user_id=user_id,
            organization_id=organization_id, api_key_id=api_key_id,
            provider_id=provider_id, model_id=model_id,
            conversation_id=conversation_id, message_id=message_id,
            agent_run_id=agent_run_id, endpoint=endpoint,
            input_cost=input_cost, output_cost=output_cost,
            total_cost=total_cost, cache_read_cost=cache_read_cost,
            cache_write_cost=cache_write_cost, reasoning_cost=reasoning_cost,
            tokens=tokens, usage_estimated=usage_estimated,
            error_code=error_code, pricing_version=pricing_version,
        )
        if _existing_signature(existing) != incoming_sig:
            if _is_zero_refund_ledger(existing, hold) and billable:
                superseded = True
            else:
                raise ConflictError("conflicting finalize payload for request_id")
        else:
            if existing.total_cost is not None:
                existing_hold_status = hold.status if hold is not None else None
                return FinalizeResult(
                    id=existing.id, ledger_id=existing.id,
                    request_id=ledger_request_id, status=existing.status,
                    deduped=True, hold_id=hold.id if hold is not None else None,
                    hold_status=existing_hold_status,
                    cost_micros=usd_to_micros(existing.total_cost),
                    projection_id=None,
                    projection_target=None,
                    source=existing.source,
                )
            return _result_from_ledger(existing, hold, deduped=True)

    if superseded:
        assert existing is not None
        ledger = existing
        ledger.source = source
        ledger.status = normalized_status
        ledger.user_id = user_id
        ledger.organization_id = organization_id
        ledger.api_key_id = api_key_id
        ledger.provider_id = provider_id
        ledger.model_id = model_id
        ledger.conversation_id = conversation_id
        ledger.message_id = message_id
        ledger.agent_run_id = agent_run_id
        ledger.endpoint = endpoint
        for name, value in tokens.items():
            setattr(ledger, name, value)
        ledger.input_cost, ledger.output_cost = input_cost, output_cost
        ledger.total_cost = total_cost
        ledger.cache_read_cost, ledger.cache_write_cost, ledger.reasoning_cost = (
            cache_read_cost, cache_write_cost, reasoning_cost
        )
        ledger.currency = currency
        ledger.usage_estimated = usage_estimated
        ledger.pricing_version = pricing_version
        ledger.latency_ms = latency_ms
        ledger.request_started_at = request_started_at
        ledger.request_completed_at = request_completed_at
        ledger.error_code = error_code
        ledger.provider_label = provider_label or ledger.provider_label
        ledger.model_label = model_label or ledger.model_label
        ledger.is_streaming = is_streaming
        ledger.is_regeneration = is_regeneration
        ledger.ip_address = ip_address or ledger.ip_address
        ledger.user_agent = user_agent or ledger.user_agent
        _drop_unpublished_money_events(db, ledger.request_id)
        hold_event_rid = event_request_id or ledger_request_id
    else:
        ledger = UsageLedger(
            request_id=ledger_request_id,
            source=source,
            status=normalized_status,
            user_id=user_id,
            organization_id=organization_id,
            api_key_id=api_key_id,
            provider_id=provider_id,
            model_id=model_id,
            conversation_id=conversation_id,
            message_id=message_id,
            agent_run_id=agent_run_id,
            endpoint=endpoint,
            prompt_tokens=tokens["prompt_tokens"],
            completion_tokens=tokens["completion_tokens"],
            cache_read_tokens=tokens["cache_read_tokens"],
            cache_write_tokens=tokens["cache_write_tokens"],
            reasoning_tokens=tokens["reasoning_tokens"],
            total_tokens=tokens["total_tokens"],
            input_cost=input_cost,
            output_cost=output_cost,
            total_cost=total_cost,
            cache_read_cost=cache_read_cost,
            cache_write_cost=cache_write_cost,
            reasoning_cost=reasoning_cost,
            currency=currency,
            usage_estimated=usage_estimated,
            pricing_version=pricing_version,
            latency_ms=latency_ms,
            request_started_at=request_started_at,
            request_completed_at=request_completed_at,
            error_code=error_code,
            hold_id=hold.id if hold is not None else None,
            provider_label=provider_label,
            model_label=model_label,
            is_streaming=is_streaming,
            is_regeneration=is_regeneration,
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.add(ledger)

    hold_transitioned = False
    if hold is not None:
        target = "settled" if billable else "refunded"
        if hold.status == "held":
            hold.status = target
            hold_transitioned = True
        elif hold.status == "refunded" and billable:
            hold.status = "settled"
            hold_transitioned = True
        elif hold.status == "settled":
            hold_transitioned = False
        elif hold.status == "expired":
            hold_transitioned = False
        if hold_transitioned or hold.status == "settled":
            actual_tokens = tokens["total_tokens"]
            hold.actual_tokens = actual_tokens if actual_tokens is not None else (
                (tokens["prompt_tokens"] or 0) + (tokens["completion_tokens"] or 0)
                if (tokens["prompt_tokens"] is not None or tokens["completion_tokens"] is not None)
                else None
            )
            hold.actual_cost_micros = (
                usd_to_micros(total_cost) if total_cost is not None else None
            )
            hold.terminal_reason = reason or error_code or target
            if not superseded:
                ledger.hold_id = hold.id
    try:
        db.flush()
        projection_target, projection_id = write_projection(
            db, ledger, target=projection
        )
        _stage_outbox(
            db,
            ledger=ledger,
            hold=hold,
            hold_transitioned=hold_transitioned if not superseded else True,
            hold_event_request_id=hold_event_rid,
            reason=reason,
            projection_target=projection_target,
            projection_id=projection_id,
        )
        db.commit()
        db.refresh(ledger)
    except IntegrityError as exc:
        db.rollback()
        # Concurrent finalize inserted the same request_id first: replay check.
        existing = db.scalar(
            select(UsageLedger).where(UsageLedger.request_id == ledger_request_id)
        )
        if existing is None:
            raise ServiceUnavailableError(
                "accounting finalize conflict", code=ErrorCode.DATABASE_ERROR
            ) from exc
        return _result_from_ledger(existing, hold, deduped=True)

    _invalidate_derived_cache(api_key_id=api_key_id, organization_id=organization_id)
    logger.info(
        "accounting.finalize request_id=%s ledger=%s status=%s hold=%s cost=%s",
        ledger_request_id, ledger.id, ledger.status,
        hold.status if hold is not None else None, decimal_str(ledger.total_cost),
    )
    return FinalizeResult(
        id=ledger.id,
        ledger_id=ledger.id,
        request_id=ledger.request_id,
        status=ledger.status,
        deduped=bool(superseded),
        hold_id=hold.id if hold is not None else None,
        hold_status=hold.status if hold is not None else None,
        cost_micros=usd_to_micros(ledger.total_cost) if ledger.total_cost is not None else None,
        projection_id=projection_id,
        projection_target=projection_target,
        source=ledger.source,
    )


def _result_from_ledger(
    ledger: UsageLedger, hold: BudgetHold | None, *, deduped: bool
) -> FinalizeResult:
    return FinalizeResult(
        id=ledger.id,
        ledger_id=ledger.id,
        request_id=ledger.request_id,
        status=ledger.status,
        deduped=deduped,
        hold_id=hold.id if hold is not None else ledger.hold_id,
        hold_status=hold.status if hold is not None else None,
        cost_micros=usd_to_micros(ledger.total_cost) if ledger.total_cost is not None else None,
        projection_id=None,
        projection_target=None,
        source=ledger.source,
    )


def refund(
    db: Session,
    *,
    request_id: str,
    hold_id: uuid.UUID | None = None,
    reason: str = "cancel",
    source: str | None = None,
    projection: str | None = None,
    request_fingerprint: str | None = None,
    event_request_id: str | None = None,
    allow_request_id_mismatch: bool = False,
    user_id: uuid.UUID | None = None,
    organization_id: uuid.UUID | None = None,
    api_key_id: uuid.UUID | None = None,
    provider_id: uuid.UUID | None = None,
    model_id: uuid.UUID | None = None,
    conversation_id: uuid.UUID | None = None,
    message_id: uuid.UUID | None = None,
    agent_run_id: uuid.UUID | None = None,
    endpoint: str | None = None,
    provider_label: str | None = None,
    model_label: str | None = None,
    latency_ms: float | None = None,
    error_code: str | None = None,
    is_streaming: bool = False,
    is_regeneration: bool = False,
    ip_address: str | None = None,
    user_agent: str | None = None,
    request_started_at: datetime | None = None,
    request_completed_at: datetime | None = None,
    only_if_fully: bool = True,
) -> FinalizeResult:
    """Idempotent zero-usage finalize alias (never touches a settled hold).

    When a refund precedes a later billable finalize, the later finalize
    supersedes this zero row without double billing. Projection metadata
    (streaming/regeneration/client/request timing) is preserved on the
    zero-usage ledger row and its compatibility projection row.
    """
    del only_if_fully
    request_id = _validate_request_id(request_id)
    return finalize(
        db,
        request_id=request_id,
        hold_id=hold_id,
        source=source,
        status="cancelled",
        user_id=user_id,
        organization_id=organization_id,
        api_key_id=api_key_id,
        provider_id=provider_id,
        model_id=model_id,
        conversation_id=conversation_id,
        message_id=message_id,
        agent_run_id=agent_run_id,
        endpoint=endpoint,
        total_cost=Decimal(0),
        input_cost=Decimal(0),
        output_cost=Decimal(0),
        usage_estimated=False,
        latency_ms=latency_ms,
        request_started_at=request_started_at,
        request_completed_at=request_completed_at,
        error_code=error_code,
        provider_label=provider_label,
        model_label=model_label,
        is_streaming=bool(is_streaming),
        is_regeneration=bool(is_regeneration),
        ip_address=ip_address,
        user_agent=user_agent,
        projection=projection,
        request_fingerprint=request_fingerprint,
        event_request_id=event_request_id,
        allow_request_id_mismatch=allow_request_id_mismatch,
        reason=reason,
        is_refund=True,
    )


# ---------------------------------------------------------------------------
# Snapshot / expire
# ---------------------------------------------------------------------------


def snapshot(
    db: Session,
    *,
    scope_type: str,
    scope_id: uuid.UUID,
    since: datetime | None = None,
    until: datetime | None = None,
    include_holds: bool = True,
    now: datetime | None = None,
) -> SnapshotResult:
    try:
        return _snapshot_impl(
            db,
            scope_type=scope_type,
            scope_id=scope_id,
            since=since,
            until=until,
            include_holds=include_holds,
        )
    except ApplicationException:
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        raise ServiceUnavailableError(
            "accounting snapshot unavailable", code=ErrorCode.DATABASE_ERROR
        ) from exc


def _snapshot_impl(
    db: Session,
    *,
    scope_type: str,
    scope_id: uuid.UUID,
    since: datetime | None = None,
    until: datetime | None = None,
    include_holds: bool = True,
) -> SnapshotResult:
    normalized = "org" if scope_type == "organization" else scope_type
    if normalized not in ("user", "org", "key", "agent", "provider", "model"):
        raise ValidationError(f"unknown scope_type: {scope_type!r}")
    conds = [_scope_filter(normalized, scope_id), *_window_bounds(since, until)]
    row = db.execute(
        select(
            func.coalesce(func.sum(UsageLedger.total_cost), 0),
            func.count(UsageLedger.id),
            func.coalesce(func.sum(UsageLedger.prompt_tokens), 0),
            func.coalesce(func.sum(UsageLedger.completion_tokens), 0),
            func.coalesce(func.sum(UsageLedger.total_tokens), 0),
            func.coalesce(func.sum(UsageLedger.cache_read_tokens), 0),
            func.coalesce(func.sum(UsageLedger.cache_write_tokens), 0),
            func.coalesce(func.sum(UsageLedger.reasoning_tokens), 0),
        ).where(*conds)
    ).one()
    ledger_micros = usd_to_micros(Decimal(str(row[0] or 0)))
    holds_micros = (
        open_holds_micros(
            db, scope_type=normalized, scope_id=scope_id, since=since, until=until
        )
        if include_holds else 0
    )
    total = ledger_micros + holds_micros
    return SnapshotResult(
        scope_type=normalized,
        scope_id=scope_id,
        spent_micros=total,
        spent_usd=micros_to_usd_str(total),
        ledger_micros=ledger_micros,
        open_holds_micros=holds_micros,
        since=since,
        until=until,
        include_holds=include_holds,
        request_count=int(row[1] or 0),
        prompt_tokens=int(row[2] or 0),
        completion_tokens=int(row[3] or 0),
        total_tokens=int(row[4] or 0),
        cache_read_tokens=int(row[5] or 0),
        cache_write_tokens=int(row[6] or 0),
        reasoning_tokens=int(row[7] or 0),
    )


def expire(db: Session, *, now: datetime | None = None) -> ExpireResult:
    moment = now or datetime.now(timezone.utc)
    stale = list(
        db.scalars(
            select(BudgetHold)
            .where(BudgetHold.status == "held", BudgetHold.expires_at < moment)
            .with_for_update(skip_locked=True)
        )
    )
    count = 0
    for hold in stale:
        if hold.status == "held":
            hold.status = "expired"
            hold.terminal_reason = "expired"
            count += 1
    if count:
        db.commit()
        logger.info("accounting.expire closed %d stale holds", count)
    return ExpireResult(expired=count)


__all__ = [
    "reserve",
    "finalize",
    "refund",
    "snapshot",
    "expire",
    "ledger_spent_micros",
    "open_holds_micros",
    "request_payload_fingerprint",
    "usd_to_micros",
    "micros_to_usd_str",
]
