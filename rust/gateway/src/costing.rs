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

/// Checked mul/div that saturate instead of panicking. Identical to the
/// plain operator for every representable result; absurd inputs Python keeps
/// exactly (beyond `Decimal::MAX`) pin to the sign-correct bound (XOR rule:
/// same-sign operands overflow toward `MAX`, mixed-sign toward `MIN`), so
/// billing math is total on the request path.
/// Div-by-zero also yields `None`, which would mis-saturate — every call-site
/// divisor here is the nonzero `UNIT` constant (see below), so `None` means
/// overflow only.
fn sat_mul_div(a: Decimal, b: Decimal, f: fn(Decimal, Decimal) -> Option<Decimal>) -> Decimal {
    f(a, b).unwrap_or_else(|| {
        if a.is_sign_negative() == b.is_sign_negative() {
            Decimal::MAX
        } else {
            Decimal::MIN
        }
    })
}

/// Checked add that saturates instead of panicking. Overflow pins to the
/// shared-sign bound (both-positive → `MAX`, both-negative → `MIN` — a large
/// credit must stay a credit, never flip to a charge); mixed-sign addition
/// cannot overflow, so that leg is dead but total.
fn sat_add(a: Decimal, b: Decimal) -> Decimal {
    a.checked_add(b).unwrap_or_else(|| {
        if a.is_sign_negative() && b.is_sign_negative() {
            Decimal::MIN
        } else {
            Decimal::MAX
        }
    })
}

/// `i128` token math: `i64` extremes (e.g. `MIN - 1`) overflow in Rust while
/// Python ints are unbounded. Every `i64` input triple fits `i128` exactly,
/// so this matches Python with no panic path.
/// Domain bound (call sites pass `i64`-triple-derived counts only):
/// |v| <= `i64::MAX - 2*i64::MIN` ≈ 2.8e19 << `Decimal::MAX` ≈ 7.9e28, hence
/// always exactly representable — arbitrary `i128`s beyond `Decimal::MAX`
/// are out of scope for this helper.
fn token_dec(v: i128) -> Decimal {
    debug_assert!(v > -30_000_000_000_000_000_000 && v < 30_000_000_000_000_000_000);
    Decimal::from(v)
}

pub fn calculate(tokens: &UsageTokens, prices: &PriceSet) -> CostBreakdown {
    // Sole divisor in this function (all five `checked_div` sites below):
    // nonzero constant, so `None` means overflow only, never div-by-zero.
    let unit = Decimal::from(UNIT);
    let billed_prompt =
        (tokens.prompt as i128 - tokens.cache_read as i128 - tokens.cache_write as i128).max(0);
    let billed_completion = (tokens.completion as i128 - tokens.reasoning as i128).max(0);
    let reasoning_rate = if prices.reasoning.is_zero() {
        prices.output
    } else {
        prices.reasoning
    };
    // Wire-format parity: Python `Decimal(0) * rate` keeps the operand
    // scale (`0 * 0.25 → "0.00"`) while rust_decimal collapses zero scale
    // to 0. Rescale zero lines to the price scale (value-exact); nonzero
    // lines already carry identical scales on both engines.
    let rescaled = |mut d: Decimal, scale: u32| {
        if d.is_zero() {
            d.rescale(scale);
        }
        d
    };
    let out = CostBreakdown {
        input_cost: rescaled(
            sat_mul_div(
                sat_mul_div(token_dec(billed_prompt), prices.input, Decimal::checked_mul),
                unit,
                Decimal::checked_div,
            ),
            prices.input.scale(),
        ),
        output_cost: rescaled(
            sat_mul_div(
                sat_mul_div(
                    token_dec(billed_completion),
                    prices.output,
                    Decimal::checked_mul,
                ),
                unit,
                Decimal::checked_div,
            ),
            prices.output.scale(),
        ),
        cache_read_cost: rescaled(
            sat_mul_div(
                sat_mul_div(
                    token_dec(tokens.cache_read as i128),
                    prices.cache_read,
                    Decimal::checked_mul,
                ),
                unit,
                Decimal::checked_div,
            ),
            prices.cache_read.scale(),
        ),
        cache_write_cost: rescaled(
            sat_mul_div(
                sat_mul_div(
                    token_dec(tokens.cache_write as i128),
                    prices.cache_write,
                    Decimal::checked_mul,
                ),
                unit,
                Decimal::checked_div,
            ),
            prices.cache_write.scale(),
        ),
        reasoning_cost: rescaled(
            sat_mul_div(
                sat_mul_div(
                    token_dec(tokens.reasoning as i128),
                    reasoning_rate,
                    Decimal::checked_mul,
                ),
                unit,
                Decimal::checked_div,
            ),
            reasoning_rate.scale(),
        ),
        total_cost: Decimal::ZERO,
    };
    let mut total = out.input_cost;
    for line in [
        out.output_cost,
        out.cache_read_cost,
        out.cache_write_cost,
        out.reasoning_cost,
    ] {
        total = sat_add(total, line);
    }
    if total.is_zero() {
        // Python addition aligns to the widest line scale.
        let widest = out.input_cost.scale().max(out.output_cost.scale()).max(
            out.cache_read_cost
                .scale()
                .max(out.cache_write_cost.scale())
                .max(out.reasoning_cost.scale()),
        );
        total.rescale(widest);
    }
    CostBreakdown {
        total_cost: total,
        ..out
    }
}

/// Python `str(Decimal)` for wire money (contract §2, Decimal-as-string).
/// rust_decimal's `Display` differs in two cases, both covered here:
/// zero collapses scale (`"0"` vs `"0.00"` — callers rescale zeros first,
/// see `calculate`), and tiny values never use `E` notation
/// (`"0.0000003"` vs `"3E-7"`). Rule ported from CPython: with
/// `adjusted = exponent + digits - 1`, plain notation applies when
/// `exponent >= 0` or `adjusted >= -6`; otherwise `d[.ddd]E±X`.
pub fn py_money_str(d: Decimal) -> String {
    let mut s = d.to_string();
    let negative = s.starts_with('-');
    if negative {
        s.remove(0);
    }
    let (int_part, frac_part) = match s.split_once('.') {
        Some((i, f)) => (i.to_string(), f.to_string()),
        None => (s.clone(), String::new()),
    };
    let digits_uns = format!("{int_part}{frac_part}");
    let digits = digits_uns.trim_start_matches('0');
    if digits.is_empty() {
        // Zero: scale already fixed by the caller (`calculate` rescales).
        let zeros = if frac_part.is_empty() {
            String::new()
        } else {
            format!(".{}", "0".repeat(frac_part.len()))
        };
        return format!("{}0{zeros}", if negative { "-" } else { "" });
    }
    let exp10 = -(frac_part.len() as i64);
    let adjusted = exp10 + digits.len() as i64 - 1;
    if exp10 >= 0 {
        return format!(
            "{}{digits}{}",
            if negative { "-" } else { "" },
            "0".repeat(exp10 as usize)
        );
    }
    if adjusted >= -6 {
        // Plain `0.xxx` / `x.xxx`: pad the integer side with leading zeros.
        let need = (-exp10) as usize;
        let padded = format!("{:0>width$}", digits, width = need.max(digits.len()));
        let split = padded.len() - need;
        let (head, tail) = padded.split_at(split);
        let head = if head.is_empty() { "0" } else { head };
        return format!("{}{}.{}", if negative { "-" } else { "" }, head, tail);
    }
    // Scientific: one leading digit, `E±X` (positive `E7`, negative `E-7`).
    let (lead, rest) = digits.split_at(1);
    let rest = rest.trim_end_matches('0');
    let mantissa = if rest.is_empty() {
        lead.to_string()
    } else {
        format!("{lead}.{rest}")
    };
    format!("{}{}E{adjusted}", if negative { "-" } else { "" }, mantissa)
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
                *slot = sat_mul_div(*pt, unit, Decimal::checked_mul);
            }
        }
    }
    prices
}

/// Static pricing-source pin for the ledger: `"models.dev"` when repository
/// pricing exists, otherwise `"registered-model"`. The repository timestamp
/// is deliberately not embedded here; `pricing_pin_owned` is the variant
/// that carries it.
pub fn pricing_pin(repo_updated_at: Option<&str>) -> Option<&'static str> {
    match repo_updated_at {
        Some(_) => Some("models.dev"), // full pin carries the row timestamp at the call site
        None => Some("registered-model"),
    }
}

/// Owned variant of `pricing_pin`: with repository pricing, the pin carries
/// the row timestamp (`models.dev:<ts>`).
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
        // Cache lines bill their own rates on the full cache counts (never 0
        // while the model quotes a cache price).
        assert_eq!(b.cache_read_cost, d("30") * d("0.25") / d("1000000"));
        assert_eq!(b.cache_write_cost, d("10") * d("0.5") / d("1000000"));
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

#[cfg(test)]
mod wire_format_tests {
    use super::*;

    #[test]
    fn py_money_str_matches_cpython() {
        // Zero keeps operand scale; tiny values use E-notation (probe-verified
        // against CPython `str(Decimal)`).
        let cases = [
            ("0", "0"),
            ("0.0", "0.0"),
            ("0.00", "0.00"),
            ("0.000", "0.000"),
            ("0.00015", "0.00015"),
            ("0.000015", "0.000015"),
            ("0.0000075", "0.0000075"),
            ("0.0000003", "3E-7"),
            ("0.00000025", "2.5E-7"),
            ("0.00000025", "2.5E-7"),
            ("0.0006625", "0.0006625"),
            ("10.24998975", "10.24998975"),
            ("150.0", "150.0"),
            ("15.00", "15.00"),
            ("100", "100"),
        ];
        for (raw, want) in cases {
            let d: Decimal = raw.parse().unwrap();
            assert_eq!(py_money_str(d), want, "raw={raw}");
        }
    }
}
