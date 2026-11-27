//! Binary: binds the Axum app with live (HTTP + Valkey) ports.
//!
//! Cutover wiring (see `live::HttpPorts`) — inert until platform-workspace + provider-runtime live.
//! Refuses to start without `SERVICE_JWT_SECRET` (fail-closed at startup;
//! empty/missing ⇒ bail before binding). `INTERNAL_SERVICE_TOKEN` is NOT a
//! startup gate: an empty token fails each internal call closed with 503
//! (BUG-1 — never sent unauthenticated).

use gateway::{
    breaker::Breakers,
    config::{init_tracing, Settings},
    routes::AppState,
    store::ValkeyCache,
};
use std::sync::Arc;

mod live;

#[tokio::main]
async fn main() -> anyhow::Result<()> {
    let settings = Settings::from_env();
    init_tracing(&settings.log_level);
    // OPEN QUESTION (round 1): service identity secret is required at startup.
    // Fail-closed: an empty/missing secret refuses to bind.
    let service_secret = std::env::var("SERVICE_JWT_SECRET").unwrap_or_default();
    if service_secret.trim().is_empty() {
        anyhow::bail!(
            "SERVICE_JWT_SECRET is required (fail-closed): refusing to start without service identity credentials"
        );
    }
    let cache = ValkeyCache::new(&settings.valkey_url, settings.cache_enabled)?;
    // m7: guardrail resolution stays staged (vec![]) until the catalog guardrail-eval
    // wiring lands; remote failures degrade per failure_action meanwhile.
    tracing::warn!(
        "guardrail resolution staged: policies() returns vec![] until catalog guardrail-eval wiring lands"
    );
    let spend_snapshot_url = std::env::var("SPEND_SNAPSHOT_URL").ok();
    let deps = live::HttpPorts::new(live::HttpPortsConfig {
        invoke: settings.s2_base_url.clone(),
        broker: settings.s3_base_url.clone(),
        catalog: settings.s4_base_url.clone(),
        valkey: cache.clone(),
        spend_snapshot_url,
        service_identity: settings.service_identity.clone(),
        service_secret,
        internal_token: settings.internal_service_token.clone(),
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
    // One-release compat: keep the old stage name greppable in startup logs
    // for existing `s1-gateway listening` alerts/dashboards. Remove next release.
    tracing::info!("s1-gateway listening (legacy service name; now gateway)");
    axum::serve(listener, app).await?;
    Ok(())
}
