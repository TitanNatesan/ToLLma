//! Binary: binds the Axum app with live (HTTP + Valkey) ports.
//!
//! Cutover wiring (see `gateway::live::HttpPorts`): the live HTTP/Valkey
//! ports are constructed here and probed by the startup readiness gate
//! below before binding.
//! Refuses to start without `SERVICE_JWT_SECRET` (fail-closed at startup;
//! empty/missing ⇒ bail before binding). Unknown `ENVIRONMENT` refuses boot in
//! every mode (SEC-05). In prod (`ENVIRONMENT=prod*`), placeholder/default
//! `SERVICE_JWT_SECRET` and `INTERNAL_SERVICE_TOKEN` also refuse boot (RW-16 —
//! never warn-and-continue); non-prod keeps the BUG-1 behavior where an empty
//! internal token fails each internal call closed with 503 (never sent
//! unauthenticated).
//!
//! Startup readiness gate (fail-fast at boot): after settings validation and
//! before bind, each required downstream is probed ONCE (Valkey PING + one
//! GET per broker/catalog/invoke base URL with a 2s timeout, mirroring the
//! `probe_client` pattern in `routes.rs`). Any unreachable required
//! downstream logs a warn and refuses to bind (non-zero exit) — the gateway
//! never serves degraded from boot. Steady-state degradation stays per-request
//! fail-open/closed as today.
//!
//! Graceful shutdown (two phases, raced): the serve future is polled from boot
//! alongside an UNBOUNDED wait for SIGTERM/SIGINT; only after the signal
//! fires is the graceful trigger pulled and the REMAINDER of the same serve
//! future bounded by the 25s drain budget (under the compose
//! `stop_grace_period` of 30s). The budget never starts before the signal —
//! starting it at boot would expire ~25s later and drop a healthy server
//! (restart loop). In-flight SSE/stream bodies cancel on drain expiry —
//! client-disconnect semantics already drop those streams, and no
//! settle-after-shutdown is attempted.
//!
//! `GET /health/live` semantics are unchanged (always 200 once serving; the
//! compose healthcheck probe target).

use gateway::{
    breaker::Breakers,
    config::{init_tracing, Settings},
    live::{HttpPorts, HttpPortsConfig},
    routes::AppState,
    store::{Cache, ValkeyCache},
};
use std::sync::Arc;

/// Per-downstream timeout for the boot readiness gate (parity with the
/// `probe_client` 2s timeout in `routes.rs`).
const STARTUP_PROBE_TIMEOUT: std::time::Duration = std::time::Duration::from_secs(2);
/// In-flight drain budget after SIGTERM/SIGINT — must stay under the compose
/// `stop_grace_period` (30s) so the orchestrator never SIGKILLs mid-drain.
const SHUTDOWN_DRAIN_TIMEOUT: std::time::Duration = std::time::Duration::from_secs(25);

/// Pure readiness decision (no I/O, unit-testable): every required downstream
/// must be reachable. A deliberately disabled cache counts as satisfied
/// (parity with `GET /health/ready`: fail-open deployments run without it).
fn startup_ready(
    cache_enabled: bool,
    valkey: bool,
    invoke: bool,
    broker: bool,
    catalog: bool,
) -> bool {
    (!cache_enabled || valkey) && invoke && broker && catalog
}

/// One boot probe: any HTTP response (even 4xx/5xx) counts as reachable —
/// same reachability definition as `GET /health/ready`. This mirrors the
/// 2s `probe_client` timeout in `routes.rs` for boot (that helper is
/// private — comment over cross-module change, no refactor).
async fn probe_reachable(client: &reqwest::Client, url: &str) -> bool {
    client.get(url).send().await.is_ok()
}

/// Shutdown composition: race serve against the OS signal from t=0, budget
/// only the post-signal drain.
///
/// The serve future (`drain_work`, awaiting the graceful `axum::serve`) and
/// the OS `signal` are polled CONCURRENTLY via `select!` — serve accepts
/// connections during the UNBOUNDED pre-signal phase. Only after the signal
/// fires is the graceful trigger pulled and the REMAINDER of the same serve
/// future run under `timeout`. Scoping the timeout to the post-signal leg —
/// never starting it at boot — is what keeps the timer from firing in
/// steady state. If serve completes first (bind error / clean exit) its
/// result is returned without firing the trigger.
async fn shutdown_with_drain<S, D>(
    signal: S,
    fire_graceful: impl FnOnce(),
    drain_work: D,
    timeout: std::time::Duration,
) -> anyhow::Result<()>
where
    S: std::future::Future<Output = ()>,
    D: std::future::Future<Output = std::io::Result<()>>,
{
    tokio::pin!(signal);
    tokio::pin!(drain_work);
    // `biased` + signal first: on a same-poll tie the shutdown leg wins
    // (deterministic trigger); with only one leg ready that leg wins, so a
    // ready serve still resolves while the signal pends.
    tokio::select! {
        biased;
        () = &mut signal => {
            fire_graceful();
            match tokio::time::timeout(timeout, &mut drain_work).await {
                Ok(res) => Ok(res?),
                Err(_) => {
                    tracing::warn!("shutdown drain timed out; exiting with in-flight streams cancelled");
                    Ok(())
                }
            }
        }
        res = &mut drain_work => Ok(res?),
    }
}

/// Resolve when SIGTERM or Ctrl-C arrives (SIGINT path is Ctrl-C;
/// SIGTERM via the unix handler).
async fn shutdown_signal() {
    let ctrl_c = async {
        if let Err(e) = tokio::signal::ctrl_c().await {
            tracing::warn!(error = %e, "Ctrl-C handler unavailable; parking (never resolve, never spuriously shut down)");
            // A failed handler must NOT resolve: resolving would trigger a
            // graceful shutdown at boot with no signal received.
            std::future::pending::<()>().await;
        }
    };
    #[cfg(unix)]
    {
        match tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate()) {
            Ok(mut term) => {
                tokio::select! {
                    () = ctrl_c => {},
                    _ = term.recv() => {},
                }
            }
            Err(e) => {
                tracing::warn!(error = %e, "SIGTERM handler unavailable; waiting for Ctrl-C only");
                ctrl_c.await;
            }
        }
    }
    #[cfg(not(unix))]
    {
        ctrl_c.await;
    }
}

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
    // Startup readiness gate: probe every required downstream ONCE before
    // binding. Fail-fast (warn + non-zero exit); never serve degraded at boot.
    {
        // Builder failure bails (fail-fast at boot) instead of falling back
        // to a client without the probe timeout.
        let probe = reqwest::Client::builder()
            .timeout(STARTUP_PROBE_TIMEOUT)
            .build()
            .map_err(|e| anyhow::anyhow!("probe client build failed: {e}"))?;
        // Valkey ping is unbounded (connect + PING can hang on a blackhole):
        // bound it like the HTTP legs; timeout counts as unreachable. The
        // disabled-cache path is untouched (ping still runs; the decision
        // below excuses it when `cache_enabled` is false).
        let valkey = tokio::time::timeout(STARTUP_PROBE_TIMEOUT, cache.ping())
            .await
            .unwrap_or(false);
        // Join the HTTP legs, never sequence: Valkey ping is awaited first, so worst case ~2x probe timeout (~4s), still bounded + fail-fast.
        let (invoke, broker, catalog) = tokio::join!(
            probe_reachable(&probe, &settings.invoke_base_url),
            probe_reachable(&probe, &settings.broker_base_url),
            probe_reachable(&probe, &settings.catalog_base_url),
        );
        if !startup_ready(settings.cache_enabled, valkey, invoke, broker, catalog) {
            tracing::warn!(
                valkey,
                invoke,
                broker,
                catalog,
                cache_enabled = settings.cache_enabled,
                "readiness gate failed: refusing to bind with unreachable downstreams"
            );
            anyhow::bail!(
                "readiness gate failed (valkey={valkey} invoke={invoke} broker={broker} catalog={catalog}): refusing to start"
            );
        }
    }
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
        evaluator_timeout_ms: settings.evaluator_timeout_ms,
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
    // Graceful shutdown, two phases raced in the helper: serve under a graceful
    // trigger (phase 1 unbounded until SIGTERM/SIGINT) while the signal is
    // awaited, then the remainder drains in-flight under the 25s budget
    // (phase 2). The oneshot bridges the OS signal to axum's graceful.
    // (`WithGracefulShutdown` is `IntoFuture`, not `Future`, so the serve leg
    // is an async block awaiting it — polled from boot inside the helper.)
    let (tx, rx) = tokio::sync::oneshot::channel::<()>();
    let serve = axum::serve(listener, app).with_graceful_shutdown(async move {
        rx.await.ok();
    });
    let drain = async move { serve.await };
    shutdown_with_drain(
        shutdown_signal(),
        move || {
            let _ = tx.send(());
        },
        drain,
        SHUTDOWN_DRAIN_TIMEOUT,
    )
    .await
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicBool, Ordering};

    #[test]
    fn readiness_decision_table() {
        // All up, cache enabled → ready.
        assert!(startup_ready(true, true, true, true, true));
        // Cache enabled but Valkey down → not ready.
        assert!(!startup_ready(true, false, true, true, true));
        // Disabled cache counts as satisfied even when Valkey is down.
        assert!(startup_ready(false, false, true, true, true));
        // Any required HTTP downstream down → not ready.
        assert!(!startup_ready(true, true, false, true, true));
        assert!(!startup_ready(true, true, true, false, true));
        assert!(!startup_ready(true, true, true, true, false));
        // Disabled cache does not excuse an HTTP downstream.
        assert!(!startup_ready(false, false, true, false, true));
        // Everything down → not ready.
        assert!(!startup_ready(true, false, false, false, false));
    }

    #[test]
    fn drain_budget_fits_compose_stop_grace_period() {
        // Compose `stop_grace_period` is 30s: the drain must finish first.
        assert!(SHUTDOWN_DRAIN_TIMEOUT.as_secs() < 30);
        assert_eq!(STARTUP_PROBE_TIMEOUT.as_secs(), 2);
    }

    #[tokio::test]
    async fn drain_timeout_does_not_start_before_signal() {
        // Real invariant (N-04): the serve leg is polled BEFORE the signal and
        // the drain budget never starts at boot. Serve records first poll then
        // pends; signal pends. Helper must stay pending past the 50ms budget
        // (outer 300ms times out) AND have polled serve. The sequential shape
        // (await signal, then drain) never polls serve here, so it fails the
        // polled assertion.
        let polled = Arc::new(AtomicBool::new(false));
        let flag = polled.clone();
        let serve = async move {
            flag.store(true, Ordering::SeqCst);
            std::future::pending::<std::io::Result<()>>().await
        };
        let outer = tokio::time::timeout(
            std::time::Duration::from_millis(300),
            shutdown_with_drain(
                std::future::pending(),
                || {},
                serve,
                std::time::Duration::from_millis(50),
            ),
        )
        .await;
        assert!(
            outer.is_err(),
            "drain budget must not elapse before the signal fires"
        );
        assert!(
            polled.load(Ordering::SeqCst),
            "serve leg must be polled before the signal (socket must accept pre-signal)"
        );
    }

    #[tokio::test]
    async fn ready_serve_completes_before_signal() {
        // Pre-signal liveness: a ready serve leg resolves even while the
        // signal pends, without firing the graceful trigger. The sequential
        // shape stays pending on the signal and fails (outer times out).
        let fired = Arc::new(AtomicBool::new(false));
        let flag = fired.clone();
        let outer = tokio::time::timeout(
            std::time::Duration::from_millis(300),
            shutdown_with_drain(
                std::future::pending(),
                move || {
                    flag.store(true, Ordering::SeqCst);
                },
                async { Ok::<(), std::io::Error>(()) },
                std::time::Duration::from_millis(50),
            ),
        )
        .await;
        let res = outer.expect("ready serve must resolve before the signal");
        assert!(res.is_ok());
        assert!(
            !fired.load(Ordering::SeqCst),
            "graceful trigger must not fire when serve exits first"
        );
    }

    #[tokio::test]
    async fn pending_serve_bounded_drain_after_ready_signal() {
        // Post-signal bound: pending serve + ready signal fires the trigger and
        // the 50ms budget bounds the drain (returns Ok quickly).
        let fired = Arc::new(AtomicBool::new(false));
        let flag = fired.clone();
        let start = std::time::Instant::now();
        let res = shutdown_with_drain(
            async {},
            move || {
                flag.store(true, Ordering::SeqCst);
            },
            std::future::pending::<std::io::Result<()>>(),
            std::time::Duration::from_millis(50),
        )
        .await;
        assert!(res.is_ok());
        assert!(fired.load(Ordering::SeqCst));
        assert!(
            start.elapsed() < std::time::Duration::from_secs(5),
            "post-signal drain must be bounded"
        );
    }

    #[tokio::test]
    async fn ready_signal_fires_trigger_and_drains() {
        let fired = Arc::new(AtomicBool::new(false));
        let flag = fired.clone();
        let res = shutdown_with_drain(
            async {},
            move || {
                flag.store(true, Ordering::SeqCst);
            },
            async { Ok::<(), std::io::Error>(()) },
            std::time::Duration::from_secs(5),
        )
        .await;
        assert!(res.is_ok());
        assert!(fired.load(Ordering::SeqCst));
    }

    #[tokio::test]
    async fn hanging_drain_is_bounded_after_signal() {
        let start = std::time::Instant::now();
        let res = shutdown_with_drain(
            async {},
            || {},
            std::future::pending::<std::io::Result<()>>(),
            std::time::Duration::from_millis(50),
        )
        .await;
        assert!(res.is_ok());
        assert!(
            start.elapsed() < std::time::Duration::from_secs(5),
            "post-signal drain must be bounded"
        );
    }
}
