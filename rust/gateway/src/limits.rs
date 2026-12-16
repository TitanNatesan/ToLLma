//! Operational rate-limit windows (Valkey only).
//!
//! Money authority lives in canonical PostgreSQL accounting
//! (`/internal/v1/accounting/*`). This module deliberately keeps ONLY
//! operational windows (rpm/rph/rpd/tpm/tpd + model overrides); it never
//! writes spend counters, reservation slots, or overbudget flags.
//!
//! Fail polarity: unreadable windows fail OPEN (a cache outage must not turn
//! into an operational rate-limit outage), readable breaches deny 429, and
//! explicit zero/negative limits deny before any cache touch.

use crate::{
    providers::{KeyContext, ModelPermission},
    store::Cache,
};
use chrono::{DateTime, Utc};
use rust_decimal::prelude::ToPrimitive;
use rust_decimal::Decimal;

pub const SECTION: &str = "apilim";
pub const MICROS_PER_USD: i64 = 1_000_000;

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

fn retry_after(epoch: i64, window: u64) -> u64 {
    std::cmp::max(1, window as i64 - epoch % window as i64) as u64
}

/// USD → micro-USD, rounded UP so an estimate never under-reserves.
/// Kept as pure accounting math (canonical reserve uses `estimated_cost_usd`
/// Decimal strings; this helper is for tests/legacy shape parity).
pub fn to_micros(amount: Option<&Decimal>) -> i64 {
    let Some(a) = amount else { return 0 };
    if *a <= Decimal::ZERO {
        return 0;
    }
    match a.checked_mul(Decimal::from(MICROS_PER_USD)) {
        Some(micros) => micros.ceil().to_i64().unwrap_or(i64::MAX),
        None => i64::MAX,
    }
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
        return None;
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

fn model_override_for<'a>(
    ctx: &'a KeyContext,
    provider_id: &str,
    model_id: &str,
) -> Option<&'a ModelPermission> {
    let provider = uuid::Uuid::parse_str(provider_id).ok();
    let model = uuid::Uuid::parse_str(model_id).ok();
    if provider.is_none() && model.is_none() {
        return None;
    }
    ctx.model_override(provider_id, model_id)
}

async fn evaluate_rate<C: Cache>(
    cache: &C,
    ctx: &KeyContext,
    now: &DateTime<Utc>,
    provider_id: &str,
    model_id: &str,
    tokens: i64,
    applied: &mut Applied,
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
    if let Some(o) = model_override_for(ctx, provider_id, model_id) {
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
    None
}

/// Operational rate-limit check only (no money authority): check every
/// operational window and roll back this check's increments on denial.
pub async fn check_rate_limits<C: Cache>(
    cache: &C,
    ctx: &KeyContext,
    provider_id: &str,
    model_id: &str,
    estimated_tokens: i64,
    now: &DateTime<Utc>,
) -> LimitsDecision {
    let tokens = estimated_tokens.max(0);
    let mut applied = Applied::new();
    match evaluate_rate(cache, ctx, now, provider_id, model_id, tokens, &mut applied).await {
        Some(d) => {
            applied.rollback(cache).await;
            d
        }
        None => LimitsDecision::allow(),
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
        assert_eq!(to_micros_str(Some("0.0000001")), 1);
        assert_eq!(to_micros_str(Some("0.0000005")), 1);
        assert_eq!(to_micros_str(Some("1.9999999")), 2_000_000);
        assert_eq!(to_micros_str(None), 0);
        assert_eq!(to_micros_str(Some("abc")), 0);
    }

    #[tokio::test]
    async fn rpm_denies_429_with_retry_after_and_rolls_back() {
        let c = MemoryCache::new();
        let ctx = ctx_with(crate::providers::KeyPolicy {
            rpm: Some(1),
            tpm: Some(10),
            ..Default::default()
        });
        let d1 = check_rate_limits(&c, &ctx, "p", "m", 10, &now()).await;
        assert!(d1.allowed);
        let d2 = check_rate_limits(&c, &ctx, "p", "m", 10, &now()).await;
        assert!(!d2.allowed);
        assert_eq!(d2.reason.as_deref(), Some("rpm"));
        assert_eq!(d2.status_code, 429);
        assert!(d2.retry_after.unwrap_or(0) >= 1);
        // Rolled back: the denied check added neither rpm nor tpm.
        let epoch = now().timestamp();
        let rpm_key = window_key("k1", "rpm", epoch, 60, None);
        assert_eq!(read_counter(&c, &rpm_key).await, Some(1));
        let tpm_key = window_key("k1", "tpm", epoch, 60, None);
        assert_eq!(read_counter(&c, &tpm_key).await, Some(10));
    }

    #[tokio::test]
    async fn money_caps_are_not_enforced_by_rate_limits() {
        let c = MemoryCache::new();
        let ctx = ctx_with(crate::providers::KeyPolicy {
            max_budget_usd: Some(Decimal::from_str("0.000001").unwrap()),
            daily_spend_limit: Some(Decimal::from_str("0.000001").unwrap()),
            monthly_spend_limit: Some(Decimal::from_str("0.000001").unwrap()),
            ..Default::default()
        });
        let d = check_rate_limits(&c, &ctx, "p", "m", 0, &now()).await;
        assert!(
            d.allowed,
            "money authority is canonical accounting, not Valkey"
        );
        // No spend counters are written by the operational limiter.
        assert!(c.get("tollma:apilim:k1:spend:all").await.is_none());
        assert!(c.get("tollma:apilim:k1:overbudget").await.is_none());
    }

    #[tokio::test]
    async fn zero_cap_denies_before_any_cache_touch() {
        let c = MemoryCache::new();
        let ctx = ctx_with(crate::providers::KeyPolicy {
            rpm: Some(0),
            ..Default::default()
        });
        let d = check_rate_limits(&c, &ctx, "p", "m", 0, &now()).await;
        assert!(!d.allowed);
        assert_eq!(d.reason.as_deref(), Some("rpm"));
        assert_eq!(d.status_code, 429);
        assert!(d.retry_after.is_some());
        let epoch = now().timestamp();
        assert!(c
            .get(&window_key("k1", "rpm", epoch, 60, None))
            .await
            .is_none());
    }

    #[tokio::test]
    async fn model_override_rate_windows_apply() {
        let c = MemoryCache::new();
        let provider = "11111111-1111-4111-8111-111111111111";
        let model = "22222222-2222-4222-8222-222222222222";
        let ctx = KeyContext {
            model_permissions: vec![crate::providers::ModelPermission {
                provider_id: Some(provider.into()),
                model_id: Some(model.into()),
                enabled: true,
                rpm: Some(1),
                ..Default::default()
            }],
            ..ctx_with(crate::providers::KeyPolicy::default())
        };
        assert!(
            check_rate_limits(&c, &ctx, provider, model, 0, &now())
                .await
                .allowed
        );
        let d = check_rate_limits(&c, &ctx, provider, model, 0, &now()).await;
        assert!(!d.allowed);
        assert_eq!(d.reason.as_deref(), Some("model_rpm"));
    }
}
