//! Idempotency-Key handling port of `services/reliability/idempotency.py`.
//!
//! One record per (api key, idempotency key) in Valkey: the winner executes,
//! fingerprint mismatches 422, completed replays return the stored outcome
//! with zero provider I/O and zero accounting touch, in-flight duplicates
//! poll up to 30s then 409. Valkey outages fail open. Overlong/shape-bad
//! keys 422 — never silent truncate/disable.

use crate::{error::AppError, store::Cache};
use regex::Regex;
use sha2::{Digest, Sha256};
use std::sync::OnceLock;
use std::time::{Duration, Instant};

pub const IN_PROGRESS_TTL: u64 = 600;
pub const COMPLETED_TTL: u64 = 24 * 3600;
pub const WAIT_TIMEOUT_SECS: f64 = 30.0;
pub const WAIT_INTERVAL_MS: u64 = 50;
pub const MAX_KEY_LENGTH: usize = 128;

fn key_re() -> &'static Regex {
    static RE: OnceLock<Regex> = OnceLock::new();
    // m6: one-time init of a literal pattern; pinned by the
    // `key_validation_matches_python` unit test (a broken literal fails
    // `cargo test`, never a request).
    RE.get_or_init(|| {
        Regex::new(r"^[A-Za-z0-9:_\-.]{1,128}$").expect("literal idempotency-key regex")
    })
}

pub fn valid_key_shape(key: &str) -> bool {
    key_re().is_match(key)
}

/// Header value → claim key, or `None` when absent. 422 on overlong/bad shape.
pub fn normalize_key(raw: Option<&str>) -> Result<Option<String>, AppError> {
    let Some(raw) = raw else { return Ok(None) };
    let clean = raw.trim();
    if clean.is_empty() {
        return Ok(None);
    }
    if clean.len() > MAX_KEY_LENGTH {
        return Err(AppError::validation(format!(
            "idempotency key exceeds {MAX_KEY_LENGTH} characters"
        )));
    }
    if !valid_key_shape(clean) {
        return Err(AppError::validation("invalid idempotency key shape"));
    }
    Ok(Some(clean.to_string()))
}

/// SHA-256 hex of an already-canonical JSON string (see `python_canonical`).
/// This hashes bytes as given: callers must canonicalize first, or the same
/// request shape in a different key order fingerprints differently.
pub fn fingerprint_hex(canonical_json: &str) -> String {
    hex_of(Sha256::digest(canonical_json.as_bytes()).as_slice())
}

fn hex_of(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

/// Recursively sort object keys for canonical JSON (Python `sort_keys=True`).
pub fn canonical(value: &serde_json::Value) -> String {
    python_canonical(value)
}

/// Byte-identical port of CPython `json.dumps(value, sort_keys=True,
/// default=str)`: item separator `", "`, key separator `": "`,
/// `ensure_ascii` escaping, shortest-float repr. The idempotency digest
/// (`fingerprint`) hashes exactly this string, so any deviation breaks
/// cross-implementation claim matching.
pub fn python_canonical(value: &serde_json::Value) -> String {
    match value {
        serde_json::Value::Null => "null".into(),
        serde_json::Value::Bool(b) => (if *b { "true" } else { "false" }).into(),
        serde_json::Value::Number(n) => n.to_string(),
        serde_json::Value::String(s) => python_escape(s),
        serde_json::Value::Array(a) => {
            let parts: Vec<String> = a.iter().map(python_canonical).collect();
            format!("[{}]", parts.join(", "))
        }
        serde_json::Value::Object(m) => {
            let mut keys: Vec<&String> = m.keys().collect();
            keys.sort();
            let parts: Vec<String> = keys
                .into_iter()
                .map(|k| format!("{}: {}", python_escape(k), python_canonical(&m[k])))
                .collect();
            format!("{{{}}}", parts.join(", "))
        }
    }
}

/// CPython `ensure_ascii` string escaping: `"`, `\`, C0 controls
/// (`\b \f \n \r \t`, else `\u00xx`), and every non-ASCII code point as
/// `\uXXXX` (surrogate pairs above U+FFFF).
fn python_escape(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 2);
    out.push('"');
    for c in s.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{0008}' => out.push_str("\\b"),
            '\u{000C}' => out.push_str("\\f"),
            c if (c as u32) < 0x20 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c if (c as u32) < 0x7F => out.push(c),
            c => {
                let n = c as u32;
                if n > 0xFFFF {
                    let v = n - 0x10000;
                    out.push_str(&format!(
                        "\\u{:04x}\\u{:04x}",
                        0xD800 + (v >> 10),
                        0xDC00 + (v & 0x3FF)
                    ));
                } else {
                    out.push_str(&format!("\\u{:04x}", n));
                }
            }
        }
    }
    out.push('"');
    out
}

pub fn fingerprint_value(parts: &serde_json::Value) -> String {
    fingerprint_hex(&python_canonical(parts))
}

#[derive(Debug, Clone)]
pub struct IdempotencyClaim {
    pub status: ClaimStatus,
    pub redis_key: String,
    pub stored: Option<serde_json::Value>,
    pub fingerprint: String,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ClaimStatus {
    Execute,
    Replay,
    Wait,
}

fn record_key(key_id: &str, idempotency_key: &str) -> String {
    format!("tollma:idem:{key_id}:{idempotency_key}")
}

pub async fn begin<C: Cache>(
    cache: &C,
    key_id: &str,
    idempotency_key: Option<&str>,
    fingerprint: &str,
) -> Result<Option<IdempotencyClaim>, AppError> {
    let normalized = normalize_key(idempotency_key)?;
    let Some(norm) = normalized else {
        return Ok(None);
    };
    if !valid_key_shape(&norm) {
        return Err(AppError::validation("invalid idempotency key shape"));
    }
    let redis_key = record_key(key_id, &norm);
    let payload =
        serde_json::json!({"status": "in-progress", "fingerprint": fingerprint}).to_string();
    match cache.set_nx(&redis_key, &payload, IN_PROGRESS_TTL).await {
        Some(true) => Ok(Some(IdempotencyClaim {
            status: ClaimStatus::Execute,
            redis_key,
            stored: None,
            fingerprint: fingerprint.into(),
        })),
        Some(false) => {
            let stored: Option<serde_json::Value> = cache
                .get(&redis_key)
                .await
                .and_then(|s| serde_json::from_str(&s).ok());
            match stored {
                None => Ok(Some(IdempotencyClaim {
                    status: ClaimStatus::Wait,
                    redis_key,
                    stored: None,
                    fingerprint: fingerprint.into(),
                })),
                Some(doc) => {
                    if doc.get("fingerprint").and_then(|v| v.as_str()) != Some(fingerprint) {
                        return Err(AppError::validation(
                            "idempotency key already used for a different request",
                        ));
                    }
                    match doc.get("status").and_then(|v| v.as_str()) {
                        Some("completed") => Ok(Some(IdempotencyClaim {
                            status: ClaimStatus::Replay,
                            redis_key,
                            stored: Some(doc),
                            fingerprint: fingerprint.into(),
                        })),
                        Some("failed") => {
                            // A stored "failed" record that still carries
                            // THIS fingerprint (records written by `fail`
                            // carry none, so they 422 on the fingerprint
                            // check above instead — see
                            // `failed_claim_matches_verified_python_behavior`):
                            // delete it and make one bounded re-claim; a
                            // lost race falls through to Wait.
                            let payload = serde_json::json!({"status": "in-progress", "fingerprint": fingerprint}).to_string();
                            cache.del(&redis_key).await;
                            match cache.set_nx(&redis_key, &payload, IN_PROGRESS_TTL).await {
                                Some(true) => Ok(Some(IdempotencyClaim {
                                    status: ClaimStatus::Execute,
                                    redis_key,
                                    stored: None,
                                    fingerprint: fingerprint.into(),
                                })),
                                _ => Ok(Some(IdempotencyClaim {
                                    status: ClaimStatus::Wait,
                                    redis_key,
                                    stored: None,
                                    fingerprint: fingerprint.into(),
                                })),
                            }
                        }
                        _ => Ok(Some(IdempotencyClaim {
                            status: ClaimStatus::Wait,
                            redis_key,
                            stored: None,
                            fingerprint: fingerprint.into(),
                        })),
                    }
                }
            }
        }
        None => Ok(None), // cache unavailable: fail open, execute without dedup
    }
}

/// Poll an in-flight claim. Returns the stored outcome or `None` (caller 409s).
pub async fn wait_for_result<C: Cache>(
    cache: &C,
    redis_key: &str,
    timeout: Duration,
) -> Option<serde_json::Value> {
    let deadline = Instant::now() + timeout;
    while Instant::now() < deadline {
        let stored: Option<serde_json::Value> = cache
            .get(redis_key)
            .await
            .and_then(|s| serde_json::from_str(&s).ok());
        match stored
            .as_ref()
            .and_then(|d| d.get("status"))
            .and_then(|v| v.as_str())
        {
            Some("completed") => return stored,
            Some("failed") => return None,
            _ => {}
        }
        tokio::time::sleep(Duration::from_millis(WAIT_INTERVAL_MS)).await;
    }
    None
}

pub async fn complete<C: Cache>(
    cache: &C,
    redis_key: &str,
    fingerprint: &str,
    outcome: &serde_json::Value,
) {
    // Stored shape mirrors Python exactly: {"status", "fingerprint", "outcome"}.
    let record =
        serde_json::json!({"status": "completed", "fingerprint": fingerprint, "outcome": outcome});
    cache
        .set(redis_key, &record.to_string(), Some(COMPLETED_TTL))
        .await;
}

/// Store a 60s "failed" tombstone with NO fingerprint (Python parity).
/// While it lives, a same-key retry 422s on the fingerprint check in
/// `begin`; after it expires the key may claim afresh.
pub async fn fail<C: Cache>(cache: &C, redis_key: &str) {
    let record =
        serde_json::json!({"status": "failed", "at": chrono::Utc::now().timestamp()}).to_string();
    cache.set(redis_key, &record, Some(60)).await;
}

/// Stored outcome → replayable payload (zero provider I/O, zero accounting).
pub fn replay_response(stored: &serde_json::Value) -> serde_json::Value {
    let mut out = stored
        .get("outcome")
        .cloned()
        .unwrap_or_else(|| serde_json::json!({}));
    if let Some(obj) = out.as_object_mut() {
        obj.insert("replayed".into(), serde_json::Value::Bool(true));
    }
    out
}

pub fn conflict_in_progress(retry_after: u64) -> AppError {
    AppError::conflict("duplicate request in progress").with_retry_after(retry_after)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::store::MemoryCache;
    #[test]
    fn key_validation_matches_python() {
        assert!(normalize_key(None).unwrap().is_none());
        assert!(normalize_key(Some("  ")).unwrap().is_none());
        assert_eq!(
            normalize_key(Some("chat-req-001")).unwrap().as_deref(),
            Some("chat-req-001")
        );
        let long = "x".repeat(129);
        assert!(normalize_key(Some(long.as_str())).is_err());
        assert!(normalize_key(Some("bad key!")).is_err());
        assert!(valid_key_shape("A:a-1_2.3"));
    }
    #[test]
    fn fingerprint_is_shape_stable() {
        let a = serde_json::json!({"b": 1, "a": [3, 2]});
        let b = serde_json::json!({"a": [3, 2], "b": 1});
        assert_eq!(fingerprint_value(&a), fingerprint_value(&b));
        assert_eq!(fingerprint_value(&a).len(), 64);
    }
    #[tokio::test]
    async fn claim_replay_and_mismatch() {
        let c = MemoryCache::new();
        let fp = "abc";
        let claim = begin(&c, "k1", Some("idem-1"), fp).await.unwrap().unwrap();
        assert_eq!(claim.status as u8, ClaimStatus::Execute as u8);
        // Duplicate same fingerprint → wait (in-flight).
        let dup = begin(&c, "k1", Some("idem-1"), fp).await.unwrap().unwrap();
        assert_eq!(dup.status as u8, ClaimStatus::Wait as u8);
        // Different fingerprint → 422.
        assert!(begin(&c, "k1", Some("idem-1"), "other").await.is_err());
        // Complete → replay with zero touch.
        complete(&c, &claim.redis_key, fp, &serde_json::json!({"ok": true})).await;
        let replay = begin(&c, "k1", Some("idem-1"), fp).await.unwrap().unwrap();
        assert_eq!(replay.status as u8, ClaimStatus::Replay as u8);
        let out = replay_response(replay.stored.as_ref().unwrap());
        assert_eq!(out["ok"], true);
        assert_eq!(out["replayed"], true);
    }
    #[tokio::test]
    async fn failed_claim_matches_verified_python_behavior() {
        // VERIFIED against the Python oracle (2026-11-26): `fail()` stores
        // {"status": "failed"} with NO fingerprint, so a same-key retry hits
        // the fingerprint-mismatch branch and 422s — the "failed → re-claim"
        // path is unreachable via fail(). Byte-faithful port, quirk included.
        let c = MemoryCache::new();
        let claim = begin(&c, "k2", Some("idem-2"), "fp")
            .await
            .unwrap()
            .unwrap();
        fail(&c, &claim.redis_key).await;
        let err = begin(&c, "k2", Some("idem-2"), "fp").await.unwrap_err();
        assert_eq!(err.status, 422);
    }
    #[test]
    fn ttl_and_limit_constants_match_python_oracle() {
        // Pins for `services/reliability/idempotency.py:52-56` (+ routes
        // 30s waiter): drift breaks cross-implementation replay windows.
        assert_eq!(IN_PROGRESS_TTL, 600);
        assert_eq!(COMPLETED_TTL, 24 * 3600);
        assert_eq!(WAIT_TIMEOUT_SECS, 30.0);
        assert_eq!(WAIT_INTERVAL_MS, 50);
        assert_eq!(MAX_KEY_LENGTH, 128);
    }
    #[tokio::test]
    async fn concurrent_duplicates_have_a_single_winner() {
        // Same (key, idem-key, fingerprint) raced from 16 tasks: exactly
        // one executes, every loser waits (never replays, never executes).
        let c = MemoryCache::new();
        let mut handles = Vec::new();
        for _ in 0..16 {
            let cc = c.clone();
            handles.push(tokio::spawn(async move {
                begin(&cc, "kc", Some("idem-conc"), "fp")
                    .await
                    .unwrap()
                    .unwrap()
            }));
        }
        let mut execute = 0;
        let mut wait = 0;
        let mut redis_key = String::new();
        for h in handles {
            let claim = h.await.unwrap();
            redis_key = claim.redis_key.clone();
            match claim.status {
                ClaimStatus::Execute => execute += 1,
                ClaimStatus::Wait => wait += 1,
                ClaimStatus::Replay => panic!("in-flight claim must not replay"),
            }
        }
        assert_eq!(execute, 1);
        assert_eq!(wait, 15);
        // Winner completes → every later duplicate replays, never re-reserves.
        complete(&c, &redis_key, "fp", &serde_json::json!({"ok": true})).await;
        let replay = begin(&c, "kc", Some("idem-conc"), "fp")
            .await
            .unwrap()
            .unwrap();
        assert_eq!(replay.status, ClaimStatus::Replay);
    }
    #[tokio::test]
    async fn disabled_store_fails_open_without_touching_shape_checks() {
        // `ValkeyCache` disabled-mode (`store.rs`): outage executes without
        // dedup, but overlong/shape-bad keys still 422 (never silent).
        use crate::store::ValkeyCache;
        let c = ValkeyCache::new("redis://127.0.0.1:9", false).unwrap();
        assert!(begin(&c, "k", None, "fp").await.unwrap().is_none());
        assert!(begin(&c, "k", Some("idem-ok"), "fp")
            .await
            .unwrap()
            .is_none());
        assert!(begin(&c, "k", Some("bad key!"), "fp").await.is_err());
        let long = "x".repeat(129);
        assert!(begin(&c, "k", Some(long.as_str()), "fp").await.is_err());
    }
}
