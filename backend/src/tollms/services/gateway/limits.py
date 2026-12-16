"""Per-key limits engine for the public gateway: rate windows + hard budgets.

Everything the public API needs to enforce a virtual key's policy lives here.
Windows are fixed, epoch-aligned baskets in Valkey with atomic counters:

    tollma:apilim:{key_id}:rpm:{epoch_minute}
    tollma:apilim:{key_id}:rph:{epoch_hour}
    tollma:apilim:{key_id}:rpd:{epoch_day}
    tollma:apilim:{key_id}:tpm:{epoch_minute}      (token units)
    tollma:apilim:{key_id}:tpd:{epoch_day}         (token units)
    tollma:apilim:{key_id}:model:{provider}:{model}:rpm|tpm:{bucket}
    tollma:apilim:{key_id}:spend:{period}          (micro-USD lifetime/period)
    tollma:apilim:{key_id}:spend:d:{YYYY-MM-DD}    (micro-USD daily)
    tollma:apilim:{key_id}:spend:m:{YYYY-MM}       (micro-USD monthly)
    tollma:apilim:{key_id}:model:{provider}:{model}:spend:{period}

Money counters store integer micro-USD (1e-6) so ``INCRBY`` stays atomic and
every arithmetic step remains Decimal-exact. ``budget_reset_days`` folds the
period index (``epoch_seconds // (days * 86400)``) into the spend key, so the
lifetime counter resets automatically every N days; without it the counter has
no expiry. Daily/monthly spend keys are date-based and reset naturally (UTC).

Reservations: ``check_request`` INCRs token and cost counters by the estimate;
``record_usage`` replaces the estimate with the actual values via an INCRBY
delta (clamped at zero), so a request that ends cheaper refunds the difference.
Each request carries its own reservation key scoped to
``(key, provider, model, request_id)`` so concurrent in-flight requests for the
same scope reconcile independently; callers that pass no ``request_id`` fall
back to the legacy ``(key, provider, model)`` slot (backward compatible).

Post-call budget enforcement: ``record_usage`` reconciliation can only move
counters, never deny — but when actuals land over any configured cap (estimate
was under, actuals pushed over, or concurrent reservations combined over), the
key is flagged ``tollma:apilim:{key_id}:overbudget`` (Valkey-only, TTL to the
next UTC daily reset) and an audit line is logged (key id + reason, never
secrets). ``check_request`` denies with HTTP 403 while the flag is set, before
issuing any new reservation.

Fail-open / fail-closed policy (deliberate):
* A Valkey outage must never block all public API traffic, so rate windows — and
  budgets whose spend counter cannot be read — fail open (logged at WARNING).
* Budgets are hard while a spend counter is readable: the check reserves and
  verifies atomically, denies with HTTP 403 the moment ``spend + estimate`` would
  exceed the cap, and rolls its own reservation back. Spend can therefore never
  run over the cap, not even by one micro-dollar. When the counter is unreadable
  there is nothing to enforce against, so the request is allowed.
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import ROUND_CEILING, Decimal
from typing import Any

from tollms.services.api_keys.keys import KeyContext
from tollms.services.cache import keys as cache_keys
from tollms.services.cache.manager import call_sync, get_manager
from tollms.services.observability.events import emit, incr_counter

logger = logging.getLogger(__name__)

__all__ = ["LimitsDecision", "check_request", "current_spend", "record_usage"]

_bridge_checked = False  # process-wide marker: set after the first bridge call (informational; nothing gates on it)

_SECTION = "apilim"
_MICROS_PER_USD = Decimal(1_000_000)
_MICRO_USD = Decimal("0.000001")
_WINDOW_SECONDS = {"rpm": 60, "rph": 3600, "rpd": 86400, "tpm": 60, "tpd": 86400}
_DAILY_TTL = 2 * 86400
_MONTHLY_TTL = 40 * 86400
_RESERVATION_TTL = 3600


@dataclass
class LimitsDecision:
    """Outcome of one limit check. `reason` names the first dimension that blocked."""

    allowed: bool
    reason: str | None = None
    retry_after: int | None = None
    status_code: int = 429


# --- clock / key helpers ----------------------------------------------------


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _period_index(days: int | None, now: datetime | None = None) -> str:
    """Budget period bucket: reset every `days`; "all" = never resets."""
    if days is None or days <= 0:
        return "all"
    epoch = int((now or _now()).timestamp())
    return str(epoch // (int(days) * 86400))


def _period_ttl(days: int | None) -> int | None:
    return int(days) * 86400 if days and days > 0 else None


def _bucket(epoch: int, window: int) -> int:
    return epoch // window


def _window_key(key_id: uuid.UUID, dimension: str, epoch: int, window: int, scope: str | None = None) -> str:
    prefix = f"{scope}:" if scope else ""
    return cache_keys._key(_SECTION, f"{key_id}:{prefix}{dimension}:{_bucket(epoch, window)}")  # noqa: SLF001


def _model_scope(provider_id: Any, model_id: Any) -> str:
    return f"model:{provider_id}:{model_id}"


def _spend_key(ctx: KeyContext, now: datetime) -> str:
    period = _period_index(ctx.policy.budget_reset_days, now)
    return cache_keys._key(_SECTION, f"{ctx.key_id}:spend:{period}")  # noqa: SLF001


def _daily_spend_key(ctx: KeyContext, now: datetime) -> str:
    return cache_keys._key(_SECTION, f"{ctx.key_id}:spend:d:{now.date().isoformat()}")  # noqa: SLF001


def _monthly_spend_key(ctx: KeyContext, now: datetime) -> str:
    return cache_keys._key(_SECTION, f"{ctx.key_id}:spend:m:{now.strftime('%Y-%m')}")  # noqa: SLF001


def _model_spend_key(ctx: KeyContext, provider_id: Any, model_id: Any, now: datetime) -> str:
    period = _period_index(ctx.policy.budget_reset_days, now)
    return cache_keys._key(  # noqa: SLF001
        _SECTION, f"{ctx.key_id}:{_model_scope(provider_id, model_id)}:spend:{period}"
    )


def _org_spend_key(org_id: uuid.UUID) -> str:

    return cache_keys._key(_SECTION, f"{org_id}:org-spend")  # noqa: SLF001


def _reservation_key(
    ctx: KeyContext, provider_id: Any, model_id: Any, request_id: str | None = None
) -> str:
    """Per-request reservation slot; ``request_id=None`` keeps the legacy key."""
    if request_id:
        return cache_keys._key(_SECTION, f"{ctx.key_id}:reserve:{provider_id}:{model_id}:{request_id}")  # noqa: SLF001
    return cache_keys._key(_SECTION, f"{ctx.key_id}:reserve:{provider_id}:{model_id}")  # noqa: SLF001


def _overbudget_key(ctx: KeyContext) -> str:
    """Post-call budget trip flag for one key (Valkey-only, no migration)."""
    return cache_keys._key(_SECTION, f"{ctx.key_id}:overbudget")  # noqa: SLF001


def _retry_after(epoch: int, window: int) -> int:
    return max(1, window - epoch % window)


def _seconds_until_utc_day_end(now: datetime) -> int:
    tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return max(1, int((tomorrow - now).total_seconds()))


def _seconds_until_utc_month_end(now: datetime) -> int:
    if now.month == 12:
        first = now.replace(year=now.year + 1, month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
    else:
        first = now.replace(month=now.month + 1, day=1, hour=0, minute=0, second=0, microsecond=0)
    return max(1, int((first - now).total_seconds()))


def _as_uuid(value: Any) -> uuid.UUID | None:
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (AttributeError, TypeError, ValueError):
        return None


def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _to_micros(amount: Decimal | float | int | str | None) -> int:
    """USD -> integer micro-USD, rounded up so an estimate never under-reserves."""
    if amount is None:
        return 0
    try:
        value = Decimal(str(amount)) * _MICROS_PER_USD
    except Exception:
        logger.warning("limits: unparsable money amount %r; treating as 0", amount)
        return 0
    return max(0, int(value.to_integral_value(rounding=ROUND_CEILING)))


# --- cache primitives (never raise; None = cache unavailable) ---------------


async def _client_incr(key: str, amount: int, ttl: int | None) -> Any:
    client = await get_manager().resolved_client()
    if client is None:
        return None
    pipe = client.pipeline(transaction=True)
    pipe.incrby(key, amount)
    if ttl is not None:
        pipe.expire(key, ttl, nx=True)
    values = await pipe.execute()
    return int(values[0])


def _cache_call(factory: Any, default: Any = None) -> Any:
    """Run a cache coroutine through the sync bridge (single attempt, no sleep).

    The request path must never block the event-loop thread on retry sleeps:
    one bounded bridge call, then the caller's fail-open/fail-closed default.
    An empty result is a genuine cache miss/failure. Polarity is unchanged —
    every caller treats ``None`` exactly as before.
    """
    global _bridge_checked
    try:
        value = call_sync(factory(), default=None)
    except Exception:
        logger.warning("limits: cache call failed", exc_info=True)
        value = None
    if value is not None:
        _bridge_checked = True
        return value
    _bridge_checked = True
    return default


def _incr_counter(key: str, amount: int, ttl: int | None = None) -> int | None:
    """INCRBY + EXPIRE for one window key. Returns the new value, None on failure."""
    value = _cache_call(lambda: _client_incr(key, amount, ttl))
    if value is None:
        logger.warning("limits: counter increment unavailable: %s", key)
        return None
    return int(value)


async def _client_get(key: str) -> Any:
    client = await get_manager().resolved_client()
    if client is None:
        return None
    return await client.get(key)


def _read_counter(key: str) -> int | None:
    raw = _cache_call(lambda: _client_get(key))
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        logger.warning("limits: unparsable counter %r at %s; treating as unknown", raw, key)
        return None


async def _client_set_zero(key: str) -> Any:
    client = await get_manager().resolved_client()
    if client is None:
        return None
    return await client.set(key, 0, keepttl=True)


def _set_counter_zero(key: str) -> None:
    _cache_call(lambda: _client_set_zero(key))


# --- batched fast path (one bridge round-trip per op set) --------------------
# The request path previously crossed the sync bridge once per counter (8-12
# sequential Valkey round-trips per chat setup, each blocking the event-loop
# thread inside manager.call_sync). These helpers pack one op set into a
# single pipeline executed through a single bridge call. Anything unavailable
# (``None``) falls back to the legacy per-key helpers below, which stay the
# reference implementation — and the degraded path — unchanged.


async def _client_incr_many(items: list[tuple[str, int, int | None]]) -> list[int] | None:
    """One MULTI/EXEC round-trip for many INCRBY (+EXPIRE nx). None = no client."""
    client = await get_manager().resolved_client()
    if client is None:
        return None
    pipe = client.pipeline(transaction=True)
    for key, amount, ttl in items:
        pipe.incrby(key, amount)
        if ttl is not None:
            pipe.expire(key, ttl, nx=True)
    results = await pipe.execute()
    out: list[int] = []
    idx = 0
    for _, _, ttl in items:
        out.append(int(results[idx]))
        idx += 1 + (1 if ttl is not None else 0)
    return out


def _incr_many(items: list[tuple[str, int, int | None]]) -> list[int | None] | None:
    """Batched counter increments; None = cache unavailable (fail open)."""
    if not items:
        return []
    values = _cache_call(lambda: _client_incr_many(items))
    if values is None:
        logger.warning(
            "limits: batched counter increment unavailable (%d keys); failing open", len(items)
        )
        return None
    return list(values)


def _rollback_many(items: list[tuple[str, int]]) -> None:
    """Undo a batch reservation in one round-trip; per-key fallback on failure."""
    if not items:
        return
    values = _incr_many([(key, -amount, None) for key, amount in items])
    if values is None:
        for key, amount in items:
            try:
                _incr_counter(key, -amount)
            except Exception:
                logger.warning("limits: rollback failed for %s", key, exc_info=True)


async def _client_mget_raw(keys: list[str]) -> Any:
    """Raw MGET for INCRBY counters (no payload decoding). None = no client."""
    client = await get_manager().resolved_client()
    if client is None:
        return None
    return await client.mget(keys)


def _read_many(keys: list[str]) -> list[int | None] | None:
    """One MGET round-trip for raw counters. None = transport unavailable."""
    if not keys:
        return []
    raw = _cache_call(lambda: _client_mget_raw(keys))
    if raw is None:
        return None
    out: list[int | None] = []
    for key, value in zip(keys, raw):
        if value is None:
            out.append(None)  # missing key, same as _read_counter
            continue
        try:
            out.append(int(value))
        except (TypeError, ValueError):
            logger.warning("limits: unparsable counter %r at %s; treating as unknown", value, key)
            out.append(None)
    return out


async def _client_set_many_zero(keys: list[str]) -> Any:
    """One round-trip to clamp several over-refunded counters to zero."""
    client = await get_manager().resolved_client()
    if client is None:
        return None
    pipe = client.pipeline(transaction=True)
    for key in keys:
        pipe.set(key, 0, keepttl=True)
    return await pipe.execute()


def _set_many_zero(keys: list[str]) -> None:
    if not keys:
        return
    if _cache_call(lambda: _client_set_many_zero(keys)) is None:
        for key in keys:
            _set_counter_zero(key)


class _Applied:
    """Increments issued during one check; rolled back if any dimension denies."""

    def __init__(self) -> None:
        self._items: list[tuple[str, int]] = []

    def incr(self, key: str, amount: int, ttl: int | None = None) -> int | None:
        if amount == 0:
            return _read_counter(key)
        value = _incr_counter(key, amount, ttl)
        if value is not None:
            self._items.append((key, amount))
        return value

    def add(self, key: str, amount: int) -> None:
        self._items.append((key, amount))

    def rollback(self) -> None:
        while self._items:
            key, amount = self._items.pop()
            try:
                _incr_counter(key, -amount)
            except Exception:
                logger.warning("limits: rollback failed for %s", key, exc_info=True)


# --- window checks ----------------------------------------------------------


def _check_window(
    applied: _Applied,
    key: str,
    limit: int | None,
    amount: int,
    window: int,
    reason: str,
    epoch: int,
) -> LimitsDecision | None:
    """None = allowed; a decision = denied."""
    if limit is None:
        return None
    if limit <= 0:
        return LimitsDecision(allowed=False, reason=reason, retry_after=_retry_after(epoch, window))
    if amount == 0:
        return None  # nothing to add; an existing counter can only be at the limit already
    value = applied.incr(key, amount, ttl=window)
    if value is None:
        logger.warning("limits: %s counter unavailable; failing open", reason)
        return None
    if value > limit:
        return LimitsDecision(allowed=False, reason=reason, retry_after=_retry_after(epoch, window))
    return None


def _reserve_money(applied: _Applied, key: str, amount: int, limit: int) -> bool | None:
    """True = within budget (and reserved), False = over, None = unreadable/fail open."""
    if amount <= 0:
        current = _read_counter(key)
        if current is None:
            logger.warning("limits: spend counter %s unreadable; failing open", key)
            return None
        return current <= limit
    new_value = _incr_counter(key, amount)
    if new_value is not None:
        if new_value > limit:
            _incr_counter(key, -amount)  # give back our own reservation
            return False
        applied.add(key, amount)
        return True
    current = _read_counter(key)
    if current is None:
        logger.warning("limits: spend counter %s unreadable; failing open", key)
        return None
    return current + amount <= limit


def _check_money(
    applied: _Applied,
    key: str,
    limit: Decimal | None,
    amount: int,
    reason: str,
    retry_after: int | None,
) -> LimitsDecision | None:
    """Reserve money against one cap. None = allowed, a 403 decision = over cap."""
    if limit is None:
        return None
    allowed = _reserve_money(applied, key, amount, _to_micros(limit))
    if allowed is False:
        return LimitsDecision(allowed=False, reason=reason, retry_after=retry_after, status_code=403)
    return None


@dataclass
class _Spec:
    """One ordered limit dimension: window (rate) or money (budget) reserve."""

    kind: str  # "window" | "money"
    reason: str
    key: str
    limit: Any  # int | Decimal | None
    amount: int  # window add / cost micros
    window: int | None  # rate window seconds (windows only)
    retry_after: int | None  # money caps only; windows derive it from epoch


def _build_specs(
    ctx: KeyContext,
    now: datetime,
    provider_id: Any,
    model_id: Any,
    provider: uuid.UUID | None,
    model: uuid.UUID | None,
    tokens: int,
    cost_micros: int,
    org_max_spend_usd: Decimal | None = None,
    include_money: bool = True,
) -> tuple[list[_Spec], int]:
    """Ordered spec list mirroring the legacy `_evaluate_sequential` dimensions."""
    policy = ctx.policy
    epoch = int(now.timestamp())
    specs: list[_Spec] = []
    for reason in ("rpm", "rph", "rpd"):
        window = _WINDOW_SECONDS[reason]
        key = _window_key(ctx.key_id, reason, epoch, window)
        specs.append(_Spec("window", reason, key, getattr(policy, reason), 1, window, None))
    for reason in ("tpm", "tpd"):
        window = _WINDOW_SECONDS[reason]
        key = _window_key(ctx.key_id, reason, epoch, window)
        specs.append(_Spec("window", reason, key, getattr(policy, reason), tokens, window, None))
    override = None
    if provider is not None or model is not None:
        override = ctx.model_override(provider, model)  # type: ignore[arg-type]
    if override is not None:
        scope = _model_scope(provider_id, model_id)
        for reason, amount in (("model_rpm", 1), ("model_tpm", tokens)):
            base = reason.removeprefix("model_")
            window = _WINDOW_SECONDS[base]
            key = _window_key(ctx.key_id, base, epoch, window, scope=scope)
            specs.append(
                _Spec("window", reason, key, getattr(override, base), amount, window, None)
            )
    if not include_money:
        return specs, epoch
    specs.append(
        _Spec(
            "money", "daily_spend", _daily_spend_key(ctx, now), policy.daily_spend_limit,
            cost_micros, None, _seconds_until_utc_day_end(now),
        )
    )
    specs.append(
        _Spec(
            "money", "monthly_spend", _monthly_spend_key(ctx, now), policy.monthly_spend_limit,
            cost_micros, None, _seconds_until_utc_month_end(now),
        )
    )
    specs.append(
        _Spec("money", "budget", _spend_key(ctx, now), policy.max_budget_usd, cost_micros, None, None)
    )
    if override is not None and override.max_budget is not None:
        specs.append(
            _Spec(
                "money", "model_budget", _model_spend_key(ctx, provider_id, model_id, now),
                override.max_budget, cost_micros, None, None,
            )
        )
    elif ctx.org_id is not None:
        specs.append(
            _Spec(
                "money", "org_budget", _org_spend_key(ctx.org_id),
                org_max_spend_usd, cost_micros, None, None,
            )
        )
    return specs, epoch


def _window_denial(spec: _Spec, epoch: int) -> LimitsDecision:
    return LimitsDecision(
        allowed=False, reason=spec.reason, retry_after=_retry_after(epoch, spec.window or 60)
    )


def _money_denial(spec: _Spec) -> LimitsDecision:
    return LimitsDecision(
        allowed=False, reason=spec.reason, retry_after=spec.retry_after, status_code=403
    )


def _evaluate_fast(specs: list[_Spec], epoch: int) -> tuple[bool, LimitsDecision | None]:
    """Batched evaluation: one INCR pipeline (+ one MGET for zero-cost spends).

    Returns ``(handled, decision)``. ``handled=False`` means the batch bridge
    call found no cache — nothing was reserved — and the caller must run the
    legacy sequential path. Comparisons, reasons, retry timings, and the
    fail-open polarity mirror `_check_window` / `_reserve_money` exactly.
    """
    wanted = [spec for spec in specs if spec.limit is not None and spec.limit > 0 and spec.amount > 0]
    values = _incr_many(
        [(spec.key, spec.amount, spec.window if spec.kind == "window" else None) for spec in wanted]
    )
    if values is None:
        return False, None
    by_key = {spec.key: value for spec, value in zip(wanted, values)}
    zero_money = [
        spec
        for spec in specs
        if spec.kind == "money" and spec.limit is not None and spec.limit > 0 and spec.amount <= 0
    ]
    zero_vals = _read_many([spec.key for spec in zero_money]) if zero_money else []
    if zero_vals is None:
        logger.warning("limits: spend pre-read unavailable; failing open")
        zero_vals = [None] * len(zero_money)
    by_zero = {spec.key: value for spec, value in zip(zero_money, zero_vals)}
    applied = [(spec.key, spec.amount) for spec in wanted]
    try:
        for spec in specs:
            if spec.limit is None:
                continue
            if spec.limit <= 0:
                # Denies before any cache touch, same as the legacy order.
                _rollback_many(applied)
                return True, (
                    _window_denial(spec, epoch) if spec.kind == "window" else _money_denial(spec)
                )
            if spec.kind == "window":
                if spec.amount == 0:
                    continue  # nothing to add; mirrors _check_window
                value = by_key.get(spec.key)
                if value is None:
                    logger.warning("limits: %s counter unavailable; failing open", spec.reason)
                    continue
                if value > spec.limit:
                    _rollback_many(applied)
                    return True, _window_denial(spec, epoch)
            else:
                micros = _to_micros(spec.limit)
                if spec.amount <= 0:
                    current = by_zero.get(spec.key)
                    if current is None:
                        logger.warning(
                            "limits: spend counter %s unreadable; failing open", spec.key
                        )
                        continue
                    if current > micros:
                        _rollback_many(applied)
                        return True, _money_denial(spec)
                    continue
                value = by_key.get(spec.key)
                if value is None:
                    logger.warning(
                        "limits: spend counter %s unreadable; failing open", spec.key
                    )
                    continue
                if value > micros:
                    _rollback_many(applied)
                    return True, _money_denial(spec)
    except Exception:
        _rollback_many(applied)
        raise
    return True, None


def _evaluate(
    ctx: KeyContext,
    now: datetime,
    provider_id: Any,
    model_id: Any,
    provider: uuid.UUID | None,
    model: uuid.UUID | None,
    tokens: int,
    cost_micros: int,
    applied: _Applied,
    org_max_spend_usd: Decimal | None = None,
    include_money: bool = True,
) -> LimitsDecision | None:
    """Run every dimension in order; return the first denial or None when allowed."""
    specs, epoch = _build_specs(
        ctx, now, provider_id, model_id, provider, model, tokens, cost_micros,
        org_max_spend_usd=org_max_spend_usd, include_money=include_money,
    )
    handled, decision = _evaluate_fast(specs, epoch)
    if handled:
        return decision
    return _evaluate_sequential(
        ctx, now, provider_id, model_id, provider, model, tokens, cost_micros, applied,
        org_max_spend_usd=org_max_spend_usd, include_money=include_money,
    )


def _evaluate_sequential(
    ctx: KeyContext,
    now: datetime,
    provider_id: Any,
    model_id: Any,
    provider: uuid.UUID | None,
    model: uuid.UUID | None,
    tokens: int,
    cost_micros: int,
    applied: _Applied,
    org_max_spend_usd: Decimal | None = None,
    include_money: bool = True,
) -> LimitsDecision | None:
    """Run every dimension in order; return the first denial or None when allowed."""
    policy = ctx.policy
    epoch = int(now.timestamp())

    for reason in ("rpm", "rph", "rpd"):
        window = _WINDOW_SECONDS[reason]
        key = _window_key(ctx.key_id, reason, epoch, window)
        denied = _check_window(applied, key, getattr(policy, reason), 1, window, reason, epoch)
        if denied is not None:
            return denied
    for reason in ("tpm", "tpd"):
        window = _WINDOW_SECONDS[reason]
        key = _window_key(ctx.key_id, reason, epoch, window)
        denied = _check_window(applied, key, getattr(policy, reason), tokens, window, reason, epoch)
        if denied is not None:
            return denied

    override = None
    if provider is not None or model is not None:
        override = ctx.model_override(provider, model)  # type: ignore[arg-type]
    if override is not None:
        scope = _model_scope(provider_id, model_id)
        for reason, amount in (("model_rpm", 1), ("model_tpm", tokens)):
            window = _WINDOW_SECONDS[reason.removeprefix("model_")]
            key = _window_key(ctx.key_id, reason.removeprefix("model_"), epoch, window, scope=scope)
            denied = _check_window(applied, key, getattr(override, reason.removeprefix("model_")), amount, window, reason, epoch)
            if denied is not None:
                return denied

    if not include_money:
        return None
    daily = _check_money(
        applied,
        _daily_spend_key(ctx, now),
        policy.daily_spend_limit,
        cost_micros,
        "daily_spend",
        _seconds_until_utc_day_end(now),
    )
    if daily is not None:
        return daily
    monthly = _check_money(
        applied,
        _monthly_spend_key(ctx, now),
        policy.monthly_spend_limit,
        cost_micros,
        "monthly_spend",
        _seconds_until_utc_month_end(now),
    )
    if monthly is not None:
        return monthly
    lifetime = _check_money(
        applied, _spend_key(ctx, now), policy.max_budget_usd, cost_micros, "budget", None
    )
    if lifetime is not None:
        return lifetime
    if override is not None and override.max_budget is not None:
        return _check_money(
            applied,
            _model_spend_key(ctx, provider_id, model_id, now),
            override.max_budget,
            cost_micros,
            "model_budget",
            None,
        )
    if ctx.org_id is not None:
        return _check_money(
            applied,
            _org_spend_key(ctx.org_id),
            org_max_spend_usd,
            cost_micros,
            "org_budget",
            None,
        )
    return None


# --- reservations -----------------------------------------------------------


def _count_denied(reason: str | None) -> None:
    """Metrics-only deny counter (fail-open; enforcement is unchanged)."""
    incr_counter("gateway.denied", {"reason": reason or "unknown"})


def _stash_reservation(
    ctx: KeyContext,
    provider_id: Any,
    model_id: Any,
    tokens: int,
    cost_micros: int,
    request_id: str | None = None,
) -> None:
    """Store the pre-flight estimate so `record_usage` can settle against it.

    Best-effort: a failed stash only emits an event — the reservation is
    then unknown at settle time and reconciles from (0, 0)."""
    try:
        _cache_call(
            lambda: get_manager().set(
                _reservation_key(ctx, provider_id, model_id, request_id),
                {"tokens": tokens, "cost_micros": cost_micros},
                ttl=_RESERVATION_TTL,
            )
        )
    except Exception:
        logger.warning("limits: reservation stash failed for key %s", ctx.key_id, exc_info=True)
        emit("gateway.reservation_failed", key_id=str(ctx.key_id), stage="stash")


def _pop_reservation(
    ctx: KeyContext, provider_id: Any, model_id: Any, request_id: str | None = None
) -> tuple[int, int]:
    """Atomic fetch-and-delete via GETDEL: one bridge round-trip, not two.

    Same payload decoding as the old get+delete pair, same (0, 0) on a miss
    or cache failure; atomicity additionally closes the double-pop race.
    """
    key = _reservation_key(ctx, provider_id, model_id, request_id)
    data = _cache_call(lambda: get_manager().getdel(key))
    if isinstance(data, dict):
        return _as_int(data.get("tokens")), _as_int(data.get("cost_micros"))
    return 0, 0


# --- post-call budget enforcement -------------------------------------------


def _is_overbudget(ctx: KeyContext) -> bool:
    """True while the trip flag is set. Unreadable cache fails open (None)."""
    try:
        return bool(_cache_call(lambda: get_manager().get(_overbudget_key(ctx))))
    except Exception:
        logger.warning("limits: overbudget flag read failed for key %s", ctx.key_id, exc_info=True)
        return False


def _flag_overbudget(ctx: KeyContext, reason: str, now: datetime) -> None:
    """Trip the overbudget flag until the next UTC daily reset (no secrets logged)."""
    try:
        _cache_call(
            lambda: get_manager().set(
                _overbudget_key(ctx), {"reason": reason}, ttl=_seconds_until_utc_day_end(now)
            )
        )
    except Exception:
        logger.warning("limits: overbudget flag write failed for key %s", ctx.key_id, exc_info=True)
    logger.warning("limits: key %s over budget (%s); requests denied until daily reset", ctx.key_id, reason)
    emit("gateway.overbudget", key_id=str(ctx.key_id), reason=reason)


def _post_call_budget_check(
    ctx: KeyContext,
    now: datetime,
    provider_id: Any,
    model_id: Any,
    override: Any,
    org_max_spend_usd: Decimal | None = None,
) -> None:
    """Flag the key when reconciled spend sits over any configured cap."""
    policy = ctx.policy
    candidates: list[tuple[str, str, Decimal | None]] = [
        ("budget", _spend_key(ctx, now), policy.max_budget_usd),
        ("daily_spend", _daily_spend_key(ctx, now), policy.daily_spend_limit),
        ("monthly_spend", _monthly_spend_key(ctx, now), policy.monthly_spend_limit),
    ]
    if ctx.org_id is not None:
        candidates.append(("org_budget", _org_spend_key(ctx.org_id), org_max_spend_usd))
    if override is not None and override.max_budget is not None:
        candidates.append(
            ("model_budget", _model_spend_key(ctx, provider_id, model_id, now), override.max_budget)
        )
    wanted = [(reason, key, limit) for reason, key, limit in candidates if limit is not None]
    if not wanted:
        return
    currents = _read_many([key for _, key, _ in wanted])
    if currents is None:
        for reason, key, limit in wanted:  # degraded path: identical per-key reads
            current = _read_counter(key)
            if current is None:
                continue  # unreadable counter: nothing to enforce against (fail open)
            if current > _to_micros(limit):
                _flag_overbudget(ctx, reason, now)
                return
        return
    for (reason, _key, limit), current in zip(wanted, currents):
        if current is None:
            continue  # unreadable counter: nothing to enforce against (fail open)
        if current > _to_micros(limit):
            _flag_overbudget(ctx, reason, now)
            return


# --- public API -------------------------------------------------------------


def check_request(
    ctx: KeyContext,
    *,
    provider_id: uuid.UUID | str | None,
    model_id: uuid.UUID | str | None,
    estimated_tokens: int,
    estimated_cost: Decimal,
    request_id: str | None = None,
    org_max_spend_usd: Decimal | None = None,
    include_money: bool = True,
) -> LimitsDecision:
    """Check limits and reserve the estimate.

    ``include_money=False`` is the production rate-limit-only mode: money
    authority lives in canonical accounting; legacy money reservation remains
    available for compatibility tests/callers.
    """
    if include_money and _is_overbudget(ctx):
        _count_denied("budget")
        return LimitsDecision(allowed=False, reason="budget", status_code=403)
    now = _now()
    tokens = max(0, _as_int(estimated_tokens))
    cost_micros = _to_micros(estimated_cost)
    provider = _as_uuid(provider_id)
    model = _as_uuid(model_id)
    applied = _Applied()
    try:
        denial = _evaluate(
            ctx, now, provider_id, model_id, provider, model, tokens, cost_micros, applied,
            org_max_spend_usd=org_max_spend_usd,
            include_money=include_money,
        )
        if denial is not None:
            applied.rollback()
            _count_denied(denial.reason)
            return denial
        _stash_reservation(ctx, provider_id, model_id, tokens, cost_micros, request_id)
        return LimitsDecision(allowed=True)
    except Exception:
        logger.warning("limits: check failed for key %s; failing open", ctx.key_id, exc_info=True)
        try:
            applied.rollback()
        except Exception:
            logger.warning("limits: rollback after failure failed", exc_info=True)
        return LimitsDecision(allowed=True)


def _apply_delta(key: str, delta: int, ttl: int | None) -> None:
    """Apply one signed delta; negative results clamp the counter to zero
    (an over-refund must never leave a negative spend counter behind)."""
    if delta == 0:
        return
    if delta > 0:
        _incr_counter(key, delta, ttl)
        return
    value = _incr_counter(key, delta)
    if value is not None and value < 0:
        _set_counter_zero(key)


def record_usage(
    ctx: KeyContext,
    *,
    tokens: int,
    cost: Decimal,
    provider_id: uuid.UUID | str | None,
    model_id: uuid.UUID | str | None,
    request_id: str | None = None,
    org_max_spend_usd: Decimal | None = None,
    include_money: bool = True,
) -> None:
    """Reconcile rate windows (+ legacy money counters when included). Never raises."""
    now = _now()
    actual_tokens = max(0, _as_int(tokens))
    actual_micros = _to_micros(cost)
    provider = _as_uuid(provider_id)
    model = _as_uuid(model_id)
    try:
        reserved_tokens, reserved_micros = _pop_reservation(ctx, provider_id, model_id, request_id)
        delta_tokens = actual_tokens - reserved_tokens
        delta_micros = actual_micros - reserved_micros
        policy = ctx.policy
        epoch = int(now.timestamp())
        # One pipeline for every reconciliation delta (was one bridge call per
        # counter). Negative deltas carry no TTL, mirroring `_apply_delta`.
        items: list[tuple[str, int, int | None]] = []

        def _add(key: str, delta: int, ttl: int | None) -> None:
            items.append((key, delta, ttl if delta > 0 else None))

        if delta_tokens:
            if policy.tpm is not None:
                _add(_window_key(ctx.key_id, "tpm", epoch, 60), delta_tokens, 60)
            if policy.tpd is not None:
                _add(_window_key(ctx.key_id, "tpd", epoch, 86400), delta_tokens, 86400)
        override = None
        if provider is not None or model is not None:
            override = ctx.model_override(provider, model)  # type: ignore[arg-type]
        if override is not None and delta_tokens and override.tpm is not None:
            scope = _model_scope(provider_id, model_id)
            _add(_window_key(ctx.key_id, "tpm", epoch, 60, scope=scope), delta_tokens, 60)
        if delta_micros and include_money:
            period_ttl = _period_ttl(policy.budget_reset_days)
            if policy.max_budget_usd is not None:
                _add(_spend_key(ctx, now), delta_micros, period_ttl)
            if policy.daily_spend_limit is not None:
                _add(_daily_spend_key(ctx, now), delta_micros, _DAILY_TTL)
            if policy.monthly_spend_limit is not None:
                _add(_monthly_spend_key(ctx, now), delta_micros, _MONTHLY_TTL)
            if override is not None and override.max_budget is not None:
                _add(_model_spend_key(ctx, provider_id, model_id, now), delta_micros, period_ttl)
            if ctx.org_id is not None:
                _add(_org_spend_key(ctx.org_id), delta_micros, None)
        if items:
            results = _incr_many(items)
            if results is None:
                for key, delta, ttl in items:  # degraded path: identical per-key deltas
                    _apply_delta(key, delta, ttl)
            else:
                _set_many_zero(
                    [
                        key
                        for (key, delta, _), value in zip(items, results)
                        if delta < 0 and value is not None and value < 0
                    ]
                )
        if include_money:
            _post_call_budget_check(ctx, now, provider_id, model_id, override, org_max_spend_usd)
    except Exception:
        logger.warning("limits: usage reconciliation failed for key %s", ctx.key_id, exc_info=True)


def current_spend(ctx: KeyContext) -> Decimal:
    """Spend booked for the key in the current budget period (0 when unavailable)."""
    micros = _read_counter(_spend_key(ctx, _now()))
    if micros is None:
        return Decimal(0)
    return Decimal(micros) * _MICRO_USD
