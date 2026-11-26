"""Money cell: Decimal boundaries for costing + micro-USD math.

Covers FUN-GTW-008 (costing/Decimal parity), FUN-BUD-001 (micros exactness),
INT-RST-005 (unpriced -> NULL rule support): inclusive provider totals,
reasoning-rate fallback, repo-wins-per-field merge, pricing pins, and the
pool/gateway micros ceiling parity (regression for the P4 rounding fix —
``pools.usd_to_micros`` previously truncated while ``limits._to_micros``
ceils, so a sub-micro estimate reserved 1 micro at the gate but counted 0
in pool spend).
"""

from decimal import Decimal

from tollms.services.gateway import costing, limits
from tollms.services.budgets.pools import usd_to_micros


def _prices(**kw):
    base = {"input": Decimal("3"), "output": Decimal("10")}
    base.update(kw)
    return costing.PriceSet(**{k: Decimal(str(v)) for k, v in base.items()})


def test_calculate_splits_inclusive_provider_totals():
    # OpenAI/Anthropic/Gemini input totals INCLUDE cached tokens: the cache
    # lines bill only their discounted rates, input bills the remainder.
    tokens = costing.UsageTokens(prompt=1000, completion=500, cache_read=100,
                                 cache_write=50, reasoning=200)
    prices = _prices(cache_read=Decimal("0.5"), cache_write=Decimal("1"))
    out = costing.calculate(tokens, prices)
    assert out.input_cost == Decimal(850) * Decimal("3") / Decimal(1_000_000)
    assert out.cache_read_cost == Decimal(100) * Decimal("0.5") / Decimal(1_000_000)
    assert out.cache_write_cost == Decimal(50) * Decimal("1") / Decimal(1_000_000)
    assert out.output_cost == Decimal(300) * Decimal("10") / Decimal(1_000_000)
    assert out.reasoning_cost == Decimal(200) * Decimal("10") / Decimal(1_000_000)
    assert out.total_cost == (out.input_cost + out.output_cost + out.cache_read_cost
                             + out.cache_write_cost + out.reasoning_cost)


def test_calculate_cache_overflow_clamps_at_zero():
    # Inconsistent provider counters (cache > prompt) never go negative.
    out = costing.calculate(costing.UsageTokens(prompt=10, cache_read=50),
                            _prices())
    assert out.input_cost == Decimal(0)
    assert out.total_cost >= Decimal(0)


def test_calculate_reasoning_falls_back_to_output_rate():
    tokens = costing.UsageTokens(completion=100, reasoning=100)
    out = costing.calculate(tokens, _prices())
    assert out.reasoning_cost == Decimal(100) * Decimal("10") / Decimal(1_000_000)
    assert out.output_cost == Decimal(0)


def test_calculate_explicit_reasoning_rate_wins():
    tokens = costing.UsageTokens(completion=100, reasoning=100)
    out = costing.calculate(tokens, _prices(reasoning=Decimal("2")))
    assert out.reasoning_cost == Decimal(100) * Decimal("2") / Decimal(1_000_000)


def test_calculate_unpriced_stays_zero_for_null_rule():
    out = costing.calculate(costing.UsageTokens(prompt=5, completion=5),
                            costing.PriceSet())
    assert out.total_cost == Decimal(0)
    assert costing.is_priced(costing.PriceSet()) is False
    assert costing.is_priced(_prices()) is True


def test_prices_for_model_repo_wins_per_field():
    class _Model:
        input_price = Decimal("3")
        output_price = Decimal("10")
        cache_read_price = Decimal("0")
        cache_write_price = Decimal("0")

    class _Repo:
        input_cost = Decimal("0.000001")  # per-token -> 1/M
        output_cost = None  # gap: model fills
        cache_read_cost = Decimal("0.00000025")
        cache_write_cost = None
        reasoning_cost = None

    prices = costing.prices_for_model(_Model(), _Repo())
    assert prices.input == Decimal("1")  # repo per-token x1M
    assert prices.output == Decimal("10")  # model kept
    assert prices.cache_read == Decimal("0.25")
    assert prices.cache_write == Decimal(0)


def test_prices_for_model_no_repo_never_raises():
    class _Model:
        input_price = None
        output_price = None
        cache_read_price = None
        cache_write_price = None

    prices = costing.prices_for_model(_Model(), None)
    assert costing.is_priced(prices) is False


def test_pricing_pin_variants():
    assert costing.pricing_pin(None) == "registered-model"

    class _NoDate:
        updated_at = None

    assert costing.pricing_pin(_NoDate()) == "models.dev"

    from datetime import datetime, timezone

    class _Repo:
        updated_at = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)

    assert costing.pricing_pin(_Repo()) == "models.dev:2026-01-02T03:04:05+00:00"


def test_legacy_triplet_shape():
    out = costing.calculate(costing.UsageTokens(prompt=1000, completion=500),
                            _prices())
    triplet = out.legacy_triplet()
    assert triplet == (out.input_cost, out.output_cost, out.total_cost)


def test_usd_to_micros_exact_values():
    assert usd_to_micros("0.000001") == 1
    assert usd_to_micros("0.25") == 250_000
    assert usd_to_micros(Decimal("1.00")) == 1_000_000
    assert usd_to_micros(0) == 0


def test_usd_to_micros_ceils_like_gateway():
    # Sub-micro amounts never under-count: parity with limits._to_micros.
    assert usd_to_micros("0.0000005") == 1
    assert usd_to_micros("0.0000015") == 2
    for raw in ["0", "0.0000001", "0.0000005", "0.000001", "0.0000015",
                "0.001", "2.5", "100.9999999"]:
        assert usd_to_micros(raw) == limits._to_micros(Decimal(raw)), raw  # noqa: SLF001
