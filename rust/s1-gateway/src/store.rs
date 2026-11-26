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
    /// INCRBY + conditional EXPIRE (expire set only when NX / key is new).
    /// Returns the new value, or `None` when unavailable.
    async fn incr_by(&self, key: &str, amount: i64, ttl_secs: Option<u64>) -> Option<i64>;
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

#[async_trait]
impl Cache for MemoryCache {
    async fn get(&self, key: &str) -> Option<String> {
        let mut map = self.inner.lock().await;
        self.gc(&mut map).await;
        map.get(key).map(|(v, _)| v.clone())
    }
    async fn incr_by(&self, key: &str, amount: i64, ttl_secs: Option<u64>) -> Option<i64> {
        let mut map = self.inner.lock().await;
        self.gc(&mut map).await;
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
}
