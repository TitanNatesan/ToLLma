//! Key/spend/model-entry/pricing ports (`KeyContextProvider` trait + siblings).
//!
//! Contract sources: `key_context.schema.json` ← `services/api_keys/keys.py`,
//! `model_entry.schema.json` ← `models/registered_model.py` + repository
//! intelligence, `pricing_snapshot.schema.json` ← `services/gateway/costing.py`.
//!
//! Same-process Python fallback is NOT available to Rust — these are traits.
//! Tests use [`StubProviders`]; cutover wires HTTP implementations against
//! platform-workspace (`GET /internal/v1/key-context`, `GET /internal/v1/model-entry`,
//! `POST /internal/v1/ledger-append`).

use crate::{costing::PriceSet, error::AppError};
use async_trait::async_trait;
use rust_decimal::Decimal;
use serde::{Deserialize, Serialize};

// --- KeyContext (verbatum `services/api_keys/keys.py:57-105`) ---------------

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ModelPermission {
    #[serde(default)]
    pub provider_id: Option<String>,
    #[serde(default)]
    pub model_id: Option<String>,
    #[serde(default = "default_true")]
    pub enabled: bool,
    #[serde(default)]
    pub max_budget: Option<Decimal>,
    #[serde(default)]
    pub rpm: Option<i64>,
    #[serde(default)]
    pub tpm: Option<i64>,
}
fn default_true() -> bool {
    true
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct KeyPolicy {
    #[serde(default)]
    pub max_budget_usd: Option<Decimal>,
    #[serde(default)]
    pub budget_reset_days: Option<i64>,
    #[serde(default)]
    pub expires_at: Option<String>,
    #[serde(default)]
    pub rpm: Option<i64>,
    #[serde(default)]
    pub rph: Option<i64>,
    #[serde(default)]
    pub rpd: Option<i64>,
    #[serde(default)]
    pub tpm: Option<i64>,
    #[serde(default)]
    pub tpd: Option<i64>,
    #[serde(default)]
    pub daily_spend_limit: Option<Decimal>,
    #[serde(default)]
    pub monthly_spend_limit: Option<Decimal>,
}

#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct KeyContext {
    pub key_id: String,
    pub user_id: String,
    #[serde(default)]
    pub org_id: Option<String>,
    #[serde(default)]
    pub name: String,
    #[serde(default)]
    pub key_prefix: String,
    #[serde(default = "default_true")]
    pub enabled: bool,
    #[serde(default)]
    pub expires_at: Option<String>,
    #[serde(default)]
    pub policy: KeyPolicy,
    #[serde(default)]
    pub model_permissions: Vec<ModelPermission>,
    #[serde(default)]
    pub allow_rules: Vec<String>,
    #[serde(default)]
    pub deny_rules: Vec<String>,
    #[serde(default = "default_true")]
    pub owner_is_active: bool,
    #[serde(default)]
    pub owner_is_deleted: bool,
    #[serde(default)]
    pub owner_pending_deletion: bool,
}

impl KeyContext {
    /// Allow-list: any enabled matching row permits; empty = unrestricted.
    pub fn model_allowed(&self, provider_id: &str, model_id: &str) -> bool {
        if self.model_permissions.is_empty() {
            return true;
        }
        self.model_override(provider_id, model_id).is_some()
    }
    pub fn model_override(&self, provider_id: &str, model_id: &str) -> Option<&ModelPermission> {
        self.model_permissions.iter().find(|p| {
            if !p.enabled {
                return false;
            }
            if let Some(pid) = &p.provider_id {
                if pid != provider_id {
                    return false;
                }
            }
            if let Some(mid) = &p.model_id {
                if mid != model_id {
                    return false;
                }
            }
            true
        })
    }
    pub fn is_expired(&self, now_rfc3339: Option<&str>) -> bool {
        // String compare works for RFC3339 UTC timestamps; unparsable → expired-safe false.
        let now = now_rfc3339
            .map(str::to_string)
            .unwrap_or_else(|| chrono::Utc::now().to_rfc3339());
        [&self.expires_at, &self.policy.expires_at]
            .iter()
            .copied()
            .flatten()
            .any(|m| m <= &now)
    }
}

// --- ModelEntry / PricingSnapshot -------------------------------------------

/// m8: per contract §9 the catalog model-entry carries input/output prices only —
/// there is deliberately NO reasoning rate field. Reasoning tokens price at
/// the output rate via `costing::calculate` (reasoning-falls-to-output).
#[derive(Debug, Clone, Default, Serialize, Deserialize)]
pub struct ModelEntry {
    pub model_id: String,
    #[serde(default)]
    pub name: String,
    #[serde(default)]
    pub provider_id: Option<String>,
    #[serde(default)]
    pub provider_type: Option<String>,
    #[serde(default)]
    pub primary_endpoint: Option<String>,
    #[serde(default)]
    pub input_price: Option<Decimal>,
    #[serde(default)]
    pub output_price: Option<Decimal>,
    #[serde(default)]
    pub priced: bool,
    #[serde(default)]
    pub pricing_pin: Option<String>,
    #[serde(default)]
    pub context_window: Option<i64>,
    #[serde(default)]
    pub max_output_tokens: Option<i64>,
}

impl ModelEntry {
    pub fn price_set(&self) -> PriceSet {
        PriceSet {
            input: self.input_price.unwrap_or(Decimal::ZERO),
            output: self.output_price.unwrap_or(Decimal::ZERO),
            ..Default::default()
        }
    }
}

// --- traits ------------------------------------------------------------------

/// platform-workspace `GET /internal/v1/key-context` (bulk, cached 30s). Same-process Python
/// fallback is NOT available to Rust — stub in tests, HTTP at cutover.
#[async_trait]
pub trait KeyContextProvider: Clone + Send + Sync + 'static {
    /// BUG-2: `request_id` is threaded for the §3 `X-Request-ID` header —
    /// platform-workspace rejects headerless internal calls with 422.
    async fn key_context(&self, bearer: &str, request_id: &str) -> Result<KeyContext, AppError>;
}

/// Postgres spend fallback + pool checks (`key_policy.postgres_deny` parity).
/// Stubbed: platform-workspace owns the ledger; the gateway fails closed when unreadable.
#[async_trait]
pub trait SpendProvider: Clone + Send + Sync + 'static {
    async fn spend_since(
        &self,
        ctx: &KeyContext,
        since_rfc3339: &str,
        request_id: &str,
    ) -> Result<Decimal, AppError>;
    async fn org_cap_usd(&self, ctx: &KeyContext) -> Result<Option<Decimal>, AppError>;
}

/// Catalog `GET /internal/v1/model-entry`: best-effort; miss ⇒ registered-model
/// prices, never blocks. `priced=false` ⇒ money NULL downstream.
#[async_trait]
pub trait ModelCatalog: Clone + Send + Sync + 'static {
    async fn model_entry(
        &self,
        provider_type: &str,
        model_identifier: &str,
    ) -> Result<ModelEntry, AppError>;
}

/// BUG-1: platform-workspace credential broker (`POST /internal/v1/credential-mint`,
/// ADR-11 APPROVED). Mints one single-use ref per request; provider-runtime redeems it.
/// Fail-closed 503 when the broker is unreachable — never send provider-runtime an
/// unbacked or missing ref.
#[async_trait]
pub trait CredentialBroker: Clone + Send + Sync + 'static {
    async fn mint_credential_ref(
        &self,
        provider_id: &str,
        request_id: &str,
    ) -> Result<crate::upstream::CredentialRef, AppError>;
}

/// Ledger fan-out: the broker owns `api_request_logs`, the catalog owns `request_logs` +
/// `messages`. The gateway never opens PG to owner tables.
#[async_trait]
pub trait LedgerSink: Clone + Send + Sync + 'static {
    async fn ledger_append(
        &self,
        target: &str,
        request_id: &str,
        row: &serde_json::Value,
    ) -> Result<(), AppError>;
}

// --- stub (tests + local dev without platform-workspace) ----------------------------

#[derive(Debug, Clone, Default)]
pub struct StubProviders {
    pub ctx: Option<KeyContext>,
    pub entry: Option<ModelEntry>,
    pub spend: Decimal,
    pub credential_ref: Option<crate::upstream::CredentialRef>,
    pub fail_ledger: bool,
    pub policies: Vec<crate::guardrails::PolicyView>,
    pub ledger: std::sync::Arc<tokio::sync::Mutex<Vec<(String, String, serde_json::Value)>>>,
}

impl StubProviders {
    pub fn with_ctx(ctx: KeyContext) -> Self {
        Self {
            ctx: Some(ctx),
            ..Default::default()
        }
    }
}

#[async_trait]
impl KeyContextProvider for StubProviders {
    async fn key_context(&self, bearer: &str, _request_id: &str) -> Result<KeyContext, AppError> {
        if bearer.is_empty() {
            return Err(AppError::unauthenticated("missing bearer token"));
        }
        self.ctx
            .clone()
            .ok_or_else(|| AppError::not_found("api key not found"))
    }
}
#[async_trait]
impl SpendProvider for StubProviders {
    async fn spend_since(
        &self,
        _ctx: &KeyContext,
        _since: &str,
        _request_id: &str,
    ) -> Result<Decimal, AppError> {
        Ok(self.spend)
    }
    async fn org_cap_usd(&self, _ctx: &KeyContext) -> Result<Option<Decimal>, AppError> {
        Ok(None)
    }
}
#[async_trait]
impl ModelCatalog for StubProviders {
    async fn model_entry(
        &self,
        _provider_type: &str,
        model_identifier: &str,
    ) -> Result<ModelEntry, AppError> {
        // m11: stub miss pins `registered-model` like every other miss path.
        Ok(self.entry.clone().unwrap_or(ModelEntry {
            model_id: model_identifier.into(),
            name: model_identifier.into(),
            priced: false,
            pricing_pin: Some("registered-model".into()),
            ..Default::default()
        }))
    }
}
#[async_trait]
impl LedgerSink for StubProviders {
    async fn ledger_append(
        &self,
        target: &str,
        request_id: &str,
        row: &serde_json::Value,
    ) -> Result<(), AppError> {
        // BUG-3 test seam: fail the append to prove fail-closed settle.
        if self.fail_ledger {
            return Err(AppError::new(
                crate::error::ErrorCode::DatabaseError,
                503,
                "ledger unreachable",
            ));
        }
        self.ledger
            .lock()
            .await
            .push((target.into(), request_id.into(), row.clone()));
        Ok(())
    }
}

#[async_trait]
impl CredentialBroker for StubProviders {
    async fn mint_credential_ref(
        &self,
        _provider_id: &str,
        _request_id: &str,
    ) -> Result<crate::upstream::CredentialRef, AppError> {
        self.credential_ref.clone().ok_or_else(|| {
            AppError::new(
                crate::error::ErrorCode::DatabaseError,
                503,
                "credential broker unavailable",
            )
        })
    }
}

#[async_trait]
impl crate::routes::PolicySource for StubProviders {
    async fn policies(&self, _stage: &str) -> Vec<crate::guardrails::PolicyView> {
        self.policies.clone()
    }
}

// StubUpstream lives in upstream; TestPorts composes base + upstream stub for the app layer.
#[derive(Debug, Clone, Default)]
pub struct TestPorts {
    pub base: StubProviders,
    pub s2: crate::upstream::StubUpstream,
}

#[async_trait]
impl crate::providers::KeyContextProvider for TestPorts {
    async fn key_context(&self, bearer: &str, request_id: &str) -> Result<KeyContext, AppError> {
        self.base.key_context(bearer, request_id).await
    }
}
#[async_trait]
impl SpendProvider for TestPorts {
    async fn spend_since(
        &self,
        ctx: &KeyContext,
        since: &str,
        request_id: &str,
    ) -> Result<Decimal, AppError> {
        self.base.spend_since(ctx, since, request_id).await
    }
    async fn org_cap_usd(&self, ctx: &KeyContext) -> Result<Option<Decimal>, AppError> {
        self.base.org_cap_usd(ctx).await
    }
}
#[async_trait]
impl ModelCatalog for TestPorts {
    async fn model_entry(&self, provider_type: &str, id: &str) -> Result<ModelEntry, AppError> {
        self.base.model_entry(provider_type, id).await
    }
}
#[async_trait]
impl CredentialBroker for TestPorts {
    async fn mint_credential_ref(
        &self,
        provider_id: &str,
        request_id: &str,
    ) -> Result<crate::upstream::CredentialRef, AppError> {
        self.base.mint_credential_ref(provider_id, request_id).await
    }
}
#[async_trait]
impl LedgerSink for TestPorts {
    async fn ledger_append(
        &self,
        t: &str,
        r: &str,
        row: &serde_json::Value,
    ) -> Result<(), AppError> {
        self.base.ledger_append(t, r, row).await
    }
}
#[async_trait]
impl crate::routes::PolicySource for TestPorts {
    async fn policies(&self, stage: &str) -> Vec<crate::guardrails::PolicyView> {
        self.base.policies(stage).await
    }
}
#[async_trait]
impl crate::upstream::StreamUpstream for TestPorts {
    async fn invoke_stream(
        &self,
        req: &crate::upstream::InvokeRequest,
        t: f64,
    ) -> Result<crate::upstream::ChunkStream, AppError> {
        self.s2.invoke_stream(req, t).await
    }
    async fn invoke_once(
        &self,
        req: &crate::upstream::InvokeRequest,
        t: f64,
    ) -> Result<crate::upstream::ChatResultData, AppError> {
        self.s2.invoke_once(req, t).await
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn allow_list_semantics_match_python() {
        let mut ctx = KeyContext {
            key_id: "k".into(),
            user_id: "u".into(),
            org_id: None,
            name: "".into(),
            key_prefix: "".into(),
            enabled: true,
            expires_at: None,
            policy: KeyPolicy::default(),
            model_permissions: vec![],
            allow_rules: vec![],
            deny_rules: vec![],
            owner_is_active: true,
            owner_is_deleted: false,
            owner_pending_deletion: false,
        };
        assert!(ctx.model_allowed("p", "m")); // empty = unrestricted
        ctx.model_permissions = vec![ModelPermission {
            provider_id: Some("p".into()),
            model_id: None,
            enabled: true,
            ..Default::default()
        }];
        assert!(ctx.model_allowed("p", "anything"));
        assert!(!ctx.model_allowed("other", "m"));
        ctx.model_permissions[0].enabled = false;
        assert!(!ctx.model_allowed("p", "m"));
    }
    #[test]
    fn unknown_fields_ignored_forward_compat() {
        let v: KeyContext = serde_json::from_value(serde_json::json!({
            "key_id": "k", "user_id": "u", "future_field": 123,
            "policy": {"rpm": 5, "another_new": true}
        }))
        .unwrap();
        assert_eq!(v.key_id, "k");
        assert_eq!(v.policy.rpm, Some(5));
    }
}
