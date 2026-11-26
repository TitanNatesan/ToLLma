"""TC-GTW-004-01 selector units (FUN-GTW-004). Closes MONEY-cell REQUEST.

Covers what test_routing_budgets_p2.py only exercises indirectly:
deterministic total tie-break, allow->capability->strategy order, unknown
strategy fallback, override semantics (wins over strategy/capabilities but
NEVER over the allow-list), empty catalog, and strategy rankings.
Pure unit: no DB, no Valkey, no network.
"""

from decimal import Decimal

from tollms.services.routing.selector import (
    AllowEntry,
    CatalogModel,
    select,
)


def _m(pid, mid, inp="1", out="1", window=1000, caps=frozenset()):
    return CatalogModel(
        provider_id=pid, model_id=mid,
        input_price=Decimal(inp), output_price=Decimal(out),
        context_window=window, capabilities=frozenset(caps),
    )


def test_cost_picks_cheapest_total_with_model_id_tiebreak():
    a = _m("p1", "b-model", inp="1", out="1")
    b = _m("p1", "a-model", inp="1", out="1")
    r = select([a, b], strategy="cost")
    assert r.selected.model_id == "a-model"
    assert r.strategy_used == "cost"
    # Deterministic: repeated runs identical.
    assert select([a, b], strategy="cost").selected.model_id == "a-model"


def test_allow_list_then_capability_then_strategy_order():
    catalog = [
        _m("p1", "cheap-blind", inp="0.1", out="0.1", caps=frozenset()),
        _m("p2", "pricey-seeing", inp="9", out="9", caps=frozenset({"supports_vision"})),
    ]
    allow = [AllowEntry(provider_id="p1"), AllowEntry(provider_id="p2")]
    r = select(catalog, allow_list=allow,
               required_capabilities=frozenset({"supports_vision"}), strategy="cost")
    assert r.selected.model_id == "pricey-seeing"
    assert any(e["reason"] == "missing_capability:supports_vision" for e in r.excluded)


def test_unknown_strategy_falls_back_to_cheapest():
    catalog = [_m("p", "cheap", inp="1", out="1"), _m("p", "dear", inp="9", out="9")]
    r = select(catalog, strategy="bogus")
    assert r.strategy_used == "cost"
    assert r.selected.model_id == "cheap"


def test_quality_prefers_largest_window_latency_prefers_smallest():
    catalog = [
        _m("p", "small", inp="1", out="1", window=1000),
        _m("p", "big", inp="1", out="1", window=64000),
    ]
    assert select(catalog, strategy="quality").selected.model_id == "big"
    assert select(catalog, strategy="latency").selected.model_id == "small"


def test_override_wins_over_strategy_but_never_over_allow_list():
    catalog = [_m("p1", "cheap"), _m("p2", "dear")]
    # In allow-list: override applies even though it is not the cheapest.
    r = select(catalog, allow_list=[AllowEntry(provider_id="p2")],
               strategy="cost", override={"provider_id": "p2", "model_id": "dear"})
    assert r.selected.model_id == "dear" and r.override_applied is True
    # Outside allow-list: override rejected, selection is None (fail-closed).
    r2 = select(catalog, allow_list=[AllowEntry(provider_id="p1")],
                strategy="cost", override={"provider_id": "p2", "model_id": "dear"})
    assert r2.selected is None and r2.override_applied is False
    assert any(e["reason"] == "override_rejected:not_in_allow_list" for e in r2.excluded)


def test_override_unknown_model_selects_none():
    r = select([_m("p", "real")], override={"provider_id": "p", "model_id": "ghost"})
    assert r.selected is None and r.override_applied is False
    assert any(e["reason"] == "override_rejected:unknown_model" for e in r.excluded)


def test_override_missing_capability_warns_but_applies():
    catalog = [_m("p", "blind", caps=frozenset())]
    r = select(catalog, required_capabilities=frozenset({"supports_vision"}),
               override={"provider_id": "p", "model_id": "blind"})
    assert r.selected.model_id == "blind" and r.override_applied is True
    assert r.reasons.get("override_capability_warning") == ["supports_vision"]


def test_empty_catalog_and_disabled_allow_entries():
    assert select([], strategy="cost").selected is None
    r = select([_m("p", "m")], allow_list=[AllowEntry(provider_id="p", enabled=False)])
    assert r.selected is None
    assert all(e["reason"] == "not_in_allow_list" for e in r.excluded)


def test_wildcard_allow_entry_matches_any_model():
    catalog = [_m("p1", "a"), _m("p2", "b")]
    r = select(catalog, allow_list=[AllowEntry()], strategy="cost")
    assert r.selected is not None and len(r.excluded) == 0
