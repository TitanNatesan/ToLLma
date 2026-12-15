//! Key/spend/model-entry/pricing ports (`KeyContextProvider` trait + siblings).
//!
//! Contract sources: `key_context.schema.json` ← `services/api_keys/keys.py`,
//! `model_entry.schema.json` ← `models/registered_model.py` + repository
//! intelligence, `pricing_snapshot.schema.json` ← `services/gateway/costing.py`.
//!
//! Same-process Python fallback is NOT available to Rust — these are traits.
//! Tests use [`StubProviders`]; cutover wires HTTP implementations against
//! platform-workspace (`POST /internal/v1/key-context`,
//! `POST /internal/v1/model-entry`, `POST /internal/v1/ledger-append`).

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
            // UUID on the wire (same filter as pool-check, `live.rs`).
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

/// Postgres spend fallback (`key_policy.postgres_deny` parity).
/// Stubbed: platform-workspace owns the ledger; the gateway fails closed when unreadable.
#[async_trait]
pub trait SpendProvider: Clone + Send + Sync + 'static {
    /// Lifetime spend for one key (RS-08: no window param — the
    /// platform-workspace snapshot endpoint takes only scope_type/scope_id
    /// and the Valkey fallback reads a lifetime period counter; callers
    /// reuse the figure across caps, over-denying windowed caps fail-closed).
    async fn spend_since(
        &self,
        ctx: &KeyContext,
        request_id: &str,
        deadline_ms: Option<u64>,
    ) -> Result<Decimal, AppError>;
    async fn org_cap_usd(&self, ctx: &KeyContext) -> Result<Option<Decimal>, AppError>;
}

/// Pool gate verdict (`PoolCheckOut`, `api/budgets/internal.py:78-92`).
/// `reason` is `pool_limit_exceeded:<scope_type>` on a breach, `pool_id` the
/// breached pool. FAIL-OPEN at the gate: an unreadable position reports no
/// breach (`pools.py:228`), because the Valkey limits remain the live gate.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct PoolVerdict {
    #[serde(default)]
    pub breached: bool,
    #[serde(default)]
    pub reason: Option<String>,
    #[serde(default)]
    pub pool_id: Option<String>,
}

/// platform-workspace `POST /internal/v1/pool-check` (`pool_check.schema.json`;
/// `PoolCheckIn`/`PoolCheckOut`). Errors are transport/dependency failures, NOT
/// breaches: the gate treats Err as no breach (fail-open polarity above); only
/// `breached: true` denies. `estimated_cost_usd` goes on the wire as a DECIMAL
/// STRING (a JSON float round-trip can shift it by 1 micro and over-deny).
#[async_trait]
pub trait PoolChecker: Clone + Send + Sync + 'static {
    async fn check_pools(
        &self,
        key_id: &str,
        user_id: &str,
        org_id: Option<&str>,
        estimated_cost_usd: Decimal,
        request_id: &str,
        deadline_ms: Option<u64>,
    ) -> Result<PoolVerdict, AppError>;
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

/// Routing rule for ledger fan-out (RS-10): the broker owns `api_request_logs`,
/// the catalog owns `request_logs`. The enum (not `&str`) keeps routing
/// compiler-checked at every call site. The gateway never opens PG to owner
/// tables.
///
/// `messages` is deliberately absent: it needs the generation lifecycle
/// (INTER_SERVICE_CONTRACTS §18, still a PROPOSAL) before a writer can exist.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum LedgerTarget {
    ApiRequestLogs,
    RequestLogs,
}

impl LedgerTarget {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::ApiRequestLogs => "api_request_logs",
            Self::RequestLogs => "request_logs",
        }
    }
}

#[async_trait]
pub trait LedgerSink: Clone + Send + Sync + 'static {
    async fn ledger_append(
        &self,
        target: LedgerTarget,
        request_id: &str,
        row: &serde_json::Value,
        deadline_ms: Option<u64>,
    ) -> Result<(), AppError>;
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

// --- Budget holds (W2-01 reserve / W2-02 settle / W2-03 refund) -----------------
//
// Owner: platform-workspace `POST /internal/v1/budget-reserve` (201),
// `POST /internal/v1/budget-settle` + `POST /internal/v1/budget-refund`
// (`budget_reservation` / `budget_settlement` / `budget_refund.schema.json`,
// `api/budgets/internal.py:139/186/228`, state machine `holds.py:35-163`).
// The server owns the state machine (row-guard `status == "held"` + partial-UQ
// idempotency on `request_id`); Rust NEVER writes money tables and holds NO
// authoritative hold logic — this is an HTTP seam only, fail-closed 503 on
// transport/timeout/malformed, honest 404/422 mapping, exact Decimal money.

/// Default hold TTL seconds (`holds.py:33 DEFAULT_HOLD_TTL_SECONDS`).
pub const BUDGET_HOLD_TTL_SECONDS: u64 = 300;

/// Allowed hold scopes (`models/budgets.py:34 SCOPES`).
pub const BUDGET_SCOPES: [&str; 4] = ["user", "org", "key", "agent"];

/// `BudgetHoldOut` (`api/budgets/internal.py:95-102`): `hold_id` plus the
/// nullable scope/amount mirrors, `status`
/// (`held`/`settled`/`refunded`/`expired`), and `expires_at` ISO-8601.
/// `scope_id` stays a string here so a malformed UUID surfaces as a 503,
/// never a parse panic.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
pub struct BudgetHold {
    pub hold_id: String,
    #[serde(default)]
    pub scope_type: Option<String>,
    #[serde(default)]
    pub scope_id: Option<String>,
    #[serde(default)]
    pub amount_micros: Option<i64>,
    #[serde(default)]
    pub status: String,
    #[serde(default)]
    pub expires_at: Option<String>,
}

/// Refund reasons (`BudgetRefundIn.reason`, `internal.py:68`): full release
/// only — no partial-release shape exists in the frozen schema, so none is
/// offered here (do not invent partial semantics).
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum BudgetRefundReason {
    #[default]
    Cancel,
    Fail,
    Timeout,
    Duplicate,
}

impl BudgetRefundReason {
    pub fn as_str(self) -> &'static str {
        match self {
            Self::Cancel => "cancel",
            Self::Fail => "fail",
            Self::Timeout => "timeout",
            Self::Duplicate => "duplicate",
        }
    }
}

/// W2-01 reserve (HTTP seam): the caller derives the scope via
/// [`KeyContext::budget_scope`] (org key → `org`/own org, personal →
/// `user`) and never widens it; the port validates the allow-list locally
/// (422) and converts `amount_usd` to micros with the ceiling polarity of
/// `crate::limits::to_micros` (exact-micro unchanged, sub-micro → 1).
#[derive(Debug, Clone)]
pub struct BudgetReserve {
    pub scope_type: String,
    pub scope_id: String,
    pub amount_usd: Decimal,
    pub request_id: String,
    pub api_key_id: Option<String>,
    pub run_id: Option<String>,
    pub ttl_seconds: Option<u64>,
    pub deadline_ms: Option<u64>,
}

/// W2-02 settle: `hold_id` plus actuals; a replayed terminal hold returns its
/// current row (no double-move) — the caller maps `status` honestly.
#[derive(Debug, Clone)]
pub struct BudgetSettle {
    pub hold_id: String,
    pub tokens: u64,
    pub actual_cost_usd: Decimal,
    pub request_id: String,
    pub deadline_ms: Option<u64>,
}

/// W2-03 refund: full release only (see [`BudgetRefundReason`]).
#[derive(Debug, Clone)]
pub struct BudgetRefund {
    pub hold_id: String,
    pub request_id: String,
    pub reason: BudgetRefundReason,
    pub deadline_ms: Option<u64>,
}

/// Durable-hold HTTP seam (broker-owned). One attempt per call, never an
/// internal retry: on timeout/transport ambiguity the port returns 503 and the
/// caller reconciles (same `request_id` replay adopts, never double-mints).
#[async_trait]
pub trait BudgetHolds: Clone + Send + Sync + 'static {
    async fn reserve_hold(&self, req: &BudgetReserve) -> Result<BudgetHold, AppError>;
    async fn settle_hold(&self, req: &BudgetSettle) -> Result<BudgetHold, AppError>;
    async fn refund_hold(&self, req: &BudgetRefund) -> Result<BudgetHold, AppError>;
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
    pub spend: Decimal,
    pub credential_ref: Option<crate::upstream::CredentialRef>,
    /// Test seam: force a key-context error (e.g. 503 outage) through the port.
    pub key_context_error: Option<AppError>,
    pub fail_ledger: bool,
    /// Test seam: force a prompt-log delivery failure (HTTP 500/transport
    /// stand-in). Capture is fail-open, so requests must still succeed.
    pub fail_prompt_log: bool,
    /// Recorded prompt-log deliveries: `(request_id, payload)`.
    pub prompt_logs: std::sync::Arc<tokio::sync::Mutex<Vec<(String, serde_json::Value)>>>,
    pub policies: Vec<crate::guardrails::PolicyView>,
    /// Remote guardrail evaluator stub (HTTP-cut seam in tests).
    pub remote_eval: StubRemoteEvaluator,
    /// Test seam: force a pool verdict (default: no breach).
    pub pool_verdict: Option<PoolVerdict>,
    /// Test seam: force a pool-check failure (the gate must fail OPEN).
    pub pool_error: Option<AppError>,
    pub ledger: std::sync::Arc<tokio::sync::Mutex<Vec<(String, String, serde_json::Value)>>>,
    /// Rows the listing port returns (owner scoping is the caller's job).
    pub models: Vec<CatalogModel>,
    /// Test seam: force a listing error through the port.
    pub models_error: Option<AppError>,
    /// Recorded listing calls (owner scope each one sent).
    pub list_calls: ModelListCallLog,
    /// Recorded key-context lookups (raw credential each one used).
    pub key_calls: KeyCallLog,
    /// Canned hold reply for the budget seam (None synthesizes an echo row
    /// with the terminal status of the op).
    pub budget_hold: Option<BudgetHold>,
    /// Test seam: force a budget-seam error through the port.
    pub budget_error: Option<AppError>,
    /// Recorded budget calls: `reserve/settle/refund:<request_id>:<hold-or-scope>`.
    pub budget_calls: std::sync::Arc<tokio::sync::Mutex<Vec<String>>>,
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
impl SpendProvider for StubProviders {
    async fn spend_since(
        &self,
        _ctx: &KeyContext,
        _request_id: &str,
        _deadline_ms: Option<u64>,
    ) -> Result<Decimal, AppError> {
        Ok(self.spend)
    }
    async fn org_cap_usd(&self, ctx: &KeyContext) -> Result<Option<Decimal>, AppError> {
        // Same source as the live port: the key-context field (None = no cap).
        Ok(ctx.org_max_spend_usd)
    }
}
#[async_trait]
impl PoolChecker for StubProviders {
    async fn check_pools(
        &self,
        _key_id: &str,
        _user_id: &str,
        _org_id: Option<&str>,
        _estimated_cost_usd: Decimal,
        _request_id: &str,
        _deadline_ms: Option<u64>,
    ) -> Result<PoolVerdict, AppError> {
        if let Some(e) = &self.pool_error {
            return Err(e.clone());
        }
        Ok(self.pool_verdict.clone().unwrap_or_default())
    }
}
#[async_trait]
impl ModelCatalog for StubProviders {
    async fn model_entry(
        &self,
        provider_type: Option<&str>,
        model_identifier: &str,
        scope: &ModelEntryScope,
        _deadline_ms: Option<u64>,
    ) -> Result<ModelEntry, AppError> {
        self.entry_calls.lock().await.push((
            provider_type.map(str::to_string),
            model_identifier.to_string(),
            scope.clone(),
        ));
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
        _deadline_ms: Option<u64>,
    ) -> Result<Vec<CatalogModel>, AppError> {
        self.list_calls.lock().await.push(scope.clone());
        if let Some(e) = &self.models_error {
            return Err(e.clone());
        }
        Ok(self.models.clone())
    }
}
#[async_trait]
impl LedgerSink for StubProviders {
    async fn ledger_append(
        &self,
        target: LedgerTarget,
        request_id: &str,
        row: &serde_json::Value,
        _deadline_ms: Option<u64>,
    ) -> Result<(), AppError> {
        // Live parity (`live.rs`): a blank envelope id can never match the required X-Request-ID header — refuse locally with the same 503.
        if request_id.trim().is_empty() {
            return Err(AppError::new(
                crate::error::ErrorCode::DatabaseError,
                503,
                "ledger unreachable",
            ));
        }
        // BUG-3 test seam: fail the append to prove fail-closed settle.
        if self.fail_ledger {
            return Err(AppError::new(
                crate::error::ErrorCode::DatabaseError,
                503,
                "ledger unreachable",
            ));
        }
        self.ledger.lock().await.push((
            target.as_str().to_string(),
            request_id.into(),
            row.clone(),
        ));
        Ok(())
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
impl BudgetHolds for StubProviders {
    async fn reserve_hold(&self, req: &BudgetReserve) -> Result<BudgetHold, AppError> {
        // Live parity: a blank idempotency key can never match X-Request-ID.
        if req.request_id.trim().is_empty() {
            return Err(AppError::new(
                crate::error::ErrorCode::DatabaseError,
                503,
                "budget broker unavailable",
            ));
        }
        self.budget_calls.lock().await.push(format!(
            "reserve:{}:{}:{}",
            req.request_id, req.scope_type, req.scope_id
        ));
        if let Some(e) = &self.budget_error {
            return Err(e.clone());
        }
        if let Some(hold) = &self.budget_hold {
            return Ok(hold.clone());
        }
        if !BUDGET_SCOPES.contains(&req.scope_type.as_str()) || req.scope_id.trim().is_empty() {
            return Err(AppError::validation("invalid hold scope"));
        }
        let micros = crate::limits::to_micros(Some(&req.amount_usd));
        if micros <= 0 {
            return Err(AppError::validation("hold amount must be > 0"));
        }
        if req.ttl_seconds == Some(0) {
            return Err(AppError::validation("ttl_seconds must be >= 1"));
        }
        Ok(BudgetHold {
            hold_id: "stub-hold".into(),
            scope_type: Some(req.scope_type.clone()),
            scope_id: Some(req.scope_id.clone()),
            amount_micros: Some(micros),
            status: "held".into(),
            expires_at: None,
        })
    }
    async fn settle_hold(&self, req: &BudgetSettle) -> Result<BudgetHold, AppError> {
        if req.request_id.trim().is_empty() {
            return Err(AppError::new(
                crate::error::ErrorCode::DatabaseError,
                503,
                "budget broker unavailable",
            ));
        }
        self.budget_calls
            .lock()
            .await
            .push(format!("settle:{}:{}", req.request_id, req.hold_id));
        if let Some(e) = &self.budget_error {
            return Err(e.clone());
        }
        if let Some(hold) = &self.budget_hold {
            return Ok(hold.clone());
        }
        if req.hold_id.trim().is_empty() {
            return Err(AppError::validation("invalid hold_id"));
        }
        if req.actual_cost_usd < Decimal::ZERO {
            return Err(AppError::validation("actual_cost_usd must be >= 0"));
        }
        Ok(BudgetHold {
            hold_id: req.hold_id.clone(),
            scope_type: None,
            scope_id: None,
            amount_micros: None,
            status: "settled".into(),
            expires_at: None,
        })
    }
    async fn refund_hold(&self, req: &BudgetRefund) -> Result<BudgetHold, AppError> {
        if req.request_id.trim().is_empty() {
            return Err(AppError::new(
                crate::error::ErrorCode::DatabaseError,
                503,
                "budget broker unavailable",
            ));
        }
        self.budget_calls
            .lock()
            .await
            .push(format!("refund:{}:{}", req.request_id, req.hold_id));
        if let Some(e) = &self.budget_error {
            return Err(e.clone());
        }
        if let Some(hold) = &self.budget_hold {
            return Ok(hold.clone());
        }
        if req.hold_id.trim().is_empty() {
            return Err(AppError::validation("invalid hold_id"));
        }
        Ok(BudgetHold {
            hold_id: req.hold_id.clone(),
            scope_type: None,
            scope_id: None,
            amount_micros: None,
            status: "refunded".into(),
            expires_at: None,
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
impl SpendProvider for TestPorts {
    async fn spend_since(
        &self,
        ctx: &KeyContext,
        request_id: &str,
        deadline_ms: Option<u64>,
    ) -> Result<Decimal, AppError> {
        self.base.spend_since(ctx, request_id, deadline_ms).await
    }
    async fn org_cap_usd(&self, ctx: &KeyContext) -> Result<Option<Decimal>, AppError> {
        self.base.org_cap_usd(ctx).await
    }
}
#[async_trait]
impl PoolChecker for TestPorts {
    async fn check_pools(
        &self,
        key_id: &str,
        user_id: &str,
        org_id: Option<&str>,
        estimated_cost_usd: Decimal,
        request_id: &str,
        deadline_ms: Option<u64>,
    ) -> Result<PoolVerdict, AppError> {
        self.base
            .check_pools(
                key_id,
                user_id,
                org_id,
                estimated_cost_usd,
                request_id,
                deadline_ms,
            )
            .await
    }
}
#[async_trait]
impl ModelCatalog for TestPorts {
    async fn model_entry(
        &self,
        provider_type: Option<&str>,
        id: &str,
        scope: &ModelEntryScope,
        deadline_ms: Option<u64>,
    ) -> Result<ModelEntry, AppError> {
        self.base
            .model_entry(provider_type, id, scope, deadline_ms)
            .await
    }
    async fn list_models(
        &self,
        scope: &ModelEntryScope,
        deadline_ms: Option<u64>,
    ) -> Result<Vec<CatalogModel>, AppError> {
        self.base.list_models(scope, deadline_ms).await
    }
}
#[async_trait]
impl BudgetHolds for TestPorts {
    async fn reserve_hold(&self, req: &BudgetReserve) -> Result<BudgetHold, AppError> {
        self.base.reserve_hold(req).await
    }
    async fn settle_hold(&self, req: &BudgetSettle) -> Result<BudgetHold, AppError> {
        self.base.settle_hold(req).await
    }
    async fn refund_hold(&self, req: &BudgetRefund) -> Result<BudgetHold, AppError> {
        self.base.refund_hold(req).await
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
impl LedgerSink for TestPorts {
    async fn ledger_append(
        &self,
        t: LedgerTarget,
        r: &str,
        row: &serde_json::Value,
        deadline_ms: Option<u64>,
    ) -> Result<(), AppError> {
        self.base.ledger_append(t, r, row, deadline_ms).await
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
