//! Reservation-protocol port of `services/gateway/limits.py`.
//!
//! Fixed epoch-aligned Valkey baskets, micro-USD integer counters, per-request
//! reservation slots, overbudget trip flag, and the EXACT fail polarity:
//! - rate windows unreadable → fail OPEN
//! - spend counters unreadable → fail OPEN (nothing to enforce against)
//! - readable spend + estimate over cap → deny 403, reservation rolled back
//! - post-call reconciliation can only move counters, never deny; over-cap
//!   actuals trip the overbudget flag (Valkey-only, TTL to UTC midnight)

use crate::{
    providers::{KeyContext, ModelPermission},
    store::Cache,
};
use chrono::{DateTime, Datelike, TimeZone, Utc};
use rust_decimal::prelude::ToPrimitive;
use rust_decimal::Decimal;

pub const SECTION: &str = "apilim";
pub const MICROS_PER_USD: i64 = 1_000_000;
pub const DAILY_TTL: u64 = 2 * 86400;
pub const MONTHLY_TTL: u64 = 40 * 86400;
pub const RESERVATION_TTL: u64 = 3600;

fn window_secs(dimension: &str) -> u64 {
    match dimension {
        "rpm" | "tpm" => 60,
        "rph" => 3600,
        "rpd" | "tpd" => 86400,
        _ => 60,
    }
}

fn vkey(identifier: &str) -> String {
    format!("tollma:{SECTION}:{identifier}")
}

fn bucket(epoch: i64, window: u64) -> i64 {
    epoch / window as i64
}

fn window_key(
    key_id: &str,
    dimension: &str,
    epoch: i64,
    window: u64,
    scope: Option<&str>,
) -> String {
    let prefix = scope.map(|s| format!("{s}:")).unwrap_or_default();
    vkey(&format!(
        "{key_id}:{prefix}{dimension}:{}",
        bucket(epoch, window)
    ))
}

fn model_scope(provider_id: &str, model_id: &str) -> String {
    format!("model:{provider_id}:{model_id}")
}

fn period_index(days: Option<i64>, now: &DateTime<Utc>) -> String {
    match days {
        Some(d) if d > 0 => (now.timestamp() / (d * 86400)).to_string(),
        _ => "all".to_string(),
    }
}

fn period_ttl(days: Option<i64>) -> Option<u64> {
    match days {
        Some(d) if d > 0 => Some(d as u64 * 86400),
        _ => None,
    }
}

pub fn spend_key(key_id: &str, days: Option<i64>, now: &DateTime<Utc>) -> String {
    vkey(&format!("{key_id}:spend:{}", period_index(days, now)))
}
pub fn daily_spend_key(key_id: &str, now: &DateTime<Utc>) -> String {
    vkey(&format!("{key_id}:spend:d:{}", now.format("%Y-%m-%d")))
}
pub fn monthly_spend_key(key_id: &str, now: &DateTime<Utc>) -> String {
    vkey(&format!("{key_id}:spend:m:{}", now.format("%Y-%m")))
}
pub fn model_spend_key(
    key_id: &str,
    provider_id: &str,
    model_id: &str,
    days: Option<i64>,
    now: &DateTime<Utc>,
) -> String {
    vkey(&format!(
        "{key_id}:{}:spend:{}",
        model_scope(provider_id, model_id),
        period_index(days, now)
    ))
}
pub fn org_spend_key(org_id: &str) -> String {
    vkey(&format!("{org_id}:org-spend"))
}
pub fn reservation_key(
    key_id: &str,
    provider_id: &str,
    model_id: &str,
    request_id: Option<&str>,
) -> String {
    match request_id {
        Some(r) => vkey(&format!("{key_id}:reserve:{provider_id}:{model_id}:{r}")),
        None => vkey(&format!("{key_id}:reserve:{provider_id}:{model_id}")),
    }
}
pub fn overbudget_key(key_id: &str) -> String {
    vkey(&format!("{key_id}:overbudget"))
}

fn retry_after(epoch: i64, window: u64) -> u64 {
    std::cmp::max(1, window as i64 - epoch % window as i64) as u64
}

pub(crate) fn seconds_until_utc_day_end(now: &DateTime<Utc>) -> u64 {
    // m6: saturating fallback (86400) instead of unwrap; UTC conversion is
    // infallible in practice.
    let tomorrow = now
        .date_naive()
        .succ_opt()
        .unwrap_or_else(|| now.date_naive() + chrono::Days::new(1));
    let midnight = Utc
        .from_local_datetime(&tomorrow.into())
        .single()
        .unwrap_or_else(|| *now + chrono::Duration::days(1));
    std::cmp::max(1, (midnight - *now).num_seconds()) as u64
}

pub(crate) fn seconds_until_utc_month_end(now: &DateTime<Utc>) -> u64 {
    // m6-style fallback (mirrors the day-end `unwrap_or_else` above): ~31d
    // when the calendar math is unreachable in practice — never panics.
    let (y, m) = (now.year(), now.month());
    let (ny, nm) = if m == 12 { (y + 1, 1) } else { (y, m + 1) };
    let first = chrono::NaiveDate::from_ymd_opt(ny, nm, 1)
        .and_then(|d| d.and_hms_opt(0, 0, 0))
        .and_then(|dt| Utc.from_local_datetime(&dt).single())
        .unwrap_or_else(|| *now + chrono::Duration::days(31));
    std::cmp::max(1, (first - *now).num_seconds()) as u64
}

/// USD → micro-USD, rounded UP so an estimate never under-reserves.
/// Unparsable → 0 (logged in Python; here: silent 0, same value).
pub fn to_micros(amount: Option<&Decimal>) -> i64 {
    let Some(a) = amount else { return 0 };
    let micros = *a * Decimal::from(MICROS_PER_USD);
    micros.ceil().to_i64().unwrap_or(0).max(0)
}

pub fn to_micros_str(amount: Option<&str>) -> i64 {
    match amount {
        None | Some("") => 0,
        Some(s) => s
            .parse::<Decimal>()
            .ok()
            .as_ref()
            .map(|d| to_micros(Some(d)))
            .unwrap_or(0),
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LimitsDecision {
    pub allowed: bool,
    pub reason: Option<String>,
    pub retry_after: Option<u64>,
    pub status_code: u16,
}

impl LimitsDecision {
    pub fn allow() -> Self {
        Self {
            allowed: true,
            reason: None,
            retry_after: None,
            status_code: 200,
        }
    }
    pub fn deny(reason: &str, retry_after: Option<u64>, status: u16) -> Self {
        Self {
            allowed: false,
            reason: Some(reason.into()),
            retry_after,
            status_code: status,
        }
    }
}

/// Increments issued during one check; rolled back if any dimension denies.
struct Applied {
    items: Vec<(String, i64)>,
}

impl Applied {
    fn new() -> Self {
        Self { items: vec![] }
    }
    async fn incr<C: Cache>(
        &mut self,
        cache: &C,
        key: &str,
        amount: i64,
        ttl: Option<u64>,
    ) -> Option<i64> {
        if amount == 0 {
            return read_counter(cache, key).await;
        }
        match cache.incr_by(key, amount, ttl).await {
            Some(v) => {
                self.items.push((key.into(), amount));
                Some(v)
            }
            None => None,
        }
    }
    fn add(&mut self, key: &str, amount: i64) {
        self.items.push((key.into(), amount));
    }
    async fn rollback<C: Cache>(&mut self, cache: &C) {
        while let Some((key, amount)) = self.items.pop() {
            cache.incr_by(&key, -amount, None).await;
        }
    }
}

async fn read_counter<C: Cache>(cache: &C, key: &str) -> Option<i64> {
    cache.get(key).await?.parse::<i64>().ok()
}

#[allow(clippy::too_many_arguments)]
async fn check_window<C: Cache>(
    applied: &mut Applied,
    cache: &C,
    key: &str,
    limit: Option<i64>,
    amount: i64,
    window: u64,
    reason: &str,
    epoch: i64,
) -> Option<LimitsDecision> {
    let limit = limit?;
    if limit <= 0 {
        return Some(LimitsDecision::deny(
            reason,
            Some(retry_after(epoch, window)),
            429,
        ));
    }
    if amount == 0 {
        return None; // nothing to add; an existing counter can only be at the limit
    }
    match applied.incr(cache, key, amount, Some(window)).await {
        None => None, // counter unavailable: fail open
        Some(v) if v > limit => Some(LimitsDecision::deny(
            reason,
            Some(retry_after(epoch, window)),
            429,
        )),
        _ => None,
    }
}

async fn reserve_money<C: Cache>(
    applied: &mut Applied,
    cache: &C,
    key: &str,
    amount: i64,
    limit: i64,
) -> Option<bool> {
    if amount <= 0 {
        // Unreadable: fail open (nothing to enforce against).
        return read_counter(cache, key).await.map(|cur| cur <= limit);
    }
    match cache.incr_by(key, amount, None).await {
        Some(new_value) => {
            if new_value > limit {
                cache.incr_by(key, -amount, None).await; // give back our reservation
                Some(false)
            } else {
                applied.add(key, amount);
                Some(true)
            }
        }
        None => read_counter(cache, key)
            .await
            .map(|cur| cur + amount <= limit),
    }
}

async fn check_money<C: Cache>(
    applied: &mut Applied,
    cache: &C,
    key: &str,
    limit: Option<&Decimal>,
    amount: i64,
    reason: &str,
    retry_after: Option<u64>,
) -> Option<LimitsDecision> {
    let limit = limit?;
    match reserve_money(applied, cache, key, amount, to_micros(Some(limit))).await {
        Some(false) => Some(LimitsDecision::deny(reason, retry_after, 403)),
        _ => None,
    }
}

fn model_override<'a>(
    ctx: &'a KeyContext,
    provider_id: &str,
    model_id: &str,
) -> Option<&'a ModelPermission> {
    ctx.model_override(provider_id, model_id)
}

#[allow(clippy::too_many_arguments)]
async fn evaluate<C: Cache>(
    cache: &C,
    ctx: &KeyContext,
    now: &DateTime<Utc>,
    provider_id: &str,
    model_id: &str,
    tokens: i64,
    cost_micros: i64,
    applied: &mut Applied,
    org_max_spend: Option<&Decimal>,
) -> Option<LimitsDecision> {
    let epoch = now.timestamp();
    for reason in ["rpm", "rph", "rpd"] {
        let window = window_secs(reason);
        let key = window_key(&ctx.key_id, reason, epoch, window, None);
        let limit = match reason {
            "rpm" => ctx.policy.rpm,
            "rph" => ctx.policy.rph,
            "rpd" => ctx.policy.rpd,
            _ => None,
        };
        if let Some(d) = check_window(applied, cache, &key, limit, 1, window, reason, epoch).await {
            return Some(d);
        }
    }
    for reason in ["tpm", "tpd"] {
        let window = window_secs(reason);
        let key = window_key(&ctx.key_id, reason, epoch, window, None);
        let limit = if reason == "tpm" {
            ctx.policy.tpm
        } else {
            ctx.policy.tpd
        };
        if let Some(d) =
            check_window(applied, cache, &key, limit, tokens, window, reason, epoch).await
        {
            return Some(d);
        }
    }
    let ov = model_override(ctx, provider_id, model_id);
    if let Some(o) = ov {
        let scope = model_scope(provider_id, model_id);
        for (dim, amount, reason) in [("rpm", 1, "model_rpm"), ("tpm", tokens, "model_tpm")] {
            let window = window_secs(dim);
            let key = window_key(&ctx.key_id, dim, epoch, window, Some(&scope));
            let limit = if dim == "rpm" { o.rpm } else { o.tpm };
            if let Some(d) =
                check_window(applied, cache, &key, limit, amount, window, reason, epoch).await
            {
                return Some(d);
            }
        }
    }
    let key_id = ctx.key_id.clone();
    if let Some(d) = check_money(
        applied,
        cache,
        &daily_spend_key(&key_id, now),
        ctx.policy.daily_spend_limit.as_ref(),
        cost_micros,
        "daily_spend",
        Some(seconds_until_utc_day_end(now)),
    )
    .await
    {
        return Some(d);
    }
    if let Some(d) = check_money(
        applied,
        cache,
        &monthly_spend_key(&key_id, now),
        ctx.policy.monthly_spend_limit.as_ref(),
        cost_micros,
        "monthly_spend",
        Some(seconds_until_utc_month_end(now)),
    )
    .await
    {
        return Some(d);
    }
    if let Some(d) = check_money(
        applied,
        cache,
        &spend_key(&key_id, ctx.policy.budget_reset_days, now),
        ctx.policy.max_budget_usd.as_ref(),
        cost_micros,
        "budget",
        None,
    )
    .await
    {
        return Some(d);
    }
    if let Some(o) = ov {
        if o.max_budget.is_some() {
            if let Some(d) = check_money(
                applied,
                cache,
                &model_spend_key(
                    &key_id,
                    provider_id,
                    model_id,
                    ctx.policy.budget_reset_days,
                    now,
                ),
                o.max_budget.as_ref(),
                cost_micros,
                "model_budget",
                None,
            )
            .await
            {
                return Some(d);
            }
        }
    }
    if let Some(org_id) = &ctx.org_id {
        if let Some(d) = check_money(
            applied,
            cache,
            &org_spend_key(org_id),
            org_max_spend,
            cost_micros,
            "org_budget",
            None,
        )
        .await
        {
            return Some(d);
        }
    }
    None
}

pub async fn is_overbudget<C: Cache>(cache: &C, ctx: &KeyContext) -> bool {
    cache.get(&overbudget_key(&ctx.key_id)).await.is_some()
}

pub async fn flag_overbudget<C: Cache>(
    cache: &C,
    ctx: &KeyContext,
    reason: &str,
    now: &DateTime<Utc>,
) {
    let payload = serde_json::json!({"reason": reason}).to_string();
    cache
        .set(
            &overbudget_key(&ctx.key_id),
            &payload,
            Some(seconds_until_utc_day_end(now)),
        )
        .await;
    tracing::warn!(key_id = %ctx.key_id, %reason, "key over budget; requests denied until daily reset");
}

async fn stash_reservation<C: Cache>(
    cache: &C,
    ctx: &KeyContext,
    provider_id: &str,
    model_id: &str,
    tokens: i64,
    cost_micros: i64,
    request_id: Option<&str>,
) {
    let payload = serde_json::json!({"tokens": tokens, "cost_micros": cost_micros}).to_string();
    cache
        .set(
            &reservation_key(&ctx.key_id, provider_id, model_id, request_id),
            &payload,
            Some(RESERVATION_TTL),
        )
        .await;
}

/// Pop the request's reservation. Returns `((tokens, cost_micros), found)`:
/// `found` distinguishes "nothing reserved" from a legitimately 0/0 slot so
/// callers can prove a refund happened exactly once (Python returns bare
/// `(0, 0)` on a miss, `limits.py:783-795`).
async fn pop_reservation<C: Cache>(
    cache: &C,
    ctx: &KeyContext,
    provider_id: &str,
    model_id: &str,
    request_id: Option<&str>,
) -> ((i64, i64), bool) {
    let key = reservation_key(&ctx.key_id, provider_id, model_id, request_id);
    // Atomic fetch-and-delete (Python `_pop_reservation` GETDEL): one round
    // trip, so a concurrent settle and refund can never both pop the slot.
    let data: Option<serde_json::Value> = cache
        .getdel(&key)
        .await
        .and_then(|s| serde_json::from_str(&s).ok());
    match data {
        Some(v) => (
            (
                v.get("tokens").and_then(|t| t.as_i64()).unwrap_or(0),
                v.get("cost_micros").and_then(|t| t.as_i64()).unwrap_or(0),
            ),
            true,
        ),
        None => ((0, 0), false),
    }
}

async fn apply_delta<C: Cache>(cache: &C, key: &str, delta: i64, ttl: Option<u64>) {
    if delta == 0 {
        return;
    }
    if delta > 0 {
        cache.incr_by(key, delta, ttl).await;
        return;
    }
    if let Some(v) = cache.incr_by(key, delta, None).await {
        if v < 0 {
            // m2: clamp at zero WITHOUT touching the window TTL
            // (`_set_counter_zero` keepttl parity).
            cache.set_keep_ttl(key, "0").await;
        }
    }
}

async fn post_call_budget_check<C: Cache>(
    cache: &C,
    ctx: &KeyContext,
    now: &DateTime<Utc>,
    provider_id: &str,
    model_id: &str,
    ov: Option<&ModelPermission>,
    org_max_spend: Option<&Decimal>,
) {
    let mut candidates: Vec<(&str, String, Option<&Decimal>)> = vec![
        (
            "budget",
            spend_key(&ctx.key_id, ctx.policy.budget_reset_days, now),
            ctx.policy.max_budget_usd.as_ref(),
        ),
        (
            "daily_spend",
            daily_spend_key(&ctx.key_id, now),
            ctx.policy.daily_spend_limit.as_ref(),
        ),
        (
            "monthly_spend",
            monthly_spend_key(&ctx.key_id, now),
            ctx.policy.monthly_spend_limit.as_ref(),
        ),
    ];
    let model_key;
    if let Some(o) = ov {
        if o.max_budget.is_some() {
            model_key = model_spend_key(
                &ctx.key_id,
                provider_id,
                model_id,
                ctx.policy.budget_reset_days,
                now,
            );
            candidates.push(("model_budget", model_key, o.max_budget.as_ref()));
        }
    }
    let org_key;
    if let Some(org_id) = &ctx.org_id {
        org_key = org_spend_key(org_id);
        candidates.push(("org_budget", org_key, org_max_spend));
    }
    let wanted: Vec<(&str, String, &Decimal)> = candidates
        .into_iter()
        .filter_map(|(reason, key, limit)| limit.map(|l| (reason, key, l)))
        .collect();
    if wanted.is_empty() {
        return;
    }
    let keys: Vec<String> = wanted.iter().map(|(_, key, _)| key.clone()).collect();
    let currents = cache.read_many(&keys).await;
    for (i, (reason, key, limit)) in wanted.iter().enumerate() {
        // Unreadable counter: nothing to enforce (fail open).
        let cur = match &currents {
            Some(values) => values.get(i).copied().flatten(),
            None => read_counter(cache, key).await, // degraded: identical per-key reads
        };
        let Some(cur) = cur else { continue };
        if cur > to_micros(Some(limit)) {
            flag_overbudget(cache, ctx, reason, now).await;
            return;
        }
    }
}

/// `check_request`: check every limit and reserve the estimate. Never raises; fails open.
#[allow(clippy::too_many_arguments)]
pub async fn check_request<C: Cache>(
    cache: &C,
    ctx: &KeyContext,
    provider_id: &str,
    model_id: &str,
    estimated_tokens: i64,
    estimated_cost: &Decimal,
    request_id: Option<&str>,
    org_max_spend: Option<&Decimal>,
    now: &DateTime<Utc>,
) -> LimitsDecision {
    if is_overbudget(cache, ctx).await {
        return LimitsDecision::deny("budget", None, 403);
    }
    let tokens = estimated_tokens.max(0);
    let cost_micros = to_micros(Some(estimated_cost));
    let mut applied = Applied::new();
    let denial = evaluate(
        cache,
        ctx,
        now,
        provider_id,
        model_id,
        tokens,
        cost_micros,
        &mut applied,
        org_max_spend,
    )
    .await;
    match denial {
        Some(d) => {
            applied.rollback(cache).await;
            d
        }
        None => {
            stash_reservation(
                cache,
                ctx,
                provider_id,
                model_id,
                tokens,
                cost_micros,
                request_id,
            )
            .await;
            LimitsDecision::allow()
        }
    }
    // Note: Python wraps the whole body in try/except → fail open. Our
    // `Cache` impls never raise (transport errors → None), which is the same
    // guarantee at the type level.
}

/// `record_usage`: reconcile the reservation with actuals. Never raises.
/// Returns whether a reservation was found (and therefore reconciled): the
/// 0/0 refund path uses it to prove exactly-once release; callers that only
/// settle normally ignore it.
#[allow(clippy::too_many_arguments)]
pub async fn record_usage<C: Cache>(
    cache: &C,
    ctx: &KeyContext,
    tokens: i64,
    cost: &Decimal,
    provider_id: &str,
    model_id: &str,
    request_id: Option<&str>,
    org_max_spend: Option<&Decimal>,
    now: &DateTime<Utc>,
) -> bool {
    let actual_tokens = tokens.max(0);
    let actual_micros = to_micros(Some(cost));
    let ((reserved_tokens, reserved_micros), had_reservation) =
        pop_reservation(cache, ctx, provider_id, model_id, request_id).await;
    let delta_tokens = actual_tokens - reserved_tokens;
    let delta_micros = actual_micros - reserved_micros;
    let epoch = now.timestamp();
    // One pipeline for every reconciliation delta (Python `record_usage`):
    // positive deltas carry their window TTL, negative ones never do.
    let mut items: Vec<(String, i64, Option<u64>)> = vec![];
    let mut add = |key: String, delta: i64, ttl: Option<u64>| {
        if delta != 0 {
            items.push((key, delta, if delta > 0 { ttl } else { None }));
        }
    };
    if delta_tokens != 0 {
        if ctx.policy.tpm.is_some() {
            add(
                window_key(&ctx.key_id, "tpm", epoch, 60, None),
                delta_tokens,
                Some(60),
            );
        }
        if ctx.policy.tpd.is_some() {
            add(
                window_key(&ctx.key_id, "tpd", epoch, 86400, None),
                delta_tokens,
                Some(86400),
            );
        }
    }
    let ov = model_override(ctx, provider_id, model_id).cloned();
    if delta_tokens != 0 {
        if let Some(o) = &ov {
            if o.tpm.is_some() {
                let scope = model_scope(provider_id, model_id);
                add(
                    window_key(&ctx.key_id, "tpm", epoch, 60, Some(&scope)),
                    delta_tokens,
                    Some(60),
                );
            }
        }
    }
    if delta_micros != 0 {
        if ctx.policy.max_budget_usd.is_some() {
            add(
                spend_key(&ctx.key_id, ctx.policy.budget_reset_days, now),
                delta_micros,
                period_ttl(ctx.policy.budget_reset_days),
            );
        }
        if ctx.policy.daily_spend_limit.is_some() {
            add(
                daily_spend_key(&ctx.key_id, now),
                delta_micros,
                Some(DAILY_TTL),
            );
        }
        if ctx.policy.monthly_spend_limit.is_some() {
            add(
                monthly_spend_key(&ctx.key_id, now),
                delta_micros,
                Some(MONTHLY_TTL),
            );
        }
        if let Some(o) = &ov {
            if o.max_budget.is_some() {
                add(
                    model_spend_key(
                        &ctx.key_id,
                        provider_id,
                        model_id,
                        ctx.policy.budget_reset_days,
                        now,
                    ),
                    delta_micros,
                    period_ttl(ctx.policy.budget_reset_days),
                );
            }
        }
        if let Some(org_id) = &ctx.org_id {
            add(org_spend_key(org_id), delta_micros, None);
        }
    }
    if !items.is_empty() {
        match cache.incr_many(&items).await {
            Some(values) => {
                // One round-trip clamp of counters over-refunded below zero.
                let zeros: Vec<String> = items
                    .iter()
                    .zip(values)
                    .filter(|((_, delta, _), value)| *delta < 0 && value.is_some_and(|v| v < 0))
                    .map(|((key, _, _), _)| key.clone())
                    .collect();
                cache.set_many_zero(&zeros).await;
            }
            None => {
                // Degraded path: identical per-key deltas (Python fallback).
                for (key, delta, ttl) in &items {
                    apply_delta(cache, key, *delta, *ttl).await;
                }
            }
        }
    }
    post_call_budget_check(
        cache,
        ctx,
        now,
        provider_id,
        model_id,
        ov.as_ref(),
        org_max_spend,
    )
    .await;
    had_reservation
}

pub async fn current_spend<C: Cache>(cache: &C, ctx: &KeyContext, now: &DateTime<Utc>) -> Decimal {
    match read_counter(
        cache,
        &spend_key(&ctx.key_id, ctx.policy.budget_reset_days, now),
    )
    .await
    {
        // Scale-6 like Python `Decimal(micros) * Decimal("0.000001")`: keeps
        // `str()` byte-identical for `/v1/me` (`service.py:313`).
        Some(micros) => Decimal::new(micros, 6),
        None => Decimal::ZERO,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::store::MemoryCache;
    use rust_decimal::Decimal;
    use std::str::FromStr;

    fn ctx_with(policy: crate::providers::KeyPolicy) -> KeyContext {
        KeyContext {
            key_id: "k1".into(),
            user_id: "u1".into(),
            name: "t".into(),
            key_prefix: "sk-t".into(),
            enabled: true,
            expires_at: None,
            policy,
            org_id: None,
            model_permissions: vec![],
            allow_rules: vec![],
            deny_rules: vec![],
            owner_is_active: true,
            owner_is_deleted: false,
            owner_pending_deletion: false,
            org_max_spend_usd: None,
        }
    }
    fn now() -> DateTime<Utc> {
        Utc::now()
    }

    #[test]
    fn micros_rounds_up_never_under_reserves() {
        assert_eq!(to_micros_str(Some("12.50")), 12_500_000);
        assert_eq!(to_micros_str(Some("0.0000001")), 1); // ceil, not floor
        assert_eq!(to_micros_str(Some("0.0000005")), 1);
        assert_eq!(to_micros_str(Some("1.9999999")), 2_000_000);
        assert_eq!(to_micros_str(None), 0);
        assert_eq!(to_micros_str(Some("abc")), 0);
    }

    #[tokio::test]
    async fn rpm_denies_429_with_retry_after_and_rolls_back_spend() {
        let c = MemoryCache::new();
        let ctx = ctx_with(crate::providers::KeyPolicy {
            rpm: Some(1),
            max_budget_usd: Some(Decimal::from_str("100").unwrap()),
            ..Default::default()
        });
        let d1 = check_request(
            &c,
            &ctx,
            "p",
            "m",
            10,
            &Decimal::from_str("1").unwrap(),
            Some("r1"),
            None,
            &now(),
        )
        .await;
        assert!(d1.allowed);
        let d2 = check_request(
            &c,
            &ctx,
            "p",
            "m",
            10,
            &Decimal::from_str("1").unwrap(),
            Some("r2"),
            None,
            &now(),
        )
        .await;
        assert!(!d2.allowed);
        assert_eq!(d2.reason.as_deref(), Some("rpm"));
        assert_eq!(d2.status_code, 429);
        assert!(d2.retry_after.unwrap_or(0) >= 1);
        // Rolled back: spend counter holds only the first reservation.
        assert_eq!(
            current_spend(&c, &ctx, &now()).await,
            Decimal::from_str("1").unwrap()
        );
    }

    #[tokio::test]
    async fn budget_denies_403_when_readable() {
        let c = MemoryCache::new();
        let ctx = ctx_with(crate::providers::KeyPolicy {
            max_budget_usd: Some(Decimal::from_str("5").unwrap()),
            ..Default::default()
        });
        let d = check_request(
            &c,
            &ctx,
            "p",
            "m",
            0,
            &Decimal::from_str("10").unwrap(),
            Some("r1"),
            None,
            &now(),
        )
        .await;
        assert!(!d.allowed);
        assert_eq!(d.reason.as_deref(), Some("budget"));
        assert_eq!(d.status_code, 403);
    }

    #[tokio::test]
    async fn org_cap_is_strictly_over_the_limit_and_none_never_denies() {
        let c = MemoryCache::new();
        let ctx = KeyContext {
            org_id: Some("o1".into()),
            ..ctx_with(crate::providers::KeyPolicy::default())
        };
        // No cap: a huge estimate never denies on the org dimension.
        let d = check_request(
            &c,
            &ctx,
            "p",
            "m",
            0,
            &Decimal::from_str("999").unwrap(),
            Some("r0"),
            None,
            &now(),
        )
        .await;
        assert!(d.allowed);
        // At the limit (spent 0 + estimate == cap) is allowed: the deny is
        // strictly `spent + estimate > limit`, never `>=`.
        let cap = Decimal::from_str("10").unwrap();
        let d = check_request(
            &c,
            &ctx,
            "p",
            "m",
            0,
            &Decimal::from_str("10").unwrap(),
            Some("r1"),
            Some(&cap),
            &now(),
        )
        .await;
        assert!(d.allowed);
        // One micro over the cap → deny 403 org_budget.
        let d = check_request(
            &c,
            &ctx,
            "p",
            "m",
            0,
            &Decimal::from_str("0.000001").unwrap(),
            Some("r2"),
            Some(&cap),
            &now(),
        )
        .await;
        assert!(!d.allowed);
        assert_eq!(d.reason.as_deref(), Some("org_budget"));
        assert_eq!(d.status_code, 403);
    }

    #[tokio::test]
    async fn model_permission_override_keys_on_row_uuid_not_label() {
        use crate::providers::ModelPermission;
        let c = MemoryCache::new();
        let provider = "44444444-4444-4444-8444-444444444444";
        let model = "55555555-5555-4555-8555-555555555555";
        let mut ctx = ctx_with(crate::providers::KeyPolicy::default());
        ctx.model_permissions = vec![ModelPermission {
            provider_id: Some(provider.into()),
            model_id: Some(model.into()),
            enabled: true,
            rpm: Some(1),
            ..Default::default()
        }];
        // Canonical row UUIDs match the override: second check denies.
        assert!(
            check_request(
                &c,
                &ctx,
                provider,
                model,
                0,
                &Decimal::ZERO,
                Some("r1"),
                None,
                &now()
            )
            .await
            .allowed
        );
        let d = check_request(
            &c,
            &ctx,
            provider,
            model,
            0,
            &Decimal::ZERO,
            Some("r2"),
            None,
            &now(),
        )
        .await;
        assert!(!d.allowed);
        assert_eq!(d.reason.as_deref(), Some("model_rpm"));
        // A display label never matches the UUID-keyed row (separate scope).
        let d = check_request(
            &c,
            &ctx,
            "default",
            "m",
            0,
            &Decimal::ZERO,
            Some("r3"),
            None,
            &now(),
        )
        .await;
        assert!(d.allowed);
    }

    #[tokio::test]
    async fn record_usage_reconciles_delta_and_flags_overbudget() {
        let c = MemoryCache::new();
        let ctx = ctx_with(crate::providers::KeyPolicy {
            max_budget_usd: Some(Decimal::from_str("5").unwrap()),
            ..Default::default()
        });
        let d = check_request(
            &c,
            &ctx,
            "p",
            "m",
            10,
            &Decimal::from_str("4").unwrap(),
            Some("r1"),
            None,
            &now(),
        )
        .await;
        assert!(d.allowed);
        // Actuals land over the cap → counters move, flag trips.
        record_usage(
            &c,
            &ctx,
            10,
            &Decimal::from_str("6").unwrap(),
            "p",
            "m",
            Some("r1"),
            None,
            &now(),
        )
        .await;
        assert_eq!(
            current_spend(&c, &ctx, &now()).await,
            Decimal::from_str("6").unwrap()
        );
        assert!(is_overbudget(&c, &ctx).await);
        let d2 = check_request(
            &c,
            &ctx,
            "p",
            "m",
            0,
            &Decimal::ZERO,
            Some("r2"),
            None,
            &now(),
        )
        .await;
        assert!(!d2.allowed);
        assert_eq!(d2.status_code, 403);
    }

    /// Delegating cache that refuses the batch primitives: exercises the
    /// degraded per-key path (Python fallback) over identical MemoryCache state.
    #[derive(Clone)]
    struct NoBatch(MemoryCache);

    #[async_trait::async_trait]
    impl Cache for NoBatch {
        async fn get(&self, key: &str) -> Option<String> {
            self.0.get(key).await
        }
        async fn getdel(&self, key: &str) -> Option<String> {
            self.0.getdel(key).await
        }
        async fn incr_by(&self, key: &str, amount: i64, ttl_secs: Option<u64>) -> Option<i64> {
            self.0.incr_by(key, amount, ttl_secs).await
        }
        async fn incr_many(&self, _: &[(String, i64, Option<u64>)]) -> Option<Vec<Option<i64>>> {
            None
        }
        async fn read_many(&self, _: &[String]) -> Option<Vec<Option<i64>>> {
            None
        }
        async fn set_many_zero(&self, keys: &[String]) {
            for key in keys {
                self.0.set_keep_ttl(key, "0").await;
            }
        }
        async fn set_nx(&self, key: &str, value: &str, ttl_secs: u64) -> Option<bool> {
            self.0.set_nx(key, value, ttl_secs).await
        }
        async fn set(&self, key: &str, value: &str, ttl_secs: Option<u64>) {
            self.0.set(key, value, ttl_secs).await
        }
        async fn set_keep_ttl(&self, key: &str, value: &str) {
            self.0.set_keep_ttl(key, value).await
        }
        async fn del(&self, key: &str) {
            self.0.del(key).await
        }
        async fn ping(&self) -> bool {
            self.0.ping().await
        }
    }

    /// One reserve+settle flow; returns (budget spend, tpm window, daily spend).
    async fn reserve_settle<C: Cache>(c: &C) -> (Decimal, Option<i64>, Option<i64>) {
        let ctx = ctx_with(crate::providers::KeyPolicy {
            tpm: Some(1000),
            max_budget_usd: Some(Decimal::from(5)),
            daily_spend_limit: Some(Decimal::from(10)),
            ..Default::default()
        });
        let now = now();
        let d = check_request(
            c,
            &ctx,
            "p",
            "m",
            100,
            &Decimal::from(4),
            Some("r1"),
            None,
            &now,
        )
        .await;
        assert!(d.allowed);
        assert!(
            record_usage(
                c,
                &ctx,
                50,
                &Decimal::from(2),
                "p",
                "m",
                Some("r1"),
                None,
                &now
            )
            .await
        );
        let epoch = now.timestamp();
        (
            current_spend(c, &ctx, &now).await,
            read_counter(c, &window_key(&ctx.key_id, "tpm", epoch, 60, None)).await,
            read_counter(c, &daily_spend_key(&ctx.key_id, &now)).await,
        )
    }

    #[tokio::test]
    async fn reconciliation_batch_matches_per_key_fallback() {
        let batched = reserve_settle(&MemoryCache::new()).await;
        let fallback = reserve_settle(&NoBatch(MemoryCache::new())).await;
        assert_eq!(batched, (Decimal::from(2), Some(50), Some(2_000_000)));
        assert_eq!(batched, fallback, "pipeline and degraded path must agree");
    }

    #[tokio::test]
    async fn over_refund_clamps_at_zero_in_both_paths() {
        async fn clamp_flow<C: Cache>(c: &C) -> Option<i64> {
            let ctx = ctx_with(crate::providers::KeyPolicy {
                max_budget_usd: Some(Decimal::from(10)),
                ..Default::default()
            });
            let now = now();
            let d = check_request(
                c,
                &ctx,
                "p",
                "m",
                0,
                &Decimal::from(4),
                Some("r1"),
                None,
                &now,
            )
            .await;
            assert!(d.allowed);
            // Counter dropped below the reservation (another writer): the
            // refund must clamp at zero, never go negative.
            let key = spend_key(&ctx.key_id, ctx.policy.budget_reset_days, &now);
            c.set(&key, "1", None).await;
            record_usage(c, &ctx, 0, &Decimal::ZERO, "p", "m", Some("r1"), None, &now).await;
            read_counter(c, &key).await
        }
        assert_eq!(clamp_flow(&MemoryCache::new()).await, Some(0));
        assert_eq!(clamp_flow(&NoBatch(MemoryCache::new())).await, Some(0));
    }

    #[tokio::test(flavor = "multi_thread", worker_threads = 4)]
    async fn concurrent_refunds_pop_the_reservation_once() {
        use std::sync::Arc;
        use tokio::sync::Barrier;
        let c = MemoryCache::new();
        let ctx = ctx_with(crate::providers::KeyPolicy {
            max_budget_usd: Some(Decimal::from(10)),
            ..Default::default()
        });
        let now = now();
        let d = check_request(
            &c,
            &ctx,
            "p",
            "m",
            0,
            &Decimal::from(5),
            Some("r1"),
            None,
            &now,
        )
        .await;
        assert!(d.allowed);
        let racers = 8;
        let barrier = Arc::new(Barrier::new(racers));
        let mut handles = vec![];
        for _ in 0..racers {
            let (c, ctx, now, barrier) = (c.clone(), ctx.clone(), now, barrier.clone());
            handles.push(tokio::spawn(async move {
                barrier.wait().await;
                record_usage(
                    &c,
                    &ctx,
                    0,
                    &Decimal::ZERO,
                    "p",
                    "m",
                    Some("r1"),
                    None,
                    &now,
                )
                .await
            }));
        }
        let mut wins = 0;
        for h in handles {
            wins += usize::from(h.await.unwrap());
        }
        // GETDEL hands the slot to exactly one racer: no double refund.
        assert_eq!(wins, 1, "exactly one racer pops the reservation");
        assert_eq!(
            current_spend(&c, &ctx, &now).await,
            Decimal::ZERO,
            "spend refunded exactly once"
        );
    }
}
