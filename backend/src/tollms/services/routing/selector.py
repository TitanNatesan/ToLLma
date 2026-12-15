"""Deterministic rule-based model selector (V2 P1, 2.1/2.2).

Order: allow-list -> capability filter -> strategy (cost/quality/latency) ->
explicit override. The override wins over strategy/capabilities but NEVER over
the allow-list: a model outside the key's allow-list is rejected, never
selected. No randomness anywhere; every sort carries a total tie-break
(model_id, provider_id strings), so identical inputs always select identically.

Latency strategy is a documented static proxy (smaller context window first)
until provider reliability stats land; cost uses catalog prices, quality uses
context window size. All proxies are recorded in the decision `reasons`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from decimal import Decimal

logger = logging.getLogger(__name__)

STRATEGIES = ("cost", "quality", "latency")


@dataclass(frozen=True)
class AllowEntry:
    """One allow-list row. None dimension = wildcard for that dimension."""

    provider_id: str | None = None
    model_id: str | None = None
    enabled: bool = True


@dataclass(frozen=True)
class CatalogModel:
    """Catalog facts the selector may rank on. All fields optional-safe."""

    provider_id: str
    model_id: str
    input_price: Decimal = Decimal("0")
    output_price: Decimal = Decimal("0")
    context_window: int = 0
    capabilities: frozenset = frozenset()


@dataclass
class SelectionResult:
    selected: CatalogModel | None
    strategy_used: str
    override_applied: bool
    candidates: list[dict] = field(default_factory=list)
    excluded: list[dict] = field(default_factory=list)
    reasons: dict = field(default_factory=dict)


def _allowed(entry_list: list[AllowEntry], provider_id: str, model_id: str) -> bool:
    """Allow-list gate. Empty list = unrestricted (mirrors KeyContext)."""
    if not entry_list:
        return True
    for entry in entry_list:
        if not entry.enabled:
            continue
        if entry.provider_id is not None and entry.provider_id != provider_id:
            continue
        if entry.model_id is not None and entry.model_id != model_id:
            continue
        return True
    return False


def _rank_key(strategy: str, model: CatalogModel) -> tuple:
    """Ascending sort key per strategy, always ending in the
    (model_id, provider_id) total tie-break: cost = cheapest total price,
    quality = widest context, latency = narrowest context (static proxy)."""
    price = (model.input_price or Decimal("0")) + (model.output_price or Decimal("0"))
    window = model.context_window or 0
    tie = (model.model_id, model.provider_id)
    if strategy == "quality":
        return (-window, price, *tie)
    if strategy == "latency":
        return (window, price, *tie)
    return (price, -window, *tie)  # cost


def select(
    catalog: list[CatalogModel],
    *,
    allow_list: list[AllowEntry] | None = None,
    required_capabilities: frozenset | set | tuple = frozenset(),
    strategy: str = "cost",
    override: dict | None = None,
) -> SelectionResult:
    """Run the ordered selector. Never raises on empty results (selected=None)."""
    entries = list(allow_list or [])
    required = frozenset(required_capabilities or ())
    if strategy not in STRATEGIES:
        strategy = "cost"
    reasons: dict = {"strategy": strategy, "required_capabilities": sorted(required)}

    eligible: list[CatalogModel] = []
    excluded: list[dict] = []
    for model in sorted(catalog, key=lambda m: (m.model_id, m.provider_id)):
        ref = {"provider_id": model.provider_id, "model_id": model.model_id}
        if not _allowed(entries, model.provider_id, model.model_id):
            excluded.append({**ref, "reason": "not_in_allow_list"})
            continue
        missing = sorted(required - model.capabilities)
        if missing:
            excluded.append({**ref, "reason": f"missing_capability:{','.join(missing)}"})
            continue
        eligible.append(model)

    ranked = sorted(eligible, key=lambda m: _rank_key(strategy, m))
    candidates = [
        {
            "provider_id": m.provider_id,
            "model_id": m.model_id,
            "score_rank": rank,
            "input_price": str(m.input_price),
            "output_price": str(m.output_price),
        }
        for rank, m in enumerate(ranked)
    ]

    override_applied = False
    selected: CatalogModel | None = ranked[0] if ranked else None
    if override:
        over_provider = str(override.get("provider_id", ""))
        over_model = str(override.get("model_id", ""))
        if not _allowed(entries, over_provider, over_model):
            excluded.append(
                {
                    "provider_id": over_provider,
                    "model_id": over_model,
                    "reason": "override_rejected:not_in_allow_list",
                }
            )
            reasons["override"] = {"rejected": True, "reason": "not_in_allow_list", **override}
            logger.info("routing: override rejected (outside allow-list): %s", over_model)
            return SelectionResult(
                selected=None, strategy_used=strategy, override_applied=False,
                candidates=candidates, excluded=excluded, reasons=reasons,
            )
        match = next(
            (m for m in catalog
             if m.provider_id == over_provider and m.model_id == over_model), None,
        )
        if match is None:
            excluded.append(
                {"provider_id": over_provider, "model_id": over_model,
                 "reason": "override_rejected:unknown_model"}
            )
            reasons["override"] = {"rejected": True, "reason": "unknown_model", **override}
            return SelectionResult(
                selected=None, strategy_used=strategy, override_applied=False,
                candidates=candidates, excluded=excluded, reasons=reasons,
            )
        missing = sorted(required - match.capabilities)
        if missing:
            reasons["override_capability_warning"] = sorted(missing)
        override_applied = True
        selected = match
        reasons["override"] = {"applied": True, **override}

    if selected is not None:
        reasons["selected"] = {
            "provider_id": selected.provider_id, "model_id": selected.model_id
        }
    return SelectionResult(
        selected=selected, strategy_used=strategy, override_applied=override_applied,
        candidates=candidates, excluded=excluded, reasons=reasons,
    )
