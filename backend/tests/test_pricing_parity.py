"""DUP-05 billing parity: single finalize(...) locks identical-input-identical-output.

Baseline (read-only, verified 2026-11-30): one ``finalize(...)`` in
services/gateway/costing.py:141 wraps the duplicated per-plane adapters
(same falsy-fallback, or-defaults, repo-wins, 6-tuple order); the dead
``calc_cost`` is gone (zero matches in backend/src); estimators are
reservation-only by docstring (services/cost_estimator.py:12-16 — "when the
provider reports usage, the gateway stores the actual cost and this module is
not consulted"); ``calculate`` stays full-precision, media stays 8dp,
micros stay ceiling; ``usage_totals`` untouched (not imported here).

Golden oracles (shapes only, values copied): rust/gateway/tests/vectors/
costing.json (Rust/Python parity vectors) and docs/migration/contracts/
fixtures/pricing_snapshot.valid.json (PriceSet + pin). Graphify index was
stale for this task; fixture values were read directly (grep/read).

These fixtures prove identical-input-identical-output: no billing change.
If ``finalize`` output ever differs from the old adapter behavior, the
red test reports file:line and the run STOPS (orchestrator routes to
backend — never ship a billing change, never weaken these asserts).
"""

from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

from tollms.api.gateway import service as internal_gateway
from tollms.api.gateway import chat_service as _chat_service  # canonical: _finalize_usage reads chat_service.find_for_model
from tollms.api.public_gateway import service as public_gateway
from tollms.api.public_gateway import _shared as _pg_shared  # moved-home seam (identical: workspace.find_model_entry)
from tollms.services import cost_estimator as ce
from tollms.services.budgets.pools import usd_to_micros
from tollms.services.gateway import limits
from tollms.services.gateway.adapters.base import ChatResult
from tollms.services.gateway.costing import (
    CostBreakdown,
    PriceSet,
    UsageTokens,
    calculate,
    finalize,
    is_priced,
    prices_for_model,
    pricing_pin,
)

SNAPSHOT_PRICES = PriceSet(  # docs/migration/contracts/fixtures/pricing_snapshot.valid.json
    input=Decimal("3.000000"),
    output=Decimal("15.000000"),
    cache_read=Decimal("0.300000"),
    cache_write=Decimal("3.750000"),
    reasoning=Decimal("15.000000"),
)
SNAPSHOT_PIN = "models.dev:2026-11-20T00:00:00+00:00"


def _model(**kw):
    return SimpleNamespace(
        model_id=kw.pop("model_id", "acme/chat"),
        input_price=kw.pop("input_price", Decimal("2.5")),
        output_price=kw.pop("output_price", Decimal("10")),
        cache_read_price=kw.pop("cache_read_price", Decimal("0.25")),
        cache_write_price=kw.pop("cache_write_price", Decimal("0.5")),
        **kw,
    )


def _repo(per_token=None, updated_at=None):
    per_token = per_token or {}
    return SimpleNamespace(
        input_cost=per_token.get("input"),
        output_cost=per_token.get("output"),
        cache_read_cost=per_token.get("cache_read"),
        cache_write_cost=per_token.get("cache_write"),
        reasoning_cost=per_token.get("reasoning"),
        updated_at=updated_at,
    )


def _provider():
    return SimpleNamespace(provider_type=SimpleNamespace(value="openai"))


def _result(**kw):
    base = {
        "text": "answer",
        "prompt_tokens": 100,
        "completion_tokens": 50,
        "total_tokens": None,
        "cache_read_tokens": 30,
        "cache_write_tokens": 10,
        "reasoning_tokens": 5,
    }
    base.update(kw)
    return ChatResult(**base)


# --- (shared) Rust vector golden: calculate matches the oracle exactly ------


def test_rust_vector_golden_calculate() -> None:
    """costing.json [100,50,30,10,5] @ [2.5,10,0.25,0.5,0]: exact Decimals."""
    out = calculate(
        UsageTokens(prompt=100, completion=50, cache_read=30, cache_write=10, reasoning=5),
        PriceSet(input=Decimal("2.5"), output=Decimal("10"),
                 cache_read=Decimal("0.25"), cache_write=Decimal("0.5")),
    )
    # billed prompt excludes caches (100-30-10=60); billed completion excludes
    # reasoning (50-5=45); reasoning falls back to the output rate.
    assert out.input_cost == Decimal("0.00015")  # costing.py:91
    assert out.output_cost == Decimal("0.00045")  # costing.py:94
    assert out.cache_read_cost == Decimal("0.0000075")  # costing.py:96
    assert out.cache_write_cost == Decimal("0.000005")  # costing.py:97
    assert out.reasoning_cost == Decimal("0.00005")  # costing.py:98 (output-rate fallback)
    assert out.total_cost == Decimal("0.0006625")
    assert is_priced(PriceSet(input=Decimal("2.5"))) is True  # costing.py:37


def test_snapshot_prices_golden_calculate() -> None:
    """pricing_snapshot.valid.json rates: full-precision, no rounding."""
    out = calculate(UsageTokens(prompt=1000, completion=500), SNAPSHOT_PRICES)
    assert out.input_cost == Decimal("0.003")
    assert out.output_cost == Decimal("0.0075")
    assert out.total_cost == Decimal("0.0105")


# --- (a) estimator-vs-terminal divergence lock --------------------------------


def test_estimator_shape_never_equals_persisted_shape() -> None:
    """CostEstimate (reservation) is never a CostBreakdown (persisted bill)."""
    estimate = ce.estimate_chat_cost(
        UsageTokens(prompt=1000, completion=500),
        PriceSet(input=Decimal("2"), output=Decimal("10")),
    )
    assert not isinstance(estimate, CostBreakdown)  # cost_estimator.py:111
    persisted_keys = {"input_cost", "output_cost", "cache_read_cost",
                      "cache_write_cost", "reasoning_cost", "total_cost"}
    assert persisted_keys.isdisjoint(estimate.as_dict())  # cost_estimator.py:121
    assert estimate.as_dict()["kind"] == "chat" and estimate.source == "model"
    # The reservation figure is explicitly not consulted once usage lands
    # (cost_estimator.py:12-16); the terminal path below is the only bill.


def test_fallback_marks_estimated_and_diverges_from_reservation() -> None:
    """Silent provider: estimated=True; live counters: estimated=False."""
    model = _model()
    silent = _result(prompt_tokens=0, completion_tokens=0,
                     total_tokens=0, text="hello world, this is long enough")
    tokens, total, _, estimated, _, _ = finalize("history text here", silent, model, None)
    assert estimated is True  # costing.py:163-165 (BOTH counters falsy)
    assert (tokens.prompt, tokens.completion) == (max(1, len("history text here") // 4),
                                              max(1, len(silent.text) // 4))
    assert total == tokens.prompt + tokens.completion  # costing.py:166

    live = _result()
    _, _, _, live_estimated, _, _ = finalize("history", live, model, None)
    assert live_estimated is False
    # Same-token reservation figure exists but never equals the persisted
    # breakdown shape (see test above): estimate != billed by construction.


# --- (b) media actual-vs-estimate + count scaling ------------------------------


def test_media_estimate_count_scaling_exact() -> None:
    """auto->medium square 0.042 x3 = 0.126 (8dp media rule)."""
    est = ce.estimate_image_cost(model_id="gpt-image-1", quality="auto", count=3)
    assert est.estimated_cost == Decimal("0.126")  # cost_estimator.py:250
    assert est.estimated is True and est.source == "official"


def test_media_actual_vs_estimate_diverges() -> None:
    """Provider-reported usage bills actual; the table is reservation-only."""
    actual = ce.actual_image_cost(  # cost_estimator.py:293
        model_id="gpt-image-1", input_tokens=100, output_tokens=4160,
        text_input_tokens=60, image_input_tokens=40,
    )
    assert actual is not None and actual.source == "actual" and actual.estimated is False
    # 60 text @ $5/1M + 40 image @ $10/1M + 4160 output @ $40/1M, 8dp.
    assert actual.estimated_cost == Decimal("0.16710000")  # cost_estimator.py:316
    table = ce.estimate_image_cost(model_id="gpt-image-1", quality="high")
    assert table.estimated is True and table.source == "official"
    assert table.estimated_cost == Decimal("0.167")  # cost_estimator.py:44
    assert actual.estimated_cost != table.estimated_cost
    assert ce.actual_image_cost(model_id="gpt-image-1",
                                input_tokens=None, output_tokens=None) is None
    video = ce.estimate_video_cost(model_id="sora-2", seconds=4)
    assert video.estimated_cost == Decimal("0.4")  # cost_estimator.py:368


# --- (c) rounding boundary: full-precision calculate, 8dp media, micros ceil -


def test_rounding_boundary_exact_micros() -> None:
    """1 token @ $2.5/1M = $0.0000025 exactly -> 3 micros (ceiling)."""
    out = calculate(UsageTokens(prompt=1), PriceSet(input=Decimal("2.5")))
    assert out.input_cost == Decimal("0.0000025")  # costing.py:94, full precision
    assert out.total_cost == Decimal("0.0000025")
    assert usd_to_micros(out.total_cost) == 3  # pools.py:37 (ROUND_CEILING)
    assert limits._to_micros(out.total_cost) == 3  # noqa: SLF001 ; limits.py:193
    # Boundary parity between the Valkey gate and pool spend (P4 fix):
    for raw, micros in [("0.0000005", 1), ("0.0000015", 2), ("0.000001", 1), ("0.25", 250_000)]:
        assert usd_to_micros(raw) == micros
        assert usd_to_micros(raw) == limits._to_micros(Decimal(raw))  # noqa: SLF001


def test_media_costs_stay_8dp() -> None:
    """Media quantizes to 0.00000001; chat calculate never quantizes."""
    assert ce.estimate_image_cost(model_id="gpt-image-1", quality="low").estimated_cost == Decimal(
        "0.01100000"
    )
    derived = ce.estimate_image_cost(model_id="gpt-image-2.5-sunburst", quality="high")
    assert derived.estimated_cost.as_tuple().exponent == -8  # cost_estimator.py:277


# --- (d) H1 unpriced -> NULL-cost ---------------------------------------------


def test_h1_unpriced_is_null_cost() -> None:
    """All-zero rates: priced False, zero bill (persistence writes NULL)."""
    assert is_priced(PriceSet()) is False  # costing.py:37
    out = calculate(UsageTokens(prompt=100, completion=50), PriceSet())
    assert out.total_cost == Decimal(0)
    zero_model = _model(input_price=None, output_price=None,
                        cache_read_price=None, cache_write_price=None)
    tokens, total, breakdown, estimated, pin, priced = finalize(
        "history", _result(), zero_model, None
    )
    assert priced is False  # costing.py:176
    assert breakdown.total_cost == Decimal(0)
    assert pin == "registered-model"  # costing.py:19-28 (repo None)
    assert (tokens.prompt, total) == (100, 150)


# --- (e) cross-plane parity + usage edge cases --------------------------------


def test_cross_plane_parity_internal_eq_public(monkeypatch) -> None:
    """Internal and public shims return byte-identical tuples (DUP-05 core)."""
    repo = _repo(
        {"input": Decimal("0.000003")},  # per-token -> $3/1M (repo wins)
        updated_at=datetime(2026, 11, 20, tzinfo=timezone.utc),
    )
    monkeypatch.setattr(_chat_service, "find_for_model", lambda *a, **k: repo)
    monkeypatch.setattr(_pg_shared, "find_for_model", lambda *a, **k: repo)
    model, provider, history = _model(), _provider(), "history text here"
    usage = _result()
    left = internal_gateway._finalize_usage(None, provider, model, history, usage)  # noqa: SLF001
    right = public_gateway._finalize_usage(None, provider, model, history, usage.text, usage)  # noqa: SLF001
    assert left == right
    tokens, total, breakdown, estimated, pin, priced = left
    assert isinstance(tokens, UsageTokens) and isinstance(breakdown, CostBreakdown)
    assert (total, estimated, priced) == (150, False, True)
    assert breakdown.input_cost == Decimal("0.00018")  # (100-30-10)*3/1M
    assert pin == SNAPSHOT_PIN  # pricing_snapshot.valid.json pin
    # The public `text` arg is dead: finalize reads result.text directly
    # (public_gateway/service.py:338-342); a stale arg changes nothing.
    stale = public_gateway._finalize_usage(None, provider, model, history, "stale", usage)  # noqa: SLF001
    assert stale == right


def test_zero_partial_missing_usage_and_cached_tokens() -> None:
    """Falsy-fallback, or-defaults, and inclusive-provider-totals goldens."""
    model = _model()
    # Zero usage + empty text: min-1 fallback on both sides.
    tokens, total, _, estimated, _, _ = finalize("", _result(prompt_tokens=0,
        completion_tokens=0, total_tokens=0, text=""), model, None)
    assert estimated is True and (tokens.prompt, tokens.completion, total) == (1, 1, 2)
    # Partial: prompt present -> no fallback, completion stays 0.
    tokens, total, _, estimated, _, _ = finalize(
        "history", _result(completion_tokens=0, total_tokens=0), model, None)
    assert estimated is False and (tokens.prompt, tokens.completion, total) == (100, 0, 100)
    # Provider totals are INCLUSIVE (costing.py:85-90): cached lines bill only
    # their discounted rates off the uncached remainder.
    out = calculate(
        UsageTokens(prompt=1000, completion=500, cache_read=200),
        PriceSet(input=Decimal("2"), output=Decimal("10"), cache_read=Decimal("0.5")),
    )
    assert out.input_cost == Decimal("0.0016")  # 800 x $2/1M
    assert out.output_cost == Decimal("0.005")
    assert out.cache_read_cost == Decimal("0.0001")
    assert out.total_cost == Decimal("0.0067")


def test_repo_wins_per_field_and_tuple_order() -> None:
    """Repository per-token prices scale x1M and win per-field; order fixed."""
    model = _model()  # input $2.5/1M
    repo = _repo({"input": Decimal("0.000003")})  # -> $3/1M
    prices = prices_for_model(model, repo)  # costing.py:106
    assert prices.input == Decimal("3")
    assert prices.output == Decimal("10")  # model fills the gaps
    assert pricing_pin(None) == "registered-model"
    assert pricing_pin(_repo({}, updated_at=datetime(2026, 11, 20, tzinfo=timezone.utc))) == SNAPSHOT_PIN
    res = finalize("history", _result(total_tokens=999), model, repo)
    assert len(res) == 6  # (tokens, total, breakdown, estimated, pin, priced)
    assert res[1] == 999  # explicit provider total wins over prompt+completion


def test_explicit_reasoning_rate_wins() -> None:
    """Nonzero repo reasoning rate bills reasoning at that rate, not output."""
    repo = _repo({"reasoning": Decimal("0.000030")})  # -> $30/1M
    prices = prices_for_model(_model(), repo)
    out = calculate(UsageTokens(prompt=10, completion=20, reasoning=5), prices)
    assert out.reasoning_cost == Decimal("0.00015")  # 5 x $30/1M
    assert out.output_cost == Decimal("0.00015")  # (20-5) x $10/1M
