//! Oracle differential: precomputed Python `calculate` vectors
//! (`tests/vectors/costing.json`, 24 vectors over 6 token shapes × 4 price
//! sets). Numeric AND wire-string equality — Rust `to_string` must match
//! Python `str()` exactly (verified 0 diffs across all vectors/fields).

use rust_decimal::Decimal;
use s1_gateway::costing::{calculate, is_priced, PriceSet, UsageTokens};
use std::str::FromStr;

fn dec(s: &str) -> Decimal {
    Decimal::from_str(s).unwrap()
}

#[test]
fn costing_matches_python_oracle_on_all_vectors() {
    let raw = include_str!("vectors/costing.json");
    let vecs: Vec<serde_json::Value> = serde_json::from_str(raw).unwrap();
    assert!(!vecs.is_empty());
    for v in &vecs {
        let t = v["tokens"].as_array().unwrap();
        let p = v["prices"].as_array().unwrap();
        let get = |a: &Vec<serde_json::Value>, i: usize| a[i].as_i64().unwrap();
        let tokens = UsageTokens {
            prompt: get(t, 0),
            completion: get(t, 1),
            cache_read: get(t, 2),
            cache_write: get(t, 3),
            reasoning: get(t, 4),
        };
        // prices in the vector file are numbers; parse via string round-trip.
        let pr = |i: usize| dec(&p[i].to_string());
        let prices = PriceSet {
            input: pr(0),
            output: pr(1),
            cache_read: pr(2),
            cache_write: pr(3),
            reasoning: pr(4),
        };
        let b = calculate(&tokens, &prices);
        for (field, got) in [
            ("input_cost", b.input_cost),
            ("output_cost", b.output_cost),
            ("cache_read_cost", b.cache_read_cost),
            ("cache_write_cost", b.cache_write_cost),
            ("reasoning_cost", b.reasoning_cost),
            ("total_cost", b.total_cost),
        ] {
            let want = dec(v[field].as_str().unwrap_or(&v[field].to_string()));
            assert_eq!(got, want, "tokens={t:?} prices={p:?} field={field}");
            // Wire-format parity: exact string match with Python str().
            assert_eq!(
                s1_gateway::costing::py_money_str(got),
                v[field].as_str().unwrap_or(&v[field].to_string()),
                "wire str tokens={t:?} prices={p:?} field={field}"
            );
        }
        assert_eq!(is_priced(&prices), v["priced"].as_bool().unwrap());
    }
}

#[test]
fn micros_matches_python_to_micros() {
    let raw = include_str!("vectors/micros.json");
    let vecs: Vec<serde_json::Value> = serde_json::from_str(raw).unwrap();
    for v in &vecs {
        let got = match &v["in"] {
            serde_json::Value::Null => s1_gateway::limits::to_micros_str(None),
            serde_json::Value::Number(n) => s1_gateway::limits::to_micros_str(Some(&n.to_string())),
            serde_json::Value::String(s) => s1_gateway::limits::to_micros_str(Some(s)),
            _ => 0,
        };
        assert_eq!(got, v["out"].as_i64().unwrap(), "input={:?}", v["in"]);
    }
}
