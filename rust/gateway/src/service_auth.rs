//! Service-identity tokens for internal calls: this gateway presents a
//! short-lived HS256 JWT identifying itself on calls to platform services.
//! Receivers reject missing, malformed, expired, or wrongly signed tokens.
//! Signing uses the pinned `jsonwebtoken` dependency; no new cryptography
//! is introduced here.

use crate::error::AppError;
use serde::{Deserialize, Serialize};
use std::{
    collections::HashMap,
    sync::{Arc, Mutex},
    time::Instant,
};

/// Minted JWT lifetime (seconds). The Python receiver
/// (`tollms/api/internal_auth.py`) applies a matching 60s exp leeway.
pub const SERVICE_TOKEN_TTL_SECONDS: i64 = 60;
/// Reuse window for a cached token: half the TTL, so even a token taken at the
/// margin has ≥30s left when the receiver's clock runs ahead.
pub const SERVICE_TOKEN_REUSE_SECONDS: u64 = 30;

/// Claims carried by a service token: `sub` is the caller's service
/// identity (for example `gateway/0.1.0`); `exp` is the expiry time in
/// seconds since the Unix epoch.
#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ServiceClaims {
    pub sub: String,
    pub exp: usize,
}

/// Mint a service token (`SERVICE_JWT_SECRET`, HS256, 60s TTL).
pub fn mint_service_token(service: &str, secret: &str) -> Result<String, AppError> {
    use jsonwebtoken::{encode, EncodingKey, Header};
    let claims = ServiceClaims {
        sub: service.into(),
        exp: (chrono::Utc::now().timestamp() + SERVICE_TOKEN_TTL_SECONDS) as usize,
    };
    encode(
        &Header::default(),
        &claims,
        &EncodingKey::from_secret(secret.as_bytes()),
    )
    .map_err(|e| AppError::validation(format!("service token mint failed: {e}")))
}

/// Verify a peer service token. Every failure — malformed token, bad
/// signature, expired — collapses to the same unauthenticated error; the
/// specific reason is never exposed to the caller.
pub fn verify_service_token(token: &str, secret: &str) -> Result<ServiceClaims, AppError> {
    use jsonwebtoken::{decode, DecodingKey, Validation};
    let mut v = Validation::new(jsonwebtoken::Algorithm::HS256);
    v.validate_exp = true;
    decode::<ServiceClaims>(token, &DecodingKey::from_secret(secret.as_bytes()), &v)
        .map(|d| d.claims)
        .map_err(|_| AppError::unauthenticated("unknown service caller"))
}

struct CachedToken {
    token: String,
    minted_at: Instant,
}

/// Cached short-lived service JWT for internal calls.
///
/// A blank `SERVICE_JWT_SECRET` leaves this unconfigured: callers keep the
/// shared `INTERNAL_SERVICE_TOKEN` bearer (no regression). The secret and the
/// minted token never appear in `Debug` output or errors.
#[derive(Clone, Default)]
pub struct ServiceTokenSource {
    secret: Option<String>,
    /// Cached short-lived tokens keyed by service identity (`sub`), so two
    /// identities sharing one source never present each other's JWT.
    cached: Arc<Mutex<HashMap<String, CachedToken>>>,
}

impl std::fmt::Debug for ServiceTokenSource {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        // Never the secret, never the cached token.
        f.debug_struct("ServiceTokenSource")
            .field("configured", &self.secret.is_some())
            .finish()
    }
}

impl ServiceTokenSource {
    pub fn new(secret: &str) -> Self {
        let secret = secret.trim();
        Self {
            secret: (!secret.is_empty()).then(|| secret.to_string()),
            cached: Arc::new(Mutex::new(HashMap::new())),
        }
    }

    pub fn is_configured(&self) -> bool {
        self.secret.is_some()
    }

    /// Bearer for one internal call: a cached (≤30s old) or freshly minted
    /// service JWT when configured, else `None` so the caller falls back to
    /// the shared internal token. Cache entries are keyed by service identity
    /// (`sub`) so one source can safely present multiple identities.
    pub fn bearer(&self, service: &str) -> Result<Option<String>, AppError> {
        self.bearer_at(service, Instant::now())
    }

    fn bearer_at(&self, service: &str, now: Instant) -> Result<Option<String>, AppError> {
        let Some(secret) = self.secret.as_deref() else {
            return Ok(None);
        };
        let reuse = std::time::Duration::from_secs(SERVICE_TOKEN_REUSE_SECONDS);
        // Recover from a poisoned lock rather than failing every later call:
        // the cache holds token entries plus mint times, with no cross-field
        // invariant to restore.
        let mut cached = self
            .cached
            .lock()
            .unwrap_or_else(|poison| poison.into_inner());
        if let Some(entry) = cached.get(service) {
            if now.saturating_duration_since(entry.minted_at) < reuse {
                return Ok(Some(entry.token.clone()));
            }
        }
        let token = mint_service_token(service, secret)?;
        // Drop expired entries so the map stays bounded to recently used
        // service identities.
        cached.retain(|_, entry| now.saturating_duration_since(entry.minted_at) < reuse);
        cached.insert(
            service.to_string(),
            CachedToken {
                token: token.clone(),
                minted_at: now,
            },
        );
        Ok(Some(token))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::Duration;

    fn claims_of(token: &str, secret: &str) -> ServiceClaims {
        use jsonwebtoken::{decode, DecodingKey, Validation};
        let mut v = Validation::new(jsonwebtoken::Algorithm::HS256);
        v.validate_exp = false;
        decode::<ServiceClaims>(token, &DecodingKey::from_secret(secret.as_bytes()), &v)
            .unwrap()
            .claims
    }

    #[test]
    fn roundtrip_and_reject_unknown() {
        let t = mint_service_token("gateway/0.1.0", "secret").unwrap();
        let c = verify_service_token(&t, "secret").unwrap();
        assert_eq!(c.sub, "gateway/0.1.0");
        assert!(verify_service_token(&t, "wrong").is_err());
        assert!(verify_service_token("garbage", "secret").is_err());
    }

    #[test]
    fn minted_claims_are_sub_and_exp_within_the_ttl() {
        let t = mint_service_token("gateway/0.1.0", "secret").unwrap();
        let c = claims_of(&t, "secret");
        assert_eq!(c.sub, "gateway/0.1.0");
        // exp is at most now+60 (the receiver's contract) and still in the future.
        let now = chrono::Utc::now().timestamp();
        assert!(c.exp as i64 <= now + SERVICE_TOKEN_TTL_SECONDS);
        assert!(c.exp as i64 > now);
        // The receiver's HS256 gate accepts exactly this shape.
        assert_eq!(verify_service_token(&t, "secret").unwrap().sub, c.sub);
    }

    #[test]
    fn cached_token_reuses_within_the_margin_and_remints_at_it() {
        let src = ServiceTokenSource::new("secret");
        let t0 = Instant::now();
        let first = src.bearer_at("gateway/0.1.0", t0).unwrap().unwrap();
        // Still ≤29s old: reuse the same JWT (no second mint).
        assert_eq!(
            src.bearer_at("gateway/0.1.0", t0 + Duration::from_secs(29))
                .unwrap()
                .unwrap(),
            first
        );
        // At the 30s margin it must re-mint: a cached token never carries
        // less than half its TTL.
        let remint_at = t0 + Duration::from_secs(SERVICE_TOKEN_REUSE_SECONDS);
        let second = src.bearer_at("gateway/0.1.0", remint_at).unwrap().unwrap();
        assert_eq!(
            src.cached
                .lock()
                .unwrap()
                .get("gateway/0.1.0")
                .unwrap()
                .minted_at,
            remint_at
        );
        assert_eq!(claims_of(&second, "secret").sub, "gateway/0.1.0");
    }

    #[test]
    fn cache_is_keyed_by_service_identity() {
        let src = ServiceTokenSource::new("secret");
        let t0 = Instant::now();
        let gateway = src.bearer_at("gateway/0.1.0", t0).unwrap().unwrap();
        let runtime = src
            .bearer_at("provider-runtime/0.1.0", t0)
            .unwrap()
            .unwrap();
        assert_ne!(gateway, runtime, "distinct identities need distinct JWTs");
        assert_eq!(claims_of(&gateway, "secret").sub, "gateway/0.1.0");
        assert_eq!(claims_of(&runtime, "secret").sub, "provider-runtime/0.1.0");
        // Each identity reuses its own cached token within the margin.
        assert_eq!(
            src.bearer_at("gateway/0.1.0", t0 + Duration::from_secs(29))
                .unwrap()
                .unwrap(),
            gateway
        );
        assert_eq!(
            src.bearer_at("provider-runtime/0.1.0", t0 + Duration::from_secs(29))
                .unwrap()
                .unwrap(),
            runtime
        );
        // At the margin both re-mint independently.
        let gateway2 = src
            .bearer_at("gateway/0.1.0", t0 + Duration::from_secs(30))
            .unwrap()
            .unwrap();
        let runtime2 = src
            .bearer_at("provider-runtime/0.1.0", t0 + Duration::from_secs(30))
            .unwrap()
            .unwrap();
        assert_eq!(claims_of(&gateway2, "secret").sub, "gateway/0.1.0");
        assert_eq!(claims_of(&runtime2, "secret").sub, "provider-runtime/0.1.0");
    }

    #[test]
    fn unconfigured_secret_yields_no_bearer() {
        for blank in ["", "   "] {
            let src = ServiceTokenSource::new(blank);
            assert!(!src.is_configured());
            assert!(src.bearer("gateway/0.1.0").unwrap().is_none());
            assert!(src.cached.lock().unwrap().is_empty());
        }
    }

    #[test]
    fn debug_never_leaks_the_secret_or_the_token() {
        let src = ServiceTokenSource::new("super-secret");
        let token = src.bearer("gateway/0.1.0").unwrap().unwrap();
        let dbg = format!("{src:?}");
        assert!(!dbg.contains("super-secret"), "secret leaked: {dbg}");
        assert!(!dbg.contains(&token), "token leaked: {dbg}");
        assert!(dbg.contains("configured"));
    }
}
