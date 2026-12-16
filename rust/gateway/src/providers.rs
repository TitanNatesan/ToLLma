//! Key/spend/model-entry/pricing ports (`KeyContextProvider` trait + siblings).
//!
//! Contract sources: `key_context.schema.json` ← `services/api_keys/keys.py`,
//! `model_entry.schema.json` ← `models/registered_model.py` + repository
//! intelligence, `pricing_snapshot.schema.json` ← `services/gateway/costing.py`.
//!
//! Same-process Python fallback is NOT available to Rust — these are traits.
//! Tests use [`StubProviders`]; cutover wires HTTP implementations against
//! platform-workspace (`POST /internal/v1/key-context`,
//! `POST /internal/v1/model-entry`, canonical `/internal/v1/accounting/*`).

use crate::{costing::PriceSet, error::AppError};
use async_trait::async_trait;
use rust_decimal::Decimal;
use serde::{Deserialize, Serialize};

// --- KeyContext (verbatim `services/api_keys/keys.py` context build) ---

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
    /// Additive `KeyContextOut.org_max_spend_usd` (`api/keys/internal.py:85,129`):
    /// `Organization.max_spend` for an org-scoped key, decimal string on the
    /// wire; None for personal keys, missing/soft-deleted orgs, or lookup
    /// errors (Python `org_cap_usd` fail-open). Never a per-key cap.
    #[serde(default)]
    pub org_max_spend_usd: Option<Decimal>,
}

impl KeyContext {
    /// Allow-list: any enabled matching row permits; empty = unrestricted.
    /// `provider_id`/`model_id` are the canonical row UUIDs (`Provider.id` /
    /// `AIModel.id`), never display labels.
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
    /// Owner scope for durable holds (CALLER RULE): an org-scoped key reserves
    /// under (`org`, own `org_id`); a personal key under (`user`, `user_id`).
    /// Never the assignee's other orgs, never widened — mirrors
    /// [`ModelEntryScope::from_key_context`].
    pub fn budget_scope(&self) -> (String, String) {
        match self.org_id.iter().find(|s| !s.trim().is_empty()) {
            Some(org) => ("org".into(), org.clone()),
            None => ("user".into(), self.user_id.clone()),
        }
    }
    pub fn is_expired(&self, now_rfc3339: Option<&str>) -> bool {
        // Datetime compare (Python `keys.py:140-145` parity: aware `moment <= now`).
        // String comparison is wrong across mixed offsets (`+05:00` vs `Z`).
        let now = now_rfc3339
            .and_then(parse_expiry_moment)
            .unwrap_or_else(chrono::Utc::now);
        [&self.expires_at, &self.policy.expires_at]
            .iter()
            .copied()
            .flatten()
            .any(|m| is_moment_expired(m, &now))
    }
}

/// Parse one expiry timestamp. Accepts RFC3339 with any offset (covers Python
/// `datetime.isoformat()` output incl. `Z`) plus naive `YYYY-MM-DDTHH:MM:SS`
/// (assumed UTC, matching platform-workspace's tz-aware UTC storage).
fn parse_expiry_moment(s: &str) -> Option<chrono::DateTime<chrono::Utc>> {
    let s = s.trim();
    if let Ok(dt) = chrono::DateTime::parse_from_rfc3339(s) {
        return Some(dt.with_timezone(&chrono::Utc));
    }
    for fmt in ["%Y-%m-%dT%H:%M:%S%.f", "%Y-%m-%d %H:%M:%S%.f"] {
        if let Ok(naive) = chrono::NaiveDateTime::parse_from_str(s, fmt) {
            return Some(naive.and_utc());
        }
    }
    None
}

/// One expiry claim: empty means absent (Python `_dt` maps falsy to `None`);
/// a non-empty unparsable value fails CLOSED (Python raises at context build,
/// so the request is denied there too — never treated as "no expiry").
fn is_moment_expired(raw: &str, now: &chrono::DateTime<chrono::Utc>) -> bool {
    if raw.trim().is_empty() {
        return false;
    }
    match parse_expiry_moment(raw) {
        Some(m) => m <= *now,
        None => true,
    }
}

// --- ModelEntry / PricingSnapshot -------------------------------------------

/// Catalog model-entry (`model_entry.schema.json`): input/output plus the
/// cache read/write rates. There is deliberately NO reasoning rate field:
/// reasoning tokens price at the output rate via `costing::calculate`
/// (reasoning-falls-to-output), matching `costing.py::prices_for_model`.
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
    pub cache_read_price: Option<Decimal>,
    #[serde(default)]
    pub cache_write_price: Option<Decimal>,
    #[serde(default)]
    pub priced: bool,
    #[serde(default)]
    pub pricing_pin: Option<String>,
    #[serde(default)]
    pub context_window: Option<i64>,
    #[serde(default)]
    pub max_output_tokens: Option<i64>,
    /// Canonical model identity: the `AIModel.id` row UUID (POST
    /// `/internal/v1/model-entry`, `api/repository/internal.py:238`). This is
    /// the ONLY value that may feed allow-list comparisons, model-scoped
    /// limit overrides, `request_logs.model_id` or guardrail `model_id`
    /// metadata. The `model_id` label above stays display/upstream-only.
    /// `None` only on the repository-only fallback (unreachable when scoped).
    #[serde(default)]
    pub model_row_id: Option<String>,
    /// Attribution label of the row's owner (`user:<uuid>` / `org:<uuid>` /
    /// `system`, `internal.py:93-102`). Logging only — never authorization.
    #[serde(default)]
    pub owner_scope: Option<String>,
}

impl ModelEntry {
    pub fn price_set(&self) -> PriceSet {
        PriceSet {
            input: self.input_price.unwrap_or(Decimal::ZERO),
            output: self.output_price.unwrap_or(Decimal::ZERO),
            // RW-06: cache rates are billed, never silently zeroed
            // (`costing.py:114-119` reads the same model fields).
            cache_read: self.cache_read_price.unwrap_or(Decimal::ZERO),
            cache_write: self.cache_write_price.unwrap_or(Decimal::ZERO),
            ..Default::default()
        }
    }
}

/// One active catalog row visible to the key owner (`list_public_models`
/// parity, `public_gateway/service.py:318-343`). The row UUIDs are the
/// allow-list comparison keys; the display pair builds `/v1/models` ids and
/// `/v1/me` model names (`provider.name/model.model_id`).
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct CatalogModel {
    #[serde(default)]
    pub provider_id: String,
    #[serde(default)]
    pub provider_name: String,
    #[serde(default)]
    pub model_row_id: String,
    #[serde(default)]
    pub model_id: String,
    #[serde(default)]
    pub name: String,
    /// Unix seconds (`int(model.created_at.timestamp())`); absent → 0.
    #[serde(default)]
    pub created_at: Option<i64>,
}

/// Recorded model-listing calls (test seam): the owner scope each one sent.
pub type ModelListCallLog = std::sync::Arc<tokio::sync::Mutex<Vec<ModelEntryScope>>>;

/// Recorded key-context lookups (test seam): the raw credential each one used.
pub type KeyCallLog = std::sync::Arc<tokio::sync::Mutex<Vec<String>>>;

/// Recorded catalog calls (test seam): provider hint, identifier, scope.
pub type ModelEntryCallLog =
    std::sync::Arc<tokio::sync::Mutex<Vec<(Option<String>, String, ModelEntryScope)>>>;

/// Owner scope for catalog model resolution: the key owner's `user_id` plus
/// the key's OWN org ids. Pinned from [`KeyContext`] as `[org_id]` for an
/// org-scoped key and `[]` for a personal key — NEVER the assignee's other
/// active orgs (API_CONTRACTS scoped `model-entry` CALLER RULE;
/// `api/public_gateway/_shared.py:425-435`).
#[derive(Debug, Clone, Default, PartialEq, Eq)]
pub struct ModelEntryScope {
    pub user_id: String,
    pub org_ids: Vec<String>,
}

impl ModelEntryScope {
    /// The key's own scope, nothing wider.
    pub fn from_key_context(ctx: &KeyContext) -> Self {
        Self {
            user_id: ctx.user_id.clone(),
            // Empty/whitespace org id is "no org scope", never a malformed
            // UUID on the wire (same blank filter as accounting scope ids).
            org_ids: ctx
                .org_id
                .iter()
                .filter(|s| !s.trim().is_empty())
                .cloned()
                .collect(),
        }
    }
}

// --- traits ------------------------------------------------------------------

/// platform-workspace `POST /internal/v1/key-context` (the live port caches
/// the resolved context for 30s). Same-process Python fallback is NOT
/// available to Rust — stub in tests, HTTP at cutover.
#[async_trait]
pub trait KeyContextProvider: Clone + Send + Sync + 'static {
    /// BUG-2: `request_id` is threaded for the §3 `X-Request-ID` header —
    /// platform-workspace rejects headerless internal calls with 422.
    /// `deadline_ms` clamps the transport timeout (50s default) to the
    /// request's remaining budget.
    async fn key_context(
        &self,
        bearer: &str,
        request_id: &str,
        deadline_ms: Option<u64>,
    ) -> Result<KeyContext, AppError>;
}

/// Catalog `POST /internal/v1/model-entry`: best-effort; a transport miss ⇒
/// registered-model prices, never blocks. `priced=false` ⇒ money NULL
/// downstream. A scoped 404 (`model not found`) is a denial, not a miss: the
/// caller must never fall back to an ownerless row.
///
/// `provider_type` is the `ProviderType` enum spelling when the identifier
/// hint maps to one (never a bare label); `scope` is mandatory so the
/// unscoped historical lookup cannot be reached from the request path.
#[async_trait]
pub trait ModelCatalog: Clone + Send + Sync + 'static {
    async fn model_entry(
        &self,
        provider_type: Option<&str>,
        model_identifier: &str,
        scope: &ModelEntryScope,
        request_id: &str,
        deadline_ms: Option<u64>,
    ) -> Result<ModelEntry, AppError>;

    /// Owner-scoped listing of active provider/model rows for `GET /v1/models`
    /// and the `models`/`model_count` fields of `GET /v1/me`
    /// (`list_public_models` parity). Allow-list filtering stays in the
    /// gateway: it owns the `KeyContext`, this port only returns rows the
    /// owner may see.
    ///
    /// Wire (`model_list.schema.json`): `POST /internal/v1/model-list` with
    /// §3 headers, request `{user_id, org_ids}` and reply
    /// `{items: [{provider_id, provider_name, model_row_id, model_id, name,
    /// created_at}]}`. The endpoint applies the Python scope filter (org_ids
    /// non-empty → `Provider.org_id IN org_ids`; else `Provider.org_id IS
    /// NULL AND Provider.user_id = user_id`) plus the provider/model
    /// `is_deleted`/`is_active` predicates - the gateway never widens it.
    /// Any failure is Err: `/v1/models` answers 503 and `/v1/me` omits the
    /// listing fields, never a fabricated empty list.
    async fn list_models(
        &self,
        scope: &ModelEntryScope,
        request_id: &str,
        deadline_ms: Option<u64>,
    ) -> Result<Vec<CatalogModel>, AppError>;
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
        deadline_ms: Option<u64>,
    ) -> Result<crate::upstream::CredentialRef, AppError>;
}

/// platform-workspace `POST /internal/v1/prompt-log-append`
/// (`prompt_log_append.schema.json`, `api/request_logs/internal.py:418-542`):
/// the workspace owner persists one capture payload through its own policy
/// engine. FAIL-OPEN by design (`capture.py:1-6`): callers warn and move on;
/// the response and the ledger outcome never depend on this delivery.
#[async_trait]
pub trait PromptLogSink: Clone + Send + Sync + 'static {
    async fn prompt_log_append(
        &self,
        request_id: &str,
        payload: &serde_json::Value,
        deadline_ms: Option<u64>,
    ) -> Result<(), AppError>;
}

// --- Canonical accounting (platform-workspace owner) -------------------------
//
// Owner: platform-workspace `/internal/v1/accounting/{reserve,finalize,refund,
// snapshot}` (`api/accounting/router.py` + `schemas.py`). PostgreSQL
// `usage_ledger` + durable `budget_holds` are the single financial authority;
// finalize commits ledger + hold + legacy projection + outbox atomically, and
// refund is the zero-usage finalize alias. The gateway is a thin HTTP seam:
// fail closed on transport/timeout/malformed, preserve the backend error
// taxonomy, and never invent money authority locally.

/// Default hold TTL seconds (`services/accounting/service.py`).
pub const ACCOUNTING_HOLD_TTL_SECONDS: u64 = 300;

/// `POST /internal/v1/accounting/reserve` input (`AccountingReserveIn`).
#[derive(Debug, Clone, Default)]
pub struct AccountingReserveRequest {
    pub request_id: String,
    pub source: String,
    pub request_fingerprint: Option<String>,
    pub user_id: Option<String>,
    pub organization_id: Option<String>,
    pub api_key_id: Option<String>,
    pub provider_id: Option<String>,
    pub model_id: Option<String>,
    pub conversation_id: Option<String>,
    pub message_id: Option<String>,
    pub agent_run_id: Option<String>,
    pub endpoint: Option<String>,
    pub estimated_tokens: i64,
    pub estimated_cost_usd: Option<Decimal>,
    pub estimated_micros: Option<i64>,
    pub ttl_seconds: Option<u64>,
    pub run_id: Option<String>,
    pub provider_label: Option<String>,
    pub model_label: Option<String>,
    pub deadline_ms: Option<u64>,
}

impl AccountingReserveRequest {
    /// Wire body (`AccountingReserveIn`); optional absent fields are omitted,
    /// money rides as a Decimal string.
    pub fn to_wire(&self) -> serde_json::Value {
        let mut body = serde_json::Map::new();
        body.insert("request_id".into(), self.request_id.clone().into());
        body.insert("source".into(), self.source.clone().into());
        body.insert(
            "estimated_tokens".into(),
            self.estimated_tokens.max(0).into(),
        );
        let mut put_str = |k: &str, v: &Option<String>| {
            if let Some(s) = v.as_deref().map(str::trim).filter(|s| !s.is_empty()) {
                body.insert(k.into(), s.to_string().into());
            }
        };
        put_str("request_fingerprint", &self.request_fingerprint);
        put_str("user_id", &self.user_id);
        put_str("organization_id", &self.organization_id);
        put_str("api_key_id", &self.api_key_id);
        put_str("provider_id", &self.provider_id);
        put_str("model_id", &self.model_id);
        put_str("conversation_id", &self.conversation_id);
        put_str("message_id", &self.message_id);
        put_str("agent_run_id", &self.agent_run_id);
        put_str("endpoint", &self.endpoint);
        put_str("run_id", &self.run_id);
        put_str("provider_label", &self.provider_label);
        put_str("model_label", &self.model_label);
        if let Some(cost) = self.estimated_cost_usd {
            body.insert(
                "estimated_cost_usd".into(),
                crate::costing::py_money_str(cost).into(),
            );
        }
        if let Some(micros) = self.estimated_micros {
            body.insert("estimated_micros".into(), micros.max(0).into());
        }
        if let Some(ttl) = self.ttl_seconds {
            body.insert("ttl_seconds".into(), ttl.into());
        }
        serde_json::Value::Object(body)
    }
}

/// `POST /internal/v1/accounting/reserve` reply (`AccountingReserveOut`).
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct AccountingHold {
    #[serde(default)]
    pub hold_id: Option<String>,
    pub status: String,
    #[serde(default)]
    pub deduped: bool,
    #[serde(default)]
    pub expires_at: Option<String>,
    #[serde(default)]
    pub amount_micros: i64,
    #[serde(default)]
    pub request_id: String,
    #[serde(default)]
    pub scope_type: Option<String>,
    #[serde(default)]
    pub scope_id: Option<String>,
}

/// `POST /internal/v1/accounting/finalize` input (`AccountingFinalizeIn`).
#[derive(Debug, Clone, Default)]
pub struct AccountingFinalizeRequest {
    pub request_id: String,
    pub hold_id: Option<String>,
    pub source: Option<String>,
    pub status: String,
    pub request_fingerprint: Option<String>,
    pub user_id: Option<String>,
    pub organization_id: Option<String>,
    pub api_key_id: Option<String>,
    pub provider_id: Option<String>,
    pub model_id: Option<String>,
    pub conversation_id: Option<String>,
    pub message_id: Option<String>,
    pub agent_run_id: Option<String>,
    pub endpoint: Option<String>,
    pub prompt_tokens: Option<i64>,
    pub completion_tokens: Option<i64>,
    pub cache_read_tokens: Option<i64>,
    pub cache_write_tokens: Option<i64>,
    pub reasoning_tokens: Option<i64>,
    pub total_tokens: Option<i64>,
    pub input_cost_usd: Option<Decimal>,
    pub output_cost_usd: Option<Decimal>,
    pub total_cost_usd: Option<Decimal>,
    pub cache_read_cost_usd: Option<Decimal>,
    pub cache_write_cost_usd: Option<Decimal>,
    pub reasoning_cost_usd: Option<Decimal>,
    pub currency: String,
    pub usage_estimated: bool,
    pub pricing_version: Option<String>,
    pub latency_ms: Option<f64>,
    pub request_started_at: Option<String>,
    pub request_completed_at: Option<String>,
    pub error_code: Option<String>,
    pub provider_label: Option<String>,
    pub model_label: Option<String>,
    pub is_streaming: bool,
    pub is_regeneration: bool,
    pub ip_address: Option<String>,
    pub user_agent: Option<String>,
    pub projection: Option<String>,
    pub event_request_id: Option<String>,
    pub reason: Option<String>,
    pub allow_request_id_mismatch: bool,
    pub deadline_ms: Option<u64>,
}

impl AccountingFinalizeRequest {
    pub fn to_wire(&self) -> serde_json::Value {
        let mut body = serde_json::Map::new();
        body.insert("request_id".into(), self.request_id.clone().into());
        body.insert(
            "status".into(),
            if self.status.is_empty() {
                "success".to_string()
            } else {
                self.status.clone()
            }
            .into(),
        );
        body.insert(
            "currency".into(),
            if self.currency.is_empty() {
                "USD".to_string()
            } else {
                self.currency.clone()
            }
            .into(),
        );
        body.insert("usage_estimated".into(), self.usage_estimated.into());
        body.insert("is_streaming".into(), self.is_streaming.into());
        body.insert("is_regeneration".into(), self.is_regeneration.into());
        if self.allow_request_id_mismatch {
            body.insert("allow_request_id_mismatch".into(), true.into());
        }
        let mut put_str = |k: &str, v: &Option<String>| {
            if let Some(s) = v.as_deref().map(str::trim).filter(|s| !s.is_empty()) {
                body.insert(k.into(), s.to_string().into());
            }
        };
        put_str("hold_id", &self.hold_id);
        put_str("source", &self.source);
        put_str("request_fingerprint", &self.request_fingerprint);
        put_str("user_id", &self.user_id);
        put_str("organization_id", &self.organization_id);
        put_str("api_key_id", &self.api_key_id);
        put_str("provider_id", &self.provider_id);
        put_str("model_id", &self.model_id);
        put_str("conversation_id", &self.conversation_id);
        put_str("message_id", &self.message_id);
        put_str("agent_run_id", &self.agent_run_id);
        put_str("endpoint", &self.endpoint);
        put_str("pricing_version", &self.pricing_version);
        put_str("request_started_at", &self.request_started_at);
        put_str("request_completed_at", &self.request_completed_at);
        put_str("error_code", &self.error_code);
        put_str("provider_label", &self.provider_label);
        put_str("model_label", &self.model_label);
        put_str("ip_address", &self.ip_address);
        put_str("user_agent", &self.user_agent);
        put_str("projection", &self.projection);
        put_str("event_request_id", &self.event_request_id);
        put_str("reason", &self.reason);
        for (k, v) in [
            ("prompt_tokens", self.prompt_tokens),
            ("completion_tokens", self.completion_tokens),
            ("cache_read_tokens", self.cache_read_tokens),
            ("cache_write_tokens", self.cache_write_tokens),
            ("reasoning_tokens", self.reasoning_tokens),
            ("total_tokens", self.total_tokens),
        ] {
            if let Some(n) = v {
                body.insert(k.into(), n.max(0).into());
            }
        }
        for (k, v) in [
            ("input_cost_usd", self.input_cost_usd),
            ("output_cost_usd", self.output_cost_usd),
            ("total_cost_usd", self.total_cost_usd),
            ("cache_read_cost_usd", self.cache_read_cost_usd),
            ("cache_write_cost_usd", self.cache_write_cost_usd),
            ("reasoning_cost_usd", self.reasoning_cost_usd),
        ] {
            if let Some(d) = v {
                body.insert(k.into(), crate::costing::py_money_str(d).into());
            }
        }
        if let Some(ms) = self.latency_ms {
            if ms.is_finite() {
                body.insert("latency_ms".into(), ms.into());
            }
        }
        serde_json::Value::Object(body)
    }
}

/// `POST /internal/v1/accounting/{finalize,refund}` reply
/// (`AccountingFinalizeOut`).
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct AccountingFinalizeResult {
    #[serde(default)]
    pub id: Option<String>,
    #[serde(default)]
    pub ledger_id: Option<String>,
    #[serde(default)]
    pub request_id: String,
    pub status: String,
    #[serde(default)]
    pub deduped: bool,
    #[serde(default)]
    pub hold_id: Option<String>,
    #[serde(default)]
    pub hold_status: Option<String>,
    #[serde(default)]
    pub cost_micros: Option<i64>,
    #[serde(default)]
    pub projection_id: Option<String>,
    #[serde(default)]
    pub projection_target: Option<String>,
    #[serde(default)]
    pub source: String,
    #[serde(default)]
    pub error: Option<String>,
}

/// `POST /internal/v1/accounting/refund` input (`AccountingRefundIn`).
#[derive(Debug, Clone, Default)]
pub struct AccountingRefundRequest {
    pub request_id: String,
    pub hold_id: Option<String>,
    pub reason: String,
    pub source: Option<String>,
    pub projection: Option<String>,
    pub request_fingerprint: Option<String>,
    pub event_request_id: Option<String>,
    pub allow_request_id_mismatch: bool,
    pub user_id: Option<String>,
    pub organization_id: Option<String>,
    pub api_key_id: Option<String>,
    pub provider_id: Option<String>,
    pub model_id: Option<String>,
    pub conversation_id: Option<String>,
    pub message_id: Option<String>,
    pub agent_run_id: Option<String>,
    pub endpoint: Option<String>,
    pub provider_label: Option<String>,
    pub model_label: Option<String>,
    pub latency_ms: Option<f64>,
    pub error_code: Option<String>,
    pub deadline_ms: Option<u64>,
}

impl AccountingRefundRequest {
    pub fn to_wire(&self) -> serde_json::Value {
        let mut body = serde_json::Map::new();
        body.insert("request_id".into(), self.request_id.clone().into());
        body.insert(
            "reason".into(),
            if self.reason.is_empty() {
                "cancel".to_string()
            } else {
                self.reason.clone()
            }
            .into(),
        );
        if self.allow_request_id_mismatch {
            body.insert("allow_request_id_mismatch".into(), true.into());
        }
        let mut put_str = |k: &str, v: &Option<String>| {
            if let Some(s) = v.as_deref().map(str::trim).filter(|s| !s.is_empty()) {
                body.insert(k.into(), s.to_string().into());
            }
        };
        put_str("hold_id", &self.hold_id);
        put_str("source", &self.source);
        put_str("projection", &self.projection);
        put_str("request_fingerprint", &self.request_fingerprint);
        put_str("event_request_id", &self.event_request_id);
        put_str("user_id", &self.user_id);
        put_str("organization_id", &self.organization_id);
        put_str("api_key_id", &self.api_key_id);
        put_str("provider_id", &self.provider_id);
        put_str("model_id", &self.model_id);
        put_str("conversation_id", &self.conversation_id);
        put_str("message_id", &self.message_id);
        put_str("agent_run_id", &self.agent_run_id);
        put_str("endpoint", &self.endpoint);
        put_str("provider_label", &self.provider_label);
        put_str("model_label", &self.model_label);
        put_str("error_code", &self.error_code);
        if let Some(ms) = self.latency_ms {
            if ms.is_finite() {
                body.insert("latency_ms".into(), ms.into());
            }
        }
        serde_json::Value::Object(body)
    }
}

/// `POST /internal/v1/accounting/snapshot` input (`AccountingSnapshotIn`).
#[derive(Debug, Clone)]
pub struct AccountingSnapshotRequest {
    pub scope_type: String,
    pub scope_id: String,
    pub since: Option<String>,
    pub until: Option<String>,
    pub include_holds: bool,
    pub request_id: String,
    pub deadline_ms: Option<u64>,
}

impl Default for AccountingSnapshotRequest {
    fn default() -> Self {
        Self {
            scope_type: String::new(),
            scope_id: String::new(),
            since: None,
            until: None,
            include_holds: true,
            request_id: String::new(),
            deadline_ms: None,
        }
    }
}

impl AccountingSnapshotRequest {
    pub fn to_wire(&self) -> serde_json::Value {
        let mut body = serde_json::Map::new();
        body.insert("scope_type".into(), self.scope_type.clone().into());
        body.insert("scope_id".into(), self.scope_id.clone().into());
        body.insert("include_holds".into(), self.include_holds.into());
        if let Some(v) = self
            .since
            .as_deref()
            .map(str::trim)
            .filter(|s| !s.is_empty())
        {
            body.insert("since".into(), v.to_string().into());
        }
        if let Some(v) = self
            .until
            .as_deref()
            .map(str::trim)
            .filter(|s| !s.is_empty())
        {
            body.insert("until".into(), v.to_string().into());
        }
        serde_json::Value::Object(body)
    }
}

/// `POST /internal/v1/accounting/snapshot` reply (`AccountingSnapshotOut`).
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct AccountingSnapshotResult {
    #[serde(default)]
    pub scope_type: String,
    #[serde(default)]
    pub scope_id: String,
    #[serde(default)]
    pub spent_micros: i64,
    #[serde(default)]
    pub spent_usd: String,
    #[serde(default)]
    pub ledger_micros: i64,
    #[serde(default)]
    pub open_holds_micros: i64,
    #[serde(default)]
    pub since: Option<String>,
    #[serde(default)]
    pub until: Option<String>,
    #[serde(default)]
    pub include_holds: bool,
    #[serde(default)]
    pub request_count: i64,
    #[serde(default)]
    pub prompt_tokens: i64,
    #[serde(default)]
    pub completion_tokens: i64,
    #[serde(default)]
    pub total_tokens: i64,
    #[serde(default)]
    pub cache_read_tokens: i64,
    #[serde(default)]
    pub cache_write_tokens: i64,
    #[serde(default)]
    pub reasoning_tokens: i64,
}

/// Canonical accounting seam. One attempt per call (no internal retry):
/// transport ambiguity fails closed and a same-`request_id` replay resolves it
/// server-side.
#[async_trait]
pub trait Accounting: Clone + Send + Sync + 'static {
    async fn reserve(&self, req: &AccountingReserveRequest) -> Result<AccountingHold, AppError>;
    async fn finalize(
        &self,
        req: &AccountingFinalizeRequest,
    ) -> Result<AccountingFinalizeResult, AppError>;
    async fn refund(
        &self,
        req: &AccountingRefundRequest,
    ) -> Result<AccountingFinalizeResult, AppError>;
    async fn snapshot(
        &self,
        req: &AccountingSnapshotRequest,
    ) -> Result<AccountingSnapshotResult, AppError>;
}

// --- stub (tests + local dev without platform-workspace) ----------------------------

#[derive(Debug, Clone, Default)]
pub struct StubProviders {
    pub ctx: Option<KeyContext>,
    pub entry: Option<ModelEntry>,
    /// Test seam: force a catalog error through the port (e.g. the scoped
    /// 404 an out-of-scope row produces).
    pub entry_error: Option<AppError>,
    /// Recorded catalog calls: `(provider_type, identifier, owner scope)`.
    pub entry_calls: ModelEntryCallLog,
    /// Recorded request ids forwarded on model-entry calls.
    pub entry_request_ids: std::sync::Arc<tokio::sync::Mutex<Vec<String>>>,
    /// Legacy spend hook; the stub snapshot derives from this unless an
    /// explicit `accounting_snapshot` is configured.
    pub spend: Decimal,
    pub credential_ref: Option<crate::upstream::CredentialRef>,
    /// Test seam: force a key-context error (e.g. 503 outage) through the port.
    pub key_context_error: Option<AppError>,
    /// Test seam: force a canonical-accounting failure. `fail_ledger` is kept
    /// as an alias for finalize failure (old ledger-write failure test seam).
    pub fail_ledger: bool,
    pub fail_finalize: bool,
    pub fail_refund: bool,
    /// Test seam: force a prompt-log delivery failure (HTTP 500/transport
    /// stand-in). Capture is fail-open, so requests must still succeed.
    pub fail_prompt_log: bool,
    /// Recorded prompt-log deliveries: `(request_id, payload)`.
    pub prompt_logs: std::sync::Arc<tokio::sync::Mutex<Vec<(String, serde_json::Value)>>>,
    pub policies: Vec<crate::guardrails::PolicyView>,
    /// Remote guardrail evaluator stub (HTTP-cut seam in tests).
    pub remote_eval: StubRemoteEvaluator,
    /// Rows the listing port returns (owner scoping is the caller's job).
    pub models: Vec<CatalogModel>,
    /// Test seam: force a listing error through the port.
    pub models_error: Option<AppError>,
    /// Recorded listing calls (owner scope each one sent).
    pub list_calls: ModelListCallLog,
    /// Recorded request ids forwarded on model-list calls.
    pub list_request_ids: std::sync::Arc<tokio::sync::Mutex<Vec<String>>>,
    /// Recorded key-context lookups (raw credential each one used).
    pub key_calls: KeyCallLog,
    /// Canned canonical reserve reply (None synthesizes a held row).
    pub accounting_hold: Option<AccountingHold>,
    /// Canned canonical snapshot reply (None derives from `spend`).
    pub accounting_snapshot: Option<AccountingSnapshotResult>,
    /// Per-operation failure seams.
    pub reserve_error: Option<AppError>,
    pub finalize_error: Option<AppError>,
    pub refund_error: Option<AppError>,
    pub snapshot_error: Option<AppError>,
    /// Recorded canonical accounting calls: `(op, wire-request-json)`.
    pub accounting_calls: std::sync::Arc<tokio::sync::Mutex<Vec<(String, serde_json::Value)>>>,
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
    async fn key_context(
        &self,
        bearer: &str,
        _request_id: &str,
        _deadline_ms: Option<u64>,
    ) -> Result<KeyContext, AppError> {
        // Live parity: trim first — blank bearers short-circuit before recording/lookup, like live.
        if bearer.trim().is_empty() {
            return Err(AppError::unauthenticated("missing bearer token"));
        }
        self.key_calls.lock().await.push(bearer.to_string());
        if let Some(e) = &self.key_context_error {
            return Err(e.clone());
        }
        self.ctx
            .clone()
            .ok_or_else(|| AppError::not_found("api key not found"))
    }
}
#[async_trait]
impl ModelCatalog for StubProviders {
    async fn model_entry(
        &self,
        provider_type: Option<&str>,
        model_identifier: &str,
        scope: &ModelEntryScope,
        request_id: &str,
        _deadline_ms: Option<u64>,
    ) -> Result<ModelEntry, AppError> {
        self.entry_calls.lock().await.push((
            provider_type.map(str::to_string),
            model_identifier.to_string(),
            scope.clone(),
        ));
        self.entry_request_ids
            .lock()
            .await
            .push(request_id.to_string());
        if let Some(e) = &self.entry_error {
            return Err(e.clone());
        }
        // m11: stub miss pins `registered-model` like every other miss path.
        Ok(self.entry.clone().unwrap_or(ModelEntry {
            model_id: model_identifier.into(),
            name: model_identifier.into(),
            priced: false,
            pricing_pin: Some("registered-model".into()),
            ..Default::default()
        }))
    }
    async fn list_models(
        &self,
        scope: &ModelEntryScope,
        request_id: &str,
        _deadline_ms: Option<u64>,
    ) -> Result<Vec<CatalogModel>, AppError> {
        self.list_calls.lock().await.push(scope.clone());
        self.list_request_ids
            .lock()
            .await
            .push(request_id.to_string());
        if let Some(e) = &self.models_error {
            return Err(e.clone());
        }
        Ok(self.models.clone())
    }
}
#[async_trait]
impl PromptLogSink for StubProviders {
    async fn prompt_log_append(
        &self,
        request_id: &str,
        payload: &serde_json::Value,
        _deadline_ms: Option<u64>,
    ) -> Result<(), AppError> {
        // Live parity (`live.rs`): post_prompt_log_append takes no X-Request-ID header and performs no match — a blank request id fails server shape validation (min_length → 422 → 503), so refuse locally with the same 503.
        if request_id.trim().is_empty() {
            return Err(AppError::new(
                crate::error::ErrorCode::DatabaseError,
                503,
                "prompt log unreachable",
            ));
        }
        if self.fail_prompt_log {
            return Err(AppError::new(
                crate::error::ErrorCode::DatabaseError,
                503,
                "prompt log unreachable",
            ));
        }
        self.prompt_logs
            .lock()
            .await
            .push((request_id.into(), payload.clone()));
        Ok(())
    }
}

#[async_trait]
impl Accounting for StubProviders {
    async fn reserve(&self, req: &AccountingReserveRequest) -> Result<AccountingHold, AppError> {
        let wire = req.to_wire();
        if req.request_id.trim().is_empty() {
            return Err(AppError::new(
                crate::error::ErrorCode::DatabaseError,
                503,
                "accounting reserve unavailable",
            ));
        }
        self.accounting_calls
            .lock()
            .await
            .push(("reserve".into(), wire));
        if let Some(e) = &self.reserve_error {
            return Err(e.clone());
        }
        if let Some(hold) = &self.accounting_hold {
            return Ok(hold.clone());
        }
        if req.estimated_tokens < 0 {
            return Err(AppError::validation("estimated_tokens must be >= 0"));
        }
        if req.estimated_cost_usd.is_some_and(|c| c < Decimal::ZERO) {
            return Err(AppError::validation("estimated_cost_usd must be >= 0"));
        }
        if req.ttl_seconds == Some(0) {
            return Err(AppError::validation("ttl_seconds must be >= 1"));
        }
        let micros = req
            .estimated_cost_usd
            .map(|c| crate::limits::to_micros(Some(&c)))
            .unwrap_or(0);
        Ok(AccountingHold {
            hold_id: Some("00000000-0000-4000-8000-000000000001".into()),
            status: "held".into(),
            deduped: false,
            expires_at: None,
            amount_micros: micros,
            request_id: req.request_id.clone(),
            scope_type: req
                .api_key_id
                .as_ref()
                .map(|_| "key".to_string())
                .or_else(|| req.organization_id.as_ref().map(|_| "org".to_string()))
                .or_else(|| req.user_id.as_ref().map(|_| "user".to_string())),
            scope_id: req
                .api_key_id
                .clone()
                .or_else(|| req.organization_id.clone())
                .or_else(|| req.user_id.clone()),
        })
    }

    async fn finalize(
        &self,
        req: &AccountingFinalizeRequest,
    ) -> Result<AccountingFinalizeResult, AppError> {
        let wire = req.to_wire();
        if req.request_id.trim().is_empty() {
            return Err(AppError::new(
                crate::error::ErrorCode::DatabaseError,
                503,
                "accounting finalize unavailable",
            ));
        }
        self.accounting_calls
            .lock()
            .await
            .push(("finalize".into(), wire));
        if self.fail_ledger || self.fail_finalize {
            return Err(AppError::new(
                crate::error::ErrorCode::DatabaseError,
                503,
                "accounting finalize unavailable",
            ));
        }
        if let Some(e) = &self.finalize_error {
            return Err(e.clone());
        }
        let billable = matches!(req.status.as_str(), "success" | "partial" | "completed")
            || req.total_tokens.is_some_and(|t| t > 0)
            || req.total_cost_usd.is_some_and(|c| c > Decimal::ZERO);
        let cost_micros = req
            .total_cost_usd
            .map(|c| crate::limits::to_micros(Some(&c)));
        Ok(AccountingFinalizeResult {
            id: Some("00000000-0000-4000-8000-000000000002".into()),
            ledger_id: Some("00000000-0000-4000-8000-000000000002".into()),
            request_id: req.request_id.clone(),
            status: if req.status.is_empty() {
                "success".into()
            } else {
                req.status.clone()
            },
            deduped: false,
            hold_id: req.hold_id.clone(),
            hold_status: Some(if billable { "settled" } else { "refunded" }.into()),
            cost_micros,
            projection_id: None,
            projection_target: req.projection.clone(),
            source: req.source.clone().unwrap_or_else(|| "unknown".into()),
            error: req.error_code.clone(),
        })
    }

    async fn refund(
        &self,
        req: &AccountingRefundRequest,
    ) -> Result<AccountingFinalizeResult, AppError> {
        let wire = req.to_wire();
        if req.request_id.trim().is_empty() {
            return Err(AppError::new(
                crate::error::ErrorCode::DatabaseError,
                503,
                "accounting refund unavailable",
            ));
        }
        self.accounting_calls
            .lock()
            .await
            .push(("refund".into(), wire));
        if self.fail_refund {
            return Err(AppError::new(
                crate::error::ErrorCode::DatabaseError,
                503,
                "accounting refund unavailable",
            ));
        }
        if let Some(e) = &self.refund_error {
            return Err(e.clone());
        }
        let status = if matches!(req.reason.as_str(), "" | "cancel" | "duplicate") {
            "cancelled"
        } else {
            "failed"
        };
        Ok(AccountingFinalizeResult {
            id: Some("00000000-0000-4000-8000-000000000003".into()),
            ledger_id: Some("00000000-0000-4000-8000-000000000003".into()),
            request_id: req.request_id.clone(),
            status: status.into(),
            deduped: false,
            hold_id: req.hold_id.clone(),
            hold_status: Some("refunded".into()),
            cost_micros: Some(0),
            projection_id: None,
            projection_target: req.projection.clone(),
            source: req.source.clone().unwrap_or_else(|| "unknown".into()),
            error: req.error_code.clone(),
        })
    }

    async fn snapshot(
        &self,
        req: &AccountingSnapshotRequest,
    ) -> Result<AccountingSnapshotResult, AppError> {
        if req.request_id.trim().is_empty() {
            return Err(AppError::new(
                crate::error::ErrorCode::DatabaseError,
                503,
                "accounting snapshot unavailable",
            ));
        }
        self.accounting_calls
            .lock()
            .await
            .push(("snapshot".into(), req.to_wire()));
        if let Some(e) = &self.snapshot_error {
            return Err(e.clone());
        }
        if let Some(snapshot) = &self.accounting_snapshot {
            return Ok(snapshot.clone());
        }
        let micros = crate::limits::to_micros(Some(&self.spend));
        let spent_usd = if self.spend.is_zero() {
            "0".to_string()
        } else {
            Decimal::new(micros, 6).to_string()
        };
        Ok(AccountingSnapshotResult {
            scope_type: req.scope_type.clone(),
            scope_id: req.scope_id.clone(),
            spent_micros: micros,
            spent_usd,
            ledger_micros: micros,
            open_holds_micros: 0,
            include_holds: req.include_holds,
            ..Default::default()
        })
    }
}

#[async_trait]
impl CredentialBroker for StubProviders {
    async fn mint_credential_ref(
        &self,
        _provider_id: &str,
        _request_id: &str,
        _deadline_ms: Option<u64>,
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

/// Stub remote evaluator: per-stage canned results + a recorded call log.
/// Missing stage falls back to `outcome` (or an allowed outcome), then `error`.
#[derive(Debug, Clone, Default)]
pub struct StubRemoteEvaluator {
    pub by_stage:
        std::collections::HashMap<String, Result<crate::guardrails::RemoteEvalOutcome, String>>,
    pub outcome: Option<crate::guardrails::RemoteEvalOutcome>,
    pub error: Option<String>,
    pub calls: std::sync::Arc<tokio::sync::Mutex<Vec<crate::guardrails::GuardrailCall>>>,
}

#[async_trait]
impl crate::guardrails::RemoteEvaluator for StubRemoteEvaluator {
    async fn evaluate(
        &self,
        call: &crate::guardrails::GuardrailCall,
    ) -> Result<crate::guardrails::RemoteEvalOutcome, String> {
        self.calls.lock().await.push(call.clone());
        if let Some(canned) = self.by_stage.get(&call.stage) {
            return canned.clone();
        }
        if let Some(e) = &self.error {
            return Err(e.clone());
        }
        Ok(self.outcome.clone().unwrap_or_default())
    }
}

#[async_trait]
impl crate::guardrails::RemoteEvaluator for StubProviders {
    async fn evaluate(
        &self,
        call: &crate::guardrails::GuardrailCall,
    ) -> Result<crate::guardrails::RemoteEvalOutcome, String> {
        self.remote_eval.evaluate(call).await
    }
}

// StubUpstream lives in upstream; TestPorts composes base + upstream stub for the app layer.
#[derive(Debug, Clone, Default)]
pub struct TestPorts {
    pub base: StubProviders,
    pub invoke: crate::upstream::StubUpstream,
}

#[async_trait]
impl crate::providers::KeyContextProvider for TestPorts {
    async fn key_context(
        &self,
        bearer: &str,
        request_id: &str,
        deadline_ms: Option<u64>,
    ) -> Result<KeyContext, AppError> {
        self.base.key_context(bearer, request_id, deadline_ms).await
    }
}
#[async_trait]
impl ModelCatalog for TestPorts {
    async fn model_entry(
        &self,
        provider_type: Option<&str>,
        id: &str,
        scope: &ModelEntryScope,
        request_id: &str,
        deadline_ms: Option<u64>,
    ) -> Result<ModelEntry, AppError> {
        self.base
            .model_entry(provider_type, id, scope, request_id, deadline_ms)
            .await
    }
    async fn list_models(
        &self,
        scope: &ModelEntryScope,
        request_id: &str,
        deadline_ms: Option<u64>,
    ) -> Result<Vec<CatalogModel>, AppError> {
        self.base.list_models(scope, request_id, deadline_ms).await
    }
}
#[async_trait]
impl Accounting for TestPorts {
    async fn reserve(&self, req: &AccountingReserveRequest) -> Result<AccountingHold, AppError> {
        self.base.reserve(req).await
    }
    async fn finalize(
        &self,
        req: &AccountingFinalizeRequest,
    ) -> Result<AccountingFinalizeResult, AppError> {
        self.base.finalize(req).await
    }
    async fn refund(
        &self,
        req: &AccountingRefundRequest,
    ) -> Result<AccountingFinalizeResult, AppError> {
        self.base.refund(req).await
    }
    async fn snapshot(
        &self,
        req: &AccountingSnapshotRequest,
    ) -> Result<AccountingSnapshotResult, AppError> {
        self.base.snapshot(req).await
    }
}
#[async_trait]
impl CredentialBroker for TestPorts {
    async fn mint_credential_ref(
        &self,
        provider_id: &str,
        request_id: &str,
        deadline_ms: Option<u64>,
    ) -> Result<crate::upstream::CredentialRef, AppError> {
        self.base
            .mint_credential_ref(provider_id, request_id, deadline_ms)
            .await
    }
}
#[async_trait]
impl PromptLogSink for TestPorts {
    async fn prompt_log_append(
        &self,
        request_id: &str,
        payload: &serde_json::Value,
        deadline_ms: Option<u64>,
    ) -> Result<(), AppError> {
        self.base
            .prompt_log_append(request_id, payload, deadline_ms)
            .await
    }
}
#[async_trait]
impl crate::routes::PolicySource for TestPorts {
    async fn policies(&self, stage: &str) -> Vec<crate::guardrails::PolicyView> {
        self.base.policies(stage).await
    }
}
#[async_trait]
impl crate::guardrails::RemoteEvaluator for TestPorts {
    async fn evaluate(
        &self,
        call: &crate::guardrails::GuardrailCall,
    ) -> Result<crate::guardrails::RemoteEvalOutcome, String> {
        self.base.evaluate(call).await
    }
}
#[async_trait]
impl crate::upstream::StreamUpstream for TestPorts {
    async fn invoke_stream(
        &self,
        req: &crate::upstream::InvokeRequest,
        t: f64,
    ) -> Result<crate::upstream::ChunkStream, AppError> {
        self.invoke.invoke_stream(req, t).await
    }
    async fn invoke_once(
        &self,
        req: &crate::upstream::InvokeRequest,
        t: f64,
    ) -> Result<crate::upstream::ChatResultData, AppError> {
        self.invoke.invoke_once(req, t).await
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
            org_max_spend_usd: None,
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
    fn expiry_parses_datetimes_across_offsets() {
        // Same instant, different spellings: `2030-01-01T05:00:00+05:00` IS
        // `2030-01-01T00:00:00Z`. String comparison ranks the `+05:00` spelling
        // greater (never expired); datetime comparison expires it.
        let ctx = KeyContext {
            expires_at: Some("2030-01-01T05:00:00+05:00".into()),
            ..Default::default()
        };
        assert!(ctx.is_expired(Some("2030-01-01T00:00:01Z")));
        assert!(!ctx.is_expired(Some("2029-12-31T23:59:59Z")));
        // Naive timestamps assume UTC (platform-workspace stores tz-aware UTC).
        let naive = KeyContext {
            expires_at: Some("2030-01-01T00:00:00".into()),
            ..Default::default()
        };
        assert!(naive.is_expired(Some("2030-01-01T00:00:01Z")));
        // Policy-level expiry also denies.
        let policy = KeyContext {
            policy: KeyPolicy {
                expires_at: Some("2000-01-01T00:00:00Z".into()),
                ..Default::default()
            },
            ..Default::default()
        };
        assert!(policy.is_expired(None));
        // Empty means absent (Python `_dt` falsy-to-None); unparsable fails closed.
        let empty = KeyContext {
            expires_at: Some("   ".into()),
            ..Default::default()
        };
        assert!(!empty.is_expired(Some("2030-01-01T00:00:00Z")));
        let garbage = KeyContext {
            expires_at: Some("not-a-date".into()),
            ..Default::default()
        };
        assert!(garbage.is_expired(Some("2020-01-01T00:00:00Z")));
        // No expiry anywhere never expires.
        assert!(!KeyContext::default().is_expired(None));
    }
    #[test]
    fn model_entry_price_set_keeps_cache_rates() {
        // RW-06: cache read/write prices from the catalog entry reach billing.
        let e: ModelEntry = serde_json::from_value(serde_json::json!({
            "model_id": "m", "name": "m", "priced": true,
            "input_price": "2.5", "output_price": "10",
            "cache_read_price": "0.25", "cache_write_price": "0.5",
        }))
        .unwrap();
        let p = e.price_set();
        assert_eq!(p.input, "2.5".parse::<Decimal>().unwrap());
        assert_eq!(p.output, "10".parse::<Decimal>().unwrap());
        assert_eq!(p.cache_read, "0.25".parse::<Decimal>().unwrap());
        assert_eq!(p.cache_write, "0.5".parse::<Decimal>().unwrap());
        // A cache-only price still counts as priced (H1 never NULLs it).
        let cache_only = ModelEntry {
            cache_read_price: Some("0.25".parse().unwrap()),
            ..Default::default()
        };
        assert!(crate::costing::is_priced(&cache_only.price_set()));
    }
    #[test]
    fn model_entry_scope_filters_blank_org_id() {
        // F1: a blank org id is "no org scope", never a malformed UUID on
        // the catalog wire.
        let blank = KeyContext {
            user_id: "u".into(),
            org_id: Some("   ".into()),
            ..Default::default()
        };
        assert!(ModelEntryScope::from_key_context(&blank).org_ids.is_empty());
        let absent = KeyContext {
            user_id: "u".into(),
            ..Default::default()
        };
        assert!(ModelEntryScope::from_key_context(&absent)
            .org_ids
            .is_empty());
        let real = KeyContext {
            user_id: "u".into(),
            org_id: Some("33333333-3333-4333-8333-333333333333".into()),
            ..Default::default()
        };
        assert_eq!(
            ModelEntryScope::from_key_context(&real).org_ids,
            vec!["33333333-3333-4333-8333-333333333333".to_string()]
        );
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
    #[test]
    fn org_max_spend_parses_decimal_string_and_null() {
        // KeyContextOut.org_max_spend_usd: Pydantic Decimal on the wire (string
        // or number per the schema); string is the canonical form.
        let capped: KeyContext = serde_json::from_value(serde_json::json!({
            "key_id": "k", "user_id": "u", "org_id": "o1",
            "org_max_spend_usd": "12.50",
        }))
        .unwrap();
        assert_eq!(
            capped.org_max_spend_usd,
            Some("12.50".parse::<Decimal>().unwrap())
        );
        // Personal key: explicit null and absence both mean no cap.
        let null: KeyContext = serde_json::from_value(serde_json::json!({
            "key_id": "k", "user_id": "u", "org_max_spend_usd": null,
        }))
        .unwrap();
        assert_eq!(null.org_max_spend_usd, None);
        assert_eq!(KeyContext::default().org_max_spend_usd, None);
    }
}
