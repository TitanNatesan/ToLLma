//! Binary: binds the Axum app with live (HTTP + Valkey) ports.
//!
//! Cutover wiring — inert until platform-py + S2 are live:
//! - auth/resolve/spend/model-entry/ledger → S3/S4 HTTP (`HttpPorts`)
//! - provider bytes → S2 `POST /internal/v1/invoke` (`ReqwestS2`)
//! - counters/claims → Valkey (`ValkeyCache`, fail-open on outage)

use async_trait::async_trait;
use rust_decimal::Decimal;
use s1_gateway::{
    config::{init_tracing, Settings},
    providers::{KeyContext, LedgerSink, ModelCatalog, ModelEntry, SpendProvider},
    routes::{AppState, PolicySource},
    s2::ReqwestS2,
    store::ValkeyCache,
};
use std::sync::Arc;

#[derive(Debug, Clone)]
struct HttpPorts {
    client: reqwest::Client,
    s3: String,
    s4: String,
    s2: ReqwestS2,
    key_cache: s1_gateway::store::MemoryCache,
}

impl HttpPorts {
    fn new(s2: &str, s3: &str, s4: &str) -> Self {
        Self {
            client: reqwest::Client::new(),
            s3: s3.trim_end_matches('/').into(),
            s4: s4.trim_end_matches('/').into(),
            s2: ReqwestS2::new(s2),
            key_cache: s1_gateway::store::MemoryCache::new(),
        }
    }
}

#[async_trait]
impl s1_gateway::providers::KeyContextProvider for HttpPorts {
    async fn key_context(&self, bearer: &str) -> Result<KeyContext, s1_gateway::error::AppError> {
        use s1_gateway::{error::AppError, store::Cache};
        if bearer.is_empty() {
            return Err(AppError::unauthenticated("missing bearer token"));
        }
        let cache_key = format!("tollma:s1:keyctx:{}", bearer.len());
        // Serve cached ≤30s on S3 outage; unknown ⇒ 401 upstream.
        if let Some(hit) = self.key_cache.get(&cache_key).await {
            if let Ok(ctx) = serde_json::from_str::<KeyContext>(&hit) {
                return Ok(ctx);
            }
        }
        let resp = self
            .client
            .get(format!("{}/internal/v1/key-context", self.s3))
            .timeout(std::time::Duration::from_millis(50))
            .header("authorization", format!("Bearer {bearer}"))
            .send()
            .await
            .map_err(|_| AppError::unauthenticated("key resolution unavailable"))?;
        if resp.status().as_u16() == 404 {
            return Err(AppError::not_found("api key not found"));
        }
        if !resp.status().is_success() {
            return Err(AppError::unauthenticated("key resolution unavailable"));
        }
        let ctx: KeyContext = resp
            .json()
            .await
            .map_err(|_| AppError::unauthenticated("key resolution unavailable"))?;
        self.key_cache
            .set(
                &cache_key,
                &serde_json::to_string(&ctx).unwrap_or_default(),
                Some(30),
            )
            .await;
        Ok(ctx)
    }
}

#[async_trait]
impl SpendProvider for HttpPorts {
    async fn spend_since(
        &self,
        _ctx: &KeyContext,
        _since: &str,
    ) -> Result<Decimal, s1_gateway::error::AppError> {
        // Spend-gate fail-closed: without a readable ledger the request denies
        // in `enforce` (503). Cutover wires the S3 spend-snapshot endpoint.
        Err(s1_gateway::error::AppError::new(
            s1_gateway::error::ErrorCode::DatabaseError,
            503,
            "spend ledger unreachable",
        ))
    }
    async fn org_cap_usd(
        &self,
        _ctx: &KeyContext,
    ) -> Result<Option<Decimal>, s1_gateway::error::AppError> {
        Ok(None)
    }
}

#[async_trait]
impl ModelCatalog for HttpPorts {
    async fn model_entry(
        &self,
        model_identifier: &str,
    ) -> Result<ModelEntry, s1_gateway::error::AppError> {
        // Best-effort (§9): miss ⇒ registered-model prices, never blocks.
        let resp = self
            .client
            .get(format!("{}/internal/v1/model-entry", self.s4))
            .timeout(std::time::Duration::from_millis(50))
            .query(&[("model", model_identifier)])
            .send()
            .await;
        match resp {
            Ok(r) if r.status().is_success() => {
                Ok(r.json::<ModelEntry>().await.unwrap_or(ModelEntry {
                    model_id: model_identifier.into(),
                    name: model_identifier.into(),
                    priced: false,
                    pricing_pin: None,
                    ..Default::default()
                }))
            }
            _ => Ok(ModelEntry {
                model_id: model_identifier.into(),
                name: model_identifier.into(),
                priced: false,
                pricing_pin: Some("registered-model".into()),
                ..Default::default()
            }),
        }
    }
}

#[async_trait]
impl LedgerSink for HttpPorts {
    async fn ledger_append(
        &self,
        target: &str,
        request_id: &str,
        row: &serde_json::Value,
    ) -> Result<(), s1_gateway::error::AppError> {
        use s1_gateway::error::{AppError, ErrorCode};
        let owner = if target == "api_request_logs" {
            &self.s3
        } else {
            &self.s4
        };
        self.client
            .post(format!("{owner}/internal/v1/ledger-append"))
            .timeout(std::time::Duration::from_millis(50))
            .json(&serde_json::json!({"target": target, "request_id": request_id, "row": row}))
            .send()
            .await
            .map_err(|_| AppError::new(ErrorCode::DatabaseError, 503, "ledger unreachable"))?;
        Ok(())
    }
}

#[async_trait]
impl PolicySource for HttpPorts {
    async fn policies(&self, _stage: &str) -> Vec<s1_gateway::guardrails::PolicyView> {
        // Guardrail resolution is S4-owned at cutover; empty until wired.
        vec![]
    }
}

#[async_trait]
impl s1_gateway::s2::StreamUpstream for HttpPorts {
    async fn invoke_stream(
        &self,
        req: &s1_gateway::s2::InvokeRequest,
        t: f64,
    ) -> Result<s1_gateway::s2::ChunkStream, s1_gateway::error::AppError> {
        self.s2.invoke_stream(req, t).await
    }
    async fn invoke_once(
        &self,
        req: &s1_gateway::s2::InvokeRequest,
        t: f64,
    ) -> Result<s1_gateway::s2::ChatResultData, s1_gateway::error::AppError> {
        self.s2.invoke_once(req, t).await
    }
}

#[tokio::main]
async fn main() -> anyhow::Result<()> {
    let settings = Settings::from_env();
    init_tracing(&settings.log_level);
    let cache = ValkeyCache::new(&settings.valkey_url, settings.cache_enabled)?;
    let deps = HttpPorts::new(
        &settings.s2_base_url,
        &settings.s3_base_url,
        &settings.s4_base_url,
    );
    let state = Arc::new(AppState {
        cache,
        deps,
        breakers: s1_gateway::breaker::Breakers::new(),
        config: Arc::new(settings.clone()),
    });
    let app = s1_gateway::routes::app(state);
    let listener = tokio::net::TcpListener::bind(&settings.bind_addr).await?;
    tracing::info!(bind = %settings.bind_addr, service = %settings.service_identity, "s1-gateway listening");
    axum::serve(listener, app).await?;
    Ok(())
}
