//! Service-identity tokens (cutover): the gateway presents a short-lived HS256 JWT
//! as `service_identity` on internal calls; callees reject unknown callers
//! (§3). Uses the pinned `jsonwebtoken` dep; no new crypto.

use crate::error::AppError;
use serde::{Deserialize, Serialize};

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
        exp: (chrono::Utc::now().timestamp() + 60) as usize,
    };
    encode(
        &Header::default(),
        &claims,
        &EncodingKey::from_secret(secret.as_bytes()),
    )
    .map_err(|e| AppError::validation(format!("service token mint failed: {e}")))
}

/// Verify a peer service token. Unknown/expired callers are rejected.
pub fn verify_service_token(token: &str, secret: &str) -> Result<ServiceClaims, AppError> {
    use jsonwebtoken::{decode, DecodingKey, Validation};
    let mut v = Validation::new(jsonwebtoken::Algorithm::HS256);
    v.validate_exp = true;
    decode::<ServiceClaims>(token, &DecodingKey::from_secret(secret.as_bytes()), &v)
        .map(|d| d.claims)
        .map_err(|_| AppError::unauthenticated("unknown service caller"))
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn roundtrip_and_reject_unknown() {
        let t = mint_service_token("gateway/0.1.0", "secret").unwrap();
        let c = verify_service_token(&t, "secret").unwrap();
        assert_eq!(c.sub, "gateway/0.1.0");
        assert!(verify_service_token(&t, "wrong").is_err());
        assert!(verify_service_token("garbage", "secret").is_err());
    }
}
