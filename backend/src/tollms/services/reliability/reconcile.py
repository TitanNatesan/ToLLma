"""Accounting reconciliation for the reliability layer.

Thin wrappers over the single ledger in ``services/gateway/limits.py``:
reservations are created by ``check_request`` and settled by
``record_usage`` — this module only exposes the two settlement directions
(release on failure/cancel, swap for actuals on success) plus a spend reader
for balance assertions. No second ledger, no new tables, never raises.
"""

import logging
import uuid
from decimal import Decimal
from typing import Any

from tollms.services.gateway import limits

logger = logging.getLogger(__name__)

__all__ = ["release", "settle", "current_spend"]


def release(
    ctx: Any | None,
    *,
    provider_id: uuid.UUID | str | None,
    model_id: uuid.UUID | str | None,
    request_id: str | None,
    org_cap: Decimal | None = None,
) -> None:
    """Refund a pre-flight reservation (provider failure, cancel, timeout,
    idempotency-claim loss). Settles to 0/0 through ``limits.record_usage``."""
    if ctx is None:
        return
    try:
        limits.record_usage(
            ctx, tokens=0, cost=Decimal(0),
            provider_id=provider_id, model_id=model_id,
            request_id=request_id, org_max_spend_usd=org_cap,
        )
    except Exception:
        logger.warning("reconcile: release failed", exc_info=True)


def settle(
    ctx: Any | None,
    *,
    tokens: int,
    cost: Decimal,
    provider_id: uuid.UUID | str | None,
    model_id: uuid.UUID | str | None,
    request_id: str | None,
    org_cap: Decimal | None = None,
) -> None:
    """Swap the reservation for actual usage. Never raises."""
    if ctx is None:
        return
    try:
        limits.record_usage(
            ctx, tokens=max(0, int(tokens or 0)), cost=Decimal(str(cost or 0)),
            provider_id=provider_id, model_id=model_id,
            request_id=request_id, org_max_spend_usd=org_cap,
        )
    except Exception:
        logger.warning("reconcile: settle failed", exc_info=True)


def current_spend(ctx: Any) -> Decimal:
    """Spend booked for the key in the current budget period (0 when unknown)."""
    try:
        return limits.current_spend(ctx)
    except Exception:
        logger.warning("reconcile: spend read failed", exc_info=True)
        return Decimal(0)
