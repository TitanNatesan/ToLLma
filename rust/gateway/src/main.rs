//! Binary: binds the Axum app with live (HTTP + Valkey) ports.
//!
//! Cutover wiring (see `gateway::live::HttpPorts`) — inert until platform-workspace + provider-runtime live.
//! Refuses to start without `SERVICE_JWT_SECRET` (fail-closed at startup;
//! empty/missing ⇒ bail before binding). Unknown `ENVIRONMENT` refuses boot in
//! every mode (SEC-05). In prod (`ENVIRONMENT=prod*`), placeholder/default
//! `SERVICE_JWT_SECRET` and `INTERNAL_SERVICE_TOKEN` also refuse boot (RW-16 —
//! never warn-and-continue); non-prod keeps the BUG-1 behavior where an empty
//! internal token fails each internal call closed with 503 (never sent
//! unauthenticated).

use gateway::{
    breaker::Breakers,
    config::{init_tracing, Settings},
    live::{HttpPorts, HttpPortsConfig},
    routes::AppState,
    store::ValkeyCache,
};
use std::sync::Arc;

#[tokio::main]
async fn main() -> anyhow::Result<()> {
    let settings = Settings::from_env();
    init_tracing(&settings.log_level);
    // RW-16: unknown ENVIRONMENT refuses boot in every mode (SEC-05), with
    // the accepted set in the message.
    if let Err(msg) = gateway::config::validate_environment(&settings.environment) {
        anyhow::bail!("{msg}");
    }
    // Service identity secret is required at startup (unchanged).
    // Fail-closed: an empty/missing secret refuses to bind.
    let service_secret = std::env::var("SERVICE_JWT_SECRET").unwrap_or_default();
    if service_secret.trim().is_empty() {
        anyhow::bail!(
            "SERVICE_JWT_SECRET is required (fail-closed): refusing to start without service identity credentials"
        );
    }
    // RW-16: prod refuses placeholder/default secrets at boot (never
    // warn-and-continue); non-prod boots unchanged.
    if let Err(msg) = settings.validate(&service_secret) {
        anyhow::bail!("{msg}");
    }
    let cache = ValkeyCache::new(&settings.valkey_url, settings.cache_enabled)?;
    // Guardrail resolution stays catalog-owned (`policies()` empty); the
    // enforcement-level `guardrail-eval` HTTP seam is the live path.
    tracing::warn!(
        "guardrail resolution staged: policies() returns vec![]; guardrail-eval is the live path"
    );
    let spend_snapshot_url = std::env::var("SPEND_SNAPSHOT_URL").ok();
    let deps = HttpPorts::new(HttpPortsConfig {
        invoke: settings.invoke_base_url.clone(),
        broker: settings.broker_base_url.clone(),
        catalog: settings.catalog_base_url.clone(),
        valkey: cache.clone(),
        spend_snapshot_url,
        service_identity: settings.service_identity.clone(),
        service_secret,
        internal_token: settings.internal_service_token.clone(),
        internal_timeout_ms: settings.internal_timeout_ms,
    });
    let state = Arc::new(AppState {
        cache,
        deps,
        breakers: Breakers::new(),
        config: Arc::new(settings.clone()),
    });
    let app = gateway::routes::app(state);
    let listener = tokio::net::TcpListener::bind(&settings.bind_addr).await?;
    tracing::info!(bind = %settings.bind_addr, service = %settings.service_identity, "gateway listening");
    axum::serve(listener, app).await?;
    Ok(())
}
