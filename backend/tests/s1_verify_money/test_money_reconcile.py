"""Money cell: reliability accounting units (``services/reliability/reconcile.py``).

FUN-GTW-009 support: ``release`` refunds a pre-flight reservation to 0/0,
``settle`` swaps the reservation for actuals, ``current_spend`` reads the
period ledger, and every entry point is a safe no-op for ``ctx=None``.
Uses real Valkey (isolated ``VALKEY_DB``) + the ``limits`` single ledger.
"""

import asyncio
import uuid
from decimal import Decimal

from tollms.services.api_keys.keys import KeyContext, KeyPolicy
from tollms.services.cache import client as cache_client
from tollms.services.gateway import limits
from tollms.services.reliability import reconcile


def _run(coro):
    return asyncio.run(coro)


def _ctx(**policy_kw) -> KeyContext:
    policy_kw.setdefault("max_budget_usd", Decimal("5"))
    return KeyContext(
        key_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        name="reconcile-test",
        key_prefix="tma_sk_live_test",
        enabled=True,
        expires_at=None,
        policy=KeyPolicy(**policy_kw),
        model_permissions=(),
    )


def _reserve(ctx, tokens=10, cost="1.00", request_id=None):
    pid, mid = uuid.uuid4(), uuid.uuid4()
    decision = limits.check_request(
        ctx, provider_id=pid, model_id=mid,
        estimated_tokens=tokens, estimated_cost=Decimal(cost),
        request_id=request_id or f"rec-{uuid.uuid4().hex[:8]}")
    assert decision.allowed is True
    return pid, mid


def test_require_valkey():
    assert _run(cache_client.connect()) is True


def test_release_refunds_reservation_to_zero():
    ctx = _ctx()
    rid = f"rec-rel-{uuid.uuid4().hex[:8]}"
    pid, mid = _reserve(ctx, tokens=10, cost="1.00", request_id=rid)
    assert reconcile.current_spend(ctx) == Decimal("1.00")
    reconcile.release(ctx, provider_id=pid, model_id=mid, request_id=rid)
    assert reconcile.current_spend(ctx) == Decimal("0")


def test_settle_swaps_reservation_for_actuals():
    ctx = _ctx()
    rid = f"rec-set-{uuid.uuid4().hex[:8]}"
    pid, mid = _reserve(ctx, tokens=10, cost="1.00", request_id=rid)
    reconcile.settle(ctx, tokens=4, cost=Decimal("0.25"),
                     provider_id=pid, model_id=mid, request_id=rid)
    assert reconcile.current_spend(ctx) == Decimal("0.25")


def test_settle_over_estimate_draws_extra():
    # Estimate << actual: reconciliation draws the extra (never blocks).
    ctx = _ctx(max_budget_usd=Decimal("5"))
    rid = f"rec-extra-{uuid.uuid4().hex[:8]}"
    pid, mid = _reserve(ctx, tokens=1, cost="0.01", request_id=rid)
    reconcile.settle(ctx, tokens=100, cost=Decimal("2.00"),
                     provider_id=pid, model_id=mid, request_id=rid)
    assert reconcile.current_spend(ctx) == Decimal("2.00")


def test_none_ctx_is_safe_noop():
    reconcile.release(None, provider_id=None, model_id=None, request_id="x")
    reconcile.settle(None, tokens=1, cost=Decimal("1"),
                     provider_id=None, model_id=None, request_id="x")
    assert reconcile.current_spend(_ctx()) == Decimal("0")
