//! Cache port: the Valkey operations `limits` + `idempotency` need.
//!
//! Values are plain JSON strings on the wire (matching
//! `services/cache/serializers.py`), so counters and claims stay readable by
//! either implementation. `None` = unreadable (fail-open paths); never raise
//! for transport errors.

use async_trait::async_trait;
use std::{
    collections::HashMap,
    sync::Arc,
    time::{Duration, Instant},
};
use tokio::sync::Mutex;

#[derive(Debug, Clone)]
pub struct CacheValue {
    pub raw: Option<String>,
}

type EntryMap = HashMap<String, (String, Option<Instant>)>;

#[async_trait]
pub trait Cache: Clone + Send + Sync + 'static {
    async fn get(&self, key: &str) -> Option<String>;
    /// Atomic fetch-and-delete (single-use consume, Python `manager.getdel`).
    /// `None` = missing or unavailable (fail-closed for consume paths).
    async fn getdel(&self, key: &str) -> Option<String>;
    /// INCRBY + conditional EXPIRE (expire set only when NX / key is new).
    /// Returns the new value, or `None` when unavailable.
    async fn incr_by(&self, key: &str, amount: i64, ttl_secs: Option<u64>) -> Option<i64>;
    /// One round-trip for many INCRBY (+ EXPIRE NX) ops (Python `_incr_many`).
    /// `None` = transport unavailable (caller falls back per key); otherwise
    /// one entry per item, `None` where that counter was unparsable.
    async fn incr_many(&self, items: &[(String, i64, Option<u64>)]) -> Option<Vec<Option<i64>>>;
    /// One round-trip MGET of raw counters (Python `_read_many`). `None` =
    /// transport unavailable; entries are `None` for a missing/unparsable counter.
    async fn read_many(&self, keys: &[String]) -> Option<Vec<Option<i64>>>;
    /// One round-trip `SET 0 KEEPTTL` for each key (Python `_set_many_zero`).
    async fn set_many_zero(&self, keys: &[String]);
    /// SET NX with expiry. `true` = claimed.
    async fn set_nx(&self, key: &str, value: &str, ttl_secs: u64) -> Option<bool>;
    async fn set(&self, key: &str, value: &str, ttl_secs: Option<u64>);
    /// SET preserving an existing TTL (`keepttl` parity with `_set_counter_zero`).
    async fn set_keep_ttl(&self, key: &str, value: &str);
    async fn del(&self, key: &str);
    async fn ping(&self) -> bool;
}

// --- in-memory (tests + fail-open fallback) ----------------------------------

#[derive(Debug, Clone, Default)]
pub struct MemoryCache {
    inner: Arc<Mutex<EntryMap>>,
}

impl MemoryCache {
    pub fn new() -> Self {
        Self::default()
    }

    /// Entry count (m12: bound the key-context cache).
    pub async fn len(&self) -> usize {
        self.inner.lock().await.len()
    }

    pub async fn is_empty(&self) -> bool {
        self.inner.lock().await.is_empty()
    }

    /// Drop one arbitrary entry when over the cap (never raises).
    pub async fn evict_one(&self) {
        let mut map = self.inner.lock().await;
        if let Some(k) = map.keys().next().cloned() {
            map.remove(&k);
        }
    }

    async fn gc(&self, map: &mut EntryMap) {
        let now = Instant::now();
        map.retain(|_, (_, exp)| exp.map(|e| e > now).unwrap_or(true));
    }
}

/// INCRBY + EXPIRE NX against one locked map (shared by `incr_by`/`incr_many`).
fn incr_locked(map: &mut EntryMap, key: &str, amount: i64, ttl_secs: Option<u64>) -> Option<i64> {
    // Unparsable counters read as unknown (Python `_read_counter` polarity).
    let cur: i64 = map.get(key).and_then(|(v, _)| v.parse().ok()).unwrap_or(0);
    // If a non-numeric value sits there, treat the counter as unreadable.
    if map
        .get(key)
        .map(|(v, _)| v.parse::<i64>().is_err())
        .unwrap_or(false)
    {
        return None;
    }
    let next = cur + amount;
    let exp = ttl_secs.map(|t| Instant::now() + Duration::from_secs(t));
    // EXPIRE NX: keep an existing TTL.
    let exp = match map.get(key).and_then(|(_, e)| *e) {
        Some(e) if e > Instant::now() => Some(e),
        _ => exp,
    };
    map.insert(key.into(), (next.to_string(), exp));
    Some(next)
}

#[async_trait]
impl Cache for MemoryCache {
    async fn get(&self, key: &str) -> Option<String> {
        let mut map = self.inner.lock().await;
        self.gc(&mut map).await;
        map.get(key).map(|(v, _)| v.clone())
    }
    async fn getdel(&self, key: &str) -> Option<String> {
        let mut map = self.inner.lock().await;
        self.gc(&mut map).await;
        map.remove(key).map(|(v, _)| v)
    }
    async fn incr_by(&self, key: &str, amount: i64, ttl_secs: Option<u64>) -> Option<i64> {
        let mut map = self.inner.lock().await;
        self.gc(&mut map).await;
        incr_locked(&mut map, key, amount, ttl_secs)
    }
    async fn incr_many(&self, items: &[(String, i64, Option<u64>)]) -> Option<Vec<Option<i64>>> {
        let mut map = self.inner.lock().await;
        self.gc(&mut map).await;
        Some(
            items
                .iter()
                .map(|(key, amount, ttl)| incr_locked(&mut map, key, *amount, *ttl))
                .collect(),
        )
    }
    async fn read_many(&self, keys: &[String]) -> Option<Vec<Option<i64>>> {
        let mut map = self.inner.lock().await;
        self.gc(&mut map).await;
        Some(
            keys.iter()
                .map(|k| map.get(k).and_then(|(v, _)| v.parse().ok()))
                .collect(),
        )
    }
    async fn set_many_zero(&self, keys: &[String]) {
        let mut map = self.inner.lock().await;
        for key in keys {
            // KEEPTTL: keep a live expiry, drop an expired one.
            let exp = map
                .get(key)
                .and_then(|(_, e)| *e)
                .filter(|e| *e > Instant::now());
            map.insert(key.clone(), ("0".into(), exp));
        }
    }
    async fn set_nx(&self, key: &str, value: &str, ttl_secs: u64) -> Option<bool> {
        let mut map = self.inner.lock().await;
        self.gc(&mut map).await;
        if map.contains_key(key) {
            return Some(false);
        }
        map.insert(
            key.into(),
            (
                value.into(),
                Some(Instant::now() + Duration::from_secs(ttl_secs)),
            ),
        );
        Some(true)
    }
    async fn set(&self, key: &str, value: &str, ttl_secs: Option<u64>) {
        let mut map = self.inner.lock().await;
        let exp = ttl_secs.map(|t| Instant::now() + Duration::from_secs(t));
        map.insert(key.into(), (value.into(), exp));
    }
    async fn set_keep_ttl(&self, key: &str, value: &str) {
        let mut map = self.inner.lock().await;
        let exp = map
            .get(key)
            .and_then(|(_, e)| *e)
            .filter(|e| *e > Instant::now());
        map.insert(key.into(), (value.into(), exp));
    }
    async fn del(&self, key: &str) {
        self.inner.lock().await.remove(key);
    }
    async fn ping(&self) -> bool {
        true
    }
}

// --- Valkey (production) -----------------------------------------------------

#[derive(Debug, Clone)]
pub struct ValkeyCache {
    client: redis::Client,
    enabled: bool,
}

impl ValkeyCache {
    pub fn new(url: &str, enabled: bool) -> anyhow::Result<Self> {
        Ok(Self {
            client: redis::Client::open(url)?,
            enabled,
        })
    }
}

#[async_trait]
impl Cache for ValkeyCache {
    async fn get(&self, key: &str) -> Option<String> {
        if !self.enabled {
            return None;
        }
        let mut conn = self.client.get_multiplexed_async_connection().await.ok()?;
        redis::cmd("GET").arg(key).query_async(&mut conn).await.ok()
    }
    async fn getdel(&self, key: &str) -> Option<String> {
        if !self.enabled {
            return None;
        }
        let mut conn = self.client.get_multiplexed_async_connection().await.ok()?;
        // Server-side atomic GET+DEL: no window for a double pop.
        redis::cmd("GETDEL")
            .arg(key)
            .query_async(&mut conn)
            .await
            .ok()
    }
    async fn incr_by(&self, key: &str, amount: i64, ttl_secs: Option<u64>) -> Option<i64> {
        if !self.enabled {
            return None;
        }
        let mut conn = self.client.get_multiplexed_async_connection().await.ok()?;
        let next: Option<i64> = redis::cmd("INCRBY")
            .arg(key)
            .arg(amount)
            .query_async(&mut conn)
            .await
            .ok()?;
        if let Some(ttl) = ttl_secs {
            // EXPIRE NX: only set when absent (mirrors the pipeline NX flag).
            let _: Option<i64> = redis::cmd("EXPIRE")
                .arg(key)
                .arg(ttl)
                .arg("NX")
                .query_async(&mut conn)
                .await
                .ok()?;
        }
        next
    }
    async fn incr_many(&self, items: &[(String, i64, Option<u64>)]) -> Option<Vec<Option<i64>>> {
        if !self.enabled {
            return None;
        }
        if items.is_empty() {
            return Some(vec![]);
        }
        let mut conn = self.client.get_multiplexed_async_connection().await.ok()?;
        // One MULTI/EXEC round-trip: all INCRBY (+ EXPIRE nx) apply atomically.
        let mut pipe = redis::pipe();
        pipe.atomic();
        for (key, amount, ttl) in items {
            pipe.cmd("INCRBY").arg(key).arg(amount);
            if let Some(t) = ttl {
                pipe.cmd("EXPIRE").arg(key).arg(*t).arg("NX");
            }
        }
        let replies: Vec<redis::Value> = pipe.query_async(&mut conn).await.ok()?;
        let mut out = Vec::with_capacity(items.len());
        let mut idx = 0;
        for (_, _, ttl) in items {
            // Never panic on a short/malformed reply: unknown counter = None.
            out.push(
                replies
                    .get(idx)
                    .and_then(|v| redis::from_redis_value::<i64>(v).ok()),
            );
            idx += 1 + usize::from(ttl.is_some());
        }
        Some(out)
    }
    async fn read_many(&self, keys: &[String]) -> Option<Vec<Option<i64>>> {
        if !self.enabled {
            return None;
        }
        if keys.is_empty() {
            return Some(vec![]);
        }
        let mut conn = self.client.get_multiplexed_async_connection().await.ok()?;
        let raw: Vec<Option<String>> = redis::cmd("MGET")
            .arg(keys)
            .query_async(&mut conn)
            .await
            .ok()?;
        Some(
            raw.into_iter()
                .map(|v| v.and_then(|s| s.parse().ok()))
                .collect(),
        )
    }
    async fn set_many_zero(&self, keys: &[String]) {
        if !self.enabled || keys.is_empty() {
            return;
        }
        let Ok(mut conn) = self.client.get_multiplexed_async_connection().await else {
            return;
        };
        let mut pipe = redis::pipe();
        pipe.atomic();
        for key in keys {
            pipe.cmd("SET").arg(key).arg("0").arg("KEEPTTL");
        }
        let _: Result<Vec<redis::Value>, _> = pipe.query_async(&mut conn).await;
    }
    async fn set_nx(&self, key: &str, value: &str, ttl_secs: u64) -> Option<bool> {
        if !self.enabled {
            return None;
        }
        let mut conn = self.client.get_multiplexed_async_connection().await.ok()?;
        redis::cmd("SET")
            .arg(key)
            .arg(value)
            .arg("EX")
            .arg(ttl_secs)
            .arg("NX")
            .query_async(&mut conn)
            .await
            .ok()
    }
    async fn set(&self, key: &str, value: &str, ttl_secs: Option<u64>) {
        if !self.enabled {
            return;
        }
        let Ok(mut conn) = self.client.get_multiplexed_async_connection().await else {
            return;
        };
        match ttl_secs {
            Some(t) => {
                let _: Option<String> = redis::cmd("SET")
                    .arg(key)
                    .arg(value)
                    .arg("EX")
                    .arg(t)
                    .query_async(&mut conn)
                    .await
                    .unwrap_or(None);
            }
            None => {
                let _: Option<()> = redis::cmd("SET")
                    .arg(key)
                    .arg(value)
                    .query_async(&mut conn)
                    .await
                    .unwrap_or(None);
            }
        }
    }
    async fn set_keep_ttl(&self, key: &str, value: &str) {
        if !self.enabled {
            return;
        }
        let Ok(mut conn) = self.client.get_multiplexed_async_connection().await else {
            return;
        };
        // SET ... KEPTTL preserves the window expiry on clamp-to-zero.
        let _: Option<()> = redis::cmd("SET")
            .arg(key)
            .arg(value)
            .arg("KEEPTTL")
            .query_async(&mut conn)
            .await
            .unwrap_or(None);
    }
    async fn del(&self, key: &str) {
        if !self.enabled {
            return;
        }
        let Ok(mut conn) = self.client.get_multiplexed_async_connection().await else {
            return;
        };
        let _: Option<()> = redis::cmd("DEL")
            .arg(key)
            .query_async(&mut conn)
            .await
            .unwrap_or(None);
    }
    async fn ping(&self) -> bool {
        if !self.enabled {
            return false;
        }
        let Ok(mut conn) = self.client.get_multiplexed_async_connection().await else {
            return false;
        };
        redis::cmd("PING")
            .query_async::<Option<String>>(&mut conn)
            .await
            .ok()
            .flatten()
            .map(|p| p == "PONG")
            .unwrap_or(false)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[tokio::test]
    async fn memory_counter_roundtrip_with_expire_nx() {
        let c = MemoryCache::new();
        assert_eq!(c.incr_by("k", 5, Some(60)).await, Some(5));
        assert_eq!(c.incr_by("k", 2, Some(60)).await, Some(7));
        assert_eq!(c.get("k").await.as_deref(), Some("7"));
        assert_eq!(c.set_nx("n", "v", 60).await, Some(true));
        assert_eq!(c.set_nx("n", "v2", 60).await, Some(false));
        assert_eq!(c.get("n").await.as_deref(), Some("v"));
    }
    #[tokio::test]
    async fn unparsable_counter_is_unknown() {
        let c = MemoryCache::new();
        c.set("bad", "abc", None).await;
        assert_eq!(c.incr_by("bad", 1, None).await, None);
    }

    #[tokio::test]
    async fn getdel_is_single_use() {
        let c = MemoryCache::new();
        c.set("k", "v", Some(60)).await;
        assert_eq!(c.getdel("k").await.as_deref(), Some("v"));
        assert_eq!(c.getdel("k").await, None);
        assert_eq!(c.get("k").await, None);
    }

    #[tokio::test]
    async fn incr_many_matches_incr_by_and_keeps_ttl() {
        let c = MemoryCache::new();
        // Batch applies every item in order.
        assert_eq!(
            c.incr_many(&[("a".into(), 5, Some(60)), ("b".into(), 3, None)])
                .await,
            Some(vec![Some(5), Some(3)])
        );
        // EXPIRE NX parity: the existing 60s TTL survives a later
        // ttl-carrying incr (a 0s TTL would evict the key if it overwrote it).
        assert_eq!(
            c.incr_many(&[("a".into(), 2, Some(0))]).await,
            Some(vec![Some(7)])
        );
        assert_eq!(c.get("a").await.as_deref(), Some("7"));
        // One unparsable counter fails alone; siblings still apply.
        c.set("bad", "abc", None).await;
        assert_eq!(
            c.incr_many(&[("bad".into(), 1, None), ("b".into(), 1, None)])
                .await,
            Some(vec![None, Some(4)])
        );
    }

    #[tokio::test]
    async fn read_many_mirrors_read_counter() {
        let c = MemoryCache::new();
        c.set("a", "12", None).await;
        c.set("bad", "abc", None).await;
        assert_eq!(
            c.read_many(&["a".into(), "missing".into(), "bad".into()])
                .await,
            Some(vec![Some(12), None, None])
        );
    }

    #[tokio::test]
    async fn set_many_zero_clamps_only_the_named_keys() {
        let c = MemoryCache::new();
        c.set("a", "-2", None).await;
        c.set("b", "-5", None).await;
        c.set_many_zero(&["a".into()]).await;
        assert_eq!(c.get("a").await.as_deref(), Some("0"));
        assert_eq!(c.get("b").await.as_deref(), Some("-5"));
    }
}
