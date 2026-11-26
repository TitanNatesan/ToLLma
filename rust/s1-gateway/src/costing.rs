//! Pure billing-math port of `services/gateway/costing.py`.
//!
//! All prices are per 1M tokens. Provider input totals are INCLUSIVE (prompt
//! includes cached tokens), so cache lines bill only their discounted rates
//! on the uncached remainder. Reasoning prices at the output rate unless an
//! explicit reasoning rate is set. `priced=false` ⇒ money is NULL downstream.

use rust_decimal::Decimal;
use serde::{Deserialize, Serialize};

pub const UNIT: i64 = 1_000_000;

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct UsageTokens {
    pub prompt: i64,
    pub completion: i64,
    pub cache_read: i64,
    pub cache_write: i64,
    pub reasoning: i64,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct PriceSet {
    /// Per-1M rates. Zeros mean "unpriced", never None downstream.
    pub input: Decimal,
    pub output: Decimal,
    pub cache_read: Decimal,
    pub cache_write: Decimal,
    pub reasoning: Decimal,
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct CostBreakdown {
    pub input_cost: Decimal,
    pub output_cost: Decimal,
    pub cache_read_cost: Decimal,
    pub cache_write_cost: Decimal,
    pub reasoning_cost: Decimal,
    pub total_cost: Decimal,
}

/// H1: unpriced rows stay NULL — true when any per-1M rate is nonzero.
pub fn is_priced(prices: &PriceSet) -> bool {
    !(prices.input.is_zero()
        && prices.output.is_zero()
        && prices.cache_read.is_zero()
        && prices.cache_write.is_zero()
        && prices.reasoning.is_zero())
}

pub fn calculate(tokens: &UsageTokens, prices: &PriceSet) -> CostBreakdown {
    let unit = Decimal::from(UNIT);
    let billed_prompt = (tokens.prompt - tokens.cache_read - tokens.cache_write).max(0);
    let billed_completion = (tokens.completion - tokens.reasoning).max(0);
    let reasoning_rate = if prices.reasoning.is_zero() {
        prices.output
    } else {
        prices.reasoning
    };
    let out = CostBreakdown {
        input_cost: Decimal::from(billed_prompt) * prices.input / unit,
        output_cost: Decimal::from(billed_completion) * prices.output / unit,
        cache_read_cost: Decimal::from(tokens.cache_read) * prices.cache_read / unit,
        cache_write_cost: Decimal::from(tokens.cache_write) * prices.cache_write / unit,
        reasoning_cost: Decimal::from(tokens.reasoning) * reasoning_rate / unit,
        total_cost: Decimal::ZERO,
    };
    let total = out.input_cost
        + out.output_cost
        + out.cache_read_cost
        + out.cache_write_cost
        + out.reasoning_cost;
    CostBreakdown {
        total_cost: total,
        ..out
    }
}

/// Merge price sources: repository wins per-field, model fills the gaps.
/// Repository prices are per-token (scaled ×1M); model prices are per-1M.
#[derive(Debug, Clone, Default)]
pub struct RepoPrices {
    pub input_cost: Option<Decimal>,
    pub output_cost: Option<Decimal>,
    pub cache_read_cost: Option<Decimal>,
    pub cache_write_cost: Option<Decimal>,
    pub reasoning_cost: Option<Decimal>,
}

pub fn prices_for_model(model: &PriceSet, repo: Option<&RepoPrices>) -> PriceSet {
    let mut prices = model.clone();
    if let Some(r) = repo {
        let unit = Decimal::from(UNIT);
        let fields: [(&mut Decimal, &Option<Decimal>); 5] = [
            (&mut prices.input, &r.input_cost),
            (&mut prices.output, &r.output_cost),
            (&mut prices.cache_read, &r.cache_read_cost),
            (&mut prices.cache_write, &r.cache_write_cost),
            (&mut prices.reasoning, &r.reasoning_cost),
        ];
        for (slot, per_token) in fields {
            if let Some(pt) = per_token {
                *slot = *pt * unit;
            }
        }
    }
    prices
}

/// Price valid-as-of pin for the ledger (Langfuse cost-version parity).
pub fn pricing_pin(repo_updated_at: Option<&str>) -> Option<&'static str> {
    match repo_updated_at {
        Some(_) => Some("models.dev"), // full pin carries the row timestamp at the call site
        None => Some("registered-model"),
    }
}

pub fn pricing_pin_owned(repo_updated_at: Option<&str>) -> Option<String> {
    match repo_updated_at {
        Some(ts) => Some(format!("models.dev:{ts}")),
        None => Some("registered-model".into()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::str::FromStr;
    fn d(s: &str) -> Decimal {
        Decimal::from_str(s).unwrap()
    }
    #[test]
    fn billing_math_spot_checks() {
        // prompt inclusive of cache: 100 prompt, 30 read → 70 billed at input.
        let t = UsageTokens {
            prompt: 100,
            completion: 50,
            cache_read: 30,
            cache_write: 10,
            reasoning: 5,
        };
        let p = PriceSet {
            input: d("2.5"),
            output: d("10"),
            cache_read: d("0.25"),
            cache_write: d("0.5"),
            reasoning: Decimal::ZERO,
        };
        let b = calculate(&t, &p);
        assert_eq!(b.input_cost, d("60") * d("2.5") / d("1000000"));
        assert_eq!(b.reasoning_cost, d("5") * d("10") / d("1000000")); // falls to output
        assert_eq!(
            b.total_cost,
            b.input_cost
                + b.output_cost
                + b.cache_read_cost
                + b.cache_write_cost
                + b.reasoning_cost
        );
        assert!(is_priced(&p));
        assert!(!is_priced(&PriceSet::default()));
    }
    #[test]
    fn repo_wins_per_field() {
        let model = PriceSet {
            input: d("1"),
            output: d("2"),
            cache_read: d("3"),
            cache_write: d("4"),
            reasoning: Decimal::ZERO,
        };
        let repo = RepoPrices {
            input_cost: Some(d("0.000001")),
            ..Default::default()
        };
        let merged = prices_for_model(&model, Some(&repo));
        assert_eq!(merged.input, d("1")); // 0.000001 * 1M
        assert_eq!(merged.output, d("2")); // model fills the gap
    }
}
