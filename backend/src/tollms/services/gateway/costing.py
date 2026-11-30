"""CostCalculationService: usage tokens + price set -> per-request cost breakdown.

All prices are per 1M tokens. Repository prices arrive per-token and are
scaled up at the call site (prices_for_model); provider-model prices are
already per-1M. Reasoning tokens price at the output rate unless the source
quotes an explicit reasoning rate.
"""

import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from tollms.services.tokens import estimate_tokens

logger = logging.getLogger(__name__)

_UNIT = Decimal(1_000_000)


def pricing_pin(repo: Any | None) -> str | None:
    """Price valid-as-of pin for the ledger (Langfuse cost-version parity).

    `models.dev:<repo row updated_at>` when repository-priced,
    `registered-model` when only provider-model prices applied, None when
    unknown. History never re-prices: the pin travels with the row.
    """
    try:
        if repo is None:
            return "registered-model"
        updated = getattr(repo, "updated_at", None)
        if updated is not None:
            return "models.dev:" + updated.isoformat()
        return "models.dev"
    except Exception:
        return None


def is_priced(prices: "PriceSet") -> bool:
    """True when any per-1M rate is nonzero (H1: unpriced rows stay NULL)."""
    try:
        return bool(
            prices.input or prices.output or prices.cache_read
            or prices.cache_write or prices.reasoning
        )
    except Exception:
        return False


@dataclass
class UsageTokens:
    prompt: int = 0
    completion: int = 0
    cache_read: int = 0
    cache_write: int = 0
    reasoning: int = 0


@dataclass
class PriceSet:
    """Per-1M-token prices. Zeros mean 'unpriced', never None downstream."""

    input: Decimal = Decimal(0)
    output: Decimal = Decimal(0)
    cache_read: Decimal = Decimal(0)
    cache_write: Decimal = Decimal(0)
    reasoning: Decimal = Decimal(0)


@dataclass
class CostBreakdown:
    input_cost: Decimal = Decimal(0)
    output_cost: Decimal = Decimal(0)
    cache_read_cost: Decimal = Decimal(0)
    cache_write_cost: Decimal = Decimal(0)
    reasoning_cost: Decimal = Decimal(0)
    total_cost: Decimal = Decimal(0)

    def legacy_triplet(self) -> tuple[Decimal, Decimal, Decimal]:
        """(input, output, total) for stored Message columns."""
        return self.input_cost, self.output_cost, self.total_cost


def calculate(tokens: UsageTokens, prices: PriceSet) -> CostBreakdown:
    """Pure function: no DB, no network. Every field is always computed.

    Provider input totals are INCLUSIVE: OpenAI prompt_tokens includes
    cached_tokens, Anthropic input_tokens includes cache read/creation, and
    Gemini promptTokenCount includes cachedContentTokenCount. The cache lines
    therefore bill only their discounted rates by charging the input rate on
    the uncached remainder (mirroring the reasoning/completion split below).
    """
    billed_prompt = max(0, tokens.prompt - tokens.cache_read - tokens.cache_write)
    billed_completion = max(0, tokens.completion - tokens.reasoning)
    out = CostBreakdown(
        input_cost=Decimal(billed_prompt) * prices.input / _UNIT,
        output_cost=Decimal(billed_completion) * prices.output / _UNIT,
        cache_read_cost=Decimal(tokens.cache_read) * prices.cache_read / _UNIT,
        cache_write_cost=Decimal(tokens.cache_write) * prices.cache_write / _UNIT,
        reasoning_cost=Decimal(tokens.reasoning) * (prices.reasoning or prices.output) / _UNIT,
    )
    out.total_cost = (
        out.input_cost + out.output_cost + out.cache_read_cost + out.cache_write_cost + out.reasoning_cost
    )
    return out


def prices_for_model(model, repo_entry=None) -> PriceSet:
    """Merge price sources. Repository wins per-field; model fills the gaps.

    Repository prices are per-token (scaled x1M); model prices are per-1M.
    Never raises: falls back to zeros.
    """
    prices = PriceSet(
        input=model.input_price or Decimal(0),
        output=model.output_price or Decimal(0),
        cache_read=model.cache_read_price or Decimal(0),
        cache_write=model.cache_write_price or Decimal(0),
    )
    if repo_entry is None:
        return prices
    try:
        scale = {
            "input": repo_entry.input_cost,
            "output": repo_entry.output_cost,
            "cache_read": repo_entry.cache_read_cost,
            "cache_write": repo_entry.cache_write_cost,
            "reasoning": repo_entry.reasoning_cost,
        }
        for field, per_token in scale.items():
            if per_token is not None:
                setattr(prices, field, Decimal(per_token) * _UNIT)
    except Exception:
        logger.exception("costing: repository price merge failed, using model prices")
    return prices





def finalize(
    history_text: str,
    result: Any,
    model,
    repo: Any | None,
) -> tuple[UsageTokens, int, CostBreakdown, bool, str | None, bool]:
    """Single terminal chat costing: estimate-missing-tokens fallback + shared engine.

    Consolidates the former per-plane `_finalize_usage` adapters (internal
    gateway + public gateway), which were line-for-line the same formula.
    Repository pricing wins per-field (per-token, scaled); model prices fill
    the gaps. Returns (tokens, total_tokens, breakdown, estimated,
    pricing_pin, priced) — the exact tuple shape both adapters returned.

    `result` is ChatResult-like (prompt/completion/total/cache_read/
    cache_write/reasoning tokens + text). Billing invariant: identical inputs
    produce identical outputs. `estimated` is True only when BOTH provider
    counters were missing (text fallback); pre-flight reservation figures
    never leak in here.
    """
    estimated = False
    prompt, completion = result.prompt_tokens, result.completion_tokens
    if not prompt and not completion:
        prompt, completion = estimate_tokens(history_text), estimate_tokens(result.text)
        estimated = True
    total = result.total_tokens or (prompt + completion)
    tokens = UsageTokens(
        prompt=prompt,
        completion=completion,
        cache_read=result.cache_read_tokens or 0,
        cache_write=result.cache_write_tokens or 0,
        reasoning=result.reasoning_tokens or 0,
    )
    prices = prices_for_model(model, repo)
    breakdown = calculate(tokens, prices)
    return tokens, total, breakdown, estimated, pricing_pin(repo), is_priced(prices)
